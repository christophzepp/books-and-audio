"""Exercise the API, real persisted schedules and the sanitized read-only inventory."""
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from cryptography.fernet import Fernet
import host22
import maintenance22 as m
import media_plan36
import night36
import night_host36 as probe
from operations22 import Operations,digest


class Night(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.now=dt.datetime(2026,12,28,22,10,tzinfo=night36.BERLIN)
        self.ops=Operations(Path(tmp.name),Fernet.generate_key(),lambda:self.now.timestamp())
        self.snap=dict(night36=True,backup=False,storage=False,snapraid=False,timer_active=True,
                       heavy_busy=False,busy=[],free_gib=240,inflight=False)
        self.calls=[]
        self.host={}
        def contact(req):
            self.calls.append(req)
            if req["op"]=="status":
                return dict(self.snap,timestamp=self.now.timestamp())
            if req["op"]=="night36":
                return self.host
            if req["op"]=="execute":
                return {"state":"running"}
            return {}
        self.ctx=dict(ops=self.ops,host=contact)
        self.plan=m.validate({**m.DEFAULTS,**media_plan36.preset()})
        self.rows={t["id"]:t for t in self.plan["tasks"]}
        self.snap.update(media36_tasks=list(self.rows),approved_tasks={
            name:digest(m.template(t)) for name,t in self.rows.items()})

    def call(self,action,**kw):
        base=self.ops.get("schedule",m.DEFAULTS)
        return m.handle(action,{"revision":digest(base),**kw},self.ctx)

    def test_legacy_and_confirmation(self):
        before=self.call("status")
        self.assertNotIn("protection36",before["config"])
        self.assertEqual(before["plan"],m.signature(m.DEFAULTS))
        self.assertEqual(len(before["night36"]["media"]),28)
        self.assertTrue(all(x["state"]=="missing" for x in before["night36"]["media"]))
        for kw in ({},{"confirm":1},{"confirm":True,"replace_ids":["lidarr_files"]},
                   {"confirm":True,"tasks":[]},{"confirm":True,"revision":"stale"}):
            with self.assertRaises(ValueError):
                self.call("preset36",**kw)
        self.call("preset36",confirm=True)
        status=self.call("status")
        self.assertEqual(len(status["preview"]),196)
        self.assertFalse(any(r["overlap"] for r in status["preview"]))
        self.assertTrue(all(r["state"]=="match" for r in status["night36"]["media"]))
        self.assertEqual(status["config"]["mode"],"compare")
        self.assertEqual({r["op"] for r in self.calls},{"status","night36"})
        self.call("restore")
        self.assertEqual(self.ops.get("schedule"),dict(m.DEFAULTS,paused=True))

    def test_keep_local_edits_and_restrict_replacements(self):
        custom=m.task_definition(dict(id="extra",target="jellyfin",action="check"))
        org=dict(self.rows["neutarr_evening"],enabled=False)
        old=m.validate(dict(m.DEFAULTS,paused=True,interval=21,min_free=275,tasks=[custom,org],
                       protection36={"weekly_scrub_day":1},reports={"daily":"06:45","weekly":"","channels":[]}))
        self.ops.put("schedule",old)
        self.call("preset36",confirm=True,replace_ids=[])
        saved=self.ops.get("schedule")
        for key in ("reports","paused","interval","min_free","protection36"):
            self.assertEqual(saved[key],old[key])
        self.assertIn(org,saved["tasks"])
        self.assertIn(custom,saved["tasks"])
        self.assertEqual(len(saved["tasks"]),29)
        self.call("preset36",confirm=True,replace_ids=[org["id"]])
        self.assertIn(self.rows[org["id"]],self.ops.get("schedule")["tasks"])
        self.ops.put("schedule",dict(old,mode="active"))
        with self.assertRaises(ValueError):
            self.call("preset36",confirm=True)

    def test_unknown_run_blocks_preset(self):
        with self.ops.transaction() as con:
            con.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?)",("x","2020-12-01","lost","unknown",1,"","pending"))
        with self.assertRaises(ValueError):
            self.call("preset36",confirm=True)
        self.assertIsNone(self.ops.get("schedule"))

    def test_forecast_saves_without_writes_to_host(self):
        self.call("configure",settings={"protection36":{"backup_time":"00:45","retry_interval":30}})
        status=self.call("status")
        self.assertEqual(status["protected"]["backup"],"00:45")
        self.assertEqual(len([r for r in status["night36"]["calendar"] if "Nachholen prüfen" in r["label"]]),6)
        for settings in (dict(protection36={"retry_start":"03:45"}),dict(interval=True),
                         dict(protection36={"command":"x"})):
            with self.assertRaises(ValueError):
                self.call("configure",settings=settings)
        self.assertEqual({r["op"] for r in self.calls},{"status","night36"})

    def test_observer_crossing_second_boundary(self):
        self.now = self.now.replace(microsecond=980000)
        contact = self.ctx["host"]
        offset = 0

        def delayed(req):
            if req["op"] == "night36":
                self.now += dt.timedelta(milliseconds=50)
                self.host.update(version=1, timestamp=int(self.now.timestamp()) + offset)
            return contact(req)

        self.ctx["host"] = delayed
        fresh = self.call("status")["night36"]
        self.assertEqual(fresh["timestamp"], int(self.now.timestamp()))
        for offset in (2, -61):
            self.assertIsNone(self.call("status")["night36"]["timestamp"])

    def test_snapshot_is_bounded_and_stale_clock_cannot_confirm(self):
        self.snap.pop("night36")
        self.call("status")
        self.assertEqual(self.calls,[dict(op="status")])
        self.snap["night36"]=True
        self.host=dict(version=1,timestamp=self.now.timestamp(),
            timers={"media":dict(times=["19:45","22:00"],active=True,persistent=False),
                    "storage":dict(times=["04:15"],active=True,persistent=False),
                    "backup":dict(times=["01:30"],active=False,persistent=True)},
            units={"media-nightly":{"failed":True}},
            settings={"tdarr":{"max_source_bytes":50*2**30,"minimum_saving_ratio":.15,"secret":"RAW_SECRET"}},
            blocked={"id":"ta_metadata","inflight":True},extra="RAW_SECRET")
        result=self.call("status")["night36"]
        self.assertNotIn("RAW_SECRET",json.dumps(result))
        info={x["id"]:x["state"] for x in result["actual"]}
        for key in ("media","tdarr.max_source_bytes","tdarr.minimum_saving_ratio"):
            self.assertEqual(info[key],"match")
        self.assertEqual(info["snapraid"],"unavailable")
        for key in ("backup","storage","unit.media-nightly"):
            self.assertEqual(info[key],"different")
        self.assertIn("ta_metadata"," ".join(result["gaps"]))
        self.host["timestamp"]-=61
        self.assertTrue(all(r["state"]=="unavailable" for r in self.call("status")["night36"]["actual"]))

    def test_systemd_times_persistence_and_multiple_rules(self):
        def run(argv,**kw):
            self.assertEqual(argv[:2],["/usr/bin/systemctl","show"])
            return SimpleNamespace(stdout="""Id=media-nightly.timer
LoadState=loaded
ActiveState=active
Persistent=no
TimersCalendar={ OnCalendar=*-*-* 19:45:00 Europe/Berlin ; next_elapse=... }
TimersCalendar={ OnCalendar=*-*-* 22:00:00 Europe/Berlin ; next_elapse=... }

Id=storage-maintenance-retry.timer
LoadState=loaded
ActiveState=active
Persistent=no
TimersCalendar={ OnCalendar=*-*-* 5..6:0,15,30,45:00 Europe/Berlin ; next_elapse=... }
TimersCalendar={ OnCalendar=*-*-* 4:15,30,45:00 Europe/Berlin ; next_elapse=... }

Id=media-nightly.service
LoadState=loaded
ActiveState=failed
Result=exit-code""")
        timers,units=probe.system_units(run)
        self.assertEqual(timers["media"]["times"],["19:45","22:00"])
        self.assertEqual(len(timers["storage"]["times"]),11)
        self.assertTrue(units["media-nightly"]["failed"])
        with self.assertRaises(ValueError):
            probe.expand("Mon *-*-* 19:45:00 UTC")

    def test_watch_period_distinguishes_start_and_completion(self):
        boot=("TimersMonotonic", "{ OnBootUSec=5min ; next_elapse=... }")
        completed=("TimersMonotonic","{ OnUnitInactiveUSec=1min ; next_elapse=... }")
        seen=probe.watch("koillection-guard-review",[boot,completed],"active","no")
        self.assertEqual(seen,dict(interval=60,boot=300,persistent=False,active=True))
        with self.assertRaises(ValueError):
            probe.watch("service-watch",[boot,completed],"active","no")
        self.host=dict(version=1,timestamp=self.now.timestamp(),timers={"koillection-guard-review":seen})
        def state():
            return next(x for x in self.call("status")["night36"]["actual"] if x["id"]=="timer.koillection-guard-review")["state"]
        self.assertEqual(state(),"match")
        self.call("configure",settings={"protection36":{"koillection-guard-review":120}})
        self.assertEqual(state(),"different")
        with self.assertRaises(ValueError):
            self.call("configure",settings={"protection36":{"books-kernel35":True}})

    def test_does_not_execute_runner_or_disclose_selectors(self):
        def read(path):
            if path.endswith("runner.py"):
                return b"raise AssertionError()\nPHASES=[('ta_metadata','ta','private_arg',90,False)]"
            if path.endswith("active.json"):
                return b'{"status":"blocked","phases":[{"name":"ta_metadata","status":"blocked","may_be_running":false}]}'
            raise PermissionError
        with patch.object(probe.time,"time",return_value=self.now.timestamp()):
            self.host=probe.snapshot(read,lambda:({},{}))
        self.assertNotIn("private_arg",json.dumps(self.host))
        self.assertEqual(self.host["blocked"]["id"],"ta_metadata")
        compare=lambda:next(x for x in self.call("status")["night36"]["actual"] if x["id"]=="phase.ta_metadata")
        self.assertEqual(compare()["state"],"different")
        self.host["phases"]["ta_metadata"]["selector"]=probe.selector("ta","check_reindex")
        self.assertEqual(compare()["state"],"match")

    def test_authorizations_bind_actual_templates(self):
        grants=host22.approved_templates({"approved":night36.approvals()})
        self.assertEqual({name:digest(t["template"]) for name,t in grants.items()},self.snap["approved_tasks"])
        night36.verify_native(self.plan,self.rows)
        task=self.rows["tdarr_video"]
        for p in ({"max_files":10},{"playback":False},{"min_start_minutes":False},{"encoder_end":"23:59"}):
            with self.assertRaises(ValueError):
                self.call("upsert",task=dict(task,params={**task["params"],**p}))
        changed=dict(task,params=dict(task["params"],max_files=1))
        night36.verify_task(changed)
        with self.assertRaises(ValueError):
            night36.verify_native(self.plan,["tdarr_video"])

    def test_tail_needs_prior_backup_and_current_evidence(self):
        self.now=m.when(self.now.date(),"02:10",self.now.tzinfo)
        day=str(m.night(self.now))
        task=self.rows["neutarr_tail"]
        stamp=self.now.timestamp()
        snap=dict(self.snap,timestamp=stamp,backup_ok=day,backup_finished=stamp-900,media_finished=stamp-60)
        def can(**kw):
            return m.decide(task,self.plan,self.now,dict(snap,**kw),task["deps"])=="bereit"
        self.assertTrue(can())
        self.assertFalse(can(backup_finished=stamp-59))
        self.assertFalse(can(media_finished=stamp+1))
        self.assertFalse(can(backup_finished=stamp-86400))
        self.assertFalse(can(backup_ok=None))

    def test_expired_slot_never_dispatches_a_generic_command(self):
        self.now=m.when(self.now.date(),"00:15",self.now.tzinfo)
        day=str(m.night(self.now))
        task=self.rows["tdarr_video"]
        snap=dict(self.snap,timestamp=self.now.timestamp())
        self.assertEqual(m.decide(task,self.plan,self.now,dict(snap,media36_tasks=[]),task["deps"]),"Restzeit zu kurz")
        self.assertEqual(m.decide(task,self.plan,self.now,snap,task["deps"]),"Rückstellung prüfen")
        self.snap.update(completed={day:list(self.rows)[:4]},timer_active=False,owner=m.signature(self.plan))
        self.ops.put("schedule",dict(self.plan,mode="active"))
        with patch("reports22.deliver"):
            m.tick(self.ctx)
        req,=[r for r in self.calls if r["op"]=="execute"]
        self.assertEqual(req["task"],"tdarr_video")
        self.assertEqual(req["minutes"],2)
        self.assertLess(req["before"],req["deadline"])

    def test_neutarr_ledger_crosscheck(self):
        now=self.now.timestamp()
        proof=dict(run_id=str(self.now.date()),open_jobs=[],
                   phases=[dict(phase="evening",finished=now-20,reason="window_closed")])
        item=dict(proof,state="window_closed")
        def result(**change):
            return media_plan36.ledger_outcome(item,"evening",str(self.now.date()),now,dict(proof,**change))
        self.assertEqual(result(),"completed")
        for change in (dict(open_jobs=[1]),dict(run_id="2019-01-01"),dict(phases=[]),
                       dict(phases=proof["phases"]*2),dict(status="blocked"),
                       dict(phases=[dict(proof["phases"][0],finished=now-15)])):
            self.assertEqual(result(**change),"unknown")
        item["state"]="lease_closed"
        self.assertEqual(result(),"unknown")

    def test_native_deferred_permits_successor_without_marking_done(self):
        day=str(m.night(self.now))
        self.snap.update(completed={day:["neutarr_handoff","ta_metadata","ta_thumbnails"]},
                         deferred={day:["tdarr_video"]})
        self.ops.put("schedule",self.plan)
        result=self.call("status")
        self.assertEqual(result["decisions"]["sonarr_files"],"bereit")
        self.assertEqual(result["decisions"]["tdarr_video"],"zurückgestellt")

    def test_reserve_and_playback(self):
        task=self.rows["jellyfin_trickplay"]
        day=self.now.date()
        start,end,finish=m.span(task,self.plan,day,self.now.tzinfo)
        self.assertEqual(end,m.when(day,"02:25",self.now.tzinfo).timestamp()-1)
        self.assertEqual(finish,m.when(day,"02:30",self.now.tzinfo).timestamp())
        for busy in ("jellyfin","audiobookshelf"):
            snap=dict(self.snap,busy=[busy],timestamp=self.now.timestamp())
            self.assertIn("Wiedergabe",m.decide(task,self.plan,self.now,snap,task["deps"]))


if __name__=="__main__":
    unittest.main()
