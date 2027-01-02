"""Isolated journal, plan, scheduling and receipt checks. No external commands."""
import datetime as dt
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock
import uuid

import maintenance22
import managed40
import media_plan36
import night65
import night65_host as native
from operations22 import digest

BASE = dt.datetime(2027, 1, 2, 22, tzinfo=native.ZONE).timestamp()


def iso(t):
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).isoformat()


def completed(at=BASE, duration=60):
    return dict(name="sportarr_files", started=iso(at), finished=iso(at + duration), status="completed",
                may_be_running=False, receipt=dict(may_be_running=False, state="Completed", task_id=42))


class Learning(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def record(self, day, duration=60, valid=True):
        ident = str(uuid.uuid4())
        at = BASE - day * 86400
        p = completed(at, duration)
        if not valid:
            p["receipt"] = {}
        doc = dict(schema=1, run_id=ident, started=iso(at), finished=iso(at+duration+15),
                   status="completed_with_deferrals", phases=[p])
        path = self.base / ("run-" + ident + ".json")
        path.write_text(json.dumps(doc))
        path.chmod(0o600)
        return path

    def test_only_confirmed_past_unique_slots(self):
        for day in range(1, 6):
            self.record(day, day*10)
        self.record(7, valid=False)
        self.record(0)
        self.record(6)
        self.record(6)
        self.record(8).chmod(0o666)
        link = self.base / ("run-" + str(uuid.uuid4()) + ".json")
        link.symlink_to(self.record(40))
        history = native.history(self.base, BASE, os.geteuid())
        self.assertEqual(history, {"sportarr_files": dict(n=5, seconds=40, reserve=108)})

    def test_dynamic_reserves_keep_hard_limits_and_initial_hour(self):
        stats = {"jellyfin_library": native.estimate([12, 13, 14])}
        self.assertEqual(native.library_initial(0, 5300, stats), 3600)
        stats["jellyfin_library"] = native.estimate([3600]*4)
        self.assertEqual(native.library_initial(0, 5300, stats), 4380)
        self.assertEqual(native.library_initial(0, 3900, stats), 3900)
        self.assertEqual(native.reserve("jellyfin_library", stats, 300, 30), 1800)
        stats["jellyfin_library"]["n"] = 2
        self.assertEqual(native.reserve("jellyfin_library", stats, 300, 90), 300)
        self.assertEqual(native.library_initial(0, 5300, stats), 5300)

    def test_finished_wrapper_alone_is_not_success(self):
        phase = completed()
        now = BASE + 61
        self.assertTrue(native.verified(phase, now))
        self.assertFalse(native.verified(phase, BASE))
        for bad in ({}, {"state":"Completed"}, dict(phase["receipt"], may_be_running=True)):
            self.assertFalse(native.verified(dict(phase, receipt=bad), now))
        phase["receipt"]["state"] = "Failed"
        self.assertEqual(native.outcome(phase, now)["state"], "unverified")
        phase.update(status="blocked", reason="deadline_exceeded", may_be_running=True)
        self.assertEqual(native.outcome(phase, now)["state"], "uncertain")
        self.assertEqual(native.outcome(phase, now)["cause"], "budget")

    def test_service_results_are_correlated(self):
        p = completed()
        p["name"] = "jellyfin_library"
        result = dict(Id="task", Key="RefreshLibrary", Status="Completed",
                      StartTimeUtc=iso(BASE), EndTimeUtc=iso(BASE+58))
        p["receipt"].update(key="RefreshLibrary", mode="submitted", terminal_status="Completed",
                            result=result, task_id="task")
        self.assertTrue(native.verified(p, BASE+61))
        for key, value in (("Status","Failed"), ("Id","other"), ("StartTimeUtc",iso(BASE-50))):
            self.assertFalse(native.verified(dict(p, receipt=dict(p["receipt"], result=dict(result, **{key:value}))), BASE+61))
        p.update(name="tdarr_video", receipt=dict(schema=1, request_id="job", status="completed",
                                                 idle=True, may_be_running=False, failed=0))
        self.assertTrue(native.verified(p, BASE+61))
        p["receipt"]["failed"] = 1
        self.assertFalse(native.verified(p, BASE+61))

    def test_stop_or_elapsed_cutoff_blocks_rechecks(self):
        now=[0]
        def wait(stop=False):
            return native.wait_clear(lambda: now[0] >= 30, until=45, stopped=lambda:stop,
                                     now=lambda:now[0], sleep=lambda s: now.__setitem__(0, now[0]+s))
        self.assertEqual(wait(), (True, 2))
        self.assertFalse(wait(True)[0])
        now[0] = 45
        self.assertFalse(wait()[0])

    def test_lidarr_requires_explicit_negative_evidence(self):
        proof=dict(state="deferred_lidarr_external_search", stage="lidarr_rescan", command_id=None,
                   submission_intent=False, dispatch_attempted=False, may_be_running=False)
        self.assertTrue(native.retry_lidarr(proof))
        for key in proof:
            self.assertFalse(native.retry_lidarr({k:v for k,v in proof.items() if k != key}))
        for key in ("command_id", "dispatch_attempted", "submitted", "inflight", "may_be_running"):
            self.assertFalse(native.retry_lidarr(dict(proof, **{key: True})))

    def test_graph_is_additive_and_uses_verified_receipts(self):
        self.assertEqual(tuple(t["id"] for t in media_plan36.preset()["tasks"])[2:-1], native.ORDER)
        edge = ["sportarr_files","jellyfin_library"]
        for invalid in ([edge,edge],[edge[::-1]], [["ta_metadata","tdarr_video"]],
                        [["stacks-backup","sonarr_files"]], [["ta_metadata"]], [["ta_metadata","ta_metadata"]]):
            with self.assertRaises(ValueError):
                native.edges(invalid)
        self.assertEqual(native.missing(edge[1],[edge],[completed()],BASE+70), [])
        self.assertEqual(native.missing(edge[1],[edge],[dict(completed(),receipt={})],BASE+70), [edge[0]])
        books = [("readarr_files",), ("bookorbit_books",)]
        self.assertEqual(native.movable(books,[("jellyfin_intros",),*books],
                                       [["jellyfin_intros","bookorbit_books"]]), books[:1])


class Plan(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(managed40, "REQUEST", self.base/"plan40.json"))
        self.enterContext(patch.dict(os.environ, BA40_PLAN="host"))
        self.enterContext(patch.object(managed40, "read", return_value={"ready":True}))
        self.cfg = dict(maintenance22.DEFAULTS, mode="active")
        managed40.write(self.cfg)
        self.facts = dict(started=BASE-86400, stats={}, phases={}, applied=None)
        self.snapshot = dict(resources40=True,timestamp=BASE,night65=self.facts)
        self.ctx=dict(ops=Mock(clock=lambda: BASE, get=lambda k:self.cfg),host=lambda _:self.snapshot)
        self.payload = dict(revision=digest(self.cfg), version=digest([]),edges=[["ta_metadata","ta_thumbnails"]])

    def test_durable_no_replay_no_timer_changes(self):
        before=managed40.REQUEST.read_bytes()
        night65.save(self.ctx,self.cfg,self.payload)
        self.assertEqual(managed40.REQUEST.read_bytes(), before)
        self.assertEqual((self.base/"night65.json").stat().st_mode & 0o777, 0o600)
        with self.assertRaises(ValueError):
            night65.save(self.ctx,self.cfg,self.payload)
        view=night65.view(self.ctx,self.cfg,self.snapshot,{"ready":True})
        self.assertEqual(view["edges"],self.payload["edges"])
        self.assertTrue(view["pending"])

    def test_refuse_unsafe_policy_file_stale_and_nonhost(self):
        self.snapshot["timestamp"] -= 70
        with self.assertRaises(ValueError):
            night65.save(self.ctx,self.cfg,self.payload)
        self.snapshot["timestamp"] = BASE
        (self.base/"night65.json").symlink_to(managed40.REQUEST)
        with self.assertRaises(OSError):
            night65.save(self.ctx,self.cfg,self.payload)
        with patch.dict(os.environ,BA40_PLAN=""), self.assertRaises(ValueError):
            night65.save(self.ctx,self.cfg,self.payload)
        self.assertIsNone(night65.view(self.ctx,self.cfg,self.snapshot,None))

    def test_api_checks_both_revisions_and_rejects_program_fields(self):
        state = (self.cfg, None, self.snapshot, [], [], {})
        with patch.object(maintenance22, "inspect", return_value=state):
            for change in (dict(revision="wrong"), dict(version="wrong"), dict(command="unsupported")):
                with self.assertRaises(ValueError):
                    maintenance22.handle("dependencies65", dict(self.payload, **change), self.ctx)
            self.assertFalse((self.base/"night65.json").exists())
            self.assertEqual(maintenance22.handle("dependencies65", self.payload, self.ctx), dict(ok=True))

    def test_blocked_task_does_not_predict_a_continuation(self):
        self.facts.update(started=BASE, phases={"ta_metadata":dict(state="uncertain", cause="transport")})
        result = night65.forecast(BASE+30, self.facts, [])
        self.assertTrue(result["stopped"])
        self.assertIsNone(result["eta"])
        self.assertFalse(any("begin" in row for row in result["rows"]))

    def test_running_night_keeps_its_snapshot(self):
        self.facts.update(started=BASE, phases={"ta_metadata":dict(state="deferred", cause="budget")},
                          stats={k:native.estimate([5]*4) for k in native.ORDER}, applied=[])
        result = night65.forecast(BASE+30, self.facts, self.payload["edges"])
        self.assertTrue(result["pending"])
        self.assertEqual(result["risks"], ["ta_metadata"])
        self.assertEqual(result["rows"][1]["begin"], BASE+30)

    def test_forecast_warnings_elapsed_and_no_carry_over(self):
        self.facts.update(stats={k:native.estimate([5]*4) for k in native.ORDER},
                          phases={"ta_metadata":dict(state="verified",started=BASE-86400, finished=BASE-86390)})
        tomorrow=night65.forecast(BASE-100,self.facts,[])
        self.assertEqual(tomorrow["eta"],BASE+25*5)
        self.assertFalse(tomorrow["risks"])
        self.facts.update(started=BASE,phases={"ta_metadata":dict(state="deferred", cause="storage")})
        current=night65.forecast(BASE+30,self.facts,[["ta_metadata","ta_thumbnails"]])
        self.assertEqual(current["risks"],["ta_metadata","ta_thumbnails"])
        self.assertIn("Kopia",current["rows"][0]["cause"])
        self.assertIn("tdarr_video",night65.forecast(BASE+4500,self.facts,[])["risks"])

    def test_berlin_dst_windows(self):
        for date,hours in ((dt.date(2027,3,27),4.5),(dt.date(2027,10,30),6.5)):
            instant=dt.datetime.combine(date,dt.time(22),native.ZONE).timestamp()
            view=night65.forecast(instant,self.facts,[])
            self.assertEqual(view["deadline"]-view["start"],hours*3600)
