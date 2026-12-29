"""Private, read-only media inventory. All media here is synthetic."""

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from mutagen.id3 import TALB, TPE1, TPE2, TPOS, TRCK, TXXX, UFID
from mutagen.wave import WAVE

import music_pool44 as pool
from music_audio import Review, stamp


class Inventory(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / 'media'
        self.root.mkdir()
        self.out = self.base / 'scan.jsonl'
        self.cache = Path(str(self.out) + '.cache.sqlite')

    def audio(self, name='a.wav', frames=8000):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(p), 'wb') as f:
            f.setparams((1, 2, 8000, frames, 'NONE', ''))
            f.writeframes(bytes(frames * 2))
        return p

    def scan(self, **kwargs):
        result = pool.scan(self.root, self.out, **kwargs)
        proof = hashlib.sha256(self.out.read_bytes()).hexdigest()
        self.assertEqual(result['proof'], proof)
        self.assertTrue(result['observed_only'])
        db = sqlite3.connect(self.cache)
        try:
            self.assertEqual(
                dict(db.execute('SELECT k,v FROM meta')).get('complete'),
                proof if result['complete'] else None,
            )
        finally:
            db.close()
        rows = list(map(json.loads, self.out.read_text().splitlines()))
        self.assertEqual(len({row['path'] for row in rows}), len(rows))
        return result, {row['path']: row for row in rows}

    def test_alternate_names_and_audio_image_are_content_checked(self):
        song = self.audio('album/01.\u00a0Song.wav')
        (self.root / 'song.wv.wvp').write_bytes(b'wvpk' + b'\0' * 13)
        (self.root / 'other.wvp').write_bytes(b'text')
        (self.root / 'video.iso').write_bytes(b'some other data')
        image = self.root / 'disc.iso'
        with image.open('wb') as fp:
            fp.seek(510 * 2048)
            fp.write(b'SACDMTOC')
        _, rows = self.scan(sniff=True, all_files=True, sha256=True)
        self.assertEqual(rows[song.relative_to(self.root).as_posix()]['status'], 'audio')
        self.assertEqual(rows['song.wv.wvp']['ext'], '.wv')
        self.assertEqual(rows['song.wv.wvp']['status'], 'unreadable')
        for other in ('other.wvp', 'video.iso'):
            self.assertEqual(rows[other]['status'], 'other')
        self.assertEqual(rows['disc.iso']['status'], 'audio_disc')
        self.assertEqual(rows['disc.iso']['sha256'], hashlib.sha256(image.read_bytes()).hexdigest())

    def test_inventory_tags_and_scope(self):
        name = 'Archiv/Größe/a.WAV'
        p = self.audio(name)
        audio = WAVE(p)
        audio.add_tags()
        for frame in [
            TPE1(text=['Singer']),
            TPE2(text=['Band']),
            TALB(text=['Album']),
            TPOS(text=['1/2']),
            TRCK(text=['3/4']),
            TXXX(desc='MusicBrainz Album Id', text=['album-id']),
            UFID(owner='http://musicbrainz.org', data=b'recording-id'),
        ]:
            audio.tags.add(frame)
        audio.save()
        cover = p.with_suffix('.jpg')
        cover.write_bytes(b'picture')
        before = stamp(p.stat())
        result, rows = self.scan(sha256=True)
        self.assertTrue(result['complete'])
        self.assertEqual(list(rows), [name])
        self.assertEqual(result['audio_bytes'], p.stat().st_size)
        row = rows[name]
        self.assertEqual(row['sha256'], hashlib.sha256(p.read_bytes()).hexdigest())
        self.assertEqual(row['stamp'], before)
        self.assertEqual(stamp(p.stat()), before)
        self.assertEqual(row['ms'], 1000)
        self.assertEqual(row['ext'], '.wav')
        self.assertEqual(row['status'], 'audio')
        self.assertEqual(
            row['tags'],
            {
                'artist': 'Singer',
                'albumartist': 'Band',
                'album': 'Album',
                'title': '',
                'tracknumber': '3/4',
                'discnumber': '1/2',
                'musicbrainz_albumid': 'album-id',
                'musicbrainz_trackid': 'recording-id',
                'musicbrainz_releasetrackid': '',
            },
        )
        self.assertEqual(row['ambiguous'], [])
        with patch.object(pool, '_inspect', side_effect=AssertionError):
            _, rows = self.scan(all_files=True, sha256=True)
        other = rows[str(cover.relative_to(self.root))]
        self.assertEqual(other['status'], 'other')
        self.assertIsNone(other['sha256'])
        self.assertEqual(other['stamp'], stamp(cover.stat()))
        for path in (self.out, self.cache):
            self.assertEqual(path.stat().st_mode & 0o077, 0)

    def test_sniff_extensions_conflicts_and_unreadable(self):
        self.audio('untagged')
        wav = self.audio('conflict.wav')
        audio = WAVE(wav)
        audio.add_tags()
        audio.tags.add(TPE1(text=['Artist A', 'Artist B']))
        audio.save()
        (self.root / 'bad.ape').write_bytes(b'bad')
        (self.root / 'text').write_bytes(b'not audio')
        _, rows = self.scan()
        self.assertNotIn('untagged', rows)
        row = rows['conflict.wav']
        self.assertEqual(row['tags']['artist'], '')
        self.assertEqual(row['ambiguous'], ['artist'])
        self.assertEqual(rows['bad.ape']['status'], 'unreadable')
        result, rows = self.scan(sniff=True, all_files=True, sha256=True)
        self.assertEqual(result['counts']['audio'], 2)
        self.assertEqual(rows['untagged']['ext'], '.wav')
        self.assertTrue(rows['untagged']['sniffed'])
        self.assertEqual(rows['text']['status'], 'other')
        self.assertIsNone(rows['text']['sha256'])

    def test_resume_hash_upgrade_and_rewalk(self):
        a, b, c = [self.audio(name + '.wav') for name in 'abc']
        for n in range(3):
            result, rows = self.scan(limit=1)
            self.assertEqual(len(rows), n + 1)
            self.assertEqual(result['complete'], n == 2)
            self.assertEqual(result['counts']['examined'], 1)
            self.assertEqual(result['counts'].get('cached', 0), n)
        self.assertIsNone(rows['a.wav']['sha256'])
        self.assertFalse(self.scan(limit=1, sha256=True)[0]['complete'])
        result, rows = self.scan(sha256=True)
        self.assertEqual(result['counts']['cached'], 1)
        self.assertTrue(all(row['sha256'] for row in rows.values()))
        b.unlink()
        self.audio(a.name, frames=16000)
        result, rows = self.scan(sha256=True)
        self.assertEqual(result['counts']['cached'], 1)
        self.assertEqual(result['counts']['examined'], 1)
        self.assertEqual(set(rows), {a.name, c.name})
        self.assertEqual(rows[a.name]['ms'], 2000)

    def test_links_fifos_and_device_boundaries(self):
        p = self.audio('dir/a.wav')
        os.link(p, self.root / 'alias.wav')
        (self.root / 'link.wav').symlink_to(p)
        (self.root / 'directory').symlink_to(p.parent)
        os.mkfifo(self.root / 'pipe.wav')
        with patch.object(pool, '_inspect', side_effect=AssertionError):
            result, rows = self.scan()
        self.assertEqual(result['counts']['unsafe'], 5)
        self.assertEqual(rows['link.wav']['error'], 'symlink')
        self.assertEqual(rows['directory']['error'], 'symlink')
        self.assertEqual(rows['dir/a.wav']['error'], 'hardlink')
        self.assertEqual(rows['pipe.wav']['error'], 'special')
        result, rows = self.scan(hardlinks=True)
        self.assertEqual(result['counts']['audio'], 2)
        self.assertEqual(rows['alias.wav']['stamp'][-1], 2)
        fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            self.assertEqual(
                {row['error'] for row in pool._walk(fd, -1, set())}, {'symlink', 'filesystem'}
            )
        finally:
            os.close(fd)

    def test_changed_during_examination(self):
        p = self.audio()
        real = pool._metadata

        def change(src, ext):
            row = real(src, ext)
            p.write_bytes(b'changed')
            return row

        with patch.object(pool, '_metadata', side_effect=change):
            result, rows = self.scan()
        self.assertFalse(result['complete'])
        self.assertEqual(rows[p.name]['status'], 'unsafe')
        result, rows = self.scan()
        self.assertEqual(result['counts']['examined'], 1)
        self.assertEqual(rows[p.name]['status'], 'unreadable')

    def test_io_failure_retried_and_no_partial_publish_on_interrupt(self):
        p = self.audio()
        with patch.object(pool, '_metadata', side_effect=OSError):
            result, rows = self.scan()
        self.assertFalse(result['complete'])
        self.assertEqual(rows[p.name]['status'], 'unsafe')
        previous = self.out.read_bytes()
        with (
            patch.object(pool, '_metadata', side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            pool.scan(self.root, self.out)
        self.assertEqual(previous, self.out.read_bytes())
        self.assertEqual(list(self.base.glob('.inventory44-*')), [])
        result, rows = self.scan()
        self.assertTrue(result['complete'])
        self.assertEqual(result['counts']['examined'], 1)
        self.assertEqual(rows[p.name]['status'], 'audio')

    def test_concurrent_scan_excluded(self):
        self.audio()
        scope = pool.digest([str(self.root), *stamp(self.root.stat())[:2]])
        with pool._cache(self.out, scope), self.assertRaises(BlockingIOError):
            pool.scan(self.root, self.out)
        self.assertFalse(self.out.exists())
        self.assertTrue(self.scan()[0]['complete'])

    def test_foreign_output_and_wrong_source_rejected(self):
        self.audio()
        link = self.base / 'symlink'
        link.symlink_to(self.root)
        for root, out in ((self.root, self.root / 'out'), (self.root, link / 'out'), (link, self.out)):
            with self.assertRaises(Review):
                pool.scan(root, out)
        self.assertFalse((self.root / 'out').exists())
        self.out.write_bytes(b'foreign')
        self.out.chmod(0o600)
        with self.assertRaises(Review):
            pool.scan(self.root, self.out)
        self.assertEqual(self.out.read_bytes(), b'foreign')
        self.out.unlink()
        self.scan()
        other = self.base / 'other'
        other.mkdir()
        with self.assertRaises(Review):
            pool.scan(other, self.out)
        self.out.write_bytes(b'changed')
        with self.assertRaises(Review):
            pool.scan(self.root, self.out)
        self.assertEqual(self.out.read_bytes(), b'changed')

    @unittest.skipUnless(shutil.which('ffmpeg'), 'ffmpeg unavailable')
    def test_real_containers(self):
        for ext in ['flac', 'm4a', 'mp3', 'opus', 'ogg']:
            subprocess.run(
                [
                    'ffmpeg',
                    '-nostdin',
                    '-v',
                    'error',
                    '-f',
                    'lavfi',
                    '-i',
                    'anullsrc=r=44100:cl=mono',
                    '-t',
                    '1',
                    '-metadata',
                    'artist=Synth',
                    str(self.root / ('song.' + ext)),
                ],
                timeout=10,
                check=True,
            )
        result, rows = self.scan()
        self.assertEqual(result['counts']['audio'], 5)
        for row in rows.values():
            self.assertEqual(row['tags']['artist'], 'Synth')
            self.assertLess(abs(row['ms'] - 1000), 100)


if __name__ == '__main__':
    unittest.main()
