"""Synthetic PCM and in-memory ID3 fixtures, no media library access."""

import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import struct
import tempfile
import unittest
from unittest.mock import patch
import wave

from mutagen.id3 import ID3, TIT2, TPE1, TXXX, UFID

import music22
import music_audio as au
import music_copy52 as copier
import music_pool44 as pool
import music_wave53 as legacy

REC = '12345678-1000-2000-3000-000000000001'
OTHER = '12345678-1000-2000-3000-000000000002'
TARGET = dict(title='Ausgabe A', artist='Künstler', album='Beispiel', albumartist='Gruppe',
              tracknumber='5', discnumber='1', musicbrainz_trackid=REC,
              musicbrainz_albumid='12345678-1000-2000-3000-000000000003',
              musicbrainz_releasetrackid='12345678-1000-2000-3000-000000000004')


def id3(rec=REC, title='Testtitel', *, extra=None, v=4):
    data = io.BytesIO()
    tag = ID3()
    tag.add(TPE1(encoding=3, text=['Künstler']))
    tag.add(TIT2(encoding=3, text=[title]))
    if rec:
        tag.add(UFID(owner='http://musicbrainz.org', data=rec.encode()))
    if extra:
        tag.add(TXXX(encoding=3, desc='MusicBrainz Track Id', text=[extra]))
    tag.save(data, v2_version=v, padding=lambda _: 0)
    return data.getvalue()


def riff(k, raw):
    return struct.pack('<4sI', k, len(raw)) + raw


def trailer(*, initial=None, extra=None, final=REC, pad=False):
    first = id3(initial, title='Alter Titel', v=3)
    if not len(first) % 2:
        first += b'\0'
    return (riff(b'ID32', first) + (b'\0' if pad else b'') +
            riff(b'id3 ', b'TAG' + b' ' * 125) + riff(b'dest', b'ABC') +
            riff(b'id3 ', id3(final, extra=extra)) + riff(b'LIST', b'INFO'))


def raw_wav(tail):
    data = io.BytesIO()
    with wave.open(data, 'wb') as sound:
        sound.setparams((2, 2, 44100, 44100, 'NONE', 'uncompressed'))
        sound.writeframes(bytes(range(4)) * 44100)
    return riff(b'RIFF', data.getvalue()[8:] + tail)


def pcm(path):
    with wave.open(str(path), 'rb') as f:
        samples = f.getnframes()
        data = f.readframes(samples)
        return dict(samples=samples, rate=f.getframerate(), channels=f.getnchannels(),
                    bits=f.getsampwidth() * 8, pcm=hashlib.sha256(data).hexdigest(),
                    codec='pcm_s16le', unchanged=au.sha256_file(path))


class LegacyWav(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.temp = Path(tmp.name).resolve()
        self.stage = self.temp / 'stage'
        self.piece = self.stage / 'job' / 'track.wav'
        self.piece.parent.mkdir(parents=True)
        self.source = self.temp / 'archive' / 'original.wav'
        self.source.parent.mkdir()
        mount = patch.object(music22, 'STAGE', self.stage)
        mount.start()
        self.addCleanup(mount.stop)
        self.source.write_bytes(raw_wav(trailer()))
        shutil.copyfile(self.source, self.piece)
        self.sha = au.sha256_file(self.source)

    def test_inventory_recovers_hidden_ids_and_invalidates_only_old_wave_cache(self):
        before = au.stamp(self.source.stat())
        report = self.temp / 'out'
        first = pool.scan(self.source.parent, report, sha256=True)
        row = json.loads(report.read_bytes())
        self.assertTrue(row['legacy_wave53'])
        self.assertEqual(row['tags']['musicbrainz_trackid'], REC)
        self.assertEqual(row['tags']['title'], 'Testtitel')
        self.assertEqual(row['sha256'], self.sha)
        self.assertEqual(row['ms'], 1000)
        self.assertEqual(before, au.stamp(self.source.stat()))
        self.assertTrue(first['complete'])
        self.assertEqual(pool.scan(self.source.parent, report)['counts']['cached'], 1)
        db = sqlite3.connect(str(report) + '.cache.sqlite')
        try:
            db.execute('update files set signature=?', (pool.digest([1, before]),))
            db.commit()
        finally:
            db.close()
        self.assertEqual(pool.scan(self.source.parent, report)['counts']['examined'], 1)

    def test_read_only_probe_and_padding(self):
        for padded in (True, False):
            with self.subTest(padded=padded):
                tail = trailer(pad=padded)
                raw = raw_wav(tail)
                stream = io.BytesIO(raw)
                stream.seek(20)
                result = legacy.probe(stream)
                self.assertEqual(result.recording, REC)
                self.assertEqual(result.original, tail)
                self.assertEqual(stream.tell(), 20)
                self.assertEqual(stream.getvalue(), raw)

    def test_repair_unchanged_id_retains_the_original_trailer(self):
        with patch.object(au, 'verify_copy', side_effect=pcm):
            before, after = copier.repair_wave(self.piece, self.sha, REC)
            self.assertEqual(before['pcm'], after['pcm'])
            self.assertEqual(after, pcm(self.piece))
            self.assertIn(riff(b'JUNK', trailer()), self.piece.read_bytes())
            with self.piece.open('rb') as stream:
                self.assertIsNone(legacy.probe(stream))
                data = pool._metadata(stream, '.wav')
                self.assertEqual(data['tags']['title'], 'Testtitel')
                self.assertEqual(data['tags']['musicbrainz_trackid'], REC)
            self.assertIsNone(copier.repair_wave(self.piece, after['unchanged'], REC))
            self.assertEqual(after, pcm(self.piece))
            self.assertEqual(au.sha256_file(self.source), self.sha)

    def test_archive_retag_and_audio_are_verified(self):
        with patch.object(au, 'verify_copy', side_effect=pcm):
            before, after = copier.prepare(self.piece, self.sha, TARGET)
            self.assertEqual(before['pcm'], after['pcm'])
        self.assertIn(riff(b'JUNK', trailer()), self.piece.read_bytes())
        with self.piece.open('rb') as stream:
            self.assertEqual(pool._metadata(stream, '.wav')['tags'], TARGET)
        self.assertEqual(au.sha256_file(self.source), self.sha)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'ffmpeg & ffprobe')
    def test_real_decode_both_paths(self):
        for writer, value in ((copier.prepare, TARGET), (copier.repair_wave, REC)):
            with self.subTest(writer=writer.__name__):
                shutil.copyfile(self.source, self.piece)
                before, after = writer(self.piece, self.sha, value)
                self.assertEqual(before['pcm'], after['pcm'])
                self.assertEqual(after['samples'], 44100)
                self.assertEqual(au.sha256_file(self.source), self.sha)

    def test_conflicting_recordings_malformed_layout_or_missing_ids_are_held(self):
        for idx, tail in enumerate((
            trailer(initial=OTHER), trailer(extra=OTHER), trailer(final=None),
            trailer(final='invalid'), trailer()[:-1], trailer() + riff(b'data', bytes(12)),
            trailer() + riff(b'LIST', b'adtl'), trailer() + riff(b'ID32', id3()),
            trailer() + riff(b'id3 ', id3(OTHER)), trailer() + riff(b'id3 ', b'ID3'),
            trailer() + riff(b'dest', b'bad'), trailer() + bytes(legacy._MAX_TAIL),
        )):
            with self.subTest(case=idx):
                raw = raw_wav(tail)
                reader = io.BytesIO(raw)
                self.assertRaises(au.Review, legacy.probe, reader)
                self.assertEqual(reader.tell(), 0)
                self.piece.write_bytes(raw)
                self.assertRaises(au.Review, copier.prepare, self.piece, au.sha256_file(self.piece), TARGET)
                self.assertEqual(self.piece.read_bytes(), raw)

    def test_wrong_id_source_hash_and_paths_cannot_trigger_repair(self):
        self.assertRaises(au.Review, copier.repair_wave, self.piece, self.sha, OTHER)
        self.assertRaises(au.Review, copier.repair_wave, self.piece, '0' * 64, REC)
        self.assertRaises(au.Review, copier.repair_wave, self.source, self.sha, REC)
        self.assertRaises(au.Review, copier.prepare, self.piece, self.sha,
                          dict(TARGET, musicbrainz_trackid=OTHER), verified_previous=REC)
        alias = self.stage / 'alias.wav'
        alias.symlink_to(self.piece)
        self.assertRaises(au.Review, copier.repair_wave, alias, self.sha, REC)
        os.link(self.piece, self.stage / 'link.wav')
        self.assertRaises(au.Review, copier.repair_wave, self.piece, self.sha, REC)
        self.assertEqual(au.sha256_file(self.piece), self.sha)

    def test_only_the_last_regular_id3_can_supply_the_recording(self):
        for tail in (trailer(initial=REC, final=None), trailer() + riff(b'id3 ', id3(None))):
            self.assertRaises(au.Review, legacy.probe, io.BytesIO(raw_wav(tail)))

    def test_atomic_failure_and_corruption(self):
        before = pcm(self.piece)
        with patch.object(au, 'verify_copy', side_effect=[before, dict(before, pcm='changed')]):
            self.assertRaisesRegex(au.Review, 'Tonspur', copier.repair_wave, self.piece, self.sha, REC)
        normal = legacy._normalize_temp

        def damaged(handle, proof):
            normal(handle, proof)
            handle.seek(44)
            handle.write(b'X')

        with patch.object(legacy, '_normalize_temp', side_effect=damaged), patch.object(au, 'verify_copy', side_effect=pcm):
            self.assertRaisesRegex(au.Review, 'WAV-Tondaten', copier.repair_wave, self.piece, self.sha, REC)
        self.assertEqual(au.sha256_file(self.piece), self.sha)
        self.assertEqual(list(self.piece.parent.iterdir()), [self.piece])

    def test_ordinary_wave_and_embedded_magic_are_untouched(self):
        raw = bytearray(raw_wav(b''))
        raw[44:48] = b'ID32'
        self.piece.write_bytes(raw)
        with patch.object(au, 'verify_copy', side_effect=AssertionError):
            self.assertIsNone(copier.repair_wave(self.piece, au.sha256_file(self.piece), REC))
        self.assertEqual(self.piece.read_bytes(), raw)
