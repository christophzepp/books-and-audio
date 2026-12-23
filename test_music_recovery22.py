"""Failure recovery and safe manual imports using the normal scheduler."""

import os
from pathlib import Path
import shutil
import time
import unittest
from unittest.mock import patch

import music22 as app
from music_recovery import album_open
import test_music22 as fixture


@unittest.skipUnless(fixture.CODECS, 'ffmpeg and mutagen required')
class Recovery(unittest.TestCase):
    def setUp(self):
        self.case = fixture.MusicTest()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.call = self.case.call
        self.ctx = self.case.ctx
        self.api = self.case.service
        self.case.path.unlink()
        fixture.generate(self.case.path)

    def test_confirmed_command_failure_does_not_retry_or_authorize(self):
        self.case.trial()
        key = self.case.case['id']
        base = self.api.request

        def fail(url, *args, **kw):
            if url.endswith('/command/8'):
                return {'id': 8, 'name': 'ManualImport', 'status': 'failed'}
            return base(url, *args, **kw)

        with patch('music_lidarr.request', side_effect=fail):
            app.tick(self.ctx)
            self.assertEqual(self.call('history', id=key)['status'], 'uncertain')
            result = self.call('resolution_preview', id=key)
            self.assertEqual(result['outcome'], 'closed')
            with self.assertRaises(ValueError):
                self.call('resolution', id=key, confirm=True, revision='invalid')
            self.call('resolution', id=key, confirm=True, revision=result['revision'])
        self.call('poll')
        app.tick(self.ctx)
        self.assertEqual(self.call('status')['pending'], 0)
        self.assertEqual(self.call('history', id=key)['status'], 'closed')
        self.assertFalse(self.call('status')['tested'])
        with self.assertRaises(ValueError):
            self.call('retry', id=key)
        self.assertEqual(len(self.api.bodies), 1)

    def test_unconfirmed_write_blocks_affected_album_only(self):
        self.api.drop = True
        self.case.trial()
        key = self.case.case['id']
        with self.assertRaises(ValueError):
            self.call('resolution_preview', id=key)
        with patch('music_recovery.time.time', return_value=time.time() + 1805):
            preview = self.call('resolution_preview', id=key)
            self.assertEqual(preview['outcome'], 'held')
            self.api.commands = [dict(id=11, status='started')]
            with self.assertRaises(ValueError):
                self.call('resolution', id=key, revision=preview['revision'], confirm=True)
            self.api.commands = []
            self.call('resolution', id=key, revision=preview['revision'], confirm=True)
        self.call('poll')
        self.assertEqual(self.call('status')['pending'], 0)
        with app.database(self.ctx) as db:
            with self.assertRaises(ValueError):
                album_open(db, 3)
            album_open(db, 4)
        self.assertEqual(self.call('history', id=key)['status'], 'held')
        self.api.commands = [dict(name='ManualImport', id=8, body=self.api.bodies[0], status='completed')]
        self.api.ready = True
        preview = self.call('resolution_preview', id=key)
        self.assertEqual(preview['outcome'], 'verified')
        self.call('resolution', id=key, confirm=True, revision=preview['revision'])
        self.assertEqual(self.call('history', id=key)['status'], 'verified')
        with app.database(self.ctx) as db:
            album_open(db, 3)
        self.assertEqual(len(self.api.bodies), 1)

    def test_staging_cleanup_unsubmitted_only(self):
        original = self.case.path.read_bytes()
        with patch('music22.compare_audio', side_effect=app.Review('Falscher Titel')):
            self.case.trial()
        self.assertEqual(self.call('history', id=self.case.case['id'])['status'], 'review')
        self.assertEqual([], list(self.case.stage.iterdir()))
        self.assertEqual(original, self.case.path.read_bytes())
        self.assertFalse(self.api.bodies)

    def test_foreign_file_blocks_stage_cleanup_and_retry(self):
        def changed(*args):
            folder = next(self.case.stage.iterdir())
            (folder / 'foreign').write_bytes(b'unrelated')
            raise app.Review('Falscher Titel')

        with patch('music22.compare_audio', side_effect=changed):
            self.case.trial()
        key = self.case.case['id']
        job = self.call('history', id=key)
        self.assertTrue(job['prep_error'])
        foreign = self.case.stage / job['work'] / 'foreign'
        self.assertEqual(foreign.read_bytes(), b'unrelated')
        with self.assertRaises(ValueError):
            self.call('retry', id=key)
        with self.assertRaises(ValueError):
            self.call('discard_preparation', id=key, work=job['work'], confirm=True)
        foreign.unlink()
        self.call('discard_preparation', id=key, work=job['work'], confirm=True)
        self.assertEqual([], list(self.case.stage.iterdir()))

    def manual(self, album_path='/data/music/A'):
        base = self.api.request

        def server(url, params, *args, **kw):
            if url.endswith('/manualimport'):
                name = Path(params['folder']).name
                size = (self.case.stage / name / 'source.flac').stat().st_size
                return [
                    dict(
                        path=params['folder'] + '/source.flac',
                        size=size,
                        quality=fixture.QUALITY,
                        artist=dict(id=2),
                        album=dict(id=3),
                        albumReleaseId=5,
                        tracks=[self.api.track],
                        rejections=[],
                    )
                ]
            if url.endswith('/artist/2'):
                return dict(base(url, params, *args, **kw), path=album_path)
            return base(url, params, *args, **kw)

        return patch('music_lidarr.request', side_effect=server)

    def idle(self):
        with app.database(self.ctx) as db:
            db.put('last', time.time())

    @unittest.skipUnless(shutil.which('beet'), 'Beets required')
    def test_paused_staged_entry_is_processed_once_on_enable(self):
        import mutagen

        self.idle()
        path = self.case.download / 'Mixed' / 'song.flac'
        path.parent.mkdir()
        fixture.generate(path)
        audio = mutagen.File(path, easy=True)
        audio['artist'] = 'Artist'
        audio.save()
        os.utime(path, (1000, 1000))
        self.call(
            'batch_profile',
            kind='mixed',
            name='Extra',
            folder='/ssd_downloads/Mixed',
            auto=True,
            enabled=True,
            owner=True,
        )
        self.call('batch_scan', name='Extra')
        app.tick(self.ctx)
        self.assertFalse(self.api.bodies)
        with app.database(self.ctx) as db:
            db.put('tested', app.digest(db.config))
        self.call('auto', enabled=True)
        with self.manual():
            app.tick(self.ctx)
        self.assertEqual(len(self.api.bodies), 1)
        self.api.ready = True
        app.tick(self.ctx)
        app.tick(self.ctx)
        self.assertEqual(len(self.api.bodies), 1)

    @unittest.skipUnless(shutil.which('beet'), 'Beets required')
    def test_corrected_unmapped_import_only_to_a_separate_artist(self):
        self.idle()
        home = self.case.download.parent / 'music'
        path = home / 'Unknown' / 'First.flac'
        path.parent.mkdir(parents=True)
        (home / 'A').mkdir()
        fixture.generate(path)
        original = path.read_bytes()
        self.api.unmapped = [dict(id=11, path='/data/music/Unknown/First.flac', size=len(original))]
        with app.database(self.ctx) as db:
            db.put('tested', app.digest(db.config))
        with patch.object(app, 'LIBRARY', home):
            group = self.call('unmapped')['groups'][0]
            self.call('batch_unmapped', ids=[group['id']])
            app.tick(self.ctx)
            item = self.call('metadata_list')['entries'][0]
            p = dict(ids=[item['id']], artist=2, album=3, track=4)
            before = self.call('batch_preview', **p)
            self.call('batch_apply', **p, revision=before['revision'])
            app.tick(self.ctx)
            corrected = next(f for f in self.call('metadata_list')['entries'] if f.get('parent'))
            msg = dict(id=corrected['id'], artist=2, album=3, track=4)
            with self.manual('/data/music/Unknown'), self.assertRaises(ValueError):
                self.call('metadata_preview', **msg)
            with self.manual():
                plan = self.call('metadata_preview', **msg)
                self.assertEqual(plan['reimport']['source'], '/data/music/Unknown/First.flac')
                with self.assertRaises(ValueError):
                    self.call('metadata_submit', **msg, revision=plan['revision'])
                self.call('metadata_submit', **msg, reimport=True, revision=plan['revision'])
                app.tick(self.ctx)
            self.assertEqual(len(self.api.bodies), 1, self.call('batch_list'))
            staged = self.case.stage / corrected['id'] / 'source.flac'
            shutil.copyfile(staged, home / 'A' / 'First.flac')
            self.api.ready = True
            app.tick(self.ctx)
            self.assertEqual(self.call('status')['jobs'][0]['status'], 'verified')
            self.assertEqual(path.read_bytes(), original)

    def test_expired_or_changed_album_can_only_be_held(self):
        self.api.drop = True
        self.case.trial()
        key = self.case.case['id']
        self.api.album['releases'][0]['id'] = 99
        with patch('music_recovery.time.time', return_value=time.time() + 1805):
            preview = self.call('resolution_preview', id=key)
            self.assertEqual(preview['outcome'], 'held')
            self.assertIsNone(preview['events'])
            self.call('resolution', id=key, confirm=True, revision=preview['revision'])
        self.assertEqual(self.call('status')['pending'], 0)
        self.assertFalse(self.call('status')['tested'])
        self.assertTrue(list(self.case.stage.iterdir()))
