"""Private, read-only host fixtures. No live services, secrets, file scans or message sends."""
import contextlib
import datetime as dt
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch, Mock
from cryptography.fernet import Fernet
import diagnosis69
import maintenance22 as m
import managed40
import night65
import night69 as n
import ntfy35
import problems68 as p
import server67
from operations22 import Operations, digest


class Night(unittest.TestCase):
    def setUp(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.now = int(dt.datetime(2027, 1, 2, 8, 15, tzinfo=night65.native.ZONE).timestamp())
        self.db = Operations(root=path/"test", key=Fernet.generate_key(), clock=lambda: self.now)
        self.rules = dict(p.DEFAULT, ai="review", night="observe", server="off", media="off")
        self.cfg = dict(m.DEFAULTS, mode="active")
        self.db.put("schedule", self.cfg)
        self.db.put(p.CONFIG, self.rules)
        self.enterContext(patch.dict(os.environ, BA40_PLAN="host", BA_SERVER67_SOCKET="", BA_SERVER67_CHECKS="{}"))
        self.jobs = {}
        for name, hhmm in zip(managed40.JOBS, ["22:00", "01:30", "04:00", "04:15"]):
            self.jobs[name] = dict(enabled=True, status="done", times=[hhmm], persistent=False, next=self.now+3600,
                                   last_slot=n._last_slot(self.now, [hhmm]))
        self.status = dict(connected=True, ready=True, jobs=self.jobs, active=True, updated=self.now)
        self.enterContext(patch.object(managed40, "read", return_value=self.status))
        self.enterContext(patch.object(night65, "control", return_value=contextlib.nullcontext((0, []))))
        self.snap = dict(resources40=True, timestamp=self.now, backup=False, storage=False, snapraid=False,
                         night65=dict(started=self.now-36000, stats={}, phases={
                             "jellyfin_library":dict(state="blocked",cause="storage", started=self.now-36000,
                                                     finished=self.now-35200, raw="DO_NOT_SEND")},
                             applied=[]))
        def host(q):
            self.assertEqual(q, {"op":"status"})
            return self.snap
        self.ai = Mock(return_value=dict(ok=True, reason="Nächste Prüfung abwarten.", model="Test"))
        self.ctx = dict(ops=self.db, host=host, ai_incident=self.ai,
                        media_allowed=lambda: self.fail("media lock"), import_lock=lambda: self.fail("import"))
        self.enterContext(patch.object(self.db, "notify", side_effect=AssertionError("alert")))
        self.enterContext(patch.object(server67, "host", return_value={}))

    def action(self, action):
        return m.handle(action, dict(revision=digest(self.cfg)), self.ctx)

    def test_schedule_and_day_use_current_verified_evidence_and_routes(self):
        result = self.action("status")
        self.assertTrue(result["night69"]["enabled"])
        self.assertEqual(result["night69"]["facts"]["first_issue"], "jellyfin_library")
        self.ai.assert_not_called()
        for name, task in (("suggest","maintenance.schedule"), ("summary69","maintenance.summary")):
            self.assertTrue(self.action(name)["ok"])
            route, payload, scope = self.ai.call_args.args
            self.assertEqual(route, task)
            self.assertEqual(len(scope), 64)
            self.assertIn("first_issue=jellyfin_library", payload["evidence"])
            self.assertIn("cause=storage", payload["evidence"])
            self.assertIn("backup=unverified", payload["evidence"])
            self.assertIn("longest_seconds=800", payload["evidence"])
            self.assertNotIn("DO_NOT_SEND", json.dumps(payload))
        self.assertEqual(self.cfg,self.db.get("schedule"))

    def test_policy_and_revision_required(self):
        for rules in [dict(self.rules, ai="observe"),dict(self.rules, ai="off"),dict(self.rules, night="off")]:
            self.db.put(p.CONFIG,rules)
            for name in ("suggest","summary69"):
                with self.assertRaises(ValueError):
                    self.action(name)
        self.db.put(p.CONFIG,self.rules)
        with self.assertRaises(ValueError):
            m.handle("suggest",{"revision":"old"},self.ctx)
        self.ai.assert_not_called()

    def test_bad_optional_diagnostic_policy_cannot_hide_maintenance_controls(self):
        self.db.put(p.CONFIG,dict(self.rules, ai="bad_value"))
        status=self.action("status")
        self.assertTrue(status["managed40"]["ready"])
        self.assertFalse(status["night69"]["enabled"])
        self.assertIn("error",status["night69"])
        self.ai.assert_not_called()

    def test_daily_has_independent_durable_claim_and_no_alerts(self):
        self.assertEqual(n.daily(self.db,self.ctx,{}),0)
        self.db.put(p.CONFIG,dict(self.rules,ai="auto"))
        self.now-=3600
        self.assertEqual(n.daily(self.db,self.ctx,{}),0)
        self.now+=3600
        self.ai.side_effect=lambda *args: dict(ok=True,reason="OK") if n.daily(self.db,self.ctx,{})==0 else None
        self.assertEqual(n.daily(self.db,self.ctx,{}),1)
        self.assertEqual(n.daily(self.db,self.ctx,{}),0)
        self.ai.assert_called_once()
        self.assertEqual(self.db.get(n.DAY)["text"],"OK")
        self.assertFalse(p.read(self.db)["items"])
        self.now+=86400
        self.assertEqual(n.daily(self.db,self.ctx,{}),1)

    def test_auto_does_not_spend_twice_or_create_daily_ledger_row(self):
        self.db.put(p.CONFIG,dict(self.rules,ai="auto",limit=1))
        p.tick(self.ctx,threading.Event())
        self.ai.assert_called_once()
        self.assertEqual(self.ai.call_args.args[0],"maintenance.summary")
        self.assertTrue(p.read(self.db)["items"])
        for row in p.read(self.db)["items"].values():
            self.assertNotEqual(row["item"]["task"],"maintenance.summary")
            self.assertEqual(row["item"]["risk"],"read")
            self.assertEqual(row["item"]["action"],"review")

    def test_snapraid_and_kopia_need_actual_slot_receipts(self):
        def results():
            return {r["task"]:r["state"] for r in n.scan(self.db,self.ctx,{})}
        self.assertEqual(results()["maintenance.snapraid"],"open")
        self.assertEqual(results()["maintenance.kopia"],"open")
        self.status["receipt59"] = dict(slot=self.jobs["snapraid-guard"]["last_slot"],
                                      snapraid=dict(status="unchanged",equal=12345,changed=0,restarted=1))
        self.snap["backup_finished"] = self.now - 900
        self.assertEqual(results()["maintenance.snapraid"],"resolved")
        self.assertEqual(results()["maintenance.kopia"],"resolved")
        self.status["receipt59"]["slot"]="2026-12-30T04:00"
        self.snap["timestamp"]-=61
        self.assertEqual(results()["maintenance.snapraid"],"open")
        self.assertEqual(results()["maintenance.kopia"],"open")
        self.assertFalse(any("phase" in r["evidence"] for r in n.scan(self.db,self.ctx,{})))

    def test_proof_dedup_and_legacy_no_false_completion(self):
        def observe():
            p.observe(self.db,"night",n.scan(self.db,self.ctx,{}), self.rules)
            return next(r for r in p.read(self.db)["items"].values()
                        if r["item"]["evidence"].get("phase")=="jellyfin_library")
        initial=observe()
        self.assertEqual(initial["rev"],observe()["rev"])
        fresh=self.snap.pop("night65")
        self.snap["night62"]=dict(started=self.now-36000,items=dict(jellyfin_library="caught_up"))
        self.assertEqual(observe()["state"],"review")
        self.snap["night65"]=fresh
        fresh["phases"]["jellyfin_library"]["state"]="verified"
        self.assertEqual(observe()["state"],"resolved")

    def test_expiring_host_proof_at_noon_is_not_a_new_kopia_incident(self):
        self.now += 4*3600
        self.snap["timestamp"] = self.now
        facts,items = n.collect(self.db,self.ctx,self.cfg)
        self.assertEqual(facts["backup"],"expired")
        self.assertFalse(any(row["task"]=="maintenance.kopia" for row in items))

    def test_stale_local_timeline_does_not_close_a_failed_run(self):
        with patch.object(managed40, "selected",return_value=False):
            cfg = dict(self.cfg,tasks=[dict(id="LOCAL_ONLY",enabled=True,duration=15,deps=[])])
            self.db.put("schedule",cfg)
            self.db.put("timeline",dict(at=self.now,plan=m.signature(cfg),decisions={"LOCAL_ONLY":"unknown"}))
            issue, = n.scan(self.db,self.ctx,{})
            self.assertEqual(issue["state"],"open")
            self.assertNotIn("LOCAL_ONLY",json.dumps(diagnosis69.snapshot(issue,"night","review",None)))
            self.db.put("timeline",dict(at=self.now-300,plan=m.signature(cfg),decisions={"LOCAL_ONLY":"done"}))
            self.assertEqual(n.scan(self.db,self.ctx,{}),[])

    def test_legacy_plan_and_ai_fail_closed(self):
        self.ctx.pop("ai_incident")
        with patch.object(managed40,"selected",return_value=False):
            self.assertEqual(self.action("suggest")["code"],"off")
            self.assertEqual(n.scan(self.db,self.ctx,{}),[])
        self.ai.assert_not_called()

    def test_monitoring_uses_live_data_and_no_untrusted_logs(self):
        cfg=ntfy35.defaults()
        cfg.update(mode="live")
        for watch in cfg["watches"]:
            watch["enabled"]=watch["kind"] in ("docker","kopia")
        self.db.put(ntfy35.CONFIG,dict(config=cfg, revision="private"))
        self.db.put("ntfy35.source.docker",dict(since=self.now,verified_at=self.now,
            containers={"PRIVATE_CONTAINER":dict(planned=True,down=False),"PRIVATE":dict(oom=True)}))
        live=dict(last=self.now,error="",available=["PRIVATE"],backups=[dict(name="PRIVATE",last=self.now,overdue=True)])
        runtime=dict(status=dict(kopia=live,docker=dict(last=self.now,error="")),
                     preview=dict(kopia=dict(live,backups=[dict(name="PRIVATE",last=self.now,overdue=False)])),
                     history=[],queue=[dict(id="aaa",state="unknown",attempts=2)])
        self.db.put(ntfy35.RUNTIME,runtime)
        with self.db.transaction() as con:
            con.execute("INSERT INTO incidents VALUES(?,?,?,?)",("snapraid.local",1,self.now,"PRIVATE DETAILS"))
        def run():
            return [r for r in server67.scan(self.db,self.ctx,{}) if r["state"]=="open"]
        issues = run()
        self.assertEqual({r["task"] for r in issues},
                         {"maintenance.snapraid","maintenance.kopia","maintenance.ntfy","maintenance.docker"})
        for row in issues:
            payload = diagnosis69.snapshot(row,"server","review",None)
            self.assertNotIn("PRIVATE",json.dumps(payload))
        runtime["queue"]=[]
        runtime["history"]=[dict(delivery_id="bbb",state="sent")]
        self.db.put(ntfy35.RUNTIME,runtime)
        key=digest(["delivery","aaa"])
        self.assertNotIn(key,{r["key"] for r in server67.scan(self.db,self.ctx,{})})
        runtime["history"]=[dict(delivery_id="aaa",state="sent")]
        self.db.put(ntfy35.RUNTIME,runtime)
        row=next(r for r in server67.scan(self.db,self.ctx,{}) if r["key"]==key)
        self.assertEqual(row["state"],"resolved")
        self.assertFalse(row["evidence"]["device_confirmed"])
        self.db.put("ntfy35.source.docker",dict(since=self.now,verified_at=self.now,
            containers={"PRIVATE_CONTAINER":dict(planned=True,down=False)}))
        self.assertNotIn("maintenance.docker",{r["task"] for r in run()})
        live["backups"][0]["overdue"]=False
        self.db.put(ntfy35.RUNTIME,runtime)
        self.assertNotIn("maintenance.kopia",{r["task"] for r in run()})
        self.now+=500
        self.assertIn("maintenance.kopia",{r["task"] for r in run()})
