"""Native Books & Audio library and conversion paths. All services are simulated."""
import copy
import importlib.util
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

import discovery23_export as export
import discovery23_index as index
from music_audio import sha256_file
import music_care as care
from test_music22 import generate
import music22
import music_discovery
from test_discovery23 import Lidarr
from third_party.discovery import powarr as engine

CODECS = bool(shutil.which('ffmpeg') and importlib.util.find_spec('mutagen'))


class Case(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.ctx=dict(root=self.root,seal=lambda s:'sealed:'+s,unseal=lambda s:s[7:],media_allowed=lambda:True)
        with music22.database(self.ctx) as db:
            db.put('config',dict(enabled=True,protected_tags=[8],max_mb=32))
        self.api=Lidarr()
        self.swap(music_discovery,'Lidarr',return_value=self.api)

    def invoke(self, action,**kwargs):
        return music22.handle('discovery_plus_'+action,kwargs,self.ctx)

    def tick(self):
        with music22.database(self.ctx) as db:
            return music_discovery.transfer_tick(db, self.api, self.ctx)

    def swap(self,obj,field,*args,**kwargs):
        value=patch.object(obj,field,*args,**kwargs)
        self.addCleanup(value.stop)
        return value.start()


class Index(Case):
    def setUp(self):
        super().setUp()
        care.configure(self.ctx,dict(service='jellyfin',url='http://jelly',key='test',scope='f'*32,tags=['test']))
        self.item=dict(Id='1',Name='Name',ProductionYear=2020,MediaSources=[dict(Size=128)])
        self.data=dict(Items=[self.item,dict(self.item,Id='2'),dict(self.item,Id='3',ProductionYear=2021),
                              dict(self.item,Id='4',Tags=['test'])],TotalRecordCount=4)
        self.remote=self.swap(care,'api',return_value=self.data)

    def action(self,name='list',**p):
        return self.invoke('pow_index_'+name,service='jellyfin',kind='Movie',**p)

    def test_summary_dedup_remakes_and_protected_entries(self):
        self.assertEqual(self.action()['count'],0)
        self.assertFalse(self.remote.called)
        status=self.action('scan')
        self.assertEqual(status['count'],3)
        self.assertEqual(status['bytes'],384)
        self.assertEqual(status['savings'],128)
        self.assertEqual(status['groups'],1)
        self.assertIsNone(status['next'])
        duo=self.action(view='duplicate')['rows']
        self.assertEqual(len(duo),2)
        self.assertEqual(sum(r['largest'] for r in duo),1)
        self.remote.assert_called_once()

    def test_scanner_keeps_last_generation_until_end_and_detects_changes(self):
        previous=self.action('scan')
        self.data.update(Items=[dict(self.item,Id=str(i)) for i in range(100)],TotalRecordCount=101)
        current=self.action('scan')
        self.assertEqual(current['next'],2)
        self.assertEqual(current['generation'],previous['generation'])
        self.assertEqual(current['count'],3)
        self.data.update(Items=[dict(self.item,Id='12')])
        with self.assertRaisesRegex(ValueError,'Doppelte'):
            self.action('scan')
        self.data.update(TotalRecordCount=102)
        with self.assertRaises(ValueError):
            self.action('scan')
        self.data.update(TotalRecordCount=101,Items=[dict(self.item,Id='100')])
        current=self.action('scan')
        self.assertEqual(current['count'],101)
        self.assertTrue(current['more'])
        self.assertEqual(len(self.action(page=2)['rows']),1)
        self.assertNotEqual(current['generation'],previous['generation'])

    def test_decisions_are_atomic_expire_and_do_not_survive_file_changes(self):
        result=self.action('scan')
        row=result['rows'][0]
        self.assertEqual(row['status'],'new')
        with self.assertRaises(ValueError):
            self.action('mark',rows=[row,dict(row,token='wrong')],decision='keep',generation=result['generation'])
        self.assertFalse(self.action(view='keep')['rows'])
        choice=dict(rows=[row],decision='later',days=7,generation=result['generation'])
        current=self.action('mark',**choice)
        self.assertEqual(current['rows'][0]['status'],'later')
        with self.assertRaises(ValueError):
            self.action('mark',**choice)
        with patch.object(index.time,'time',return_value=time.time()+9*86400):
            self.assertFalse(self.action(view='later')['rows'])
        for item in self.data['Items']:
            item['MediaSources']=[dict(Size=300)]
        self.action('scan')
        self.assertFalse(self.action(view='later')['rows'])

    def test_scheduler_respects_media_profile_and_interval(self):
        status=self.action()
        self.action('schedule',enabled=True,hours=24,revision=status['schedule']['revision'])
        self.ctx['media_allowed']=lambda:False
        self.assertFalse(self.tick())
        self.remote.assert_not_called()
        self.ctx['media_allowed']=lambda:True
        self.assertTrue(self.tick())
        self.assertFalse(self.tick())
        self.remote.assert_called_once()
        revision=care.profile_scopes(self.ctx)['jellyfin']
        care.configure(self.ctx,dict(service='jellyfin',scope='0'*32,url='http://jelly',revision=revision))
        self.assertFalse(self.action()['schedule']['enabled'])
        self.assertEqual(self.action()['count'],0)
        with care.database(self.ctx) as sql:
            self.assertEqual(sql.execute('SELECT COUNT(*) FROM inventory23').fetchone()[0],0)

    def test_storage_projection_and_csv_formula_protection(self):
        self.data['Items'][0]['Name']='=A1+A2'
        self.action('scan')
        self.assertIn("'=A1+A2",self.action('csv')['csv'])
        self.data['Items'][0]['MediaSources']=[dict(Size=1024**3+128)]
        with patch.object(index.time,'time',return_value=time.time()+86400):
            result=self.action('scan',capacity=10)
        self.assertEqual(result['forecast']['rate'],1024**3)
        self.assertEqual(result['forecast']['status'],'growing')

    def test_missing_identity_does_not_replace_index(self):
        old=self.action('scan')
        self.item.pop('Id')
        with self.assertRaises(ValueError):
            self.action('scan')
        self.assertEqual(self.action()['generation'],old['generation'])

    def test_remote_tools_unavailable(self):
        for action in ('pow_original','tubi_catalogue'):
            with self.assertRaises(ValueError):
                self.invoke(action)
        self.remote.assert_not_called()
        self.assertFalse(self.api.reads)

    def test_native_channel_and_artist_filter(self):
        self.assertTrue(engine.is_non_music_channel('Podcast',tags=['podcast'])[0])
        self.assertFalse(engine.is_non_music_channel('Podcast',tags=['podcast','rock'],in_library=True)[0])


class Audio(Case):
    def setUp(self):
        super().setUp()
        self.stage=self.root/'nvme'
        self.library=self.root/'media'
        self.source=self.library/'Artist'/'First.flac'
        self.stage.mkdir()
        self.source.parent.mkdir(parents=True)
        self.swap(music22,'STAGE',self.stage)
        self.swap(music22,'LIBRARY',self.library)
        self.track=dict(id=7,title='First',albumId=10,artistId=5,duration=1000,hasFile=True,trackFileId=3)
        self.entry=dict(id=3,path='/data/music/Artist/First.flac',albumId=10,artistId=5,size=1024)
        base=self.api.get
        def read(route,**params):
            if route=='album':return self.api.items
            if route=='artist/5':return self.api.items[0]['artist']
            if route=='trackfile':return [self.entry]
            if route=='track':return [self.track]
            return base(route,**params)
        self.api.get=read

    def save(self,format='flac',**extras):
        rev=self.invoke('tubi_state')['revision']
        return self.invoke('tubi_save',revision=rev,config=export.DEFAULT|dict(
                  rules=[dict(key='flac',value=format)])|extras)

    def plan(self,format='flac',**extras):
        revision=self.save(format,**extras)['revision']
        found=self.invoke('tubi_find',term='Released')['rows']
        self.assertEqual(found[0]['id'],10)
        args=dict(album=10,revision=revision)
        preview=self.invoke('tubi_preview',**args)
        self.assertNotIn('/data/',str(preview))
        return dict(**args,key=preview['key'],ids=[preview['tracks'][0]['id']],confirm=True)

    def test_invalid_export_rules_and_preview(self):
        rev=self.invoke('tubi_state')['revision']
        with self.assertRaises(ValueError):
            self.save('flac:30')
        with self.assertRaises(ValueError):
            self.save(artists=[dict(key='artist',value='--exec')])
        args=self.plan()
        with self.assertRaises(ValueError):
            self.invoke('tubi_save',revision=rev,config=export.DEFAULT)
        with self.assertRaises(ValueError):
            self.invoke('tubi_apply',**(args|dict(confirm=False)))
        self.entry.update(size=2048)
        with self.assertRaises(ValueError):
            self.invoke('tubi_apply',**args)

    def test_window_tag_and_worker_protection(self):
        args=self.plan()
        self.invoke('tubi_apply',**args)
        self.ctx['media_allowed']=lambda:False
        self.assertFalse(self.tick())
        self.ctx['media_allowed']=lambda:True
        self.api.items[0]['artist']['tags']=[8]
        self.assertTrue(self.tick())
        result=self.invoke('tubi_state')
        self.assertIn('Geschützt',result['history'][0]['status'])
        self.assertFalse(result['pending'])
        self.assertFalse(list(self.stage.iterdir()))

    def test_cancel_and_symlink(self):
        self.invoke('tubi_apply',**self.plan())
        self.invoke('tubi_cancel',confirm=True)
        self.assertFalse(self.tick())
        self.source.symlink_to(self.root/'music.sqlite')
        self.invoke('tubi_apply',**self.plan())
        self.assertTrue(self.tick())
        self.assertNotEqual(self.invoke('tubi_state')['history'][0]['status'],'Geprüft')
        self.assertFalse(list(self.stage.iterdir()))

    @unittest.skipUnless(CODECS,'ffmpeg and mutagen required')
    def test_real_exports_keep_original_and_have_audio(self):
        generate(self.source)
        self.entry['size']=self.source.stat().st_size
        before=sha256_file(self.source)
        for fmt in ('flac','mp3:192:cbr','opus:160','aac:128','wav','aiff','alac','ogg:128'):
            with self.subTest(fmt=fmt):
                self.invoke('tubi_apply',**self.plan(fmt,gain=True))
                self.assertTrue(self.tick())
                row=self.invoke('tubi_state')['history'][0]
                self.assertEqual(row['status'],'Geprüft',msg=row)
                file=self.stage/Path(row['path']).parent.name/Path(row['path']).name
                self.assertEqual(row['sha256'],sha256_file(file))
                self.assertEqual(before,sha256_file(self.source))
                self.assertFalse((file.parent/'source.flac').exists())

    @unittest.skipUnless(CODECS,'ffmpeg and mutagen required')
    def test_real_sidecar_artist_override_and_artist_skip(self):
        import mutagen
        generate(self.source)
        f=mutagen.File(self.source)
        f['lyrics']='[00:00.01]Ein kurzer Test'
        f.save()
        self.entry['size']=self.source.stat().st_size
        self.invoke('tubi_apply',**self.plan(lyrics=True,artists=[dict(key='Artist',value='opus-128')]))
        self.tick()
        result=self.invoke('tubi_state')['history'][0]
        self.assertEqual(result['extra'],['.lrc'])
        self.assertTrue(result['path'].endswith('.opus'))
        self.invoke('tubi_apply',**self.plan(artists=[dict(key='Artist',value='no-conversion')]))
        self.tick()
        self.assertIn('verhindert',self.invoke('tubi_state')['history'][0]['status'])



    def complete_album(self):
        import mutagen
        release='11111111-2222-3333-4444-555555555555'
        self.api.items[0].update(releases=[dict(id=11,monitored=True,foreignReleaseId=release,trackCount=2)],
                                 statistics=dict(trackFileCount=2,totalTrackCount=2))
        self.files=[]
        self.tracks=[]
        self.originals=[]
        for i,name in enumerate(('First','Second'),1):
            track_id=str(i)*8+'-2222-4333-8444-333333333333'
            recording_id=str(i)*8+'-2222-4333-8444-555555555555'
            song=self.source.parent/(name+'.flac')
            generate(song)
            f=mutagen.File(song)
            f['title']=name
            f['musicbrainz_albumid']=release
            f['musicbrainz_releasetrackid']=track_id
            f['musicbrainz_trackid']=recording_id
            f['tracknumber']=str(i)
            f.save()
            self.files.append(dict(self.entry,id=i,path='/data/music/Artist/'+name+'.flac',size=song.stat().st_size))
            self.tracks.append(dict(self.track,id=i+10,trackFileId=i,title=name,trackNumber=str(i),mediumNumber=1,
                                    albumReleaseId=11,foreignTrackId=track_id,foreignRecordingId=recording_id))
            self.originals.append((song,sha256_file(song)))
        base=self.api.get
        def read(route,**params):
            if route=='trackfile':return self.files
            if route=='track':return self.tracks
            return base(route,**params)
        self.api.get=read

    def albumplan(self,fmt='flac'):
        revision=self.save(fmt)['revision']
        args=dict(album=10,revision=revision)
        preview=self.invoke('tubi_preview',**args)
        self.assertTrue(preview['complete'])
        return dict(**args,key=preview['key'],ids=[x['id'] for x in preview['tracks']],confirm=True,
                    album_gain=True,true_peak=True,loudness=-18)

    @unittest.skipUnless(CODECS,'ffmpeg and mutagen required')
    def test_album_cancel_keeps_copies_visible_and_never_promotes_partial_exports(self):
        self.complete_album()
        self.invoke('tubi_apply',**self.albumplan())
        self.tick()
        result=self.invoke('tubi_cancel',confirm=True)
        self.assertFalse(result['pending'])
        record=result['history'][0]
        self.assertIn('Abgebrochen',record['status'])
        self.assertTrue((self.stage/record['folder']/'export-001'/'audio.flac').is_file())
        self.assertFalse(list(self.stage.glob('album-*')))
        self.assertFalse(self.tick())

    @unittest.skipUnless(CODECS,'ffmpeg and mutagen required')
    def test_album_opus_replaygain_r128_without_rewriting_stream(self):
        import mutagen
        import discovery23_gain as replay
        self.complete_album()
        self.invoke('tubi_apply',**self.albumplan('opus:160'),opus_mode='r128_23',timeout=30,clip='always')
        for _ in range(3):
            self.assertTrue(self.tick())
        job=self.invoke('tubi_state')['history'][0]
        self.assertEqual(job['status'],'Geprüft',msg=job)
        final=self.stage/Path(job['path']).name
        paths=[final/rel for rel in job['files']]
        self.assertTrue(replay.existing(paths,True))
        self.assertFalse(replay.existing(paths,False))
        for part in paths:
            self.assertNotIn('REPLAYGAIN_ALBUM_GAIN',mutagen.File(part))
        self.assertAlmostEqual(replay.adjust(2,1,'always'),-1.1)
        self.assertAlmostEqual(replay.adjust(2,1,'positive'),0)
        self.assertAlmostEqual(replay.adjust(2,1,'off'),2)

    def check_rsgain(self,fmt,mode):
        import codec25
        self.complete_album()
        self.invoke('tubi_apply',**self.albumplan(fmt),gain_engine='rsgain',opus_mode=mode,timeout=30)
        for _ in range(3):self.assertTrue(self.tick())
        job=self.invoke('tubi_state')['history'][0]
        self.assertEqual(job['status'],'Geprüft',msg=job)
        self.assertIn('rsgain',job['extra'])
        paths=[self.stage/Path(job['path']).name/rel for rel in job['files']]
        if mode.startswith('header'):
            self.assertTrue(any(codec25.header(p) for p in paths))
            if mode=='header_album':self.assertEqual(len(set(codec25.header(p) for p in paths)),1)
        else:
            import discovery23_gain
            self.assertTrue(discovery23_gain.existing(paths,mode!='standard'))

    @unittest.skipUnless(CODECS and shutil.which('rsgain'),'rsgain required')
    def test_rsgain_track_header(self):self.check_rsgain('opus:160','header_track')

    @unittest.skipUnless(CODECS and shutil.which('rsgain'),'rsgain required')
    def test_rsgain_album_header(self):self.check_rsgain('opus:160','header_album')

    @unittest.skipUnless(CODECS and shutil.which('rsgain'),'rsgain required')
    def test_rsgain_r128(self):self.check_rsgain('opus:160','r128')

    @unittest.skipUnless(CODECS and shutil.which('rsgain'),'rsgain required')
    def test_rsgain_flac(self):self.check_rsgain('flac','standard')

    @unittest.skipUnless(CODECS,'ffmpeg and mutagen required')
    def test_album_replaygain_real_audio_full_batch_only(self):
        import mutagen
        self.complete_album()
        for fmt in ('flac','mp3:192','opus:160','aac:128'):
            with self.subTest(fmt=fmt):
                args=self.albumplan(fmt)
                previous=set(self.stage.glob('album-*'))
                self.invoke('tubi_apply',**args)
                self.assertTrue(self.tick())
                self.assertEqual(previous,set(self.stage.glob('album-*')))
                self.assertTrue(self.tick())
                self.assertTrue(self.tick())
                job=self.invoke('tubi_state')['history'][0]
                self.assertEqual(job['status'],'Geprüft',msg=job)
                final=self.stage/Path(job['path']).name
                self.assertTrue(final.is_dir())
                self.assertEqual(len(job['files']),2)
                for rel,sha in job['files'].items():
                    self.assertEqual(sha256_file(final/rel),sha)
                    tags=mutagen.File(final/rel).tags
                    self.assertIn('replaygain_album_gain',str(tags).lower())
                    self.assertIn('replaygain_album_peak',str(tags).lower())
                for path,sha in self.originals:
                    self.assertEqual(sha256_file(path),sha)

    @unittest.skipUnless(CODECS,'ffmpeg and mutagen required')
    def test_album_replaygain_partial_and_changed_edition_refused(self):
        self.complete_album()
        args=self.albumplan()
        for changes in (dict(ids=args['ids'][:1]),dict(loudness=-50),dict(true_peak='yes'),
                        dict(timeout=1),dict(clip='no'),dict(opus_mode='bogus'),dict(skip_existing=0)):
            with self.assertRaises(ValueError):
                self.invoke('tubi_apply',**(args|changes))
        self.invoke('tubi_apply',**args)
        self.tick()
        self.tracks[0]['foreignRecordingId']=self.tracks[1]['foreignRecordingId']
        self.tick()
        self.assertIn('geändert',self.invoke('tubi_state')['history'][0]['status'])
        self.assertFalse(list(self.stage.glob('album-*')))

    @unittest.skipUnless(CODECS,'ffmpeg and mutagen required')
    def test_album_requires_embedded_identity_and_unchanged_copies(self):
        self.complete_album()
        self.tracks[0]['foreignRecordingId']=self.tracks[1]['foreignRecordingId']
        self.invoke('tubi_apply',**self.albumplan())
        self.tick()
        self.assertIn('MusicBrainz',self.invoke('tubi_state')['history'][0]['status'])
        self.tracks[0]['foreignRecordingId']='11111111-2222-4333-8444-555555555555'
        self.invoke('tubi_apply',**self.albumplan())
        self.tick()
        self.tick()
        part=next(self.stage.glob('.album-*/export-002/audio.flac'))
        part.write_bytes(b'changed')
        self.tick()
        self.assertIn('geändert',self.invoke('tubi_state')['history'][0]['status'])
        self.assertFalse(list(self.stage.glob('album-*')))



class Sources(Case):
    def music(self,action,**kw):
        return music22.handle('discovery_'+action,kw,self.ctx)

    def setUp(self):
        super().setUp()
        with music22.database(self.ctx) as db:
            db.put('config',dict(db.config,recommendations=True,playlist=True))
        self.music('save',source='lastfm',key='test')
        self.music('save',source='subsonic',key='test',url='http://local')
        self.music('save',source='youtube',key='youtube-key')
        self.profile=dict(source='lastfm',query='Example',hours=24,limit=20,consent=True)
        self.rows={'similarartists':dict(artist=[dict(name='Artist',mbid='1')])}
        self.remote=self.swap(music_discovery,'request',return_value=self.rows)

    def test_idle_lists_do_not_read_large_watch_payloads(self):
        self.music('lists_save',**self.profile)
        self.assertTrue(self.tick())
        from discovery23_lists import WATCH
        with music22.database(self.ctx) as db:
            with patch.object(db,'get',wraps=db.get) as read:
                self.assertFalse(music_discovery.transfer_tick(db,self.api,self.ctx))
                self.assertNotIn(WATCH,[call.args[0] for call in read.call_args_list])

    def test_scheduled_list_is_delta_only_and_account_bound(self):
        self.music('lists_save',**self.profile)
        self.remote.assert_not_called()
        self.ctx['media_allowed']=lambda:False
        self.assertFalse(self.tick())
        self.ctx['media_allowed']=lambda:True
        self.assertTrue(self.tick())
        self.assertFalse(self.tick())
        state=self.music('lists_list')
        ident=state['rows'][0]['id']
        args=dict(id=ident,revision=state['revision'])
        fresh=self.music('lists_open',**args)
        self.assertEqual(len(fresh['rows']),1)
        self.music('lists_done',**args,ids=[fresh['rows'][0]['id']])
        self.rows['similarartists']['artist'].append(dict(name='Artist 2',mbid='2'))
        with patch.object(time,'time',return_value=time.time()+90000):
            self.assertTrue(self.tick())
        state=self.music('lists_list')
        args.update(revision=state['revision'])
        self.assertEqual(self.music('lists_open',**args)['rows'][0]['artist'],'Artist 2')
        self.assertEqual(len(self.music('lists_open',latest=True,**args)['rows']),2)
        self.assertFalse(self.api.commands)
        self.music('save',source='lastfm',key='new-account')
        self.assertEqual(self.music('lists_list')['rows'],[])

    def test_watch_requires_consent_and_explicit_references(self):
        with self.assertRaises(ValueError):
            self.music('lists_save',**(self.profile|dict(consent=False)))
        state=self.music('lists_save',**self.profile)
        with self.assertRaises(ValueError):
            self.music('lists_save',**self.profile)
        args=dict(id=state['rows'][0]['id'],revision=state['revision'])
        changed=self.music('lists_interval',hours=5,**args)
        with self.assertRaises(ValueError):
            self.music('lists_remove',**args)
        self.assertFalse(self.music('lists_remove',id=args['id'],revision=changed['revision'])['rows'])
        self.remote.assert_not_called()

    def test_cross_source_prunes_mismatches_and_limits_transmission(self):
        self.remote.return_value=dict(items=[dict(snippet=dict(title='First',channelTitle='Example'),id=dict(videoId='a'))])
        found=self.music('fetch',source='youtube',query='First')
        args=dict(batch=found['batch'],ids=[found['rows'][0]['id']],target='subsonic')
        self.remote.reset_mock()
        with self.assertRaises(ValueError):
            self.music('lists_cross',**args)
        self.remote.assert_not_called()
        self.remote.return_value={'subsonic-response':dict(status='ok',searchResult3=dict(song=[
            dict(id=1,title='First',artist='Example'),dict(id=2,title='First',artist='Other')]))}
        data=self.music('lists_cross',**args,consent=True)
        self.assertEqual(len(data['rows']),1)
        self.assertEqual(data['rows'][0]['similarity'],100)
        self.assertNotIn('youtube-key',str(self.remote.call_args))
        self.assertEqual(self.remote.call_args.args[1]['query'],'First')
        self.assertFalse(self.api.commands)



class Accuracy(Case):
    def setUp(self):
        super().setUp()
        care.configure(self.ctx,dict(service='lidarr',url='http://lidarr',key='test'))
        self.row=dict(title='Artist - Album',downloadId='123',trackedDownloadState='importFailed')
        def read(cfg,service,path,params):
            return {'queue':dict(records=[self.row]),'history':dict(records=[dict(downloadId='123',albumId=42)]),
                     'album':[dict(id=42,artistName='Artist',title='Album')]}[path.split('/')[-1]]
        self.swap(care,'api',side_effect=read)
        self.calls=[]
        self.ctx['ai']=self.ai

    def ai(self,task,payload):
        self.calls.append([task,payload])
        return self.answer

    def assess(self,value,model='test'):
        self.answer=dict(ok=True,profile='protected',provider='Cloud',model=model,candidate_id=value,
                         confidence=.99,reason='test explanation',raw_reply='secret')
        return self.invoke('pow_imports',service='lidarr',ai=True)['rows'][0]

    def label(self,outcome):
        sample=self.invoke('pow_accuracy_list')['rows'][0]
        return self.invoke('pow_accuracy_label',id=sample['id'],revision=sample['revision'],outcome=outcome)

    def test_quality_joint_outcomes_distinct_from_activity_and_abstention(self):
        self.assertTrue(self.assess('first')['strong'])
        one=self.label('accepted')
        self.assertEqual(one['overall']['outcome_agreement_rate'],1)
        self.assess('first')
        self.assertEqual(self.invoke('pow_accuracy_list')['overall']['total'],1)
        self.assertFalse(self.assess('mismatch')['strong'])
        self.label('rejected')
        self.assess(None)
        elapsed=self.label('rejected')
        self.assertEqual(elapsed['overall']['undecided'],1)
        self.assertEqual(elapsed['overall']['outcome_sample_size'],2)
        self.assess('first','second')
        result=self.label('rejected')
        self.assertEqual(result['overall']['outcome_agreement_rate'],.667)
        self.assertEqual(len(result['models']),2)
        result=self.label('orphaned')
        self.assertEqual(result['overall']['outcome_agreement_rate'],1)
        self.assertEqual(result['overall']['outcome_sample_size'],2)
        self.assertNotIn('secret',str(result))
        self.assertNotIn('protected',str(result))
        self.assertNotIn('123',str(self.calls))
        self.assertFalse(self.api.commands)

    def test_unavailable_models_are_not_counted_as_rejections(self):
        def offline(*args):
            raise OSError('secret')
        self.ctx['ai']=offline
        self.assess('first')
        overall=self.invoke('pow_accuracy_list')['overall']
        self.assertEqual(overall['total'],1)
        self.assertEqual(overall['parse_ok_rate'],0)
        self.assertIsNone(overall['outcome_agreement_rate'])

    def test_csv_and_changes_are_profile_scoped(self):
        self.assess('first','=bad formula')
        result=self.invoke('pow_accuracy_list')
        raw=self.invoke('pow_accuracy_csv')['csv']
        self.assertNotIn('Artist',raw)
        self.assertIn("'=bad formula",raw)
        sample=result['rows'][0]
        self.label('accepted')
        with self.assertRaises(ValueError):
            self.invoke('pow_accuracy_label',id=sample['id'],revision=sample['revision'],outcome='rejected')
        with self.assertRaises(ValueError):
            self.invoke('pow_accuracy_clear',revision=result['revision'],confirm=True)
        rev=care.profile_scopes(self.ctx)['lidarr']
        care.configure(self.ctx,dict(service='lidarr',url='http://replacement',key='changed',revision=rev))
        self.assertFalse(self.invoke('pow_accuracy_list')['rows'])

    def test_expiry_and_confirmed_removal(self):
        self.assess('first')
        now=time.time()
        with patch.object(time,'time',return_value=now+91*86400):
            self.assertFalse(self.invoke('pow_accuracy_list',days=90)['rows'])
        self.assess('first')
        result=self.invoke('pow_accuracy_list')
        with self.assertRaises(ValueError):
            self.invoke('pow_accuracy_clear',revision=result['revision'])
        cleared=self.invoke('pow_accuracy_clear',revision=result['revision'],confirm=True)
        self.assertFalse(cleared['rows'])
