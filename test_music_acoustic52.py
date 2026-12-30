"""Offline cross-source tests, including optional local electronic sweeps."""
import base64
import hashlib
import json
import random
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

import media48
import music_acoustic52 as acoustic
import music_fingerprint43 as fp
from music_audio import Review, stamp

MBID = '14b54676-771e-49d5-bd78-95828bb7d87e'
WORDS = random.Random(109).randbytes(800)
SAMPLE = hashlib.sha256(WORDS).hexdigest()


class Recognition(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.state = base / 'private'
        self.state.mkdir(mode=0o700)
        self.ctx = {'root': self.state}
        self.archive = base / 'archive'
        self.downloads = base / 'downloads'
        self.archive.mkdir()
        self.downloads.mkdir()
        self.first = self.create(self.archive, 'Bestandsschutz/A/B/Artist/Album/first.wav')
        self.second = self.create(self.downloads, 'New/other.m4a')
        self.signal = patch.object(fp, '_sample', return_value=(SAMPLE, WORDS))
        self.mock = self.signal.start()
        self.addCleanup(self.signal.stop)

    def create(self, root, name):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'synthetic sample')
        return root, Path(name), stamp(path.stat()), 60000

    def test_scopes_and_hints_only(self):
        with patch.object(acoustic, '_lookup') as lookup:
            a = acoustic.observe(self.ctx, *self.first,
                                 metadata=dict(artist='Artist', title='Song', musicbrainz_trackid=MBID))
            self.assertEqual(a['status'], 'indexed')
            self.assertFalse(a['matches'])
            b = acoustic.observe(self.ctx, *self.second)
            self.assertEqual(b['recordings'], [MBID])
            self.assertEqual(b['matches'], ['Artist – Song'])
            self.assertEqual(b['external'], 'off')
            self.assertNotIn('source', b)
            self.assertNotIn('target', b)
            self.assertEqual(acoustic.observe(self.ctx, *self.second)['status'], 'cached')
            self.assertEqual(self.mock.call_count, 2)
            self.assertFalse(acoustic.observe(self.ctx, *self.second[:3], 74000)['matches'])
            lookup.assert_not_called()
        self.assertEqual((self.state / 'intake46.sqlite').stat().st_mode & 0o777, 0o600)

    def test_old_intake_cache_and_self_exclusion(self):
        root, rel, sig, duration = self.first
        name = rel.with_suffix('.mp3')
        self.create(root, name)
        with fp.Fingerprints(self.state / 'intake46.sqlite') as index:
            index.observe(root, name, stamp((root / name).stat()), duration)
        self.assertEqual(acoustic.observe(self.ctx, *self.second)['matches'], ['first'])
        with patch.object(fp, '_sample') as sample:
            hints = acoustic.observe(self.ctx, root, name, stamp((root / name).stat()), duration)
            self.assertEqual(hints['matches'], ['other'])
            sample.assert_not_called()

    def test_media47_read_only(self):
        with media48.connection(self.ctx) as sql:
            sql.execute('CREATE TABLE music47(id INTEGER PRIMARY KEY, duration INTEGER, sample TEXT)')
        for i, present in enumerate((True, False)):
            mid = media48.record(
                self.ctx, 'music', 'music-library', 'm' + str(i),
                path=f'/unmounted/{i}.flac', stamp=[400, i, 1, 2, 3, 1],
                metadata=dict(artist='Library', title=f'Title {i}', musicbrainz_trackid=MBID),
                checks=dict(chromaprint=base64.b64encode(WORDS).decode()),
                confirmed=True, present=present,
            )
            with media48.connection(self.ctx) as sql:
                sql.execute('INSERT INTO music47 VALUES(?,?,?)', (mid, 60700, 'other'))
        before = (self.state / 'media48/media.sqlite').read_bytes()
        result = acoustic.observe(self.ctx, *self.second)
        self.assertEqual(result['matches'], ['Library – Title 0'])
        self.assertEqual(result['recordings'], [MBID])
        self.assertEqual(before, (self.state / 'media48/media.sqlite').read_bytes())

    def test_duration_index_new_and_upgrade(self):
        import library47_files as files

        with media48.connection(self.ctx) as sql:
            files.schema(sql)
            self.assertEqual(sql.execute("PRAGMA index_info(by_duration47)").fetchone()[2], 'duration')
            sql.execute('DROP INDEX by_duration47')
            sql.execute('INSERT INTO work47(phase,source,task,body) VALUES(1,?,?,?)', ('music', 'pending', '{}'))
            files.schema(sql)
            files.schema(sql)
            self.assertTrue(sql.in_transaction)
            self.assertEqual(sql.execute('SELECT task FROM work47').fetchone()[0], 'pending')
            plan = sql.execute('EXPLAIN QUERY PLAN SELECT id FROM music47 WHERE duration BETWEEN 1 AND 90')
            self.assertIn('by_duration47', next(plan)[3])

    def test_library_index_also_samples_wma(self):
        import library47_files as files

        proof = dict(pcm='x', rate=44100, samples=44100 * 42, bits=32, channels=2, tags={})
        path = self.archive / 'other.wma'
        path.write_bytes(b'local sample')
        with patch.object(files, 'verify_copy', return_value=proof):
            entry = files.analyze(path, 'music', '.wma')
            self.assertEqual(entry['checks']['chromaprint'], base64.b64encode(WORDS).decode())
            self.assertEqual(entry['metadata']['duration_ms'], 42000)
            self.assertFalse('chromaprint' in files.analyze(path, 'audiobook', '.wma')['checks'])

    def test_holds_and_no_exfiltration(self):
        root, rel, sig, ms = self.first
        (root / 'indirect').symlink_to(root / rel)
        with patch.object(acoustic, '_lookup') as lookup:
            for name in ('../outside', '/escape', 'indirect', './first.wav'):
                result = acoustic.observe(self.ctx, root, name, sig, ms, acoustid_key='example')
                self.assertEqual(result['status'], 'held')
                self.assertFalse(result['matches'])
            self.assertEqual(acoustic.observe(self.ctx, root, rel, sig, 15000)['status'], 'held')
            (root / rel).write_bytes(b'changed')
            self.assertEqual(acoustic.observe(self.ctx, *self.first, acoustid_key='example')['status'], 'held')
            self.mock.assert_not_called()
            lookup.assert_not_called()

    def test_fail_closed_on_directory_swap(self):
        def replace(fd, extension):
            root, rel = self.first[:2]
            (root / 'Bestandsschutz').rename(root / 'moved')
            self.create(root, rel)
            return SAMPLE, WORDS

        self.mock.side_effect = replace
        with patch.object(acoustic, '_lookup') as lookup:
            self.assertEqual(acoustic.observe(self.ctx, *self.first, acoustid_key='example')['status'], 'held')
            lookup.assert_not_called()
        with fp.Fingerprints(self.state / 'intake46.sqlite') as index:
            self.assertEqual(index.db.execute('SELECT COUNT(*) FROM fp43').fetchone()[0], 0)

    def test_opt_in_and_expiry(self):
        key = 'private-test-token'
        with patch.object(acoustic, '_lookup', return_value=[(.97, 'Artist – Title', MBID)]) as call:
            a = acoustic.observe(self.ctx, *self.first, acoustid_key=key)
            b = acoustic.observe(self.ctx, *self.first, acoustid_key=key)
            c = acoustic.observe(self.ctx, *self.first)
            call.assert_called_once_with(WORDS, 60, key)
            self.assertEqual(a['recordings'], [MBID])
            self.assertEqual(b['external'], 'cached')
            self.assertEqual(c['recordings'], [])
            self.assertEqual(c['external'], 'off')
        self.assertNotIn(key.encode(), (self.state / 'intake46.sqlite').read_bytes())
        with fp.Fingerprints(self.state / 'intake46.sqlite') as index:
            with index.db:
                index.db.execute('UPDATE lookup52 SET expires=0')
        with patch.object(acoustic, '_lookup', side_effect=OSError(key)):
            result = acoustic.observe(self.ctx, *self.first, acoustid_key=key)
            self.assertEqual(result['external'], 'error')
            self.assertEqual(result['status'], 'cached')
            self.assertNotIn(key, str(result))

    def test_lookup_privacy_and_validation(self):
        reply = MagicMock(status=200)
        reply.read.return_value = json.dumps(dict(status='ok', results=[
            dict(score=.96, recordings=[
                dict(id=MBID, artists=[dict(name='Name')], title='Track', duration=60),
                dict(id=MBID, title='Too long', duration=190),
                dict(id='not-an-id', title='Malformed'),
            ]),
            dict(score=.20, recordings=[dict(id=MBID, title='Weak')]),
        ])).encode()
        with patch.object(acoustic.http.client, 'HTTPSConnection') as conn, \
                patch.object(acoustic, '_encode', return_value='AQTEST'):
            conn.return_value.getresponse.return_value = reply
            self.assertEqual(acoustic._lookup(WORDS, 60, {'app': 'example', 'user': 'approved'}),
                             [(.96, 'Name – Track', MBID)])
            conn.assert_called_once_with('api.acoustid.org', timeout=12)
            method, path, body, headers = conn.return_value.request.call_args.args
            self.assertEqual((method, path), ('POST', '/v2/lookup'))
            self.assertEqual(body, 'meta=recordings&duration=60&fingerprint=AQTEST')
            self.assertEqual(headers['Acoustid-App-Key'], 'example')
            self.assertEqual(headers['Acoustid-User-Key'], 'approved')
            reply.status = 302
            with self.assertRaises(Review):
                acoustic._lookup(WORDS, 60, 'example')

    def test_429_or_code14_backoff_shared_across_files(self):
        response = MagicMock(status=429)
        response.getheader.return_value = '3'
        with patch.object(acoustic.http.client, 'HTTPSConnection') as conn, \
                patch.object(acoustic, '_encode', return_value='AQTEST'), \
                patch.object(acoustic.time, 'time', return_value=100) as now:
            conn.return_value.getresponse.return_value = response
            def identify(track):
                return acoustic.observe(self.ctx, *track, acoustid_key='example')['external']

            self.assertEqual(identify(self.first), 'backoff')
            now.return_value = 102
            self.assertEqual(identify(self.second), 'backoff')
            self.assertEqual(conn.call_count, 1)
            now.return_value = 103
            response.status = 200
            response.read.return_value = b'{"error":{"code":14},"status":"error"}'
            self.assertEqual(identify(self.second), 'backoff')
            now.return_value = 106
            self.assertEqual(identify(self.first), 'backoff')
            self.assertEqual(conn.call_count, 2)
            now.return_value = 107
            response.read.return_value = b'{"status":"ok","results":[]}'
            self.assertEqual(identify(self.first), 'ok')
            self.assertEqual(conn.call_count, 3)

    def test_corrupt_database_not_replaced(self):
        path = self.state / 'intake46.sqlite'
        with sqlite3.connect(path) as db:
            db.execute('CREATE TABLE important (value TEXT)')
        db.close()
        path.chmod(0o600)
        before = path.read_bytes()
        self.assertEqual(acoustic.observe(self.ctx, *self.first)['status'], 'held')
        self.assertEqual(path.read_bytes(), before)

    def test_explicit_demux_and_no_filename(self):
        self.signal.stop()
        with patch.object(fp, '_fingerprint', return_value=WORDS), \
                patch.object(fp.subprocess, 'run', return_value=MagicMock(returncode=0, stdout=b'pcm')) as run:
            for ext, demux in [('.m4a','mov'),('.wma','asf'),('.ogg','ogg'),('.opus','ogg'),('.wav','wav')]:
                fp._sample(9, ext)
                args = run.call_args.args[0]
                self.assertEqual(args[args.index('-f') + 1], demux)
                self.assertEqual(args[args.index('-i') + 1], 'fd:')
                self.assertEqual(args[args.index('-protocol_whitelist') + 1], 'fd')
                self.assertEqual(run.call_args.kwargs['stdin'], 9)
            with self.assertRaises(Review):
                fp._sample(9, '.m3u8')

    def test_archive_uses_shared_recognition_for_all_four_input_formats(self):
        import music_archive52

        self.signal.stop()
        ctx = dict(self.ctx, media_allowed=lambda: True)
        db = MagicMock(config={'enabled': True})
        db.get.return_value = {}
        records = []
        for i, ext in enumerate(('.MP3', '.wav', '.M4a', '.wma', '.mp3')):
            _, rel, signature, ms = self.create(
                self.archive, f'Bestandsschutz/A/B/Artist/Album/Track {i}{ext}'
            )
            records.append(dict(path=str(rel), id=str(i), stamp=signature, status='audio',
                                tags=dict(artist='Artist', title='Song'), ms=ms if i < 4 else 12000))
        guard = dict(scope={'Bestandsschutz'}, active=set())
        with patch('music22.database') as database, \
                patch('music_pipeline46.active', return_value=dict(ai=True, fingerprints=True)), \
                patch('music_batch43.policy', return_value=dict(fingerprints=True)), \
                patch('imports25.settings', return_value=dict(names_ai=True)), \
                patch.object(fp, '_fingerprint', return_value=WORDS), \
                patch.object(fp.subprocess, 'run', return_value=MagicMock(returncode=0, stdout=b'pcm')) as run, \
                patch('music_identity52.identify') as ai:
            database.return_value.__enter__.return_value = db
            ai.return_value = {r['id']: dict(status='unknown', model='test') for r in records}
            page = music_archive52.identify_page(ctx, self.archive, records, guard, names=True, openai_only=True)
            self.assertEqual([x['result']['acoustic']['status'] for x in page], ['indexed'] * 4 + ['held'])
            args = [call.args[0] for call in run.call_args_list]
            self.assertEqual([a[a.index('-f') + 1] for a in args], ['mp3', 'wav', 'mov', 'asf'])
            ai.assert_called_once()
            items = ai.call_args.args[1]
            self.assertTrue(ai.call_args.kwargs['openai_only'])
            self.assertEqual(len(items), 5)
            self.assertIn('Artist – Song', items[1]['matches'])
            self.assertNotIn('Bestandsschutz', str(items))
            self.assertFalse(any('rel' in r or 'root' in r for r in items))


@unittest.skipUnless(shutil.which('ffmpeg'), 'FFmpeg erforderlich')
class Native(unittest.TestCase):
    def test_native_formats(self):
        try:
            fp._library()
        except Review:
            self.skipTest('Chromaprint erforderlich')
        # Synthetic, non-musical measurement signal.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            data, state = root / 'media', root / 'private'
            data.mkdir()
            state.mkdir(mode=0o700)
            sweep = 'aevalsrc=0.4*sin(2*PI*(200*t+40*t*t))+0.2*sin(2*PI*(1500*t-22*t*t)):s=44100:d=24'
            for ext in ('.flac', '.mp3', '.wav', '.m4a', '.wma', '.ogg', '.opus'):
                with self.subTest(ext=ext):
                    path = data / ('test' + ext)
                    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i', sweep,
                                    str(path)], check=True)
                    info = acoustic.observe({'root': state}, data, path.name, stamp(path.stat()), 24000)
                    self.assertEqual(info['status'], 'indexed', info)
                    if ext == '.wav':
                        self.assertTrue(info['matches'])
            with fp.Fingerprints(state / 'intake46.sqlite') as index:
                words = index.db.execute('SELECT words FROM fp43 LIMIT 1').fetchone()[0]
            self.assertRegex(acoustic._encode(words), r'^[A-Za-z0-9_-]+={0,2}$')


if __name__ == '__main__':
    unittest.main()
