"""Beta 71. Synthetic settings, archive reconstruction and source isolation."""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile
from cryptography.fernet import Fernet

import admin_store
import backup25
from operations22 import Operations
import podcast27
import test_connection_manager
import test_folder_manager
import test_maintenance_settings


class Archive(unittest.TestCase):
    def fixture(self, cls):
        case = cls()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def storage(self, root=None, key=None):
        root = root or Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, BA22_STATE=str(root),ADMIN_STATE_DIR=str(root),
                          SERIES_STATE=str(root/"series-status")))
        key = key or Fernet.generate_key()
        (root/"key").write_bytes(key)
        self.store = admin_store.AdminStore(root,root/"key")
        self.ops = Operations(root/"ops",key)
        self.root = root
        return self.ops

    def changes(self,name):
        preview = backup25.simulate(self.ops,name)
        self.assertNotIn("SECRET",str(preview))
        return {k:[r["name"] for r in preview[k] if r["state"]!="unverändert"]
                for k in ("diff","approvals","connections")}

    def test_schedule_independent_of_host(self):
        x = self.fixture(test_maintenance_settings.ScheduleTests)
        ops = self.storage(x.root)
        ops.put("schedule",dict(interval=30,start="22:00"))
        old = backup25.run(ops,"settings")
        x.schedule.update(dict(expected_revision=0,changes=dict(interval_seconds=1800,series_enabled=True,
                                                                series_interval_seconds=7200)))
        self.assertEqual(self.changes(old)["diff"],["sync/maintenance-schedule.json"])
        ops.put("schedule",dict(interval=45,start="23:00"))
        self.assertEqual(self.changes(old)["diff"],["sync/maintenance-schedule.json","system/schedule"])
        self.assertEqual(x.schedule.public()["values"]["interval_seconds"],1800)

    def test_folders_and_routes_are_opaque(self):
        x = self.fixture(test_folder_manager.FolderTests)
        self.addCleanup(x.tearDown)
        ops = self.storage(x.state)
        old = backup25.run(ops,"settings")
        x.create()
        podcast27._put(self.store,podcast27.ROUTES,{podcast27.scope_key(x.config):["SECRET-route"]})
        self.assertEqual(self.changes(old)["approvals"],
                         ["control/admin.sqlite/podcast27.routes","control/folders.json"])
        first,second = [ops.decode((backup25.directory(ops)/backup25.run(ops,"settings")).read_bytes())
                        for _ in range(2)]
        self.assertNotEqual(first["approvals"],second["approvals"])
        self.assertNotIn("SECRET",str(first))
        self.assertNotIn("Weitere E-Books",str(first))
        self.assertEqual(podcast27.approved(self.store,x.config),["SECRET-route"])

    def test_profiles_skip_rotating_runtime_and_credential_reencrypt(self):
        x = self.fixture(test_connection_manager.ConnectionTests)
        x.seed()
        ops = self.storage(x.root,x.key)
        profile = dict(secret="SECRET",url="https://invalid.local",interval=300,enabled=True)
        podcast27._put(self.store,"podcast27.rpodder",profile)
        old = backup25.run(ops,"settings")
        podcast27._put(self.store,"podcast27.rpodder",dict(profile,last=456,checked=999,healthy=True))
        self.assertEqual(self.changes(old)["connections"],[])
        x.create_bo()
        self.assertEqual(self.changes(old)["connections"],["control/connections.enc"])
        podcast27._put(self.store,"podcast27.rpodder",dict(profile,secret="CHANGED-SECRET"))
        self.assertEqual(self.changes(old)["connections"],
                         ["control/admin.sqlite/podcast27.rpodder","control/connections.enc"])
        current = backup25.run(ops,"settings")
        doc = ops.decode((backup25.directory(ops)/current).read_bytes())
        self.assertNotIn("SECRET",str(doc))
        self.assertNotIn("second-bo",str(doc))

    def test_isolated_restore_covers_wal_without_replaying_admin_grants(self):
        ops = self.storage()
        name = "podcast27.routes"
        with sqlite3.connect(self.store.path) as db:
            self.addCleanup(db.close)
            db.execute("PRAGMA journal_mode=WAL")
            podcast27._put(self.store,name,{"user":["SECRET-first"]})
            (self.root/"series-status").mkdir()
            for source in (self.root/"series-status"/"imports.sqlite",ops.root/"intake46.sqlite",
                           self.store.control/"media-kernel-activity.sqlite"):
                con = sqlite3.connect(source)
                con.execute("CREATE TABLE sample(i INTEGER)")
                con.close()
            path = backup25.directory(ops)/backup25.run(ops,"database")
            podcast27._put(self.store,name,{"user":["SECRET-current"]})
            with ZipFile(path) as archive:
                manifest = json.loads(archive.read("manifest.json"))
                self.assertIn("control/admin.sqlite",archive.namelist())
                self.assertNotIn("key",archive.namelist())
                self.assertEqual(len([s for s in archive.namelist() if s.endswith("admin.sqlite")]),1)
                restored = self.root/"isolated.sqlite"
                restored.write_bytes(archive.read("control/admin.sqlite"))
            backup25.verify71(path,manifest)
            self.assertEqual(podcast27._get(self.store,name),{"user":["SECRET-current"]})
            with sqlite3.connect(restored) as isolated:
                self.addCleanup(isolated.close)
                val = isolated.execute("SELECT value FROM settings WHERE key=?", (name,)).fetchone()[0]
                self.assertEqual(self.store.decode(val),{"user":["SECRET-first"]})
        report = backup25.status(ops)["database71"]
        self.assertTrue(report["verified"])
        self.assertEqual({row["name"] for row in report["databases"] if row["included"]},
                         {"operations.sqlite","control/admin.sqlite","series-status/imports.sqlite",
                          "control/media-kernel-activity.sqlite","intake46.sqlite"})
        for label in ("Tracking","Private Aufgaben","Schlüssel","LiveTV"):
            self.assertIn(label,str(report["external"]))
        self.assertNotIn("SECRET",str(report))
        self.assertNotIn(str(self.root),str(report))

    def test_corrupt_archive_never_replaces_valid_predecessor(self):
        ops = self.storage()
        ops.put("backup25",dict(backup25.DEFAULT,retain=1))
        first = backup25.run(ops,"database")
        with patch.object(backup25,"verify71",side_effect=ValueError("broken")), self.assertRaises(ValueError):
            backup25.run(ops,"database")
        self.assertEqual([p.name for p in backup25.files(ops,"database")],[first])
        malformed = self.root/"bad.zip"
        raw = b"not a database"*100
        for expected_hash in ("0"*64,hashlib.sha256(raw).hexdigest()):
            manifest = dict(version=1,databases={"operations.sqlite":expected_hash})
            with ZipFile(malformed,"w") as archive:
                archive.writestr("manifest.json",json.dumps(manifest))
                archive.writestr("operations.sqlite",raw)
            with self.assertRaises((ValueError,sqlite3.Error)):
                backup25.verify71(malformed,manifest)

    def test_legacy_and_symlinks_fail_closed(self):
        ops = self.storage()
        old = backup25.directory(ops)/"ba-database-20260101T000000Z-000000000000.zip"
        with ZipFile(old,"w") as archive:
            archive.writestr("manifest.json",json.dumps(dict(version=1,databases={"operations.sqlite":"0"*64})))
            archive.writestr("operations.sqlite",b"old")
        report = backup25.status(ops)["database71"]
        self.assertFalse(report["verified"])
        self.assertEqual([r["name"] for r in report["databases"] if not r["included"]],["control/admin.sqlite"])
        alias = self.store.control/"folders.json"
        alias.symlink_to(self.root/"key")
        with self.assertRaises((ValueError,OSError)):
            backup25.run(ops,"settings")
        self.assertFalse(backup25.files(ops,"settings"))
