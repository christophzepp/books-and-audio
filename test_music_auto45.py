"""Automatic initial Lidarr trial. Local queue fixture and synthetic audio only."""

import copy
import time
import unittest
from unittest.mock import patch

import music22 as music
import music_auto45 as first
import test_music22 as fixture


class Consent(unittest.TestCase):
    setUp = fixture.MusicTest.setUp
    call = fixture.MusicTest.call
    preview = fixture.MusicTest.preview

    def place_target(self):
        import shutil
        library = self.stage.parent / 'library'
        (library / 'A').mkdir(parents=True)
        target = library / 'A' / 'First.flac'
        shutil.copyfile(self.path, target)
        mounted = patch.object(music, 'LIBRARY', library)
        mounted.start()
        self.addCleanup(mounted.stop)
        self.service.ready = True
        return target

    def change(self, enabled=True, profile=None):
        if profile is None:
            profile = self.call('status')[first.KEY]['profile']
        return self.call(first.KEY, profile=profile, enabled=enabled)

    def test_explicit_and_profile_bound(self):
        state = self.call('status')
        snapshot = state[first.KEY]
        self.assertTrue(snapshot['available'])
        self.assertFalse(snapshot['armed'])
        self.assertNotIn('private', str(snapshot))
        for payload in (
            {},
            {'enabled': True},
            {'enabled': 1, 'profile': snapshot['profile']},
            {'enabled': True, 'profile': snapshot['profile'], 'auto': True},
        ):
            with self.assertRaises(ValueError):
                self.call(first.KEY, **payload)
        self.assertTrue(self.change()[first.KEY]['armed'])
        self.assertTrue(self.change()[first.KEY]['armed'])
        self.assertFalse(self.service.calls)
        self.call('save', interval=601)
        with self.assertRaises(ValueError):
            self.change(profile=snapshot['profile'])
        self.call('save', interval=600)
        self.assertFalse(self.call('status')[first.KEY]['armed'])
        self.preview()
        self.assertFalse(self.service.bodies)

    def test_setup_requires_real_confirmations(self):
        for key in ('enabled', 'sole_owner', 'gate_confirmed'):
            self.call('save', **{key: False})
            self.assertFalse(self.call('status')[first.KEY]['available'])
            with self.assertRaises(ValueError):
                self.change()
            self.call('save', **{key: True})
        self.call('save', sab_url='http://elsewhere')
        with self.assertRaisesRegex(ValueError, 'SABnzbd'):
            self.change()
        self.assertFalse(self.service.calls)

    def test_setup_rolls_back_if_requeuing_fails(self):
        self.preview()
        with (
            patch.object(music.Store, 'save', side_effect=RuntimeError),
            self.assertRaises(RuntimeError),
        ):
            self.change()
        state = self.call('status')
        self.assertFalse(state[first.KEY]['armed'])
        self.assertEqual(state['jobs'][0]['status'], 'ready')
        self.assertFalse(self.service.bodies)

    def test_arming_does_not_override_media_window_and_stop_prevents_sending(self):
        self.allowed = False
        self.change()
        with patch.object(music, 'inventory', side_effect=AssertionError):
            music.tick(self.ctx)
        self.assertEqual(self.call('status')['jobs'][0]['status'], 'new')
        self.assertFalse(self.change(False)[first.KEY]['armed'])
        self.allowed = True
        self.preview()
        self.assertFalse(self.service.bodies)

    def test_ordinary_preview_only_no_upgrades_or_mixed_evidence(self):
        item = self.preview()
        with music.database(self.ctx, False) as db:
            job = db.job(item['id'])
            self.assertTrue(first.gap_only(db, job))
            for patch_plan in (
                {'history': [1, 2]},
                {'rejections24': {'x': ['ambiguous']}},
                {'policy_block': True},
                {'triage': 'mapping'},
                {'issues': ['hold']},
                {'tracks': []},
                {'actions': []},
                {'mbid': ''},
            ):
                self.assertFalse(first.gap_only(db, dict(job, plan=dict(job['plan'], **patch_plan))))
            for key, value in (('old_id', 4), ('old', '/old'), ('old_quality', {'id': 2})):
                modified = copy.deepcopy(job)
                modified['plan']['actions'][0][key] = value
                self.assertFalse(first.gap_only(db, modified))
            for patch_job in (
                {'id': 'other'},
                {'status': 'review'},
                {'command': 1},
                {'manifest40': True},
                {'work': 'existing'},
                {'snapshot': {'missing': []}},
            ):
                self.assertFalse(first.gap_only(db, dict(job, **patch_job)))

    def test_concurrent_album_or_overlapping_sources(self):
        row = self.service.row
        for extra in (
            {'albumId': row['albumId']},
            {'outputPath': row['outputPath'] + '/Disc 1'},
            {'outputPath': '/ssd_downloads/incoming'},
        ):
            other = dict(extra, downloadId='other')
            with self.assertRaises(music.Review):
                first.check_queue(row, [row, other])
        first.check_queue(
            row,
            [
                row,
                {'downloadId': 'other', 'albumId': 5, 'outputPath': '/ssd_downloads/incoming/release2'},
            ],
        )

    def test_profile_reset_clears_armed_trial_and_locked_job(self):
        self.change()
        with music.database(self.ctx) as db:
            db.put('tested', None)
        self.assertFalse(self.call('status')[first.KEY]['armed'])
        job = self.preview()
        self.call('stop', id=job['id'])
        self.change()
        music.tick(self.ctx)
        self.assertEqual(self.call('status')['jobs'][0]['status'], 'stopped')
        self.assertFalse(self.service.bodies)

    def test_queue_changed_and_duplicate_do_not_send(self):
        self.change()
        original = music.Lidarr.queue

        def competing(api):
            return original(api) + [dict(self.service.row, downloadId='other', downloadClient='Other')]

        with patch.object(music.Lidarr, 'queue', competing):
            music.tick(self.ctx)
        self.assertEqual(self.call('status')['jobs'][0]['status'], 'review')
        self.assertFalse(self.service.bodies)
        self.assertFalse(list(self.stage.iterdir()))

    def test_failed_audio_proof_cannot_blocklist_or_authorize(self):
        self.change()
        with (
            patch.object(music, 'verify_copy', side_effect=music.Defect('bad')),
            patch('music_defects.quarantine') as destructive,
        ):
            music.tick(self.ctx)
        destructive.assert_not_called()
        state = self.call('status')
        self.assertFalse(state['tested'] or state['auto'] or self.service.bodies)
        self.assertEqual(state['jobs'][0]['status'], 'quarantine')

    @unittest.skipUnless(fixture.CODECS, 'ffmpeg and mutagen required')
    def test_wait_for_new_release_then_confirm_one_real_copy(self):
        self.path.unlink()
        fixture.generate(self.path)
        before = self.path.read_bytes()
        now = int(time.time())
        self.change()
        with (
            patch.object(music.Lidarr, 'queue', return_value=[]),
            patch('music22.time.time', return_value=now),
        ):
            music.tick(self.ctx)
        self.assertFalse(self.call('status')['jobs'])
        self.assertTrue(self.call('status')[first.KEY]['armed'])
        with patch('music22.time.time', return_value=now + 600):
            music.tick(self.ctx)
            self.assertEqual(len(self.service.bodies), 1)
            body = self.service.bodies[0]
            self.assertEqual(body['importMode'], 'copy')
            self.assertFalse(body['replaceExistingFiles'])
            self.assertNotIn('downloadId', body['files'][0])
            self.assertTrue(body['files'][0]['disableReleaseSwitching'])
            self.assertEqual(self.change()[first.KEY]['state'], 'awaiting')
            music.tick(self.ctx)
            pending = self.call('status')
            self.assertFalse(pending['tested'] or pending['auto'])
            self.place_target()
            music.tick(self.ctx)
            music.tick(self.ctx)
        confirmed = self.call('status')
        self.assertTrue(confirmed['tested'] and confirmed['auto'])
        self.assertEqual(confirmed[first.KEY]['state'], 'active')
        self.assertEqual(confirmed['jobs'][0]['status'], 'verified')
        self.assertEqual(len(self.service.bodies), 1)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.call('auto', enabled=False)[first.KEY]['state'], 'paused')
        self.assertEqual(self.call('auto', enabled=True)[first.KEY]['state'], 'active')

    @unittest.skipUnless(fixture.CODECS, 'ffmpeg and mutagen required')
    def test_existing_preview_and_disarm_inflight(self):
        self.path.unlink()
        fixture.generate(self.path)
        self.preview()
        self.assertEqual(self.change()['jobs'][0]['status'], 'new')
        music.tick(self.ctx)
        self.assertEqual(self.call('status')[first.KEY]['state'], 'awaiting')
        self.change(False)
        self.place_target()
        music.tick(self.ctx)
        state = self.call('status')
        self.assertTrue(state['tested'])
        self.assertFalse(state['auto'] or state[first.KEY]['armed'])
        self.assertEqual(state['jobs'][0]['status'], 'verified')

    @unittest.skipUnless(fixture.CODECS, 'ffmpeg and mutagen required')
    def test_timeout_keeps_reservation_without_double_send(self):
        self.path.unlink()
        fixture.generate(self.path)
        self.service.drop = True
        self.change()
        for _ in range(3):
            music.tick(self.ctx)
        state = self.call('status')
        self.assertFalse(state['auto'] or state['tested'])
        self.assertEqual(state['jobs'][0]['status'], 'uncertain')
        self.assertEqual(state[first.KEY]['state'], 'awaiting')
        self.assertEqual(len(self.service.bodies), 1)

    @unittest.skipUnless(fixture.CODECS, 'ffmpeg and mutagen required')
    def test_idle_retry_and_delayed_proof(self):
        self.path.unlink()
        fixture.generate(self.path)
        self.change()
        self.service.commands = [{'status': 'started'}]
        now = int(time.time())
        with patch('music22.time.time', return_value=now):
            music.tick(self.ctx)
        self.assertEqual(self.call('status')['jobs'][0]['status'], 'retry')
        self.service.commands = []
        with patch('music22.time.time', return_value=now + 29):
            music.tick(self.ctx)
        self.assertFalse(self.service.bodies)
        with patch('music22.time.time', return_value=now + 30):
            music.tick(self.ctx)
        self.assertEqual(len(self.service.bodies), 1)
        self.assertFalse(self.call('status')['auto'])

    @unittest.skipUnless(fixture.CODECS, 'ffmpeg and mutagen required')
    def test_bad_target_never_confirms_automatic_trial(self):
        self.path.unlink()
        fixture.generate(self.path)
        self.change()
        music.tick(self.ctx)
        self.place_target().write_bytes(b'truncated')
        music.tick(self.ctx)
        state = self.call('status')
        self.assertFalse(state['auto'] or state['tested'])
        self.assertEqual(state['jobs'][0]['status'], 'uncertain')
        self.assertEqual(len(self.service.bodies), 1)



if __name__ == '__main__':
    unittest.main()
