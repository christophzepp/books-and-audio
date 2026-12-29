import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
import zipfile

from cryptography.fernet import Fernet
import backup25
import media48
import music22
import music_recovery
import operations22
import safety50
from music_audio import Review, digest, sha256_file


class Safety(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ops = operations22.Operations(self.home / 'state', Fernet.generate_key())
        self.ctx = dict(
            ops=self.ops,
            root=self.ops.root,
            production50=True,
            media_allowed=lambda: True,
            notify=self.ops.notify,
        )
        self.db = self.enterContext(music22.database(self.ctx))
        self.db.config['enabled'] = True
        self.now = int(time.time())
        self.table = {}
        for name, mode in [('STAGE', 'rw'), ('LIBRARY', 'ro'), ('DOWNLOADS', 'ro')]:
            path = self.home / name
            path.mkdir()
            self.enterContext(patch.object(music22, name, path))
            self.table[str(path)] = (name, '1', 'mount', mode)
        self.enterContext(patch.object(safety50, 'mounts', return_value=self.table))
        self.check = self.enterContext(patch('versions25.check', return_value=dict(ok=True)))

    def test_selfcheck_cache_repeat_and_mount_change(self):
        with patch.object(os, 'scandir', side_effect=AssertionError('media read')):
            for n in range(10):
                self.assertTrue(safety50.ensure(self.db, self.ctx, self.now + n))
            self.assertEqual(self.check.call_count, 1)
            self.table[str(music22.DOWNLOADS)] = ('dir', '1', 'root', 'rw')
            self.assertFalse(safety50.ensure(self.db, self.ctx, self.now + 10))
            self.check.return_value = {'ok': False}
            self.table[str(music22.DOWNLOADS)] = ('dir', '1', 'mount', 'ro')
            self.assertFalse(safety50.ensure(self.db, self.ctx, self.now + 11))
            self.check.return_value = {'ok': True}
            self.assertTrue(safety50.handle(self.db, self.ctx, 'check', {})['ok'])
        with self.ops.transaction(False) as con:
            self.assertEqual(
                [x[0] for x in con.execute('SELECT level FROM notices ORDER BY seq')],
                ['critical', 'recovered'],
            )

    def test_new_mount_id_allowed_but_new_device_needs_approval(self):
        self.assertTrue(safety50.ensure(self.db, self.ctx, self.now))
        path = str(music22.LIBRARY)
        self.table[path] = ('new-id', '1', 'mount', 'ro')
        self.assertTrue(safety50.ensure(self.db, self.ctx, self.now + 1))
        self.table[path] = ('new-id', '2', 'mount', 'ro')
        self.assertFalse(safety50.ensure(self.db, self.ctx, self.now + 2))
        proposal = self.db.get('selfcheck50')['proposal']
        self.assertFalse(safety50.examine(self.db, self.ctx, self.now + 3)['ok'])
        self.table[path] = ('new-id', '3', 'elsewhere', 'ro')
        with self.assertRaises(Review):
            safety50.handle(self.db, self.ctx, 'confirm_mounts', dict(confirmed=True, proof=proposal))
        self.table[path] = ('new-id', '2', 'mount', 'ro')
        self.assertTrue(
            safety50.handle(self.db, self.ctx, 'confirm_mounts', dict(confirmed=True, proof=proposal))['ok']
        )

    def test_empty_prior_library_and_changed_mount(self):
        self.assertTrue(safety50.ensure(self.db, self.ctx, self.now))
        safety50.library(self.db, self.ctx)
        f = music22.LIBRARY / 'title'
        f.write_bytes(b'local stub')
        safety50.library(self.db, self.ctx)
        f.unlink()
        (music22.LIBRARY / '.cache').mkdir()
        with self.assertRaises(Review):
            safety50.library(self.db, self.ctx)
        f.write_bytes(b'local stub')
        self.table.pop(str(music22.STAGE))
        with self.assertRaises(Review):
            safety50.library(self.db, self.ctx)

    def test_resume_only_once_before_send(self):
        j = dict(id='a', before50='new', config=digest(self.db.config), status='preparing')
        for expected in ('new', 'review'):
            j['work'] = 'isolated'
            path = music22.STAGE / j['work']
            path.mkdir()
            music_recovery.begin_work(j, path)
            item = path / 'test'
            item.write_bytes(b'disposable')
            music_recovery.remember(j, item, sha256_file(item))
            safety50.resume(self.db, j)
            self.assertFalse(path.exists())
            self.assertEqual(self.db.job('a')['status'], expected)

    def test_no_retry_if_touched_or_sent(self):
        j = dict(id='a', before50='new', config=digest(self.db.config), work='proof', status='preparing')
        path = music22.STAGE / j['work']
        path.mkdir()
        music_recovery.begin_work(j, path)
        item = path / 'fixture'
        item.write_bytes(b'foreign')
        safety50.resume(self.db, j)
        self.assertEqual(j['status'], 'review')
        j.update(body=dict(name='x'), sent_at=self.now)
        safety50.resume(self.db, j)
        self.assertEqual(j['status'], 'uncertain')
        self.assertEqual(item.read_bytes(), b'foreign')

    def test_late_import_with_monitor_only_counted_once(self):
        import music_watch45

        profile = {'name': 'Local', 'enabled': True}
        self.db.put(music_watch45.KEY, dict(profiles=[profile], generation='abc'))
        self.db.put(
            music_watch45._state_key(profile),
            dict(generation='abc', items={'a': dict(state='pending', job='job')}),
        )
        self.db.save(dict(id='job'), 'uncertain', 'Entscheidung')
        safety50.stalled(self.db, self.ctx, self.now)
        safety50.stalled(self.db, self.ctx, self.now + 86401)
        self.assertEqual(self.db.get('stalled50.count'), 1)

    def test_alarm_and_single_recovery(self):
        self.assertRaises(Review, safety50.handle, self.db, self.ctx, 'hours', {'hours': 0})
        safety50.handle(self.db, self.ctx, 'hours', {'hours': 3})
        job = dict(id='waiting')
        self.db.save(job, 'review', 'Prüfen')
        for delta in [600, 11000, 15000]:
            self.db.save(job, 'review', 'Prüfen')
            safety50.stalled(self.db, self.ctx, self.now + delta)
        self.db.save(job, 'verified', 'Importiert')
        for delta in [16000, 17000]:
            safety50.stalled(self.db, self.ctx, self.now + delta)
        with self.ops.transaction(False) as con:
            self.assertEqual(
                [x[0] for x in con.execute('SELECT level FROM notices ORDER BY seq')],
                ['critical', 'recovered'],
            )

    def test_breaker_holds_until_explicit_valid_reset(self):
        self.assertFalse(safety50.breaker(self.db, self.ctx, self.now))
        for i in range(5):
            self.db.save(dict(id=str(i)), 'quarantine', 'Fehler')
            self.assertEqual(safety50.breaker(self.db, self.ctx, self.now), i == 4)
        self.assertTrue(safety50.breaker(self.db, self.ctx, self.now + 86400))
        with self.assertRaises(Review):
            safety50.handle(self.db, self.ctx, 'resume', dict(confirmed=True, proof='old'))
        self.assertTrue(
            safety50.handle(
                self.db, self.ctx, 'resume', dict(confirmed=True, proof=digest(self.db.get('halt50')))
            )['ok']
        )
        self.assertFalse(safety50.breaker(self.db, self.ctx, self.now))

    def test_auxiliary_failure_never_replays_network(self):
        j = dict(id='x', status='verified')
        self.db.save(j, 'verified', 'ok')
        with patch('music_pipeline46.receipt') as pipe, patch('recovery50.verified', side_effect=OSError):
            safety50.record(self.db, self.ctx, j, self.now)
            self.assertEqual(self.db.get('receipt50'), {'x': [self.now, ['recovery']]})
            self.assertEqual(pipe.call_count, 1)
        with patch('music_pipeline46.receipt') as pipe, patch('recovery50.verified') as receipt:
            safety50.replay(self.db, self.ctx)
            self.assertEqual(receipt.call_count, 1)
            pipe.assert_not_called()
        self.assertEqual(self.db.job('x')['status'], 'verified')
        self.assertFalse(self.db.get('receipt50'))

    def test_persistent_failures_do_not_starve_later_receipts(self):
        pending = {}
        for key in 'abcd':
            self.db.save(dict(id=key), 'verified', 'ok')
            pending[key] = [self.now, ['pipeline']]
        self.db.put('receipt50', pending)

        def fail_some(db, ctx, job, now):
            if job['id'] != 'd':
                raise OSError()

        with patch('music_pipeline46.receipt', side_effect=fail_some):
            for _ in range(2):
                safety50.replay(self.db, self.ctx)
        self.assertEqual(sorted(self.db.get('receipt50')), list('abc'))

    def test_background_queue_does_not_starve_during_large_scan(self):
        calls = []
        jobs = [lambda i=i: calls.append(i) or True for i in range(5)]
        for _ in range(12):
            if not music22._run_slice(self.ctx, jobs):
                calls.append('legacy')
        self.assertEqual(calls, [0, 1, 2, 3, 4, 'legacy'] * 2)

    def test_backup_of_derived_index(self):
        media48.record(self.ctx, 'music', 'source', 'a', metadata={'title': 'local'})
        dest = self.home / 'snapshot.zip'
        with patch.dict(os.environ, BA22_STATE=str(self.home)):
            backup25.database(self.ops, dest)
        with zipfile.ZipFile(dest) as z:
            self.assertIn('media48/media.sqlite', z.namelist())
            self.assertIsNone(z.testzip())
