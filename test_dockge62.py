"""Dockge retirement uses read-only inventory, never Docker mutations or live services."""
import copy
import json
import unittest
from unittest.mock import Mock, patch

import dockge62 as d
import ntfy_host35 as h

NOW = 1798790000
CID = "a" * 64
APP = "b" * 64
DOCKGE = "d" * 64
NAME = "music-gateway"
TARGET = "music/gateway"
TOKEN = "a" * 32
OLD = NOW - 3600


def row(ident=CID, target=TARGET, **kw):
    return dict(dict(id=ident, status="running", health="", restarts=0, exit=0, oom=False,
                     target=target, persistent=True), **kw)


def proof(**kw):
    return dict(dict(state="ready", at=NOW, projects={"music": [TOKEN, OLD, ["main"]]},
                     excluded=[], root=TOKEN, changed=OLD), **kw)


class Cleanup(unittest.TestCase):
    def setUp(self):
        self.cursor = {"since": NOW, "verified_at": NOW,
                       "containers": {NAME: dict(id=CID, target=TARGET, persistent=True, down=True,
                                                 expected=False, missing=NOW-60, count=0)}}
        self.options = {}
        self.live = {"main": row(APP, "music/main")}

    def step(self, catalogue=None, seconds=60, **overrides):
        now = self.cursor["since"] + seconds
        data = dict(rows=self.live, services={}, errors=[], events=[], gap=False, pending=False, verified=True,
                    dockge62=dict(catalogue if catalogue is not None else proof(), at=now))
        data.update(overrides)
        reply = dict(state="ready", key="docker", stamp=now, data=data)
        before = copy.deepcopy(self.cursor)
        c, events, details = h.poll(Mock(return_value=reply), "docker", self.options, self.cursor)
        self.assertEqual(self.cursor, before)
        self.cursor = c
        self.details = details
        return events

    def test_old_alert_without_one_time_confirmation(self):
        self.assertFalse(self.step())
        self.assertIn(NAME, self.cursor["containers"])
        self.assertFalse(self.step())
        self.assertNotIn(NAME, self.cursor["containers"])
        self.assertNotIn("review61", self.cursor)
        self.assertEqual(self.details["retired61"],
                         [dict(name=NAME, at=NOW+120, reason="Aus Dockge entfernt")])
        self.assertNotIn(CID, str(self.details))
        self.assertFalse(self.step())
        # A re-created declaration must be monitored even before Docker starts.
        restored = proof(projects={"music": [TOKEN, OLD, ["gateway", "main"]]})
        self.assertFalse(self.step(restored))
        self.assertIn(NAME, self.cursor["containers"])
        self.assertFalse(self.details["retired61"])
        self.assertEqual(self.step(restored)[0]["title"], "Dienst fehlt · " + NAME)

    def test_torn_or_stale_observation_requires_new_pair(self):
        for bad in (dict(gap=True), dict(verified=False), dict(pending=True), dict(errors=["music"]),
                    dict(dockge62=proof(at=NOW)), dict(dockge62=proof(projects={"music":[TOKEN]})),
                    dict(dockge62={"state":"unavailable"}), dict(seconds=600), dict(seconds=0),
                    dict(catalogue=proof(projects={"music": ["b"*32, OLD, ["main"]]}))):
            with self.subTest(bad=bad):
                self.setUp()
                self.step()
                self.step(**bad)
                self.assertIn(NAME, self.cursor["containers"])
                self.step()
                # A fresh good sample after a long pause is itself the first
                # of the new pair. All other invalid samples reset the pair.
                if bad != dict(seconds=600):
                    self.assertIn(NAME, self.cursor["containers"])
                self.step()
                self.assertNotIn(NAME, self.cursor["containers"])

    def test_explicit_and_untrusted_are_never_silenced(self):
        for bad in (dict(services={TARGET: NAME}), dict(services={"other/app": NAME}),
                    dict(catalogue=proof(projects={"music": [TOKEN, OLD, ["main", "gateway"]]})),
                    dict(catalogue=proof(projects={"music": [TOKEN, NOW, ["main"]]})),
                    dict(catalogue=proof(excluded=["music"], projects={"other": [TOKEN,OLD,["app"]]})),
                    dict(catalogue=proof(projects={"music": [TOKEN, OLD, []]})), dict(rows={})):
            with self.subTest(bad=bad):
                self.setUp()
                for _ in range(3):
                    self.step(**bad)
                    self.assertFalse(self.details["retired61"])
        for options in (dict(include=[NAME]), dict(include=[TARGET]), dict(auto_cleanup=False)):
            self.setUp()
            self.options = options
            self.step()
            self.step()
            self.assertIn(NAME, self.cursor["containers"])
        for error in ("fault61", "oom", "planned", "seen_error"):
            self.setUp()
            self.cursor["containers"][NAME][error] = True
            self.step()
            self.step()
            self.assertIn(NAME, self.cursor["containers"])

    def test_removed_project_and_missing_unmanaged_directory(self):
        tombstone = proof(projects={"music":[TOKEN, OLD, []]})
        self.live = {}
        self.step(tombstone)
        self.step(tombstone)
        self.assertNotIn(NAME, self.cursor["containers"])
        self.setUp()
        gone = proof(projects={"other": [TOKEN, OLD, ["main"]]})
        self.live = {}
        self.step(gone)
        self.step(gone)
        self.assertIn(NAME, self.cursor["containers"])
        # Once the project was observed with the same exact container ID,
        # removal of its whole directory is distinguishable from an unknown project.
        self.step(proof(projects={"music":[TOKEN, OLD, ["gateway"]]}), rows={NAME: row()})
        self.assertTrue(self.cursor["containers"][NAME]["managed62"])
        self.step(gone)
        self.step(gone)
        self.assertNotIn(NAME, self.cursor["containers"])

    def test_failed_healthcheck_and_redeployment_stay_visible(self):
        self.step()
        self.step()
        self.assertTrue(self.step(rows=dict(self.live, **{NAME:row("e"*64, health="unhealthy")})))
        self.assertFalse(self.details["retired61"])
        for _ in range(3):
            self.step()
            self.assertIn(NAME, self.cursor["containers"])
        for action in ("unhealthy", "die", "oom", "restart"):
            self.setUp()
            self.step()
            self.assertTrue(self.step(events=[[NOW, CID, NAME, action, 143]]))
            self.step()
            self.step()
            self.assertIn(NAME, self.cursor["containers"])


class Host(unittest.TestCase):
    def setUp(self):
        self.rows = {"dockge-1":row(DOCKGE, "dockge/dockge"), "main":row(APP, "music/main")}
        self.bind = "\t".join((DOCKGE, "/dockge-1", "louislam/dockge:1", "bind:/opt/stacks"))
        self.origins = "\n".join(f'{cid}\t"/opt/stacks/{p}"\t"/opt/stacks/{p}/compose.yaml"'
                                 for cid,p in [(DOCKGE,"dockge"),(APP,"music")])
        self.ids = DOCKGE + "\n" + APP
        mark = f"1:2:{OLD*10**9}:{OLD*10**9}:500"
        self.project = [mark, {"music":["compose.yaml",mark,mark,["main","optional"]],
                               "old":["",mark,"",[]], "bad":None}]

    def read(self):
        commands = Mock(side_effect=[self.bind,self.origins,json.dumps(self.project),self.ids])
        result = d.inventory(self.rows,commands,"dockge-1",NOW)
        self.assertEqual([c.args[0][1] for c in commands.call_args_list], ["inspect","inspect","exec","ps"])
        self.assertEqual(commands.call_args_list[2].args[0][2:7],
                         [DOCKGE,"node","--max-old-space-size=96","-e",d.READ])
        self.assertNotIn("/opt/stacks", json.dumps(result))
        self.assertNotIn(APP, json.dumps(result))
        return result

    def test_only_exact_origins_and_safe_metadata(self):
        result = self.read()
        self.assertEqual(result["projects"]["music"][2], ["main","optional"])
        self.assertEqual(result["projects"]["old"][2], [])
        self.assertEqual(result["excluded"],["bad"])
        self.origins = self.origins.replace("/music/compose.yaml","/music/other.yaml")
        self.project[1]["dockge"] = ["compose.yaml",self.project[0],self.project[0],["dockge"]]
        self.assertIn("music",self.read()["excluded"])

    def test_changed_docker_snapshot_or_untrusted_mount(self):
        self.ids = DOCKGE
        with self.assertRaises(ValueError):
            self.read()
        self.ids += "\n" + APP
        self.bind = self.bind.replace("bind:", "volume:")
        with self.assertRaises(ValueError):
            self.read()

    def test_missing_dockge_does_not_disable_docker(self):
        host = h.Observer({"ntfy35":dict(images=False, confirm_inventory=True, dockge62="dockge-1")})
        with patch.object(host, "_stable_docker", return_value={"main":dict(self.rows["main"],_image=("",""))}):
            data = host.docker(0,NOW)
        self.assertEqual(data["dockge62"], {"state":"unavailable"})
        self.assertTrue(data["verified"])
        self.assertIn("main",data["rows"])
