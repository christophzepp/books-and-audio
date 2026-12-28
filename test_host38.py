"""Actual module queue, Unix transport and SQLite receipts. No real maintenance or systemd."""
import datetime as dt
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch, Mock

from cryptography.fernet import Fernet
import host22
import host38
import maintenance22 as m
import media_plan36
import night36
import runtime22
from operations22 import Operations, digest


class Execution(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory(dir="/tmp"))).resolve()
        self.path = self.base / "execute38.sock"
        self.day = m.night(dt.datetime.now(night36.BERLIN))
        self.now = m.when(self.day, "19:46", night36.BERLIN).timestamp()
        self.enterContext(patch.object(time, "time", lambda: self.now))
        self.enterContext(patch.dict(os.environ, BA38_EXEC_SOCKET=str(self.path),
                                    BA22_HOST_SOCKET=str(self.base / "no-observer")))
        self.ops = Operations(self.base / "app", Fernet.generate_key(), lambda: self.now)
        self.ctx = dict(ops=self.ops, host=m.host)
        self.command = self.enterContext(patch("host38.subprocess.run"))
        self.command.return_value = Mock(stdout="Id=media-nightly.timer\nLoadState=loaded\nActiveState=active\n")
        self.adapter = self.enterContext(patch("host22._run_media", return_value="done"))

    def listen(self, bridge):
        server = self.enterContext(host38.serve(bridge, host22.Request, self.path))
        thread = threading.Thread(target=server.serve_forever, args=(.01,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 1)
        self.addCleanup(server.shutdown)
        return server

    def call(self, action, **data):
        revision = digest(self.ops.get("schedule", m.DEFAULTS))
        return m.handle(action, dict(revision=revision, **data), self.ctx)

    def test_module_to_socket_and_receipt_no_side_effects(self):
        bridge = host22.Bridge({}, self.base / "proof", check_only=True)
        server = self.listen(bridge)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        cfg = self.call("status")
        self.assertEqual(cfg["execution38"]["mode"], "check")
        job = self.ops.submit("maintenance22", "probe38", dict(revision=cfg["revision"], confirm=True))
        self.assertTrue(runtime22.execute(self.ops, "maintenance22", m, self.ctx))
        result = self.ops.poll(job)
        self.assertEqual(result["state"], "done")
        proof = result["result"]["test"]
        self.assertTrue(proof["verified"])
        self.assertTrue(proof["timer_active"])
        self.command.assert_called_once()
        self.assertEqual(self.command.call_args.args[0], ["/usr/bin/systemctl", "--no-pager", "show",
                         "media-nightly.timer", "--property=Id,LoadState,ActiveState"])
        self.assertFalse(self.command.call_args.kwargs["shell"])
        status = self.call("status")
        self.assertEqual(status["execution38"]["test"], proof)
        self.assertFalse(status["execution38"]["ready"])
        self.assertEqual(status["comparison"], [])
        self.assertEqual(status["runs"], [])
        self.assertEqual(status["revision"], cfg["revision"])
        with bridge.connect() as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM probes38").fetchone()[0], 1)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 0)
        self.assertFalse(m.media_allowed(self.ctx))
        with self.assertRaises(ValueError):
            self.call("activate")
        server.bridge = host22.Bridge({}, self.base / "proof", check_only=True)
        self.assertIsNone(self.call("status")["execution38"]["test"])
        self.adapter.assert_not_called()

    def test_closed_authority_replays_and_conflicting_hosts(self):
        with self.assertRaises(ValueError):
            host22.Bridge({"owner":"x"}, self.base / "proof", check_only=True)
        bridge = host22.Bridge({}, self.base / "proof", check_only=True)
        self.listen(bridge)
        cap = m.host(dict(op="status"))["execution38"]
        test = host38.request(cap)
        for modified in (dict(task="tdarr_video"), dict(fingerprint="foo"), dict(plan="other"),
                         dict(argv=["other"]), dict(op="replacement"), dict(nonce=None), dict(id="1"*64)):
            self.assertNotEqual(m.host(dict(test, **modified)).get("state"), "done")
        for kwargs in (dict(confirm=True, argv=[]),dict(confirm=1),{}):
            with self.assertRaises(ValueError):
                self.call("probe38", **kwargs)
        self.command.assert_not_called()
        receipt = m.host(test)
        self.assertEqual(receipt["state"], "done")
        self.assertEqual(m.host(test), receipt)
        self.assertEqual(m.host(host38.result_query(test)), receipt)
        self.command.assert_called_once()
        for bad in (dict(at=int(self.now-16)),dict(at=int(self.now+1)),dict(mode="host"),
                    dict(id="2"*64),dict(timer_active=1),dict(state="running")):
            with self.assertRaises(ValueError):
                host38.verify(cap, test, dict(receipt,**bad), self.now)
        self.adapter.assert_not_called()

    def test_unavailable_or_wrong_system_timer_does_not_count(self):
        self.listen(host22.Bridge({}, self.base / "proof", check_only=True))
        for output in ("", "Id=other.timer\nLoadState=loaded\nActiveState=active",
                       "Id=media-nightly.timer\nLoadState=loaded\nActiveState=failed"):
            self.command.return_value = Mock(stdout=output)
            with self.assertRaises(ValueError):
                self.call("probe38", confirm=True)
        self.assertIsNone(self.call("status")["execution38"]["test"])

    def test_receipt_must_survive_readback_and_match_the_current_plan(self):
        bridge = host22.Bridge({}, self.base / "proof", check_only=True)
        self.listen(bridge)
        self.call("probe38", confirm=True)
        self.now += 86401
        self.assertIsNone(self.call("status")["execution38"]["test"])
        self.call("probe38", confirm=True)
        self.call("configure", settings=dict(interval=15))
        self.assertIsNone(self.call("status")["execution38"]["test"])
        self.call("probe38", confirm=True)
        self.assertTrue(self.call("status")["execution38"]["test"]["verified"])
        def drop(req):
            return {} if req["op"]=="result" else m.host(req)
        self.ctx["host"]=drop
        with self.assertRaisesRegex(ValueError,"Prüfbeleg"):
            self.call("probe38", confirm=True)
        self.assertIsNone(self.call("status")["execution38"]["test"])
        self.adapter.assert_not_called()

    def test_observer_ownership_never_leaks_into_executor(self):
        def fake(path, req):
            if path==str(self.path):
                return {}
            self.assertIn(req["op"], ("ntfy35","night36","status"))
            return dict(owner="unexpected", night36=True)
        with patch.object(m,"_socket_request",side_effect=fake):
            self.assertEqual(m.host(dict(op="status")), dict(night36=True))
            self.assertTrue(m.host(dict(op="ntfy35")))
            self.assertTrue(m.host(dict(op="night36")))
            for op in ("result","execute","replacement"):
                self.assertEqual(m.host(dict(op=op)),{})

    def test_handoff_requires_comparison_timer_release_and_verified_host(self):
        task = media_plan36.preset()["tasks"][0]
        cfg = m.validate(dict(m.DEFAULTS,tasks=[task]))
        self.ops.put("schedule",cfg)
        evidence = dict(timer_active=True,backup=False,storage=False,snapraid=False,heavy_busy=False,
                        free_gib=250,last_ok=True,inflight=False,busy=[])
        locks=[self.base / name for name in ("backup","storage")]
        for f in locks:
            f.touch()
        settings = dict(approved=night36.approvals()[:1],execution38=True,owner=m.signature(cfg),locks=locks)
        bridge = host22.Bridge(settings, self.base / "jobs", lambda _:dict(evidence,timestamp=self.now))
        self.listen(bridge)
        m.tick(self.ctx)
        self.assertEqual(self.ops.get("timeline")["decisions"][task["id"]],"bereit")
        self.now += 1
        evidence["observed"] = {task["id"]:dict(night=str(self.day),at=self.now,decision="start")}
        m.tick(self.ctx)
        self.assertEqual(len(self.call("status")["comparison"]),1)
        self.adapter.assert_not_called()
        evidence.update(timer_active=False)
        with self.assertRaisesRegex(ValueError,"Prüfbeleg"):
            self.call("activate")
        evidence.update(timer_active=True)
        self.call("probe38",confirm=True)
        with self.assertRaisesRegex(ValueError,"Parallelvergleich"):
            self.call("activate")
        evidence.update(timer_active=False)
        self.assertTrue(self.call("status")["execution38"]["ready"])
        self.call("activate")
        for key in ("backup","storage","snapraid","timer_active","inflight"):
            evidence[key]=True
            m.tick(self.ctx)
            self.assertEqual(self.call("status")["runs"],[])
            evidence[key]=False
        self.adapter.assert_not_called()
        m.tick(self.ctx)
        for _ in range(50):
            m.tick(self.ctx)
            if self.call("status")["runs"][0]["state"]=="done":
                break
            time.sleep(.01)
        self.adapter.assert_called_once()
        self.assertEqual(self.adapter.call_args.args[0]["task"],task["id"])
        self.assertEqual(self.call("status")["runs"][0]["state"],"done")

    def test_distinct_paths_must_also_use_distinct_lock_files(self):
        one,two=self.base/"lock1",self.base/"lock2"
        one.touch()
        os.link(one,two)
        with self.assertRaises(ValueError),host22.guards([one,two]):
            self.fail("Duplicate lock admitted")
