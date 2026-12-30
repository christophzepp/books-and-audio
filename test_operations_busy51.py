"""SQLite contention in the module queue, with private databases and fake children."""

import contextlib
import io
import sqlite3
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

from cryptography.fernet import Fernet

import operations22 as operations
import runtime22 as runtime


def busy():
    return sqlite3.OperationalError("database is locked")


class Contention(unittest.TestCase):
    def setUp(self):
        self.root = self.enterContext(tempfile.TemporaryDirectory())
        self.key = Fernet.generate_key()
        self.now = 1000
        self.ops = operations.Operations(self.root, self.key, lambda: self.now)
        self.other = self.enterContext(
            contextlib.closing(sqlite3.connect(self.ops.db, isolation_level=None))
        )

    def test_idle_claim_initialization_and_health_are_read_only(self):
        self.other.execute("BEGIN IMMEDIATE")
        probe = operations.Operations(self.root, self.key, busy_timeout=0)
        self.assertIsNone(probe.claim("music22"))
        probe.notify("web.exit", "OK", "recovered")
        with self.assertRaises(sqlite3.OperationalError):
            probe.put("health", True)

    def test_lock_released_after_busy_and_lease_starts_on_claim(self):
        job = self.ops.submit("music22", "edit", {})
        self.other.execute("BEGIN IMMEDIATE")
        waiting = threading.Event()
        stop = threading.Event()

        def wait(seconds):
            waiting.set()
            return stop.wait(seconds)

        self.ops.stop = Mock(wait=wait)
        self.ops.busy_timeout = 3
        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(self.ops.claim, "music22")
            try:
                self.assertTrue(waiting.wait(2))
                self.assertFalse(result.done())
                self.now += 10
            finally:
                self.other.rollback()
            self.assertEqual(result.result(timeout=2), (job, "edit", {}))
        self.assertEqual(
            self.other.execute("SELECT lease FROM jobs").fetchone()[0], self.now + 120
        )
        self.assertEqual(
            [r["state"] for r in self.ops.journal()], ["running", "queued"]
        )

    def test_deadline_and_shutdown_leave_no_write(self):
        self.other.execute("BEGIN IMMEDIATE")
        for timeout, stopping in ((0.06, False), (25, True)):
            self.ops.busy_timeout = timeout
            self.ops.stop = threading.Event()
            if stopping:
                self.ops.stop.set()
            start = time.monotonic()
            with (
                self.assertRaises(sqlite3.OperationalError) as err,
                self.ops.transaction(),
            ):
                self.fail("No lock was acquired")
            self.assertTrue(operations.sqlite_busy(err.exception))
            self.assertLess(time.monotonic() - start, 1.5)

    def test_busy_in_body_or_commit_never_replays(self):
        with self.assertRaises(sqlite3.OperationalError), self.ops.transaction() as con:
            self.ops.put("body", True, con)
            raise busy()
        self.assertIsNone(self.ops.get("body"))

        class FailCommit(sqlite3.Connection):
            attempts = 0

            def commit(self):
                FailCommit.attempts += 1
                raise busy()

        connect = sqlite3.connect
        with (
            patch.object(
                sqlite3, "connect", lambda *a, **k: connect(*a, **k, factory=FailCommit)
            ),
            self.assertRaises(sqlite3.OperationalError),
        ):
            self.ops.put("commit", True)
        self.assertEqual(FailCommit.attempts, 1)
        self.assertIsNone(self.ops.get("commit"))

    def test_non_busy_errors_propagate(self):
        con = Mock()
        con.execute.side_effect = [None, sqlite3.OperationalError("disk I/O error")]
        self.ops.stop = Mock()
        with self.assertRaisesRegex(sqlite3.OperationalError, "disk I/O error"):
            self.ops._begin(con)
        self.ops.stop.wait.assert_not_called()
        error = busy()
        error.sqlite_errorcode = sqlite3.SQLITE_LOCKED
        self.assertFalse(operations.sqlite_busy(error))
        error.sqlite_errorcode = sqlite3.SQLITE_BUSY_SNAPSHOT
        self.assertTrue(operations.sqlite_busy(error))

    def test_busy_lease_recovers_before_expiry_without_replaying_work(self):
        job = self.ops.submit("series22", "edit", {})
        self.assertEqual(self.ops.claim("series22"), (job, "edit", {}))
        self.ops.busy_timeout = 0
        self.other.execute("BEGIN IMMEDIATE")
        waits = []

        def wait(seconds):
            waits.append(seconds)
            self.now += seconds
            if len(waits) == 2:
                self.other.rollback()
            return len(waits) >= 3

        with contextlib.redirect_stderr(io.StringIO()) as log:
            runtime._renew_lease(self.ops, "series22", job, Mock(wait=wait))
        self.assertEqual(waits, [30, 1, 30])
        self.assertIn("lease SQLITE_BUSY", log.getvalue())
        self.now = 1121
        self.assertIsNone(self.ops.claim("series22"))
        self.assertEqual(self.ops.poll(job)["state"], "running")
        self.assertEqual([r["state"] for r in self.ops.journal()], ["running", "queued"])

    def test_lease_retry_stops_on_completion_and_propagates_io_errors(self):
        ops, finished = Mock(), Mock()
        ops.extend.side_effect = [busy(), sqlite3.OperationalError("disk I/O error")]
        finished.wait.side_effect = [False, True, False]
        with contextlib.redirect_stderr(io.StringIO()):
            runtime._renew_lease(ops, "series22", "job", finished)
        ops.extend.assert_called_once_with("job")
        with self.assertRaisesRegex(sqlite3.OperationalError, "disk I/O error"):
            runtime._renew_lease(ops, "series22", "job", finished)

    def test_worker_loses_result_and_never_resends_mutation(self):
        job = self.ops.submit("series22", "edit", {})
        self.ops.busy_timeout = 0
        module = Mock()
        stop = Mock()
        stop.is_set.side_effect = [False, False, True]

        def send(*args):
            self.other.execute("BEGIN IMMEDIATE")
            return {"sent": True}

        def unlock(seconds):
            self.other.rollback()
            self.now += 121

        module.handle.side_effect = send
        stop.wait.side_effect = unlock
        with (
            patch.object(runtime, "Operations", return_value=self.ops),
            patch.object(runtime, "STOP", stop),
            patch.object(runtime, "pressure", return_value={"busy": False}),
            patch.object(runtime.importlib, "import_module", return_value=module),
            contextlib.redirect_stderr(io.StringIO()) as log,
        ):
            runtime.worker("series22")
        self.assertIn("SQLITE_BUSY", log.getvalue())
        module.handle.assert_called_once()
        self.assertEqual(self.ops.poll(job)["state"], "unknown")


class Supervisor(unittest.TestCase):
    def setUp(self):
        self.ops = Mock()
        self.child = Mock(pid=100, returncode=17)
        self.child.poll.return_value = 17
        self.new = Mock(pid=200)
        self.new.poll.return_value = None
        self.now = 0
        stop = Mock()
        stop.wait.side_effect = self.advance
        stop.is_set.side_effect = lambda: self.now >= 5
        self.enterContext(patch.object(runtime, "STOP", stop))
        self.enterContext(patch.object(runtime, "Operations", return_value=self.ops))
        self.enterContext(
            patch.object(runtime, "commands", return_value={"web": ["test.py"]})
        )
        self.enterContext(patch.object(runtime, "pressure", return_value={}))
        self.enterContext(patch.object(runtime.time, "monotonic", lambda: self.now))
        self.enterContext(
            patch.object(
                runtime.subprocess, "Popen", side_effect=[self.child, self.new]
            )
        )
        self.kill = self.enterContext(patch.object(runtime.os, "killpg"))

    def advance(self, seconds):
        self.now += seconds

    def test_busy_process_snapshot_and_exit_notice_do_not_stop_supervisor(self):
        self.ops.put.side_effect = [busy(), None, None]
        self.ops.notify.side_effect = [busy(), None]
        with contextlib.redirect_stderr(io.StringIO()) as log:
            runtime.supervise()
        self.assertIn("SQLITE_BUSY", log.getvalue())
        self.assertEqual(self.ops.notify.call_count, 2)
        self.assertEqual(self.ops.put.call_args.args[1]["pids"], {"web": 200})
        self.assertEqual(self.ops.put.call_args.args[1]["restarts"], {"web": 1})
        self.kill.assert_called_once_with(200, runtime.signal.SIGTERM)

    def test_process_snapshot_io_errors_remain_visible(self):
        self.ops.put.side_effect = sqlite3.OperationalError("disk I/O error")
        with self.assertRaisesRegex(sqlite3.OperationalError, "disk I/O error"):
            runtime.supervise()

    def test_exit_notice_io_errors_remain_visible(self):
        self.ops.notify.side_effect = sqlite3.OperationalError("disk I/O error")
        with self.assertRaisesRegex(sqlite3.OperationalError, "disk I/O error"):
            runtime.supervise()
