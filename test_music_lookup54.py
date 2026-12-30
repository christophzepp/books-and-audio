"""Lidarr catalogue lookup with real SQLite reads and an offline HTTP fixture."""
from copy import deepcopy
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import music22
import music_catalog43
import music_discovery
import music_discovery53
import music_lookup54 as lookup
from music_audio import Review
from music_lidarr import Lidarr
import test_music_discovery53 as fixture


class API(Lidarr):
    def __init__(self):
        self.rows = {}
        self.reads = []

    def get(self, route, **params):
        self.reads.append((route, params))
        result = self.rows[route]
        return result() if callable(result) else deepcopy(result)


class Lookup(unittest.TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = tmp/'source'
        self.root.mkdir()
        self.library = tmp/'music'
        self.library.mkdir()
        self.file = self.root/'lidarr.db'
        self.enterContext(patch.object(lookup, 'ROOT', self.root))
        self.enterContext(patch.object(os, 'statvfs', return_value=SimpleNamespace(f_flag=os.ST_RDONLY)))
        self.enterContext(patch.object(music22, 'LIBRARY', self.library))
        self.api = API()
        self.cfg = dict(library='/data/music', protected_tags=[4])
        self.artist = dict(id=14, artistName='Gruppe', foreignArtistId=fixture.ARTIST,
                           qualityProfileId=2, metadataProfileId=8, monitored=True,
                           monitorNewItems='all', path='/data/music/Gruppe', tags=[5])
        self.api.rows['artist/14'] = self.artist
        self.row = dict(known=[14, 'Gruppe'], artist='Gruppe', title='Album',
                        mbid=fixture.ARTIST, gid=fixture.GROUP, ver=fixture.RELEASE,
                        tid=fixture.TRACK, rec=fixture.RECORDING, proof53={})
        self.writer = self.enterContext(closing(sqlite3.connect(self.file, isolation_level=None)))
        for table, names in music_catalog43.FIELDS.items():
            self.sql(f'CREATE TABLE {table} (' + ','.join(names.split()) + ',Private)')
        self.insert(self.artist)

    def sql(self, stmt, *args):
        return self.writer.execute(stmt, args)

    def insert(self, artist):
        self.sql("INSERT INTO ArtistMetadata(Id,ForeignArtistId,Name,Private) VALUES(?,?,?,'private-field')",
                 artist['id'], artist['foreignArtistId'], artist['artistName'])
        self.sql("""INSERT INTO Artists(Id,ArtistMetadataId,Path,Tags,QualityProfileId,MetadataProfileId)
                 VALUES(?,?,?,?,?,?)""", artist['id'], artist['id'], artist['path'], json.dumps(artist['tags']),
                 artist['qualityProfileId'], artist['metadataProfileId'])

    def vacant(self):
        return music_discovery53._vacant(self.api, self.cfg, self.row)

    def test_api_only_on_missing_mount_and_no_duplicate_reads_for_gui(self):
        self.api.rows.update({
            'album/lookup': [fixture.Lidarr().album], 'rootfolder': [dict(path='/data/music')],
            'importlistexclusion': [], 'artist': [self.artist], 'album': [], 'track': []})
        before = self.file.read_bytes()
        p = dict(kind='album', term='lidarr:'+fixture.GROUP, id=fixture.GROUP)
        local = music_discovery.lidarr_preview(self.api, self.cfg, p)
        self.assertEqual(self.vacant(), music_discovery53._fields(self.artist))
        self.assertEqual(before, self.file.read_bytes())
        calls = [r for r, _ in self.api.reads]
        self.assertEqual(calls.count('artist/14'), 2)
        self.assertFalse(set(calls) & {'artist', 'album', 'track'})
        with patch.object(lookup, 'ROOT', self.root/'absent'):
            self.assertEqual(music_discovery.lidarr_preview(self.api, self.cfg, p), local)
            self.assertEqual(self.vacant(), music_discovery53._fields(self.artist))
            self.assertEqual([r for r, _ in self.api.reads][-3:], ['artist', 'album', 'track'])

    def test_compact_projection_and_live_target_protection(self):
        guest = dict(self.artist, id=99, artistName='Gast', foreignArtistId=fixture.uuid(99),
                     path='/data/music/Gast', tags=[4])
        self.insert(guest)
        self.api.rows['artist/99'] = guest
        self.row['proof53']['track_mbid'] = guest['foreignArtistId']
        self.assertRaisesRegex(Review, 'geschützt', self.vacant)
        self.assertEqual([r for r, _ in self.api.reads], ['artist/14', 'artist/99'])
        self.artist['tags'] = [7]
        self.assertRaisesRegex(Review, 'Profil', self.vacant)
        self.artist['tags'] = [5]
        view = lookup.select(self.api, {fixture.ARTIST})
        self.assertNotIn('private-field', repr(view))
        self.assertEqual(view.artists[0]['monitorNewItems'], 'all')
        self.assertNotIn('monitorNewItems', view.artists[1])

    def test_collision_any_edition_any_artist_even_when_offline(self):
        self.sql('INSERT INTO Albums(Id,Title,ArtistMetadataId,ForeignAlbumId) VALUES(9,?,?,?)',
                 'Sammlung', 17, fixture.uuid(20))
        self.sql('INSERT INTO AlbumReleases(Id,AlbumId,ForeignReleaseId,Monitored) VALUES(10,9,?,0)',
                 fixture.RELEASE)
        self.assertRaisesRegex(Review, 'Ausgabe', self.vacant)
        self.sql('UPDATE AlbumReleases SET ForeignReleaseId=?', fixture.uuid(50))
        self.sql('INSERT INTO Tracks(AlbumReleaseId,ForeignTrackId,ForeignRecordingId,TrackFileId) VALUES(10,?,?,0)',
                 fixture.TRACK, fixture.uuid(30))
        self.assertRaisesRegex(Review, 'Titelposition', self.vacant)
        self.sql('UPDATE Tracks SET ForeignTrackId=?,ForeignRecordingId=?,TrackFileId=29',
                 fixture.uuid(35), fixture.RECORDING)
        self.assertRaisesRegex(Review, 'Aufnahme', self.vacant)
        self.sql('UPDATE Tracks SET TrackFileId=0')
        self.assertEqual(self.vacant()['id'], 14)
        self.sql('UPDATE Albums SET ArtistMetadataId=14, Title=?', 'Al bum')
        self.assertRaisesRegex(Review, 'Albumname', self.vacant)

    def test_duplicate_path_name_and_changed_profile(self):
        other = dict(self.artist, id=22, artistName='Andere', foreignArtistId=fixture.uuid(22))
        self.insert(other)
        self.assertRaisesRegex(Review, 'vergeben', self.vacant)
        self.sql('UPDATE Artists SET Path=? WHERE Id=22', '/data/music/Andere')
        self.sql('UPDATE ArtistMetadata SET Name=? WHERE Id=22', 'GRÜPPE')
        self.assertRaisesRegex(Review, 'vergeben', self.vacant)
        self.sql('UPDATE ArtistMetadata SET Name=? WHERE Id=22', 'Andere')
        self.sql('UPDATE Artists SET QualityProfileId=9 WHERE Id=14')
        self.assertRaisesRegex(Review, 'Profil', self.vacant)

    def test_mount_or_source_integrity_failure_never_uses_http_fallback(self):
        with patch.object(os, 'statvfs', return_value=SimpleNamespace(f_flag=0)):
            self.assertRaises(Review, self.vacant)
        link = self.root/'lidarr.db-wal'
        link.symlink_to(self.file)
        self.assertRaises(Review, self.vacant)
        link.unlink()
        self.sql('ALTER TABLE Artists RENAME TO Originals')
        self.sql('CREATE VIEW Artists AS SELECT * FROM Originals')
        self.assertRaises(Review, self.vacant)
        self.writer.close()
        self.file.rename(self.root/'alt.db')
        self.assertRaises(Review, self.vacant)
        self.file.symlink_to(self.root/'alt.db')
        self.assertRaises(Review, self.vacant)
        self.assertFalse(self.api.reads)

    def test_missing_join_and_duplicate_ids_rejected(self):
        self.sql('INSERT INTO Artists SELECT * FROM Artists')
        self.assertRaisesRegex(Review, 'Künstler', self.vacant)
        self.sql('DELETE FROM ArtistMetadata')
        self.assertRaisesRegex(Review, 'Künstler', self.vacant)

    def test_committed_wal_and_concurrent_write_detected(self):
        self.assertEqual(self.sql('PRAGMA journal_mode=WAL').fetchone()[0], 'wal')
        self.sql('INSERT INTO Tracks(ForeignRecordingId,TrackFileId) VALUES(?,9)', fixture.RECORDING)
        self.assertRaisesRegex(Review, 'Aufnahme', self.vacant)
        self.sql('UPDATE Tracks SET TrackFileId=0')
        self.assertEqual(self.vacant()['id'], 14)
        def during_live_check():
            self.sql('UPDATE Tracks SET TrackFileId=42')
            return deepcopy(self.artist)
        self.api.rows['artist/14'] = during_live_check
        self.assertRaisesRegex(Review, 'Aufnahme', self.vacant)

    def test_new_artist_checked_against_live_catalogue_and_expiry(self):
        self.row.update(known=None, mbid=fixture.uuid(37), artist='Neue Band')
        self.assertIsNone(self.vacant())
        self.assertEqual(self.api.reads, [('artist/14', {})])
        with patch.object(lookup.time, 'monotonic', side_effect=[100, 131]):
            self.assertRaisesRegex(Review, 'erneut', self.vacant)
        self.api.rows['artist/14'] = dict(self.artist, path='/data/music/Fremd')
        self.assertRaisesRegex(Review, 'Profil', self.vacant)

    def test_mp3_quality_rejected_before_preview_or_added_album(self):
        harness = fixture.Add()
        self.addCleanup(harness.doCleanups)
        harness.setUp()
        # Structurally framed 40 kbit/s MPEG-2 at 24 kHz with the correct
        # identity and duration. No media or external service is involved.
        tags = fixture.WAVE(harness.source).tags
        harness.source = harness.source.with_suffix('.mp3')
        harness.source.write_bytes((bytes.fromhex('fff35400') + bytes(116)) * 458)
        from mutagen.id3 import ID3
        id3 = ID3()
        for frame in tags.values():
            id3.add(frame)
        id3.save(harness.source)
        harness.row.update(source=harness.source.name, stamp=fixture.stamp(harness.source.stat()),
                           sha=fixture.sha256_file(harness.source))
        with patch.object(harness.api, 'get', side_effect=AssertionError('unexpected catalogue read')):
            self.assertRaisesRegex(Review, 'MP3-Qualität', harness.submit)
        self.assertFalse(harness.api.writes)

    def test_never_reuse_preview_snapshot_on_approval(self):
        # Exercise the actual archive preview and its confirmation with a new
        # collision appearing between the two independent calls.
        harness = fixture.Add()
        self.addCleanup(harness.doCleanups)
        harness.setUp()
        harness.api.rows['artist/14'] = self.artist
        harness.api.rows.pop('artist')
        harness.api.rows.pop('album')
        harness.api.rows.pop('track')
        preview = harness.submit()
        self.sql('INSERT INTO Tracks(ForeignTrackId,TrackFileId) VALUES(?,0)', fixture.TRACK)
        self.assertRaisesRegex(Review, 'Titelposition', harness.submit, preview['approve'])
        self.assertFalse(harness.api.writes)


if __name__ == '__main__':
    unittest.main()
