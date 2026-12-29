"""Private temporary files and locally synthesized codec fixtures only."""
import hashlib
import importlib.util
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import music22
import music_audio
import music_orphan_apply40 as app
import music_repair43 as repair
from music_orphans40 import metadata
from music_recovery import begin_work, remember

CODECS = bool(shutil.which('ffmpeg') and importlib.util.find_spec('mutagen'))


class Fixture(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = self.home/'source'
        self.folder = self.root/'Album'
        self.folder.mkdir(parents=True)
        self.stage = self.home/'work'
        self.work = self.stage/('a'*32)
        self.work.mkdir(parents=True)
        self.enterContext(patch.object(music22, 'STAGE', self.stage))
        self.enterContext(patch.object(music22, 'DOWNLOADS', self.root))
        self.cfg = {'enabled': True, 'gate_confirmed': True, 'formats': ['mp3','flac'], 'tolerance_ms': 2000, 'tags': True}
        self.job = {'work': self.work.name, 'row': {'albumId': 2, 'artistId': 3}, 'config': music_audio.digest(self.cfg)}
        begin_work(self.job, self.work)
        self.path = self.work/'0000.flac'

    def file(self, data):
        self.path.write_bytes(data)
        self.sha = hashlib.sha256(data).hexdigest()
        remember(self.job, self.path, self.sha)

    def attempt(self):
        return repair.repair_copy(self.path, self.sha, self.job)


class Safety(Fixture):
    def test_refuse_hardlink_and_changed_content(self):
        self.file(b'not audio')
        link = self.root / 'linked'
        os.link(self.path, link)
        with self.assertRaises(music_audio.Review):
            self.attempt()
        self.assertEqual(link.read_bytes(), b'not audio')
        link.unlink()
        self.path.write_bytes(b'changed')
        with self.assertRaises(music_audio.Review):
            self.attempt()

    def test_refuse_source_even_when_hash_matches(self):
        self.path = self.folder/'0000.flac'
        self.file(b'source')
        with self.assertRaises(music_audio.Review):
            self.attempt()

    def test_refuse_exchanged_directory(self):
        self.file(b'data')
        self.work.rename(self.home/'before')
        self.work.mkdir()
        self.file(b'data')
        with self.assertRaises(music_audio.Review):
            self.attempt()

    def test_refuse_symlink(self):
        self.file(b'data')
        self.path.rename(self.root/'protected')
        self.path.symlink_to(self.root/'protected')
        with self.assertRaises(music_audio.Review):
            self.attempt()

    def test_refuse_in_flight_or_sent(self):
        self.file(b'data')
        for field in ('body', 'sent_at', 'command'):
            self.job[field] = 123
            with self.assertRaises(music_audio.Review):
                self.attempt()
            self.job.pop(field)

    def test_unknown_stays_intact(self):
        data = b'Other bytes'
        self.file(data)
        self.assertEqual(self.attempt(), {})
        self.assertEqual(self.path.read_bytes(), data)

    def test_ape_match_requires_exactly_one_redundant_field(self):
        attr = b'APETAGEX' + (2000).to_bytes(4, 'little') + (50).to_bytes(4,'little') + (1).to_bytes(4,'little')
        span = (attr + b'\0\0\0\xa0' + bytes(8) + b'\x04' + bytes(7) + b'Track\x001/11'
                + attr + b'\0\0\0\x80' + bytes(8))
        self.assertEqual(repair._redundant_tag(span, {'tracknumber':'1/11'}), ('duplicate_track_frames', len(span)))
        self.assertEqual(repair._redundant_tag(span, {'tracknumber':'2/11'}), ('', 0))
        self.assertEqual(repair._redundant_tag(span.replace(b'Track',b'Title'), {'tracknumber':'1/11'}), ('', 0))


@unittest.skipUnless(CODECS, 'ffmpeg and mutagen required')
class Codec(Fixture):
    def audio(self, ext='flac', rate=44100):
        self.src = self.folder/('sample.' + ext)
        self.path = self.work/('001.' + ext)
        opts = ['-sample_fmt', 's32' if rate == 96000 else 's16'] if ext == 'flac' else [
            '-id3v2_version', '3', '-write_id3v1', '1', '-write_xing', '0', '-b:a', '320k']
        subprocess.run(['ffmpeg','-v','error','-nostdin','-f','lavfi','-i',
                        f'sine=frequency=330:sample_rate={rate}:duration=4','-ac','2',
                        '-metadata','artist=Artist','-metadata','album=Album','-metadata','title=Title',
                        '-metadata','track=1/1', *opts, str(self.src)], check=True)
        self.orig = self.src.read_bytes()
        self.pcm = music_audio.verify_copy(self.src)['pcm']

    def inputs(self, modify=True):
        sig = music_audio.stamp(self.src.stat())
        tags, ms = metadata(self.folder, self.src.name, sig)
        target = {'artist': 'Artist', 'album': 'Album', 'title': 'Title', 'artistId': 3, 'albumId': 2, 'release': 5, 'track': 4,
                      'status': 'Official', 'disc': 1, 'number': '1', 'ms': ms, 'recording': '10000000-0000-0000-0000-000000000001',
                      'mbtrack': '20000000-0000-0000-0000-000000000002', 'mbrelease': '30000000-0000-0000-0000-000000000003'}
        track = {'id': 4,'mediumNumber': 1,'trackNumber': '1','foreignRecordingId': target['recording'],
                     'foreignTrackId': target['mbtrack']}
        rel = {'id': 5, 'status': 'Official', 'foreignReleaseId': target['mbrelease']}
        current = ({}, {'id':3}, {'id':2}, rel, {4:track})
        item = {'path': self.src.name, 'tags': tags, 'target': target, 'ms': ms, 'action': 'candidate'}
        doc = {'status': 'scanned', 'entries': {self.src.name:sig}, 'folder': 'Album', 'policy43': {'repairs':modify}}
        return SimpleNamespace(root=self.root), doc, item, self.path, self.job, self.cfg, current

    def test_ids_on_live_single_disc_only(self):
        self.audio()
        args = self.inputs()
        evidence = app.prepare_one(*args)
        self.assertEqual(evidence['pcm'], self.pcm)
        after = music_audio.verify_copy(self.path)
        self.assertEqual(after['pcm'], self.pcm)
        self.assertEqual(self.src.read_bytes(), self.orig)
        self.assertNotEqual(evidence['original'], evidence['copy'])
        for key, field in repair.IDS.items():
            self.assertFalse(evidence['old'][key])
            self.assertEqual(after['tags'][key], args[2]['target'][field])
            self.assertEqual(evidence['changes'][key], after['tags'][key])

    def test_no_invented_disc_when_multiple(self):
        self.audio()
        args = self.inputs()
        args[-1][-1][7] = {'mediumNumber': 2, 'trackNumber': '1'}
        self.assertFalse(app.prepare_one(*args)['changes'])
        self.assertEqual(self.path.read_bytes(), self.orig)

    def test_disabled_means_unmodified(self):
        self.audio()
        self.assertFalse(app.prepare_one(*self.inputs(False))['changes'])
        self.assertEqual(self.path.read_bytes(), self.orig)

    def test_nonempty_checksum_never_replaced(self):
        self.audio()
        changed = self.orig[:26] + b'x'*16 + self.orig[42:]
        self.file(changed)
        self.assertEqual(self.attempt(), {})
        self.assertEqual(self.path.read_bytes(), changed)
        with self.assertRaises(music_audio.Review):
            music_audio.verify_copy(self.path)

    def test_missing_flac_binary_holds(self):
        self.audio()
        changed = self.orig[:26] + bytes(16) + self.orig[42:]
        self.file(changed)
        with patch.object(shutil,'which',return_value=None), self.assertRaises(music_audio.Review):
            self.attempt()
        self.assertEqual(self.path.read_bytes(), changed)

    def test_independent_decoder_failure_undo(self):
        self.audio()
        changed = self.orig[:26] + bytes(16) + self.orig[42:]
        self.file(changed)
        with patch.object(shutil,'which',return_value='no-such-flac-binary'), self.assertRaises(music_audio.Review):
            self.attempt()
        self.assertEqual(self.path.read_bytes(), changed)
        record = self.job['prep']['files'][self.path.name]
        self.assertEqual(record['stamp'],music_audio.stamp(self.path.stat()))
        self.assertEqual(record['hash'], self.sha)

    @unittest.skipUnless(shutil.which('flac'), 'independent flac CLI required')
    def test_96k_missing_md5_with_real_libflac(self):
        self.audio(rate=96000)
        data = self.orig[:26] + bytes(16) + self.orig[42:]
        self.src.write_bytes(data)
        evidence = app.prepare_one(*self.inputs())
        self.assertEqual(self.src.read_bytes(), data)
        self.assertEqual(evidence['pcm'], self.pcm)
        self.assertEqual(evidence['changes']['streaminfo_md5'], self.orig[26:42].hex())

    def _misordered(self):
        self.audio()
        from mutagen.flac import Picture
        picture = Picture()
        picture.type, picture.mime, picture.data = 3, 'image/jpeg', b'\xff\xd8\xff'+bytes(50)
        payload = picture.write()
        block = b'\x06'+len(payload).to_bytes(3,'big')+payload
        self.file(self.orig[:4]+block+self.orig[4:])
        return block

    @unittest.skipUnless(shutil.which('flac'), 'independent flac CLI required')
    def test_move_picture_without_reencoding(self):
        pic = self._misordered()
        self.assertEqual(self.attempt(), {'streaminfo_first':True})
        self.assertEqual(self.path.read_bytes(), self.orig[:42]+pic+self.orig[42:])
        self.assertEqual(music_audio.verify_copy(self.path)['pcm'], self.pcm)

    def test_move_picture_restores_bytes_on_decode_failure(self):
        self._misordered()
        before = self.path.read_bytes()
        with patch.object(shutil,'which',return_value='/test/flac'), patch.object(
            repair,'_run',side_effect=music_audio.Review('Defekt')
        ), self.assertRaises(music_audio.Review):
            self.attempt()
        self.assertEqual(self.path.read_bytes(),before)

    def test_move_picture_refuses_multiple_streaminfo(self):
        pic = self._misordered()
        data = self.orig[:4]+pic+self.orig[4:42]+self.orig[4:]
        self.file(data)
        with self.assertRaises(music_audio.Review):
            self.attempt()
        self.assertEqual(self.path.read_bytes(),data)

    def _wrong_padding(self):
        i = 4
        while self.orig[i] < 128:
            i += int.from_bytes(self.orig[i+1:i+4],'big') + 4
        self.assertEqual(self.orig[i],129)
        size = int.from_bytes(self.orig[i+1:i+4],'big')
        self.assertGreater(size, 579)
        return self.orig[:i+1] + (size-579).to_bytes(3,'big') + self.orig[i+4:]

    @unittest.skipUnless(shutil.which('flac'), 'independent flac CLI required')
    def test_only_three_padding_bytes_may_change(self):
        self.audio()
        self.file(self._wrong_padding())
        self.assertEqual(self.attempt(), {'padding_bytes':579})
        self.assertEqual(self.path.read_bytes(), self.orig)
        self.assertEqual(music_audio.verify_copy(self.path)['pcm'], self.pcm)

    def test_padding_does_not_skip_nonzero_bytes(self):
        self.audio()
        damaged = bytearray(self._wrong_padding())
        first = self.orig.find(b'\xff\xf8', 8000)
        self.assertGreater(first, 8000)
        damaged[first-3] = 2
        self.file(damaged)
        self.assertEqual(self.attempt(), {})
        self.assertEqual(self.path.read_bytes(), damaged)

    def _with_tail(self, data, title=b'Title'):
        extra = b'LYRICSBEGININD0000200EAL00005AlbumETT00005' + title
        extra += b'%06d' % len(extra) + b'LYRICS200'
        self.assertEqual(data[-128:-125], b'TAG')
        return data[:-128] + extra + data[-128:]

    def test_exact_lyrics_only_preserves_every_frame(self):
        self.audio('mp3')
        self.file(self._with_tail(self.orig))
        changes = self.attempt()
        self.assertGreater(changes['duplicate_title_frames'], 100)
        self.assertEqual(self.path.read_bytes(), self.orig)
        self.assertEqual(music_audio.verify_copy(self.path)['pcm'], self.pcm)

    def test_unrelated_tag_not_removed(self):
        self.audio('mp3')
        data = self._with_tail(self.orig, b'Other')
        self.file(data)
        self.assertEqual(self.attempt(), {})
        self.assertEqual(self.path.read_bytes(), data)

    def test_last_frame_short_never_trimmed(self):
        self.audio('mp3')
        data = self._with_tail(self.orig[:-129] + self.orig[-128:])
        self.file(data)
        with self.assertRaises(music_audio.Review):
            self.attempt()
        self.assertEqual(self.path.read_bytes(), data)

    def test_mp3_written_ids_keep_primary_version_audio_and_v1(self):
        self.audio('mp3')
        # A non-ASCII legacy comment has no equivalent in the new ID3v2 fields.
        self.orig = self.orig[:-31] + b'\xf6\xfc\xe4' + self.orig[-28:]
        self.src.write_bytes(self.orig)
        proof = app.prepare_one(*self.inputs())
        self.assertEqual(self.pcm, proof['pcm'])
        self.assertEqual(self.src.read_bytes(), self.orig)
        updated = self.path.read_bytes()
        self.assertEqual(updated[:4], self.orig[:4])
        self.assertEqual(updated[-128:], self.orig[-128:])
        self.assertEqual(self._mpeg(updated), self._mpeg(self.orig))

    @staticmethod
    def _mpeg(data):
        start = 10 + sum(x << i for x, i in zip(data[6:10], (21,14,7,0)))
        return data[start:-128]

    def test_id3_prefix_flac_preserved(self):
        from mutagen.id3 import ID3, TPE1

        self.audio()
        args = self.inputs()
        tag = ID3()
        tag.add(TPE1(encoding=3, text='Artist'))
        tag.save(self.src)
        prefix = self.src.read_bytes()[:-len(self.orig)]
        args[2]['recovered43'] = 'id3_flac'
        args[1]['entries'][self.src.name] = music_audio.stamp(self.src.stat())
        result = app.prepare_one(*args)
        self.assertIn('musicbrainz_trackid',result['changes'])
        self.assertEqual(result['pcm'], self.pcm)
        self.assertEqual(self.src.read_bytes(), prefix + self.orig)
        self.assertEqual(self.path.read_bytes()[:len(prefix)+4],prefix + b'fLaC')

    def test_conflicting_track_id_never_rewritten(self):
        import mutagen
        self.audio()
        song = mutagen.File(self.src,easy=True)
        song['musicbrainz_trackid'] = ['50000000-0000-0000-0000-000000000005']
        song.save()
        with self.assertRaises(music_audio.Review):
            app.prepare_one(*self.inputs())
        self.assertFalse(self.path.exists())

    def test_disabled_never_repair_in_background(self):
        self.audio()
        self.src.write_bytes(self.orig[:26] + bytes(16) + self.orig[42:])
        with patch.object(repair,'repair_copy') as mocked, self.assertRaises(music_audio.Review):
            app.prepare_one(*self.inputs(False))
        mocked.assert_not_called()
        self.assertEqual(self.src.read_bytes(),self.path.read_bytes())

    def test_duplicated_payload_before_id3v1(self):
        # Repeat self-contained silence after a short test tone. A single
        # duplicated non-frame span after the last frame must be removed exactly.
        self.audio('mp3')
        segment = self._mpeg(self.orig)
        silence = self.folder/'quiet.mp3'
        subprocess.run(['ffmpeg','-v','error','-nostdin','-f','lavfi','-i','anullsrc=r=44100:cl=stereo',
                        '-t','4','-ac','2','-metadata','artist=Artist','-id3v2_version','3',
                        '-write_id3v1','1','-write_xing','0','-b:a','320k',str(silence)],check=True)
        quiet = silence.read_bytes()
        self.assertEqual(quiet[-128:-125], b'TAG')
        prefix = self.orig[:6] + bytes([0,0,31,118]) + self.orig[10:len(self.orig)-128-len(segment)]
        prefix += bytes(4096-len(prefix))
        extra = next(segment[j:j+128] for j in range(1032,len(segment)-128)
                     if segment[j] != 255 and len(set(segment[j:j+128])) > 25
                     and segment.count(segment[j:j+128]) == 1)
        full = prefix + segment + self._mpeg(quiet)*94
        self.file(full + extra + self.orig[-128:])
        self.assertGreater(self.attempt()['duplicate_after_last_frame'],14000)
        self.assertEqual(self.path.read_bytes(),full + self.orig[-128:])

    def _live_queue(self):
        # The existing transport fixture exercises the ordinary SABnzbd > Lidarr path.
        from test_music22 import MusicTest, generate
        queue = MusicTest('test_trial_real_audio_to_destination_and_auto')
        self.addCleanup(queue.doCleanups)
        queue.setUp()
        queue.path.unlink()
        generate(queue.path)
        self.orig = queue.path.read_bytes()
        return queue

    def test_regular_import_does_not_cache_repaired_copy_as_original(self):
        queue = self._live_queue()
        data = self._wrong_padding()
        queue.path.write_bytes(data)
        os.utime(queue.path, (1000, 1000))
        # Also run this integration test on hosts lacking the independent CLI.
        # Only the external check is substituted, with byte-for-byte evidence
        # against the untouched generated reference. FFmpeg still runs normally.
        if not shutil.which('flac'):
            execute = repair._run
            which = shutil.which
            def check(cmd):
                if cmd[0] == 'exact-reference':
                    self.assertEqual(cmd[1:-1], ['--silent', '--test', '--warnings-as-errors'])
                    self.assertEqual(Path(cmd[-1]).read_bytes(), self.orig)
                    return b''
                return execute(cmd)
            self.enterContext(patch.object(shutil,'which',
                side_effect=lambda name: 'exact-reference' if name == 'flac' else which(name)))
            self.enterContext(patch.object(repair,'_run',side_effect=check))
        queue.trial()
        self.assertEqual(queue.call('status')['jobs'][0]['status'], 'sent')
        self.assertEqual(len(queue.service.bodies), 1)
        self.assertEqual(queue.path.read_bytes(), data)
        with music22.database(queue.ctx) as db:
            self.assertEqual(db.db.execute('SELECT COUNT(*) FROM proofs').fetchone()[0],0)
            job = next(db.jobs())
            evidence, = job['evidence']
            self.assertEqual(evidence['original'], hashlib.sha256(data).hexdigest())
            self.assertEqual(evidence['repairs43'], {'padding_bytes':579})
            path = queue.stage/job['work']/evidence['path']
            self.assertEqual(music_audio.verify_copy(path)['pcm'], evidence['pcm'])

    def test_regular_import_still_quarantines_proven_md5_mismatch(self):
        queue = self._live_queue()
        data = self.orig[:26] + b'x'*16 + self.orig[42:]
        queue.path.write_bytes(data)
        os.utime(queue.path, (1000, 1000))
        queue.trial()
        self.assertEqual(queue.call('status')['jobs'][0]['status'], 'quarantine')
        self.assertEqual(queue.service.bodies, [])
        self.assertEqual(queue.path.read_bytes(), data)
        with music22.database(queue.ctx) as db:
            job = next(db.jobs())
            self.assertEqual(job['defect']['hash'], hashlib.sha256(data).hexdigest())
            self.assertEqual((queue.stage/job['work']/job['defect']['copy']).read_bytes(), data)
