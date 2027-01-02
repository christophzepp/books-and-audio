import contextlib
import os
import sqlite3
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet

import arr_journal24
import backup25
import postgres25
from operations22 import Operations


class Migration(unittest.TestCase):
    def test_refuse_unprepared_target(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {postgres25.ENV: "/missing"}):
            with self.assertRaises(ValueError):
                Operations(tmp, Fernet.generate_key())
            self.assertFalse((Path(tmp) / "operations.sqlite").exists())

    @unittest.skipUnless(os.getenv("BA_TEST_PGBIN"), "Optional temporary PostgreSQL")
    def test_pg(self):
        binary = Path(os.environ["BA_TEST_PGBIN"])
        work = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(work.cleanup)
        base = Path(work.name)
        pg = base / "db"

        def run(program, *args):
            subprocess.run(
                [binary / program, "-D", pg, *args], stdout=subprocess.DEVNULL, check=True, timeout=30
            )

        run("initdb", "-U", "postgres", "-A", "trust", "-E", "UTF8", "--no-locale")
        run("pg_ctl", "-l", str(base / "db.log"), "-o", f"-k {base} -h '' -p 54839", "-w", "start")
        self.addCleanup(run, "pg_ctl", "-m", "fast", "-w", "stop")
        dsn = base / "dsn"
        dsn.write_text(f"host={base} dbname=postgres port=54839 user=postgres")
        key = Fernet.generate_key()
        old = Operations(base / "ops", key)
        old.put("state", {"approvals": [1, 2], "progress": 101.8})
        old.notify("x", "Alarm", "critical")
        job = old.submit("music22", "work", dict(id=4))
        with old.transaction() as con:
            arr_journal24.record(old, con, dict(at=1), True)
        with patch.dict(os.environ, {postgres25.ENV: str(dsn)}):
            postgres25.create(old, True)
            ops = Operations(old.root, key)
            self.assertEqual(ops.get("state"), old.get("state"))
            self.assertEqual(ops.claim("music22"), (job, "work", dict(id=4)))
            self.assertIsNone(ops.claim("music22"))
            ops.finish(job, dict(ok=True))
            self.assertTrue(ops.poll(job)["result"]["ok"])
            self.assertEqual(ops.journal()[0]["state"], "done")
            ops.put("state", dict(updated=True))
            ops.notify("x", "Erledigt", "recovered")
            with ops.transaction() as con:
                self.assertEqual(arr_journal24.record(ops, con, dict(at=5), True), 2)
                self.assertEqual(con.execute("SELECT count(*) FROM notices").fetchone()[0], 2)
                self.assertEqual(
                    con.execute("INSERT OR IGNORE INTO deliveries VALUES(1,'id','sent',4)").rowcount, 1
                )
                self.assertEqual(
                    con.execute("INSERT OR IGNORE INTO deliveries VALUES(1,'id','sent',4)").rowcount, 0
                )
            import dav26
            import service_checks72 as checks
            import tracking26
            key72 = "dav26." + "a"*20 + ".drift"
            ops.put(dav26.CFG,dict(pairs={}, accounts={}))
            ops.notify(key72,"check","critical")
            dav26._recover(ops)
            ops.put(tracking26.POLICY,dict(enabled=True,rev="profile"))
            for started in range(3):
                checks.record(ops,checks.TRACK,"profile",started,503)
            self.assertTrue(checks.status(ops,checks.TRACK)["alarm"])
            with ops.transaction(False) as con:
                self.assertEqual([row[0] for row in con.execute("SELECT k FROM incidents WHERE active=1")],
                                 [checks.TRACK])
            ops.prune()
            name = backup25.run(ops, "database")
            with zipfile.ZipFile(backup25.directory(ops) / name) as z:
                file = z.extract("operations.sqlite", base / "backup")
            with contextlib.closing(sqlite3.connect(file)) as dst:
                self.assertEqual(
                    ops.decode(dst.execute("SELECT v FROM kv WHERE k='state'").fetchone()[0]),
                    dict(updated=True),
                )
            self.assertEqual(old.get("state")["progress"], 101.8)
        with self.assertRaises(ValueError):
            Operations(old.root, key)
