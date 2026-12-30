"""Read-only MP3 bitrate regressions. Fixtures contain no user media."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from music_audio import Review, verify_copy
from music_bitrate54 import measure, quality_name
from music_import52 import _quality


def tag(size):
    return (b'ID3\x04\x00\x00' + bytes(((size - 10) >> n) & 127 for n in (21, 14, 7, 0))
            + bytes(size - 10))


def frame(kbps=128, pad=0, version=3, freq=0, mono=False):
    rates = ((0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
             if version == 3 else (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160))
    slot = rates.index(kbps)
    rate = (44100, 48000, 32000)[freq] // {3: 1, 2: 2, 0: 4}[version]
    width = (144000 if version == 3 else 72000) * kbps // rate + pad
    header = (0xffe00000 | version << 19 | 0x30000 | slot << 12 | freq << 10
              | pad << 9 | (0xc0 if mono else 0))
    return header.to_bytes(4, 'big') + bytes(width - 4)


def index(marker=b'Xing', kbps=32):
    data = bytearray(frame(kbps))
    data[36:48] = marker + (1).to_bytes(4, 'big') + (9934).to_bytes(4, 'big')
    return bytes(data)


class FrameMeasurement(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'test.mp3'

    def test_double_id3_then_32k_xing_before_128k_audio(self):
        data = (tag(98200) + tag(157) + index() + frame(128, 1) * 9528 + frame() * 406
                + b'TAG' + bytes(125))
        self.path.write_bytes(data)
        with self.path.open('rb') as stream:
            stream.seek(4123)
            result = measure(stream)
            self.assertEqual(stream.tell(), 4123)
        self.assertEqual((result.rate, result.frames, result.kbps), (44100, 9934, 128))
        self.assertEqual((result.samples, result.audio_bytes), (11443968, 4152006))
        self.assertFalse(result.variable)
        definition = dict(quality=dict(id=22, name='MP3-128'))
        self.assertEqual(_quality(self.path, [definition])['quality'], definition['quality'])
        for invalid in ([], [definition] * 2):
            with self.assertRaises(Review):
                _quality(self.path, invalid)
        self.assertEqual(data, self.path.read_bytes())

    def test_low_rate_stays_blocked_despite_tags_and_large_index(self):
        for body, rate, kbps in [(frame(40, version=2, freq=1) * 9323, 24000, 40),
                                 (index(b'Info', 320) + frame(32) * 5, 44100, 32),
                                 (frame(128, version=2) * 5, 22050, 128)]:
            self.path.write_bytes(tag(100000) + body)
            result = measure(self.path)
            self.assertEqual((result.rate, result.kbps), (rate, kbps))
            with self.assertRaises(Review):
                quality_name(self.path)

    def test_variable_bit_rates_and_minimum(self):
        for body, name in [(frame(96, mono=True), 'MP3-96'),
                           (frame(160) + frame(224), 'MP3-VBR-V2'),
                           (frame(192) + frame(320), 'MP3-VBR-V0')]:
            self.path.write_bytes(body * 8)
            self.assertEqual(quality_name(self.path), name)
        self.path.write_bytes(frame(96) * 11 + frame(80))
        with self.assertRaises(Review):
            quality_name(self.path)

    def test_refuse_damaged_or_ambiguous_frames(self):
        good = frame() * 3
        for damaged in [frame() * 2, b'x' + good, good + b'x', good + frame()[:-1],
                        good + b'x' + good, good + frame(freq=1), good + frame(mono=True),
                        tag(12) * 5 + good, b'ID3\x04\0\0\x80\0\0\0' + good,
                        b'ID3\x04\0\x10\0\0\0\0' + good, index(), index() + index() + good,
                        b'\xff\xfb\x00\0' + good]:
            self.path.write_bytes(damaged)
            with self.assertRaises(Review):
                measure(self.path)

    def test_symlink_and_inflight_change_refused(self):
        self.path.write_bytes(frame() * 3)
        link = self.path.with_name('link.mp3')
        link.symlink_to(self.path)
        with self.assertRaises(Review):
            measure(link)
        original = os.pread

        def changed(fd, size, offset):
            if size > 1000:
                with self.path.open('ab') as stream:
                    stream.write(b'x')
            return original(fd, size, offset)

        with patch('music_bitrate54.os.pread', changed), self.assertRaises(Review):
            measure(self.path)

    @unittest.skipUnless(shutil.which('ffmpeg'), 'ffmpeg missing')
    def test_seek_frame_bitrate_does_not_override_real_packets(self):
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'anullsrc=r=44100:cl=stereo',
                        '-t', '5', '-c:a', 'libmp3lame', '-b:a', '128k', '-write_xing', '0',
                        '-id3v2_version', '0', str(self.path)], timeout=20, check=True)
        measured = measure(self.path)
        pcm = verify_copy(self.path)
        seek = bytearray(index())
        seek[44:48] = measured.frames.to_bytes(4, 'big')
        self.path.write_bytes(tag(98200) + tag(157) + seek + self.path.read_bytes() + b'TAG' + bytes(125))
        self.assertEqual(measure(self.path), measured)
        self.assertEqual(quality_name(self.path), 'MP3-128')
        self.assertEqual(verify_copy(self.path)['pcm'], pcm['pcm'])

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'ffmpeg missing')
    def test_generated_silent_mp3_matches_demuxed_packet_sizes(self):
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'anullsrc=r=44100:cl=stereo',
                        '-t', '3', '-c:a', 'libmp3lame', '-b:a', '128k', str(self.path)],
                       timeout=20, check=True)
        probe = subprocess.check_output(
            ['ffprobe', '-v', 'error', '-protocol_whitelist', 'file', '-f', 'mp3', '-select_streams',
             'a:0', '-show_entries', 'packet=size', '-of', 'json', str(self.path)], timeout=20)
        packets = json.loads(probe)['packets']
        result = measure(self.path)
        self.assertEqual(result.kbps, 128)
        self.assertEqual(len(packets), result.frames)
        self.assertEqual(sum(int(p['size']) for p in packets), result.audio_bytes)


if __name__ == '__main__':
    unittest.main()
