from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import json
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo
from cryptography.fernet import Fernet
import host22
import maintenance22 as m
import operations22 as o
import reports22
import runtime22


class Cases(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.zone=ZoneInfo("Europe/Berlin")
        self.now=dt.datetime(2026,12,23,22,1,tzinfo=self.zone)
        self.key=Fernet.generate_key()
        self.ops=o.Operations(self.root,self.key,self.clock)
        self.task=m.task_definition(dict(id="film",kind="app",target="jellyfin",action="run",enabled=True,resources=["gpu"]))
        self.cfg=m.validate(dict(m.DEFAULTS,tasks=[self.task]))
        self.ops.put("schedule",self.cfg)
        self.snap=dict(timestamp=self.clock(),backup=False,snapraid=False,storage=False,heavy_busy=False,
                       busy=[],inflight=False,timer_active=True,all_drives_running=False,
                       approved=[o.digest(m.template(self.task))],last_ok=True)
        self.calls=[]
        self.ctx=dict(runtime22.context(self.ops),host=self.host)

    def clock(self):
        return self.now.timestamp()

    def host(self,req):
        if req["op"]=="status":
            return self.snap
        self.calls.append(req)
        return {}

    def test_queue_concurrent_webhooks_and_lease(self):
        data={"key":"PRIVATE_TEST_KEY"}
        job=o.digest(data)
        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(set(pool.map(lambda i:self.ops.submit("music22","webhook",data,job),range(15))),{job})
        row=self.ops.claim("music22")
        self.assertEqual(row,(job,"webhook",data))
        self.assertIsNone(self.ops.claim("music22"))
        self.now+=dt.timedelta(seconds=121)
        new=o.Operations(self.root,self.key,self.clock)
        self.assertIsNone(new.claim("music22"))
        self.assertEqual(new.poll(job)["state"],"unknown")
        with self.assertRaises(ValueError):
            self.ops.submit("music22","webhook",{},job)
        for f in self.root.glob("operations.*"):
            self.assertNotIn(data["key"].encode(),f.read_bytes())

    def test_read_only_request_recovers(self):
        i=self.ops.submit("ai22","state",{})
        self.ops.claim("ai22")
        self.now+=dt.timedelta(seconds=121)
        self.assertEqual(self.ops.claim("ai22")[0],i)
        self.ops.finish(i,{"yes":True})
        self.assertTrue(self.ops.poll(i)["result"]["yes"])
        self.assertFalse(self.ops.journal())

    def test_replay_export_only_available_once(self):
        for seconds in (0, 121):
            job=self.ops.submit("music22","discovery_plus_pow_policy_replay",{})
            self.ops.claim("music22")
            self.ops.finish(job,{"rows":["private"]})
            self.now+=dt.timedelta(seconds=seconds)
            self.assertEqual(self.ops.poll(job)["state"],"error" if seconds else "done")
            self.assertNotIn("private",json.dumps(self.ops.poll(job)))

    def test_rpc_redaction_and_recovery(self):
        i=self.ops.submit("music22","edit",{})
        def issue(*args):
            raise ValueError("token=secret")
        runtime22.execute(self.ops,"music22",types.SimpleNamespace(handle=issue),self.ctx)
        self.assertNotIn("secret",json.dumps(self.ops.poll(i)))
        self.assertEqual(self.ops.poll(i)["state"],"error")
        self.assertEqual(self.ops.journal()[0]["state"],"error")

    def test_schedule_dst_and_boundaries(self):
        self.assertEqual(m.when(dt.date(2027,3,27),"02:30",self.zone).hour,3)
        self.assertEqual(m.when(dt.date(2027,10,30),"02:30",self.zone).fold,0)
        self.assertEqual(len(m.preview(self.cfg,self.now)),7)
        late=self.now.replace(hour=3,minute=25)+dt.timedelta(days=1)
        self.assertEqual(m.decide(self.task,self.cfg,late,self.snap,set()),"Restzeit zu kurz")

    def test_schedule_blockers_and_resources(self):
        def why():
            return m.decide(self.task,self.cfg,self.now,self.snap,set())
        self.snap["busy"]=["audiobookshelf"]
        self.assertEqual(why(),"bereit")
        self.snap["busy"]=["gpu"]
        self.assertIn("Wiedergabe",why())
        self.snap["busy"]=[]
        for k in m.PROTECTED:
            for v in (None,True):
                self.snap[k]=v
                self.assertIn("SnapRAID",why())
            self.snap[k]=False
        self.snap["timestamp"]-=61
        self.assertNotEqual(why(),"bereit")

    def test_standby(self):
        self.assertTrue(m.media_allowed(self.ctx,True))
        self.now=self.now.replace(hour=16)
        self.snap["timestamp"]=self.clock()
        self.assertFalse(m.media_allowed(self.ctx))
        self.snap["all_drives_running"]=True
        self.assertTrue(m.media_allowed(self.ctx))
        self.assertFalse(m.media_allowed(self.ctx,True))
        self.snap["backup"]=True
        self.assertFalse(m.media_allowed(self.ctx))

    def test_no_takeover_on_failure_and_no_duplicates(self):
        req={"revision":o.digest(self.cfg)}
        self.snap["observed"]={"film":dict(at=self.clock(),night=str(m.night(self.now)),decision="start")}
        m.tick(self.ctx)
        self.assertFalse(self.calls)
        with self.assertRaises(ValueError):
            m.handle("activate",req,self.ctx)
        self.snap.update(timer_active=False,owner=m.signature(self.cfg),last_ok=False)
        with self.assertRaises(ValueError):
            m.handle("activate",req,self.ctx)
        self.snap["last_ok"]=True
        m.handle("activate",req,self.ctx)
        for _ in range(5):
            m.tick(self.ctx)
        self.assertEqual(sum(r["op"]=="execute" for r in self.calls),1)
        self.assertEqual(m.handle("status",{},self.ctx)["runs"][0]["state"],"unknown")

    def test_disk_dispatch_waits_for_active_importer(self):
        task=dict(self.task,resources=["disks"])
        cfg=dict(self.cfg,tasks=[task],mode="active")
        self.ops.put("schedule",cfg)
        self.snap.update(timer_active=False,owner=m.signature(cfg),approved=[o.digest(m.template(task))])
        with runtime22.heavy(self.ctx,"series22") as held:
            self.assertTrue(held)
            m.tick(self.ctx)
            self.assertFalse(self.calls)
            self.assertEqual(self.ops.get("timeline")["decisions"]["film"],"Medienimport läuft")
        m.tick(self.ctx)
        self.assertEqual([x["op"] for x in self.calls],["execute"])

    def test_changed_schedule_and_protected_actions(self):
        with self.assertRaises(ValueError):
            m.handle("upsert",{"revision":"stale","task":self.task},self.ctx)
        with self.assertRaises(ValueError):
            m.validate(dict(self.cfg,tasks=[dict(self.task,deps=["film"])]))
        with self.assertRaises(ValueError):
            m.task_definition(dict(self.task,target="snapraid-guard"))
        with self.assertRaises(ValueError):
            m.handle("configure",{"revision":o.digest(self.cfg),"settings":{"mode":"active"}},self.ctx)
        changed=dict(self.task,action="stop")
        self.assertIn("Hostfreigabe",m.decide(changed,self.cfg,self.now,self.snap,set()))

    def test_template_host_rejects_different_identity_and_missing_approval(self):
        bridge=host22.Bridge(dict(approved=[],owner="test"),self.root/"host",lambda _:self.snap)
        self.assertEqual(bridge.dispatch({"op":"execute","id":"a"*64,"task":"film","plan":"test"}),{})
        with patch("host22.container",return_value=("id","paused")),patch("host22.call") as call:
            self.assertEqual(bridge.docker(dict(target="test/film",action="resume"),20),"failed")
            call.assert_not_called()

    def test_duplicate_incident_and_single_recovery_across_restarts(self):
        settings=reports22.configure(dict(daily="",channels=[dict(id="alerts",kind="ntfy",endpoint="https://ntfy.sh/test")]),{"channels":[]})
        cfg=dict(self.cfg,reports=settings)
        sent=[]
        for i in range(3):
            ops=o.Operations(self.root,self.key,self.clock)
            ops.notify("bad","Fehler","critical")
            reports22.deliver(dict(ops=ops),cfg,self.now,lambda ch,msg:sent.append(msg) or True)
        for i in range(3):
            ops.notify("bad","Wieder in Ordnung","recovered")
            reports22.deliver(dict(ops=ops),cfg,self.now,lambda ch,msg:sent.append(msg) or True)
        self.assertEqual(len(sent),2)

    def test_modular_status_and_private_settings(self):
        for peer,action in [("music22","status"),("series22","status"),("maintenance22","status"),("ai22","state")]:
            job=self.ops.submit(peer,action,{})
            runtime22.execute(self.ops,peer,__import__(peer),self.ctx)
            self.assertEqual(self.ops.poll(job)["state"],"done",peer)
        data=m.handle("status",{},self.ctx)
        self.assertNotIn("endpoint",str(data))

    def test_cannot_restore_another_process_pause(self):
        bridge=host22.Bridge(dict(approved=[]),self.root/"host",lambda _:self.snap)
        with patch("host22.container",side_effect=[("a","running"),("a","paused"),("b","paused")]), patch("host22.call") as call:
            self.assertEqual(bridge.docker(dict(target="media/app",action="pause"),10),"done")
            self.assertEqual(bridge.docker(dict(target="media/app",action="resume"),10),"failed")
            call.assert_called_once()
