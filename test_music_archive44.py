"""Private, synthetic paths and generated test tones. No media services."""

import json
import os
import shutil
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import music22
import music_archive44 as archive
import music_batch43
import music_orphans40 as ba
from music_audio import Review, stamp
from test_music_match43 import SCHEMA, source, uid


class Archive(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = self.home / 'source'
        self.root.mkdir()
        self.dest = self.home / 'private44'
        self.guard = self.home / 'guard'
        self.catalog = self.home / 'snapshot'
        self.inv = self.home / 'inventory'
        self.report = self.home / 'report'
        self.log = self.home / 'copies'
        self.db = sqlite3.connect(self.catalog, isolation_level=None)
        self.addCleanup(self.db.close)
        self.db.executescript(SCHEMA)
        self.db.execute('ALTER TABLE Artists ADD COLUMN Tags')
        self.db.execute('INSERT INTO ArtistMetadata VALUES(50,?,?)', ('Artist', uid(50)))
        self.db.execute("INSERT INTO Artists VALUES(70,50,1,'[]')")
        self.db.execute("INSERT INTO Albums VALUES(10,50,?,'Morning','Album','[]',1)", (uid(10),))
        self.db.execute("INSERT INTO AlbumReleases VALUES(11,10,?,'Morning','Official',1,1)", (uid(11),))
        self.db.execute("INSERT INTO Tracks VALUES(12,50,11,?,?,'First',1,1,1000,0)", (uid(12), uid(13)))
        self.file = self.root / 'Hoerbar' / 'H' / 'Band' / 'Album' / 'First.flac'
        self.file.parent.mkdir(parents=True)
        self.file.write_bytes(b'First')
        os.utime(self.file, (1, 1))
        self.tags = source(album='Morning', title='First')['tags']
        self.row = self.record(self.file)
        self.args = SimpleNamespace(
            root=self.root,
            catalog=self.catalog,
            inventory=self.inv,
            out=self.report,
            guard=self.guard,
            top_level=False,
            library_prefix='/data/music',
            manifest=self.report,
            destination=self.dest,
            confirm=True,
            limit=None,
            album=None,
        )
        self.cfg = dict(music22.DEFAULT, enabled=True, gate_confirmed=True, secret='fixture')
        self.protect()

    def protect(self, **changes):
        status = {
            'complete': True,
            'scope': ['Hoerbar'],
            'folders': [],
            'albums': [],
            'checked': time.time(),
            'safe': True,
            'manual_window_until': time.time() + 95,
            'manifest_sha256': getattr(self.args, 'proof', None),
        }
        self.guard.write_text(json.dumps(status | changes))
        self.guard.chmod(0o600)

    def record(self, path):
        return {
            'path': str(path.relative_to(self.root)),
            'ext': '.flac',
            'status': 'audio',
            'ambiguous': [],
            'ms': 1000,
            'size': path.stat().st_size,
            'stamp': stamp(path.stat()),
            'tags': self.tags,
        }

    def scan(self, *rows, complete=True):
        if not self.inv.exists():
            self.inv.write_text(''.join(json.dumps(row) + '\n' for row in rows or [self.row]))
            if complete:
                db = sqlite3.connect(str(self.inv) + '.cache.sqlite', isolation_level=None)
                self.addCleanup(db.close)
                db.execute('CREATE TABLE meta(k,v)')
                db.execute("INSERT INTO meta VALUES('complete',?)", (ba.manifest_hash(self.inv),))
                db.execute(
                    "INSERT INTO meta VALUES('scope',?)",
                    (ba.digest([str(self.root), *stamp(self.root.stat())[:2]]),),
                )
        self.args.proof = ba.manifest_hash(self.inv)
        result = archive.scan(self.args)
        self.args.proof = result['proof']
        self.args.out = self.log
        self.protect()
        return result['counts']

    def stage(self):
        return archive.stage(self.args, self.cfg, music_batch43.OPTIONS, lambda: None)

    def readonly(self):
        self.enterContext(patch.object(os, 'statvfs', return_value=SimpleNamespace(f_flag=os.ST_RDONLY)))
        self.enterContext(patch.object(os, 'fstatvfs', return_value=SimpleNamespace(f_flag=os.ST_RDONLY)))
        self.enterContext(patch.object(shutil, 'disk_usage', return_value=SimpleNamespace(free=2**34)))

    def test_synthetic_candidate_no_audio_reads_or_import_manifest(self):
        with patch.object(ba, 'metadata', side_effect=AssertionError):
            self.assertEqual(self.scan(), {'seen': 1, 'candidate': 1})
        header, group = map(json.loads, self.report.read_text().splitlines())
        self.assertEqual(header['schema'], archive.SCHEMA)
        self.assertNotIn('folder', group)
        self.assertNotIn('status', group)
        self.assertEqual(group['files'][0]['target']['track'], 12)
        self.assertFalse(self.dest.exists())

    def test_refuse_mutated_inventory(self):
        self.inv.write_text('[]')
        self.args.proof = 'a' * 64
        with self.assertRaises(Review):
            archive.scan(self.args)
        self.assertFalse(self.report.exists())

    def test_refuse_duplicate_paths(self):
        with self.assertRaises(Review):
            self.scan(self.row, self.row)

    def test_top_level_requires_flag_and_exact_scope(self):
        self.protect(scope=['First.flac'])
        self.args.top_level = True
        counts = self.scan(dict(self.row, path='First.flac'))
        self.assertEqual(counts['candidate'], 1)

    def test_unsafe_file_does_not_match(self):
        rows = [
            dict(self.row, path='Hoerbar/' + str(i) + '/First.flac', **case)
            for i, case in enumerate(
                (
                    {'status': 'unsafe'},
                    {'ambiguous': ['artist']},
                    {'stamp': self.row['stamp'][:-1] + [2]},
                    {'ms': 0},
                    {'size': 2**32},
                    {'stamp': [123] + self.row['stamp'][1:]},
                )
            )
        ]
        counts = self.scan(*rows, dict(self.row, path='../First.flac'), dict(self.row, path='First.flac'))
        self.assertEqual(counts['unsafe'], len(rows))
        self.assertEqual(counts['unsafe_path'], 1)
        self.assertEqual(counts['top_level'], 1)
        self.assertNotIn('candidate', counts)

    def test_existing_recording_is_not_a_candidate(self):
        self.db.execute('UPDATE Tracks SET TrackFileId=555')
        self.assertNotIn('candidate', self.scan())

    def test_disabled_artist_does_not_match(self):
        self.db.execute('UPDATE Artists SET Monitored=0')
        self.assertNotIn('candidate', self.scan())

    def test_disagreeing_identity_does_not_match(self):
        self.row['tags']['musicbrainz_trackid'] = uid(123)
        self.assertNotIn('candidate', self.scan())

    def test_queues_and_scope(self):
        self.protect(folders=['band'])
        self.assertEqual(self.scan()['active_folder'], 1)

    def test_different_sources_same_target_block_both(self):
        row = dict(self.row, path='Hoerbar/Q/X.flac')
        self.assertEqual(self.scan(self.row, row)['recording_collision'], 2)

    def add_second(self, disc, number):
        self.db.execute('UPDATE AlbumReleases SET TrackCount=2')
        self.db.execute(
            "INSERT INTO Tracks VALUES(15,50,11,?,?,'Second',?,?,1000,0)", (uid(15), uid(16), disc, number)
        )

    def test_strict_individual_track_allowed_with_all_original_ids(self):
        self.add_second(1, 2)
        self.tags.update(
            tracknumber='1/2',
            musicbrainz_albumid=uid(11),
            musicbrainz_trackid=uid(13),
            musicbrainz_releasetrackid=uid(12),
        )
        self.assertEqual(self.scan()['candidate'], 1)
        self.readonly()
        with patch.object(ba, 'metadata', return_value=(self.tags, 1000)):
            self.assertEqual(self.stage()['counts'], {'packages': 1, 'tracks': 1})

    def test_individual_track_without_identifiers_stays_blocked(self):
        self.add_second(1, 2)
        self.tags.update(tracknumber='1/2')
        self.assertNotIn('candidate', self.scan())

    def test_sibling_discs_keep_identical_filenames(self):
        self.add_second(2, 1)
        first = self.file.parent / 'Disc 1' / '01.flac'
        second = self.file.parent / 'Disc 2' / '01.flac'
        first.parent.mkdir()
        second.parent.mkdir()
        self.file.rename(first)
        second.write_bytes(b'Second')
        os.utime(second, (1, 1))
        self.tags.update(discnumber='1/2')
        t2 = dict(self.tags, title='Second', discnumber='2/2')
        self.assertEqual(self.scan(self.record(first), dict(self.record(second), tags=t2))['candidate'], 2)
        self.readonly()
        with patch.object(ba, 'metadata', side_effect=[(self.tags, 1000), (t2, 1000)]):
            self.assertEqual(self.stage()['counts'], {'packages': 1, 'tracks': 2})
        self.assertEqual(sorted(x.read_bytes() for x in self.dest.rglob('01.flac')), [b'First', b'Second'])

    def test_interrupted_scan_does_not_publish_partial_report(self):
        with (
            patch.object(archive, 'write_line', side_effect=[None, OSError('disk full')]),
            self.assertRaises(OSError),
        ):
            self.scan()
        self.assertFalse(self.report.exists())

    def test_reject_writable_archive(self):
        self.scan()
        with self.assertRaises(Review):
            self.stage()
        self.assertFalse(self.dest.exists())

    def test_expired_or_wrong_window_blocks_copies(self):
        self.scan()
        self.readonly()
        for change in ({'safe': False}, {'manifest_sha256': 'x' * 64}, {'manual_window_until': 0}):
            self.protect(**change)
            with self.assertRaises(Review):
                self.stage()
            self.assertFalse(self.dest.exists())

    def test_new_album_in_queue_blocks_stage(self):
        self.scan()
        self.readonly()
        self.protect(albums=[10])
        with self.assertRaises(Review):
            self.stage()
        self.assertFalse(list(self.dest.glob('BA44-*')))

    def test_preexisting_output_remains(self):
        self.scan()
        self.readonly()
        self.dest.mkdir()
        with self.assertRaises(Review):
            self.stage()
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_never_stage_below_source(self):
        self.scan()
        self.readonly()
        self.args.destination = self.root / 'target'
        with self.assertRaises(Review):
            self.stage()
        self.assertFalse(self.args.destination.exists())

    def test_catalogue_changed_after_scan(self):
        self.scan()
        self.readonly()
        self.db.execute('UPDATE Tracks SET TrackFileId=555')
        with self.assertRaises(Review):
            self.stage()
        self.assertFalse(self.dest.exists())

    def test_protected_artist_tag(self):
        self.db.execute("UPDATE Artists SET Tags='[52]'")
        self.cfg['protected_tags'] = [52]
        self.scan()
        self.readonly()
        self.assertEqual(self.stage()['counts'], {'held': 1})
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_file_swapped_after_scan(self):
        self.scan()
        self.readonly()
        self.file.write_bytes(b'Other')
        with self.assertRaises(Review):
            self.stage()
        self.assertFalse(list(self.dest.glob('BA44-*')))
        self.assertEqual(self.file.read_bytes(), b'Other')

    def test_private_package_and_untouched_source(self):
        self.scan()
        self.readonly()
        with patch.object(ba, 'metadata', return_value=(self.tags, 1000)):
            self.assertEqual(self.stage()['counts'], {'packages': 1, 'tracks': 1})
        (target,) = self.dest.glob('BA44-*/First.flac')
        self.assertFalse(self.file.samefile(target))
        self.assertEqual(self.file.read_bytes(), target.read_bytes())
        self.assertEqual(self.dest.stat().st_mode & 0o777, 0o700)

    def test_incomplete_or_missing_cache_allows_report_only(self):
        self.assertEqual(self.scan(complete=False)['candidate'], 1)
        self.readonly()
        with self.assertRaises(Review):
            self.stage()
        self.assertFalse(self.dest.exists())

    def test_deep_source_keeps_import_guards_unmodified(self):
        new = self.root / 'Hoerbar' / Path(*('level' for _ in range(40))) / 'First.flac'
        new.parent.mkdir(parents=True)
        self.file.rename(new)
        self.assertEqual(self.scan(self.record(new))['candidate'], 1)
        with self.assertRaises(Review):
            ba.relative('/' + str(new.relative_to(self.root)), '/')
        self.readonly()
        with patch.object(ba, 'metadata', return_value=(self.tags, 1000)):
            self.assertEqual(self.stage()['counts'], {'packages': 1, 'tracks': 1})
        self.assertEqual(new.read_bytes(), b'First')

    def test_exchanged_parent_symlink(self):
        self.scan()
        self.readonly()
        self.file.parent.rename(self.home / 'Outside')
        self.file.parent.symlink_to(self.home / 'Outside')
        with self.assertRaises((Review, OSError)):
            self.stage()
        self.assertFalse(list(self.dest.glob('BA44-*')))

    def test_wrong_hash_never_publishes_package(self):
        self.scan(dict(self.row, sha256='0' * 64))
        self.readonly()
        with self.assertRaises(Review):
            self.stage()
        self.assertFalse(list(self.dest.glob('BA44-*')))

    @unittest.skipUnless(shutil.which('ffmpeg'), 'Local FFmpeg required')
    def test_actual_pool_and_generated_flac(self):
        import mutagen

        import music_pool44 as pool
        from test_music22 import generate

        self.file.unlink()
        generate(self.file)
        audio = mutagen.File(self.file, easy=True)
        for k, v in dict(
            self.tags,
            musicbrainz_trackid=uid(13),
            musicbrainz_releasetrackid=uid(12),
            musicbrainz_albumid=uid(11),
        ).items():
            if v:
                audio[k] = [v]
        audio.save()
        os.utime(self.file, (1, 1))
        self.assertTrue(pool.scan(self.root, self.inv, sha256=True)['complete'])
        self.assertEqual(self.scan()['candidate'], 1)
        self.readonly()
        self.assertEqual(self.stage()['counts']['tracks'], 1)
        (copied,) = self.dest.glob('BA44-*/First.flac')
        self.assertEqual(copied.read_bytes(), self.file.read_bytes())
