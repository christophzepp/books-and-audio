"""Private synthetic MP3s and read-only stand-in catalogue. No user media."""

import hashlib
import io
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import music_match43
import music_orphans40 as ba
import music_tags45 as tags45
import test_music_archive44 as arch
from music_audio import Review, stamp
from test_music_match43 import uid
from test_music_repair45 import CODECS, first, sample


def tagged(data, tags):
    stream = io.BytesIO(data[: first(data)])
    from mutagen.easyid3 import EasyID3

    id3 = EasyID3(stream)
    for k, v in tags.items():
        id3[k] = [v]
    stream.seek(0)
    id3.save(stream, v2_version=4)
    head = stream.getvalue()
    return head[: first(head)] + data[first(data) :]


TAGS = {
    'title': 'First',
    'artist': 'Artist feat. Guest',
    'albumartist': 'Artist',
    'album': 'Morning (Box)',
    'discnumber': '1/1',
    'tracknumber': '1/1',
    'musicbrainz_albumid': uid(11),
    'musicbrainz_trackid': uid(13),
    'musicbrainz_releasetrackid': uid(12),
}
TARGET = {
    'track': 12,
    'mbtrack': uid(12),
    'recording': uid(13),
    'mbrelease': uid(11),
    'albumId': 10,
    'release': 11,
    'artist': 'Artist',
    'title': 'First',
    'album': 'Morning',
    'ms': 132000,
    'number': 1,
    'disc': 1,
    'artistId': 70,
    'file': 0,
    'path': None,
    'status': 'Official',
    'kind': 'Album',
}
EDITS = {'TPE1': 'Artist', 'TALB': 'Morning'}


class Plan(unittest.TestCase):
    def test_strict_canonical(self):
        plan = lambda tags: tags45.plan(tags, 132000, TARGET, tags['album'])
        self.assertEqual(plan(TAGS), EDITS)
        self.assertEqual(plan(dict(TAGS, artist='Artist')), {'TALB': 'Morning'})
        self.assertEqual(plan(dict(TAGS, album='Morning')), {'TPE1': 'Artist'})
        self.assertEqual(plan(dict(TAGS, album='Morning', artist='Artist')), {})
        self.assertEqual(tags45.project(TAGS, EDITS), dict(TAGS, artist='Artist', album='Morning'))

    def test_apostrophe_in_primary_credit_only(self):
        artist = 'One’s Own'
        self.assertEqual(
            tags45.plan(
                dict(TAGS, album='Morning', artist="One's Own", albumartist="One's Own"),
                132000,
                dict(TARGET, artist=artist),
                'Morning',
            ),
            {'TPE1': artist, 'TPE2': artist},
        )

    def test_incomplete_or_conflicting_evidence(self):
        for k in TAGS:
            bad = dict(TAGS)
            bad.pop(k)
            self.assertEqual(tags45.plan(bad, 132000, TARGET, TAGS['album']), {}, k)
        for changed in [
            {'artist': 'Artist & Guest'},
            {'artist': 'Guest feat. Artist'},
            {'title': 'Other'},
            {'artist': 'Artist feat. '},
            {'albumartist': 'Other'},
            {'discnumber': '2'},
            {'tracknumber': '0'},
            {'musicbrainz_trackid': uid(99)},
            {'artist': 'Artist feat. \ntext'},
        ]:
            self.assertEqual(tags45.plan(TAGS | changed, 132000, TARGET, TAGS['album']), {}, changed)
        for bad in [
            {'file': 2},
            {'status': 'Bootleg'},
            {'path': '/music'},
            {'ms': 134001},
            {'artist': 'Other'},
        ]:
            self.assertEqual(tags45.plan(TAGS, 132000, TARGET | bad, TAGS['album']), {})
        for name in ['Morning', 'Other (Box)', 'Morning: Other', 'Morning ()', 'Morning (A) (B)']:
            self.assertEqual(
                tags45.plan(
                    dict(TAGS, album=name), 132000, TARGET, TAGS['album'] if name == 'Morning' else name
                ),
                {},
            )


@unittest.skipUnless(CODECS, 'FFmpeg and Mutagen required')
class Corrections(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as home:
            clean, damaged = sample(home)
        cls.clean = tagged(clean, TAGS)
        cls.damaged = tagged(damaged, TAGS)

    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.path = self.home / 'new.mp3'

    def test_guests_edition_and_untouched_frames_on_clean_or_repaired_copy(self):
        from mutagen.id3 import ID3

        for data in (self.clean, self.damaged):
            copy, proof = tags45.prepare_bytes(data, TAGS, 132000, TARGET, TAGS['album'])
            self.assertEqual(copy[first(copy) :], self.clean[first(self.clean) :])
            self.assertEqual(proof['canonical45']['source_sha256'], hashlib.sha256(data).hexdigest())
            self.assertEqual('mp3_tail45' in proof, data == self.damaged)
            self.path.write_bytes(copy)
            result = tags45.verify_prepared(self.path, proof)
            self.assertEqual(result['samples'], 132 * 44100)
            self.assertEqual(result['tags']['artist'], 'Artist')
            self.assertEqual(result['tags']['album'], 'Morning')
            saved = ID3(self.path, load_v1=False)
            self.assertEqual(str(saved['TXXX:Original TPE1']), TAGS['artist'])
            self.assertEqual(str(saved['TXXX:Original TALB']), TAGS['album'])
            self.assertEqual(str(saved['TIT2']), 'First')

    def test_unrelated_frame_data_and_existing_original_are_protected(self):
        from mutagen.id3 import ID3, TXXX

        buf = io.BytesIO(self.clean[: first(self.clean)])
        old = ID3(buf, load_v1=False)
        old.add(TXXX(encoding=3, desc='Original TPE1', text=['Earlier']))
        old.save(buf, v2_version=4)
        body = buf.getvalue() + self.clean[first(self.clean) :]
        for data in [
            body,
            tagged(self.clean, dict(TAGS, artist='Other')),
            tagged(self.clean, dict(TAGS, musicbrainz_albumid=uid(777))),
            self.clean[:-128] + b'unknown' + self.clean[-128:],
        ]:
            with self.assertRaises(Review):
                tags45.prepare_bytes(data, TAGS, 132000, TARGET, TAGS['album'])

    def test_refuse_modified_copy_or_links(self):
        result, proof = tags45.prepare_bytes(self.clean, TAGS, 132000, TARGET, TAGS['album'])
        self.path.write_bytes(result)
        link = self.home / 'hard.mp3'
        os.link(self.path, link)
        with self.assertRaises(Review):
            tags45.verify_prepared(self.path, proof)
        link.unlink()
        self.path.write_bytes(result[:-1] + b'X')
        with self.assertRaises(Review):
            tags45.verify_prepared(self.path, proof)

    def test_ape_mgix_is_retained_and_not_truncated(self):
        raw = tagged(self.clean, dict(TAGS, album='Morning', artist="One's Own", albumartist="One's Own"))
        source = dict(TAGS, album='Morning', artist="One's Own", albumartist="One's Own")
        extra = b'APETAGEX' + bytes(166) + b'APETAGEX' + bytes(24) + b'MGIX' + bytes(124)
        data = raw[:-128] + extra + raw[-128:]
        result, proof = tags45.prepare_bytes(
            data, source, 132000, dict(TARGET, artist='One’s Own'), 'Morning'
        )
        self.assertEqual(result[first(result) :], data[first(data) :])
        self.assertEqual(proof['canonical45']['fields'], ['TPE1', 'TPE2'])

    def setup_archive(self):
        f = arch.Archive()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.db.execute("UPDATE AlbumReleases SET Title='Morning (Box)'")
        f.db.execute('UPDATE Tracks SET Duration=132000')
        f.file.unlink()
        f.file = f.file.with_suffix('.mp3')
        f.file.write_bytes(self.damaged)
        os.utime(f.file, (1, 1))
        f.tags, ms = ba.metadata(f.file.parent, f.file.name, stamp(f.file.stat()))
        self.assertEqual(f.tags, TAGS)
        f.row = dict(f.record(f.file), ms=ms, ext='.mp3')
        return f

    def test_full_archive_copy_and_fresh_scan_with_edition_proof(self):
        f = self.setup_archive()
        self.assertEqual(f.scan()['candidate'], 1)
        f.readonly()
        self.assertEqual(f.stage()['counts'], {'tracks': 1, 'packages': 1})
        (copy,) = f.dest.glob('BA44-*/First.mp3')
        self.assertEqual(f.file.read_bytes(), self.damaged)
        report = json.loads(f.log.read_text())['files'][0]
        self.assertEqual(report['sha256'], hashlib.sha256(copy.read_bytes()).hexdigest())
        self.assertEqual(report['changes']['mp3_tail45']['removed'], 1172)
        os.utime(copy, (1, 1))
        scope = {'scope': [copy.parent.name], 'active': set(), 'albums': set()}
        with sqlite3.connect(':memory:') as index, music_match43.Catalog(f.catalog) as albums:
            ba.build(index, f.catalog, '/data/music')
            row = ba.scan_folder(f.dest, copy.parent.name, index, scope, expanded=True)
            self.assertEqual(row['files'][0]['canonical_release45'], TAGS['album'])
            fresh = albums.improve(row, scope)
            item = fresh['files'][0]
            self.assertEqual(item['action'], 'candidate')
            self.assertTrue(item['target']['match43']['canonical45'])
            self.assertTrue(ba.compatible(item['tags'], 132000, item['target'], 2000))
            self.assertFalse(
                ba.compatible(dict(item['tags'], musicbrainz_trackid=''), 132000, item['target'], 2000)
            )
            release = {
                'id': 11,
                'title': TAGS['album'],
                'foreignReleaseId': uid(11),
                'monitored': True,
                'status': 'Official',
                'trackCount': 1,
            }
            live = {
                'id': 10,
                'title': 'Morning',
                'foreignAlbumId': uid(10),
                'artistId': 70,
                'releases': [release],
            }
            tracks = {
                12: {
                    'id': 12,
                    'mediumNumber': 1,
                    'trackNumber': 1,
                    'title': 'First',
                    'duration': 132000,
                    'foreignTrackId': uid(12),
                    'foreignRecordingId': uid(13),
                    'trackFileId': 0,
                }
            }
            music_match43.verify_live([item], live, release, tracks)
            with self.assertRaises(Review):
                music_match43.verify_live([item], live, dict(release, title='Other'), tracks)
            with self.assertRaises(Review):
                music_match43.verify_live([dict(item, canonical_release45='Other')], live, release, tracks)
            row['files'][0].pop('canonical_release45')
            self.assertEqual(albums.improve(row, scope)['files'][0]['action'], 'edition_review')

    def test_partial_album_with_real_ids(self):
        f = self.setup_archive()
        f.add_second(1, 2)
        f.file.write_bytes(tagged(self.damaged, dict(TAGS, tracknumber='1/2')))
        os.utime(f.file, (1, 1))
        f.tags, ms = ba.metadata(f.file.parent, f.file.name, stamp(f.file.stat()))
        f.row = dict(f.record(f.file), ms=ms, ext='.mp3')
        self.assertEqual(f.scan()['candidate'], 1)
        f.readonly()
        self.assertEqual(f.stage()['counts'], {'tracks': 1, 'packages': 1})

    def test_disabled_gate_keeps_original(self):
        f = self.setup_archive()
        self.assertEqual(f.scan()['candidate'], 1)
        f.readonly()
        f.cfg['tags'] = False
        self.assertEqual(f.stage()['counts'], {'held': 1})
        self.assertFalse(list(f.dest.iterdir()))

    def test_config_excludes_original_title(self):
        f = self.setup_archive()
        self.assertEqual(f.scan()['candidate'], 1)
        f.readonly()
        f.cfg['exclude'] = ['Box']
        self.assertEqual(f.stage()['counts'], {'held': 1})

    def test_bad_secondary_decode_never_publishes(self):
        f = self.setup_archive()
        self.assertEqual(f.scan()['candidate'], 1)
        f.readonly()
        with patch.object(tags45, 'verify_prepared', side_effect=Review('decoder')):
            self.assertEqual(f.stage()['counts'], {'held': 1})
        self.assertEqual(json.loads(f.log.read_text())['reason'], 'unconfirmed_copy')
        self.assertFalse(list(f.dest.glob('BA44-*')))
        self.assertEqual(f.file.read_bytes(), self.damaged)

    def test_db_validation(self):
        f = self.setup_archive()
        resolve = lambda albums: tags45.resolve(f.db, TAGS, 132000, {'albums': albums})
        self.assertEqual(resolve([])['release_title'], TAGS['album'])
        self.assertEqual(resolve([10]), {})
        for sql in (
            'UPDATE Tracks SET TrackFileId=2',
            'UPDATE Artists SET Monitored=0',
            'UPDATE Albums SET Monitored=0',
            'UPDATE AlbumReleases SET Monitored=0',
            "UPDATE AlbumReleases SET Status='Unofficial'",
            'UPDATE AlbumReleases SET TrackCount=2',
            'INSERT INTO Tracks SELECT * FROM Tracks',
            'INSERT INTO AlbumReleases SELECT * FROM AlbumReleases',
            "INSERT INTO Tracks VALUES(15,50,91,'tid',?, 'Other',1,1,132000,800)",
        ):
            f.db.execute('SAVEPOINT q')
            f.db.execute(sql, (uid(13),) if '?' in sql else ())
            self.assertEqual(resolve([]), {}, sql)
            f.db.execute('ROLLBACK TO q')
