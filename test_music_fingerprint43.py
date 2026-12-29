"""Offline-only acoustic evidence. Fixtures use synthetic measurements and test sweeps."""

import hashlib
import json
import math
import os
import random
import shutil
import sqlite3
import subprocess
import tempfile
import time
import unittest
from array import array
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import music_fingerprint43 as fp
from music_audio import Review, stamp


def words(seed=101, n=200):
    return random.Random(seed).randbytes(n * 4)


class Score(unittest.TestCase):
    def test_offsets_bit_noise_and_unrelated(self):
        sample = words()
        self.assertEqual(fp.compare(sample, sample), (1.0, 0))
        shifted = words(11, n=4) + sample[:-16]
        self.assertEqual(fp.compare(sample, shifted), (1.0, 495))
        self.assertEqual(fp.compare(shifted, sample), (1.0, -495))
        noisy = bytes(x ^ (1 if i % 4 == 0 else 0) for i, x in enumerate(sample))
        self.assertEqual(fp.compare(noisy, sample), (0.96875, 0))
        self.assertIsNone(fp.compare(sample, words(3)))
        self.assertIsNone(fp.compare(sample, sample[:700] + words(8, n=25)))
        self.assertIsNone(fp.compare(sample, sample[:500]))
        with self.assertRaises(Review):
            fp.compare(sample, b'broken')

    def test_short_or_oversized_never_matches(self):
        for value in (b'', bytes(100), bytes(fp.RATE * 2 * (fp.SECONDS + 1))):
            with self.assertRaises(Review):
                fp._fingerprint(value)


class Source(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.cache = self.base / 'fp.sqlite'
        self.root = self.base / 'downloads'
        self.names = ['A/Album/first.flac', 'B/second.mp3', 'C/extra.flac']
        for name in self.names:
            p = self.root / name
            p.parent.mkdir(parents=True)
            p.write_bytes(b'local sample')
        self.sig = {name: stamp((self.root / name).stat()) for name in self.names}

    def observe(self, index, num, ms=60000, **kw):
        name = self.names[num]
        return index.observe(self.root, name, self.sig[name], ms, **kw)

    @patch.object(fp, '_sample', return_value=('pcm', words()))
    def test_cached_matches_revalidate_each_source(self, sample):
        with fp.Fingerprints(self.cache) as index:
            self.assertEqual(self.observe(index, 0)['matches'], [])
            (match,) = self.observe(index, 1)['matches']
            self.assertEqual(
                match, {'kind': 'identical_sample', 'path': self.names[0], 'score': 1.0, 'offset': 0}
            )
            self.assertEqual(self.observe(index, 2, 62001)['matches'], [])
        self.assertEqual(self.cache.stat().st_mode & 0o077, 0)
        with fp.Fingerprints(self.cache) as index:
            self.assertEqual(self.observe(index, 1)['status'], 'cached')
            guard = {'scope': {'A', 'B'}, 'active': {'a'}}
            self.assertFalse(self.observe(index, 1, guard=guard)['matches'])
            with self.assertRaises(Review):
                self.observe(index, 0, guard=guard)
            first = self.root / self.names[0]
            first.write_bytes(b'changed')
            self.assertFalse(self.observe(index, 1)['matches'])
            with self.assertRaises(Review):
                self.observe(index, 0)
            self.sig[self.names[0]] = stamp(first.stat())
            self.assertEqual(self.observe(index, 0)['status'], 'indexed')
        self.assertEqual(sample.call_count, 4)

    @patch.object(fp, '_sample')
    def test_no_links_source_modification_or_reuse_of_unrelated_db(self, sample):
        with fp.Fingerprints(self.cache) as index:
            name = self.root / self.names[0]
            os.link(name, self.root / 'alias.flac')
            with self.assertRaises(Review):
                index.observe(self.root, self.names[0], stamp(name.stat()), 60000)
            (self.root / 'sym').symlink_to(self.root / 'B')
            with self.assertRaises((OSError, Review)):
                index.observe(self.root, 'sym/second.mp3', self.sig[self.names[1]], 60000)
            with self.assertRaises(Review):
                index.observe(self.root, '../B/second.mp3', self.sig[self.names[1]], 60000)
            sample.assert_not_called()

            def mutate(fd, ext):
                (self.root / self.names[1]).write_bytes(b'updated during examination')
                return 'pcm', words()

            sample.side_effect = mutate
            with self.assertRaises(Review):
                self.observe(index, 1)

            def replace_directory(fd, ext):
                (self.root / 'A').rename(self.root / 'old')
                (self.root / 'A/Album').mkdir(parents=True)
                (self.root / self.names[0]).write_bytes(b'local sample')
                return 'pcm', words()

            (self.root / 'alias.flac').unlink()
            self.sig[self.names[0]] = stamp(name.stat())
            sample.side_effect = replace_directory
            with self.assertRaises(Review):
                self.observe(index, 0)
            self.assertEqual(index.db.execute('SELECT count(*) FROM fp43').fetchone()[0], 0)
        unrelated = self.base / 'other.sqlite'
        cx = sqlite3.connect(unrelated)
        cx.execute('CREATE TABLE unrelated(a)')
        cx.close()
        unrelated.chmod(0o600)
        old = unrelated.read_bytes()
        with self.assertRaises(Review), fp.Fingerprints(unrelated):
            self.fail()
        self.assertEqual(unrelated.read_bytes(), old)

    def cli_args(self):
        args = SimpleNamespace(
            cache=self.cache,
            out=self.base / 'out',
            root=self.root,
            guard=self.base / 'guard',
            manifest=self.base / 'input',
            candidates_only=False,
            offset=0,
            limit=None,
        )
        guard = {
            'scope': ['A', 'B', 'C'],
            'folders': [],
            'albums': [3],
            'checked': time.time(),
            'complete': True,
        }
        args.guard.write_text(json.dumps(guard))
        docs = []
        for i, name in enumerate(self.names):
            p = Path(name)
            action = 'candidate' if i else 'occupied'
            item = {'path': p.name, 'action': action, 'ms': 60000, 'target': {'albumId': i + 1}}
            docs.append(
                {
                    'status': 'scanned',
                    'prefix': 'A' if not i else '',
                    'folder': p.parent.name,
                    'files': [item],
                    'entries': {p.name: self.sig[name]},
                }
            )
        args.manifest.write_text(''.join(json.dumps(doc) + '\n' for doc in docs))
        args.proof = hashlib.sha256(args.manifest.read_bytes()).hexdigest()
        return args

    def test_cli_target_guard_proof_and_scope(self):
        args = self.cli_args()
        original = args.manifest.read_bytes()
        args.manifest.write_bytes(original + b' ')
        with self.assertRaises(Review):
            fp.scan(args)
        self.assertFalse(self.cache.exists())
        self.assertFalse(args.out.exists())
        args.manifest.write_bytes(original)
        args.out = self.root / 'forbidden'
        with self.assertRaises(Review):
            fp.scan(args)
        self.assertFalse(args.out.exists())
        args.out = self.base / 'new'
        args.guard.write_text(
            json.dumps(
                {
                    'scope': ['A'],
                    'folders': [],
                    'albums': [],
                    'checked': time.time() - 1000,
                    'complete': True,
                }
            )
        )
        with self.assertRaises(Review):
            fp.scan(args)
        self.assertFalse(args.out.exists())

    @patch.object(fp, '_sample', side_effect=[('first', words()), ('second', words())])
    def test_cli_nested_resume_and_read_only_match(self, sample):
        args = self.cli_args()
        original = args.manifest.read_bytes()
        args.limit = 1
        self.assertEqual(fp.scan(args)['counts'], {'indexed': 1})
        first = json.loads(args.out.read_bytes())
        self.assertEqual(args.out.stat().st_mode & 0o077, 0)
        self.assertEqual((first['folder'], first['path']), ('A', 'Album/first.flac'))
        args.out = self.base / 'results'
        args.candidates_only, args.limit = True, None
        report = fp.scan(args)
        self.assertTrue(report['observed_only'])
        self.assertEqual(report['counts'], {'indexed': 1, 'with_matches': 1, 'held': 1})
        b, c = map(json.loads, args.out.read_text().splitlines())
        self.assertEqual(
            b['matches'], [{'path': self.names[0], 'kind': 'similar', 'score': 1.0, 'offset': 0}]
        )
        self.assertNotIn('target', b)
        self.assertEqual(c['matches'], [])
        self.assertEqual(c['status'], 'held')
        self.assertEqual(sample.call_count, 2)
        args.out = self.base / 'later'
        args.candidates_only, args.limit, args.offset = False, 1, 1
        self.assertEqual(fp.scan(args)['counts'], {'cached': 1, 'with_matches': 1})
        self.assertEqual(args.manifest.read_bytes(), original)
        self.assertTrue(all((self.root / name).read_bytes() == b'local sample' for name in self.names))


@unittest.skipUnless(shutil.which('ffmpeg'), 'FFmpeg erforderlich')
class Native(unittest.TestCase):
    def test_local_decode_only(self):
        with tempfile.TemporaryDirectory() as d:
            fn = Path(d) / 'noise.flac'
            subprocess.run(
                [
                    'ffmpeg',
                    '-nostdin',
                    '-v',
                    'error',
                    '-f',
                    'lavfi',
                    '-i',
                    'anoisesrc=color=pink:duration=21:seed=119',
                    '-ac',
                    '2',
                    '-ar',
                    '44100',
                    str(fn),
                ],
                check=True,
            )
            with patch.object(fp, '_fingerprint', side_effect=len), fn.open('rb') as f:
                value, size = fp._sample(f.fileno(), '.flac')
            self.assertEqual(len(value), 64)
            self.assertEqual(size, 21 * fp.RATE * 2)

    def test_native_fingerprints_and_silence(self):
        try:
            fp._library()
        except Review:
            self.skipTest('Chromaprint erforderlich')
        with self.assertRaises(Review):
            fp._fingerprint(bytes(fp.RATE * 2 * 24))
        # Non-musical test signal with sweeps and changing spectral content.
        signals = array('h')
        for i in range(fp.RATE * 24):
            t = i / fp.RATE
            signals.append(
                round(
                    12000 * math.sin(2 * math.pi * (200 * t + 40 * t * t))
                    + 8000 * math.sin(2 * math.pi * (1500 * t - 22 * t * t))
                )
            )
        first = fp._fingerprint(signals.tobytes())
        self.assertEqual(fp.compare(first, fp._fingerprint(signals.tobytes())), (1.0, 0))


if __name__ == '__main__':
    unittest.main()
