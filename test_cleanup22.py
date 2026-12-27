from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

import cleanup22
import music22



class Cleanup(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.ctx=dict(root=self.root,notify=Mock(),seal=lambda k:'encoded',unseal=lambda _: 'real-key',
                      media_allowed=lambda:True)
        self.config={**cleanup22.DEFAULT,'enabled':True,'url':'http://cleanuparr:11011','key':'secret'}
        self.call('save',**self.config)

    def call(self,action,**kw):
        return music22.handle('cleanup_'+action,kw,self.ctx)

    def test_limit_no_repeated_vote_or_duplicate(self):
        a=dict(downloadClient='SABnzbd',downloadId='a',status='downloading',title='Album',
               category='music',timeleft='3.11:10:30')
        b={**a,'category':'film','downloadId':'b'}
        with music22.database(self.ctx) as db:
            for now in [1,2,601,602,1201]:
                cleanup22.observe(db,self.ctx,[a,b],now)
        s=self.call('status')
        self.assertEqual(s['count'],1)
        self.assertEqual(s['issues'][0]['strikes'],3)
        self.assertEqual(self.ctx['notify'].call_args.args[-1],'critical')
        with music22.database(self.ctx) as db:
            cleanup22.observe(db,self.ctx,[a,a],1900)
        s=self.call('status')
        self.assertEqual(s['count'],0)
        self.assertEqual(s['duplicates'],1)

    def test_legacy_triggers_disabled_without_requests(self):
        with patch('ai22_providers._request') as remote:
            for name in ('preview','trigger','inspect','ack'):
                with self.assertRaises(ValueError):
                    self.call(name,job='QueueCleaner',token='invalid')
            remote.assert_not_called()

    def test_existing_data_preserved_and_inactive(self):
        with music22.database(self.ctx) as db:
            db.put('cleanup.config', dict(cleanup22.DEFAULT,secret='sealed',url='https://old.invalid'))
        with patch('ai22_providers._request') as remote:
            state=self.call('save',**self.config)
            remote.assert_not_called()
        self.assertNotIn('old.invalid',str(state))
        self.assertNotIn('sealed',str(state))
        self.assertNotIn('secret',str(state))
        with music22.database(self.ctx) as db:
            self.assertEqual(db.get('cleanup.config')['secret'],'sealed')
            self.assertEqual(db.get('cleanup.config')['url'],'https://old.invalid')

    def test_local_settings_guard(self):
        for key,v in [('strikes',0),('eta_hours',0),('orphans_days',366),('patterns','bad')]:
            with self.assertRaises(ValueError):
                self.call('save',**dict(self.config,**{key:v}))

    def test_storage_no_symlinks_inactive_disks_and_links(self):
        path=self.root/'downloads'
        path.mkdir()
        (path/'unknown.exe').write_text('test')
        (path/'alias').hardlink_to(path/'unknown.exe')
        (path/'outside').symlink_to(self.root)
        with music22.database(self.ctx) as db:
            db.put('last',123)
            db.put('config',dict(enabled=True))
        with patch.object(music22,'DOWNLOADS',path):
            self.assertEqual(self.call('storage')['links'],2)
            self.assertEqual(len(self.call('storage')['findings']),1)
            self.ctx['media_allowed']=lambda:False
            with self.assertRaises(ValueError):
                self.call('storage')

    def seed_job(self,**changes):
        now=10000
        cfg=dict(enabled=True,sole_owner=True,gate_confirmed=True,url='http://lidarr:8686',
                 secret='sealed',sab_secret='sealed-sab',sab_url='http://sab:8080')
        row=dict(id=4,downloadId='SABnzbd_nzo_test',title='Album',albumId=42,artistId=23,
                 downloadClient='SABnzbd',trackedDownloadState='importFailed',status='completed',
                 outputPath='/ssd_downloads/incoming',protocol='usenet',sizeleft=0,size=1200)
        row.update(changes)
        with music22.database(self.ctx) as db:
            db.put('config',cfg)
        with music22.database(self.ctx) as db:
            api=Mock(ctx=self.ctx)
            api.get.return_value={'appName':'Lidarr','version':'3.0'}
            api.queue.return_value=[row]
            for at in (now,now+600,now+1200):
                music22.poll(db,api,at)
            key=music22.identity(db.config,row)
            db.save(db.job(key),'review','Prüfung erforderlich')
        stub=patch.object(music22,'Lidarr',return_value=api)
        stub.start()
        self.addCleanup(stub.stop)
        remote=patch('ai22_providers._request')
        self.remote=remote.start()
        self.addCleanup(remote.stop)
        self.assertEqual(self.call('status')['issues'][0]['id'],key)
        return key,api,row

    def test_scoped_recheck_one_local_job_no_external_change(self):
        key,api,row=self.seed_job()
        preview=self.call('proposal',id=key)
        self.assertIn('retry',preview['actions'])
        self.assertNotIn('private-test',str(preview))
        self.assertNotIn('external',preview)
        action=dict(id=key,token=preview['token'],decision='retry')
        self.assertEqual(self.call('handoff',**action)['status'],'new')
        with self.assertRaises(ValueError):
            self.call('handoff',**action)
        with music22.database(self.ctx) as db:
            self.assertEqual([j['id'] for j in db.jobs()],[key])
            self.assertEqual(db.get('last'),0)
            self.assertFalse(db.get('auto'))
        self.assertEqual(api.active_sab.call_count,2)
        self.assertEqual(api.check_idle.call_count,2)
        api.call.assert_not_called()
        self.remote.assert_not_called()

    def test_scoped_duplicate_translation_conflict_and_ownership_changes(self):
        key,api,row=self.seed_job()
        preview=self.call('proposal',id=key)
        action=dict(id=key,token=preview['token'],decision='retry')
        for stale in ([row,dict(row,category='movies')],[dict(row,title='Other')],[dict(row,category='video')],[]):
            api.queue.return_value=stale
            with self.assertRaises(ValueError):
                self.call('handoff',**action)
        api.queue.return_value=[row]
        self.ctx['media_allowed']=lambda:False
        with self.assertRaises(ValueError):
            self.call('handoff',**action)
        self.ctx['media_allowed']=lambda:True
        with music22.database(self.ctx) as db:
            self.assertEqual(db.job(key)['status'],'review')
            db.put('config',dict(db.config,sole_owner=False))
        with self.assertRaises(ValueError):
            self.call('handoff',**action)
        self.assertEqual(self.call('status')['issues'],[])

    def test_scoped_hold_pattern_never_requeue(self):
        key,api,row=self.seed_job(title='unexpected.exe')
        preview=self.call('proposal',id=key)
        self.assertEqual(preview['actions'],['hold'])
        action=dict(id=key,token=preview['token'])
        with self.assertRaises(ValueError):
            self.call('handoff',decision='retry',**action)
        self.assertEqual(self.call('handoff',decision='hold',**action)['status'],'stopped')
        with music22.database(self.ctx) as db:
            self.assertEqual(db.job(key)['status'],'stopped')
        api.call.assert_not_called()

    def test_scoped_missing_category_stays_local(self):
        key,api,row=self.seed_job(status='downloading',timeleft='3.13:24:00',trackedDownloadState='downloading')
        with self.assertRaises(ValueError):
            self.call('proposal',id=key)
        self.remote.assert_not_called()
        api.call.assert_not_called()

    def block_fixture(self):
        key,api,row=self.seed_job(indexer='Indexer')
        with music22.database(self.ctx) as db:
            db.put('auto',True)
            db.put('tested',music22.digest(db.config))
        api.get.side_effect=lambda route: {
            'system/status':dict(appName='Lidarr',version='3.0'),
            'artist/23':dict(id=23,artistName='Artist',monitored=True,foreignArtistId='artist',tags=[]),
            'importlistexclusion':[]}[route]
        api.album.return_value=(dict(id=42,artistId=23,title='Album',monitored=True,foreignAlbumId='group'),
                                dict(id=14,foreignReleaseId='release'),[dict(hasFile=False)],[])
        self.blocks=[]
        self.origin=dict(id=7,eventType='grabbed',artistId=23,albumId=42,data={'indexer':'Indexer'},
                         downloadId=row['downloadId'],sourceTitle=row['title'])
        api.pages.side_effect=lambda name,**kw: [self.origin] if name=='history' else self.blocks
        def block(_,route,params):
            self.assertEqual(route,'queue/4')
            self.assertEqual(params['removeFromClient'],'false')
            self.assertEqual(params['skipRedownload'],'true')
            self.blocks.append(dict(id=2,indexer='Indexer',sourceTitle='Album',artistId=23,albumIds=[42]))
        stub=patch('music_defects.delete',side_effect=block)
        self.block=stub.start()
        self.addCleanup(stub.stop)
        return key,api

    def test_scoped_block_requires_confirmation_and_fresh_history(self):
        key,api=self.block_fixture()
        preview=self.call('proposal',id=key)
        self.assertIn('block',preview['actions'])
        args=dict(id=key,token=preview['token'],decision='block')
        with self.assertRaises(ValueError):
            self.call('handoff',**args)
        saved=self.call('proposal',id=key)
        self.origin['id']=8
        with self.assertRaises(ValueError):
            self.call('handoff',id=key,token=saved['token'],decision='block',confirm=True)
        self.block.assert_not_called()
        self.origin['albumId']=99
        self.assertNotIn('block',self.call('proposal',id=key)['actions'])

    def test_manual_block_no_client_removal_and_no_command_replay_on_timeout(self):
        import music_defects
        key,api=self.block_fixture()
        token=self.call('proposal',id=key)['token']
        self.assertEqual(self.call('handoff',id=key,token=token,decision='block',confirm=True)['status'],'quarantine')
        self.assertEqual(self.block.call_count,1)
        api.call.assert_not_called()
        with music22.database(self.ctx) as db:
            job=db.job(key)
            self.assertEqual(job['block_id'],2)
            with self.assertRaises(ValueError):
                music_defects.replacement(db,self.ctx,job,4000,api=api)
            api.call.assert_not_called()
            api.queue.return_value=[]
            self.blocks[0]['id']=3
            with self.assertRaises(ValueError):
                music_defects.replacement(db,self.ctx,job,4000,api=api)
            self.blocks[0]['id']=2
            api.call.side_effect=TimeoutError()
            with self.assertRaises(ValueError):
                music_defects.replacement(db,self.ctx,job,4000,api=api)
            self.assertEqual(db.job(key)['replacement']['state'],'unknown')
            with self.assertRaises(ValueError):
                music_defects.replacement(db,self.ctx,db.job(key),90000,api=api)
            self.assertEqual(api.call.call_count,1)
