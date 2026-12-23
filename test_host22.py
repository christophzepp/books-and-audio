from __future__ import annotations

import datetime as dt
import fcntl
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo
from cryptography.fernet import Fernet
import host22
import host_probe22 as probe
import host_resources22 as sampler
import maintenance22 as m
from operations22 import Operations, digest
import reports22
import runtime22


class HostTest(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory=Path(temporary.name)
        self.date=dt.datetime(2026,12,23,22,10,tzinfo=ZoneInfo("Europe/Berlin"))
        self.clock=self.date.timestamp()
        self.ops=Operations(self.directory/"automation",Fernet.generate_key(),lambda:self.clock)
        self.mapping=dict(resources="usage",night_report="active",backup_receipt="backup",
                          guards={"backup":"stacks-backup.service"})
        self.docs=dict(usage=dict(timestamp=self.clock,busy=[],heavy_busy=False,drives={"disk1":"running"}),
                       active=dict(status="completed",started=self.clock-600,run_id="legacy",
                            phases=[dict(name="scan",started=self.clock-20,status="completed")]),
                       backup=dict(verified=True,snapshot_id="ok",finished=self.clock-60))
        self.unit=dict(LoadState="loaded",ActiveState="inactive",Result="success",ExecMainStatus="0")

    def snapshot(self):
        return probe.snapshot(self.mapping,self.clock,self.docs.__getitem__,lambda _:self.unit)

    def test_evidence_expiry_and_failed_timer(self):
        snapshot=self.snapshot()
        self.assertTrue(snapshot["last_ok"])
        self.assertEqual(snapshot["observed"]["scan"]["decision"],"start")
        self.assertEqual(snapshot["completed"]["2026-12-23"],["scan"])
        self.assertEqual(snapshot["backup_ok"],"2026-12-23")
        self.unit.update(ExecMainStatus="1",Result="exit-code")
        self.assertFalse(self.snapshot()["last_ok"])
        self.assertEqual(self.snapshot()["backup_ok"],"")
        self.docs["active"]["phases"][0].update(may_be_running=True)
        self.assertTrue(self.snapshot()["legacy_active"])
        self.mapping["media_devices"]=["disk1","disk2"]
        self.assertFalse(self.snapshot()["all_drives_running"])
        self.docs["usage"]["timestamp"]-=100
        with self.assertRaises(ValueError):
            self.snapshot()

    def test_observer_never_wakes_disks_or_calls_media(self):
        checks={"jellyfin":{"resources":["gpu"]},"audiobookshelf":{"resources":["stream"]},
                "downloads":{"resources":["io"]}}
        def service(e):
            if e is checks["audiobookshelf"]:
                raise TimeoutError
            return e is checks["jellyfin"]
        with patch("host_resources22.devices",return_value={"one":101,"two":201}):
            sample=sampler.collect(dict(checks=checks),{"one":101,"two":200},service,lambda _:None)
        self.assertIn("gpu",sample["busy"])
        self.assertIn("stream",sample["busy"])
        self.assertNotIn("io",sample["busy"])
        self.assertFalse(probe.resources(sample,sample["timestamp"])["all_drives_running"])
        sample["drives"]["one"]="running"
        self.assertTrue(probe.resources(sample,sample["timestamp"])["all_drives_running"])
        sample["drives"]={}
        self.assertFalse(probe.resources(sample,sample["timestamp"])["all_drives_running"])

    def test_status_held_backup_lock(self):
        files=[self.directory/f for f in ("backup","snapraid")]
        for f in files:
            f.touch()
        with files[0].open() as locked:
            fcntl.flock(locked,fcntl.LOCK_EX)
            with self.assertRaises(BlockingIOError),host22.guards(files):
                self.fail("Lock bypass")
        with host22.guards(files):
            self.assertTrue(True)
        with self.assertRaises(ValueError),host22.guards([files[0]]*2):
            self.fail("Must check independent locks")

    def test_prior_night_receipt_is_reconciled(self):
        with self.ops.transaction() as con:
            con.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?)",("x","2026-12-22","a","running",self.clock-86400,"",""))
        ctx={"ops":self.ops,"host":lambda req:{"state":"done"} if req["op"]=="result" else {}}
        m.tick(ctx)
        with self.ops.transaction(False) as con:
            self.assertEqual(con.execute("SELECT state FROM runs").fetchone()[0],"done")

    def test_real_clock_and_handover_with_rollback(self):
        task=m.task_definition(dict(id="scan",kind="app",target="jellyfin",action="run",enabled=True,resources=["disks"]))
        cfg=m.validate(dict(m.DEFAULTS,tasks=[task]))
        self.ops.put("schedule",cfg)
        evidence=dict(timer_active=True,backup=False,storage=False,snapraid=False,heavy_busy=False,
                      last_ok=True,inflight=False,busy=[],approved=[digest(m.template(task))])
        def contact(req):
            self.assertEqual(req["op"],"status")
            self.clock+=0.1
            return dict(evidence,timestamp=self.clock)
        ctx=dict(ops=self.ops,host=contact)
        m.tick(ctx)
        self.assertEqual(self.ops.get("timeline")["decisions"]["scan"],"bereit")
        self.clock+=22
        self.docs["active"]["phases"][0]["started"]=self.clock-5
        evidence.update(self.snapshot())
        evidence["heavy_busy"]=True
        m.tick(ctx)
        status=m.handle("status",{},ctx)
        self.assertEqual(status["comparison"][0]["verdict"],"start")
        evidence.update(timer_active=False,owner=m.signature(cfg))
        for action in ("activate","pause","compare"):
            m.handle(action,{"revision":m.handle("status",{},ctx)["revision"]},ctx)
        self.assertEqual(self.ops.get("schedule")["mode"],"compare")

    def test_reports_never_zero_missing_counters(self):
        before=reports22.summary(self.ops,self.date,7)
        self.assertIn("? Importe",before)
        with sqlite3.connect(self.ops.root/"music.sqlite") as db:
            db.executescript("CREATE TABLE journal(id,at,status); CREATE TABLE jobs(status); INSERT INTO jobs VALUES('review');")
            db.executemany("INSERT INTO journal VALUES(?,?,?)",[("a",self.clock-10,"verified")]*2)
        after=reports22.summary(self.ops,self.date,7)
        self.assertIn("1 Importe",after)
        self.assertIn("Musik 1",after)
        self.assertIn("Vorwoche",after)

    def test_both_importers_share_one_lock(self):
        ctx={"root":self.directory}
        with runtime22.heavy(ctx,"series22") as held:
            self.assertTrue(held)
            with runtime22.heavy(ctx,"music22") as other:
                self.assertFalse(other)
            with runtime22.heavy(ctx,"ai22") as other:
                self.assertTrue(other)


    def test_explicit_rejection_does_not_block_independent_tasks(self):
        tasks=[m.task_definition(dict(id=name,kind="app",target=name,action="run",enabled=True))
               for name in ("alpha","beta")]
        cfg=m.validate(dict(m.DEFAULTS,tasks=tasks,mode="active"))
        self.ops.put("schedule",cfg)
        evidence=dict(timer_active=False,backup=False,storage=False,snapraid=False,heavy_busy=False,
                      last_ok=True,inflight=False,busy=[],approved=[digest(m.template(t)) for t in tasks],
                      owner=m.signature(cfg),timestamp=self.clock)
        def contact(req):
            if req["op"]=="status":
                return evidence
            return {"state":"rejected" if req.get("task")=="alpha" else "running"}
        m.tick(dict(ops=self.ops,host=contact))
        with self.ops.transaction(False) as con:
            self.assertEqual([r[0] for r in con.execute("SELECT task FROM runs")],["beta"])

    def test_cached_pages_do_not_starve_module_processes(self):
        (self.directory/"memory.max").write_text("1000")
        (self.directory/"memory.current").write_text("900")
        self.assertTrue(runtime22.pressure(self.directory)["busy"])
        (self.directory/"memory.stat").write_text("inactive_file 200\n")
        self.assertFalse(runtime22.pressure(self.directory)["busy"])


    def test_identical_template_has_independent_task_authority(self):
        task=m.task_definition(dict(id="scan",kind="app",target="jellyfin",action="run",enabled=True))
        template=m.template(task)
        first=dict(id="scan",template=template,max_minutes=1,argv=["/one"])
        second=dict(first,id="repeat",max_minutes=3,argv=["/two"])
        cfg=dict(approved=[first,second],owner="plan")
        evidence=dict(timestamp=self.clock,backup=False,storage=False,snapraid=False,busy=[])
        bridge=host22.Bridge(cfg,self.directory/"jobs",lambda _:evidence)
        fp=digest(template)
        snap=bridge.snapshot()
        self.assertEqual(snap["approved_tasks"],{"scan":fp,"repeat":fp})
        self.assertEqual(snap["approved"],[fp])
        self.assertEqual(m.decide(dict(task,id="repeat"),m.DEFAULTS,self.date,snap,set()),"bereit")
        self.assertEqual(m.decide(dict(task,id="other"),m.DEFAULTS,self.date,snap,set()),"Hostfreigabe fehlt")
        day=str(m.night(dt.datetime.now(ZoneInfo("Europe/Berlin"))))
        def req(name,minutes):
            return dict(op="execute",task=name,minutes=minutes,attempt=1,plan="plan",night=day,
                        id=digest([day,name,1]),fingerprint=fp)
        with patch("host22.threading.Thread") as thread:
            self.assertEqual(bridge.dispatch(req("scan",3)),{})
            self.assertEqual(bridge.dispatch(req("other",1)),{})
            self.assertEqual(bridge.dispatch(dict(req("scan",1),fingerprint="x")), {})
            self.assertFalse(thread.called)
            for approval in (first,second):
                request=req(approval["id"],approval["max_minutes"])
                self.assertEqual(bridge.dispatch(request),{"state":"running"})
                self.assertEqual(thread.call_args.kwargs["args"][1],approval)
                with bridge.connect() as con:
                    con.execute("UPDATE jobs SET state='done' WHERE id=?",(request["id"],))
            self.assertEqual(thread.call_count,2)
        for duplicate in (first,dict(first,template=dict(template,target="changed"))):
            with self.assertRaisesRegex(ValueError,"Doppelte Hostfreigabe"):
                host22.Bridge(dict(cfg,approved=[first,duplicate]),self.directory/"other")

    def test_active_plan_changes_require_pause_and_return_to_comparison(self):
        task=m.task_definition(dict(id="scan",target="jellyfin",action="run",enabled=True))
        cfg=m.validate(dict(m.DEFAULTS,tasks=[task],mode="active"))
        self.ops.put("schedule",cfg)
        self.ops.put("owner",m.signature(cfg))
        self.ops.put("previous",dict(cfg,interval=180))
        ctx=dict(ops=self.ops,host=lambda req:{})
        def act(action,**data):
            return m.handle(action,dict(revision=digest(self.ops.get("schedule")),**data),ctx)
        with self.assertRaisesRegex(ValueError,"pausieren"):
            act("compare")
        for pause in (False,True):
            if pause:
                act("pause")
            for action,params in [("configure",dict(settings=dict(interval=72))),
                                  ("upsert",dict(task=dict(task,duration=24))),
                                  ("remove",dict(id="scan")),("restore",{})]:
                with self.assertRaisesRegex(ValueError,"Vergleichsmodus"):
                    act(action,**params)
                self.assertEqual(self.ops.get("schedule"),dict(cfg,paused=pause))
        with self.ops.transaction() as con:
            con.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?)",("x","2026-12-23","scan","unknown",self.clock,"",""))
        with self.assertRaisesRegex(ValueError,"klären"):
            act("compare")
        with self.ops.transaction() as con:
            con.execute("UPDATE runs SET state='done'")
        act("compare")
        act("configure",settings=dict(interval=72))
        act("resume")
        self.assertEqual(self.ops.get("schedule"),dict(cfg,mode="compare",interval=72))
        with self.assertRaisesRegex(ValueError,"Parallelvergleich"):
            act("activate")
        self.assertEqual(self.ops.get("owner"),m.signature(cfg))

    def test_receipt_requires_existing_uncertain_host_job(self):
        db=self.directory/"receipts.sqlite"
        bridge=host22.Bridge({},db,lambda cfg:{})
        job="a"*64
        with bridge.connect() as c:
            c.execute("INSERT INTO jobs VALUES (?,?,?)",(job,"2026-12-23/example","running"))
        with self.assertRaises(ValueError):
            host22.resolve(db,job,"failed","proof-1")
        bridge=host22.Bridge({},db,lambda cfg:{})
        for args in [(job,"done",""),("b"*64,"failed","proof-1"),(job,"retry","proof-1")]:
            with self.assertRaises(ValueError):
                host22.resolve(db,*args)
        host22.resolve(db,job,"done","proof-1")
        self.assertEqual(bridge.dispatch({"op":"result","id":job})["state"],"done")
        with bridge.connect() as c:
            self.assertEqual(c.execute("SELECT receipt FROM reconciled").fetchone()[0],"proof-1")
        with self.assertRaises(ValueError):
            host22.resolve(db,job,"failed","proof-2")
