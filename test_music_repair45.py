"""Private, generated technical test signals and synthetic metadata only."""

import hashlib
import importlib.util
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

import music22
import music_audio
import music_repair43
import music_repair45 as repair
from music_recovery import begin_work, remember

CODECS = bool(shutil.which('ffmpeg') and importlib.util.find_spec('mutagen'))


def first(data):
    return 10 + sum(x << i for x, i in zip(data[6:10], (21, 14, 7, 0)))


def _lyrics(audio):
    return b'LYRICSBEGININD0000200CRC00008' + b'%08X' % zlib.crc32(audio) + b'000037LYRICS200'


def _cycle(n):
    word = bytes((0x12, 0xFF, 0x71, 0xE9, 0x37, 0x33, 0x08, 0x00))
    return (b'\x08\x83\x02\xa1\x00\x33\x46\x01' + word * (n // 8))[:n]


def sample(directory, mode='Info'):
    """Return a valid ID3v2.4 MP3 and its damaged twin, without retaining media."""
    if mode not in ('Info', 'Xing'):
        raise ValueError(mode)
    opts = ['-b:a', '96k'] if mode == 'Info' else ['-q:a', '8']
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        path = Path(tmp) / 'sample.mp3'
        subprocess.run(
            [
                'ffmpeg',
                '-v',
                'error',
                '-nostdin',
                '-f',
                'lavfi',
                '-i',
                'sine=frequency=330:sample_rate=44100:duration=132',
                '-ac',
                '2',
                '-metadata',
                'artist=Artist',
                '-metadata',
                'album_artist=Artist',
                '-metadata',
                'album=Album',
                '-metadata',
                'title=Title',
                '-metadata',
                'track=1/1',
                '-metadata',
                'disc=1/1',
                '-id3v2_version',
                '4',
                '-write_id3v1',
                '1',
                '-write_xing',
                '1',
                *opts,
                str(path),
            ],
            check=True,
            timeout=60,
        )
        data = path.read_bytes()
    start = first(data)
    if data[start + 36 : start + 40] != mode.encode() or data[-128:-125] != b'TAG':
        raise ValueError('Encoder did not produce the requested fixture')
    extra = _lyrics(data[start:-128]) if mode == 'Xing' else _cycle(1172)
    return data, data[:-128] + extra + data[-128:]


def _replace(data, pos, raw):
    return data[:pos] + raw + data[pos + len(raw) :]


@unittest.skipUnless(CODECS, 'FFmpeg and Mutagen required')
class TailTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as home:
            cls.info, cls.cyclic = sample(home)
            cls.xing, cls.lyrics = sample(home, 'Xing')

    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.source = self.home / 'source'
        self.source.mkdir()
        self.work = self.home / 'stage' / ('a' * 32)
        self.work.mkdir(parents=True)
        self.enterContext(patch.object(music22, 'DOWNLOADS', self.source))
        self.enterContext(patch.object(music22, 'STAGE', self.work.parent))
        self.job = {'work': self.work.name}
        begin_work(self.job, self.work)
        self.path = self.work / '001.mp3'

    def install(self, data):
        self.path.write_bytes(data)
        self.sha = hashlib.sha256(data).hexdigest()
        remember(self.job, self.path, self.sha)

    def rejected(self, data):
        actual, proof = repair.clean_bytes(data)
        self.assertIs(actual, data)
        self.assertEqual(proof, {})

    def test_xing_crc_and_info_with_crc(self):
        for clean in (self.xing, self.info):
            audio = clean[first(clean) : -128]
            extra = _lyrics(audio)
            actual, proof = repair.clean_bytes(clean[:-128] + extra + clean[-128:])
            self.assertEqual(actual, clean)
            fact = proof['mp3_tail45']
            self.assertEqual(fact['kind'], 'lyrics3_crc')
            self.assertEqual(fact['removed'], 52)
            self.assertEqual(fact['bytes'], len(audio))
            self.assertEqual(fact['audio_sha256'], hashlib.sha256(audio).hexdigest())
            self.assertEqual(fact['tail_sha256'], hashlib.sha256(extra).hexdigest())
            self.assertGreater(fact['frames'], 5000)
            self.rejected(actual)

    def test_info_cycles_include_ff_without_sync(self):
        for n in (1088, 1172, 1422):
            data = self.info[:-128] + _cycle(n) + self.info[-128:]
            actual, proof = repair.clean_bytes(data)
            self.assertEqual(actual, self.info)
            self.assertEqual(proof['mp3_tail45']['removed'], n)
            self.assertEqual(proof['mp3_tail45']['kind'], 'info_cycle8')

    def test_unrelated_or_truncated_data_is_not_filler(self):
        for blob in (
            b'',
            self.info,
            self.xing,
            self.cyclic[:-1],
            self.lyrics[1:],
            self.lyrics[:-128],
            self.cyclic[:-132] + self.cyclic[-128:],
            self.lyrics[:-182] + self.lyrics[-180:],
            _replace(self.cyclic, 3, b'\x03'),
            _replace(self.lyrics, 5, b'\x10'),
            _replace(self.cyclic, 6, b'\x80'),
            _replace(self.lyrics, -128 + len(self.lyrics), b'BAD'),
        ):
            self.rejected(blob)

    def test_refuse_real_metadata_and_wrong_crc(self):
        audio = self.xing[first(self.xing) : -128]
        for extra in (
            _lyrics(audio).replace(b'IND0000200', b'IND0000201'),
            _lyrics(audio[1:]),
            _lyrics(audio[:-1]),
            _lyrics(audio).replace(b'CRC', b'ETT'),
            _lyrics(audio).replace(b'000037', b'000036'),
            _lyrics(audio) + b' ',
            _lyrics(audio) + b'APETAGEX',
            _cycle(1088),
        ):
            self.rejected(self.xing[:-128] + extra + self.xing[-128:])
        # An arbitrary data byte in the middle cannot change, even if the
        # claimed frame count and total number of MPEG bytes are still right.
        marker = first(self.lyrics) + 248
        self.rejected(_replace(self.lyrics, marker, bytes([self.lyrics[marker] ^ 1])))

    def test_cycle_is_exact_and_forbids_sync_or_metadata(self):
        for extra in (
            _cycle(1089),
            _cycle(1087),
            _cycle(1423),
            _cycle(1088)[:-1] + b'X',
            _replace(_cycle(1422), 234, b'D'),
            _replace(_cycle(1088), 2, b'\xff\xe0'),
            _replace(_cycle(1088), 0, b'APETAGEX'),
            _replace(_cycle(1172), 2, b'ID3'),
            b'12345678' + b'abcdefgh' * 135,
            bytes(1088),
        ):
            self.rejected(self.info[:-128] + extra + self.info[-128:])

    def test_incomplete_or_contradictory_frame_index(self):
        start = first(self.info)
        _, count, length = struct.unpack_from('>3I', self.info, start + 40)
        for offset, raw in (
            (36, b'Xing'),
            (36, b'info'),
            (40, struct.pack('>I', 3)),
            (44, struct.pack('>I', count + 1)),
            (44, struct.pack('>I', count - 1)),
            (48, struct.pack('>I', length - 1)),
            (48, struct.pack('>I', length + 1)),
        ):
            self.rejected(_replace(self.cyclic, start + offset, raw))

    def test_forged_lengths_cannot_cover_cut_frame(self):
        start = first(self.info)
        truncated = self.info[:-129]
        adjusted = _replace(truncated, start + 48, struct.pack('>I', len(truncated) - start))
        self.rejected(adjusted + _lyrics(adjusted[start:]) + self.info[-128:])

    def test_wrong_counter_with_recomputed_crc(self):
        start = first(self.xing)
        target = _replace(self.xing, start + 44, struct.pack('>I', 5000))
        self.rejected(target[:-128] + _lyrics(target[start:-128]) + target[-128:])

    def test_unknown_header_or_frame(self):
        start = first(self.info)
        width = repair._frame(self.info[start : start + 4])[0]
        for pos, raw in ((10, b'\x00'), (14, b'\x7f'), (19, b'\x04'), (start + width, b'\x00')):
            self.rejected(_replace(self.cyclic, pos, raw))

    def test_oversized_input_and_tags(self):
        with patch.object(repair, 'MAX_BYTES', len(self.lyrics) - 1):
            self.rejected(self.lyrics)
        with patch.object(repair, 'MAX_TAG', 10):
            self.rejected(self.cyclic)

    def test_trusted_stage_preserves_id3v1_and_mpeg_region(self):
        self.install(self.cyclic)
        expected, _ = repair.clean_bytes(self.cyclic)
        fixes = music_repair43.repair_copy(self.path, self.sha, self.job)
        self.assertEqual(self.path.read_bytes(), expected)
        self.assertEqual(fixes['mp3_tail45']['kind'], 'info_cycle8')
        self.assertEqual(
            self.job['prep']['files'][self.path.name]['hash'], hashlib.sha256(expected).hexdigest()
        )

    def test_archive_operator_checks_both_decoders(self):
        clean, changes = repair.clean_bytes(self.lyrics)
        self.path.write_bytes(clean)
        with patch.object(music_repair43, '_run', wraps=music_repair43._run) as run:
            proof = repair.verify_repaired(self.path, changes)
        self.assertEqual(proof['samples'], 132 * 44100)
        self.assertEqual(
            [x.args[0][x.args[0].index('-c:a') + 1] for x in run.call_args_list], ['mp3float', 'mp3']
        )
        self.assertEqual(self.path.read_bytes(), self.xing)

    def test_decoder_failure_rolls_back_even_after_first_pass(self):
        self.install(self.lyrics)
        with (
            patch.object(music_repair43, '_run', side_effect=[b'', music_audio.Review('stop')]),
            self.assertRaises(music_audio.Review),
        ):
            music_repair43.repair_copy(self.path, self.sha, self.job)
        self.assertEqual(self.path.read_bytes(), self.lyrics)
        self.assertEqual(self.job['prep']['files'][self.path.name]['hash'], self.sha)

    def test_no_decision_without_evidence(self):
        self.path.write_bytes(self.info)
        with self.assertRaises(music_audio.Review):
            repair.verify_repaired(self.path, {})
        with patch.object(repair, 'verify_copy') as decoder:
            for field in ('audio_sha256', 'id3v1_sha256', 'id3v2_sha256', 'frames', 'rate', 'bytes'):
                _, changes = repair.clean_bytes(self.cyclic)
                changes['mp3_tail45'][field] = 'tampered'
                with self.assertRaises(music_audio.Review):
                    repair.verify_repaired(self.path, changes)
            decoder.assert_not_called()

    def test_separate_tag_editor_cannot_replace_audio_or_v1(self):
        clean, changes = repair.clean_bytes(self.cyclic)
        new = clean.replace(b'Artist', b'Others', 1)
        self.path.write_bytes(new)
        with self.assertRaises(music_audio.Review):
            repair.verify_repaired(self.path, changes)
        self.assertEqual(
            repair.verify_repaired(self.path, changes, retagged=True)['tags']['artist'], 'Others'
        )
        for where in (len(new) - 1, first(new) + 243):
            self.path.write_bytes(_replace(new, where, bytes([new[where] ^ 1])))
            with self.assertRaises(music_audio.Review):
                repair.verify_repaired(self.path, changes, retagged=True)

    def test_no_repair_of_download_even_if_same_inode(self):
        self.install(self.cyclic)
        other = self.source / 'Source.mp3'
        os.link(self.path, other)
        with self.assertRaises(music_audio.Review):
            music_repair43.repair_copy(self.path, self.sha, self.job)
        self.assertEqual(other.read_bytes(), self.cyclic)

    def test_detached_archive_to_standard_import(self):
        from test_music_repair43 import Codec

        case = Codec('test_disabled_means_unmodified')
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.src = case.folder / 'Title.mp3'
        case.path = case.work / '001.mp3'
        case.src.write_bytes(self.lyrics)
        args = case.inputs()
        from music_orphan_apply40 import prepare_one

        result = prepare_one(*args)
        self.assertEqual(result['changes']['mp3_tail45']['kind'], 'lyrics3_crc')
        self.assertEqual(case.src.read_bytes(), self.lyrics)
        self.assertEqual(
            case.path.read_bytes()[first(case.path.read_bytes()) :], self.xing[first(self.xing) :]
        )

    def test_regular_sab_lidarr_job_does_not_cache_repaired_mp3_as_original(self):
        import mutagen

        from test_music22 import MusicTest

        queue = MusicTest('test_trial_real_audio_to_destination_and_auto')
        self.addCleanup(queue.doCleanups)
        queue.setUp()
        queue.path.unlink()
        queue.path = queue.path.with_suffix('.mp3')
        queue.service.path = queue.path
        queue.service.track.update(title='Title', duration=132000)
        queue.path.write_bytes(self.info)
        audio = mutagen.File(queue.path, easy=True)
        for key, val in (
            ('musicbrainz_albumid', 'm-release'),
            ('musicbrainz_trackid', 'm-recording'),
            ('musicbrainz_releasetrackid', 'm-track'),
        ):
            audio[key] = [val]
        audio.save(v2_version=4)
        clean = queue.path.read_bytes()
        damaged = clean[:-128] + _cycle(1172) + clean[-128:]
        queue.path.write_bytes(damaged)
        os.utime(queue.path, (1000, 1000))

        def request(*args, **kwargs):
            result = queue.service.request(*args, **kwargs)
            if args[0].endswith('/manualimport'):
                result[0]['path'] = queue.service.row['outputPath'] + '/First.mp3'
                result[0]['quality'] = {'quality': {'id': 1, 'name': 'MP3-96'}}
            return result

        with patch('music_lidarr.request', side_effect=request):
            queue.trial()
        self.assertEqual(queue.call('status')['jobs'][0]['status'], 'sent')
        self.assertEqual(queue.path.read_bytes(), damaged)
        with music22.database(queue.ctx) as db:
            self.assertFalse(db.db.execute('SELECT COUNT(*) FROM proofs').fetchone()[0])
            job = next(db.jobs())
            self.assertEqual(job['evidence'][0]['repairs43']['mp3_tail45']['kind'], 'info_cycle8')
