"""Late receipts cannot clear other runs, failed units or unconfirmed work."""
import datetime as dt
import hashlib
import json
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo
import host_probe22 as probe
import night_host36 as view

ZONE = ZoneInfo("Europe/Berlin")
PATH = "/var/lib/media-nightly/active.json"


class Recovery(unittest.TestCase):
    def setUp(self):
        start = dt.datetime(2026, 12, 30, 22, tzinfo=ZONE)
        self.now = start.timestamp() + 21 * 3600
        self.night = str(start.date())
        def iso(seconds):
            return (start + dt.timedelta(seconds=seconds)).isoformat()

        self.report = dict(schema=1, run_id="previous", status="blocked", started=iso(0),
                           finished=iso(7200), phases=[
            dict(name=("tdarr_video" if i == 2 else "scan" + str(i)),
                 status="deferred_tdarr" if i == 2 else "completed",
                 may_be_running=False, started=iso(i*2), finished=iso(i*2+1)) for i in range(16)
        ] + [dict(name="jellyfin_intros", status="blocked", reason="checkpoint_blocked",
                  may_be_running=False, started=iso(7199))])
        self.proof = dict(schema=1, verified=True, checked=int(self.now)-5, run_id="previous",
                          invocation="a"*32, results={
            name: dict(id=(f"{i:032x}" if i < 4 else i), state="completed", may_be_running=False,
                       started=self.now-3000+i*120, finished=self.now-2990+i*120)
            for i, name in enumerate(probe.RECOVERY_TASKS)})
        self.bind()
        self.unit = dict(LoadState="loaded", Result="success", ActiveState="inactive", ExecMainStatus="0")
        self.store = {"resources":dict(timestamp=self.now, busy=[], heavy_busy=False),
                      PATH:self.report, probe.RECOVERY:self.proof}

    def bind(self):
        self.proof["journal"] = hashlib.sha256(json.dumps(self.report, sort_keys=True).encode()).hexdigest()

    def status(self):
        def read(k):
            if k not in self.store:
                raise FileNotFoundError()
            return self.store[k]
        return probe.snapshot(dict(resources="resources", night_report=PATH), self.now,
                              read=read, unit=lambda _:self.unit)

    def shown(self):
        with patch.object(view.time, "time", return_value=self.now):
            return view.protected_sample(lambda k: json.dumps(self.store.get(k, {})))["last"]

    def test_receipt_only_credits_previous_night(self):
        s=self.status()
        self.assertTrue(s["last_ok"])
        self.assertFalse(s["inflight"])
        self.assertEqual(len(s["completed"][self.night]),24)
        self.assertEqual(s["deferred"],{self.night:["tdarr_video"]})
        self.assertFalse(s["phase_states"])
        self.assertNotIn("media_finished",s)
        self.assertEqual(self.shown()["reason"],"verified_catchup")
        self.assertEqual(self.report["status"],"blocked")

    def test_absent_truncated_unconfirmed_or_stale(self):
        for i in range(9):
            name=probe.RECOVERY_TASKS[i]
            rows=self.proof["results"]
            old=rows.pop(name)
            self.assertFalse(self.status()["last_ok"])
            self.assertEqual(self.shown()["status"],"blocked")
            for edit in (dict(may_be_running=True),dict(state="failed"),dict(finished=self.now+5),
                         dict(started=1,finished=2),dict(id=None)):
                rows[name]=dict(old,**edit)
                self.assertFalse(self.status()["last_ok"])
                self.assertEqual(self.shown()["status"],"blocked")
            rows[name]=old
        self.store.pop(probe.RECOVERY)
        self.assertFalse(self.status()["last_ok"])
        self.assertEqual(self.shown()["status"],"blocked")

    def test_new_failure_and_changed_journal(self):
        for edit in (dict(run_id="other"),dict(status="blocked_inflight"),dict(finished="2026-12-31T01:01:03+01:00")):
            with patch.dict(self.report,edit):
                self.assertFalse(self.status()["last_ok"])
                self.assertNotEqual(self.shown()["reason"],"verified_catchup")
        self.report["phases"][-1]["receipt"]={"state":"submission_intent"}
        self.bind()
        self.assertFalse(self.status()["last_ok"])

    def test_other_job_or_newer_service_failure(self):
        for edit in (dict(Result="exit-code"),dict(ActiveState="failed"),dict(ActiveState="active"),
                     dict(ExecMainStatus="1"),dict(ExecMainStatus="2")):
            with patch.dict(self.unit,edit):
                self.assertFalse(self.status()["last_ok"])
        self.store["/var/lib/media-nightly/neutarr-2026-12-31.json"] = dict(
            night="2026-12-31", evening=dict(status="running"))
        self.assertFalse(self.status()["last_ok"])

    def test_evening_verification_keeps_earlier_work_and_later_run_separate(self):
        self.now += 3600
        self.store["resources"]["timestamp"] = self.now
        self.proof["checked"] = int(self.now) - 5
        self.store["/var/lib/media-nightly/neutarr-2026-12-31.json"] = dict(
            night="2026-12-31", evening=dict(status="completed", open_jobs=[]))
        result = self.status()
        self.assertTrue(result["last_ok"])
        self.assertEqual(result["completed"]["2026-12-31"], ["neutarr_evening"])
        self.assertEqual(self.shown()["reason"], "verified_catchup")
        with patch.dict(self.proof["results"]["chaptarr_files"], finished=self.now - 10):
            self.assertFalse(self.status()["last_ok"])
            self.assertEqual(self.shown()["status"], "blocked")
        self.now += 7200
        self.store["resources"]["timestamp"] = self.now
        self.proof["checked"] = int(self.now)
        self.assertFalse(self.status()["last_ok"])
        self.assertEqual(self.shown()["status"], "blocked")

    def test_retained_exit_only_matches_original_invocation(self):
        self.unit.update(ExecMainStatus="1", InvocationID=self.proof["invocation"],
                         ExecMainStartTimestamp=self.report["started"],ExecMainExitTimestamp=self.report["finished"])
        self.assertTrue(self.status()["last_ok"])
        self.unit["InvocationID"]="b"*32
        self.assertFalse(self.status()["last_ok"])
