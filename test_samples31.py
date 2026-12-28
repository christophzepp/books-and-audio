"""No external calls. Playback metadata and a fake provider response only."""
import time
from unittest.mock import patch

import care25_library as lib
import discovery25_samples as clips
import music22
from test_discovery23_native import Case


class Sampler(Case):
    def setUp(self):
        super().setUp()
        with music22.database(self.ctx) as db:
            db.put("config",dict(db.config,recommendations=True))
        for src in ("youtube","spotify"):
            music22.handle("discovery_save",{"source":src,"key":"sample_test_key"},self.ctx)
        self.act("save",config=self.act("state")["config"])
        self.data=dict(batch="b",ids=["x","y"],providers=["local"],consent=True)
        self.entry=dict(id="a"*32,status="inspected",ext=".mp3",hash="b"*64,
                        proof={"tags":{"artist":"X","title":"Own title"},"pcm":"c"*64})
        with music22.database(self.ctx) as db:
            db.put("radio24",[dict(batch="b",at=time.time(),rows=[
                dict(id="x",artist="X"),dict(id="y",artist="Y")])])
            db.put("audio-entry:"+self.entry["id"],self.entry)

    def act(self,action,**kw):
        if action!="state":
            kw["revision"]=self.invoke("studio_state")["revision"]
        return self.invoke("studio_"+action,**kw)

    def test_local_only_reorder_restore_and_scope(self):
        with patch.object(clips,"request",side_effect=AssertionError):
            data=self.act("samples",**self.data)
            x,y=data["samples"]
            self.assertEqual(x["sources"][0]["preview"],"/api/care-audio/"+"a"*32)
            self.assertEqual(y["sources"][0]["status"],"missing")
            result=self.act("samples",batch="b",restore=True,ids=["y","x"])
            self.assertEqual([r["id"] for r in result["samples"]],["y","x"])
            self.assertEqual(result,self.act("samples",batch="b",restore=True))
            with music22.database(self.ctx) as db:
                db.put("audio-entry:"+self.entry["id"],dict(self.entry,status="changed"))
                db.put(lib.STORE+".audio."+"f"*32,dict(self.entry,id="f"*32,scope="stale"))
            stale=self.act("samples",batch="b",restore=True)
            self.assertFalse(any(row["preferred"] for row in stale["samples"]))
            self.act("samples",batch="b",restore=True,ids=["y"])
            with self.assertRaises(ValueError):
                self.act("samples",batch="b",restore=True,ids=["x"])
            self.act("samples",batch="b",clear=True)
            with self.assertRaises(ValueError):
                self.act("samples",batch="b",restore=True)

    def test_official_links_fallback_cache_and_denied_legacy_audio(self):
        def fake(url,args,headers):
            if "youtube" in url:
                return {"items":[]}
            return {"tracks":{"items":[dict(artists=[{"name":"Y"}],name="T",id="B"*22,
                                             preview_url="https://p.scdn.co/mp3-preview/"+"a"*24)]}}
        with patch.object(clips,"request",side_effect=fake) as req:
            p=dict(self.data,providers=["youtube","local","spotify"])
            with self.assertRaises(ValueError):
                self.act("samples",**dict(p,consent=False))
            self.assertEqual(req.call_count,0)
            result=self.act("samples",**p)
            x,y=result["samples"]
            self.assertTrue(x["fallback"])
            self.assertEqual(x["preferred"],"local")
            self.assertTrue(y["fallback"])
            self.assertEqual(y["preferred"],"spotify")
            self.assertEqual(y["sources"][2]["href"],"https://open.spotify.com/track/"+"B"*22)
            self.assertNotIn("scdn.co",str(result))
            self.assertEqual(self.act("samples",batch="b",restore=True),result)
            self.assertEqual(req.call_count,4)
        with patch.object(clips.requests,"Session",side_effect=AssertionError):
            with self.assertRaises(ValueError):
                clips.serve(None,"preview","a"*32,None)

    def test_verified_local_profile_and_provider_independence(self):
        with music22.database(self.ctx) as db:
            db.put(lib.STORE+".audio."+"f"*32,
                   dict(self.entry,id="f"*32,scope=lib.scope(lib.profile(db))))
        def fake(ctx,artist,provider,profile):
            if provider=="spotify":
                raise OSError
            return dict(title="External result",video="A"*11)
        with patch.object(clips,"query",side_effect=fake):
            x=self.act("samples",**dict(self.data,providers=["spotify","youtube","local"]))["samples"][0]
            self.assertEqual(x["sources"][0]["status"],"failed")
            self.assertEqual(x["sources"][1]["href"],"https://www.youtube.com/watch?v="+"A"*11)
            self.assertEqual(x["sources"][2]["preview"],"/api/care-audio/"+"f"*32)
            self.assertTrue(x["fallback"])
