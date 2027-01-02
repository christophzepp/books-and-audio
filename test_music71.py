"""Offline regression scenarios for the Beta 70 cross-module review."""
from datetime import datetime, timezone
import time
import unittest
from unittest.mock import patch

import media48
import media69
import music22
import music_activation53
import music_import52
import music_recovery
import test_music70 as mt
import test_music_stage56 as stage


class Receipt(unittest.TestCase):
    def setUp(self):
        x = self.x = mt.Targets()
        self.addCleanup(x.doCleanups)
        x.setUp()
        self.api = x.api

    def completed(self):
        self.api.commands.return_value = [dict(id=4, name='ManualImport', body=dict(files=[dict(path='/private/0')]))]
        path = '/data/music/album/title.flac'
        self.api.album.return_value = (dict(title='Album'),dict(id=7),[dict(id=1,title='Lied',trackFileId=14)],
                                       [dict(id=14,path=path)])
        self.api.pages.return_value = [dict(eventType='trackFileImported', trackId=1, albumId=3,
                data=dict(fileId='14',droppedPath='/private/0',importedPath=path))]

    def test_conflicting_submission_never_confirms_or_closes(self):
        self.completed()
        old = '2000-01-01T10:00:00Z'
        for status in ('completed', 'failed'):
            for extra in [dict(queued=old,ended=old), dict(body=dict(files=[dict(path='/foreign')])),
                          dict(body=dict(files=[])), dict(started='bad'), dict(name='RefreshArtist')]:
                self.api.get.return_value = dict(id=4, status=status, **extra)
                with self.subTest(extra=extra, status=status), self.assertRaises(music22.Review):
                    self.x.verify('j0')
        self.api.commands.return_value[0].update(queued=old,ended=old)
        self.api.pages.return_value[0].update(date=old)
        with self.assertRaises(music22.Review):
            self.x.verify('j0')
        with music22.database(self.x.ctx) as db:
            job = db.job('j0')
            self.assertEqual(job['status'], 'uncertain')
            self.assertNotIn('expires', job)
            self.assertNotIn('receipt', job)
        self.api.call.assert_not_called()

    def test_event_clock_and_legacy_missing_details(self):
        self.completed()
        with music22.database(self.x.ctx) as db:
            when = db.job('j0')['sent_at']
        iso = datetime.fromtimestamp(when, timezone.utc).isoformat()
        cmd = self.api.commands.return_value[0]
        self.api.get.return_value.update(cmd, queued=iso, started=iso, ended=iso)
        for date in (when-30, when+30, 'unknown', '2000-01-01T10:01:00Z'):
            self.api.pages.return_value[0]['date'] = date
            self.assertEqual(self.x.verify('j0')['outcome'], 'waiting')
        self.api.pages.return_value[0]['date'] = iso
        self.assertEqual(self.x.verify('j0')['time71'], 'checked')
        self.api.get.return_value = dict(id=4, status='completed')
        self.api.pages.return_value[0].pop('date')
        self.assertEqual(self.x.verify('j0')['time71'], 'partial')

    def test_command_list_and_details_must_agree_even_without_event_time(self):
        self.completed()
        now = int(time.time())
        with music22.database(self.x.ctx) as db:
            job = db.job('j0')
            job['sent_at'] = now-100
            db.save(job, 'uncertain', 'simulation')
        self.api.commands.return_value[0].update(queued=now-70, ended=now-30)
        self.api.get.return_value['queued'] = now - 60
        with self.assertRaisesRegex(music22.Review, 'Detailzeit'):
            self.x.verify('j0')
        self.api.get.return_value.pop('queued')
        self.api.pages.return_value[0].update(date=now-20)
        self.assertEqual(self.x.verify('j0')['outcome'], 'waiting')
        self.api.pages.return_value[0].update(date=now-40)
        self.assertEqual(self.x.verify('j0')['outcome'], 'verified')
        self.api.pages.return_value.append(dict(self.api.pages.return_value[0], date=now-90))
        self.assertEqual(self.x.verify('j0')['outcome'], 'waiting')

    def hold(self, ident='j0'):
        with music22.database(self.x.ctx) as db:
            job = db.job(ident)
            job['sent_at'] -= 3600
            db.save(job, 'uncertain', 'synthetic')
        p = self.x.verify(ident)
        self.x.verify(ident, p['revision'])

    def test_recovery_transaction_after_interruption(self):
        self.hold()
        self.completed()
        approval = self.x.verify('j0')
        self.api.get.side_effect = [dict(id=4,status=s) for s in ('completed','completed','queued','completed')]
        with self.assertRaises(music22.Review):
            self.x.verify('j0',approval['revision'])
        with music22.database(self.x.ctx) as db:
            self.assertEqual(db.get('held:3'), 'j0')
            music22.reconcile(db,self.api,self.x.ctx,db.job('j0'),int(time.time()))
        with music22.database(self.x.ctx) as db:
            self.assertEqual(db.job('j0')['status'], 'verified')
            self.assertIsNone(db.get('held:3'))
            music_recovery.album_open(db, 3)
            db.put('held:3','j0')
            music_recovery.album_open(db, 3)
            self.assertIsNone(db.get('held:3'))
        self.api.call.assert_not_called()

    def test_rollback_and_foreign_owner(self):
        self.hold()
        self.completed()
        with music22.database(self.x.ctx) as db:
            original = db.put
            def interrupted(k, v):
                original(k, v)
                if k.startswith('music70.receipt.'):
                    raise OSError('simulation')
            with patch.object(db, 'put', side_effect=interrupted), self.assertRaises(OSError):
                music22.reconcile(db, self.api, self.x.ctx, db.job('j0'), int(time.time()))
        with music22.database(self.x.ctx) as db:
            self.assertEqual(db.job('j0')['status'], 'held')
            self.assertEqual(db.get('held:3'), 'j0')
            db.put('held:3', 'someone-else')
            music22.reconcile(db, self.api, self.x.ctx, db.job('j0'), int(time.time()))
            self.assertEqual(db.get('held:3'), 'someone-else')
            with self.assertRaises(music22.Review):
                music_recovery.album_open(db, 3)

    def test_retiming_vs_new_destination_visible_no_new_grants(self):
        with music22.database(self.x.ctx) as db:
            cfg = dict(db.config,url='https://test.invalid',secret='synthetic')
            for ident in ('j0','j1'):
                j = db.job(ident)
                j['config'] = music22.digest(cfg)
                db.save(j, 'uncertain', 'synthetic')
            db.put('config', cfg)
        self.hold('j0')
        self.hold('j1')
        keys = {r['key'] for r in self.x.scan()}
        self.assertEqual(len(keys), 2)
        with music22.database(self.x.ctx) as db:
            music22.configure(db, {'interval':cfg['interval']+10}, self.x.ctx)
            music22.configure(db, {'quiet':cfg['quiet']+10}, self.x.ctx)
            self.assertFalse(db.get('auto'))
            self.assertIsNone(db.get('tested'))
        self.assertEqual(keys, {r['key'] for r in self.x.scan()})
        self.assertEqual(self.x.verify('j0')['outcome'], 'held')
        with music22.database(self.x.ctx) as db:
            music22.configure(db, {'library':'/different'}, self.x.ctx)
        items = self.x.scan()
        self.assertEqual(keys, {r['key'] for r in items})
        self.assertTrue(all(r['evidence']['cause'] == 'profile_changed' for r in items))
        self.api.check_idle.reset_mock()
        with self.assertRaisesRegex(music22.Review, 'Zielprofil'):
            self.x.verify('j0')
        self.api.check_idle.assert_not_called()
        with music22.database(self.x.ctx) as db:
            music22.configure(db, {'library':cfg['library']}, self.x.ctx)
            self.assertEqual(db.get('held:3'),'j0')
        self.completed()
        p = self.x.verify('j0')
        self.x.verify('j0',p['revision'])
        with music22.database(self.x.ctx) as db:
            self.assertIsNone(db.get('held:3'))
            self.assertEqual(db.get('held:4'),'j1')
        self.api.call.assert_not_called()

    def test_incomplete_archive_never_verified(self):
        self.completed()
        with music22.database(self.x.ctx) as db:
            job = db.job('j0')
            job.update(archive52=True, manifest40='j0',verified40=int(time.time()))
            db.save(job,'uncertain','synthetic')
        with patch('media48.record') as record, patch('music_orphan_apply40.physical') as physical:
            p = self.x.verify('j0')
            self.assertEqual(p['outcome'], 'waiting')
            self.assertIn('Dateinachweis', p['unavailable'])
            with self.assertRaises(music22.Review):
                self.x.verify('j0',p['revision'])
            physical.assert_not_called()
            record.assert_not_called()
        self.assertEqual(len(self.x.scan()), 2)
        with music22.database(self.x.ctx) as db:
            self.assertEqual(db.job('j0')['status'], 'uncertain')


class Index(unittest.TestCase):
    def setUp(self):
        x = self.x = stage.WorkCopies()
        self.addCleanup(x.doCleanups)
        x.setUp()
        self.db = x.db
        x.api.cfg = self.db.config
        x.api.verify.return_value = True
        x.albums[1][0].update(anyReleaseOk=False, title='Album')
        x.albums[1][2][0].update(title='Titel')
        self.job = x.job
        self.job.update(artist71='Artist', command=28, prior40={})
        self.job.pop('media52')
        self.job.pop('verified40')
        self.job['evidence'][0].pop('target40')
        self.job['row']['title'] = 'Titel'
        self.decoder = self.enterContext(patch('music_orphan_apply40.verify_copy',
            return_value=dict(pcm='d'*64,rate=44100,bits=32,channels=2,samples=44100)))

    def test_recovery_writes_one_index_and_retention_only_for_copy(self):
        x = self.x
        self.db.save(self.job, 'uncertain', 'simulation')
        music22.reconcile(self.db,x.api,x.ctx,self.job,x.now)
        saved = self.db.job(self.job['id'])
        receipt = music_activation53.archive_receipt(x.ctx, self.db.config, saved, '.mp3')
        self.assertTrue(receipt)
        self.assertEqual(receipt['metadata']['artist'], 'Artist')
        again = music_import52.finalize71(x.api, x.ctx, saved)
        self.assertEqual(again['mid'], receipt['id'])
        self.assertEqual(self.decoder.call_count, 2)
        self.assertTrue(x.tick(saved['expires']-x.now))
        self.assertFalse(x.stage.exists())
        self.assertEqual(x.source.read_bytes(), b'original')
        self.assertEqual(x.library.read_bytes(), b'tagged')
        x.api.call.assert_not_called()

    def test_legacy_missing_index_repaired_and_transition_visible(self):
        x = self.x
        self.db.save(self.job, 'verified', 'legacy')
        before = list(media69._music_targets(self.db.db, {}, self.db))
        self.assertEqual(before[0]['evidence']['cause'], 'index_missing')
        x.api.get.return_value = dict(id=28,status='completed')
        x.api.pages.return_value = []
        p = music_recovery.resolution(self.db,x.api,x.ctx,self.job,{},False)
        music_recovery.resolution(self.db,x.api,x.ctx,self.job,dict(confirm=True,revision=p['revision']),True)
        after = list(media69._music_targets(self.db.db, {}, self.db))
        self.assertEqual(after[0]['key'], before[0]['key'])
        self.assertEqual(after[0]['state'], 'resolved')
        self.assertTrue(self.job['media52'])
        x.api.call.assert_not_called()

    def test_queue_recovery_index_separate(self):
        x = self.x
        self.job.pop('archive52')
        proof = self.job['evidence'][0]
        key = music22.digest(['queue60',proof['original'],proof['recording40']])
        self.job.update(queue60='parent',id=key,manifest40=key)
        self.job['row'].update(downloadId=key,downloadClient='Einzelübernahme')
        self.db.save(self.job, 'uncertain', 'simulation')
        music22.reconcile(self.db,x.api,x.ctx,self.job,x.now)
        index = media48.get(x.ctx,'music','Lidarr-Einzelimport','28-1-1')
        self.assertEqual(index['id'],self.job['media52'])
        self.assertEqual(index['checks']['method'],'queue60')
        self.assertIsNone(media48.get(x.ctx,'music','Lidarr-Archiv','28-1-1'))
        self.assertTrue(x.source.exists())

    def test_divergent_physical_proof_retains_copy(self):
        self.db.save(self.job, 'uncertain', 'simulation')
        self.decoder.return_value['pcm'] = 'e'*64
        with self.assertRaises(music22.Review):
            music22.reconcile(self.db,self.x.api,self.x.ctx,self.job,self.x.now)
        self.assertTrue(self.x.stage.exists())
        self.assertEqual(self.db.job(self.job['id'])['status'],'uncertain')
        self.assertIsNone(media48.get(self.x.ctx,'music','Lidarr-Archiv','28-1-1'))
