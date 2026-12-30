"""Synthetic legacy WAVs through the ordinary download, batch and upload paths."""

import io
import os
import shutil
import unittest
from unittest.mock import patch

from mutagen.id3 import ID3, TALB, TIT2, TPE1, TPOS, TRCK, TXXX, UFID

import music22
import music_audio as au
import music_evidence22
import music_metadata
import music_orphan_apply40
import music_orphans40
import music_repair43
import music_watch45
import test_music22 as direct
import test_music_repair43 as batch
from test_music_wave53 import raw_wav, trailer, riff, OTHER, pcm

REC = '10000000-0000-0000-0000-000000000001'
TRACK = '20000000-0000-0000-0000-000000000002'
ALBUM = '30000000-0000-0000-0000-000000000003'
CODECS = shutil.which('ffmpeg') and shutil.which('ffprobe')


def music(title='Title'):
    block = io.BytesIO()
    tags = ID3()
    for frame, value in ((TIT2, title), (TPE1, 'Artist'), (TALB, 'Album'), (TRCK, '1'), (TPOS, '1')):
        tags.add(frame(encoding=3, text=[value]))
    tags.add(UFID(owner='http://musicbrainz.org', data=REC.encode()))
    for name, value in (('Album', ALBUM), ('Release Track', TRACK)):
        tags.add(TXXX(encoding=3, desc='MusicBrainz ' + name + ' Id', text=[value]))
    tags.save(block, padding=lambda _: 0)
    return raw_wav(trailer(final=REC) + riff(b'id3 ', block.getvalue()))


class Copies(batch.Fixture):
    def setUp(self):
        super().setUp()
        self.cfg['formats'].append('wav')
        self.job.update(config=au.digest(self.cfg), evidence=[])
        self.src = self.folder / 'sample.WAV'
        self.src.write_bytes(music())
        self.path = self.work / '0001.wav'

    def test_inventory_evidence_and_native_tags_agree_without_writing(self):
        old = au.stamp(self.src.stat())
        data = music_orphans40.metadata(self.folder, self.src.name, old)
        with self.src.open('rb') as src:
            evidence = music_evidence22.metadata(src, include_ids=True, wave=True)
        self.assertEqual(data[0]['title'], 'Title')
        self.assertEqual(data[0]['musicbrainz_trackid'], REC)
        self.assertEqual(evidence['musicbrainz_trackid'], REC)
        self.assertEqual(evidence['title'], 'Title')
        self.assertEqual(data[1], 1000)
        self.assertEqual(au.stamp(self.src.stat()), old)

    def test_live_id_or_permission_mismatch_never_replaces(self):
        self.file(music())
        for ident in (None, OTHER):
            with self.assertRaises(au.Review):
                music_repair43.repair_copy(self.path, self.sha, self.job, expected_recording=ident)
        with self.assertRaises(au.Review):
            music_repair43.repair_legacy_wave(self.path, self.sha, REC, enabled=False)
        self.assertEqual(self.path.read_bytes(), self.src.read_bytes())

    @unittest.skipUnless(CODECS, 'ffmpeg and ffprobe required')
    def test_batch_uses_live_target_and_retains_source(self):
        evidence = music_orphan_apply40.prepare_one(*batch.Codec.inputs(self))
        self.assertEqual(evidence['changes'], {'wav_legacy53': 1})
        self.assertEqual(evidence['old']['title'], 'Title')
        self.assertEqual(evidence['copy'], au.sha256_file(self.path))
        self.assertEqual(evidence['original'], au.sha256_file(self.src))
        self.assertNotEqual(evidence['copy'], evidence['original'])
        self.assertEqual(pcm(self.path)['pcm'], pcm(self.src)['pcm'])

    @unittest.skipUnless(CODECS, 'ffmpeg and ffprobe required')
    def test_watch_normalizes_once_and_records_replacement(self):
        signature = au.stamp(self.src.stat())
        music_watch45._copy(self.job, self.work, self.src.relative_to(self.root), signature, True)
        entry, = self.job['evidence']
        self.assertEqual(entry['changes'], {'wav_legacy53': 1})
        self.assertEqual(entry['old']['musicbrainz_trackid'], REC)
        self.assertEqual(self.job['prep']['files'][self.path.name]['stamp'], au.stamp(self.path.stat()))
        self.assertEqual(entry['copy'], au.sha256_file(self.path))
        self.assertEqual(music_repair43.repair_copy(self.path, entry['copy'], self.job, intake=True), {})
        self.assertEqual(signature, au.stamp(self.src.stat()))

    @unittest.skipUnless(CODECS, 'ffmpeg and ffprobe required')
    def test_watch_without_repair_right_holds_legacy(self):
        with self.assertRaises(au.Review):
            music_watch45._copy(self.job, self.work, self.src.relative_to(self.root), au.stamp(self.src.stat()), False)
        self.assertEqual(self.path.read_bytes(), self.src.read_bytes())
        self.assertEqual(self.job['evidence'], [])


class Intake(unittest.TestCase):
    call = direct.MusicTest.call
    preview = direct.MusicTest.preview

    def setUp(self):
        direct.MusicTest.setUp(self)
        self.stage = self.stage.resolve()
        self.download = self.download.resolve()
        self.enterContext(patch.object(music22, 'STAGE', self.stage))
        self.enterContext(patch.object(music22, 'DOWNLOADS', self.download))
        self.path.unlink()
        self.path = self.path.with_suffix('.wav')
        self.path.write_bytes(music('First'))
        os.utime(self.path, (1000, 1000))
        self.service.path = self.path
        self.service.album['releases'][0].update(foreignReleaseId=ALBUM)
        self.service.track.update(foreignRecordingId=REC, foreignTrackId=TRACK)
        get = music22.Lidarr.get

        def respond(api, route, **params):
            result = get(api, route, **params)
            if route == 'manualimport':
                folder = params['folder']
                name = '/First.wav' if folder.endswith('release') else '/source.wav'
                result[0]['path'] = folder + name
            return result
        self.enterContext(patch.object(music22.Lidarr, 'get', respond))

    def test_opt_in_required(self):
        with self.assertRaises(ValueError):
            self.call('metadata_start', name=self.path.name, size=self.path.stat().st_size)
        self.call('save', formats=['wav'])
        self.assertEqual(self.call('metadata_start', name=self.path.name, size=self.path.stat().st_size)['ext'], '.wav')
        self.assertNotIn('.wav', au.AUDIO)

    @unittest.skipUnless(CODECS, 'ffmpeg and ffprobe required')
    def test_lidarr_trial_sends_only_repaired_copy(self):
        self.call('save', formats=['wav'])
        direct.MusicTest.trial(self)
        self.assertEqual(len(self.service.bodies), 1, self.call('status'))
        copy, = self.stage.glob('*/0000.wav')
        self.assertNotEqual(au.sha256_file(copy), au.sha256_file(self.path))
        self.assertEqual(pcm(copy)['pcm'], pcm(self.path)['pcm'])
        self.assertEqual(self.path.read_bytes(), music('First'))

    @unittest.skipUnless(CODECS, 'ffmpeg and ffprobe required')
    def test_upload_and_batch_submission_revalidate_original_before_handoff(self):
        self.call('save', formats=['wav'])
        with music22.database(self.ctx) as db:
            db.put('tested', au.digest(db.config))
            api = music22.Lidarr(db.config, self.ctx)
            row = music_metadata.create(db, self.path.name, self.path.stat().st_size)
            source = music_metadata.path_of(row)
            shutil.copyfile(self.path, source)
            row.update(status='ready', bytes=row['size'])
            row = music_metadata.inspect(db, row)
            self.assertTrue(row['proof']['legacy_wave53'])
            p = dict(album=3, artist=2, track=4)
            p['revision'] = row['preview'] = music_metadata.propose(db, api, row, p)['revision']
            db.put('options43', dict(collections=True, variations=True, fingerprints=True, repairs=False))
            with self.assertRaises(au.Review):
                music_metadata.submit(db, api, self.ctx, row, p)
            self.assertFalse(self.service.bodies)
            db.put('options43', dict(collections=True, variations=True, fingerprints=True, repairs=True))
            result = music_metadata.submit(db, api, self.ctx, row, p)
            job = db.job(result['id'])
            self.assertEqual(job['evidence'][0]['changes'], {'wav_legacy53': 1})
            repaired = self.stage / job['work'] / 'source.wav'
            self.assertEqual(pcm(repaired)['pcm'], pcm(source)['pcm'])
            self.assertEqual(source.read_bytes(), self.path.read_bytes())
            self.assertEqual(len(self.service.bodies), 1)
