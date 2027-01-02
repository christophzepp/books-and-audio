"""Offline checks for queue authorization, local evidence and cached catalog analysis."""
import json
import math
import struct
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import audio66
import audio66_quality as quality
import audio66_series
import music22
import music_queue60 as queue
import podcast27
from music_audio import digest
from test_music_queue60 import source, track


class Individual(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ctx = dict(root=self.home, media_allowed=lambda: True)
        with music22.database(self.ctx) as db:
            row = dict(downloadId='id', downloadClient=db.config['client'], albumId=3, artistId=2,
                       status='completed', sizeleft=0, trackedDownloadState='importFailed', protocol='usenet',
                       title='Name')
            self.key = music22.identity(db.config, row)
            db.save(dict(id=self.key, config=digest(db.config), row=row), 'review', 'Check')
        self.original = dict(source(), sha256='a' * 64)
        self.target = track()
        self.enterContext(patch('music22.Lidarr'))
        self.enterContext(patch.object(queue, 'analyze', side_effect=self.inspect))
        self.send = self.enterContext(patch('music_import52.import_one', side_effect=self.forward))

    def inspect(self, *args, **kw):
        return {}, [dict(entry=self.original, status='candidate', target=self.target, recognition={})], 'origin'

    def forward(self, *args, **kw):
        return dict(state='verified' if kw['confirm'] else 'ready', tid=11)

    def call(self, cmd, **kwargs):
        return music22.handle('audio66_' + cmd, dict(id=self.key, **kwargs), self.ctx)

    def test_preview_apply_and_no_resend(self):
        data = self.call('preview')
        self.assertEqual(data['ready'], 1)
        self.assertFalse(self.send.call_args.kwargs['confirm'])
        for changes in (dict(ticket='unrelated', confirmed=True), dict(ticket=data['ticket'])):
            with self.assertRaises(ValueError):
                self.call('apply', **changes)
        done = self.call('apply', ticket=data['ticket'], confirmed=True)
        self.assertEqual(done['tracks'][0]['state'], 'verified')
        self.assertTrue(self.send.call_args.kwargs['confirm'])
        with self.assertRaises(ValueError):
            self.call('apply', ticket=data['ticket'], confirmed=True)
        self.assertEqual(self.send.call_count, 2)

    def test_stale_target_stops_before_send(self):
        data = self.call('preview')
        self.target['tid'] = 21
        with self.assertRaisesRegex(ValueError, 'geändert'):
            self.call('apply', ticket=data['ticket'], confirmed=True)
        self.assertEqual(self.send.call_count, 1)

    def test_persistent_local_correction_bound_to_file(self):
        data = self.call('preview')
        self.call('correct', ticket=data['ticket'], index=0, artist='Gruppe', title='Song', confirmed=True)
        with music22.database(self.ctx) as db:
            match, other = audio66.local_matches(db, [self.original, dict(self.original, sha256='b' * 64)])
        self.assertEqual(other, {})
        self.assertEqual(queue._choice(self.original, dict(local66=match),
                                       [track(artist='Gruppe', title='Song')], [], 2000)[0], 'candidate')
        with self.assertRaises(ValueError):
            self.call('apply', ticket=data['ticket'], confirmed=True)
        cfg = self.call('status')
        row, = cfg['corrections']
        result = music22.handle('audio66_forget', dict(id=row['id'], revision=cfg['revision'], confirmed=True), self.ctx)
        self.assertEqual(result['corrections'], [])

    def test_alias_applied_even_without_ai_but_no_mbid_override(self):
        data = self.call('preview')
        self.call('correct', ticket=data['ticket'], index=0, artist='Quartet', title='Blue', alias=True, confirmed=True)
        with music22.database(self.ctx) as db:
            match, = audio66.local_matches(db, [self.original])
        self.assertEqual(match['aliases'], ['Quartet'])
        def choose():
            return queue._choice(self.original, dict(local66=match), [track(artist='Quartet')], [], 2000)[0]
        self.assertEqual(choose(), 'candidate')
        self.original['tags']['musicbrainz_trackid'] = 'other'
        self.assertEqual(choose(), 'no_slot')


class Evidence(unittest.TestCase):
    def test_library_file_change_requires_new_checksum(self):
        import test_library47
        fixture = test_library47.Library()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        path = fixture.album / 'song.mp3'
        path.write_bytes(b'old')
        fixture.configure()
        with patch('library47_files.analyze', return_value=dict(
                checks=dict(result='hashed', rule=1), metadata=dict(title='Test'), fingerprint='')):
            fixture.finish()
            path.write_bytes(b'new')
            fixture.call('schedule')
            fixture.finish()
        finding, = fixture.call('findings', code='changed_file')['rows']
        self.assertEqual(finding['details']['path'], str(path))
        self.assertNotEqual(finding['details']['previous'], finding['details']['current'])

    def test_spectrum(self):
        # Synthetic deterministic test signal, with and without a sharp upper cutoff.
        for high, expected in [(False, 'suspect'), (True, 'no_pattern')]:
            values = [round(5000 * (math.sin(2 * math.pi * 320 * i / quality.N)
                      + (math.sin(2 * math.pi * 440 * i / quality.N) if high else 0)))
                      for i in range(quality.N)]
            sampler = quality.Sampler()
            sampler.feed(struct.pack('<1024h', *values) * 1024, 44100, 1, 16, 20)
            report = sampler.report(dict(extension='.flac'))
            self.assertEqual(report['state'], expected)
        self.assertEqual(quality.Sampler().report({})['state'], 'inconclusive')

    def test_mastering_and_duration(self):
        def sample(album, ms, state='no_pattern'):
            return dict(metadata=dict(album=album, duration_ms=ms, musicbrainz_trackid='rec'),
                        checks=dict(stream40=['pcm', 44100, 16, 2, 44100], audio66=dict(state=state)))
        a = sample('Album', 180000)
        for b in (sample('Album Remastered 2017', 180001), sample('Album', 189000), sample('Album', 180000, 'suspect')):
            self.assertFalse(quality.compare(a, b, False)['comparable'])

    def test_numbering(self):
        def episode(pos, title, season=1, files=1):
            return dict(series='Serie', id='1', book=dict(seasonNumber=season, seriesNumber=pos),
                        title=title, fileCount=files)
        rows = [episode('1-3', 'Box'), episode('5', 'Folge 6'), episode('5', 'Teil', files=0),
                episode('12', 'Folge 12', 2)]
        hits = list(audio66_series.findings(dict(enumerate(rows))))
        self.assertEqual(len(hits), 4)
        self.assertIn('4', [item['title'] for item in hits])

    def test_podcast_version_not_permission(self):
        with tempfile.TemporaryDirectory() as temp:
            store = SimpleNamespace(root=Path(temp))
            for version, native in [('v3.14.0', False), ('4.0.0', True)]:
                gate = dict(ok=True, checked_at=time.time(), bookorbit_instance=dict(version=version))
                path = store.root / 'deployment.json'
                path.write_text(json.dumps(gate))
                info = podcast27.bookorbit_capability(store)
                self.assertEqual(info, dict(version=version, native=native, enabled=False))
                path.write_text(json.dumps(dict(gate, checked_at=1)))
                self.assertIsNone(podcast27.bookorbit_capability(store))
