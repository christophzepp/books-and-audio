import os
import subprocess
import unittest
from unittest.mock import patch, Mock

import music22 as app
import music_batch as batch
import music_evidence22 as evidence
import music_metadata as meta
import test_music22 as fixture


class Evidence(unittest.TestCase):
    def setUp(self):
        self.case = fixture.MusicTest()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.call = self.case.call
        self.ctx = self.case.ctx
        self.root = self.case.download / 'MusicOnly'
        self.root.mkdir()
        self.profile = dict(
            name='Tidarr', folder='/ssd_downloads/MusicOnly', enabled=True, owner=True, kind='tidarr'
        )
        self.event = dict(
            source='tidarr',
            requestId='track-1',
            target='music',
            state='completed',
            files=['/ssd_downloads/MusicOnly/ok.flac'],
        )

    def test_ai_single_track_is_limited_to_current_candidates(self):
        with app.database(self.ctx) as db:
            row = dict(
                id='a' * 32,
                status='inspected',
                proof=dict(
                    tags=dict(tracknumber='1', title='First', musicbrainz_trackid='', musicbrainz_albumid=''),
                    samples=2000,
                    rate=2000,
                ),
            )
            meta.store(db, row)
        ai = self.ctx['ai'] = Mock(return_value={'ok': True, 'candidate_id': '4'})
        with patch.object(batch, 'verify_row'):
            reply = self.call('metadata_suggest', id=row['id'], artist=2, album=3)
        self.assertEqual(reply['candidate_id'], '4')
        self.assertEqual([x['id'] for x in ai.call_args.args[1]['candidates']], ['4', '6'])
        self.assertFalse(self.case.service.bodies)

    def test_scoped_tidarr_never_uses_an_unapproved_music_or_drama_path(self):
        with self.assertRaises(ValueError):
            self.call('webhook', **self.event)
        self.call('batch_profile', **self.profile)
        for modification in (
            dict(state='running'),
            dict(category='radio'),
            dict(target='audio-dramas'),
            dict(files=['/ssd_downloads/MusicOnly/../Elsewhere/a.mp3']),
            dict(files=self.event['files'] + ['/ssd_downloads/Other/title.flac']),
            dict(files=['/ssd_downloads/MusicOnly/title.exe']),
            dict(requestId=''),
        ):
            with self.assertRaises(ValueError):
                self.call('webhook', **dict(self.event, **modification))
        self.case.allowed = False
        with patch.object(batch, 'opened', side_effect=AssertionError):
            self.assertEqual(self.call('webhook', **self.event)['count'], 1)
            self.assertTrue(self.call('webhook', **self.event)['duplicate'])
            with self.assertRaises(ValueError):
                self.call('webhook', **dict(self.event, files=['/ssd_downloads/MusicOnly/change.flac']))
            with self.assertRaises(ValueError):
                self.call('batch_scan', name='Tidarr')
        self.case.allowed = True
        for f in ('ok.flac', 'another.flac'):
            (self.root / f).write_bytes(b'test')
            os.utime(self.root / f, (200, 200))
        self.assertEqual(self.call('batch_scan', name='Tidarr')['added'], 1)
        self.assertEqual(self.call('batch_scan', name='Tidarr')['added'], 0)
        files = [r['path'] for r in self.call('batch_list')['batch']]
        self.assertEqual(files, self.event['files'])

    def test_tidarr_no_symlinks_or_unapproved_reconfiguration(self):
        self.call('batch_profile', **self.profile)
        self.call('webhook', **self.event)
        (self.root / 'ok.flac').symlink_to(self.case.path)
        with self.assertRaises((ValueError, OSError)):
            self.call('batch_scan', name='Tidarr')
        self.call('save', category='changed')
        with self.assertRaises(ValueError):
            self.call('webhook', **self.event)
        self.assertFalse(self.call('batch_list')['batch'])

    def test_tidarr_later_event_not_blocked_by_first_and_dismiss_is_safe(self):
        self.call('batch_profile', **self.profile)
        self.call('webhook', **self.event)
        self.call('webhook', **dict(self.event, requestId='b', files=['/ssd_downloads/MusicOnly/b.mp3']))
        good = self.root / 'b.mp3'
        good.write_bytes(b'123')
        os.utime(good, (200, 200))
        with self.assertRaises((ValueError, OSError)):
            self.call('batch_scan', name='Tidarr')
        self.assertEqual(self.call('batch_scan', name='Tidarr')['added'], 1)
        key = self.call('batch_list')['manifests'][0]['id']
        with self.assertRaises(ValueError):
            self.call('batch_dismiss', id=key)
        self.assertEqual(self.call('batch_dismiss', id=key, confirm=True)['manifests'], [])
        self.assertTrue(good.is_file())

    @unittest.skipUnless(fixture.CODECS, 'ffmpeg and mutagen required')
    def test_real_tags_history_candidates_no_paths_and_failure_closed(self):
        self.case.path.unlink()
        fixture.generate(self.case.path)
        item = self.case.preview()
        ai = self.ctx['ai'] = Mock(return_value={'ok': True})
        data = dict(id=item['id'], task='music.metadata', source_index=0)
        self.call('ai', **data)
        payload = ai.call_args.args[1]
        self.assertEqual(payload['tracks'][0]['title'], 'First')
        self.assertEqual(payload['evidence'][0]['status'], 'grabbed')
        self.assertEqual(payload['candidates'][0]['id'], '4')
        self.assertNotIn('SAB_1', str(payload))
        self.assertNotIn('/ssd_downloads', str(payload))
        with patch.object(app.Lidarr, 'pages', return_value=[]):
            with self.assertRaises(ValueError):
                self.call('ai', **data)
        with self.assertRaises(ValueError):
            self.call('ai', **dict(data, source_index=99))
        self.case.path.write_bytes(b'changed')
        os.utime(self.case.path, (200, 200))
        with self.assertRaises(ValueError):
            self.call('ai', **data)
        self.assertEqual(ai.call_count, 1)
        self.assertFalse(self.case.service.bodies)

    @unittest.skipUnless(fixture.CODECS, 'ffmpeg and mutagen required')
    def test_artwork_preview_and_source_change(self):
        with app.database(self.ctx) as db:
            row = meta.create(db, 'title.flac', 1234)
            path = meta.path_of(row)
            fixture.generate(path)
            row.update(
                size=path.stat().st_size, batch=dict(source='download', file={'path': self.event['files'][0]})
            )
            cover = self.root / 'cover.jpg'

            def make(color):
                return subprocess.check_output(
                    [
                        'ffmpeg',
                        '-nostdin',
                        '-v',
                        'error',
                        '-f',
                        'lavfi',
                        '-i',
                        f'color=c={color}:s=240x240',
                        '-frames:v',
                        '1',
                        '-c:v',
                        'mjpeg',
                        '-f',
                        'image2pipe',
                        'pipe:1',
                    ]
                )

            cover.write_bytes(make('blue'))
            plan = {'mbid': 'unused'}
            art = evidence.artwork_preview(db, self.ctx, row, plan)
            self.assertEqual(art['source'], 'cover.jpg')
            self.assertTrue(art['thumbnail'].startswith('/9j/'))
            self.assertTrue(art['add'])
            row['artwork'] = art
            remote = {'cover': b'do not choose'}
            evidence.confirm_artwork(db, self.ctx, row, plan, remote)
            self.assertEqual(remote['cover'], cover.read_bytes())
            cover.write_bytes(make('red'))
            with self.assertRaises(ValueError):
                evidence.confirm_artwork(db, self.ctx, row, plan, {})
            with self.assertRaises(ValueError):
                evidence.preview_image(b'<not-an-image>')
