import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cryptography.fernet import Fernet
import backup25
import lidarr29 as l
import runtime22
import test_admin_web as web


class Profile(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,{"BA_LIDARR29":"1","BA_LIDARR29_LIVE":"0"}))
        self.now=2000
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ops=l.Operations(self.root,Fernet.generate_key(),clock=lambda:self.now)
        self.secrets=dict(lidarr_key="fixture-lidarr",tidarr_key="fixture-tidarr")
        self.config=dict(l.DEFAULT,enabled=True,interval=0)

    def save(self):
        return l.handle("save",dict(revision=0,config=self.config,secrets=self.secrets),self.ops)

    def test_strict_origins_and_bounds(self):
        for changes in (dict(workers=True),dict(workers=5),dict(cooldown_hours=-1),dict(cooldown_hours=169),
                        dict(interval=299),dict(interval=86401),dict(extra=1),dict(country="USA"),
                        dict(lidarr_url="http://user:pw@lidarr:8686"),dict(sab_url="http://example.org:8080"),
                        dict(tidarr_url="http://tidarr:8484/path")):
            with self.assertRaises(ValueError):
                l.validate(dict(self.config,**changes))
        self.assertEqual(l.validate(dict(self.config,country='at',cooldown_hours=0))['country'],'AT')

    def test_keys_encrypted_not_returned_and_origin_change_requires_reentry(self):
        result=self.save()
        self.assertTrue(result['credentials']['lidarr_key'])
        for key in self.secrets.values():
            self.assertNotIn(key,json.dumps(result))
            self.assertNotIn(key.encode(),self.ops.db.read_bytes())
        with self.assertRaises(ValueError):
            self.save()
        with patch.dict(os.environ,{"BA_LIDARR29_LIDARR_ORIGINS":"http://alternate:8686"}):
            with self.assertRaisesRegex(ValueError,"Schlüssel neu"):
                l.handle("save",dict(revision=1,config=dict(self.config,lidarr_url="http://alternate:8686")),self.ops)

    def test_pin_files_only_to_server_origins_and_no_disabled_activation(self):
        key=self.root/"service"
        key.write_text("fixture-from-file")
        with patch.dict(os.environ,{"BA_LIDARR29_LIDARR_KEY_FILE":str(key),"BA_LIDARR29":"0"}):
            self.assertIn("lidarr_key",l.keys(l.IDLE))
            self.assertFalse(l.keys(dict(l.IDLE,config=dict(self.config,lidarr_url="http://alternate:8686"))))
            with self.assertRaises(ValueError):
                self.save()
            self.assertNotIn("lidarr29",runtime22.commands())
        self.assertEqual(runtime22.commands()["lidarr29"],["lidarr29.py"])

    def test_only_fresh_exact_report_can_enter_host_approved_live(self):
        self.save()
        with self.assertRaises(ValueError):
            l.permit(self.ops)
        profile=self.ops.get(l.PROFILE)
        self.assertFalse(l.due(profile,None,self.now))
        l.handle("compare",{"revision":1},self.ops)
        self.assertTrue(l.due(profile,self.ops.get(l.REPORT),self.now))
        l.compare(self.ops,profile,lambda *_:dict(state="match",checks=[dict(passed=True)]*7))
        permission=l.permit(self.ops)
        self.assertNotIn(permission,json.dumps(l.state(self.ops)))
        self.now+=601
        with self.assertRaises(ValueError):
            l.permit(self.ops)
        with patch.dict(os.environ,{"BA_LIDARR29_LIVE":"1","BA_LIDARR29_APPROVAL":"unverified"}):
            self.assertNotEqual(l.mode(profile),"live")
            with self.assertRaises(ValueError):
                l.handle("compare",dict(revision=1),self.ops)
            os.environ["BA_LIDARR29_APPROVAL"]=permission
            self.assertEqual(l.mode(profile),"live")
            self.assertNotEqual(l.mode(dict(profile,revision=2)),"live")
            with self.assertRaises(ValueError):
                l.handle("save",dict(revision=1,config=self.config),self.ops)

    def test_tune_is_deferred_cannot_change_secrets_or_service_addresses(self):
        self.save()
        profile=self.ops.get(l.PROFILE)
        desired=dict(revision=0,workers=3,country="AT",cooldown_hours=36)
        payload=dict(revision=1,tuning=desired)
        with self.assertRaises(ValueError):
            l.handle("tune",payload,self.ops)
        with patch.dict(os.environ,{"BA_LIDARR29_LIVE":"1","BA_LIDARR29_APPROVAL":l.identity(profile)}):
            for bad in (dict(desired,lidarr_url="http://other:8686"),dict(desired,workers=10),dict(desired,secrets={})):
                with self.assertRaises(ValueError):
                    l.handle("tune",dict(payload,tuning=bad),self.ops)
            state=l.handle("tune",payload,self.ops)
            self.assertTrue(state["tuning"]["pending"])
            self.assertEqual(state["config"],self.config)
            with self.assertRaises(ValueError):
                l.handle("tune",payload,self.ops)
            self.ops.put(l.ACTIVE,self.ops.get(l.TUNE))
            self.assertFalse(l.state(self.ops)["tuning"]["pending"])
            self.assertEqual(l.state(self.ops)["config"]["country"],"AT")
            self.assertEqual(l.effective(profile,self.ops.get(l.ACTIVE))["workers"],3)

    def test_concurrent_save_discards_old_result(self):
        self.save()
        l.handle("compare",dict(revision=1),self.ops)
        def run(*_):
            l.handle("save",dict(revision=1,config=self.config),self.ops)
            return dict(state="match",checks=[])
        l.compare(self.ops,self.ops.get(l.PROFILE),run)
        self.assertIsNone(self.ops.get(l.REPORT))

    def test_scheduler_heartbeat_backup(self):
        self.save()
        profile=self.ops.get(l.PROFILE)
        profile["config"]["interval"]=600
        report=dict(state="different",revision=1,at=self.now)
        self.assertFalse(l.due(profile,report,self.now+599))
        self.assertTrue(l.due(profile,report,self.now+600))
        self.ops.put(l.BEAT,dict(pid=44,at=self.now,ok=True))
        self.assertTrue(l.healthy(self.ops,44))
        self.assertFalse(l.healthy(self.ops,45))
        self.now+=90
        self.assertFalse(l.healthy(self.ops,44))
        self.assertIn("system/lidarr29.config",backup25.export(self.ops))
        folder=self.root/"lidarr29"
        folder.mkdir()
        (folder/"checks.sqlite").touch()
        self.assertIn("lidarr29/checks.sqlite",dict(backup25.paths(self.ops)))


class Endpoint(unittest.TestCase):
    setUp=web.WebTests.setUp
    tearDown=web.WebTests.tearDown
    request=web.WebTests.request
    bootstrap=web.WebTests.bootstrap

    def test_authenticated_same_origin_only(self):
        self.server.operations=l.Operations(self.root/"automation",Fernet.generate_key())
        path="/api/lidarr29/state"
        self.request("GET","/api/session")
        self.assertEqual(self.request("POST",path,{})[0],401)
        self.bootstrap()
        self.assertEqual(self.request("POST",path,{},csrf=False)[0],403)
        self.assertEqual(self.request("POST",path,{},origin=False)[0],403)
        self.assertEqual(self.request("POST",path,{})[0],200)
        self.assertEqual(self.request("POST","/api/lidarr29/permit",{})[0],400)
        self.assertEqual(self.request("GET","/lidarr29.js")[0],200)
