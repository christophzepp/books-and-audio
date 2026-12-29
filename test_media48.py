"""Private persistent media evidence and snapshot-only worker adapters."""

import concurrent.futures
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import media48 as m


class Media(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ctx = {'root': self.home / 'nvme'}
        self.args = (self.ctx, 'music', 'Lidarr-Inbox', 'file-1')

    def test_persistent_and_private(self):
        mid = m.record(
            *self.args,
            checksum='a' * 64,
            metadata={'title': 'Alpha'},
            mapping={'release': 11},
            checks={'stream40': ['b' * 64, 44100, 16, 2, 44000]},
            fingerprint='b' * 64,
            confirmed=True,
        )
        self.assertEqual(m.directory(self.ctx).stat().st_mode & 0o777, 0o700)
        self.assertEqual((m.directory(self.ctx) / 'media.sqlite').stat().st_mode & 0o777, 0o600)
        self.assertEqual(m.find(self.ctx, 'music', fingerprint='b' * 64)[0]['id'], mid)
        self.assertEqual(m.find(self.ctx, 'music', checksum='a' * 64)[0]['checks']['stream40'][1], 44100)
        self.assertEqual(m.find(self.ctx, 'podcast', checksum='a' * 64), [])
        self.assertEqual(m.catalog(self.ctx, {'q': 'alph'})['rows'][0]['title'], 'Alpha')
        self.assertEqual(m.catalog(self.ctx, {'kind': 'ebook'})['rows'], [])
        self.assertIsNone(m.get(self.ctx, 'podcast', 'x', 1))

    def test_stale_data_invalidated_but_history_kept(self):
        m.record(
            *self.args,
            stamp=[1, 2],
            checksum='c' * 64,
            ai={'provider': 'local'},
            checks={'ok': True},
            confirmed={'lib': 'one'},
        )
        m.record(*self.args, repair={'what': 'fixed'})
        m.record(*self.args, repair={'what': 'fixed'})
        m.record(*self.args, repair={'what': 'restored'})
        m.record(*self.args, stamp=[1, 3])
        item = m.get(*self.args)
        self.assertFalse(item['confirmed'])
        self.assertEqual(item['checks'], {})
        self.assertFalse(item['checksum'])
        self.assertEqual(item['last_confirmed']['state'], {'lib': 'one'})
        self.assertEqual([x['repair']['what'] for x in item['repairs']], ['restored', 'fixed'])
        self.assertEqual(m.detail(self.ctx, item['id'], 1)['repairs'][0]['repair']['what'], 'fixed')

    def test_no_repeat_updates(self):
        with patch('media48.time.time', return_value=42):
            m.record(*self.args, confirmed=True)
        m.record(*self.args, confirmed=True)
        self.assertEqual(m.get(*self.args)['updated'], 42)

    def test_bad_evidence_rejected(self):
        for kwargs in (
            {'checksum': 'abc'},
            {'metadata': {'value': float('nan')}},
            {'present': 'yes'},
            {'checks': 'clear'},
        ):
            with self.assertRaises(ValueError):
                m.record(*self.args, **kwargs)
        with self.assertRaises(ValueError):
            m.record(self.ctx, 'alien', 'Unknown', 'abc')
        with self.assertRaises(ValueError):
            m.find(self.ctx, 'music')
        with self.assertRaises(ValueError):
            m.record(self.ctx, 'ebook', 's', 'https://invalid.example/user?token=hush')

    def test_no_credential_material(self):
        m.record(
            *self.args,
            ai={
                'passWord': 'secret',
                'result': {'apiKey': 'secret', 'url': 'secret'},
                'answer': 'https://invalid.example/user?token=secret',
            },
        )
        self.assertNotIn('secret', json.dumps(m.get(*self.args)))

    def test_insecure_storage_refused(self):
        self.ctx['root'].mkdir()
        (self.ctx['root'] / 'media48').symlink_to(self.home, target_is_directory=True)
        with self.assertRaises(ValueError):
            m.record(*self.args, confirmed=True)

    def test_concurrent_sources(self):
        m.record(*self.args)
        with concurrent.futures.ThreadPoolExecutor(4) as executor:
            list(executor.map(lambda n: m.record(self.ctx, 'music', 's', n, confirmed=True), range(35)))
        self.assertEqual(m.catalog(self.ctx, {})['counts']['music'], 36)
        self.assertEqual(len(m.catalog(self.ctx, {'offset': 25})['rows']), 11)

    def test_adapters_use_only_cached_data(self):
        with patch.dict(os.environ, BA22_ROOT=str(self.ctx['root'])):
            m.observe(
                'podcast',
                [
                    (
                        {
                            'id': 'p',
                            'title': 'Episode',
                            'worker_path': '/not-mounted/episode.mp3',
                            'size': 12,
                            'feed_url': 'private',
                            'episode_id': '33',
                            'jf': {'id': 42},
                        },
                        {'position': 10, 'status': 'playing', 'progress_status': 'synced'},
                    )
                ],
            )
            m.observe(
                'audiobook',
                [
                    (
                        {
                            'abs_id': 'a',
                            'bo_id': 22,
                            'title': 'Book',
                            'files': [
                                {'asset_id': 't', 'path': '/not-mounted/track.flac', 'size': 20, 'mtimeMs': 1}
                            ],
                        },
                        None,
                    )
                ],
            )
            m.observe(
                'ebook', [({'file_id': 13, 'sha256': 'a' * 64, 'local_path': '/not-mounted/book.epub'}, None)]
            )
            m.observe(
                'drama',
                [
                    ({'id': 's', 'state': 'aligned', 'target': '/not-mounted/episode'}, None),
                    ({'id': 't', 'state': 'pending'}, None),
                ],
            )
        item = m.get(self.ctx, 'podcast', 'Podcast-Sync', 'p')
        self.assertNotIn('private', json.dumps(item))
        self.assertEqual(item['last_confirmed']['state']['position'], 10)
        self.assertEqual(m.catalog(self.ctx, {})['counts'], {'ebook': 1, 'podcast': 1, 'drama': 1, 'audiobook': 1})
        m.observe('podcast', [({'id': 'p', 'size': 12}, {'progress_status': 'blocked'})], ctx=self.ctx)
        self.assertFalse(m.get(self.ctx, 'podcast', 'Podcast-Sync', 'p')['confirmed'])

    def test_unconfigured_minimal_install_does_not_create_cache(self):
        with patch.dict(os.environ, BA22_ROOT=''):
            m.observe('podcast', [])
        self.assertFalse(self.ctx['root'].exists())

    def test_related_claims_do_not_merge_records_or_kinds(self):
        mid = m.record(*self.args, path='/music/test.flac', checksum='a' * 64)
        linked = m.record(self.ctx, 'music', 'music-library', 'track', checksum='a' * 64)
        m.record(self.ctx, 'podcast', 'episodes', 'track', checksum='a' * 64)
        self.assertEqual(
            m.detail(self.ctx, mid)['related'], [{'id': linked, 'source': 'music-library', 'match': 'checksum'}]
        )
