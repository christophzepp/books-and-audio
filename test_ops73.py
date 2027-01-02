"""Beta 73. Offline notification transitions and night receipts, no external probes."""
import datetime as dt
import http.client
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import host_probe22
import maintenance22
import night65
import night69
import ntfy35 as n
import overview70
import postgres25
import problems68
import reports22
import server67
import test_host71
import test_ops72
from operations22 import Operations


class Notifications(unittest.TestCase):
    def setUp(self):
        self.case = test_ops72.Routing()
        self.addCleanup(self.case.doCleanups)
        self.x = self.case.controller()
        self.enterContext(patch.object(server67,"host",return_value={}))
        self.enterContext(patch.object(server67,"endpoints",return_value=[]))
        self.send = self.enterContext(patch.object(n,"publish",return_value=("sent",0)))

    def restart(self):
        x = self.x
        x.ctx["ops"] = x.ops = Operations(x.ops.root,x.key,clock=lambda:x.now)

    def reports(self, topics, sender):
        x = self.x
        reports22.deliver(x.ctx,self.case.configure(x,True,topics),dt.datetime.now(),sender)

    def scan(self):
        x = self.x
        policy = problems68.policy(x.ops)
        rows = [r for r in server67.scan(x.ops,x.ctx,policy) if r["task"]=="maintenance.ntfy"]
        problems68.observe(x.ops,"server",rows,policy)
        return [r for r in problems68.read(x.ops)["items"].values()
                if r["state"]!="resolved" and r["item"].get("task")=="maintenance.ntfy"]

    def test_06_timeout_continues_per_topic(self):
        x=self.x
        x.ops.notify("album","Alarm","critical")
        calls=[]
        def sender(ch,body):
            topic=ch["options"]["topics"]
            calls.append(topic)
            if topic=="media":
                raise TimeoutError
            return True
        self.reports("media,server-health,media",sender)
        self.restart()
        self.reports("media,server-health",sender)
        x.step(61)
        x.step(61)
        self.assertEqual(calls,["media","server-health"])
        self.assertEqual({r["state"] for r in overview70.channels(x.ops)},{"unknown","sent"})
        self.assertEqual(len(self.scan()),1)
        self.send.assert_not_called()

    def test_06_interrupted_attempt_resumes_only_untried_target(self):
        x=self.x
        x.ops.notify("album","Alarm","critical")
        with self.assertRaises(SystemExit):
            self.reports("media,server-health",lambda *_: self.exit_worker())
        self.restart()
        calls=[]
        self.reports("media,server-health",lambda c,b:calls.append(c["options"]["topics"]) or True)
        self.assertEqual(calls,["server-health"])
        x.now+=301
        self.assertEqual({r["state"] for r in overview70.channels(x.ops)},{"timeout","sent"})

    @staticmethod
    def exit_worker():
        raise SystemExit

    def test_07_cosmetic_change_before_send(self):
        x=self.x
        x.ops.notify("alarm","Test","critical")
        x.step(61)
        before=n.runtime(x.ops)["queue"][0]["id"]
        target=next(c for c in x.cfg["categories"] if c["id"]==x.w["category"])
        target.update(priority=4,tags="computer")
        x.save()
        self.restart()
        self.reports("server-health",lambda *_:self.fail("Second owner"))
        x.step(61)
        x.step(61)
        self.send.assert_called_once()
        self.assertEqual(self.send.call_args.args[2]["id"],before)
        self.assertFalse(n.runtime(x.ops)["queue"])

    def test_08_sqlite_old_cursor_empty_history_and_restart(self):
        x=self.x
        self.case.configure(x,False)
        x.ops.put("ntfy35.source.books",{"seq":42})
        for i in [43,44]:
            x.ops.notify(str(i),"Alarm "+str(i),"critical")
            reports22.deliver(x.ctx,self.case.configure(x,False),dt.datetime.now(),lambda *_:False)
            x.step(61)
            x.step(61)
            self.assertEqual(x.ops.get("ntfy35.source.books")["seq"],i)
            x.now+=91*86400
            x.ops.prune()
            self.restart()
            with x.ops.transaction(False) as con:
                self.assertEqual(con.execute("SELECT COUNT(*) FROM notices").fetchone()[0],0)
        self.assertEqual([c.args[2]["body"] for c in self.send.call_args_list],["Alarm 43","Alarm 44"])

    @unittest.skipUnless(os.getenv("BA_TEST_PGBIN"),"Optional temporary PostgreSQL")
    def test_08_postgres_migration_uses_legacy_cursor_and_preserves_receipts(self):
        pg=Path(os.environ["BA_TEST_PGBIN"])
        base=Path(self.enterContext(tempfile.TemporaryDirectory(dir="/tmp")))
        def run(exe,*args):
            subprocess.run([pg/exe,"-D",base/"db",*args],stdout=subprocess.DEVNULL,check=True,timeout=30)
        run("initdb","-U","postgres","-A","trust","-E","UTF8","--no-locale")
        run("pg_ctl","-l",str(base/"log"),"-o",f"-k {base} -h '' -p 54837","-w","start")
        self.addCleanup(run,"pg_ctl","-m","fast","-w","stop")
        dsn=base/"dsn"
        dsn.write_text(f"host={base} dbname=postgres port=54837 user=postgres")
        x=self.x
        x.ops.put("ntfy35.source.books",{"seq":42})
        with patch.dict(os.environ,{postgres25.ENV:str(dsn)}):
            postgres25.create(x.ops,True)
            self.restart()
            x.ops.notify("row","Alarm","critical")
            self.reports("server-health,media",lambda c,b:c["options"]["topics"]=="media")
            self.assertEqual({(r["seq"],r["state"]) for r in overview70.channels(x.ops)},
                             {(43,"sent"),(43,"failed")})
            x.now+=91*86400
            x.ops.prune()
            x.ops.notify("row2","Alarm","critical")
            with x.ops.transaction(False) as con:
                self.assertEqual(con.execute("SELECT seq FROM notices").fetchone()[0],44)

    def test_09_matching_retry_survives_history_rollover(self):
        x=self.x
        self.send.return_value=("failed",0)
        for i in range(2):
            x.ops.notify(str(i),"Alarm "+str(i),"critical")
            x.step(61)
            x.step(1)
        self.assertEqual(len(self.scan()),2)
        first=n.runtime(x.ops)["queue"][0]["id"]
        self.send.return_value=("sent",0)
        x.action("retry",id=first)
        x.step(1)
        self.restart()
        for i in range(101):
            x.ops.notify("burst"+str(i),"test "+str(i),"info")
        for _ in range(3):
            x.step(61)
            for _ in range(50):
                x.step(1)
        self.assertFalse(any(h.get("delivery_id")==first for h in n.runtime(x.ops)["history"]))
        x.ops.prune()
        self.assertIn(first,x.ops.get("ntfy73.accepted"))
        self.assertEqual(len(self.scan()),1)
        x.ops.prune()
        self.assertFalse(x.ops.get("ntfy73.accepted"))
        self.assertEqual(len(self.scan()),1)

    def test_10_same_topic_reordered_or_direct_only(self):
        x=self.x
        def post(i,topics,ok):
            x.ops.notify("k"+str(i),"Alarm","critical")
            self.reports(topics,lambda *_:ok)
            return len(self.scan())
        self.assertEqual(post(1,"media,server-health",False),2)
        self.assertEqual(post(2,"other",True),2)
        self.assertEqual(post(3,"",True),1)  # direct :443/server-health/
        self.assertEqual(post(4,"server-health,media",True),0)

    def test_10_legacy_group_requires_success_on_all_original_targets(self):
        x=self.x
        x.ops.notify("before","Alarm","critical")
        ch=self.case.configure(x,True,"media,server-health")["reports"]["channels"][0]
        with x.ops.transaction() as con:
            con.execute("INSERT INTO deliveries VALUES (1,'main','unknown',?)",(x.now,))
            con.execute("UPDATE notices SET sent=1 WHERE seq=1")
            overview70.remember_target(x.ops,con,ch,1)
            x.ops.put("notify72.1",{k:dict(via="reports",id="main") for k in reports22._ntfy_routes(ch)},con)
        first,=self.scan()
        for i,topic in enumerate(["other","media",""]):
            x.ops.notify(str(i),"Alarm","critical")
            self.reports(topic,lambda *_:True)
            remaining=self.scan()
            self.assertEqual([r["id"] for r in remaining],[] if i==2 else [first["id"]])

    def test_12_object_failures_and_only_matching_recoveries(self):
        x=self.x
        for kind,bad,healthy in (
            ("systemd",dict(units={"a.service":"failed","b.service":"failed"},verified=True),
             dict(units={"a.service":"running","b.service":"failed"},verified=True)),
            ("disk",dict(free=2,total=100),dict(free=8,total=100)),
            ("storage",dict(mounts={"A":"missing"},critical=0,usb=0,gap=False),
             dict(mounts={"A":"ok"},critical=0,usb=0,gap=False))):
            x.cfg["watches"]=[dict(x.w,id=kind,kind=kind)]
            x.save()
            with patch.object(maintenance22,"host") as host:
                def check(data):
                    host.return_value=dict(stamp=x.now+61,key=kind,state="ready",data=data)
                    x.step(61)
                    x.step(1)
                    x.step(1)
                    return len(self.scan())
                count=len(bad.get("units",{})) or 1
                self.assertEqual(check(bad),count)
                self.assertEqual(check(bad),count)
                if kind=="systemd":
                    self.assertEqual(check(healthy),1)
                    healthy["units"]["b.service"]="running"
                self.assertEqual(check(healthy),0)

    def test_13_timeout_http_failure_expiring_certificate_and_success(self):
        x=self.x
        x.cfg["watches"]=[dict(x.w,id="web",kind="https",target="https://web.test/check",minutes=5)]
        x.save()
        with patch.object(http.client,"HTTPSConnection") as factory:
            con=factory.return_value
            original=None
            for code,year in [(None,2030),(503,2030),(503,2030),(200,2026),(200,2030)]:
                con.connect.side_effect=TimeoutError if code is None else None
                con.sock.getpeercert.return_value={"notAfter":f"Jan  3 00:00:00 {year} GMT"}
                con.getresponse.return_value.__enter__.return_value.status=code
                x.step(301)
                x.step(1)
                entries=self.scan()
                if code==200 and year==2030:
                    self.assertFalse(entries)
                else:
                    row,=entries
                    original=original or row["id"]
                    self.assertEqual(row["id"],original)
                    self.assertNotIn("web.test",str(row))


class Night(unittest.TestCase):
    def test_11_later_sidecar_cannot_confirm_earlier_slot(self):
        zone=night65.native.ZONE
        start=dt.datetime(2027,1,1,22,tzinfo=zone).timestamp()
        now=start+15*3600
        old=dict(schema=1,run_id="previous",status="completed",started=start,finished=start+90,
                 phases=[dict(name="ta_metadata",status="completed",started=start+1,finished=start+50,
                              may_be_running=False)])
        new=dict(night=host_probe22.day(now,zone),tail=dict(status="completed",open_jobs=0))
        snap=host_probe22.runner(old,now,zone,new)
        snap.update(resources40=True,timestamp=now,night65=dict(stats={},started=start,phases={}))
        self.assertEqual(snap["phase_states"]["neutarr_tail"],"completed")
        self.assertEqual(night65.tail_status(snap,now,start,True),"unverified")
        self.assertIsNone(night65.tail_status(snap,now,start,False))

    def test_11_morning_and_midday_use_same_neutarr_evidence(self):
        for state,configured in [("completed",True),("deferred",True),("deferred",False),("outside",True)]:
            with self.subTest(state=state,configured=configured):
                y=test_host71.Host()
                y.setUp()
                try:
                    x=y.setup_night()
                    zone=night65.native.ZONE
                    x.cfg["tasks"]=[dict(id="neutarr_tail",enabled=True)] if configured else []
                    x.status["receipt59"]["lidarr_expected"]=False
                    key="plan40.media-nightly"
                    x.db.notify(key,"Alarm","critical")
                    start=x.snap["night65"]["started"]
                    def iso(t):
                        return dt.datetime.fromtimestamp(start+t,dt.timezone.utc).isoformat()
                    tail=dict(status="completed",open_jobs=0) if state=="completed" else dict(
                        status="deferred",reason="outside_post_backup_window" if state=="outside" else "backup_storage_or_capacity")
                    doc=dict(schema=1,run_id="fixture",started=iso(0),finished=iso(3600),
                             status="completed" if state=="completed" else "completed_with_deferrals",
                             phases=[dict(name="ta_metadata",status="completed",started=iso(3),finished=iso(44),
                                          may_be_running=False)],
                             neutarr=dict(night=host_probe22.day(start,zone),tail=tail))
                    expected={"outside":"not_run","completed":"verified"}.get(state,"deferred")
                    for hour,minute in [(11,59),(12,1),(18,48)]:
                        x.now=int(dt.datetime(2027,1,2,hour,minute,tzinfo=zone).timestamp())
                        x.snap["timestamp"]=x.status["updated"]=x.status["receipt59"]["checked"]=x.now
                        x.snap.pop("media_finished",None)
                        x.snap.update(host_probe22.runner(doc,x.now,zone))
                        x.tick()
                        facts=night69.overview(x.db)["facts"]
                        self.assertEqual(facts["neutarr_tail"],expected)
                        self.assertEqual(facts["media"],"unverified" if state=="deferred" else "verified")
                        self.assertEqual(y.ops.notices(x.db,key),["critical"] if state=="deferred" else ["critical","recovered"])
                        if hour>=12:
                            self.assertNotIn("neutarr_tail",x.snap["phase_states"])
                            self.assertNotIn("media_finished",x.snap)
                    x.snap["night65"]["started"]+=1
                    self.assertEqual(night65.tail_status(x.snap,x.now,start),"unverified")
                    self.assertIsNone(night65.tail_status(x.snap,x.now,start+86400))
                finally:
                    y.doCleanups()
