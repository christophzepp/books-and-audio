"""Managed music queue windows. Only temporary databases and simulated services."""

import datetime as dt
import os
import unittest
from unittest.mock import Mock, patch

import maintenance22 as maintenance
import music22 as music
import runtime22
import test_managed40 as managed
import test_music22 as fixture
import test_recovery50 as recovery


class Window(unittest.TestCase):
    read = managed.Managed.read
    publish = managed.Managed.publish

    def setUp(self):
        managed.Managed.setUp(self)
        self.ctx = runtime22.context(self.ops)
        self.pressure = self.enterContext(patch.object(runtime22, 'pressure', return_value={'busy': False}))
        self.allowed = self.ctx['music_queue_allowed']
        self.at('02:05')

    def at(self, clock, date='2026-12-30', fold=0):
        local = dt.datetime.fromisoformat(date + 'T' + clock).replace(tzinfo=managed.ZONE, fold=fold)
        self.now = int(local.timestamp())
        day = maintenance.night(local)
        self.doc = managed.receipt(self.now)
        jobs = self.doc['jobs']
        jobs[managed.MEDIA].update(status='done', last_slot=f'{day}T22:00')
        self.snap = dict(
            resources40=True, timestamp=self.now, last_ok=True, backup=False, storage=False,
            snapraid=False, inflight=False, heavy_busy=False, busy=[], all_drives_running=False,
        )
        if local.hour < 12 and (local.hour, local.minute) >= (1, 30):
            jobs[managed.BACKUP].update(status='done', last_slot=f'{date}T01:30')
            self.snap.update(backup_ok=str(day), backup_finished=self.now - 10)
        self.publish(self.doc)
        self.socket.return_value = self.snap

    def test_midnight_and_backup_reserve(self):
        self.at('23:59')
        self.assertTrue(self.ctx['media_allowed']())
        self.assertFalse(self.allowed())
        for clock, result in [('00:00', True), ('00:59:59', True), ('01:00', False),
                              ('01:29:59', False), ('01:30', False), ('02:05', True)]:
            with self.subTest(clock=clock):
                self.at(clock)
                self.assertFalse(self.ctx['media_allowed']())
                self.assertFalse(self.ctx['maintenance']())
                self.assertIs(self.allowed(), result)
                self.assertIs(self.allowed(continuing=True), result)
        self.at('00:59:59')
        self.doc['jobs'][managed.BACKUP]['next'] -= 60
        self.publish(self.doc)
        self.assertFalse(self.allowed())

    def test_attention_shows_both_failed_guards_and_separates_catchup(self):
        import attention49
        db = Mock()
        db.get.return_value = None
        ok, note = attention49._music_window(db, self.ctx, False)
        self.assertTrue(ok)
        self.assertIn('Nachholfenster', note)
        self.assertEqual(attention49._music_window(db, self.ctx, True), (False,''))
        self.at('09:30')
        for key in ('stacks-backup', 'snapraid-guard'):
            self.doc['jobs'][key]['status'] = 'failed'
        self.publish(self.doc)
        ok, note = attention49._music_window(db, self.ctx, False)
        self.assertFalse(ok)
        self.assertIn('Stack-Sicherung', note)
        self.assertIn('SnapRAID', note)

    def test_fresh_done_receipts_match_both_slots(self):
        for name, changes in (
            (managed.MEDIA, dict(last_slot='2026-12-29T19:45')),
            (managed.MEDIA, dict(last_slot='2026-12-28T22:00')),
            (managed.MEDIA, dict(status='running')),
            (managed.MEDIA, dict(status='failed')),
            (managed.MEDIA, dict(status='skipped')),
            (managed.BACKUP, dict(last_slot='2026-12-29T01:30')),
            (managed.BACKUP, dict(status='failed')),
            (managed.BACKUP, dict(status='pending')),
            (managed.BACKUP, dict(times=['01:00'])),
            (managed.RETRY, dict(status='started')),
        ):
            with self.subTest(name=name, changes=changes):
                self.at('02:05')
                self.doc['jobs'][name].update(changes)
                self.publish(self.doc)
                self.assertFalse(self.allowed())
        self.at('02:05')
        self.publish(dict(self.doc, updated=self.now - 76))
        self.assertFalse(self.allowed())
        self.proof.unlink()
        self.assertFalse(self.allowed())
        self.at('00:25')
        self.doc['jobs'][managed.MEDIA].update(status='started')
        self.publish(self.doc)
        self.assertFalse(self.allowed())

    def test_live_guards_fail_closed_even_during_an_import(self):
        for changes in (
            dict(backup=True), dict(storage=None), dict(snapraid=True), dict(last_ok=False),
            dict(resources40=False), dict(busy=['disks']), dict(busy=['audiobookshelf']),
            dict(busy=['media']), dict(busy=None), dict(busy=['lidarr']), dict(heavy_busy=True),
            dict(inflight=True), dict(inflight=None), dict(playback_busy=True),
            dict(timestamp=self.now - 61), dict(backup_ok='2026-12-28'),
            dict(backup_finished=None), dict(backup_finished=self.now + 1),
            dict(backup_finished=self.now - 3600),
        ):
            with self.subTest(changes=changes):
                self.socket.return_value = dict(self.snap, **changes)
                self.assertFalse(self.allowed(continuing=True))
        self.socket.return_value = dict(self.snap, busy=['downloads'])
        self.assertTrue(self.allowed())
        self.ctx['production50'] = True
        self.assertFalse(self.allowed())
        self.ctx['checked50'] = {'ok': False}
        self.assertFalse(self.allowed(continuing=True))
        self.ctx['checked50'] = {'ok': True}
        self.assertTrue(self.allowed())
        self.pressure.return_value = {'busy': True}
        self.assertFalse(self.allowed())

    def test_configured_limits_and_hard_stop(self):
        self.at('03:15')
        self.assertFalse(self.allowed())
        self.assertTrue(self.allowed(continuing=True))
        self.ops.put('schedule', dict(self.cfg, latest='03:45', end='04:00'))
        self.at('03:30')
        self.assertFalse(self.allowed(continuing=True))
        self.ops.put('schedule', dict(self.cfg, latest='02:45', end='03:00'))
        self.at('02:45')
        self.assertFalse(self.allowed())
        self.assertTrue(self.allowed(continuing=True))
        self.at('03:00')
        self.assertFalse(self.allowed(continuing=True))
        # 02:45 on the fallback night has already passed in the second fold.
        self.at('02:35', date='2027-10-31', fold=1)
        self.assertFalse(self.allowed())

    def test_only_the_enabled_managed_plan_can_catch_up(self):
        self.assertTrue(self.allowed())
        with patch.dict(os.environ, BA40_PLAN=''):
            self.assertNotIn('music_queue_allowed', runtime22.context(self.ops))
            self.assertFalse(self.allowed())
        for changes in (dict(mode='compare'), dict(paused=True), dict(zone='UTC')):
            self.ops.put('schedule', dict(self.cfg, **changes))
            self.assertFalse(self.allowed())


class Queue(unittest.TestCase):
    call = fixture.MusicTest.call

    def setUp(self):
        fixture.MusicTest.setUp(self)
        self.allowed = False
        self.extra = Mock(return_value=True)
        self.ctx['music_queue_allowed'] = self.extra

    def test_standard_window_never_needs_catchup_proof(self):
        self.allowed = True
        music.tick(self.ctx)
        self.extra.assert_not_called()
        self.assertEqual(self.call('status')['jobs'][0]['status'], 'ready')

    def test_only_queue_and_idle_recovery_receive_extended_access(self):
        self.extra.return_value = False
        music.tick(self.ctx)
        self.assertEqual(self.call('status')['jobs'][0]['status'], 'new')
        self.extra.return_value = True
        with (patch('recovery50.tick') as idle, patch('music_discovery.transfer_tick') as transfers,
              patch('music_watch45.process_due') as watches, patch('music_pipeline46.tick') as pipeline,
              patch('library47.tick') as library, patch('music_batch.tick') as batch):
            music.tick(self.ctx)
            self.assertEqual(self.call('status')['jobs'][0]['status'], 'ready')
            idle.assert_not_called()
            music.tick(self.ctx)
            idle.assert_called_once()
            _, api, scoped, _ = idle.call_args.args
            self.assertIs(api.ctx, scoped)
            self.assertTrue(scoped['media_allowed']())
            self.extra.return_value = False
            self.assertFalse(scoped['media_allowed']())
            self.assertFalse(self.ctx['media_allowed']())
            for other in (transfers, watches, pipeline, library, batch):
                other.assert_not_called()
        self.assertFalse(self.service.bodies)

    @unittest.skipUnless(fixture.CODECS, 'ffmpeg and mutagen required')
    def test_confirmation_after_last_start_does_not_resend(self):
        self.path.unlink()
        fixture.generate(self.path)
        with music.database(self.ctx) as db:
            db.put('tested', music.digest(db.config))
            db.put('auto', True)
        music.tick(self.ctx)
        self.assertEqual(self.call('status')['pending'], 1)
        self.extra.side_effect = lambda continuing=False: continuing
        self.service.ready = True
        music.tick(self.ctx)
        music.tick(self.ctx)
        self.assertEqual(self.call('status')['jobs'][0]['status'], 'verified')
        self.assertEqual(len(self.service.bodies), 1)

    @unittest.skipUnless(fixture.CODECS, 'ffmpeg and mutagen required')
    def test_live_denial_after_preparation_stops_submission(self):
        self.path.unlink()
        fixture.generate(self.path)
        with music.database(self.ctx) as db:
            db.put('tested', music.digest(db.config))
            db.put('auto', True)
        prepare = music.prepare

        def guarded(*args):
            result = prepare(*args)
            self.extra.return_value = False
            return result

        with patch.object(music, 'prepare', side_effect=guarded) as work:
            music.tick(self.ctx)
            work.assert_called_once()
        self.assertFalse(self.service.bodies)
        self.assertFalse(list(self.stage.iterdir()))


class DeferredRecovery(recovery.Base, unittest.TestCase):
    fixture = fixture.MusicTest

    def test_deferred_permission_activates_only_on_a_real_idle_tick(self):
        self.f.allowed = False
        music.tick(self.ctx)
        fresh = (self.f.download / 'fresh').resolve()
        fresh.mkdir()
        self.add(patch.dict(os.environ, BA_RECOVERY50_SCOPE='fresh'))
        self.add(patch.object(recovery.r, 'WRITE', fresh))
        data = self.call()
        status = self.call('configure', settings=dict(data['settings'], enabled=True),
                           confirm='PAPIERKORB', revision=data['revision'], wait_for_idle=True)
        self.assertTrue(status['summary']['wait_for_idle'])
        self.ctx['music_queue_allowed'] = lambda continuing=False: True
        music.tick(self.ctx)
        self.assertTrue(self.call()['summary']['wait_for_idle'])
        music.tick(self.ctx)
        self.assertFalse(self.call()['summary']['wait_for_idle'])
        self.assertFalse(self.call()['rows'])
        self.assertTrue(self.path.is_file())
