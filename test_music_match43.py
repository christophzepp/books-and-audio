"""Private, synthetic catalog. No network, external media or credentials."""

import copy
import hashlib
import json
import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

import music_match43 as m
import music_orphans40 as scan
from music_audio import Review


def uid(n):
    return str(UUID(int=n))


SCHEMA = """
CREATE TABLE ArtistMetadata(Id, Name, ForeignArtistId);
CREATE TABLE Artists(Id, ArtistMetadataId, Monitored);
CREATE TABLE Albums(Id, ArtistMetadataId, ForeignAlbumId, Title, AlbumType, SecondaryTypes, Monitored);
CREATE TABLE AlbumReleases(Id, AlbumId, ForeignReleaseId, Title, Status, TrackCount, Monitored);
CREATE TABLE Tracks(Id, ArtistMetadataId, AlbumReleaseId, ForeignTrackId, ForeignRecordingId,
                    Title, MediumNumber, TrackNumber, Duration, TrackFileId);
CREATE TABLE TrackFiles(Id,AlbumId,Path,Size);
"""


def source(album='Morning - Light WEB', title="Can't wait", track='01/01', **kw):
    tags = dict.fromkeys(scan.TAGS, '')
    tags.update(artist='Artist', title=title, album=album, tracknumber=track)
    tags.update(kw)
    return {'path': 'Set/01.flac', 'action': 'unmatched', 'ms': 181500, 'tags': tags}


class Matching(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.path = self.home / 'music.sqlite'
        self.db = sqlite3.connect(self.path, isolation_level=None)
        self.addCleanup(self.db.close)
        self.db.executescript(SCHEMA)
        self.db.execute('INSERT INTO ArtistMetadata VALUES(50,?,?)', ('Artist', uid(50)))
        self.db.execute('INSERT INTO Artists VALUES(70,50,1)')
        self.album()
        self.edition()
        self.track()

    def album(self, number=10, title='Morning / Light'):
        self.db.execute("INSERT INTO Albums VALUES(?,50,?,?,'Album','[]',1)", (number, uid(number), title))

    def edition(self, number=11, album=10, title='Morning / Light', active=1, count=1):
        self.db.execute(
            "INSERT INTO AlbumReleases VALUES(?,?,?,?,'Official',?,?)",
            (number, album, uid(number), title, count, active),
        )

    def track(self, number=12, edition=11, position=1, title='Can’t wait', disc=1):
        self.db.execute(
            'INSERT INTO Tracks VALUES(?,50,?,?,?,?,?,?,180000,0)',
            (number, edition, uid(1000 + number), uid(2000 + number), title, disc, position),
        )

    def compare(self, *files, active=()):
        doc = {'status': 'scanned', 'folder': 'Package', 'files': list(files) or [source()]}
        before = copy.deepcopy(doc)
        with m.Catalog(self.path) as reader:
            r = reader.improve(doc, {'albums': set(active)})
        self.assertEqual(doc, before)
        return r

    def denied(self, *files, status=None, **kw):
        doc = self.compare(*files, **kw)
        self.assertNotIn('candidate', {f['action'] for f in doc['files']})
        if status:
            self.assertEqual(doc['album_groups43'][0]['status'], status)
        return doc

    def test_group_matching_keeps_original_evidence_and_respects_tolerance(self):
        raw = source()
        result = self.compare(raw)
        (row,) = result['files']
        self.assertEqual(row['action'], 'candidate')
        self.assertEqual(result['album_groups43'][0]['promoted'], 1)
        self.assertEqual(row['tags'], raw['tags'])
        target = row['target']
        self.assertEqual(target['recording'], uid(2012))
        self.assertTrue(scan.compatible(row['tags'], 181500, target, 1500))
        self.assertFalse(scan.compatible(row['tags'], 181500, target, 1499))
        self.assertFalse(scan.compatible(row['tags'], 182001, target, 5000))
        self.assertFalse(scan.compatible(dict(row['tags'], title="Can't wait (Live)"), 180000, target, 2000))
        self.assertFalse(scan.compatible(dict(row['tags'], musicbrainz_trackid=uid(999)), 180000, target, 2000))

    def test_bulk_scan_real_sqlite_and_guard(self):
        folder = self.home / 'incoming' / 'Collection'
        folder.mkdir(parents=True)
        a = folder / 'a.flac'
        a.write_bytes(b'fixture')
        os.utime(a, (1, 1))
        guard = self.home / 'guard'
        guard.write_text(
            json.dumps(
                {'complete': True, 'checked': time.time(), 'albums': [], 'scope': ['Collection'], 'folders': []}
            )
        )
        args = SimpleNamespace(
            guard=guard,
            root=folder.parent,
            out=self.home / 'expanded',
            catalog=self.path,
            expanded=True,
            library_prefix='/data/music',
        )
        with patch.object(scan, 'metadata', return_value=(source()['tags'], 181500)):
            report = scan.scan(args)
            self.assertEqual(report['counts'], {'scanned': 1, 'candidate': 1})
            self.assertTrue(json.loads(args.out.read_text())['files'][0]['target']['match43']['complete'])
            args.expanded = False
            args.out = self.home / 'exact'
            self.assertEqual(scan.scan(args)['counts'], {'scanned': 1, 'unmatched': 1})

    def test_mixed_packages_sibling_conflict_is_local(self):
        self.album(20, 'Day')
        self.edition(21, 20, 'Day')
        self.track(22, 21, title='B')
        first, second = source(), dict(source(album='Day', title='B'), path='Other/01.flac')
        doc = self.compare(first, second)
        self.assertEqual([x['target']['albumId'] for x in doc['files']], [10, 20])
        extra = {'path': 'Set/02.mp3', 'action': 'unreadable'}
        doc = self.compare(first, second, extra)
        self.assertEqual([x['action'] for x in doc['files']], ['blocked', 'candidate', 'unreadable'])
        self.assertEqual([x['status'] for x in doc['album_groups43']], ['blocked', 'matched'])
        doc = self.compare(first, second, active=[20])
        self.assertEqual([x['action'] for x in doc['files']], ['candidate', 'active_album'])

    def test_inactive_and_out_of_scope_folders_never_gain_candidates(self):
        doc = {'folder': 'Collection', 'status': 'scanned', 'files': [source()]}
        with m.Catalog(self.path) as reader:
            for guard in ({'active': {'collection'}, 'albums': set()}, {'scope': {'Other'}, 'albums': set()}):
                result = reader.improve(doc, guard)
                self.assertEqual(result['status'], 'active_folder')
                self.assertEqual(result['files'], [])

    def test_unicode_separators_and_artist_distinctions(self):
        self.db.execute("UPDATE ArtistMetadata SET Name='O’Neil'")
        self.db.execute("UPDATE Tracks SET Title='Café – 1986-1991'")
        row = source(artist="O'Neil", title='Cafe\u0301: 1986-1991')
        self.assertEqual(self.compare(row)['files'][0]['action'], 'candidate')
        for change in (
            {'artist': 'ONeil'},
            {'title': 'Cafe: 1986-1991'},
            {'title': 'Café: 1986 1991'},
            {'album': 'Morning - Light Remix'},
        ):
            with self.subTest(change=change):
                self.denied(dict(row, tags={**row['tags'], **change}))

    def test_do_not_strip_ambiguous_suffix(self):
        self.album(20, 'Morning Light WEB')
        self.denied(status='ambiguous')

    def test_explicit_format_suffix_must_agree_with_lidarr_type(self):
        for suffix, kind in [('-SINGLE', 'Single'), (' (EP)', 'EP'), ('[SINGLE]', 'Single')]:
            with self.subTest(suffix=suffix):
                row = source(album='Morning Light' + suffix)
                self.db.execute("UPDATE Albums SET AlbumType='Album'")
                self.denied(row)
                self.db.execute('UPDATE Albums SET AlbumType=?', (kind,))
                self.assertEqual(self.compare(row)['files'][0]['action'], 'candidate')
        self.denied(source(album='Morning Light Single'))

    def test_selected_edition_must_be_named_in_the_tags(self):
        self.db.execute("UPDATE AlbumReleases SET Title='Morning Light (Deluxe)'")
        self.denied(source(album='Morning Light'), status='edition_review')
        row = source(album='Morning Light (Deluxe)')
        (candidate,) = self.compare(row)['files']
        self.assertEqual(candidate['action'], 'candidate')
        self.assertEqual(candidate['target']['album'], 'Morning / Light')
        self.assertEqual(candidate['target']['match43']['release_title'], row['tags']['album'])
        self.assertFalse(scan.compatible(source()['tags'], 180000, candidate['target'], 2000))

    def test_edition_review_when_other_release_matches(self):
        self.db.execute('UPDATE Tracks SET Duration=210000')
        self.edition(21, active=0)
        self.track(22, 21)
        result = self.denied(status='edition_review')
        self.assertEqual(result['album_groups43'][0]['alternatives'], [21])
        self.assertEqual(result['album_groups43'][0]['release'], 11)
        self.assertEqual(result['files'][0]['action'], 'edition_review')
        self.assertNotIn('target', result['files'][0])
        self.assertEqual(self.db.execute('SELECT Id FROM AlbumReleases WHERE Monitored=1').fetchall(), [(11,)])

    def test_official_alternative_title_can_only_prompt_review(self):
        self.edition(21, title='Morning Light (Deluxe)', active=0)
        self.track(22, 21)
        self.db.executescript("""ALTER TABLE AlbumReleases ADD COLUMN Country;
            ALTER TABLE AlbumReleases ADD COLUMN Disambiguation;
            ALTER TABLE AlbumReleases ADD COLUMN ReleaseDate;
            UPDATE AlbumReleases SET ReleaseDate='1996-07-12', Country='DE', Disambiguation='Deluxe'
            WHERE Id=21;""")
        for indexed in (False, True):
            if indexed:
                self.db.execute('CREATE INDEX r ON AlbumReleases(AlbumId)')
            data = self.denied(source(album='Morning Light (Deluxe)'), status='edition_review')
            self.assertEqual(
                data['album_groups43'][0]['editions43'],
                [
                    {
                        'release': 21,
                        'mbrelease': uid(21),
                        'title': 'Morning Light (Deluxe)',
                        'tracks': 1,
                        'monitored': False,
                        'date': '1996-07-12',
                        'country': 'DE',
                        'detail': 'Deluxe',
                    }
                ],
            )

    def test_equivalent_editions_require_one_specific_edition_id(self):
        self.edition(21, active=0)
        self.track(22, 21)
        self.denied(status='ambiguous')
        self.denied(source(musicbrainz_albumid=uid(21)), status='edition_review')
        self.assertEqual(self.compare(source(musicbrainz_albumid=uid(11)))['files'][0]['action'], 'candidate')
        self.db.execute('DELETE FROM Tracks WHERE Id=22')
        self.denied(status='ambiguous')

    def test_credits_positions_and_ids_are_not_inferred(self):
        for changed in (
            {'albumartist': 'Other'},
            {'artist': 'Other'},
            {'track': ''},
            {'track': '1/2'},
            {'track': '1/0'},
            {'discnumber': '2'},
            {'discnumber': '1/2'},
            {'musicbrainz_albumid': uid(21)},
            {'musicbrainz_releasetrackid': uid(21)},
            {'musicbrainz_trackid': 'invalid'},
            {'artist': 'Artist featuring Other'},
        ):
            with self.subTest(changed=changed):
                self.denied(source(**changed))

    def test_catalog_guards_filters_recordings(self):
        for change in (
            'UPDATE Artists SET Monitored=0',
            'UPDATE Albums SET Monitored=0',
            'UPDATE AlbumReleases SET Monitored=0',
            "UPDATE AlbumReleases SET Status='Bootleg'",
            "UPDATE Albums SET SecondaryTypes='[1]'",
            'UPDATE Tracks SET ArtistMetadataId=999',
            "UPDATE Tracks SET ForeignRecordingId=''",
            'UPDATE Tracks SET TrackFileId=555',
            'UPDATE Tracks SET MediumNumber=2',
            'UPDATE ArtistMetadata SET ForeignArtistId=NULL',
            'UPDATE Albums SET ForeignAlbumId=NULL',
            'UPDATE AlbumReleases SET TrackCount=2',
        ):
            with self.subTest(change=change):
                self.db.execute('BEGIN')
                self.db.execute(change)
                self.db.commit()
                try:
                    self.denied()
                finally:
                    self.db.executescript(
                        'DELETE FROM Tracks; DELETE FROM Albums; DELETE FROM AlbumReleases;'
                        'UPDATE Artists SET Monitored=1;'
                    )
                    self.db.execute('UPDATE ArtistMetadata SET ForeignArtistId=?', (uid(50),))
                    self.album()
                    self.edition()
                    self.track()
        self.track(99, 99)
        self.db.execute('UPDATE Tracks SET TrackFileId=9,ForeignRecordingId=? WHERE Id=99', (uid(2012),))
        self.denied(status='present')

    def test_do_not_join_duplicates(self):
        self.denied(source(), dict(source(), path='Other/01.flac'))
        self.denied(source(), dict(source(album='Morning Light'), path='Other/01.flac'), status='ambiguous')
        self.denied(source(), source())
        self.denied(dict(source(), path='../1.flac'))

    def test_multidisc_requires_all_numbers(self):
        self.db.execute('UPDATE AlbumReleases SET TrackCount=2')
        self.track(13, disc=2)
        b = dict(source(discnumber='02/02'), path='CD2/01.flac')
        self.denied(source(), b)
        self.assertEqual(self.compare(source(discnumber='01/02'), b)['album_groups43'][0]['promoted'], 2)

    def test_batch_and_submit_preserve_live_vetoes(self):
        import music_batch43 as batch
        import music_orphan_apply40 as apply

        doc = self.compare()
        doc['entries'] = {'Set/01.flac': [1, 2, 1024, 3, 4, 1]}
        choices = doc['files']
        target = choices[0]['target']
        cfg = {
            'library': '/library',
            'max_tracks': 10,
            'max_mb': 30,
            'tolerance_ms': 2000,
            'formats': ['flac'],
            'exclude': [],
            'protected_tags': [777],
        }
        guard = {'active': set(), 'albums': set(), 'scope': {'Package'}}
        self.assertEqual(batch.reason(doc, choices, cfg, batch.OPTIONS, guard, self.db), '')
        disabled = dict(batch.OPTIONS, variations=False)
        self.assertEqual(batch.reason(doc, choices, cfg, disabled, guard, self.db), 'variations_off')
        track = {
            'id': 12,
            'title': 'Can’t wait',
            'duration': 180000,
            'mediumNumber': 1,
            'trackNumber': '1',
            'foreignTrackId': uid(1012),
            'foreignRecordingId': uid(2012),
            'hasFile': False,
            'trackFileId': 0,
        }
        edition = {
            'id': 11,
            'title': 'Morning / Light',
            'status': 'Official',
            'monitored': True,
            'trackCount': 1,
            'foreignReleaseId': uid(11),
        }
        album = {
            'id': 10,
            'title': edition['title'],
            'albumType': 'Album',
            'artistId': 70,
            'monitored': True,
            'secondaryTypes': [],
            'foreignAlbumId': uid(10),
            'releases': [edition],
        }
        artist = {'id': 70, 'artistName': 'Artist', 'monitored': True, 'path': '/library/Artist', 'tags': []}
        api = SimpleNamespace(
            album=lambda row: (album, edition, [track], []),
            get=lambda route, **kw: {'artist/70': artist, 'track': [track]}[route],
        )
        self.assertEqual(apply.identify(api, cfg, target, choices)[-1], {12: track})
        with self.assertRaises(Review):
            apply.identify(api, dict(cfg, exclude=['Morning']), target, choices)
        artist['tags'] = [777]
        with self.assertRaises(Review):
            apply.identify(api, cfg, target, choices)
        artist['tags'] = []
        track['duration'] += 1
        with self.assertRaises(Review):
            apply.identify(api, cfg, target, choices)

    def test_partial_downloads_of_same_disc_are_not_combined(self):
        self.db.execute('UPDATE AlbumReleases SET TrackCount=2')
        self.track(13, position=2, title='Outro')
        a = source(track='1/2')
        b = dict(source(title='Outro', track='2/2'), path='Other/02.flac')
        self.denied(a, b)
        self.assertEqual(self.compare(a, dict(b, path='Set/02.flac'))['album_groups43'][0]['promoted'], 2)

    def test_gap_requires_occupied_neighbour_and_same_live_mapping(self):
        self.db.execute('UPDATE AlbumReleases SET TrackCount=2')
        self.track(13, position=2, title='Outro')
        a = source(track='1/2')
        self.denied(a, status='partial')
        self.db.execute('UPDATE Tracks SET TrackFileId=5 WHERE Id=13')
        files = self.compare(a)['files']
        self.assertEqual(files[0]['action'], 'candidate')
        album = {'id': 10, 'artistId': 70, 'title': 'Morning / Light', 'foreignAlbumId': uid(10)}
        release = {
            'id': 11,
            'title': album['title'],
            'monitored': True,
            'status': 'Official',
            'foreignReleaseId': uid(11),
            'trackCount': 2,
        }
        album['releases'] = [release]
        facts = {
            i: {
                'id': i,
                'mediumNumber': 1,
                'trackNumber': str(i - 11),
                'title': title,
                'duration': 180000,
                'foreignTrackId': uid(i + 1000),
                'foreignRecordingId': uid(i + 2000),
                'trackFileId': file,
            }
            for i, title, file in [(12, 'Can’t wait', 0), (13, 'Outro', 5)]
        }
        m.verify_live(files, album, release, facts)
        with self.assertRaises(Review):
            m.verify_live(files, album, dict(release, monitored=False), facts)
        with self.assertRaises(Review):
            m.verify_live(files, dict(album, foreignAlbumId=uid(1)), release, facts)
        with self.assertRaises(Review):
            added = dict(release, id=22, foreignReleaseId=uid(22), monitored=False)
            m.verify_live(files, dict(album, releases=[release, added]), release, facts)
        with self.assertRaises(Review):
            m.verify_live(files * 2, album, release, facts)
        for k, v in [('trackFileId', 0), ('trackFileId', 9), ('duration', 181001), ('title', 'Outro II')]:
            with self.subTest(k=k, v=v), self.assertRaises(Review):
                m.verify_live(files, album, release, {12: facts[12], 13: dict(facts[13], **{k: v})})

    def test_indexed_and_unindexed_snapshots_immutable(self):
        for indexed in (False, True):
            if indexed:
                self.db.executescript(
                    'CREATE INDEX r ON AlbumReleases(AlbumId); CREATE INDEX t ON Tracks(AlbumReleaseId);'
                )
            before = hashlib.sha256(self.path.read_bytes()).digest()
            with m.Catalog(self.path) as reader:
                for table, col in [(reader.tracks, 'AlbumReleaseId'), (reader.releases, 'AlbumId')]:
                    plan = reader.db.execute(f'EXPLAIN QUERY PLAN SELECT * FROM {table} WHERE {col}=1').fetchone()
                    self.assertIn('SEARCH ', plan[3])
                with self.assertRaises(sqlite3.OperationalError):
                    reader.db.execute('UPDATE Tracks SET TrackFileId=0')
            self.assertEqual(hashlib.sha256(self.path.read_bytes()).digest(), before)

    def test_reject_stale_copy(self):
        Path(str(self.path) + '-wal').write_bytes(b'in progress')
        with self.assertRaises(Review):
            self.compare()
