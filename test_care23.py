"""Run care modules locally with isolated state, fixtures and no helper servers."""
from pathlib import Path
import tempfile
import os
import time
import unittest
from unittest.mock import patch, Mock

import ai22_providers
import care23
import cleanup22
import music22
import music_batch
import music_metadata
from third_party.care.beets.cursor import Cursor
from third_party.care.cleanuparr.seeding import match, evaluate


class Care(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ctx = dict(root=self.root, seal=lambda v: 'sealed:' + v, unseal=lambda v: v[7:],
                        media_allowed=lambda: True, notify=Mock())
        remote = patch.object(ai22_providers, '_request')
        self.http = remote.start()
        self.addCleanup(remote.stop)
        music22.handle('cleanup_save', dict(cleanup22.DEFAULT, enabled=True,
                        url='http://cleanuparr:11011', key='onlyclean'), self.ctx)

    def call(self, action, **data):
        return music22.handle('cleanup_care_' + action, data, self.ctx)

    def test_local_settings_readable_without_remote_or_plaintext(self):
        self.ctx['media_allowed'] = lambda: False
        state = self.call('status')
        self.assertNotIn('onlyclean', str(state))
        self.assertNotIn('http', str(state))
        self.assertEqual(self.call('beets_library')['rows'],[])
        self.assertEqual(self.call('beets_jobs')['total'],0)
        for action in ('beets_transfer','beets_save','beets_send','web','control','seeker'):
            with self.assertRaises(ValueError):
                self.call(action)
        self.http.assert_not_called()

    def test_original_filter_sets_are_not_safe_for_music(self):
        tests = self.call('test', name='TEST.FLAC')
        self.assertEqual(len(tests['hits']), 4)
        self.assertTrue(tests['hits']['blacklist'])
        self.assertFalse(tests['music'])
        self.assertFalse(self.call('test', name='cover.jpg')['music'])
        self.assertTrue(self.call('test', name='Track.mp3.exe')['music'])
        for name in ('', '../source', '\\abs'):
            with self.assertRaises(ValueError):
                self.call('test', name=name)

    def test_velocity_accumulates_independent_causes_and_resets(self):
        with self.assertRaises(ValueError):
            self.call('rules', lower=34, upper=34)
        with self.assertRaises(ValueError):
            self.call('rules', trackers=['https://bad/secret'])
        self.call('rules', speed=5, upper=95, community=True, metadata=True)
        job = dict(downloadClient='SABnzbd', downloadId='id', title='Song.mp3', size=10000000,
                   status='downloading', category='music', sizeleft=9000000)
        with music22.database(self.ctx) as db:
            for i in range(4):
                job.update(sizeleft=9000000 - 600*1024*i, timeleft='1.21:00:00' if i == 3 else None)
                cleanup22.observe(db, self.ctx, [job], 1000+i*600)
        observation = music22.handle('cleanup_status', {}, self.ctx)['issues'][0]
        self.assertEqual(observation['speed'], 1)
        self.assertEqual(observation['votes'], {'Hohe Restlaufzeit': 1, 'Langsame Übertragung': 3})
        self.assertEqual(observation['strikes'], 3)
        self.call('rules', speed=1)
        self.assertFalse(music22.handle('cleanup_status', {}, self.ctx)['issues'])

    def test_exception_filtering_before_notification(self):
        opts = self.call('rules', trackers=['*.test'], private=True, tags=['KEEp'], hashes=['abc'])['rules']
        self.assertTrue(care23.muted(dict(downloadId='ABC'), opts))
        self.assertTrue(care23.muted(dict(downloadId='a', tracker='https://media.test/token'), opts))
        self.assertTrue(care23.muted(dict(downloadId='a', tags='foo, keep'), opts))
        self.assertTrue(care23.muted(dict(downloadId='a', isPrivate=True), opts))
        self.assertFalse(care23.muted(dict(downloadId='a', tracker='media.test.invalid'), opts))

    def test_seed_rule_priority_and_incomplete_evidence(self):
        rule = dict(name='Main', categories=['music'], priority=2, trackerPatterns=[], tagsAny=[], tagsAll=[],
                    privacyType='Both', maxRatio=2, minSeedTime=1, maxSeedTime=3, minSeeders=3, maxInactiveDays=2)
        higher = dict(rule, name='Private', priority=1, privacyType='Private', trackerPatterns=['.test'],
                      tagsAny=['any','extra'], tagsAll=['a','b'])
        sample = dict(category='Music',tags=['a','B','any'],tracker='tracker.test',ratio=2,seconds=3600)
        with self.assertRaises(ValueError):
            match(sample,[rule,higher])
        sample.update(private=True)
        self.assertEqual(match(sample,[rule,higher]),higher)
        sample.update(private=False)
        self.assertEqual(match(sample,[rule,higher]),rule)
        self.assertIn('Seeder fehlen',evaluate(sample,rule))
        sample.update(seeders=3)
        self.assertIn('unbekannt',evaluate(sample,rule))
        sample.update(inactive=2)
        self.assertIn('Zielverhältnis',evaluate(sample,rule))
        sample.update(ratio=0,seconds=10800)
        self.assertIn('Maximale',evaluate(sample,rule))

    def _client(self):
        with music22.database(self.ctx) as db:
            db.put('clients',{'q':dict(category='music',kind='qbittorrent',user='u',secret='sealed:pw',url='http://queue:9000')})
        current=self.call('seed_rules',name='q')
        self.rule=dict(name='q', rule='Main', revision=current['revision'], priority=2, privacyType='Both',
                       maxRatio=2, minSeedTime=1, maxSeedTime=-1, minSeeders=0, maxInactiveDays=-1)
        return self.call('seed_save',**self.rule)

    def test_seed_profile_changes_force_new_revision(self):
        data=self._client()
        self.assertEqual(len(data['rules']),1)
        with self.assertRaises(ValueError):
            self.call('seed_save', **self.rule)
        for override in [dict(rule='Two'),dict(maxSeedTime=0),dict(trackerPatterns=['https://bad'])]:
            with self.assertRaises(ValueError):
                self.call('seed_save',**dict(self.rule,revision=data['revision'],**override))
        state=self.call('seed_drop',name='q',rule='Main',revision=data['revision'])
        self.assertFalse(state['rules'])

    def test_seeding_preview_uses_only_bound_profile_and_never_acts(self):
        self._client()
        item = dict(hash='a'*40,name='Album',category='music',content_path='/album',state='uploading',progress=1,
                    ratio=2,seeding_time=3600,num_complete=2,tracker='https://private.test/key',tags='music')
        with patch('music_clients.Session.fetch',side_effect=[b'Ok.',[item,dict(item,hash='b'*40,category='movies')]]) as api:
            data=self.call('seeding',name='q')
            self.assertEqual(api.call_count,2)
        self.assertEqual(data['total'],1)
        self.assertEqual(data['rows'][0]['rule'],'Main')
        self.assertNotIn('private.test',str(data))
        args=dict(name='q', token=data['token'], stamp=data['rows'][0]['stamp'],confirm=True)
        for changed in [dict(item,progress=.5),dict(item,ratio=1),dict(item,name='Other'),dict(item,category='other')]:
            with patch('music_clients.Session.fetch',side_effect=[b'Ok.',[changed]]) as api:
                with self.assertRaises(ValueError):
                    self.call('seed_pause',**args)
                self.assertEqual(api.call_count,2)
        with patch('music_clients.Session.fetch',side_effect=[b'Ok.',[item],b'v5.0.0',b'']) as api:
            self.assertTrue(self.call('seed_pause',**args)['accepted'])
            self.assertEqual(api.call_args.args[0],'/api/v2/torrents/stop')
            self.assertEqual(api.call_args.kwargs['data'],{'hashes':item['hash']})
        with patch('music_clients.Session.fetch',side_effect=[b'Ok.',[item]]) as api:
            with self.assertRaises(ValueError):
                self.call('seed_pause',**args)
            self.assertEqual(api.call_count,2)
        self.http.assert_not_called()

    def test_deluge_and_transmission_never_send_file_removal(self):
        from care23_seeding import _pause
        api=Mock(user='test',key='test')
        api.fetch.return_value={'result':'success'}
        _pause(api,'transmission','a'*40)
        self.assertEqual(api.fetch.call_args.kwargs['json'],dict(method='torrent-stop',arguments=dict(ids=['a'*40])))
        api.fetch.return_value={'id':3,'result':None,'error':None}
        _pause(api,'deluge','b'*40)
        self.assertEqual(api.fetch.call_args.kwargs['json']['method'],'core.pause_torrent')
        self.assertEqual(api.fetch.call_args.kwargs['json']['params'],[['b'*40]])

    def test_event_history_by_category_and_recovery(self):
        job=dict(title='Demo',downloadClient='SABnzbd',downloadId='ok',status='downloading',
                 category='music',timeleft='3.11:10:30')
        now=int(time.time())
        with music22.database(self.ctx) as db:
            for i in range(4):
                cleanup22.observe(db,self.ctx,[job],now-3600+i*600)
            cleanup22.observe(db,self.ctx,[dict(job,timeleft='0:00:20',sizeleft=1)],now)
            key=music22.identity(db.config,job)
            db.save({'id':key},'review','Test')
        self.ctx['media_allowed']=lambda:False
        self.assertEqual(self.call('report',query='demo')['states'],{'erholt':1,'prüfen':1,'Hinweis':2})
        self.assertEqual(self.call('report',query='other')['total'],0)
        self.assertEqual(self.call('history',id=key)['rows'][0]['reason'],'Test')
        self.http.assert_not_called()

    def test_local_cursor_library_and_album_groups(self):
        with music22.database(self.ctx) as db:
            for i in range(26):
                key=f'{i:032x}'
                music_metadata.store(db,dict(id=key,created=i,name='song.mp3',size=123,status='inspected',
                   proof=dict(tags=dict(album='M',artist='Z'),pcm='same' if i in (0,25) else str(i))))
        self.ctx['media_allowed']=lambda:False
        first=self.call('beets_library')
        self.assertEqual(len(first['rows']),25)
        self.assertEqual(first['rows'][0]['related'],26)
        self.assertEqual(len(self.call('beets_session',group=first['rows'][0]['group'])['rows']),26)
        self.assertEqual(self.call('beets_library',mode='duplicate')['total'],2)
        self.assertEqual(Cursor.from_string(first['cursor']).order_by_column,'created')
        self.assertEqual(len(self.call('beets_library',cursor=first['cursor'])['rows']),1)
        for cursor in ['xyz','00',Cursor('file','desc','bad','id').to_string()]:
            with self.assertRaises(ValueError):
                self.call('beets_library',cursor=cursor)
        with self.assertRaises(ValueError):
            self.call('beets_library',cursor=first['cursor'],query='other')

    def _folders(self):
        downloads=self.root/'downloads'
        stage=self.root/'work'
        stage.mkdir()
        path=downloads/'Album/song.flac'
        path.parent.mkdir(parents=True)
        path.write_bytes(b'old')
        os.utime(path,(0,0))
        with music22.database(self.ctx) as db:
            db.put('config',dict(enabled=True, secret='dummy', gate_confirmed=True, sole_owner=True))
        self.api=Mock()
        self.api.queue.return_value=[]
        self.api.get.return_value=dict(id=23,artistName='Artist',path='/data/music/Artist',tags=[])
        self.track=dict(id=7,title='Song',duration=3000,foreignRecordingId='a'*36,foreignTrackId='b'*36,
                        mediumNumber=1,trackNumber='1')
        self.api.album.return_value=(dict(id=20,artistId=23,title='Album'),dict(foreignReleaseId='c'*36),[self.track],[])
        for name,value in [('DOWNLOADS',downloads),('STAGE',stage),('Lidarr',Mock(return_value=self.api))]:
            stub=patch.object(music22,name,value)
            stub.start()
            self.addCleanup(stub.stop)
        self.folder='/ssd_downloads/Album'
        return path

    def test_local_handoff_rechecks_folder_and_queue(self):
        path=self._folders()
        offer=self.call('beets_stage_offer',path=self.folder)
        self.assertEqual(offer['files'],['song.flac'])
        path.write_bytes(b'changed')
        os.utime(path,(0,0))
        with self.assertRaises(ValueError):
            self.call('beets_stage',path=self.folder,token=offer['token'])
        token=self.call('beets_stage_offer',path=self.folder)['token']
        self.api.queue.return_value=[{'outputPath':self.folder}]
        with self.assertRaises(ValueError):
            self.call('beets_stage',path=self.folder,token=token)
        self.api.queue.return_value=[]
        with music22.database(self.ctx) as db:
            db.put('inputs',{'conflict':dict(folder=self.folder)})
        with self.assertRaises(ValueError):
            self.call('beets_stage',path=self.folder,token=token)
        with music22.database(self.ctx) as db:
            db.put('inputs',{})
        self.assertEqual(self.call('beets_stage',path=self.folder,token=token)['added'],1)
        with self.assertRaises(ValueError):
            self.call('beets_stage',path=self.folder,token=token)
        self.http.assert_not_called()

    def _run(self):
        ticket=self.call('beets_stage_offer',path=self.folder)['token']
        self.call('beets_stage',path=self.folder,token=ticket)
        with music22.database(self.ctx) as db:
            music_batch.tick(db,self.api,self.ctx,10000)
            self.assertEqual(db.get('batch'),[])
        row=self.call('beets_library')['rows'][0]
        self.assertTrue(row['editable'])
        return dict(ids=[row['id']],artist=23,album=20)

    def test_candidates_missing_and_conflicting_evidence(self):
        path=self._folders()
        proof=dict(rate=44100,samples=44100*3,pcm='audio',tags=dict(title='Song'))
        with patch.object(music_metadata,'verify_copy',return_value=proof),patch.object(music_metadata,'beet',return_value={}):
            args=self._run()
        self.api.album.return_value[2].append(dict(self.track,id=8,title='Absent',duration=33000))
        d=self.call('beets_compare',**args)
        self.assertEqual(d['missing'],['Absent'])
        self.assertEqual(d['entries'][0]['suggested'],7)
        m=dict(args,reference=d['reference'],mapping={args['ids'][0]:7})
        plan=self.call('beets_plan',**m)
        self.assertEqual(plan['changes'][0]['after']['album'],'Album')
        self.track['duration']=35000
        with self.assertRaises(ValueError):
            self.call('beets_apply',**m,token=plan['token'])
        self.ctx['media_allowed']=lambda:False
        with self.assertRaises(ValueError):
            self.call('beets_compare',**args)
        self.assertEqual(path.read_bytes(),b'old')
        self.http.assert_not_called()

    def test_real_beets_album_and_reversible_correction(self):
        import subprocess
        import shutil
        if not (shutil.which('ffmpeg') and shutil.which('beet')):
            self.skipTest('ffmpeg und Beets erforderlich')
        path=self._folders()
        subprocess.run(['ffmpeg','-nostdin','-loglevel','error','-f','lavfi','-i','sine=frequency=500:duration=3',
                        '-metadata','title=Previous','-c:a','flac','-y',str(path)],check=True)
        from mutagen.flac import FLAC,Picture
        album=FLAC(path)
        image=Picture()
        image.type=3
        image.mime='image/png'
        image.data=subprocess.run(['ffmpeg','-nostdin','-loglevel','error','-f','lavfi','-i','color=blue:size=16x20',
                      '-frames:v','1','-c:v','png','-f','image2pipe','pipe:1'],check=True,capture_output=True).stdout
        album.add_picture(image)
        album.save()
        original=path.read_bytes()
        os.utime(path,(0,0))
        args=self._run()
        row=self.call('beets_library')['rows'][0]
        self.assertIn('beets',row['version'].lower())
        self.ctx['media_allowed']=lambda:False
        audio=self.call('beets_preview',id=row['id'],offset=1)
        self.assertEqual(len(audio['pcm']),22050*2*2*4//3)
        self.assertGreater(max(audio['peaks']),0)
        cover=self.call('beets_cover',id=row['id'])
        self.assertEqual(len(cover['rgba']),180*180*4*4//3)
        with self.assertRaises(ValueError):
            self.call('beets_preview',id=row['id'],offset=5)
        self.ctx['media_allowed']=lambda:True
        d=self.call('beets_compare',**args)
        m=dict(args,reference=d['reference'],mapping={args['ids'][0]:7})
        with self.assertRaises(ValueError):
            self.call('beets_plan',**m)
        m['replace']=True
        plan=self.call('beets_plan',**m)
        self.assertEqual(plan['changes'][0]['after']['title'],'Song')
        self.assertEqual(self.call('beets_apply',**m,token=plan['token'])['added'],1)
        with self.assertRaises(ValueError):
            self.call('beets_apply',**m,token=plan['token'])
        with music22.database(self.ctx) as db:
            music_batch.tick(db,self.api,self.ctx,10001)
            self.assertEqual(db.get('batch'),[])
        corrected,=self.call('beets_library',mode='corrected')['rows']
        self.assertEqual(self.call('beets_detail',id=corrected['id'])['tags']['title'],'Song')
        self.assertTrue(self.call('beets_revert',id=corrected['id'],confirm=True)['restored'])
        self.assertEqual(self.call('beets_library')['total'],1)
        self.assertEqual(path.read_bytes(),original)
        self.http.assert_not_called()

    def test_torrent_manifest_bound_to_snapshot_and_music_category(self):
        self._client()
        entry=dict(hash='a'*40,name='Demo',category='music',content_path='/downloads/test',state='metaDL',
                   ratio=0,progress=0,seeding_time=0)
        with patch('music_clients.Session.fetch',side_effect=[b'Ok.',[entry,dict(entry,category='other',hash='b'*40)]]):
            report=self.call('manifest', name='q')
            self.assertEqual(report['total'],1)
            row=report['rows'][0]
            self.assertEqual(row['reason'],'Metadaten fehlen')
        files=[dict(name='foo/ok.mp3'),dict(name='foo/file.EXE')]
        with patch('music_clients.Session.fetch',side_effect=[b'Ok.',[entry],files]) as client:
            response=self.call('manifest',name='q',ticket=row['ticket'])
            self.assertEqual(response['rows'],[dict(name='file.EXE',reason='Dateimuster')])
            self.assertEqual(client.call_args.args[0],'/api/v2/torrents/files')
        with patch('music_clients.Session.fetch',side_effect=[b'Ok.',[dict(entry,category='other')]]) as client:
            with self.assertRaises(ValueError):
                self.call('manifest',name='q',ticket=row['ticket'])
            self.assertEqual(client.call_count,2)

    def test_storage_live_respects_client_ownership_and_hardlinks(self):
        song=self._folders()
        with music22.database(self.ctx) as db:
            db.put('last',123)
            db.put('config',dict(db.config,url='http://lidarr:8686'))
            db.put('clients',{'active':dict(kind='qbittorrent',prefix='/downloads')})
        bare=music22.handle('cleanup_storage',{},self.ctx)
        self.assertEqual(len(bare['findings']),1)
        with patch('music_clients.inspect',return_value=[dict(path='/downloads/Album/song.flac')]):
            checked=music22.handle('cleanup_storage_live',{},self.ctx)
            self.assertFalse(checked['findings'])
            self.assertGreaterEqual(checked['protected'],1)
            self.assertFalse(checked['partial'])
        self.assertEqual(song.read_bytes(),b'old')
        self.http.assert_not_called()

    def test_audio_player_rejects_changed_copy_and_non_media_id(self):
        with self.assertRaises(ValueError):
            self.call('beets_preview',id='../track.flac')
        self._folders()
        proof=dict(rate=44100,samples=44100*3,pcm='audio',tags=dict(title='Song'))
        with patch.object(music_metadata,'verify_copy',return_value=proof),patch.object(music_metadata,'beet',return_value={}):
            args=self._run()
        key=args['ids'][0]
        with music22.database(self.ctx) as db:
            music_metadata.path_of(db.get('audio-entry:'+key)).write_bytes(b'new')
        for action in ('beets_cover','beets_preview'):
            with self.assertRaises(ValueError):
                self.call(action,id=key)
