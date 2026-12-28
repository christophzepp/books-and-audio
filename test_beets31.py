"""Temporary stores, isolated CLI mocks, generated neutral fixture signals only."""
import io,json,os,tarfile,shutil,tempfile,unittest,hashlib
from pathlib import Path
from unittest.mock import patch,MagicMock
import beets31 as b
import beets31_media as media
import beets31_packages as packages
import beets31_local as local
import test_care25
import music_audio
import care25_tags
import care25_library as lib

class Studio(unittest.TestCase):
    def setUp(self):
        self.case=test_care25.Care25()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.db=self.case.db
        self.ctx=self.case.ctx
        self.root=self.case.root.resolve()
        self.music=self.root/"Musik"
        self.music.mkdir()
        self.enterContext(patch.dict(os.environ,BA_BEETS31_ROOTS=json.dumps({"extern":str(self.music)}),
                           BA_BEETS31_INBOX=str(self.root),BA_BEETS31_TARGET="/downloads"))
        self.db.put(lib.STORE,dict(online=True))
        # Fixture dirs are not real Docker mounts.
        original=b.mapped
        def fake(value,touch=False):
            dest=original(value,touch=False)
            if touch and dest!=self.music:
                dest.mkdir(parents=True,exist_ok=True)
            return dest
        self.enterContext(patch.object(media,"mapped",side_effect=fake))
        self.enterContext(patch.object(b,"mapped",side_effect=fake))

    def call(self,op,**kw):
        return self.case.call("work31_"+op,revision=b.revision(b.profile(self.db)),confirm=True,**kw)

    def save(self,**kwargs):
        self.call("save",config=dict(b.DEFAULT,enabled=True,root="extern",**kwargs))

    def test_idle_without_access_then_interval(self):
        with patch.object(media,"next_file") as walk:
            lib.tick(self.db,self.ctx,999999)
            walk.assert_not_called()
        with self.assertRaises(music_audio.Review):
            self.save(days=6,lyrics=True)
        self.save(days=7,lyrics=True)
        lib.tick(self.db,self.ctx,999999)
        first=self.call("status")["scans"]["lyrics"]["end"]
        lib.tick(self.db,self.ctx,first+604799)
        self.assertEqual(self.call("status")["scans"]["lyrics"]["end"],first)
        lib.tick(self.db,self.ctx,first+604800)
        self.assertEqual(self.call("status")["scans"]["lyrics"]["end"],first+604800)

    def test_restore_with_conflict_guard(self):
        path=self.music/"Titel.lrc"
        path.write_bytes(b"old")
        source=self.root/"patch"
        source.write_bytes(b"new")
        before=music_audio.stamp(path.stat())
        self.assertTrue(media.commit(self.db,self.ctx,"extern",self.music,Path(path.name),source,before,"lyrics"))
        uid=self.call("status")["receipts"][0]["id"]
        path.write_bytes(b"newer")
        with self.assertRaises(music_audio.Review):
            self.call("undo",id=uid)
        path.write_bytes(b"new")
        self.call("undo",id=uid)
        self.assertEqual(path.read_bytes(),b"old")

    def test_crash_recovery_and_links(self):
        path=self.music/"Titel.lrc"
        source=self.root/"patch"
        source.write_bytes(b"data")
        with patch.object(media,"publish",side_effect=OSError):
            with self.assertRaises(OSError):
                media.commit(self.db,self.ctx,"extern",self.music,Path(path.name),source,None,"lyrics")
        pending=media.receipts(self.db)[0]
        self.assertEqual(pending["state"],"prepared")
        self.assertTrue(self.call("undo",id=pending["id"])["restored"])
        os.link(source,path)
        with self.assertRaises(music_audio.Review):
            media.commit(self.db,self.ctx,"extern",self.music,Path(path.name),source,None,"lyrics")

    def test_paths(self):
        self.assertEqual(lib.destination(dict(destinations=["A => @extern/Reihe (Live)","A/B => @extern/Best of"]),{},
                                         [{"inbox24":"A/B/CD1"}]),"@extern/Best of")
        for path in ("@extern/..","@extern//x","@missing","/etc"):
            with self.assertRaises(music_audio.Review):
                lib.target_folder(path)

    def test_helper_headers_and_confinement(self):
        cfg=dict(b.DEFAULT,mode="helper")
        with patch.dict(os.environ,BA_BEETS31_KEY="unique-value-secret",BA_BEETS31_URL="https://beets.example"),\
             patch("requests.Session") as ctor:
            request=ctor.return_value.__enter__.return_value.request
            reply=request.return_value.__enter__.return_value
            reply.status_code=200
            reply.iter_content.return_value=[b'{"rc":0,"output":"secret"}']
            self.assertEqual(b.external(cfg,"import","a"*32),{"busy":False})
            call=request.call_args
            self.assertEqual(call.args,("POST","https://beets.example/import"))
            self.assertEqual(call.kwargs["headers"]["X-Helper-Key"],"unique-value-secret")
            self.assertFalse(call.kwargs["allow_redirects"])
            self.assertEqual(call.kwargs["json"]["path"],"/downloads/"+"a"*32)
            reply.status_code=409
            self.assertTrue(b.external(cfg,"import","b"*32)["busy"])
            reply.status_code=401
            with self.assertRaises(music_audio.Review):
                b.external(cfg,"status")

    def test_isolation_and_owned_templates(self):
        policy=dict(image="sha256:"+"a"*64,templates={"capitalize":"title.capitalize()"})
        self.assertIn("-it",local.isolated(policy["image"],True))
        self.assertRaises(ValueError,local.isolated,"latest",True)
        with patch.object(local,"execute",return_value=b'"Result"') as fn:
            result=local.dispatch(policy,dict(operation="template",name="capitalize",tags=dict(title="x")))
            self.assertEqual(result["value"],"Result")
            cmd=fn.call_args.args[0]
            self.assertTrue({"--network=none","--read-only","--cap-drop=ALL","--user=65534:65534"}<=set(cmd))
            self.assertNotIn("-v",cmd)
            with self.assertRaises(ValueError):
                local.dispatch(policy,dict(operation="template",name="other",tags={}))
        with patch.dict(os.environ,BA_BEETS31_TEMPLATES="capitalize"),patch.object(local,"call",return_value={"value":"X"}):
            self.assertEqual(care25_tags.expression("@capitalize",{"title":"x"}),"X")
            with self.assertRaises(music_audio.Review):
                care25_tags.expression("@other",{})

    def test_fixed_exec(self):
        policy=dict(container="beets",target="/downloads")
        req=dict(operation="import",timeout=60,options=b.DEFAULT,folder="0"*32)
        with patch.object(local,"execute") as run:
            local.dispatch(policy,req)
            cmd=run.call_args.args[0]
            self.assertEqual(cmd[:5],["docker","exec","-i","beets","beet"])
            self.assertEqual(cmd[-5:],["import","-q","-m","-P","/downloads/"+"0"*32])
            self.assertEqual(run.call_args.args[2]["match"]["strong_rec_thresh"],0.04)
            for op in ("shell","stop"):
                with self.assertRaises(ValueError):
                    local.dispatch(policy,dict(req,operation=op))
            with self.assertRaises(ValueError):
                local.dispatch(policy,dict(req,folder="../../"))
            run.assert_called_once()

    def test_offline_package_lock(self):
        p=self.root/"pkg"
        p.mkdir(mode=0o700)
        archive=p/"fixture.tar.gz"
        with tarfile.open(archive,"w:gz") as t:
            i=tarfile.TarInfo(name="usr/bin/fixture")
            i.size=4
            i.mode=0o755
            t.addfile(i,io.BytesIO(b"data"))
        lock=p/"packages.json"
        lock.write_text(json.dumps({archive.name:"bad"}))
        with patch.dict(os.environ,BA_BEETS31_SYSTEM=str(p),BA22_ROOT=str(self.root)):
            with self.assertRaises(ValueError):
                packages.install()
            lock.write_text(json.dumps({archive.name:hashlib.sha256(archive.read_bytes()).hexdigest()}))
            packages.install()
            packages.install()
            path=Path(packages.env()["PATH"].split(os.pathsep)[0])
            self.assertEqual((path/"fixture").read_bytes(),b"data")

    def test_nonrepeatable_remote_dispatch(self):
        self.save(mode="helper")
        self.call("update")
        with patch.object(b,"external",side_effect=[{"busy":False},TimeoutError]) as run:
            b.tick(self.db,self.ctx,12345)
            b.tick(self.db,self.ctx,12346)
            self.assertEqual(run.call_count,2)
            self.assertEqual(self.call("status")["queue"][0]["state"],"uncertain")

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("beet"),"Beets runtime")
    def test_actual_ingest_and_retag(self):
        import mutagen
        key=self.case.fill(1)
        result=self.case.apply(key,target="@extern/Neu")
        path=next(self.music.rglob("*.flac"))
        self.assertTrue(path.is_relative_to(self.music/"Neu"))
        # Separate, external library title.
        other=self.music/"file.flac"
        shutil.copyfile(path,other)
        for folder in (self.music/"Neu",):
            folder.rename(self.root/"archived")
        item=mutagen.File(other,easy=True)
        for f,v in zip(("musicbrainz_albumid","musicbrainz_trackid","musicbrainz_releasetrackid"),("1","2","3")):
            item[f]=[v*8+"-1111-2222-3333-444444444444"]
        item.save()
        old=other.read_bytes()
        tags=music_audio.verify_copy(other)["tags"]
        self.save(retag=True)
        self.call("retag")
        release=dict(id=tags["musicbrainz_albumid"],artist="The Birds",title="Garden",
                     tracks=[dict(recording=tags["musicbrainz_trackid"],id=tags["musicbrainz_releasetrackid"],
                             title="Revised",disc=1,track=1,duration=1000,artist="The Birds")])
        with patch("care25_art.release",return_value=release):
            lib.tick(self.db,self.ctx,999999)
        info=self.call("status")
        self.assertEqual(info["scans"]["retag"]["changed"],1,info["scans"])
        self.assertEqual(music_audio.verify_copy(other)["tags"]["title"],"Revised")
        self.call("undo",id=info["receipts"][0]["id"])
        self.assertEqual(old,other.read_bytes())

    @unittest.skipUnless(shutil.which("ffmpeg"),"Codec runtime")
    def test_copy_and_lyric_approval(self):
        key=self.case.fill(1)
        self.save(mode="helper",lyrics=True)
        job=self.call("import",ids=[key])
        with patch.object(b,"external",return_value={"busy":False}):
            b.tick(self.db,self.ctx,999999)
        source=self.case.stage/key/"source.flac"
        self.assertEqual(source.read_bytes(),(self.root/job["queued"]/"001.flac").read_bytes())
        shutil.copyfile(source,self.music/"example.flac")
        with patch("care24_lyrics.select",return_value=(1,[dict(text="fixture",start_ms=0)],"local",True)):
            b.tick(self.db,self.ctx,999999+604800)
        path=self.music/"example.lrc"
        self.assertTrue(path.exists())
        self.call("undo",id=self.call("status")["receipts"][0]["id"])
        self.assertFalse(path.exists())
