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

    def test_no_live_or_unconfirmed_run(self):
        with patch.object(cleanup22,'_remote') as remote:
            remote.side_effect=[{'dryRun':False},[dict(name='QueueCleaner',status='Scheduled')]]
            with self.assertRaises(ValueError):
                self.call('preview',job='QueueCleaner')
            with self.assertRaises(ValueError):
                self.call('trigger',job='QueueCleaner',token='invalid')
            self.assertEqual(remote.call_count,2)

    def test_one_trigger_recheck_and_collision(self):
        job=dict(name='QueueCleaner',status='Scheduled')
        with patch.object(cleanup22,'_remote') as remote:
            remote.side_effect=[{'dryRun':True},[job],{'dryRun':True},[job],{'message':'OK'}]
            ticket=self.call('preview',job='QueueCleaner')
            self.assertTrue(self.call('trigger',job='QueueCleaner',**ticket)['accepted'])
            self.assertEqual(remote.call_args.args[2],'jobs/QueueCleaner/trigger')
            with self.assertRaises(ValueError):
                self.call('trigger',job='QueueCleaner',**ticket)
            self.assertEqual(remote.call_count,5)

    def test_guard_key_and_feature_projection(self):
        state=self.call('status')
        self.assertNotIn('secret',str(state))
        cfg={**self.config,'url':'https://other.invalid','key':''}
        with self.assertRaises(ValueError):
            self.call('save',**cfg)
        self.assertEqual(cleanup22._summary({'apiKey':'secret','enabled':True,'categories':['private']}),
                         {'enabled':True,'categories':1})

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
        self.external=dict(totalCount=1,items=[dict(downloadId=row['downloadId'],title=row['title'],
            totalStrikes=3,isMarkedForRemoval=False,isReturning=False,isRemoved=False,apiKey='private-test')])
        remote=patch.object(cleanup22,'_remote',return_value=self.external)
        self.remote=remote.start()
        self.addCleanup(remote.stop)
        self.assertEqual(self.call('status')['issues'][0]['id'],key)
        return key,api,row

    def test_scoped_recheck_one_local_job_no_external_change(self):
        key,api,row=self.seed_job()
        preview=self.call('proposal',id=key)
        self.assertIn('retry',preview['actions'])
        self.assertNotIn('private-test',str(preview))
        self.assertEqual(preview['external'],dict(count=3,busy=False))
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
        self.assertEqual(self.remote.call_count,2)
        for hit in self.remote.call_args_list:
            self.assertEqual(hit.args[2:],('strikes?page=1&pageSize=10&search='+row['downloadId'],))

    def test_scoped_duplicate_translation_conflict_and_ownership_changes(self):
        key,api,row=self.seed_job()
        preview=self.call('proposal',id=key)
        action=dict(id=key,token=preview['token'],decision='retry')
        for stale in ([row,dict(row,category='movies')],[dict(row,title='Other')],[dict(row,category='video')],[]):
            api.queue.return_value=stale
            with self.assertRaises(ValueError):
                self.call('handoff',**action)
        api.queue.return_value=[row]
        self.external['items'][0]['isMarkedForRemoval']=True
        with self.assertRaises(ValueError):
            self.call('handoff',**action)
        self.external['items'][0]['isMarkedForRemoval']=False
        self.external['items'][0]['title']='Different'
        with self.assertRaises(ValueError):
            self.call('handoff',**action)
        self.external['items'][0]['title']=row['title']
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

    def test_scoped_hold_pattern_and_busy_status_never_requeue(self):
        key,api,row=self.seed_job(title='unexpected.exe')
        self.external['items'][0]['isMarkedForRemoval']=True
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
