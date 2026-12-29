"""Temporary folders, SQLite fixture and local Lidarr transport only."""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import music22
import music_orphans40 as scan
import music_orphan_apply40 as act
from music_audio import Review
from test_music22 import Service


SCHEMA = """
CREATE TABLE Tracks(Id,ForeignTrackId,ForeignRecordingId,Title,MediumNumber,TrackNumber,
Duration,TrackFileId,AlbumReleaseId);
CREATE TABLE TrackFiles(Id,AlbumId,Path,Size);
CREATE TABLE AlbumReleases(Id,ForeignReleaseId,AlbumId,Status,Monitored);
CREATE TABLE Albums(Id,Title,AlbumType,ArtistMetadataId);
CREATE TABLE Artists(Id,ArtistMetadataId);
CREATE TABLE ArtistMetadata(Id,Name);
INSERT INTO ArtistMetadata VALUES(50,'Artist');
INSERT INTO Artists VALUES(2,50);
INSERT INTO Albums VALUES(3,'Album','Album',50);
INSERT INTO AlbumReleases VALUES(5,'m-release',3,'Official',1);
INSERT INTO Tracks VALUES(4,'m-track','m-recording','First',1,1,1000,0,5);
"""
TAGS = dict(artist='Artist', album='Album', title='First', tracknumber='01/10', discnumber='1/1')


class Bulk(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.home = Path(tmp).resolve()
        self.source = self.home/'complete'/'Album'
        self.stage = self.home/'stage'
        self.library = self.home/'library'
        self.source.mkdir(parents=True)
        self.stage.mkdir()
        (self.library/'A').mkdir(parents=True)
        self.file = self.source/'First.flac'
        self.file.write_bytes(b'First')
        os.utime(self.file, (10, 10))
        self.target = self.library/'A/First.flac'
        self.args = SimpleNamespace(guard=self.home/'guard', catalog=self.home/'catalog',
                                    root=self.home/'complete', library_prefix='/data/music',
                                    out=self.home/'manifest', inbox='/ssd_downloads/complete',
                                    folder=None, limit=None, action='trial')
        self.args.manifest = self.args.out
        self.change(SCHEMA)
        self.guard()
        self.enterContext(patch.object(scan,'metadata',return_value=(TAGS,1000)))
        self.enterContext(patch.object(music22,'STAGE',self.stage))
        self.enterContext(patch.object(music22,'LIBRARY',self.library))
        self.ctx = dict(root=self.home/'db',media_allowed=lambda:True,seal=str,unseal=str,
                        import_lock=lambda:contextlib.nullcontext(True))
        with music22.database(self.ctx) as db:
            music22.configure(db,dict(enabled=True,key='fixture',url='http://lidarr',
                                      gate_confirmed=True,sole_owner=False),self.ctx)
        self.s = Service(self.file)
        self.s.row['albumId'] = 999
        self.s.album.update(albumType='Album',monitored=True,secondaryTypes=[])
        self.s.album['releases'][0].update(status='Official')
        self.enterContext(patch('music_lidarr.request',side_effect=self.request))
        self.enterContext(patch.object(act,'verify_copy',side_effect=lambda path:
            dict(pcm=path.read_bytes().hex(),rate=44100,bits=16,channels=2,samples=44100,tags=TAGS)))

    def request(self,url,params,headers,data=None,**kwargs):
        route = url.split('/api/v1/')[-1]
        if route == 'command' and data:
            self.s.ready = True
            shutil.copyfile(self.file, self.target)
        if route == 'trackfile/10':
            return dict(id=10,albumId=3,path='/data/music/A/First.flac',size=5)
        result = self.s.request(url,params,headers,data,**kwargs)
        if route == 'artist/2':
            result.update(path='/data/music/A',monitored=True)
        if route == 'manualimport':
            result[0]['path'] = params['folder']+'/001.flac'
        if route == 'trackfile' and result:
            result[0]['size'] = 5
        return result

    def change(self,sql):
        with contextlib.closing(sqlite3.connect(self.args.catalog)) as con:
            con.executescript(sql)

    def guard(self,**changes):
        item = dict(scope=['Album'],folders=['Other'],albums=[999],checked=time.time(),complete=True)
        item.update(changes)
        if hasattr(self.args,'proof') and 'manifest_sha256' not in changes:
            item['manifest_sha256']=self.args.proof
        self.args.guard.write_text(json.dumps(item))
        self.args.guard.chmod(0o600)

    def collect(self):
        report = scan.scan(self.args)
        self.args.proof = report['proof']
        return report['counts']

    def operate(self, action):
        self.args.action = action
        with tempfile.TemporaryFile(mode='w+') as log:
            result = act.process(self.args,self.ctx,log)
            log.seek(0)
            self.report = log.read()
            return result

    def occupied(self):
        self.change("""UPDATE Tracks SET TrackFileId=10;
            INSERT INTO TrackFiles VALUES(10,3,'/data/music/A/First.flac',5);""")
        self.s.ready = True
        self.target.write_bytes(b'First')
        self.guard(cleanup=True)
        self.assertEqual(self.collect(),{'scanned':1,'occupied':1})
        self.guard(cleanup=True)
        self.enterContext(patch.object(scan.os,'statvfs',return_value=SimpleNamespace(f_flag=os.ST_RDONLY)))

    def test_trial_and_scope(self):
        self.assertEqual(self.collect(),{'scanned':1,'candidate':1})
        self.assertEqual(self.operate('preview'), {'ready':1}, self.report)
        self.assertFalse(self.s.bodies)
        self.assertFalse(list(self.stage.iterdir()))
        with self.assertRaises(Review):
            self.operate('import')
        self.assertEqual(self.operate('trial'), {'verified':1}, self.report)
        self.assertEqual(self.operate('import'), {'previously_verified':1}, self.report)
        self.assertEqual(self.file.read_bytes(), self.target.read_bytes())
        self.assertEqual(len(self.s.bodies),1)
        body, = self.s.bodies
        self.assertFalse(body['replaceExistingFiles'])
        self.assertEqual(body['importMode'],'copy')
        self.assertNotIn('downloadId',body['files'][0])
        self.assertTrue(body['files'][0]['disableReleaseSwitching'])
        with music22.database(self.ctx) as db:
            self.assertFalse(db.get('tested'))
            self.assertFalse(db.get('auto'))
            self.assertFalse(db.config['sole_owner'])
            self.assertTrue(next(db.jobs())['verified40'])

    def test_duplicate_cleanup(self):
        self.occupied()
        self.assertEqual(self.operate('verify'),{'identical':1},self.report)
        self.assertTrue(self.file.exists())
        self.assertEqual(self.operate('clean'),{'removed':1},self.report)
        self.assertFalse(self.source.exists())
        self.assertTrue(self.args.root.exists())
        self.assertEqual(self.target.read_bytes(),b'First')

    def test_sidecar_preserved(self):
        sidecar = self.source/'Unique.nfo'
        sidecar.write_bytes(b'Hello')
        os.utime(sidecar,(1,1))
        self.occupied()
        self.assertEqual(self.operate('clean'),{'removed':1},self.report)
        self.assertEqual(sidecar.read_bytes(),b'Hello')

    def test_readonly_and_stale(self):
        self.occupied()
        self.guard()
        with self.assertRaises(Review):
            self.operate('clean')
        self.guard(checked=time.time()-121,cleanup=True)
        with self.assertRaises(Review):
            self.operate('clean')
        self.assertTrue(self.file.exists())

    def test_wrong_bytes(self):
        self.occupied()
        self.target.write_bytes(b'FirsX')
        self.assertEqual(self.operate('clean'),{'different':1})
        self.assertTrue(self.file.exists())

    def test_symlink(self):
        (self.source/'link').symlink_to(self.file)
        self.assertEqual(self.collect(),{'held':1})
        self.assertFalse(self.operate('trial'))

    def test_queue_and_normalized_collisions(self):
        self.guard(scope=['Album','ALBUM'],folders=['album'])
        self.assertEqual(self.collect(),{'active_folder':2})

    def test_active_album(self):
        self.guard(albums=[3])
        self.assertEqual(self.collect(),{'scanned':1,'active_album':1})

    def test_active_after_scan(self):
        self.occupied()
        self.guard(cleanup=True,folders=['Album'])
        self.assertEqual(self.operate('clean'),{'held':1})
        self.assertTrue(self.file.exists())

    def test_changed_source(self):
        self.occupied()
        self.file.write_bytes(b'First')
        self.assertEqual(self.operate('clean'),{'held':1})
        self.assertTrue(self.file.exists())

    def test_wrong_release(self):
        self.collect()
        self.s.revision = 8
        self.assertEqual(self.operate('trial'),{'held':1})
        self.assertFalse(self.s.bodies)

    def test_conflicting_track(self):
        self.collect()
        self.s.track['foreignRecordingId'] = 'another'
        self.assertEqual(self.operate('trial'),{'held':1})
        self.assertFalse(self.s.bodies)

    def test_edited_manifest(self):
        self.collect()
        with self.args.manifest.open('a') as f:
            f.write('\n')
        with self.assertRaises(Review):
            self.operate('trial')

    def test_unconfirmed_transfer_does_not_repeat(self):
        self.collect()
        self.s.drop = True
        with self.assertRaises(TimeoutError):
            self.operate('trial')
        self.assertEqual(self.operate('trial'),{'held':1})
        self.assertEqual(len(self.s.bodies),1)
        self.assertTrue(self.file.exists())

    def test_recover_without_second_post(self):
        self.collect()
        self.s.drop = True
        with self.assertRaises(TimeoutError):
            self.operate('trial')
        self.s.commands = [dict(id=8,name='ManualImport',body=self.s.bodies[0])]
        self.assertEqual(self.operate('reconcile'),{'reconciled':1},self.report)
        self.assertEqual(len(self.s.bodies),1)
        self.assertEqual(self.operate('import'),{'previously_verified':1},self.report)

    def test_blocked_media(self):
        self.collect()
        self.ctx['media_allowed'] = lambda:False
        with self.assertRaises(Review):
            self.operate('trial')
        self.assertFalse(self.s.bodies)

    def test_ambiguous_release(self):
        self.change("INSERT INTO Tracks VALUES (8,'other','otherrecording','First',1,1,1000,0,5);")
        self.assertEqual(self.collect(),{'scanned':1,'ambiguous':1})


    def test_manual_guard(self):
        self.collect()
        self.args.manual_window = True
        from unittest.mock import Mock
        ctx = dict(self.ctx,ops=Mock())
        ctx['ops'].get.return_value = dict(paused=False)
        self.guard(safe=True, manifest_sha256=self.args.proof, manual_window_until=time.time()+85)
        with patch.object(scan.os, 'statvfs', return_value=SimpleNamespace(f_flag=0)):
            with self.assertRaises(Review):
                act.operator_context(self.args,ctx)
        with patch.object(scan.os,'statvfs',return_value=SimpleNamespace(f_flag=os.ST_RDONLY)):
            checked = act.operator_context(self.args,ctx)
            self.assertTrue(checked['media_allowed']())
            ctx['ops'].get.return_value = dict(paused=True)
            self.assertFalse(checked['media_allowed']())
            for override in [dict(safe=False),dict(manifest_sha256='wrong'),
                             dict(manual_window_until=time.time()-1),
                             dict(manual_window_until=time.time()+200)]:
                self.guard(**dict(dict(safe=True,manifest_sha256=self.args.proof,
                                      manual_window_until=time.time()+75), **override))
                with self.assertRaises(Review):
                    checked['media_allowed']()

    def test_neighbor_unchanged(self):
        self.collect()
        with patch.object(act,'assignments',side_effect=[{'6':[12,'/data/music/A/Other',7]},
                                                        {'6':[12,'/data/music/A/Other',7]},
                                                        {'4':[10,'/data/music/A/First.flac',5]}]):
            self.assertEqual(self.operate('trial'),{'held':1})
            self.assertEqual(len(self.s.bodies),1)
            with music22.database(self.ctx) as db:
                self.assertEqual(db.pending(),1)
                self.assertNotIn('verified40', next(db.jobs()))

    def test_decoder_mismatch(self):
        self.collect()
        base = act.verify_copy.side_effect
        with patch.object(act,'verify_copy',side_effect=lambda path:
                          dict(base(path),pcm='other') if path.name=='4.flac' else base(path)):
            self.assertEqual(self.operate('trial'),{'held':1})
            self.assertTrue(self.file.exists())
            with music22.database(self.ctx) as db:
                self.assertEqual(db.pending(),1)

    def test_no_new_or_unmonitored_artists(self):
        self.collect()
        self.s.album['monitored'] = False
        self.assertEqual(self.operate('trial'),{'held':1})
        self.assertFalse(self.s.bodies)

    def test_bootleg(self):
        self.collect()
        self.s.album['releases'][0].update(status='Bootleg')
        self.assertEqual(self.operate('trial'),{'held':1})
        self.assertFalse(self.s.bodies)

    def test_current_album_busy(self):
        self.collect()
        self.s.row['albumId'] = 3
        self.assertEqual(self.operate('trial'),{'held':1})
        self.assertFalse(self.s.bodies)

    def test_manifest_was_edited_between_reads(self):
        self.collect()
        self.file.unlink()
        self.file.symlink_to(self.args.catalog)
        self.assertEqual(self.operate('trial'),{'held':1})
        self.assertFalse(self.s.bodies)

    def test_never_unlink_new_hardlink(self):
        self.occupied()
        os.link(self.file,self.home/'alias')
        self.assertEqual(self.operate('clean'),{'held':1})
        self.assertTrue(self.file.exists())


class NativeAudio(unittest.TestCase):
    @unittest.skipUnless(shutil.which('ffmpeg'),'requires ffmpeg')
    def test_scan_real_flac(self):
        from test_music22 import generate
        import mutagen
        import music_audio
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        src = tmp/'source.flac'
        generate(src)
        audio = mutagen.File(src,easy=True)
        for tag,value in TAGS.items():
            audio[tag] = value
        audio.save()
        proof = music_audio.verify_copy(src)
        tags, duration = scan.metadata(tmp,src.name,scan.stamp(src.stat()))
        self.assertEqual(duration,1000)
        self.assertEqual(proof['tags']['tracknumber'],tags['tracknumber'])
        self.assertEqual(proof['pcm'],music_audio.audio_proof(src)['pcm'])



class Packages(unittest.TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        root = tmp/'complete'
        self.a, self.b = root/'A', root/'A.1'
        for folder in (self.a,self.b):
            (folder/'CD1').mkdir(parents=True)
            (folder/'CD1'/'file.flac').write_bytes(b'unchanged')
            (folder/'note.nfo').write_bytes(b'same')
        self.args = SimpleNamespace(guard=tmp/'guard',root=root,manifest=tmp/'scan',
                              action='clean-packages',limit=None,folder=None)
        self.enterContext(patch.object(scan.os,'statvfs',return_value=SimpleNamespace(f_flag=os.ST_RDONLY)))

    def collect(self, **args):
        for folder in self.a,self.b:
            for path in [folder,*folder.rglob('*')]:
                os.utime(path, (1,1))
        with self.args.manifest.open('x') as out:
            for folder in self.a,self.b:
                entries=scan.inventory(self.args.root,folder.name,scan.LIMITS)
                scan.write_line(out,dict(status='scanned',folder=folder.name,directory=scan.stamp(folder.stat()),
                                         entries=entries,files=[dict(path='CD1/file.flac',action='unmatched')]))
        self.args.proof = scan.manifest_hash(self.args.manifest)
        guard = dict(complete=True,checked=time.time(),scope=['A','A.1'],folders=[],albums=[],cleanup=True,
                     manifest_sha256=self.args.proof)
        guard.update(args)
        self.args.guard.write_text(json.dumps(guard))
        self.args.guard.chmod(0o600)

    def packages(self):
        from music_orphan_packages40 import packages
        with tempfile.TemporaryFile(mode='w+') as log:
            result = packages(self.args, act.rows, act.unlink_same, log)
            log.seek(0)
            self.report = log.read()
            return result

    def test_exact_package_only(self):
        self.collect()
        self.args.action='verify-packages'
        self.assertEqual(self.packages()['same'],1)
        self.assertTrue(self.b.exists())
        self.args.action='clean-packages'
        self.assertEqual(self.packages()['removed'],1,self.report)
        self.assertFalse(self.b.exists())
        self.assertEqual((self.a/'note.nfo').read_bytes(),b'same')
        self.assertEqual((self.a/'CD1/file.flac').read_bytes(),b'unchanged')
        self.assertTrue(self.a.parent.exists())

    def test_differing_sidecar_preserved(self):
        (self.b/'note.nfo').write_bytes(b'diff')
        self.collect()
        self.assertNotIn('removed', self.packages())
        self.assertTrue(self.b.exists())

    def test_extra_empty_dir(self):
        (self.b/'photos').mkdir()
        self.collect()
        self.assertNotIn('removed', self.packages())

    def test_guard_does_not_cover_removal(self):
        self.collect(cleanup=False)
        with self.assertRaises(Review):
            self.packages()
        self.assertTrue(self.b.exists())

    def test_active(self):
        self.collect(folders=['A.1'])
        self.assertNotIn('removed', self.packages())
        self.assertTrue(self.b.exists())

    def test_source_disappeared(self):
        self.collect()
        (self.a/'CD1/file.flac').unlink()
        self.assertNotIn('removed', self.packages())
        self.assertTrue((self.b/'CD1/file.flac').exists())

    def test_source_changes_after_proof(self):
        self.collect()
        old=act.unlink_same
        def changed(*args):
            (self.a/'CD1/file.flac').write_bytes(b'modified!')
            old(*args)
        with patch.object(act,'unlink_same',side_effect=changed):
            self.assertNotIn('removed',self.packages())
            self.assertTrue((self.b/'CD1/file.flac').exists())

    def test_unprotected_writeable_guard(self):
        self.collect()
        with patch.object(scan.os,'statvfs',return_value=SimpleNamespace(f_flag=0)):
            with self.assertRaises(Review):
                self.packages()
        self.assertTrue(self.b.exists())


class ReadOnlyDiagnosis(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root=base/'complete'
        self.folder=self.root/'Big'
        self.folder.mkdir(parents=True)
        self.args = SimpleNamespace(guard=base/'guard', catalog=base/'catalog', root=self.root,
                                    out=base/'manifest', manifest=base/'manifest', library_prefix='/data/music')
        self.args.guard.write_text(json.dumps(dict(scope=['Big'],checked=time.time(),complete=True,
                                                   albums=[],folders=[])))
        with contextlib.closing(sqlite3.connect(self.args.catalog)) as con:
            con.executescript(SCHEMA)

    def test_big_release_never_authorises_a_change(self):
        file=self.folder/'disc'/'First.flac'
        file.parent.mkdir()
        file.write_bytes(b'First')
        os.utime(file,(10,10))
        for i in range(1025):
            n=file.parent/(str(i)+'.txt')
            n.touch()
            os.utime(n,(10,10))
        self.args.proof=scan.scan(self.args)['proof']
        self.assertEqual(list(act.rows(self.args)),[])
        self.args.out=self.args.root.parent/'diagnosis'
        with patch.object(scan,'metadata',return_value=(TAGS,1000)):
            result=scan.diagnose(self.args)
        self.assertTrue(result['observed_only'])
        self.assertEqual(result['counts']['candidate'],1)
        self.assertEqual(json.loads(self.args.out.read_text())['subalbum'],'disc')
        self.args.manifest=self.args.out
        self.args.proof=scan.manifest_hash(self.args.out)
        self.assertEqual(list(act.rows(self.args)),[])
        self.assertEqual(file.read_bytes(),b'First')

    def test_header_identity_and_id3(self):
        file=self.folder/'First.mp3'
        for data,label in [(b'ID3\x04\0\0\0\0\0\x02xxRIFF','after_id3_riff'),
                          (b'ID3\x04\0\0\0\0\0\x02','id3_without_payload'),
                          (b'\0\x01\0\0ftyp','mp4'),(b'\0'*200,'zero_prefix'),
                          (b'fLaC','flac'),(b'<html','html'),(b'','empty')]:
            file.write_bytes(data)
            self.assertEqual(scan.header(self.root,Path('Big')/file.name,scan.stamp(file.stat())),label)
            self.assertEqual(file.read_bytes(),data)
        old=scan.stamp(file.stat())
        file.write_bytes(b'changed')
        with self.assertRaises(Review):
            scan.header(self.root,Path('Big')/file.name,old)

    def test_large_tree_never_follows_a_symlink(self):
        (self.folder/'outside').symlink_to(self.args.catalog)
        with self.assertRaises(Review):
            scan.bounded_tree(self.root,'Big')
