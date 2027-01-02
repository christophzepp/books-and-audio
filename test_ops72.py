"""Use real local ledgers and synthetic receipts, never a host or network."""
import datetime as dt
import unittest
from unittest.mock import patch

import managed40
import night65
import night69
import ntfy35 as n
import overview70
import reports22
import server67
import test_host71
import test_managed40 as plan
import test_ntfy35
from operations22 import Operations


class Routing(unittest.TestCase):
    def controller(self):
        x=test_ntfy35.Controller()
        self.addCleanup(x.doCleanups)
        x.setUp()
        x.save()
        x.step()
        return x

    def configure(self,x,enabled,topics="server-health"):
        ch=dict(id="main",kind="ntfy",enabled=enabled,endpoint=x.cfg["url"],
                levels=["critical"], options=dict(topics=topics))
        if not topics:
            ch.update(endpoint=x.cfg["url"]+":443/server-health/")
        cfg=dict(reports=dict(channels=[ch],daily="",weekly=""))
        x.ops.put("schedule",cfg)
        return cfg

    def test_04_switch_before_or_after_dispatch_and_restart(self):
        for first in ("ntfy","reports"):
            for before,after in [(True,True),(False,False),(False,True),(True,False)]:
                with self.subTest(first=first,before=before,after=after):
                    x=self.controller()
                    cfg=self.configure(x,before)
                    x.ops.notify("guard","Alarm","critical")
                    sent=[]
                    def sender(*a):
                        sent.append("reports")
                        return True
                    def tick():
                        x.step(61)
                        x.step(1)
                    def report():
                        reports22.deliver(x.ctx,cfg,dt.datetime.fromtimestamp(x.now,dt.timezone.utc),sender)
                    with patch.object(n,"publish",side_effect=lambda *a:(sent.append("ntfy") or ("sent",0))):
                        x.action("check",id="books")
                        self.assertFalse(x.ops.get("notify72.1"))
                        (tick if first=="ntfy" else report)()
                        x.ctx["ops"]=x.ops=Operations(x.ops.root,x.key,clock=lambda:x.now)
                        cfg=self.configure(x,after)
                        report()
                        tick()
                        report()
                        tick()
                    self.assertEqual(len(sent),1)
                    self.assertEqual(x.ops.get("ntfy35.source.books")["seq"],1)
                    owner,=x.ops.get("notify72.1").values()
                    self.assertEqual(owner["via"],sent[0])
                    self.assertFalse(n.runtime(x.ops)["queue"])
                    with x.ops.transaction(False) as con:
                        self.assertEqual(con.execute("SELECT sent FROM notices").fetchone()[0],1)
                        self.assertEqual(con.execute("SELECT count(*) FROM deliveries WHERE state='sent'").fetchone()[0],
                                         int(owner["via"]=="reports"))

    def test_04_multiple_topics_and_lost_acknowledgement(self):
        x=self.controller()
        x.ops.notify("guard","A","critical")
        x.step(61)
        cfg=self.configure(x,True,"server-health,media,server-health")
        sent=[]
        reports22.deliver(x.ctx,cfg,dt.datetime.now(),lambda ch,b:sent.append(ch["options"]["topics"]) or True)
        self.assertEqual(["media"],sent)
        self.assertEqual(len(x.ops.get("notify72.1")),2)
        cfg=self.configure(x,True,"")
        x.ops.notify("guard2","B","critical")
        def timeout(*_):
            raise TimeoutError
        reports22.deliver(x.ctx,cfg,dt.datetime.now(),timeout)
        self.configure(x,False)
        with patch.object(n,"publish",return_value=("sent",0)) as sender:
            x.step(61)
            x.step(61)
        self.assertEqual(["A"],[c.args[2]["body"] for c in sender.call_args_list])
        self.assertEqual("unknown",next(overview70.channels(x.ops))["state"])
        x.now+=91*86400
        x.ops.prune()
        self.assertIsNone(x.ops.get("notify72.1"))
        self.assertIsNone(x.ops.get("notify72.2"))

    def full(self):
        x=self.controller()
        rt=n.runtime(x.ops)
        for i in range(n.MAX_QUEUE):
            evt=dict(title="queued",message="test",priority=3,kind="info",id=str(i))
            n._record(rt,x.cfg,x.w,[evt],x.now,False)
        rt.update(pause=x.now+3600)
        x.ops.put(n.RUNTIME,rt)
        x.ops.notify("guard","private-urgent","critical")
        return x

    def backlog(self,x):
        rows=[]
        server67._monitoring(x.ops,lambda *r:rows.append(r))
        row,=[r for r in rows if r[5].get("check")=="backlog"]
        return row[4],row[5]["backlog"]

    def test_05_persistent_alarm_priority_and_confirmed_refill(self):
        x=self.full()
        x.step(61)
        x.step(61)
        self.assertEqual(self.backlog(x),(False,1))
        state=x.action("state")
        self.assertEqual((state["overflow"],state["backlog"],len(state["queue"])),(1,1,n.MAX_QUEUE))
        self.assertNotIn("private-urgent",str(state))
        with x.ops.transaction(False) as con:
            blob,=con.execute("SELECT v FROM kv WHERE k LIKE 'backlog72.%'").fetchone()
            self.assertNotIn(b"private-urgent",blob)
        x.ctx["ops"]=x.ops=Operations(x.ops.root,x.key,clock=lambda:x.now)
        with patch.object(n,"publish",return_value=("sent",0)) as publish:
            x.step(3600)
            self.assertEqual(self.backlog(x),(False,0))
            x.step(1)
            x.step(61)
        self.assertEqual(["test","private-urgent","test"],[c.args[2]["body"] for c in publish.call_args_list])
        self.assertEqual(self.backlog(x),(True,0))
        self.assertEqual(n.runtime(x.ops)["overflow"],1)

    def test_05_failed_spool_rolls_back_cursor_and_change_of_route_dismisses(self):
        x=self.full()
        with patch.object(n,"_spill",side_effect=OSError),self.assertRaises(OSError):
            x.step(61)
        self.assertEqual(x.ops.get("ntfy35.source.books")["seq"],0)
        self.assertFalse(x.ops.get("notify72.1"))
        x.step(1)
        self.assertEqual(self.backlog(x),(False,1))
        x.cfg["categories"][1]["topic"]="second"
        state=x.save()
        self.assertEqual(state["backlog"],0)
        self.assertEqual(state["queue"],[])
        with patch.object(n,"publish") as publish:
            x.step(3600)
            publish.assert_not_called()

    def test_05_bulk_alerts_keep_individual_text_and_target(self):
        x=self.controller()
        for i in range(24):
            x.ops.notify(str(i),"Alarm "+str(i),"critical")
        x.step(61)
        self.assertEqual([r["body"] for r in n.runtime(x.ops)["queue"]],["Alarm "+str(i) for i in range(24)])


class Night(unittest.TestCase):
    def test_06_real_slot_both_timestamps_required(self):
        x=plan.Managed()
        self.addCleanup(x.doCleanups)
        x.setUp()
        at=int(dt.datetime(2027,1,2,4,0,tzinfo=plan.ZONE).timestamp())
        retry=at+900
        x.now=retry+7
        status=plan.receipt(x.now)
        for row in status["jobs"].values():
            row.update(last_slot=night69._last_slot(x.now,row["times"]),status="done")
        x.ops.notify("plan40."+plan.RETRY,"Alarm","critical")
        before=[("plan40."+plan.RETRY,"critical")]
        for delta,resource in [(-35,-15),(-35,3),(3,-15),(8,3),(3,8),(0,0),(3,3)]:
            with self.subTest(checked=delta,resources=resource):
                status["receipt59"]=dict(slot=status["jobs"][plan.SNAP]["last_slot"],checked=retry+delta,
                    lidarr_expected=False,snapraid=dict(status="unchanged",equal=5,changed=0,restarted=1,
                                                       started=at+4,finished=at+350))
                x.publish(status)
                snap=dict(resources40=True,timestamp=retry+resource,storage=False,snapraid=False)
                x.ctx["host"]=lambda q:snap
                managed40.tick(x.ctx,x.cfg,dt.datetime.fromtimestamp(x.now,plan.ZONE))
                success=0<=delta<=7 and 0<=resource<=7
                self.assertEqual(night69.overview(x.ops)["facts"]["storage"],"verified" if success else "unverified")
                self.assertEqual(x.notices(),before+([("plan40."+plan.RETRY,"recovered")] if success else []))

    def test_07_after_main_blocks_recovery_until_terminal(self):
        y=test_host71.Host()
        y.setUp()
        self.addCleanup(y.doCleanups)
        x=y.setup_night()
        x.status["receipt59"]["lidarr_expected"]=False
        key="plan40.media-nightly"
        x.db.notify(key,"Alarm","critical")
        for state in ("blocked","running","deferred","unknown","completed","completed"):
            with self.subTest(state=state):
                active=state not in ("deferred","completed")
                x.snap.update(phase_states={"neutarr_tail":state},inflight=active,last_ok=not active)
                x.tick()
                facts=night69.overview(x.db)["facts"]
                done=state=="completed"
                self.assertEqual(facts["media"],"verified" if done else "unverified")
                self.assertEqual(facts["neutarr_tail"],dict(unknown="unverified",completed="verified").get(state,state))
                self.assertEqual(y.ops.notices(x.db,key),["critical","recovered"] if done else ["critical"])
                summary=overview70.status(x.db)
                self.assertEqual(summary["counts"]["maintenance_open"],int(not done))
                self.assertEqual(summary["host_jobs"]["running"],int(state=="running"))
                if not done:
                    self.assertEqual(summary["entries"][0]["title"],"NeutArr-Nachlauf")

    def test_07_only_planned_deferral_counts_as_not_run(self):
        y=test_host71.Host()
        y.setUp()
        self.addCleanup(y.doCleanups)
        x=y.setup_night()
        x.snap.update(phase_states={"neutarr_tail":"deferred"},inflight=False,last_ok=True)
        x.snap["media_finished"]=x.now-60
        x.tick()
        self.assertEqual(night69.overview(x.db)["facts"]["neutarr_tail"],"not_run")
        self.assertEqual(night69.overview(x.db)["facts"]["media"],"verified")
        x.snap.update(phase_states={},inflight=True,last_ok=False)
        x.tick()
        self.assertEqual(night69.overview(x.db)["facts"]["media"],"unverified")
        x.snap.update(inflight=False,last_ok=True)
        x.cfg["tasks"]=[dict(id="neutarr_tail",enabled=True)]
        x.tick()
        self.assertEqual(night69.overview(x.db)["facts"]["media"],"unverified")
        x.snap.update(phase_states={"neutarr_tail":"completed"},
                      phase_ends40={"neutarr_tail":dict(night="2025-11-18",state="completed",at=x.now-1)})
        x.tick()
        self.assertEqual(night69.overview(x.db)["facts"]["media"],"unverified")
