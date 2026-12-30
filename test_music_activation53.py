"""One receipt-bound extension, preserving actual source and watcher scopes."""

import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import media48
import music22
import music_activation53 as wave
from music_audio import Review, digest
import music_metadata
import music_pipeline46 as pipe
import music_watch45 as watch


class WaveGrant(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.ctx = {'root': self.home / 'state'}
        self.source = self.home / 'inbox'
        (self.source / 'intake').mkdir(parents=True)
        self.stage = self.home / 'stage'
        self.stage.mkdir()
        self.enterContext(patch.object(music22, 'STAGE', self.stage))
        self.enterContext(patch.object(music22, 'DOWNLOADS', self.source))
        self.now = int(time.time())
        source = 'b' * 64
        recording = '12345678-1000-2000-3000-000000000001'
        self.key = digest(['archive52', source, recording])
        pcm = 'd' * 64
        target_hash = 'e' * 64
        work = 'a' * 32
        self.target = '/data/music/Disc/Example.wav'
        self.index_key = ('music', 'Lidarr-Archiv', '27-41-55')
        mid = media48.record(
            self.ctx, *self.index_key, path=str(music22.LIBRARY / 'Disc/Example.wav'),
            stamp=[1, 2, 2048, 3, 4, 1], checksum=target_hash, fingerprint=pcm,
            checks=dict(source='old/archive.WAV', sha256=source, method='archive52', pcm_equal=True),
            confirmed=dict(command=27, at=self.now, mode='copy', path=self.target),
            mapping=dict(track=41, file=55, recording=recording, release=8, artistId=12, albumId=9),
        )
        with music22.database(self.ctx) as db:
            profile = dict(kind='sabnzbd', category='music')
            db.put('clients', {'client1': profile})
            cfg = dict(db.config, enabled=True, sole_owner=True, gate_confirmed=True, source='client1',
                       client='client1', source_profile=profile, secret='hidden', url='http://lidarr')
            db.put('config', cfg)
            db.config = cfg
            self.scope = digest(cfg)
            db.put('auto', True)
            db.put('tested', self.scope)
            self.watcher = dict(name='Ordner', folder='/ssd_downloads/intake', kind='folder',
                                enabled=True, auto=True, interval=300, minimum_age=120)
            db.put(watch.KEY, dict(profiles=[self.watcher], scope=watch._environment(db), generation='A'))
            db.put(watch._state_key(self.watcher), dict(generation='A', items={}, verified=20, at=1))
            db.put(pipe.KEY, dict(scope=pipe._scope(db), generation='B', options=dict(pipe.DEFAULT, enabled=True)))
            db.put('inputs', {'Test': dict(scope=self.scope, folder='/ssd_downloads/other', enabled=True)})
            db.put('pipeline46.case.example', dict(scope=pipe._scope(db), binding={'artist': 12, 'album': 9}))
            self.revision = watch._revision(db)
            self.job = dict(
                id=self.key, config=self.scope, manifest40=self.key, archive52=True, command=27, media52=mid,
                verified40=self.now, receipt={'41': dict(id=55, path=self.target)}, work=work,
                row=dict(artistId=12, albumId=9, downloadId=self.key, downloadClient='Archiv', title='Example'),
                plan=dict(release=8, actions=[dict(track=41, file='41.wav', old_id=None)]),
                body=dict(importMode='copy', replaceExistingFiles=False,
                          files=[dict(trackIds=[41], path=cfg['stage'] + '/' + work + '/41.wav')]),
                evidence=[dict(track=41, path='41.wav', original=source, copy='c'*64, target40=target_hash,
                               pcm=pcm, stream40=[pcm, 44100, 32, 2, 44100],
                               source40='old/archive.WAV', recording40=recording)],
            )
            db.save(self.job, 'verified', 'OK')

    def snapshot(self):
        with music22.database(self.ctx) as db:
            return dict(db.db.execute('SELECT k,v FROM meta')), list(db.jobs())

    def test_explicit_and_idempotent_preserves_all_original_scopes(self):
        old, jobs = self.snapshot()
        preview = wave.run(self.ctx)
        self.assertEqual(preview['command'], 27)
        self.assertNotIn('hidden', json.dumps(preview))
        self.assertEqual((old, jobs), self.snapshot())
        self.assertRaises(Review, wave.run, self.ctx, confirm=True)
        grant = wave.run(self.ctx, confirm=preview['revision'])
        self.assertEqual(grant['state'], 'activated')
        self.assertEqual(grant['formats'], ['flac', 'mp3', 'wav'])
        self.assertEqual(wave.run(self.ctx, confirm=preview['revision'])['state'], 'active')
        current, completed = self.snapshot()
        self.assertEqual(completed, jobs)
        current.pop(wave.KEY)
        self.assertEqual(current, old)
        with music22.database(self.ctx) as db:
            self.assertEqual(digest(db.config), self.scope)
            self.assertEqual(db.get('tested'), self.scope)
            self.assertEqual(watch._revision(db), self.revision)
            self.assertFalse(pipe.settings(db)[1])
            self.assertEqual(db.config['formats'], ['flac', 'mp3'])
            self.assertEqual(wave.intake_formats(db.config), ['flac', 'mp3', 'wav'])
            self.assertEqual(wave.intake_formats(db.config.copy()), ['flac', 'mp3'])
            self.assertTrue(db.get('auto'))
            row = music_metadata.create(db, 'track.wav', 100)
            self.assertEqual(row['ext'], '.wav')
            (self.source / 'intake' / 'a.wav').write_bytes(b'test')
            import os
            os.utime(self.source / 'intake' / 'a.wav', (1000, 1000))
            self.assertIn('intake/a.wav', watch._snapshot(db, self.watcher, Path('intake'))[1])
            self.assertEqual(db.get('inputs')['Test']['scope'], self.scope)
            db.config['interval'] += 1
            self.assertNotIn('wav', wave.intake_formats(db.config))
        status = music22.handle('status', {}, self.ctx)
        self.assertTrue(status['wav53']['active'] and status['tested'] and status['auto'])
        self.assertEqual(status['wav53']['command'], 27)
        self.assertEqual(status['config']['formats'], ['flac', 'mp3'])

    def test_profile_change_after_activation_is_never_exempt(self):
        wave.run(self.ctx, confirm=wave.run(self.ctx)['revision'])
        with music22.database(self.ctx) as db:
            music22.configure(db, {'interval': 601}, self.ctx)
            self.assertFalse(db.get('auto'))
            self.assertIsNone(db.get('tested'))
            self.assertIsNone(db.get(wave.KEY))
            self.assertIsNone(db.get(watch.KEY)['scope'])
            music22.configure(db, {'interval': 600}, self.ctx)
            db.put('tested', self.scope)
            self.assertNotIn('wav', wave.intake_formats(db.config))
        with music22.database(self.ctx) as db:
            self.assertNotIn('wav', wave.intake_formats(db.config))

    def test_does_not_restore_paused_or_untested_automation(self):
        with music22.database(self.ctx) as db:
            db.put('auto', False)
        self.assertRaises(Review, wave.run, self.ctx)
        with music22.database(self.ctx) as db:
            db.put('auto', True)
            db.put('tested', None)
        self.assertRaises(Review, wave.run, self.ctx)
        self.assertNotIn(wave.KEY, self.snapshot()[0])

    def test_stale_preview_and_pending_work(self):
        revision = wave.run(self.ctx)['revision']
        with music22.database(self.ctx) as db:
            db.put('inputs', {})
        self.assertRaises(Review, wave.run, self.ctx, confirm=revision)
        with music22.database(self.ctx) as db:
            db.save(dict(id='other'), 'approved', 'queued')
        self.assertRaises(Review, wave.run, self.ctx)
        self.assertNotIn(wave.KEY, self.snapshot()[0])

    def test_mismatch_identity_pcm_or_archive_provenance(self):
        import copy
        for change in (
            lambda j: j.update(archive52=False),
            lambda j: j.update(config='other'),
            lambda j: j['body'].update(replaceExistingFiles=True),
            lambda j: j['evidence'][0].update(pcm='f'*64),
            lambda j: j['evidence'][0].update(target40='f'*64),
            lambda j: j['evidence'][0].update(source40='file.flac'),
            lambda j: j['receipt']['41'].update(path='/music/changed.wav'),
        ):
            job = copy.deepcopy(self.job)
            change(job)
            with music22.database(self.ctx) as db:
                db.save(job, 'verified', 'OK')
            self.assertRaises(Review, wave.run, self.ctx)
        self.assertNotIn(wave.KEY, self.snapshot()[0])

    def test_media_confirmation_withdrawn_before_apply(self):
        revision = wave.run(self.ctx)['revision']
        media48.record(self.ctx, *self.index_key, present=False)
        self.assertRaises(Review, wave.run, self.ctx, confirm=revision)
        self.assertNotIn(wave.KEY, self.snapshot()[0])

    def test_atomic_rollback_on_failed_readback(self):
        revision = wave.run(self.ctx)['revision']
        with patch.object(wave, 'bind', return_value=None):
            self.assertRaises(Review, wave.run, self.ctx, confirm=revision)
        self.assertNotIn(wave.KEY, self.snapshot()[0])
