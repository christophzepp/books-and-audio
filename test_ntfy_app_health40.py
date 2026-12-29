"""Opt-in separation of application events and probe failures. Offline only."""
import copy
import os
import tempfile
import unittest
from unittest.mock import patch

from cryptography.fernet import Fernet
import ntfy35 as n
from operations22 import Operations


class AppHealth(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.now = 1800000000
        self.ops = Operations(tmp.name, Fernet.generate_key(), clock=lambda: self.now)
        self.env = patch.dict(os.environ, BA22_NOTIFY_HOSTS="n.test")
        self.env.start()
        self.addCleanup(self.env.stop)
        self.cfg = n.defaults()
        self.cfg.update(mode="selective", url="https://n.test")
        for cat in self.cfg["categories"]:
            if cat["id"] in ("snapraid", "media"):
                cat["write_only"] = True
        self.cfg["watches"] = [dict(w, enabled=True, send=True, health_category="server-health")
                               for w in self.cfg["watches"] if w["kind"] in ("kopia","sabnzbd")]
        self.assertEqual(len(self.cfg["watches"]), 2)
        self.save()

    def save(self):
        return n.handle("save", dict(config=self.cfg, revision=n.load(self.ops)[1], confirm=True), dict(ops=self.ops))

    def observe(self, key, result, manual=False):
        self.now += 60
        cfg, rev = n.load(self.ops)
        w = next(w for w in cfg["watches"] if w["kind"] == key)
        with patch.object(n, "probe", side_effect=[result]), patch.object(n, "publish") as pub:
            n._observe(self.ops, cfg, rev, w, self.now, manual)
            pub.assert_not_called()
        return n.runtime(self.ops)["queue"]

    def test_errors_and_single_recovery(self):
        for key in ("kopia", "sabnzbd"):
            self.observe(key, ValueError("private"))
            self.observe(key, ValueError("private"))
            self.observe(key, ({}, [], {"pending":True}))
            q = self.observe(key, ({"ok":1}, [], {}))
            self.observe(key, ({"ok":2}, [], {}))
            pair = [msg for msg in q if msg["watch"] == key]
            self.assertEqual([msg["priority"] for msg in pair], [4,3])
            self.assertEqual([msg["category"] for msg in pair], ["server-health"]*2)
            for msg in pair:
                self.assertNotIn("private", msg["body"])
                self.assertTrue(n._permitted(self.cfg, msg))
            self.assertFalse(n._permitted(self.cfg, dict(pair[0], category="media")))
        self.assertEqual(len(n.runtime(self.ops)["queue"]), 4)

    def test_pending_and_manual_stay_quiet(self):
        for key in ("kopia","sabnzbd"):
            for _ in range(3):
                self.assertFalse(self.observe(key, ValueError("private"), True))
                self.assertFalse(self.observe(key, ({}, [], {"pending":True})))
            self.assertFalse(self.observe(key, ({"ok":1}, [], {})))

    def test_no_job_data_in_infrastructure(self):
        for key,topic in (("kopia","snapraid"),("sabnzbd","media")):
            self.observe(key, ValueError("offline"))
            event=dict(id="task"+key, priority=4, kind="problem", title="job", message="sensitive_name")
            q=self.observe(key, ({"ok":1},[event],{}))
            self.assertEqual(q[-1]["category"], topic)
            self.assertEqual(q[-2]["category"], "server-health")
            self.assertNotIn("sensitive_name",str([x for x in q if x["category"]=="server-health"]))
            self.assertTrue(n._permitted(self.cfg, q[-1]))

    def test_disabled_health_category_prevents_alerts(self):
        n.categories(self.cfg)["server-health"]["enabled"] = False
        self.save()
        self.assertFalse(self.observe("kopia", ValueError()))
        self.assertFalse(self.observe("kopia", ({}, [], {})))

    def test_observer_ignores_send_permission_of_other_watch(self):
        self.cfg["watches"][0].pop("send")
        key = self.cfg["watches"][0]["kind"]
        self.save()
        self.assertFalse(self.observe(key, ValueError()))
        self.assertEqual(n.runtime(self.ops)["history"][0]["state"],"observed")

    def test_changed_route_discards_inflight_only_when_not_sending(self):
        self.observe("sabnzbd", ({"edge":123,"jobs":{}}, [], {}))
        self.observe("sabnzbd", ValueError())
        n.categories(self.cfg)["server-health"]["topic"]="other-health"
        self.save()
        self.assertFalse(n.runtime(self.ops)["queue"])
        self.assertEqual(self.ops.get("ntfy35.source.sabnzbd")["edge"],123)

    def test_legacy_defaults_and_change_without_reset(self):
        for w in self.cfg["watches"]:
            del w["health_category"]
        self.save()
        self.assertFalse(self.observe("kopia", ({"since":42}, [], {})))
        self.assertFalse(self.observe("kopia", ValueError()))
        q=self.observe("kopia", ValueError())
        self.assertEqual([x["category"] for x in q],["snapraid"])
        for w in self.cfg["watches"]:
            w["health_category"]="server-health"
        self.save()
        self.assertEqual(self.ops.get("ntfy35.source.kopia"), {"since":42})
        self.assertEqual(len(n.runtime(self.ops)["queue"]),1)

    def test_reject_incorrect_routes(self):
        for kind, route in (("docker","server-health"),("sabnzbd","absent")):
            bad=copy.deepcopy(self.cfg)
            bad["watches"][0].update(kind=kind,health_category=route)
            with self.assertRaises(ValueError):
                n.validate(bad,self.cfg)

    def test_sab_waits_only_for_a_fresh_verified_local_stop(self):
        docker = next(w for w in n.defaults()["watches"] if w["kind"]=="docker")
        self.cfg["watches"].append(dict(docker,enabled=True))
        sab = next(w for w in self.cfg["watches"] if w["kind"]=="sabnzbd")
        self.ops.put("ntfy35.source.docker",{"verified_at":self.now,"since":self.now})
        self.ops.put("ntfy35.images.docker",{"at":self.now,"containers":{"sabnzbd":"exited"}})
        with patch("ntfy_host35.poll",return_value="normal") as normal:
            self.assertEqual(n.probe(self.ops,self.cfg,sab,{},self.now),"normal")
            sab["local_sab"]=True
            self.save()
            before={"jobs":{"id":["Completed",1]}}
            state,events,info=n.probe(self.ops,self.cfg,sab,before,self.now+5)
            self.assertTrue(info["deferred"] and info["pending"])
            self.assertEqual(state,before)
            self.assertFalse(events)
            self.assertEqual(n.probe(self.ops,self.cfg,sab,before,self.now+91),"normal")
            self.ops.put("ntfy35.source.docker",{"since":self.now})
            self.assertEqual(n.probe(self.ops,self.cfg,sab,before,self.now+5),"normal")
            self.assertEqual(normal.call_count,3)


if __name__=="__main__":
    unittest.main()
