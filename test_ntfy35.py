"""Isolated controller and integration tests. No connections to a real ntfy server."""

import json
import os
import tempfile
import unittest
from contextlib import nullcontext
from unittest.mock import patch

import requests
from cryptography.fernet import Fernet

import maintenance22
import ntfy35 as n
import runtime22
from operations22 import Operations


class Controller(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.now = 1767225600
        self.key = Fernet.generate_key()
        self.ops = Operations(tmp.name, self.key, clock=lambda: self.now)
        self.ctx = dict(ops=self.ops)
        self.env = patch.dict(os.environ, BA22_NOTIFY_HOSTS="n.test,n2.test", BA35_HTTPS_HOSTS="web.test")
        self.env.start()
        self.addCleanup(self.env.stop)
        self.cfg = n.defaults()
        self.cfg.update(mode="live", url="https://n.test")
        self.cfg["watches"] = self.cfg["watches"][:1]
        self.w = self.cfg["watches"][0]

    def action(self, name, **payload):
        req = dict(revision=n.load(self.ops)[1], confirm=True)
        req.update(payload)
        return maintenance22.handle("ntfy35_" + name, req, self.ctx)

    def save(self):
        return self.action("save", config=self.cfg)

    def step(self, delta=0):
        self.now += delta
        return n.tick(self.ctx)

    def enqueue(self):
        self.save()
        self.step()
        self.ops.notify("test", "Prüfmeldung", "info")
        self.step(60)
        return self.action("state")["queue"][0]["id"]

    def test_default_does_nothing(self):
        with patch.object(n, "probe") as network:
            state = self.action("state")
            self.assertEqual(len(state["config"]["categories"]), 7)
            self.assertEqual("off", state["config"]["mode"])
            self.assertEqual(10, self.step())
            network.assert_not_called()
            self.assertIsNone(self.ops.get(n.RUNTIME))
        with self.assertRaises(ValueError):
            self.action("test", id="media")

    def test_auth_is_not_echoed_reused_on_host_change_or_stored_in_clear(self):
        self.cfg.update(
            auth="basic", username="tester", password=" spaced-ö-test ", github_token="dummy_github"
        )
        out = self.save()
        self.assertEqual(out["secret_saved"], dict(password=True, token=False, github_token=True))
        self.assertNotIn("spaced", json.dumps(out))
        self.assertNotIn("dummy_github", json.dumps(out))
        with self.ops.transaction(False) as con:
            self.assertNotIn(b"spaced", con.execute("SELECT v FROM kv WHERE k=?", (n.CONFIG,)).fetchone()[0])
        self.cfg = out["config"]
        self.save()
        self.assertEqual(" spaced-ö-test ", n.load(self.ops)[0]["password"])
        self.cfg["url"] = "https://n2.test"
        with self.assertRaises(ValueError):
            self.save()
        self.cfg.update(url="https://n.test", username="other")
        with self.assertRaises(ValueError):
            self.save()
        self.cfg.update(auth="none", clear_github=True)
        self.assertFalse(any(self.save()["secret_saved"].values()))

    def test_reject_stale_write_unconfirmed_and_unsupported(self):
        self.save()
        for bad in [dict(revision="initial"), dict(confirm=False), dict(confirm="true")]:
            with self.assertRaises(ValueError):
                self.action("save", config=self.cfg, **bad)
        with self.assertRaises(ValueError):
            self.action("other")

    def test_input_validation(self):
        for url in (
            "http://n.test",
            "https://n.test/path",
            "https://u@n.test",
            "https://other.test",
            "https://n.test\\@n.test",
            "https://n.test?secret",
            "https://n.test/#h",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                n.validate(dict(self.cfg, url=url), {})
        for change in (
            dict(quiet_start="21:30"),
            dict(zone="Invalid/Timezone"),
            dict(categories=self.cfg["categories"] * 2),
            dict(watches=[dict(self.w, category="bad")]),
            dict(watches=[dict(self.w, kind="github", target="f/b")]),
            dict(watches=[dict(self.w, kind="https", minutes=5, target="https://other.test")]),
            dict(watches=[dict(self.w, kind="disk", minimum=0)]),
        ):
            with self.assertRaises(ValueError):
                n.validate(dict(self.cfg, **change), {})

    def test_authenticated_queue_path_and_job_result(self):
        from test_admin_web import WebTests

        web = WebTests()
        web.setUp()
        self.addCleanup(web.tearDown)
        web.server.operations = self.ops
        url = "/api/modules"
        job = dict(
            module="maintenance22",
            id="a" * 32,
            action="ntfy35_save",
            payload=dict(
                revision="initial", config=dict(self.cfg, auth="token", token="dummy_token"), confirm=True
            ),
        )
        self.assertEqual(200, web.request("GET", "/ntfy35.js")[0])
        self.assertIn(web.request("POST", url, job)[0], (401, 403))
        web.bootstrap()
        self.assertEqual(403, web.request("POST", url, job, csrf=False)[0])
        self.assertEqual(202, web.request("POST", url, job)[0])
        with patch.object(runtime22, "heavy", return_value=nullcontext(True)):
            self.assertTrue(runtime22.execute(self.ops, "maintenance22", maintenance22, self.ctx))
        code, res, _ = web.request("GET", url + "/" + job["id"])
        self.assertEqual(200, code)
        self.assertNotIn(b"dummy_token", res)
        self.assertTrue(json.loads(res)["result"]["secret_saved"]["token"])
        self.assertIsNone(self.ops.claim("maintenance22"))

    def test_preview_isolated_from_live_and_legacy_reports(self):
        self.ops.notify("before", "Alt", "info")
        self.save()
        self.step()
        self.ops.notify("new", "Neu", "info")
        self.action("check", id="books")
        self.assertFalse(self.action("state")["queue"])
        self.step(60)
        rt = n.runtime(self.ops)
        self.assertEqual(["Neu"], [i["body"] for i in rt["queue"]])
        with self.ops.transaction(False) as c:
            self.assertEqual(2, c.execute("SELECT COUNT(*) FROM notices WHERE sent=0").fetchone()[0])
        with patch.object(n, "publish", return_value=("sent", 0)) as sender:
            self.step(1)
            self.step(70)
            sender.assert_called_once()
        self.assertEqual("sent", self.action("state")["history"][0]["state"])

    def test_existing_reports_channel_keeps_ownership(self):
        self.ops.put(
            "schedule",
            {
                "reports": {
                    "channels": [
                        dict(
                            kind="ntfy",
                            endpoint=self.cfg["url"],
                            options=dict(topics="server-health,media"),
                            levels=["info"],
                        )
                    ]
                }
            },
        )
        self.save()
        self.step()
        self.ops.notify("x", "Altkanal", "info")
        self.ops.notify("y", "Zusatzkanal", "critical")
        self.step(61)
        self.assertEqual(["Zusatzkanal"], [i["body"] for i in n.runtime(self.ops)["queue"]])

    def test_disabled_and_changed_routes_are_not_replayed(self):
        self.enqueue()
        self.cfg["categories"][1]["topic"] = "second"
        self.assertEqual([], self.save()["queue"])
        self.cfg["categories"][1]["enabled"] = False
        self.save()
        with patch.object(n, "probe") as probe:
            self.step(100)
            probe.assert_not_called()
        self.ops.notify("x", "Inaktiv", "critical")
        self.cfg["categories"][1]["enabled"] = True
        self.save()
        self.step()
        self.assertEqual([], n.runtime(self.ops)["queue"])

    def test_observe_never_sends_or_replays(self):
        self.cfg["mode"] = "observe"
        self.save()
        self.step()
        self.ops.notify("one", "Beobachten", "critical")
        self.step(60)
        self.assertEqual("observed", self.action("state")["history"][0]["state"])
        with self.assertRaises(ValueError):
            self.action("test", id="server-health")
        self.cfg["mode"] = "live"
        self.save()
        self.step(60)
        self.assertFalse(n.runtime(self.ops)["queue"])

    def test_selective_observation_preserves_cursor_and_does_not_replay(self):
        self.cfg["mode"] = "selective"
        self.save()
        self.step()
        self.ops.notify("one", "Vor Übergabe", "critical")
        self.step(60)
        cursor = self.ops.get("ntfy35.source.books")
        self.assertEqual(self.action("state")["history"][0]["state"], "observed")
        self.assertFalse(n.runtime(self.ops)["queue"])
        self.w["send"] = True
        self.save()
        self.assertEqual(cursor, self.ops.get("ntfy35.source.books"))
        self.step(60)
        self.assertFalse(n.runtime(self.ops)["queue"])
        self.ops.notify("two", "Nach Übergabe", "critical")
        self.step(60)
        self.assertEqual([x["body"] for x in n.runtime(self.ops)["queue"]], ["Nach Übergabe"])
        self.w["send"] = False
        self.save()
        self.assertFalse(n.runtime(self.ops)["queue"])
        self.assertEqual(self.action("state")["history"][0]["state"], "dismissed")
        self.assertGreater(self.ops.get("ntfy35.source.books")["seq"], cursor["seq"])

    def test_selective_overlapping_observer_cannot_suppress_delivery(self):
        self.cfg["mode"] = "selective"
        self.cfg["watches"].append(dict(self.w, id="other", send=True))
        self.save()
        self.step()
        self.step()
        self.ops.notify("example", "test", "info")
        with patch.object(n, "publish", return_value=("sent", 0)) as sent:
            self.step(60)
            self.step(1)
            self.assertEqual([x["watch"] for x in n.runtime(self.ops)["queue"]], ["other"])
            self.step(1)
            sent.assert_called_once()

    def test_selective_validates_permission_target_and_retry(self):
        self.cfg["mode"] = "selective"
        self.w["send"] = 1
        with self.assertRaises(ValueError):
            self.save()
        self.w["send"] = True
        self.cfg["url"] = ""
        with self.assertRaises(ValueError):
            self.save()
        self.cfg["url"] = "https://n.test"
        ident = self.enqueue()
        rt = n.runtime(self.ops)
        rt["queue"][0]["watch"] = "missing"
        self.ops.put(n.RUNTIME, rt)
        self.assertIsNone(n._claim(self.ops, self.now)[1])
        rt["queue"][0]["state"] = "failed"
        self.ops.put(n.RUNTIME, rt)
        with self.assertRaises(ValueError):
            self.action("retry", id=ident)

    def test_quiet_hours_and_priority(self):
        self.cfg.update(quiet_start="22:00", quiet_end="06:00")
        self.enqueue()
        self.ops.notify("alarm", "Problem", "critical")
        with patch.object(n, "publish", return_value=("sent", 0)) as sender:
            self.step(61)
            sender.assert_not_called()
            self.step()
            self.assertEqual(5, sender.call_args.args[2]["priority"])
            self.step(6 * 3600)
            self.assertEqual(2, sender.call_count)

    def test_retry_timing_and_lost_receipt_on_restart(self):
        ident = self.enqueue()
        with patch.object(n, "publish", return_value=("waiting", 90)) as sent:
            self.step()
            self.step(85)
            sent.assert_called_once()
        self.now += 6
        self.assertEqual(ident, n._claim(self.ops, self.now)[1]["id"])
        self.ctx["ops"] = Operations(self.ops.root, self.key, clock=lambda: self.now)
        with patch.object(n, "publish") as sent:
            self.step(130)
            sent.assert_not_called()
            self.assertEqual("unknown", self.action("state")["queue"][0]["state"])
            self.action("retry", id=ident)
            self.assertEqual("waiting", self.action("state")["queue"][0]["state"])
            self.action("dismiss", id=ident)
            self.assertFalse(self.action("state")["queue"])

    def test_publication_requires_approved_host_and_no_redirects(self):
        cat = self.cfg["categories"][0]
        cat.update(priority=4, tags="computer,hourglass")
        self.cfg.update(auth="token", token="dummy_token")
        self.save()
        with patch("requests.Session.request") as request:
            resp = request.return_value.__enter__.return_value
            resp.status_code = 200
            resp.iter_content.side_effect = lambda **_: [
                json.dumps(dict(request.call_args.kwargs["json"], event="message",
                                id="ttFiIrrU10", time=int(n.time.time()))).encode()
            ]
            self.assertEqual("test", self.action("test", id=cat["id"])["history"][0]["state"])
            kw = request.call_args.kwargs
            self.assertEqual(kw["headers"]["Authorization"], "Bearer dummy_token")
            self.assertEqual(kw["json"]["tags"], ["computer", "hourglass"])
            self.assertFalse(kw["allow_redirects"])
            resp.status_code = 302
            self.assertEqual("failed", self.action("test", id=cat["id"])["history"][0]["state"])
            with patch.dict(os.environ, BA22_NOTIFY_HOSTS="different.test"):
                self.action("test", id=cat["id"])
                self.assertEqual(2, request.call_count)

    def test_basic_and_http_failures(self):
        self.cfg.update(auth="basic", username="tester", password="p ässword")
        item = dict(body="Test", title="Test", priority=3)
        cat = self.cfg["categories"][0]
        with patch("requests.Session.request") as request:
            resp = request.return_value.__enter__.return_value
            resp.status_code = 429
            resp.headers = {"Retry-After": "120"}
            self.assertEqual(("waiting", 120), n.publish(self.cfg, cat, item))
            self.assertTrue(request.call_args.kwargs["headers"]["Authorization"].startswith("Basic "))
            request.side_effect = requests.exceptions.ReadTimeout()
            self.assertEqual(("unknown", 0), n.publish(self.cfg, cat, item))

    def test_release_error_recovers_once_after_two_failures(self):
        self.w.update(kind="github", target="org/repo", tag="v2.*", minutes=15)
        self.save()
        err = n.releases35.ReleaseError("Abfragelimit", 1800)
        fixed = ({"ok": True}, [], dict(summary="OK"))
        with (
            patch.object(n.releases35, "poll", side_effect=[err, err, err, fixed, fixed]) as probe,
            patch.object(n, "publish", return_value=("sent", 0)) as sent,
        ):
            self.step()
            self.step(1000)
            self.assertEqual(1, probe.call_count)
            for _ in range(4):
                self.step(1801)
            self.assertEqual(2, sent.call_count)
            self.assertEqual([4, 3], [x.args[2]["priority"] for x in sent.call_args_list])

    def test_nextcloud_filters_initial_then_single_update(self):
        self.w.update(kind="nextcloud", minutes=360, exclude=["calendar"])
        self.save()
        data = dict(installed={"tables": "1.0", "calendar": "2"}, versions={"tables": "1.1", "calendar": "3"})
        reply = dict(state="ready", key="nextcloud", stamp=100, data=data)
        with patch.object(maintenance22, "host", return_value=reply):
            self.step()
            self.assertFalse(n.runtime(self.ops)["queue"])
            data["versions"].update(tables="1.2", calendar="4")
            self.step(21601)
        self.assertEqual(1, len(n.runtime(self.ops)["queue"]))
        self.assertIn("tables", n.runtime(self.ops)["queue"][0]["title"])
        self.assertCountEqual(["tables", "calendar"], self.action("state")["status"]["books"]["available"])

    def test_async_host_pending_and_no_secret_in_error(self):
        self.w.update(kind="disk")
        self.save()
        with patch.object(
            maintenance22,
            "host",
            side_effect=[
                {"state": "pending"},
                {"state": "ready", "key": "disk", "stamp": 100, "data": {"total": 100, "free": 3}},
                RuntimeError("untrusted-secret"),
            ],
        ):
            self.step()
            self.assertTrue(self.action("state")["status"]["books"]["pending"])
            self.step(8)
            self.assertEqual(5, n.runtime(self.ops)["queue"][0]["priority"])
            result = self.action("check", id="books")
            self.assertNotIn("untrusted-secret", json.dumps(result))
            self.assertTrue(result["status"]["books"]["error"])

    def test_https_validates_cert_expiry_and_never_follows_location(self):
        self.w.update(kind="https", minutes=5, target="https://web.test/check")
        self.save()
        with patch("http.client.HTTPSConnection") as cls:
            conn = cls.return_value
            conn.sock.getpeercert.return_value = {"notAfter": "Jan  3 00:00:00 2026 GMT"}
            conn.getresponse.return_value.__enter__.return_value.status = 302
            self.step()
            conn.request.assert_called_once_with("HEAD", "/check")
            self.assertEqual(4, n.runtime(self.ops)["queue"][0]["priority"])

    def test_docker_installed_comparison_and_baseline(self):
        img = dict(
            id="img",
            kind="image",
            target="ubuntu",
            tag="latest",
            category="server-updates",
            minutes=360,
            enabled=True,
        )
        self.w.update(kind="docker")
        self.cfg["watches"].append(img)
        self.save()
        image = dict(
            name="svc",
            image="docker.io/library/ubuntu:latest",
            target="docker.io/library/ubuntu",
            tag="latest",
            os="linux",
            architecture="amd64",
            id="sha256:" + "a" * 64,
        )
        self.ops.put("ntfy35.images.books", dict(at=self.now, rows=[image]))
        with patch.object(
            n.releases35, "compare_image", return_value=dict(changed=True, config_id="b")
        ) as compare:
            cfg, rev = n.load(self.ops)
            watch = cfg["watches"][1]
            n._observe(self.ops, cfg, rev, watch, self.now)
            self.assertFalse(n.runtime(self.ops)["queue"])
            compare.return_value.update(config_id="c")
            n._observe(self.ops, cfg, rev, watch, self.now)
            self.assertEqual(1, len(n.runtime(self.ops)["queue"]))
            self.assertEqual(image["id"], compare.call_args.kwargs["installed_id"])

    def test_calendar_keeps_local_slot_across_daylight_saving_changes(self):
        from datetime import datetime

        zone = n.ZoneInfo("Europe/Berlin")
        self.w.update(minutes=360, start="00:15")
        self.now = datetime(2026, 3, 29, 0, 14, 30, tzinfo=zone).timestamp()
        status = self.save()["status"]["books"]
        self.assertEqual(self.now + 30, status["next"])
        with patch.object(n, "probe", return_value=({"ok": 1}, [], {})) as probe:
            self.step(29)
            probe.assert_not_called()
            self.step(1)
            probe.assert_called_once()
        expected = datetime(2026, 3, 29, 6, 15, tzinfo=zone).timestamp()
        self.assertEqual(expected, self.action("state")["status"]["books"]["next"])
        self.assertEqual(5 * 3600, expected - self.now)
        self.w.update(minutes=70)
        with self.assertRaises(ValueError):
            self.save()

    def test_maintenance_window_does_not_count_as_failed_poll(self):
        self.w.update(kind="kopia", minimum=48)
        self.save()
        with patch.object(
            n, "probe", return_value=({}, [], dict(pending=True, deferred=True, retry_after=60))
        ):
            for _ in range(30):
                self.step(61)
        current = n.runtime(self.ops)
        self.assertFalse(current["queue"])
        self.assertEqual(0, current["status"]["books"]["failures"])
        self.assertEqual(0, current["status"]["books"]["pending_count"])

    def test_ntfy_sanitizes_internal_details(self):
        self.cfg.update(auth="basic", username="test", password="xSensitiveXYZ")
        self.save()
        self.step()
        self.ops.notify(
            "name",
            "Meldung https://server.test/?123 token: xyzabc Passwort=hiddenXYZ xSensitiveXYZ",
            "warning",
        )
        self.step(61)
        body = n.runtime(self.ops)["queue"][0]["body"]
        self.assertIn("Meldung", body)
        self.assertNotRegex(body, "server.test|xyzabc|hiddenXYZ|Sensitive")

    def test_stable_and_manifest_change_are_independent(self):
        self.w.update(kind="image", target="python", tag="3.13-alpine", minutes=360, stable=True)
        self.save()
        change = dict(id="new", title="Neue Ausgabe", message="test", kind="update", priority=3)
        with (
            patch.object(
                n.releases35,
                "poll",
                side_effect=[
                    ({"digest": "abc"}, [], dict(summary="OK")),
                    ({"digest": "def"}, [change], dict(summary="OK")),
                ],
            ),
            patch.object(
                n.releases35,
                "stable",
                create=True,
                side_effect=[
                    ({"tag": "3.13-alpine"}, [], dict(summary="OK")),
                    n.releases35.ReleaseError("Abruf unvollständig"),
                ],
            ) as stable,
        ):
            self.step()
            self.step(21601)
            self.assertEqual({"tag": "3.13-alpine"}, stable.call_args.args[2])
        self.assertEqual("def", self.ops.get("ntfy35.source.books")["digest"])
        self.assertEqual("3.13-alpine", self.ops.get("ntfy35.source.books")["stable"]["tag"])
        self.assertEqual("Neue Ausgabe", self.action("state")["queue"][0]["title"])
        self.w["tag"] = "latest"
        with self.assertRaises(ValueError):
            self.save()

    def test_block_duplicate_notices_across_watches(self):
        self.cfg["watches"].append(dict(self.w, id="other"))
        self.save()
        self.step()
        self.step()
        self.ops.notify("example", "test", "info")
        with patch.object(n, "publish", return_value=("sent", 0)) as sent:
            self.step(60)
            self.step(1)
            self.step(1)
            sent.assert_called_once()

    def test_partial_docker_inventory_keeps_last_confirmed_list(self):
        self.w.update(kind="docker")
        self.save()
        good = dict(name="app", image="docker.io/library/app:stable")
        with patch.object(
            n,
            "probe",
            side_effect=[
                ({"since": 1}, [], dict(summary="OK", images=[good])),
                ({"since": 2}, [], dict(summary="Störung", images=[], images_unavailable=True)),
            ],
        ):
            self.step()
            self.step(61)
        self.assertTrue(self.action("state")["status"]["books"]["error"])
        self.assertEqual(self.action("state")["status"]["books"]["images"], [good])
        self.assertEqual(self.ops.get("ntfy35.images.books")["rows"], [good])
        self.assertEqual(self.ops.get("ntfy35.source.books")["since"], 2)

    def test_save_while_check_running_drops_outdated_result(self):
        self.save()

        def reconfigure(*args):
            self.cfg["mode"] = "off"
            self.save()
            return {"since": 1}, [dict(title="Alarm", message="test", kind="problem", priority=4, id="e")], {}

        with patch.object(n, "probe", side_effect=reconfigure):
            self.step()
        self.assertFalse(n.runtime(self.ops)["queue"])
        self.assertIsNone(self.ops.get("ntfy35.source.books"))

    def test_roundtrip_inventory_matches_server_size(self):
        self.cfg = n.defaults()
        for i in range(232):
            self.cfg["watches"].append(
                dict(
                    id="w%07d" % i,
                    kind="image",
                    target=f"docker.io/library/app{i}",
                    tag="3.13-alpine",
                    enabled=True,
                    minutes=360,
                    stable=True,
                    start="00:25",
                    category="server-updates",
                )
            )
        result = self.save()
        self.assertEqual(len(result["config"]["watches"]), 241)
        self.assertLess(len(n.dump(result["config"])), 63000)
        self.assertTrue(result["config"]["watches"][-1]["stable"])
