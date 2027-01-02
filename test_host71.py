"""Cross-check host observations in isolated workspaces, without external services."""
import datetime as dt
import json
import os
import unittest
from unittest.mock import patch

from host_plan40 import plan40
import managed40
import night65
import night69
import ntfy35
import overview70
import problems68
import reports22
import server67
import test_managed40
import test_ops70
import test_overview70
import test_receipt59
import test_status59


class Host(unittest.TestCase):
    def setUp(self):
        self.ops = test_ops70.Ops()
        self.addCleanup(self.ops.doCleanups)

    def test_kopia_watch_identity_and_recovery(self):
        x = self.ops.fixture(test_overview70.Local)
        cfg = ntfy35.defaults()
        w = next(w for w in cfg["watches"] if w["kind"]=="kopia")
        self.enterContext(patch.object(server67, "endpoints", return_value=[]))
        def scan(limits, age):
            watches = [dict(w,id="w"+str(h),minimum=h,enabled=True) for h in limits]
            settings = ntfy35.validate(dict(cfg,mode="observe",watches=watches),cfg)
            x.db.put(ntfy35.CONFIG,dict(config=settings))
            rt = ntfy35.runtime(x.db)
            rt["status"] = {item["id"]:dict(last=x.now,available=True,
                backups=[dict(name="NVMe",last=x.now-age*3600,overdue=item["minimum"]<age)])
                for item in settings["watches"]}
            x.db.put(ntfy35.RUNTIME,rt)
            results = [r for r in server67.scan(x.db,{},{}) if r["task"]=="maintenance.kopia"]
            problems68.observe(x.db,"server",results,problems68.policy(x.db))
            return overview70.status(x.db)["entries"]
        first, = scan([24,48],36)
        self.assertIn("w24",first["title"])
        for limits in [[48,24],[48]]:
            second, = scan(limits,36)
            self.assertEqual(second["id"],first["id"])
        self.assertEqual(scan([24,48],6),[])

    def setup_night(self):
        x = self.ops.night()
        x.snap.update(backup_finished=x.now-300)
        x.snap["night65"]["phases"] = {k:dict(state="verified") for k in night65.native.ORDER}
        x.status["receipt59"] = dict(slot=x.jobs[plan40.ARRAY]["last_slot"],checked=x.now,
            snapraid=dict(status="unchanged",equal=5,changed=0,restarted=1))
        return x

    def test_lidarr_missing_grace_and_proven_failure_then_recovery(self):
        x = self.setup_night()
        receipt = x.status["receipt59"]
        receipt["snapraid"]["finished"] = x.now-899
        x.tick()
        self.assertNotIn("lidarr_tail",self.ops.jobs(x.db))
        receipt["snapraid"]["finished"] -= 1
        x.tick()
        self.assertEqual(self.ops.jobs(x.db)["lidarr_tail"]["evidence"]["status"],"unverified")
        self.assertEqual(self.ops.jobs(x.db)[plan40.ARRAY]["state"],"resolved")
        for stage,levels in [("running",[]),("deferred",[]),("failed",["critical"]),
                             ("exited",["critical"]),("verified",["critical","recovered"])]:
            receipt["lidarr"] = dict(status=stage,cause="storage")
            x.tick()
            x.tick()
            if stage == "deferred":
                self.assertIn("Speicher gesperrt",self.ops.jobs(x.db)["lidarr_tail"]["reason"])
            self.assertEqual(self.ops.notices(x.db,"plan40.lidarr_tail"), levels)
        self.assertEqual(overview70.status(x.db)["counts"]["maintenance_open"],0)

    def test_absence_only_if_explicit_and_no_private_reasons(self):
        x = self.ops.fixture(test_receipt59.Proof)
        with patch.dict(x.unit,LoadState="not-found"):
            proof = x.sample()
            self.assertFalse(proof["lidarr_expected"])
            doc = x.report()
            doc["receipt59"] = proof
            proof = managed40.verified59(doc,doc["jobs"],x.now)
            status = dict(doc,ready=True,receipt59=proof)
            facts = {}
            rows = list(night69._scheduler(status,{},x.now,facts))
            self.assertFalse(any(row["job"]=="lidarr_tail" for row in rows))
            self.assertEqual(facts["lidarr_tail"],"disabled")
        x.unit.update(InvocationID="a"*32,ExecMainPID="113")
        with patch.object(plan40.subprocess,"run") as read:
            for reason in ("storage","raw/private"):
                line = dict(_SYSTEMD_UNIT=plan40.LIDARR59,_SYSTEMD_INVOCATION_ID="a"*32,
                            _TRANSPORT="stdout",__REALTIME_TIMESTAMP=str((x.slot+390)*1000000),
                            MESSAGE=json.dumps(dict(status="deferred",reason=reason)))
                read.return_value.stdout = json.dumps(line).encode()
                doc["receipt59"]=x.sample()
                child = managed40.verified59(doc,doc["jobs"],x.now)["lidarr"]
                self.assertEqual(child.get("cause"),"storage" if reason=="storage" else None)
                self.assertNotIn("raw/private",str(doc))
        with patch.object(plan40,"system",side_effect=TimeoutError):
            self.assertNotIn("lidarr_expected",x.sample())

    def test_historical_only_same_slot_without_refresh_or_authorization(self):
        x = self.ops.fixture(test_status59.ReceiptStatus)
        now = x.slot + 18*3600+1800
        reader = plan40.Receipts59()
        reader.latest = dict(x.proof,checked=now,lidarr=None)
        with patch.object(plan40.threading,"Thread") as thread:
            for delta in [0,180,181,3600]:
                x.now = now+delta
                doc = x.doc = test_managed40.receipt(x.now)
                for k,row in doc["jobs"].items():
                    row.update(status="running" if k==plan40.MEDIA else "done",
                               last_slot=night69._last_slot(x.now,row["times"]))
                reader.attach(doc)
                x.status()
                status = managed40.read(x.now,dict(mode="active",paused=False,zone="Europe/Berlin"),os.geteuid())
                self.assertEqual("receipt59" in status,delta<=180)
                self.assertEqual("completion71" in status,delta>180)
                facts = {}
                snap = dict(resources40=True,timestamp=x.now,storage=False,snapraid=False)
                rows = list(night69._scheduler(status,snap,x.now,facts))
                self.assertEqual(facts["receipt_age_seconds"],delta)
                for k in (plan40.ARRAY,plan40.RETRY):
                    self.assertFalse(any(r["job"]==k and r["state"]!="resolved" for r in rows))
                    if delta>180:
                        self.assertEqual(facts[managed40.KEYS[k]],"archived")
                        self.assertFalse(any(r["job"]==k for r in rows))
            thread.assert_not_called()
        x.doc["updated"] = x.now = now+86400
        self.assertIsNone(managed40.verified59(x.doc,x.doc["jobs"],x.now))

    def test_completion_cannot_be_promoted_on_clock_adjustment(self):
        x = self.ops.fixture(test_status59.ReceiptStatus)
        x.doc["completion71"] = x.doc.pop("receipt59")
        self.assertIsNone(x.status())
        status = managed40.read(x.now,dict(mode="active",paused=False,zone="Europe/Berlin"),os.geteuid())
        self.assertTrue(status["completion71"]["historical"])
        x.doc["updated"] -= 76
        self.assertIsNone(managed40.verified59(x.doc,x.doc["jobs"],x.now))

    def test_old_proof_cannot_clear_a_failure_or_confirm_a_new_retry(self):
        x = self.setup_night()
        x.jobs[plan40.ARRAY]["status"]="failed"
        x.tick()
        x.jobs[plan40.ARRAY]["status"]="done"
        x.status["completion71"] = dict(x.status.pop("receipt59"),historical=True,
                                        checked=x.now-4*3600-350)
        x.tick()
        self.assertEqual(self.ops.notices(x.db,"plan40.snapraid-guard"),["critical"])
        # Storage poll is at 04:15. Earlier proof belongs to the array only.
        self.assertEqual(night69.overview(x.db)["facts"]["storage"],"unverified")
        self.assertEqual(night69.overview(x.db)["facts"]["snapraid"],"archived")

    def test_waiting_through_dashboard_and_reports(self):
        x = self.setup_night()
        x.status["receipt59"]["lidarr_expected"] = False
        for key,state in ((plan40.MEDIA,"running"),(plan40.BACKUP,"pending"),(plan40.RETRY,"idle")):
            x.jobs[key]["status"] = state
        x.tick()
        summary = overview70.status(x.db)
        self.assertEqual(summary["waiting"],1)
        self.assertEqual(summary["host_jobs"],dict(pending=1,planned=1,running=1,confirmed=1))
        self.assertEqual(overview70.dashboard(summary)["waiting"],1)
        now = dt.datetime.fromtimestamp(x.now+1,night65.native.ZONE)
        for days in (1,7):
            self.assertIn("Wartende Schritte · 1.",reports22.summary(x.db,now,days))
        x.now+=76
        stale = overview70.status(x.db)
        self.assertIsNone(stale["waiting"])
        self.assertIsNone(stale["host_jobs"])
