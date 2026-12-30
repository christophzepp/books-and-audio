"""Generate and validate isolated local work copies. No library or service access."""
from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch
import shutil
import subprocess
import wave

import music22
import music_audio as au
import music_copy52 as copier
from music_pool44 import _metadata

TARGET = dict(title='Probenton', artist='Künstler', album='Erstes Album',
              albumartist='Gruppe', tracknumber='2', discnumber='1',
              musicbrainz_trackid='10000000-0000-4000-8000-000000000001',
              musicbrainz_albumid='20000000-0000-4000-8000-000000000002',
              musicbrainz_releasetrackid='30000000-0000-4000-8000-000000000003',
              musicbrainz_releasegroupid='40000000-0000-4000-8000-000000000004',
              musicbrainz_albumartistid='50000000-0000-4000-8000-000000000005')


class Copy52(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.stage = self.root / 'stage'
        self.stage.mkdir()
        mount = patch.object(music22, 'STAGE', self.stage)
        mount.start()
        self.addCleanup(mount.stop)
        self.folder = self.stage / 'job'
        self.folder.mkdir()

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'ffmpeg & ffprobe')
    def test_native_formats(self):
        for ext, codec in (('mp3', 'libmp3lame'), ('flac', 'flac'), ('m4a', 'aac'),
                           ('wma', 'wmav2'), ('wav', 'pcm_s16le')):
            with self.subTest(ext=ext):
                path = self.folder / ('sound.' + ext)
                subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'sine=frequency=443:duration=2',
                                '-ac', '2', '-threads', '1', '-codec:a', codec, '-map_metadata', '-1',
                                str(path)], stdin=subprocess.DEVNULL, check=True, timeout=30)
                file = copier._TYPES['.' + ext](path)
                if file.tags is not None:
                    file.delete()
                old = au.sha256_file(path)
                before, after = copier.prepare(path, old, TARGET)
                self.assertEqual(after['pcm'], before['pcm'])
                self.assertNotEqual(au.sha256_file(path), old)
                with path.open('rb') as f:
                    tags = _metadata(f, '.' + ext)['tags']
                self.assertEqual(tags['artist'], TARGET['artist'])
                self.assertEqual(tags['title'], TARGET['title'])
                self.assertEqual(tags['musicbrainz_trackid'], TARGET['musicbrainz_trackid'])
                self.assertEqual(tags['musicbrainz_albumid'], TARGET['musicbrainz_albumid'])
                self.assertEqual(after, au.verify_copy(path))
                updated = dict(TARGET, title='Bestätigte Fassung',
                               musicbrainz_trackid='60000000-0000-4000-8000-000000000006')
                first_hash = au.sha256_file(path)
                self.assertRaises(au.Review, copier.prepare, path, first_hash, updated)
                self.assertRaises(au.Review, copier.prepare, path, first_hash, updated,
                                  verified_previous=TARGET['musicbrainz_albumid'])
                self.assertEqual(au.sha256_file(path), first_hash)
                first, second = copier.prepare(path, first_hash, updated,
                                               verified_previous=TARGET['musicbrainz_trackid'])
                self.assertEqual(first, after)
                self.assertEqual(first['pcm'], second['pcm'])
                with path.open('rb') as f:
                    tags = _metadata(f, '.' + ext)['tags']
                self.assertEqual(tags['title'], updated['title'])
                self.assertEqual(tags['musicbrainz_trackid'], updated['musicbrainz_trackid'])

    def fixture(self):
        path = self.folder / 'sample.wav'
        with wave.open(str(path), 'wb') as out:
            out.setparams((1, 2, 44100, 44100, 'NONE', 'not compressed'))
            out.writeframes(bytes(88200))
        return path, au.sha256_file(path)

    def test_isolation_and_source_hash(self):
        path, sha = self.fixture()
        outside = self.root / 'outside.wav'
        shutil.copyfile(path, outside)
        symlink = self.folder / 'link.wav'
        symlink.symlink_to(outside)
        alias = self.stage / 'alias'
        alias.symlink_to(self.folder)
        for bad in (outside, symlink, alias / path.name):
            self.assertRaises(au.Review, copier.prepare, bad, sha, TARGET)
        self.assertRaises(au.Review, copier.prepare, path, '0' * 64, TARGET)
        self.assertRaises(au.Review, copier.prepare, path, sha, TARGET,
                          verified_previous=TARGET['musicbrainz_trackid'])
        os.link(path, self.folder / 'other.wav')
        self.assertRaises(au.Review, copier.prepare, path, sha, TARGET)
        self.assertEqual(au.sha256_file(outside), sha)
        self.assertEqual(au.sha256_file(path), sha)

    def test_reject_ambiguous_destinations(self):
        path, sha = self.fixture()
        for change in (dict(title=''), dict(tracknumber='0'), dict(discnumber='2/3'), dict(artist='bad\0'),
                       dict(musicbrainz_trackid='missing'), dict(musicbrainz_albumid=TARGET['musicbrainz_trackid']),
                       dict(path='untrusted')):
            self.assertRaises(au.Review, copier.prepare, path, sha, dict(TARGET, **change))
        self.assertEqual(au.sha256_file(path), sha)

    def test_failure_retains_original(self):
        path, sha = self.fixture()
        proof = dict(pcm='a', channels=1, rate=44100, bits=32, samples=44100)
        with patch.object(au, 'verify_copy', side_effect=[proof, dict(proof, pcm='b')]):
            self.assertRaisesRegex(au.Review, 'Tonspur', copier.prepare, path, sha, TARGET)
        self.assertEqual(au.sha256_file(path), sha)
        self.assertEqual(list(self.folder.iterdir()), [path])

    def test_edited_source_is_not_replaced(self):
        path, sha = self.fixture()
        proof = dict(pcm='a', channels=1, rate=44100, bits=32, samples=44100)

        def changed(file):
            if file != path:
                path.write_bytes(b'changed')
            return proof

        with patch.object(au, 'verify_copy', side_effect=changed):
            self.assertRaises(au.Review, copier.prepare, path, sha, TARGET)
        self.assertEqual(path.read_bytes(), b'changed')
        self.assertEqual(list(self.folder.iterdir()), [path])


if __name__ == '__main__':
    unittest.main()
