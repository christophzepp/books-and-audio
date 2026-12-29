"""Scheduler regressions on local queue snapshots, with no network access."""

import os
import time
import unittest
from unittest.mock import patch

import music22 as music
import test_music22 as fixture


class AutonomousQueue(unittest.TestCase):
    setUp = fixture.MusicTest.setUp
    call = fixture.MusicTest.call

    def automatic_fixture(self):
        # Emulate the stored result of a successful trial in this isolated test DB.
        with music.database(self.ctx) as db:
            db.put('tested', music.digest(db.config))
            db.put('auto', True)

    def test_waiting_retries_do_not_hide_a_new_job_beyond_the_first_page(self):
        now = int(time.time())
        with music.database(self.ctx) as db, patch('music22.time.time', return_value=now - 10):
            for index in range(201):
                row = music.queue_record(dict(self.service.row, downloadId=f'other-{index}'))
                key = music.identity(db.config, row)
                db.save(
                    {'id': key, 'config': music.digest(db.config), 'row': row, 'next': now + 300},
                    'retry',
                    'Waiting',
                )
            key = music.identity(db.config, self.service.row)
            db.save(
                {'id': key, 'config': music.digest(db.config), 'row': music.queue_record(self.service.row)},
                'new',
                'Due',
            )
            db.db.execute('UPDATE jobs SET updated=? WHERE id=?', (now, key))
            db.put('last', now)
        music.tick(self.ctx)
        with music.database(self.ctx, False) as db:
            self.assertEqual(db.job(key)['status'], 'ready')
            self.assertEqual(db.db.execute("SELECT COUNT(*) FROM jobs WHERE status='retry'").fetchone()[0], 201)
        self.assertEqual(self.service.calls.count('manualimport'), 1)
        self.assertFalse(self.service.bodies)

    def test_busy_lidarr_retries_and_respects_new_queue_state(self):
        self.automatic_fixture()
        self.service.commands = [{'status': 'started'}]
        now = int(time.time())
        with patch('music22.time.time', return_value=now):
            music.tick(self.ctx)
        job = self.call('status')['jobs'][0]
        self.assertEqual(job['status'], 'retry')
        with patch('music22.time.time', return_value=now + 29):
            music.tick(self.ctx)
        self.assertEqual(self.service.calls.count('manualimport'), 1)
        self.service.commands = []
        self.service.row['trackedDownloadState'] = 'importPending'
        with patch('music22.time.time', return_value=now + 30):
            music.tick(self.ctx)
        job = self.call('status')['jobs'][0]
        self.assertEqual(job['status'], 'review')
        self.assertIn('geändert', job['reason'])
        self.assertEqual(self.service.calls.count('manualimport'), 2)
        self.assertFalse(list(self.stage.iterdir()))
        self.assertFalse(self.service.bodies)

    def test_busy_retry_budget_stays_bounded(self):
        self.call('save', retries=[60])
        self.automatic_fixture()
        self.service.commands = [{'status': 'queued'}]
        now = int(time.time())
        for offset, state in ((0, 'retry'), (59, 'retry'), (60, 'review'), (500, 'review')):
            with patch('music22.time.time', return_value=now + offset):
                music.tick(self.ctx)
            self.assertEqual(self.call('status')['jobs'][0]['status'], state)
        self.assertEqual(self.service.calls.count('manualimport'), 2)
        self.assertFalse(self.service.bodies)

    def test_long_quiet_period_cannot_exhaust_retries_before_the_first_eligible_read(self):
        self.call('save', quiet=3600, retries=[30])
        now = int(time.time())
        os.utime(self.path, (now, now))
        with patch.object(music, 'inventory', wraps=music.inventory) as inventory:
            for offset, state in ((0, 'retry'), (30, 'retry'), (3599, 'retry'), (3600, 'ready')):
                with patch('music22.time.time', return_value=now + offset):
                    music.tick(self.ctx)
                self.assertEqual(self.call('status')['jobs'][0]['status'], state)
            self.assertEqual(inventory.call_count, 2)
        self.assertFalse(self.service.bodies)

    def test_bad_future_mtime_does_not_override_retry_budget(self):
        self.call('save', quiet=3600, retries=[60])
        now = int(time.time())
        os.utime(self.path, (now, now + 86400))
        for offset, state in ((0, 'retry'), (59, 'retry'), (60, 'review')):
            with patch('music22.time.time', return_value=now + offset):
                music.tick(self.ctx)
            self.assertEqual(self.call('status')['jobs'][0]['status'], state)
        self.assertNotIn('manualimport', self.service.calls)
        self.assertFalse(self.service.bodies)

    @unittest.skipUnless(fixture.CODECS, 'ffmpeg and mutagen required')
    def test_idle_in_next_window_submits_once_and_waits_for_receipt(self):
        self.path.unlink()
        fixture.generate(self.path)
        original = self.path.read_bytes()
        self.automatic_fixture()
        now = int(time.time())
        self.service.commands = [{'status': 'queued'}]
        with patch('music22.time.time', return_value=now):
            music.tick(self.ctx)
        self.service.commands = [{'status': 'completed'}]
        self.allowed = False
        with patch('music22.time.time', return_value=now + 30):
            music.tick(self.ctx)
        self.assertEqual(self.call('status')['jobs'][0]['status'], 'retry')
        self.assertFalse(self.service.bodies)
        self.allowed = True
        with patch('music22.time.time', return_value=now + 60):
            music.tick(self.ctx)
            self.assertEqual(self.call('status')['pending'], 1)
            self.service.ready = True
            music.tick(self.ctx)
            music.tick(self.ctx)
        self.assertEqual(self.call('status')['jobs'][0]['status'], 'verified')
        self.assertEqual(len(self.service.bodies), 1)
        self.assertEqual(self.path.read_bytes(), original)

    def test_unknown_command_state_still_stops_the_import(self):
        self.automatic_fixture()
        self.service.commands = [{'status': 'queued'}, {'status': 'unknown'}]
        music.tick(self.ctx)
        self.assertEqual(self.call('status')['jobs'][0]['status'], 'review')
        self.assertFalse(self.service.bodies)

    def test_approval_is_not_replayed_when_lidarr_is_busy(self):
        music.tick(self.ctx)
        item = self.call('status')['jobs'][0]
        self.call('trial', id=item['id'], revision=item['revision'])
        self.service.commands = [{'status': 'started'}]
        music.tick(self.ctx)
        state = self.call('status')
        self.assertEqual(state['jobs'][0]['status'], 'review')
        self.assertFalse(state['tested'] or state['auto'] or self.service.bodies)
