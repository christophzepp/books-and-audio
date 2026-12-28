"""Model the PostgreSQL context-manager contract using the real pgmodules31 adapter."""
import contextlib
import sqlite3
import unittest

import music22
import music_blocks32 as blocks
import pgmodules31


class Transaction(unittest.TestCase):
    def test_exactly_one_write_transaction_for_each_backend(self):
        for pg in (False, True):
            with self.subTest(postgresql=pg), contextlib.closing(sqlite3.connect(":memory:", isolation_level=None)) as con:
                db = music22.Store(con)
                db.config["url"] = "https://lidarr.invalid"
                statements = []
                con.set_trace_callback(statements.append)
                if pg:
                    # Run the adapter's own enter/exit code, backing its SQL with SQLite.
                    class Bridge(pgmodules31.Database):
                        def __init__(self):
                            pass
                        def execute(self, query, args=()):
                            return con.execute(query, args)
                        in_transaction = property(lambda self:con.in_transaction)
                        commit = lambda self:con.commit()
                        rollback = lambda self:con.rollback()
                    db.db = Bridge()
                job = dict(id="fixture", row={"id":5},status="review")
                claim = dict(queue=5,artist=1,album=2,indexer="test",kind="Infohash",client="test",title="demo")
                blocks.add(db, job, claim, 100, "test")
                entry = blocks.public(db)[0]
                self.assertEqual(len(blocks.active(db)),1)
                blocks.unblock(db,dict(entry,confirm=True))
                self.assertEqual(blocks.active(db),{})
                self.assertEqual(statements.count("BEGIN IMMEDIATE"),2)
                self.assertEqual(statements.count("COMMIT"),2)
