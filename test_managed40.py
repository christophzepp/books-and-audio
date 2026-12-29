"""Plan 40 contract tests with real SQLite, local files and no external delivery."""
import datetime as dt
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import Mock, call, patch
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet

import maintenance22 as maintenance
import managed40 as plan
from operations22 import Operations, digest


MEDIA = "media-nightly"
BACKUP = "stacks-backup"
SNAP = "snapraid-guard"
RETRY = "storage-maintenance-retry"
TIMES = {
    MEDIA: ["19:45", "22:00"],
    BACKUP: ["01:30"],
    SNAP: ["04:00"],
    RETRY: [f"{i // 60:02}:{i % 60:02}" for i in range(255, 406, 15)],
}
ZONE = ZoneInfo("Europe/Berlin")


def receipt(now, paused=False):
    """The host submits four fixed calendars. Only the backup is persistent."""
    today = dt.datetime.fromtimestamp(now, ZONE).date()
    jobs = {}
    for key, times in TIMES.items():
        enabled = key != MEDIA or not paused
        upcoming = min(ts for day in (today, today + dt.timedelta(days=1))
                       for t in times if (ts := int(dt.datetime.combine(
                           day, dt.time.fromisoformat(t), ZONE).timestamp())) > now)
        jobs[key] = dict(enabled=enabled, persistent=key == BACKUP, next=upcoming if enabled else 0,
                         status="idle", last_slot="", times=times.copy())
    return dict(schema=1, active=True, updated=now, error="", jobs=jobs)


class Managed(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.now = int(dt.datetime(2026, 12, 29, 22, 0, tzinfo=ZONE).timestamp())
        self.cfg = dict(maintenance.DEFAULTS, mode="active")
        self.request = self.base / "control" / "plan40.json"
        self.request.parent.mkdir(mode=0o700)
        self.proof = self.base / "receipt.json"
        self.enterContext(patch.object(plan, "REQUEST", self.request))
        self.enterContext(patch.object(plan, "RECEIPT", self.proof))
        self.enterContext(patch.dict(os.environ, BA40_PLAN="host",
                                     BA22_HOST_SOCKET="observer", BA38_EXEC_SOCKET="executor"))
        self.socket = self.enterContext(patch.object(maintenance, "_socket_request", return_value={}))
        self.delivery = self.enterContext(patch("reports22.deliver"))
        self.ops = Operations(self.base / "app", Fernet.generate_key(), lambda: self.now)
        self.ops.put("schedule", self.cfg)
        self.ctx = dict(ops=self.ops)
        # macOS and unprivileged Linux runs cannot create UID 0 receipts.
        self.reader = plan.read
        self.enterContext(patch.object(plan, "read", self.read))

    def read(self, now=None, cfg=None):
        return self.reader(self.now if now is None else now,
                           self.cfg if cfg is None else cfg, uid=os.geteuid())

    def publish(self, data=None):
        self.proof.write_text(json.dumps(receipt(self.now) if data is None else data))
        self.proof.chmod(0o640)

    def invoke(self, action, **params):
        payload = dict(revision=digest(self.ops.get("schedule")))
        payload.update(params)
        return maintenance.handle(action, payload, self.ctx)

    def notices(self):
        with self.ops.transaction(False) as con:
            return [tuple(row) for row in con.execute("SELECT k,level FROM notices ORDER BY seq")]

    def test_request_idempotent_limited_and_atomic(self):
        plan.write(self.cfg)
        self.assertEqual(stat.S_IMODE(self.request.stat().st_mode), 0o600)
        expected = dict(schema=1, active=True, jobs={k: True for k in TIMES})
        self.assertEqual(json.loads(self.request.read_bytes()), expected)
        with patch.object(plan.os, "replace") as replace:
            plan.write(dict(self.cfg, reports={"channels": ["hidden"]}))
            replace.assert_not_called()
            replace.side_effect = OSError("no space")
            with self.assertRaises(OSError):
                plan.write(dict(self.cfg, paused=True))
        self.assertEqual(json.loads(self.request.read_bytes()), expected)
        self.assertEqual(list(self.request.parent.iterdir()), [self.request])
        for bad in (dict(mode="compare"), dict(paused=1), dict(zone="UTC")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                plan.write(dict(self.cfg, **bad))
        self.assertEqual(json.loads(self.request.read_bytes()), expected)

    def test_request_rejects_writable_directory_and_untrusted_targets(self):
        self.request.parent.chmod(0o750)
        with self.assertRaises(ValueError):
            plan.write(self.cfg)
        self.request.parent.chmod(0o700)
        victim = self.base / "other"
        victim.write_bytes(b"keep")
        victim.chmod(0o600)
        for link in (self.request.symlink_to, self.request.hardlink_to):
            link(victim)
            with self.assertRaises(ValueError):
                plan.write(self.cfg)
            self.request.unlink()
            self.assertEqual(victim.read_bytes(), b"keep")
        self.request.write_bytes(b"keep")
        self.request.chmod(0o644)
        with self.assertRaises(ValueError):
            plan.write(self.cfg)
        self.assertEqual(self.request.read_bytes(), b"keep")

    def test_receipt_must_be_current_local_private_and_single_link(self):
        offline = dict(ready=False, connected=False, active=False, updated=0, jobs={}, error="offline")
        self.assertEqual(self.read(), offline)
        self.publish()
        self.assertTrue(self.read(self.now + 75)["ready"])
        for at in (self.now - 1, self.now + 76):
            self.assertEqual(self.read(at), offline)
        self.assertEqual(self.reader(self.now, self.cfg, uid=os.geteuid() + 1), offline)
        self.proof.chmod(0o660)
        self.assertEqual(self.read(), offline)
        self.proof.chmod(0o640)
        target = self.proof.rename(self.base / "source")
        for link in (self.proof.symlink_to, self.proof.hardlink_to):
            link(target)
            self.assertEqual(self.read(), offline)
            self.proof.unlink()
        for bad in (b"", b"{", b"\xff", target.read_bytes() + b" " * 8192):
            self.proof.write_bytes(bad)
            self.assertEqual(self.read(), offline)

    def test_receipt_requires_all_four_and_typed_job_metadata(self):
        valid = receipt(self.now)
        invalid = [dict(valid, schema=2), dict(valid, updated=float(self.now)),
                   dict(valid, active=1), dict(valid, jobs={}), dict(valid, error=True),
                   dict(valid, jobs=dict(valid["jobs"], extra={}))]
        for fields in (dict(enabled=1), dict(next=False), dict(persistent=True), dict(status="ok"),
                       dict(times=[]), dict(times=["24:00"]), dict(times=["00:60"]),
                       dict(times=[False]), dict(times=["12:00"] * 31), dict(last_slot="unknown")):
            data = receipt(self.now)
            data["jobs"][MEDIA].update(fields)
            invalid.append(data)
        for index, bad in enumerate(invalid):
            with self.subTest(index=index):
                self.publish(bad)
                self.assertFalse(self.read()["connected"])
        data = receipt(self.now)
        data["jobs"][BACKUP]["persistent"] = False
        self.publish(data)
        self.assertFalse(self.read()["connected"])

    def test_host_error_is_sanitized_and_unconfirmed_changes_are_pending(self):
        data = receipt(self.now)
        data["error"] = "private host diagnostics"
        data["jobs"][SNAP]["internal"] = "private details"
        self.publish(data)
        result = self.read()
        self.assertTrue(result["connected"])
        self.assertFalse(result["ready"])
        self.assertEqual(result["error"], "host")
        self.assertNotIn("private", json.dumps(result))
        for bad in (dict(data, error="", active=False), receipt(self.now, paused=True)):
            self.publish(bad)
            self.assertEqual(self.read()["error"], "pending")
        data = receipt(self.now)
        data["jobs"][SNAP].update(enabled=False, next=0)
        self.publish(data)
        self.assertFalse(self.read()["ready"])

    def test_pause_resume_require_confirmation_and_preserve_protected_jobs(self):
        self.publish()
        old_revision = digest(self.cfg)
        self.assertEqual(self.invoke("pause"), {"ok": True})
        paused = dict(self.cfg, paused=True)
        self.assertEqual(self.ops.get("schedule"), paused)
        self.assertEqual(json.loads(self.request.read_bytes())["jobs"],
                         {MEDIA: False, BACKUP: True, SNAP: True, RETRY: True})
        self.assertEqual(self.invoke("status")["managed40"]["error"], "pending")
        self.publish(receipt(self.now, paused=True))
        state = self.invoke("status")
        self.assertTrue(state["managed40"]["ready"])
        self.assertIsNone(state["execution38"])
        with self.assertRaises(ValueError):
            self.invoke("resume", revision=old_revision)
        self.assertEqual(self.ops.get("schedule"), paused)
        self.invoke("resume")
        self.assertEqual(self.ops.get("schedule"), self.cfg)
        self.assertEqual(json.loads(self.request.read_bytes())["jobs"], {k: True for k in TIMES})
        self.assertFalse(self.invoke("status")["managed40"]["ready"])
        self.publish()
        self.assertTrue(self.invoke("status")["managed40"]["ready"])
        self.assertTrue(all(c.args[1] == {"op": "status"} for c in self.socket.call_args_list))

    def test_failed_publication_does_not_commit_pause_or_resume(self):
        plan.write(self.cfg)
        for action in ("pause", "resume"):
            before = self.ops.get("schedule")
            original = self.request.read_bytes()
            with patch.object(plan.os, "replace", side_effect=OSError("no space")):
                with self.assertRaises(OSError):
                    self.invoke(action)
            self.assertEqual(self.ops.get("schedule"), before)
            self.assertEqual(self.request.read_bytes(), original)
            self.invoke(action)
            self.assertEqual(self.ops.get("schedule")["paused"], action == "pause")

    def test_concurrent_worker_cannot_republish_an_older_schedule(self):
        write = plan.write
        publications = []

        def during_pause(cfg):
            publications.append(cfg["paused"])
            if len(publications) == 1:
                # The worker still sees the previous committed state here.
                self.assertFalse(self.ops.get("schedule")["paused"])
                maintenance.tick(self.ctx)
            write(cfg)

        with patch.object(plan, "write", side_effect=during_pause):
            self.invoke("pause")
            self.delivery.assert_not_called()
            self.assertEqual(publications, [True])
            maintenance.tick(self.ctx)
            self.assertEqual(publications, [True, True])
        self.assertFalse(json.loads(self.request.read_bytes())["jobs"][MEDIA])

    def test_worker_locks_before_reading_schedule_and_releases_after_failure(self):
        get = self.ops.get
        seen = []

        def overlap(key, *args, **kwargs):
            if key == "schedule" and not seen:
                seen.append(key)
                with self.assertRaisesRegex(ValueError, "gerade aktualisiert"):
                    self.invoke("pause")
            return get(key, *args, **kwargs)

        with patch.object(self.ops, "get", side_effect=overlap), patch.object(plan, "write", side_effect=OSError):
            with self.assertRaises(OSError):
                maintenance.tick(self.ctx)
        self.assertEqual(seen, ["schedule"])
        self.invoke("pause")
        self.assertTrue(self.ops.get("schedule")["paused"])

    def test_status_never_reuses_obsolete_host_timers(self):
        stale = {k: dict(active=True, persistent=False, times=["12:00"])
                 for k in ("media", "backup", "snapraid", "storage")}
        evidence = dict(timestamp=self.now, version=1, timers=dict(stale, unrelated={"active": True}))
        self.ctx["host"] = Mock(side_effect=lambda req: evidence if req["op"] == "night36" else {"night36": True})
        self.publish()
        inventory = plan.inventory(evidence, self.read())
        self.assertEqual(inventory["timers"]["media"]["times"], TIMES[MEDIA])
        self.assertTrue(inventory["timers"]["backup"]["persistent"])
        self.assertEqual(evidence["timers"]["media"]["times"], ["12:00"])
        self.now += 76
        evidence["timestamp"] = self.now
        inventory = plan.inventory(evidence, self.read())
        self.assertEqual(inventory["timers"], {"unrelated": {"active": True}})
        state = self.invoke("status")
        self.assertFalse(state["managed40"]["connected"])
        self.assertIsNone(state["execution38"])
        self.assertEqual({row["id"]: row["state"] for row in state["night36"]["actual"] if row["id"] in stale},
                         {key: "unavailable" for key in stale})

    def test_do_not_replay_even_when_host_is_offline_or_job_is_running(self):
        with patch.object(maintenance, "inspect", side_effect=AssertionError("legacy scheduler")):
            maintenance.tick(self.ctx)
            for status in ("pending", "started", "running", "running", "done"):
                data = receipt(self.now)
                data["jobs"][MEDIA].update(status=status, last_slot="2026-12-29T22:00")
                self.publish(data)
                maintenance.tick(self.ctx)
        self.socket.assert_not_called()
        self.assertEqual(self.delivery.call_count, 6)
        self.assertEqual(self.notices(), [])
        with self.ops.transaction(False) as con:
            for table in ("runs", "comparisons"):
                self.assertEqual(con.execute("SELECT COUNT(*) FROM " + table).fetchone()[0], 0)

    def test_stale_clock_alerts_only_after_grace_and_recovers_once(self):
        self.publish()
        self.now += 76
        maintenance.tick(self.ctx)
        self.now += 119
        maintenance.tick(self.ctx)
        self.assertEqual(self.notices(), [])
        self.now += 1
        for _ in range(2):
            maintenance.tick(self.ctx)
        self.assertEqual(self.notices(), [("plan40.connection", "critical")])
        self.publish()
        for _ in range(2):
            maintenance.tick(self.ctx)
        self.assertEqual(self.notices(), [("plan40.connection", "critical"), ("plan40.connection", "recovered")])
        self.assertEqual(self.ops.get("plan40.offline"), 0)
        self.socket.assert_not_called()

    def test_failed_or_skipped_jobs_deduplicate_and_only_done_recovers(self):
        data = receipt(self.now)
        expected = []
        for key, status, slot in ((MEDIA, "skipped", "2026-12-29T22:00"), (BACKUP, "failed", "2026-12-29T01:30")):
            data["jobs"][key].update(status=status, last_slot=slot)
            expected.append(("plan40." + key, "critical"))
        self.publish(data)
        for _ in range(2):
            maintenance.tick(self.ctx)
        self.assertCountEqual(self.notices(), expected)
        for status in ("running", "done", "done"):
            data["jobs"][MEDIA]["status"] = status
            self.publish(data)
            maintenance.tick(self.ctx)
            if status == "running":
                self.assertCountEqual(self.notices(), expected)
        self.assertCountEqual(self.notices(), expected + [("plan40." + MEDIA, "recovered")])
        self.socket.assert_not_called()

    def test_missing_executor_cannot_route_automatic_actions_to_legacy_observer(self):
        self.socket.return_value = {"night36": True, "owner": "legacy", "resources40": True}
        with patch.dict(os.environ, BA38_EXEC_SOCKET=""):
            for op in ("execute", "replacement", "result", "probe"):
                self.assertEqual(maintenance.host({"op": op}), {})
            self.assertEqual(maintenance.host({"op": "status", "command": "execute"}), {})
            self.socket.assert_not_called()
            self.assertEqual(maintenance.host({"op": "status"}), {"night36": True})
            self.socket.assert_called_once_with("observer", {"op": "status"})
            with patch.dict(os.environ, BA40_PLAN=""):
                self.assertEqual(maintenance.host({"op": "status"}), self.socket.return_value)

    def test_legacy_controls_blocked_and_only_resources_are_trusted(self):
        for action in ("probe38", "retry", "skip", "compare", "activate", "preset36", "configure", "restore"):
            with self.subTest(action=action), self.assertRaises(ValueError):
                self.invoke(action)
        self.assertEqual(self.ops.get("schedule"), self.cfg)
        self.assertFalse(self.request.exists())
        self.socket.reset_mock()
        for op in ("execute", "result", "probe", "replacement"):
            self.assertEqual(maintenance.host(dict(op=op)), {})
        self.socket.assert_not_called()
        self.socket.side_effect = [{"night36": True, "owner": "legacy"}, {"owner": "invalid"}]
        self.assertEqual(maintenance.host({"op": "status"}), {"night36": True})
        self.socket.side_effect = [{"night36": True}, {"resources40": True, "busy": ["a"]}]
        self.assertEqual(maintenance.host({"op": "status"}), {"night36": True, "resources40": True, "busy": ["a"]})
        self.socket.side_effect = [{"ok": 1}, {"ok": 2}]
        for i, op in enumerate(("night36", "ntfy35"), 1):
            self.assertEqual(maintenance.host({"op": op}), {"ok": i})
        self.assertEqual(self.socket.call_args_list[-2:],
                         [call("observer", {"op": "night36"}), call("observer", {"op": "ntfy35"})])


if __name__ == "__main__":
    unittest.main()
