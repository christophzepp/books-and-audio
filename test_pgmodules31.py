import os
import sqlite3
import subprocess
import tempfile
import unittest
import zipfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet

import pgmodules31 as provider
import postgres25
from operations22 import Operations


class ModuleStores(unittest.TestCase):
    def test_schemas(self):
        for kind, n in zip(provider.SOURCES, [13, 19, 6, 3]):
            self.assertEqual(len(provider.model(kind)[1]), n)

    def test_no_fallback(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, clear=True):
            path = Path(root) / "music.sqlite"
            (path.parent / provider.MARKER).touch()
            with self.assertRaises(ValueError):
                provider.open_db(path)
            self.assertFalse(path.exists())

    @unittest.skipUnless(os.getenv("BA_TEST_PGBIN"), "Temporary local PostgreSQL")
    def test_full_migration(self):
        import ai22
        import backup25
        import care24_logs
        import discovery23_index
        import discovery25_history
        import music22
        import music_care
        import reports22
        import series22

        pg = Path(os.environ["BA_TEST_PGBIN"])
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)

        def run(tool, *flags):
            subprocess.run(
                [pg / tool, "-D", base / "data", *flags], check=True, timeout=30, stdout=subprocess.DEVNULL
            )

        run("initdb", "-U", "postgres", "-A", "trust", "--no-locale", "-E", "UTF8")
        run("pg_ctl", "-l", str(base / "pg.log"), "-o", f"-k {base} -h '' -p 54832", "-w", "start")
        self.addCleanup(run, "pg_ctl", "-m", "fast", "-w", "stop")
        key = Fernet.generate_key()
        old = Operations(base / "app", key)
        ctx = {"root": old.root}
        with music22.database(ctx) as db:
            db.put("config", {"enabled": False})
            db.put("audio-entry:one", {"status": "inspected"})
            care24_logs.init(db)
            db.db.execute("INSERT INTO queue_segments24(id,opened) VALUES (10,109)")
            db.db.execute("DELETE FROM queue_segments24")
            db.save({"id": "one", "row": {"title": "März"}}, "review", "ok")
        with ai22.database(ctx) as db:
            ai22.save(db, "task", {"budget": 1})
        with music_care.database(ctx) as db:
            db.execute("INSERT INTO profiles VALUES('lidarr','encrypted')")
        with series22.database(ctx) as db:
            series22.put(db, "sample", {"kind": "Reihe"})
            series22.log(db, "ok", "demo")
        dsn = base / "dsn"
        dsn.write_text(f"host={base} dbname=postgres port=54832 user=postgres")
        with patch.dict(os.environ, {postgres25.ENV: str(dsn)}):
            postgres25.create(old, True)
            ops = Operations(old.root, key)
            provider.migrate(ops)
            marker = old.root / provider.MARKER
            original = marker.read_bytes()
            marker.unlink()
            with self.assertRaisesRegex(ValueError, "Modulschemata"):
                Operations(old.root, key)
            marker.write_bytes(b"0" * 64)
            with self.assertRaisesRegex(ValueError, "anderen Instanz"):
                Operations(old.root, key)
            marker.write_bytes(original)
            ops = Operations(old.root, key)
            with self.assertRaises(ValueError):
                provider.migrate(ops)
            with music22.database(ctx) as db:
                self.assertEqual(db.get("config"), {"enabled": False})
                self.assertEqual(list(db.jobs(limit=-1))[0]["id"], "one")
                db.put("imports23_page:123:1", {"sample": "page"})
                self.assertEqual(
                    db.db.execute(
                        "SELECT CAST(substr(k,instr(k,':')+1) AS INTEGER) FROM meta WHERE k GLOB 'imports23_page:*'"
                    ).fetchone()[0],
                    123,
                )
                for batch in (True, False):
                    db.db.execute("SAVEPOINT missing_page")
                    with self.assertRaises(sqlite3.IntegrityError):
                        if batch:
                            db.db.executemany(
                                "INSERT INTO imports23_wanted VALUES(?,?,?,?)", [(1, 1, 1, 1)] * 2
                            )
                        else:
                            db.db.execute("INSERT INTO imports23_wanted VALUES(1,1,1,1)")
                            db.db.execute("INSERT INTO imports23_wanted VALUES(1,1,1,1)")
                    db.db.execute("ROLLBACK TO missing_page")
                    db.db.execute("RELEASE missing_page")
                    self.assertFalse(db.db.in_transaction)
                    self.assertEqual(db.db.execute("SELECT COUNT(*) FROM imports23_wanted").fetchone()[0], 0)
                # Exercise the actual module writers, not just SQL translation.
                import discovery23_lists as lists
                import discovery24 as studio

                current = studio.state(db)
                updated = studio.handle(
                    db, None, ctx, "save", {"revision": current["revision"], "config": current["config"]}
                )
                self.assertFalse(updated["changed"])
                self.assertEqual(db.get("radio24"), [])
                lists.persist(db, {"mix": {"at": 300, "hours": 1}})
                self.assertEqual(db.get(lists.NEXT), 3900)
                self.assertFalse(db.db.in_transaction)
                with self.assertRaisesRegex(RuntimeError, "test-rollback"):
                    with db.db:
                        db.db.execute("BEGIN IMMEDIATE")
                        db.put(lists.NEXT, 5000)
                        raise RuntimeError("test-rollback")
                self.assertEqual(db.get(lists.NEXT), 3900)
                with self.assertRaisesRegex(ValueError, "Verschachtelte"):
                    with db.db:
                        db.put(lists.NEXT, 5000)
                        db.db.execute("BEGIN IMMEDIATE")
                self.assertEqual(db.get(lists.NEXT), 3900)
                with self.assertRaisesRegex(ValueError, "Verschachtelte"):
                    with db.db:
                        db.db.execute("BEGIN IMMEDIATE")
                        db.db.execute("BEGIN IMMEDIATE")
                self.assertFalse(db.db.in_transaction)
                with self.assertRaisesRegex(RuntimeError, "test-rollback"):
                    with db.db:
                        db.db.executemany("INSERT INTO meta VALUES (?,?)", [("rollback34", "0")])
                        raise RuntimeError("test-rollback")
                self.assertIsNone(db.get("rollback34"))

                # The sampler uses one index pass and bounded proof reads on both databases.
                import discovery25_samples as sampler

                item = dict(
                    id="a" * 32,
                    status="inspected",
                    ext=".flac",
                    hash="d" * 64,
                    proof=dict(tags=dict(artist="Demo", title="A"), pcm="b" * 64),
                )
                db.put("audio-entry:" + item["id"], item)
                found = sampler._local(db, [{"artist": "DEMO"}], {})
                self.assertEqual(found[0]["preview"], "/api/care-audio/" + item["id"])
                db.db.execute("DELETE FROM meta WHERE k=?", ("audio-entry:" + item["id"],))
                from imports25_journal import mirror

                mirror(db, "automated.sqlite")
                self.assertTrue((old.root / "decisions25" / "automated.sqlite").is_file())
                db.put("imports25.backup:mapper-backup-A", {"test": True})
                self.assertEqual(
                    len(
                        db.db.execute(
                            "SELECT k,v FROM meta WHERE k GLOB 'imports25.backup:mapper-backup-*'"
                        ).fetchall()
                    ),
                    1,
                )
                self.assertEqual(
                    len(db.db.execute("SELECT k,v FROM meta WHERE k LIKE ?", ("audio-entry:%",)).fetchall()),
                    1,
                )
                db.put("config", {"enabled": True})
                db.save({"id": "one"}, "ready", "ok")
                self.assertEqual(
                    db.db.execute(
                        "SELECT COUNT(*) FROM meta WHERE k LIKE 'audio-entry:%' AND json_extract(v,'$.status')='inspected'"
                    ).fetchone()[0],
                    1,
                )
                self.assertEqual(
                    len(db.db.execute("SELECT * FROM journal ORDER BY rowid DESC LIMIT 50").fetchone()), 4
                )
                care24_logs.init(db)
                self.assertEqual(
                    db.db.execute("INSERT INTO queue_segments24(opened) VALUES (?)", (123,)).lastrowid, 11
                )
                db.db.execute("DELETE FROM queue_segments24")
                db.db.execute("BEGIN IMMEDIATE")
                db.put("config", {"wrong": True})
                db.db.rollback()
                self.assertEqual(db.get("config"), {"enabled": True})
            with ai22.database(ctx) as db:
                self.assertEqual(ai22.load(db, "task"), {"budget": 1})
                db.execute("BEGIN IMMEDIATE")
                ai22.save(db, "task", {"budget": 2})
                self.assertEqual(
                    db.execute(
                        "INSERT INTO ledger(at,status,cost) VALUES(?,?,?)", (100, "ok", 0.5)
                    ).lastrowid,
                    1,
                )
                self.assertEqual(
                    dict(
                        db.execute(
                            "SELECT task,profile,model, count(*) attempts, sum(status NOT IN ('ok','cache','running')) failures, sum(cost) cost,sum(tokens) tokens FROM ledger GROUP BY task,profile,model"
                        ).fetchone()
                    )["failures"],
                    0,
                )
            with music_care.database(ctx) as db:
                discovery23_index.schema(db)
                discovery25_history.schema(db)
                self.assertEqual(
                    db.execute("SELECT payload FROM profiles WHERE service=?", ("lidarr",)).fetchone()[0],
                    "encrypted",
                )
                db.execute("INSERT OR REPLACE INTO samples VALUES(?,?,?,?,?,?)", ("a", "s", "d", 2, 3, 2**44))
            with series22.database(ctx) as db:
                self.assertEqual(series22.get(db, "sample"), {"kind": "Reihe"})
                series22.put(db, "sample", {"kind": "Neu"})
                series22.save(db,dict(id="123",series="Serie",title="Folge 1",fileCount=0,
                                      book={"seriesNumber":"1"},source="/media/Serie/1"))
            import media69
            self.assertEqual([x["evidence"]["code"] for x in media69._series(ops.root / "series22.sqlite")],
                             ["series_empty"])
            self.assertIn("0.5", reports22.metrics(ops.root, 0, 500))
            self.assertTrue(backup25.export(ops)["music/config"]["enabled"])
            dest = base / "snapshot.zip"
            backup25.database(ops, dest)
            with zipfile.ZipFile(dest) as z:
                self.assertTrue(all(k + ".sqlite" in z.namelist() for k in provider.SOURCES))
                restore = z.extract("music.sqlite", base / "sqlite")
            with closing(sqlite3.connect(restore)) as db:
                self.assertEqual(music22.Store(db).get("config"), {"enabled": True})
                self.assertEqual(db.execute("INSERT INTO queue_segments24(opened) VALUES(124)").lastrowid, 12)
            with closing(sqlite3.connect(old.root / "music.sqlite")) as db:
                self.assertEqual(music22.Store(db).get("config"), {"enabled": False})
