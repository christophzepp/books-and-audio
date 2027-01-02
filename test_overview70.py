"""Cross-module regression tests with disposable databases and simulated services."""
import datetime as dt
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from cryptography.fernet import Fernet

import attention49
import backup25
import managed40
import night65
import overview70
import problems68
import reports22
import server67
import test_night69
from operations22 import Operations


class Dashboard(unittest.TestCase):
    def test_one_host_observation_everywhere_even_with_legacy_alarm(self):
        x=test_night69.Night()
        self.addCleanup(x.doCleanups)
        x.setUp()
        x.db.notify.side_effect = Operations.notify.__get__(x.db)
        x.db.put("timeline", {"at":x.now, "decisions":{"Wrong":"wartet"}})
        now=dt.datetime.fromtimestamp(x.now,night65.native.ZONE)
        with patch.object(managed40,"write"),patch.object(reports22,"deliver"):
            for state in ("failed","done"):
                x.jobs["snapraid-guard"]["status"]=state
                managed40.tick(x.ctx,x.cfg,now)
        with patch.object(server67,"endpoints",return_value=[]):
            findings=server67.scan(x.db,x.ctx,dict(x.rules,night="review"))
            problems68.observe(x.db,"server",findings,x.rules)
        summary=overview70.status(x.db)
        dashboard=overview70.dashboard(summary)
        self.assertNotIn("Wrong",str(dashboard))
        self.assertNotIn("DO_NOT_SEND",str(dashboard))
        self.assertTrue(dashboard["current"])
        cases=problems68.view(x.db,{"filter":"open"})
        control=list(attention49.control(x.db))
        self.assertEqual(len([v for v in control if v["title"]=="SnapRAID"]),1)
        self.assertEqual({v["case70"] for v in control}, {v["id"] for v in cases["entries"]})
        self.assertEqual(len(control),dashboard["counts"]["problems_open"])
        self.assertEqual(dashboard["counts"]["forecasts"],1)
        self.assertEqual(dashboard["counts"]["maintenance_open"],5)
        for days in (1,7):
            report=reports22.summary(x.db,now+dt.timedelta(seconds=1),days)
            self.assertIn(overview70.describe(summary),report)
            self.assertNotIn("DO_NOT_SEND",report)
        x.now+=80
        stale=overview70.status(x.db)
        self.assertFalse(stale["current"])
        self.assertIsNone(stale["waiting"])
        self.assertEqual(stale["counts"],summary["counts"])


class Local(unittest.TestCase):
    def setUp(self):
        self.now=1798875000
        path=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db=Operations(path/"test",Fernet.generate_key(),clock=lambda:self.now)
        self.enterContext(patch.object(managed40,"selected",return_value=False))
        self.enterContext(patch.object(server67,"host",return_value={}))

    def send(self, key, result, destination="server-health"):
        self.now+=5
        self.db.notify(key,"Test","critical")
        channel=dict(id="kanal",kind="ntfy",levels=["critical"],endpoint="https://invalid.local",
                     options=dict(topics=destination,password="NOT_PUBLIC"))
        config=dict(reports=dict(daily=False,weekly=False,channels=[channel]))
        def fake(*args,**kwargs):
            if result is None: raise TimeoutError
            if callable(result):return result()
            return result
        reports22.deliver(dict(ops=self.db),config,dt.datetime.now(),fake)

    def test_channel_recovery_bound_to_target_no_replays(self):
        self.send("n1",False)
        first=problems68.view(self.db,{"filter":"open"})["entries"][0]
        self.assertTrue(first["reports70"])
        self.assertEqual(first["task"],"maintenance.ntfy")
        self.assertNotIn("NOT_PUBLIC",str(first))
        self.assertNotIn("invalid.local",str(first))
        controls=[r for r in attention49.control(self.db) if r.get("reports70")]
        self.assertEqual([r["page"] for r in controls],["maintenance22"])
        self.send("n2",True,"another-target")
        self.assertEqual(overview70.status(self.db)["counts"]["delivery_open"],1)
        self.send("n3",None)
        self.assertIn("unklar",problems68.read(self.db)["items"][first["id"]]["note"])
        self.send("n4",True)
        self.assertEqual(overview70.status(self.db)["counts"]["delivery_open"],0)
        closed=problems68.read(self.db)["items"][first["id"]]
        self.assertEqual(closed["state"],"resolved")
        self.assertEqual(closed["receipt"]["evidence"]["seq"],4)
        with self.db.transaction(False) as con:
            self.assertEqual([r[0] for r in con.execute("SELECT state FROM deliveries ORDER BY seq")],
                             ["failed","sent","unknown","sent"])

    def test_interrupted_delivery_keeps_its_target_and_rejects_stale_scans(self):
        self.send("n1",False)
        old=list(overview70.delivery_findings(self.db))
        def interrupt():
            self.assertEqual(list(overview70.delivery_findings(self.db)),old)
            raise SystemExit
        with self.assertRaises(SystemExit):
            self.send("n2",interrupt)
        self.now+=301
        delayed=list(overview70.delivery_findings(self.db))
        self.assertEqual(delayed[0]["evidence"]["status"],"timeout")
        self.assertEqual(delayed[0]["key"],old[0]["key"])
        overview70.observe_reports(self.db)
        self.assertEqual(overview70.status(self.db)["counts"]["delivery_open"],1)
        self.send("n3",True)
        problems68.observe(self.db,"server",delayed,problems68.policy(self.db))
        rows=list(problems68.read(self.db)["items"].values())
        self.assertEqual([r["state"] for r in rows],["resolved"])
        self.assertEqual(rows[0]["receipt"]["evidence"]["seq"],3)

    def test_observation_disabled_no_extra_actions(self):
        self.db.put(problems68.CONFIG,dict(problems68.DEFAULT,server="off"))
        self.send("n1",False)
        self.assertFalse(problems68.read(self.db)["items"])
        view=problems68.view(self.db,{})
        self.assertEqual(view["open"],1)
        self.assertTrue(view["entries"][0]["transient"])
        self.assertFalse(view["entries"][0]["allowed"])
        self.assertEqual(overview70.status(self.db)["counts"]["delivery_open"],1)

    def test_only_open_lidarr_job_can_be_focused(self):
        item=dict(key="job",details={"job70":"j15"},task="music.import",evidence={},title="Test",reason="Offen")
        cfg=problems68.policy(self.db)
        problems68.observe(self.db,"library",[item],cfg)
        self.assertEqual(problems68.view(self.db,{})["entries"][0]["job70"],"j15")
        problems68.observe(self.db,"library",[dict(item,state="resolved")],cfg)
        self.assertNotIn("job70",problems68.view(self.db,{"filter":"resolved"})["entries"][0])

    def test_local_waiting_has_expiry(self):
        self.db.put("timeline",dict(at=self.now,decisions={"scan":"wartet auf Freigabe"}))
        self.assertEqual(overview70.status(self.db)["waiting"],1)
        self.now+=900
        self.assertIsNone(overview70.status(self.db)["waiting"])
        self.assertEqual(overview70.status(self.db)["decisions"],{})
        self.db.put("timeline",dict(at=self.now,plan="outdated",decisions={"scan":"wartet"}))
        self.assertFalse(overview70.status(self.db)["current"])

    def test_expanded_archive_splits_grants_credentials_and_runtime(self):
        for name,value in {
            "ntfy35.config":dict(config=dict(password="PRIVATE_PASS",token="PRIVATE_TOKEN",
                                             categories=[{"id":"test"}],zone="Europe/Berlin")),
            "problems68.policy":dict(problems68.DEFAULT,allow_replace=True),
            "cardcal26.policy":dict(interval=900,approval="PRIVATE_ALLOW",runs=["PRIVATE_RUN"]),
            "tracking26.policy":dict(enabled=True,signature="PRIVATE_BOUND",minimum=23),
            "dav26.config":dict(accounts={"x":{"password":"PRIVATE_DAV","found":["PRIVATE_CONTACT"]}},
                                 pairs={"ab":{"interval":300,"schedule":"auto","reviewed":True}},
                                 history=["PRIVATE_ITEM"]),
            "livetv26.approval":dict(source="PRIVATE_STREAM",selected=["test"],timeout=12),
        }.items():
            self.db.put(name,value)
        def setup(store, schema, entries):
            con=sqlite3.connect(self.db.root/(store+".sqlite"))
            self.addCleanup(con.close)
            con.execute("CREATE TABLE meta("+schema+")")
            for k,v in entries.items():
                con.execute("INSERT INTO meta VALUES(?,?)",(k,json.dumps(v)))
            con.commit()
        setup("music","k text,v text",dict(monitor45=dict(profiles=[{"interval":800,"auto":True}]),
              pipeline46=dict(options={"interval":600,"permissions":{"repair":True}}),
              **{"library47.profile":{"options":{"batch":3,"edit":True}},"pipeline46.case.test":"PRIVATE_JOB"}))
        setup("series22","key text,value text",{"catalog57.state":dict(config={"leader":"listenarr"},
                                                        views=["PRIVATE_CATALOG"])})
        name=backup25.run(self.db,"settings")
        doc=self.db.decode((backup25.directory(self.db)/name).read_bytes())
        self.assertNotIn("PRIVATE_",str(doc))
        self.assertNotIn("allow_replace",str(doc))
        self.assertNotIn("permissions",str(doc["settings"]))
        self.assertIn("music/pipeline46",doc["approvals"])
        self.assertIn("system/ntfy35.config",doc["connections"])
        self.assertEqual(len(doc["settings"]),10)
        before=backup25.simulate(self.db,name)
        self.assertTrue(before["coverage"])
        for section in ("diff","approvals","connections"):
            self.assertTrue(all(r["state"]=="unverändert" for r in before[section]))
        self.db.put("problems68.policy",problems68.DEFAULT)
        ntfy=self.db.get("ntfy35.config")
        ntfy["config"].update(password="PRIVATE_NEW")
        self.db.put("ntfy35.config",ntfy)
        self.db.put("cardcal26.policy",dict(self.db.get("cardcal26.policy"),runs=["NEW"],interval=700))
        self.db.put("dav26.config",dict(self.db.get("dav26.config"),history=["NEW"]))
        after=backup25.simulate(self.db,name)
        self.assertNotIn("PRIVATE_",str(after))
        for group,changed in (("approvals","problems68.policy"),("connections","ntfy35.config"),("diff","cardcal26.policy")):
            self.assertEqual([r["name"] for r in after[group] if r["state"]!="unverändert"],["system/"+changed])
        self.assertEqual(self.db.get("problems68.policy"),problems68.DEFAULT)

    def test_only_active_cleanup_profile_in_settings(self):
        from music_audio import digest
        clients={"Musik Süd":{"kind":"sab","apiToken":"PRIVATE_TOKEN"}}
        key="care25.clients."+digest(["Musik Süd",clients["Musik Süd"]])
        con=sqlite3.connect(self.db.root/"music.sqlite")
        self.addCleanup(con.close)
        con.execute("CREATE TABLE meta(k text,v text)")
        for k,v in (("clients",clients),(key,dict(delay=9,purge=True,basic="PRIVATE_USER")),
                    (key+".test","PRIVATE_TEST"),(key+".live","PRIVATE_LIVE"),
                    ("care25.clients."+"a"*64,"PRIVATE_OLD")):
            con.execute("INSERT INTO meta VALUES(?,?)",(k,json.dumps(v)))
        con.commit()
        name=backup25.run(self.db,"settings")
        doc=self.db.decode((backup25.directory(self.db)/name).read_bytes())
        self.assertNotIn("PRIVATE_",str(doc))
        profile="music/care25.client_profiles"
        self.assertEqual(doc["settings"][profile],{"Musik Süd":{"delay":9}})
        self.assertIn(profile,doc["approvals"])
        self.assertIn(profile,doc["connections"])

    def test_old_archive_compatible_never_applied(self):
        self.db.put("schedule",dict(mode="compare",start="22:00"))
        name=backup25.run(self.db,"settings")
        path=backup25.directory(self.db)/name
        path.write_bytes(self.db.encode(dict(version=1,settings={"system/schedule":dict(mode="active")})))
        result=backup25.simulate(self.db,name)
        self.assertTrue(result["legacy"])
        self.assertIn("eingeschränkt",result["diff"][0]["state"])
        self.assertEqual(self.db.get("schedule")["mode"],"compare")
