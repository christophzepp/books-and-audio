"""Private, synthetic Lidarr catalogues with no server access."""
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import music_catalog43 as catalog
import music_orphans40
from music_audio import Review
from music_match43 import Catalog

CANARY = 'test-secret-field-should-never-be-exported'


class Export(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.source = base / 'Lidarr Daten' / 'Lidarr #1?.db'
        self.out = base / 'private' / 'Katalog %1.sqlite'
        self.source.parent.mkdir()
        self.out.parent.mkdir()
        with closing(sqlite3.connect(self.source)) as db:
            db.execute('CREATE TABLE Config(Name, Value)')
            db.execute("INSERT INTO Config VALUES ('ApiKey', ?)", (CANARY,))
            for table, names in catalog.FIELDS.items():
                fields = names.split()
                db.execute('CREATE TABLE ' + table + '(' + ','.join(fields) + ',HiddenSecret)')
                if table == 'TrackFiles':
                    continue  # An empty library may nevertheless have monitored releases.
                data = {'Title': table, 'Name': 'Singer', 'AlbumType':'Album', 'Status': 'Official',
                        'SecondaryTypes': '[]', 'Duration': 123000, 'TrackFileId': 0}
                values = [data.get(field, 1) for field in fields] + [CANARY]
                db.execute('INSERT INTO ' + table + ' VALUES (' + ','.join('?'*len(values)) + ')', values)
            db.commit()

    def alter(self, sql):
        with closing(sqlite3.connect(self.source)) as db:
            db.executescript(sql)

    def test_only_projected_music_data_and_both_readers(self):
        before = self.source.read_bytes()
        counts = catalog.export(self.source, self.out)
        self.assertEqual(self.source.read_bytes(), before)
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.out.stat().st_nlink, 1)
        self.assertNotIn(CANARY.encode(), self.out.read_bytes())
        self.assertEqual(counts, {name: int(name!='TrackFiles') for name in catalog.FIELDS})
        with closing(sqlite3.connect(self.out)) as db:
            tables = {name for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertEqual(tables, set(catalog.FIELDS))
            for table, names in catalog.FIELDS.items():
                fields = [row[1] for row in db.execute('PRAGMA table_info('+table+')')]
                self.assertEqual(fields, names.split())
        with closing(sqlite3.connect(':memory:')) as idx:
            self.assertEqual(music_orphans40.build(idx, self.out, '/music'), 1)
        with Catalog(self.out) as live:
            self.assertTrue(live.ready)
            self.assertIn('singer', live.artists)
            self.assertEqual(live.tracks, 'Tracks')
            self.assertEqual(live.releases, 'AlbumReleases')

    def test_consistent_snapshot_during_wal_commits(self):
        original = catalog._validate_source
        with closing(sqlite3.connect(self.source)) as writer:
            self.assertEqual(writer.execute('PRAGMA journal_mode=WAL').fetchone()[0], 'wal')
            writer.execute("UPDATE Tracks SET Title='latest committed'")
            writer.commit()
            def simultaneous(db):
                original(db)
                writer.execute("UPDATE Tracks SET Title='newer song'")
                writer.execute("UPDATE Albums SET Title='newer album'")
                writer.commit()
            with patch.object(catalog, '_validate_source', side_effect=simultaneous):
                catalog.export(self.source, self.out)
            self.assertEqual(writer.execute('SELECT Title FROM Tracks').fetchone()[0], 'newer song')
        with closing(sqlite3.connect(self.out)) as db:
            self.assertEqual(db.execute('SELECT Title FROM Tracks').fetchone()[0], 'latest committed')
            self.assertEqual(db.execute('SELECT Title FROM Albums').fetchone()[0], 'Albums')

    def test_view_cannot_export_secrets(self):
        self.alter('ALTER TABLE Tracks RENAME TO Originals; CREATE VIEW Tracks AS SELECT * FROM Originals;')
        with self.assertRaises(Review):
            catalog.export(self.source, self.out)
        self.assertFalse(list(self.out.parent.iterdir()))

    def test_computed_field_is_not_an_original_value(self):
        self.alter('ALTER TABLE Artists RENAME COLUMN Path TO OldPath; '
                   'ALTER TABLE Artists ADD COLUMN Path TEXT AS (HiddenSecret) VIRTUAL;')
        with self.assertRaises(Review):
            catalog.export(self.source, self.out)
        self.assertFalse(list(self.out.parent.iterdir()))

    def test_no_partial_output_on_missing_table(self):
        self.alter('DROP TABLE TrackFiles')
        with self.assertRaises(Review):
            catalog.export(self.source, self.out)
        self.assertFalse(list(self.out.parent.iterdir()))

    def test_empty_editions_hold_entire_catalogue(self):
        self.alter('DELETE FROM AlbumReleases')
        with self.assertRaises(Review):
            catalog.export(self.source, self.out)
        self.assertFalse(list(self.out.parent.iterdir()))

    def test_duplicate_primary_keys_fail_closed(self):
        self.alter('INSERT INTO Tracks SELECT * FROM Tracks')
        with self.assertRaises(sqlite3.IntegrityError):
            catalog.export(self.source, self.out)
        self.assertFalse(list(self.out.parent.iterdir()))

    def test_no_reuse_of_existing_output_or_sqlite_sidecars(self):
        for suffix in ('', '-journal', '-wal', '-shm'):
            with self.subTest(suffix=suffix):
                prior = Path(str(self.out)+suffix)
                prior.write_text('prior file')
                with self.assertRaises(Review):
                    catalog.export(self.source, self.out)
                self.assertEqual(prior.read_text(), 'prior file')
                prior.unlink()

    def test_never_replace_file_published_concurrently(self):
        link = os.link
        def competing_link(source, destination):
            self.out.write_text('other export')
            link(source, destination)
        with patch.object(os, 'link', side_effect=competing_link), self.assertRaises(FileExistsError):
            catalog.export(self.source, self.out)
        self.assertEqual(self.out.read_text(), 'other export')
        self.assertEqual(list(self.out.parent.iterdir()), [self.out])

    def test_separate_locations_no_links(self):
        with self.assertRaises(Review):
            catalog.export(self.source, self.source.parent/'snapshot')
        alias = self.source.parent / 'alias'
        alias.symlink_to(self.source)
        with self.assertRaises(Review):
            catalog.export(alias, self.out)
        self.out.symlink_to(self.out.parent/'missing')
        with self.assertRaises(Review):
            catalog.export(self.source, self.out)
        self.assertTrue(self.out.is_symlink())
