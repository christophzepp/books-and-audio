import shutil
import unittest
from unittest.mock import patch

import music22 as app
from music_lidarr import Lidarr
from music_clients import row
import test_music22 as fixture

AUDIO = fixture.CODECS and shutil.which('beet')


class Batch(unittest.TestCase):
    def setUp(self):
        self.case = fixture.MusicTest()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.call = self.case.call
        self.ctx = self.case.ctx
        self.source = self.case.download / 'Takeout'
        self.source.mkdir()
        self.library = self.case.download.parent / 'music'
        self.library.mkdir()
        patcher = patch.object(app, 'LIBRARY', self.library)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.profile = dict(
            name='Archiv', kind='takeout', folder='/ssd_downloads/Takeout', owner=True, enabled=True
        )
        self.call('batch_profile', **self.profile)
        with app.database(self.ctx) as db:
            import time

            db.put('last', time.time())

    def stage(self):
        app.tick(self.ctx)
        tasks = self.call('batch_list')['batch']
        self.assertFalse(any(t['state'] == 'review' for t in tasks), tasks)
        return self.call('metadata_list')['entries']

    def test_multiple_inputs_and_ownership(self):
        for args in [
            dict(folder='/ssd_downloads'),
            dict(folder='/ssd_downloads/Takeout/mix'),
            dict(folder='/ssd_downloads/books-audio/x'),
            dict(folder='/ssd_downloads/Other', owner=False),
            dict(folder='/ssd_downloads/Other', interval=1),
        ]:
            with self.assertRaises(ValueError):
                self.call('batch_profile', **dict(self.profile, name='Other', **args))
        for kind in ['mixed', 'fallback']:
            self.call(
                'batch_profile', **dict(self.profile, name=kind, kind=kind, folder='/ssd_downloads/' + kind)
            )
        self.assertEqual(len(self.call('batch_list')['inputs']), 3)
        self.assertEqual(self.call('batch_scan', name='Archiv')['total'], 0)
        self.case.allowed = False
        with self.assertRaises(ValueError):
            self.call('batch_scan', name='Archiv')
        with patch('music_batch.inventory', side_effect=AssertionError):
            self.stage()
        self.case.allowed = True
        self.call('batch_profile', **dict(self.profile, name='SAB', folder='/ssd_downloads/incoming'))
        with self.assertRaises(ValueError):
            self.call('batch_scan', name='SAB')

    def test_per_client_category_and_seed_proof(self):
        self.call(
            'profile',
            name='Other',
            kind='qbittorrent',
            url='https://qb',
            key='test',
            category='rock',
            prefix='/incomplete',
            seed_ratio=2,
            seed_hours=3,
        )
        self.call('batch_profile', **dict(self.profile, client='Other', kind='client'))
        path = self.source / 'A'
        path.mkdir()
        f = path / 'test.mp3'
        f.write_bytes(b'fake')
        import os

        os.utime(f, (1000, 1000))
        candidate = row('ID', 'A', 'rock', '/incomplete/Takeout/A', 'stopped', True, 2, 10800)
        for kwargs in [dict(seconds=10799), dict(ratio=1.99), dict(category='pop'), dict(complete=False), {}]:
            with patch('music_clients.read', return_value=[dict(candidate, **kwargs)]):
                stats = self.call('batch_scan', name='Archiv')
                self.assertEqual(stats['added'], int(not kwargs))
        with patch('music_clients.read', return_value=[dict(candidate, complete=False)]):
            app.tick(self.ctx)
        self.assertIn('Seedziel', self.call('batch_list')['batch'][0]['reason'])
        self.assertFalse(self.call('metadata_list')['entries'])

    @unittest.skipUnless(AUDIO, 'Codecs and Beets required')
    def test_takeout_preview_apply_and_revert_mp3_flac(self):
        original = {}
        for ext in ['mp3', 'flac']:
            path = self.source / ('First.' + ext)
            fixture.generate(path)
            original[path] = path.read_bytes()
        self.assertEqual(self.call('batch_scan', name='Archiv')['added'], 2)
        self.assertEqual(self.call('batch_scan', name='Archiv')['added'], 0)
        self.stage()
        entries = self.stage()
        self.assertEqual(len(entries), 2)
        ids = [e['id'] for e in entries]
        tags = dict(artist='Artist', album='Album')
        p = dict(ids=ids, tags=tags)
        plan = self.call('batch_preview', **p)
        self.assertEqual({e['name'] for e in plan['changes']}, {k.name for k in original})
        with self.assertRaises(ValueError):
            self.call('batch_apply', **p, revision='stale')
        self.assertEqual(self.call('batch_apply', **p, revision=plan['revision'])['added'], 2)
        self.stage()
        entries = self.stage()
        self.assertEqual(len(entries), 4)
        for entry in entries:
            if not entry['parent']:
                continue
            with self.assertRaises(ValueError):
                self.call('metadata_discard', id=entry['parent'])
            changed = self.call('metadata_inspect', id=entry['id'])
            self.assertEqual(changed['proof']['tags']['artist'], 'Artist')
            self.call('batch_revert', id=entry['id'])
        self.assertEqual(len(self.call('metadata_list')['entries']), 2)
        for ident in ids:
            self.call('metadata_discard', id=ident)
        self.assertEqual(self.call('batch_scan', name='Archiv')['added'], 0)
        for path, content in original.items():
            self.assertEqual(path.read_bytes(), content)

    @unittest.skipUnless(AUDIO, 'Codecs and Beets required')
    def test_unmapped_lidarr_candidate_requires_fresh_path(self):
        path = self.library / 'A' / 'First.flac'
        path.parent.mkdir()
        fixture.generate(path)
        initial = path.read_bytes()
        self.case.service.unmapped = [dict(id=11, path='/data/music/A/First.flac', size=len(initial))]
        ids = [self.call('unmapped')['groups'][0]['id']]
        self.assertEqual(self.call('batch_unmapped', ids=ids)['added'], 1)
        item = self.stage()[0]
        self.assertTrue(item['editable'])
        candidates = self.call('metadata_candidates', id=item['id'], artist=2, album=3)
        self.assertEqual(candidates['entries'][0]['track'], 4)
        p = dict(ids=[item['id']], artist=2, album=3, track=4)
        preview = self.call('batch_preview', **p)
        self.assertEqual(preview['changes'][0]['after']['album'], 'Album')
        self.call('batch_apply', **p, revision=preview['revision'])
        self.case.service.unmapped = []
        app.tick(self.ctx)
        self.assertIn('zugeordnet', self.call('batch_list')['batch'][0]['reason'])
        with self.assertRaises(ValueError):
            self.call('batch_unmapped', ids=ids)
        self.assertEqual(path.read_bytes(), initial)
        self.assertFalse(self.case.service.bodies)

    @unittest.skipUnless(AUDIO, 'Codecs and Beets required')
    def test_source_disappearing_and_reused_path(self):
        path = self.source / 'First.flac'
        fixture.generate(path)
        self.call('batch_scan', name='Archiv')
        path.rename(self.source / 'Other.flac')
        fixture.generate(path)
        app.tick(self.ctx)
        self.assertIn('geändert', self.call('batch_list')['batch'][0]['reason'])
        self.assertFalse(self.call('metadata_list')['entries'])

    @unittest.skipUnless(AUDIO, 'Codecs and Beets required')
    def test_fallback_single_track_after_trial(self):
        path = self.source / 'First.flac'
        fixture.generate(path)
        import mutagen
        import os

        item = mutagen.File(path, easy=True)
        item['artist'] = 'Artist'
        item.save()
        os.utime(path, (1000, 1000))
        self.call('batch_profile', **dict(self.profile, kind='fallback', auto=True))
        self.call('batch_scan', name='Archiv')
        with app.database(self.ctx) as db:
            db.put('tested', app.digest(db.config))
            db.put('auto', True)
        service = self.case.service
        get = Lidarr.get

        def respond(api, route, **params):
            if route == 'manualimport':
                return [
                    dict(
                        path=params['folder'] + '/source.flac',
                        size=path.stat().st_size,
                        quality=fixture.QUALITY,
                        artist=dict(id=2),
                        album=dict(id=3),
                        albumReleaseId=5,
                        tracks=[service.track],
                        rejections=[],
                    )
                ]
            return get(api, route, **params)

        with patch.object(Lidarr, 'get', respond):
            item = self.stage()[0]
        self.assertEqual(item['status'], 'sent')
        self.assertEqual(len(service.bodies), 1)
        self.assertNotIn('downloadId', service.bodies[0]['files'][0])
        service.ready = True
        app.tick(self.ctx)
        job = self.call('status')['jobs'][0]
        self.assertEqual(job['status'], 'verified', job['reason'])
        self.assertEqual(len(service.bodies), 1)
        self.assertTrue(path.is_file())

    def test_scheduled_discography_skips_sleep_and_preserves_reports(self):
        with app.database(self.ctx) as db:
            db.put('last', 0)
        job = self.case.preview()
        key = job['id']
        with self.assertRaises(ValueError):
            self.call('gap_watch', id=key, interval=10)
        self.call('gap_watch', id=key, interval=900)
        self.case.allowed = False
        app.tick(self.ctx)
        self.assertEqual(self.call('history', id=key)['gapWatch']['at'], 0)
        self.case.allowed = True
        base = self.case.service.request

        def server(url, params, *args, **kwargs):
            if url.endswith('/album') or url.endswith('/track') and params.get('artistId'):
                return []
            return base(url, params, *args, **kwargs)

        with patch('music_lidarr.request', side_effect=server):
            app.tick(self.ctx)
        result = self.call('history', id=key)
        self.assertEqual(len(result['gapHistory']), 1)
        self.assertEqual(result['gapWatch']['count'], 2)
        with app.database(self.ctx) as db:
            watches = db.get('gapWatches')
            watches[key]['at'] = 0
            db.put('gapWatches', watches)
        app.tick(self.ctx)
        self.assertTrue(self.call('history', id=key)['gapWatch']['error'])
        self.assertEqual(len(self.call('history', id=key)['gapHistory']), 1)
        self.assertEqual(self.call('gap_watch', id=key, interval=0), {})
        self.assertFalse(self.case.service.bodies)

    @unittest.skipUnless(AUDIO, 'Codecs and Beets required')
    def test_manual_single_track_transfer_never_copies_during_request(self):
        import mutagen
        import os

        path = self.case.download / 'First.flac'
        fixture.generate(path)
        audio = mutagen.File(path, easy=True)
        audio['artist'] = 'Artist'
        audio.save()
        os.utime(path, (1000, 1000))
        service = self.case.service
        get = Lidarr.get

        def respond(api, route, **params):
            if route == 'manualimport':
                return [
                    dict(
                        path=params['folder'] + '/source.flac',
                        size=path.stat().st_size,
                        quality=fixture.QUALITY,
                        artist=dict(id=2),
                        album=dict(id=3),
                        albumReleaseId=5,
                        tracks=[service.track],
                        rejections=[],
                    )
                ]
            return get(api, route, **params)

        with patch('music_batch.copy_checked', side_effect=AssertionError):
            self.call('metadata_take', source='download', path='/ssd_downloads/First.flac')
            with self.assertRaises(ValueError):
                self.call(
                    'metadata_take', source='download', path='/ssd_downloads/incoming/release/First.flac'
                )
        entry = self.stage()[0]
        with app.database(self.ctx) as db:
            db.put('tested', app.digest(db.config))
        with patch.object(Lidarr, 'get', respond):
            p = dict(id=entry['id'], artist=2, album=3, track=4)
            plan = self.call('metadata_preview', **p)
            with patch('music_metadata.copy_checked', side_effect=AssertionError):
                self.call('metadata_submit', **p, revision=plan['revision'])
                self.assertFalse(service.bodies)
                with self.assertRaises(ValueError):
                    self.call('metadata_submit', **p, revision=plan['revision'])
            self.stage()
        self.assertEqual(len(service.bodies), 1)
        self.assertTrue(path.is_file())

    def test_foreign_queue_claim_blocks_alternate_source(self):
        from pathlib import PurePosixPath
        from music_batch import check_overlap

        path = PurePosixPath('/ssd_downloads/Takeout')
        job = dict(
            outputPath=str(path),
            downloadClient='Other',
            downloadId='123',
            status='completed',
            trackedDownloadState='importFailed',
        )
        check_overlap(path, [job], 'Other', '123')
        for jobs in [[job, job], [dict(job, downloadId='456')], [dict(job, status='downloading')]]:
            with self.assertRaises(ValueError):
                check_overlap(path, jobs, 'Other', '123')
