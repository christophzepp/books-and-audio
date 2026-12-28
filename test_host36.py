"""Host bridge contract with temporary locks and journal. No real host commands."""
import datetime as dt
import fcntl
import json
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

import host22 as host


class MediaBridge(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.locks = [self.root / name for name in ("backup", "media")]
        for path in self.locks:
            path.touch()
        local = dt.datetime.now(ZoneInfo("Europe/Berlin"))
        self.day = str(local.date() - dt.timedelta(days=int(local.hour < 12)))
        self.now = int(time.time())
        self.enterContext(patch.object(host.time, "time", return_value=self.now))
        self.template = dict(kind="app", action="run", target="tdarr", resources=["disks"], params={})
        self.task = dict(id="video", template=self.template, max_minutes=15, adapter="media36")
        self.cfg = dict(locks=self.locks, approved=[self.task], owner="plan")
        self.proof = dict(timestamp=self.now, timer_active=False, busy=[], heavy_busy=False,
                          backup=False, storage=False, snapraid=False, inflight=False)
        self.job = host.digest([self.day, "video", 1])
        self.run = self.enterContext(patch.object(host.subprocess, "run"))
        self.run.return_value = self.receipt("done")
        self.counter = 0

    def receipt(self, state, exitcode=0):
        return Mock(returncode=exitcode, stdout=json.dumps(dict(id=self.job, state=state)).encode())

    def guards_held(self):
        held = []
        for path in self.locks:
            with path.open() as stream:
                try:
                    fcntl.flock(stream, fcntl.LOCK_NB | fcntl.LOCK_EX)
                except BlockingIOError:
                    held.append(path)
        return held

    def dispatch(self, **overrides):
        """Use the real authorization and ledger but execute the worker synchronously."""
        self.counter += 1
        self.probed = []

        def probe(cfg):
            self.probed.extend(self.guards_held())
            return self.proof.copy()

        bridge = host.Bridge(self.cfg, self.root / str(self.counter), probe)
        req = dict(op="execute", id=self.job, task=self.task["id"], fingerprint=host.digest(self.template),
                   night=self.day, attempt=1, minutes=10, plan="plan", before=self.now + 15,
                   deadline=self.now + 1800)
        req.update(overrides)
        with patch.object(host.threading, "Thread") as thread:
            result = bridge.dispatch(req)
            if not thread.called:
                self.assertEqual(result, {})
                return "rejected"
            self.assertEqual(result, {"state": "running"})
            thread.return_value.start.assert_called_once_with()
            worker = thread.call_args.kwargs
            worker["target"](*worker["args"])
            result = bridge.dispatch({"op": "result", "id": self.job})
            self.assertEqual(bridge.dispatch(req), result)
            self.assertEqual(thread.call_count, 1)
            return result["state"]

    def test_night_is_opt_in_and_takes_no_options(self):
        with patch("night_host36.snapshot", return_value={"timers": {}}) as collect:
            bridge = host.Bridge({}, self.root / "night", probe=Mock(side_effect=PermissionError))
            for enabled in (None, False, 1, "true", {}):
                bridge.cfg["night36"] = enabled
                self.assertIs(bridge.snapshot()["night36"], False)
                self.assertEqual(bridge.dispatch({"op": "night36"}), {})
            bridge.cfg["night36"] = True
            summary = bridge.snapshot()
            self.assertIs(summary["night36"], True)
            self.assertNotIn("timestamp", summary)
            self.assertNotIn("last_ok", summary)
            self.assertEqual(bridge.dispatch({"op": "night36", "unit": "other"}), {})
            collect.assert_not_called()
            self.assertEqual(bridge.dispatch({"op": "night36"}), {"timers": {}})
            collect.assert_called_once_with()

    def test_status_passes_only_summary_evidence(self):
        extra = dict(deferred={self.day: ["video"]}, phase_states={"video": "deferred"},
                     backup_finished=self.now - 20, media_finished=self.now - 5)
        cfg = dict(self.cfg, probe=["fixture"], guards=dict(backup="a", storage="b", snapraid="c"))
        raw = json.dumps(dict(self.proof, **extra, private="never returned"))
        with (patch.object(host, "call", side_effect=[raw, ""]), patch.object(host, "active", return_value=False),
              patch.object(host.shutil, "disk_usage", return_value=Mock(free=2**40))):
            result = host.status(cfg)
        self.assertEqual({key: result[key] for key in extra}, extra)
        self.assertNotIn("private", result)

    def test_adapter_list_comes_from_host_approvals_only(self):
        self.cfg["approved"].append(dict(id="other", template=self.template, max_minutes=15))
        bridge = host.Bridge(self.cfg, self.root / "approvals", probe=lambda _: {"media36_tasks": ["other"]})
        snapshot = bridge.dispatch({"op": "status"})
        self.assertEqual(snapshot["media36_tasks"], ["video"])
        self.assertEqual(set(snapshot["approved_tasks"]), {"video", "other"})

    def test_fixed_adapter_receives_only_approved_data_after_unlock(self):
        held = []

        def adapter(*args, **kwargs):
            held.extend(self.guards_held())
            return self.receipt("deferred")

        self.run.side_effect = adapter
        self.proof["backup_ok"] = "previous night"
        result = self.dispatch(template={"target": "other"}, argv=["other"], after_backup=True, backup_ok=self.day)
        self.assertEqual(result, "deferred")
        self.assertEqual(self.probed, self.locks)
        self.assertEqual(held, [])
        self.run.assert_called_once()
        args, kwargs = self.run.call_args
        self.assertEqual(args, (["/usr/bin/python3", "-ISB", "/usr/local/lib/books-audio/media_adapter36.py"],))
        self.assertFalse(kwargs["shell"])
        self.assertEqual(kwargs["timeout"], 690)
        self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
        self.assertEqual(json.loads(kwargs["input"]), dict(id=self.job, night=self.day, task="video",
                         template=self.template, minutes=10, deadline=self.now + 600, after_backup=False, backup_ok=""))

    def test_invalid_budget_or_missing_authority_never_launches(self):
        for key in ("before", "deadline"):
            for value in (None, True, float("inf"), float("nan"), "tomorrow"):
                self.assertEqual(self.dispatch(**{key: value}), "rejected")
            self.assertEqual(self.dispatch(**{key: self.now - 1}), "failed")
        for changes in (dict(minutes=16), dict(plan="other"), dict(fingerprint="invalid"), dict(task="other")):
            self.assertEqual(self.dispatch(**changes), "rejected")
        self.run.assert_not_called()

    def test_backup_must_have_finished_by_media_end(self):
        self.template["params"]["requires_backup_at_media_end"] = True
        self.proof.update(backup_ok=self.day, backup_finished=self.now - 20, media_finished=self.now - 10)
        fresh = self.proof
        for changes in (dict(backup_ok=""), dict(backup_finished=0), dict(backup_finished=self.now - 5),
                        dict(backup_finished=True), dict(media_finished=None), dict(media_finished=self.now + 1),
                        dict(timestamp=self.now - 61), dict(busy=["tdarr"]), dict(timer_active=True)):
            self.proof = dict(fresh, **changes)
            self.assertEqual(self.dispatch(backup_ok=self.day), "failed")
        self.run.assert_not_called()
        self.proof = dict(fresh, backup_finished=self.now - 10)
        self.task["after_backup"] = True
        self.assertEqual(self.dispatch(deadline=self.now + 90), "done")
        payload = json.loads(self.run.call_args.kwargs["input"])
        self.assertIs(payload["after_backup"], True)
        self.assertEqual(payload["backup_ok"], self.day)
        self.assertEqual(payload["deadline"], self.now + 90)
        self.assertEqual(self.run.call_args.kwargs["timeout"], 180)

    def test_playback_and_space_rechecked_at_dispatch(self):
        self.template["params"].update(playback=True, min_free_gib=240)
        proof = dict(self.proof, free_gib=240)
        for conflict in (dict(busy=["jellyfin"]), dict(busy=["audiobookshelf"]), dict(playback_busy=True),
                         dict(playback_busy=None), dict(free_gib=239), dict(free_gib=float("nan"))):
            self.proof = dict(proof, **conflict)
            self.assertEqual(self.dispatch(), "failed")
        self.run.assert_not_called()
        self.proof = proof
        self.assertEqual(self.dispatch(), "done")

    def test_only_the_approved_neutarr_handoff_can_reconcile_on_low_space(self):
        self.task["id"] = "neutarr_handoff"
        self.job = host.digest([self.day, self.task["id"], 1])
        self.run.return_value = self.receipt("done")
        self.template.update(target="neutarr", action="check", params=dict(phase="handoff"))
        self.proof["free_gib"] = 1
        self.assertEqual(self.dispatch(), "done")
        self.task.pop("adapter")
        self.task.update(argv=["/fixture/generic"], verify=["/fixture/verify"])
        self.assertEqual(self.dispatch(), "failed")
        self.task["adapter"] = "media36"
        self.template["action"] = "run"
        self.assertEqual(self.dispatch(), "failed")
        self.run.assert_called_once()

    def test_only_exact_receipt_and_successful_exit_are_evidence(self):
        for state in ("unknown", "done", "failed", "deferred"):
            self.run.return_value = self.receipt(state)
            self.assertEqual(self.dispatch(), state)
        wire = self.receipt("done").stdout
        self.run.return_value = self.receipt("done", exitcode=1)
        self.assertEqual(self.dispatch(), "unknown")
        for invalid in (b"", b"not-json", wire + wire, wire.replace(self.job.encode(), b"a" * 64),
                        wire.replace(b"done", b"ready"), wire[:-1] + b',"state":"failed"}',
                        wire[:-1] + b',"other":1}'):
            self.run.return_value = Mock(returncode=0, stdout=invalid)
            self.assertEqual(self.dispatch(), "unknown")
        self.run.side_effect = subprocess.TimeoutExpired("fixture", 1)
        self.assertEqual(self.dispatch(), "unknown")

    def test_generic_program_and_verification_stay_guarded(self):
        self.task.pop("adapter")
        self.task.update(argv=["/fixture/generic"], verify=["/fixture/verify"])
        calls = []

        def program(args, **kwargs):
            calls.append((args, self.guards_held()))
            return Mock(returncode=0, stdout="")

        self.run.side_effect = program
        self.assertEqual(self.dispatch(adapter="media36"), "done")
        self.assertEqual(calls, [(self.task["argv"], self.locks), (self.task["verify"], self.locks)])
