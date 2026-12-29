"""Private, synthetic download fixtures. Selection does not need a server or a codec."""

import json
import os
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

import music22
import music_batch43 as batch
import music_orphans40 as scan
from music_audio import Review, digest, stamp


def guid(value):
    return str(UUID(int=value))


class BatchSelection(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.a = SimpleNamespace(
            root=self.home / 'downloads',
            catalog=self.home / 'catalog.sqlite',
            guard=self.home / 'guard',
            manifest=self.home / 'incoming.jsonl',
            out=self.home / 'picked.jsonl',
            report=self.home / 'review.jsonl',
            cache=self.home / 'evidence.sqlite',
        )
        self.catalog = self.enterContext(closing(sqlite3.connect(self.a.catalog, isolation_level=None)))
        self.catalog.executescript("""
            CREATE TABLE AlbumReleases(Id INTEGER PRIMARY KEY, AlbumId INTEGER, Monitored INTEGER);
            CREATE TABLE Tracks(Id INTEGER PRIMARY KEY, AlbumReleaseId INTEGER, TrackFileId INTEGER);
            INSERT INTO AlbumReleases VALUES (11,10,1),(21,20,1);
            INSERT INTO Tracks VALUES (12,11,0),(22,21,NULL);
        """)
        db = self.enterContext(closing(sqlite3.connect(self.home / 'state.sqlite', isolation_level=None)))
        self.store = music22.Store(db)
        self.cfg = dict(
            self.store.config,
            max_tracks=10,
            max_mb=5,
            exclude=[],
            tolerance_ms=2000,
            formats=['flac'],
            secret='private-profile-only',
        )
        self.opts = dict(batch.OPTIONS, fingerprints=False)
        self.guard()
        self.one = self.package('Set A', 10)
        self.two = self.package('Set B', 20)
        self.write(self.one, self.two)

    def guard(self, **kw):
        g = {'complete': True, 'checked': time.time(), 'scope': ['Set A', 'Set B'], 'albums': [], 'folders': []}
        self.a.guard.write_text(json.dumps(g | kw))

    def package(self, folder, album):
        path = self.a.root / folder / 'CD' / 'file.flac'
        path.parent.mkdir(parents=True)
        path.write_bytes(b'local metadata fixture')
        os.utime(path, (1, 1))
        t = {
            'artist': 'Artist',
            'artistId': 5,
            'album': 'Album ' + str(album),
            'albumId': album,
            'status': 'Official',
            'mbrelease': guid(album + 1),
            'release': album + 1,
            'track': album + 2,
            'recording': guid(album + 3),
            'mbtrack': guid(album + 4),
            'file': 0,
            'path': None,
            'ms': 120000,
            'disc': 1,
            'number': 1,
            'title': 'Title',
        }
        tags = dict.fromkeys(scan.TAGS, '')
        tags.update(artist=t['artist'], album=t['album'], title=t['title'], discnumber='1', tracknumber='1')
        f = {'path': 'CD/file.flac', 'tags': tags, 'ms': t['ms'], 'target': t, 'action': 'candidate'}
        return {
            'status': 'scanned',
            'folder': folder,
            'directory': stamp(path.parent.parent.stat()),
            'expanded43': True,
            'entries': {f['path']: stamp(path.stat())},
            'files': [f],
            'album_groups43': [{'status': 'matched'}],
        }

    def write(self, *rows):
        with self.a.manifest.open('w') as stream:
            for doc in rows:
                scan.write_line(stream, doc)
        self.a.proof = scan.manifest_hash(self.a.manifest)

    def plan(self, **kw):
        stats = batch.plan(self.a, self.cfg, self.opts | kw)
        self.assertEqual(stats['proof'], scan.manifest_hash(self.a.out))
        stats['report_sha256'] = scan.manifest_hash(self.a.report)
        return stats

    def publish(self, stats):
        return batch.publish(self.store, self.a.out, stats['proof'], self.a.report, stats)

    def verified(self, stats, doc, changes):
        row = doc['files'][0]
        target = row['target']
        key = digest(['orphan40', stats['proof'], doc['folder'], target['albumId']])
        return {
            'id': key,
            'manifest40': stats['proof'],
            'verified40': int(time.time()),
            'config': digest(self.cfg),
            'command': target['track'],
            'receipt': {str(target['track']): {'id': target['track'], 'path': '/library/one.flac'}},
            'evidence': [
                {
                    'track': target['track'],
                    'target40': 'a' * 64,
                    'pcm': 'b' * 64,
                    'original': 'c' * 64,
                    'recording40': target['recording'],
                    'source40': row['path'],
                    'changes': changes,
                }
            ],
        }

    def test_select_keeps_only_candidates_and_pins_input(self):
        self.one['files'].append({'path': 'CD/unresolved.flac', 'action': 'unmatched'})
        self.write(self.one, self.two, {'status': 'held', 'folder': 'waiting'})
        before = self.a.catalog.read_bytes()
        result = self.plan(repairs=False)
        self.assertEqual(result['counts']['folders'], 3)
        self.assertEqual(result['counts']['tracks'], 3)
        self.assertEqual(result['counts']['skipped'], 1)
        self.assertEqual(result['counts']['candidates'], 2)
        docs = list(batch.read_rows(self.a.out, result['proof']))
        self.assertEqual([x['folder'] for x in docs], ['Set A', 'Set B'])
        for doc in docs:
            self.assertEqual(len(doc['files']), 1)
            self.assertEqual(doc['selection43'], self.a.proof)
            self.assertEqual(doc['config43'], digest(self.cfg))
            self.assertEqual(doc['policy43'], self.opts | {'repairs': False})
            self.assertTrue(doc['expanded43'])
        self.assertFalse(self.a.cache.exists())
        self.assertEqual(before, self.a.catalog.read_bytes())
        self.assertNotIn(self.cfg['secret'], self.a.out.read_text() + self.a.report.read_text())
        self.assertEqual(self.store.pending(), 0)

    def test_validate_policy_exact_boolean_shape(self):
        defaults = batch.policy(self.store)
        self.assertEqual(defaults, batch.OPTIONS)
        self.assertIsNot(defaults, batch.OPTIONS)
        self.store.put('options43', self.opts)
        self.assertEqual(batch.policy(self.store), self.opts)
        for bad in [
            None,
            {},
            self.opts | {'extra': False},
            self.opts | {'repairs': 1},
            self.opts | {'collections': 'yes'},
        ]:
            with self.subTest(bad=bad), self.assertRaises(Review):
                batch.validate(bad)

    def test_disabled_variants_and_collections(self):
        self.one['files'][0]['original_action'] = 'unmatched'
        self.two['collection43'] = True
        self.write(self.one, self.two)
        counts = self.plan(variations=False, collections=False)['counts']
        self.assertEqual(counts['variations_off'], 1)
        self.assertEqual(counts['collection_off'], 1)
        self.assertEqual(self.a.out.read_bytes(), b'')

    def test_source_and_catalog_limits(self):
        items = self.one['files']

        def reason(**cfg):
            return batch.reason(
                self.one, items, self.cfg | cfg, self.opts, scan.snapshot(self.a.guard), self.catalog
            )

        self.assertFalse(reason())
        for option, expected in [
            ({'formats': ['mp3']}, 'filter'),
            ({'exclude': ['ALBUM']}, 'filter'),
            ({'max_tracks': 0}, 'limit'),
            ({'max_mb': 0}, 'limit'),
        ]:
            self.assertEqual(reason(**option), expected)
        for option in ({'folders': ['SET A']}, {'albums': [10]}, {'scope': ['Set B']}):
            self.guard(**option)
            self.assertEqual(reason(), 'active')
        self.guard()
        self.catalog.execute('UPDATE AlbumReleases SET Monitored=0 WHERE Id=11')
        self.assertEqual(reason(), 'stale')
        self.catalog.execute('UPDATE AlbumReleases SET Monitored=1 WHERE Id=11')
        self.catalog.execute('UPDATE Tracks SET TrackFileId=90 WHERE Id=12')
        self.assertEqual(reason(), 'stale')

    def test_declared_conflicts_never_selected(self):
        one = self.one['files'][0]
        for edit in ({'file': 2}, {'path': '/library/existing'}, {'status': 'Bootleg'}, {'ms': 122001}):
            candidate = dict(one, target=one['target'] | edit)
            self.assertEqual(
                batch.reason(
                    self.one, [candidate], self.cfg, self.opts, scan.snapshot(self.a.guard), self.catalog
                ),
                'conflict',
            )
        self.assertEqual(
            batch.reason(self.one, [one, one], self.cfg, self.opts, scan.snapshot(self.a.guard), self.catalog),
            'conflict',
        )

    def test_partial_needs_all_original_identifiers(self):
        self.catalog.execute('INSERT INTO Tracks VALUES(98,11,NULL)')
        f = self.one['files'][0]

        def decide():
            return batch.reason(self.one, [f], self.cfg, self.opts, scan.snapshot(self.a.guard), self.catalog)

        self.assertEqual(decide(), 'partial')
        f['tags'].update(
            musicbrainz_trackid=f['target']['recording'], musicbrainz_albumid=f['target']['mbrelease']
        )
        self.assertEqual(decide(), 'partial')
        f['tags']['musicbrainz_releasetrackid'] = f['target']['mbtrack']
        self.assertFalse(decide())

    def test_duplicate_recording_both_held(self):
        self.two['files'][0]['target']['recording'] = self.one['files'][0]['target']['recording']
        self.write(self.two, self.one)
        self.assertEqual(self.plan()['counts']['recording_collision'], 2)
        self.assertEqual(self.a.out.read_bytes(), b'')

    def test_fingerprint_hits_hold_both_sources(self):
        with patch('music_fingerprint43.Fingerprints') as cache:
            fp = cache.return_value.__enter__.return_value
            fp.observe.side_effect = [{'matches': []}, {'matches': [{'path': 'Set A/CD/file.flac'}]}]
            counts = self.plan(fingerprints=True)['counts']
        self.assertEqual(counts['samples'], 2)
        self.assertEqual(counts['fingerprint_conflict'], 2)
        self.assertEqual(self.a.out.read_bytes(), b'')

    def test_occupied_reference_is_observed_first(self):
        self.two['files'][0]['action'] = 'existing_recording'
        self.two['files'][0].pop('target')
        self.write(self.one, self.two)
        with patch('music_fingerprint43.Fingerprints') as cache:
            fp = cache.return_value.__enter__.return_value
            fp.observe.side_effect = [{'matches': []}, {'matches': [{'path': 'Set B/CD/file.flac'}]}]
            counts = self.plan(fingerprints=True)['counts']
        self.assertEqual(fp.observe.call_args_list[0].args[1], Path('Set B/CD/file.flac'))
        self.assertEqual(counts['fingerprint_conflict'], 1)
        self.assertEqual(self.a.out.read_bytes(), b'')

    def test_sample_failures_and_late_queue_hold(self):
        def observe(root, rel, *args, **kw):
            if rel.parts[0] == 'Set A':
                raise Review('No sample')
            self.guard(albums=[20])
            return {'matches': []}

        with patch('music_fingerprint43.Fingerprints') as cache:
            cache.return_value.__enter__.return_value.observe.side_effect = observe
            counts = self.plan(fingerprints=True)['counts']
        self.assertEqual(counts['sample_failed'], 1)
        self.assertEqual(counts['sample_failed_groups'], 1)
        self.assertEqual(counts['active'], 1)
        self.assertEqual(self.a.out.read_bytes(), b'')

    def test_report_counts_only_persisted_receipts(self):
        self.one['album_groups43'].append(
            {
                'status': 'edition_review',
                'artist': 'Example',
                'album': 'Variant',
                'tracks': 2,
                'internal': 'no-export',
            }
        )
        self.write(self.one, self.two)
        stats = self.plan()
        self.assertEqual(self.publish(stats)['verified'], 0)
        first = self.verified(stats, self.one, {'musicbrainz_albumid': guid(11)})
        second = self.verified(stats, self.two, {'streaminfo_md5': 'a' * 32})
        self.store.save(first, 'verified', 'OK')
        self.store.save(second, 'uncertain', 'pending')
        report = self.publish(stats)
        self.assertEqual((report['releases'], report['verified'], report['repairs']), (1, 1, 0))
        self.assertEqual(report['editions'], 1)
        self.assertEqual(report['examples'], [{'artist': 'Example', 'album': 'Variant', 'tracks': 2}])
        self.assertEqual(report, self.store.get('report43'))
        self.store.save(second, 'verified', 'OK')
        report = self.publish(stats)
        self.assertEqual((report['releases'], report['verified'], report['repairs']), (2, 2, 1))
        self.assertNotIn('file.flac', json.dumps(report))

    def test_stale_receipt_is_not_counted(self):
        stats = self.plan()
        old = self.verified(stats, self.one, {})
        old['manifest40'] = 'f' * 64
        self.store.save(old, 'verified', 'old')
        self.assertEqual(self.publish(stats)['verified'], 0)

    def test_ai_review_is_pinned_to_the_scan_and_cannot_count_as_an_import(self):
        from music_advice43 import SCHEMA

        stats = self.plan()
        advice = self.home / 'advice'
        first = {
            'schema': SCHEMA,
            'scan': self.a.proof,
            'review_only': True,
            'status': 'suggestion',
            'folder': 'Set A',
            'artist': 'Artist',
            'album': 'Variant',
            'albumId': 10,
            'release': 11,
            'confidence': 0.98,
            'notes': 'private',
        }

        def summarize(*rows):
            with advice.open('w') as stream:
                for row in rows:
                    scan.write_line(stream, row)
            return batch.publish(
                self.store, self.a.out, stats['proof'], self.a.report, stats, advice, scan.manifest_hash(advice)
            )

        report = summarize(
            first, first, dict(first, albumId=20, status='held'), dict(first, albumId=30, status='uncertain')
        )
        self.assertEqual(report['verified'], 0)
        ai = report['ai']
        self.assertEqual((ai['assessed'], ai['suggestions'], ai['held']), (2, 1, 1))
        self.assertEqual(
            ai['examples'], [{'artist': 'Artist', 'album': 'Variant', 'release': 11, 'confidence': 0.98}]
        )
        for edit in (
            {'review_only': False},
            {'status': 'verified'},
            {'scan': stats['proof']},
            {'schema': 'other'},
        ):
            with self.subTest(edit=edit), self.assertRaises(Review):
                summarize(first | edit)
            self.assertEqual(self.store.get('report43'), report)

    def test_incomplete_receipts_fail_before_publication(self):
        stats = self.plan()
        prior = {'verified': 7}
        self.store.put('report43', prior)
        for key in ('receipt', 'target40', 'source40', 'pcm', 'track'):
            with self.subTest(key=key):
                item = self.verified(stats, self.one, {})
                if key == 'receipt':
                    item['receipt'] = {}
                else:
                    item['evidence'][0][key] = None
                self.store.save(item, 'verified', 'bad')
                with self.assertRaises(Review):
                    self.publish(stats)
                self.assertEqual(self.store.get('report43'), prior)

    def test_changed_report_or_selection_is_not_published(self):
        stats = self.plan()
        original = self.a.report.read_bytes()
        self.a.report.write_text('{}\n')
        with self.assertRaises(Review):
            self.publish(stats)
        self.assertIsNone(self.store.get('report43'))
        self.a.report.write_bytes(original)
        self.a.out.write_text('')
        with self.assertRaises(Review):
            self.publish(stats)
        self.assertIsNone(self.store.get('report43'))

    def test_manifest_guard_and_output_boundaries(self):
        for args in ({'report': self.a.cache}, {'out': self.a.root / 'report'}, {'cache': self.a.catalog}):
            with self.subTest(args=args), self.assertRaises(Review):
                batch.plan(SimpleNamespace(**(vars(self.a) | args)), self.cfg, self.opts)
        self.guard(checked=time.time() - 999)
        with self.assertRaises(Review):
            self.plan()
        self.guard()
        with self.a.manifest.open('a') as f:
            f.write('\n')
        with self.assertRaises(Review):
            self.plan()

    def test_duplicate_folder_or_unexpanded_scan(self):
        self.write(self.one, self.one)
        with self.assertRaises(Review):
            list(batch.read_rows(self.a.manifest, self.a.proof))
        self.write(dict(self.one, expanded43=False))
        with self.assertRaises(Review):
            self.plan()

    def test_size_cap_only_applies_to_audio_while_link_checks_cover_every_file(self):
        from unittest.mock import patch
        signature = [1, 2, 8_008_499_200, 3, 4, 1]
        entries = {'bonus.iso':signature}
        with patch.object(batch.ba,'inventory',return_value=entries):
            self.assertEqual(batch.collection_inventory(self.a.root, 'Set A'),entries)
            signature[-1] = 2
            with self.assertRaises(Review):
                batch.collection_inventory(self.a.root, 'Set A')
            signature[-1] = 1
            entries['big.FLAC'] = signature
            with self.assertRaises(Review):
                batch.collection_inventory(self.a.root, 'Set A')

    def test_unfinished_and_linked_collections_rejected(self):
        folder = self.a.root / 'Set A'
        self.assertEqual(batch.collection_inventory(self.a.root, 'Set A'), self.one['entries'])
        part = folder / 'audio.part'
        part.write_bytes(b'incomplete')
        with self.assertRaises(Review):
            batch.collection_inventory(self.a.root, 'Set A')
        part.unlink()
        (folder / 'linked').symlink_to(self.a.catalog)
        with self.assertRaises(Review):
            batch.collection_inventory(self.a.root, 'Set A')

    def test_prefixed_flac_checks_both_tag_sets_without_writing(self):
        from mutagen.id3 import ID3, TIT2, TRCK

        # Metadata only. The scanner can suggest a candidate but cannot certify audio.
        def field(text):
            return len(text).to_bytes(4, 'little') + text

        def prefix(title):
            buf = BytesIO()
            id3 = ID3()
            id3.add(TIT2(encoding=3, text=[title]))
            id3.add(TRCK(encoding=3, text=['01/02']))
            id3.save(buf)
            return buf.getvalue()

        def stream(fields):
            spec = (44100 << 44) | (1 << 41) | (15 << 36) | (44100 * 120)
            info = b'\x10\0\x10\0' + bytes(6) + spec.to_bytes(8, 'big') + b'3' * 16
            tags = field(b'Test') + len(fields).to_bytes(4, 'little') + b''.join(map(field, fields))
            return b'fLaC\x00\0\0\x22' + info + b'\x84' + len(tags).to_bytes(3, 'big') + tags

        rel = Path('Set A/CD/file.flac')
        path = self.a.root / rel
        fields = [b'artist=Artist', b'album=Album 10', b'tracknumber=1', b'title=Title']
        self.catalog.execute('CREATE TABLE targets(name,entry,recording,present,bytes)')
        target = self.one['files'][0]['target']
        key = digest(['artist', 'album 10', 'title'])
        self.catalog.execute(
            'INSERT INTO targets VALUES (?, ?, ?, 0, 0)', (key, json.dumps(target), target['recording'])
        )

        def parse(data):
            path.write_bytes(data)
            return batch.recovered(self.a.root, rel, stamp(path.stat()), self.catalog, scan.snapshot(self.a.guard))

        data = prefix('Title') + stream(fields)
        item = parse(data)
        self.assertEqual((item['action'], item['recovered43'], item['target']), ('candidate', 'id3_flac', target))
        self.assertEqual(path.read_bytes(), data)
        for bad in [
            prefix('Other') + stream(fields),
            prefix('Title') + stream(fields[:-1]),
            prefix('Title') + data,
        ]:
            with self.assertRaises(Review):
                parse(bad)
