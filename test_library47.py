"""Offline regression tests. All media and service responses are generated fixtures."""

import os
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import library47 as lib
import library47_files as files
import library47_services as services
import media48
import music22
from music_audio import Review, digest


class Library(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ctx = {
            'root': self.home / 'nvme',
            'maintenance': lambda: True,
            'media_allowed': lambda: True,
            'unseal': lambda v: v,
        }
        self.sql = sqlite3.connect(':memory:', isolation_level=None)
        self.addCleanup(self.sql.close)
        self.db = music22.Store(self.sql)
        self.db.config.update(
            enabled=True, sole_owner=True, gate_confirmed=True, secret='test', url='https://lidarr.invalid'
        )
        self.db.put('auto', True)
        self.db.put('tested', digest(self.db.config))
        self.roots = {s: self.home / s for s in files.ROOTS}
        for path in self.roots.values():
            path.mkdir()
        self.enterContext(patch.dict(files.ROOTS, {s: (files.ROOTS[s][0], v) for s, v in self.roots.items()}))
        self.root = self.roots['music-library']
        self.album = self.root / 'Artist' / 'Album'
        self.album.mkdir(parents=True)
        self.enterContext(patch('music22.LIBRARY', self.root))
        self.enterContext(patch('imports25_files.LIBRARY_WRITE', self.root))
        self.now = 20000000

    def call(self, action, **p):
        return lib.handle(
            self.db, self.ctx, action, dict({'profile': lib.profile(self.db)[2], 'confirm': True}, **p)
        )

    def configure(self, **changes):
        return self.call('save', options=dict(lib.DEFAULT | {'enabled': True, 'lidarr': False}, **changes))

    def tick(self):
        self.now += 60
        return lib.tick(self.db, self.ctx, self.now)

    def finish(self):
        for _ in range(25):
            if self.call('status')['summary']['state'] == 'finished':
                return
            self.tick()
        self.fail('scheduled library task did not finish')

    def test_no_reads_outside_window(self):
        self.configure()
        self.ctx['maintenance'] = lambda: False
        with patch('library47_files.root_of', side_effect=AssertionError('unexpected disk access')):
            self.assertFalse(self.tick())
            self.call('status')
            self.call('catalog')
            self.call('findings')
        self.assertEqual(self.call('status')['summary']['state'], 'queued')

    def test_configuration_scope(self):
        for kwargs in (
            {'roots': ['/tmp']},
            {'batch': 10000},
            {'enabled': 1},
            {'jf_root': '/a/../b'},
            {'edit': True},
            {'jellyfin': True, 'lidarr': True},
        ):
            with self.assertRaises(Review):
                self.configure(**kwargs)
        self.configure()
        self.db.config['url'] = 'https://different.invalid'
        self.assertFalse(self.tick())
        self.assertTrue(self.call('status')['stale'])

    def test_incremental_inventory_and_missing(self):
        a, b = self.album / 'a.mp3', self.album / 'b.flac'
        a.write_bytes(b'old')
        b.write_bytes(b'other')
        (self.album / 'symlink.flac').symlink_to(b)
        (self.album / '.secret.flac').write_bytes(b'ignored')
        self.configure(batch=1)
        with patch(
            'library47_files.analyze',
            return_value={
                'checks': {'result': 'hashed', 'rule': 1},
                'metadata': {'title': 'Test'},
                'fingerprint': '',
            },
        ) as analyze:
            self.finish()
            self.assertEqual(analyze.call_count, 2, self.call('findings'))
            self.assertFalse(self.tick())
            self.call('schedule')
            self.finish()
            self.assertEqual(analyze.call_count, 2)
            self.assertEqual(self.call('status')['run']['cached'], 2)
            a.write_bytes(b'new')
            b.unlink()
            c = self.album / 'new.m4a'
            c.write_bytes(b'song')
            self.call('schedule')
            self.finish()
            self.assertEqual(analyze.call_count, 4)
        self.assertEqual(self.call('findings', code='missing_file')['rows'][0]['details']['path'], str(b))
        self.assertEqual(self.call('catalog')['counts'], {'music': 2})

    def test_unexpected_empty_does_not_remove_evidence(self):
        path = self.roots['ebooks'] / 'book.pdf'
        path.write_bytes(b'%PDF')
        self.configure(roots=['ebooks'])
        self.finish()
        path.unlink()
        self.call('schedule')
        self.finish()
        self.assertEqual(self.call('status')['summary']['errors'], 1)
        self.assertEqual(self.call('catalog')['counts'], {'ebook': 1})

    def test_epub_crc_and_bad_container(self):
        root = self.roots['ebooks']
        with zipfile.ZipFile(root / 'a.epub', 'w') as archive:
            archive.writestr('META-INF/container.xml', b'hello')
        (root / 'b.epub').write_bytes(b'bad')
        self.configure(roots=['ebooks'])
        self.finish()
        self.assertEqual(self.call('status')['counts'], {'review': 1})
        self.assertEqual(self.call('catalog')['counts']['ebook'], 2)

    def test_all_media_sources(self):
        for source in self.roots:
            path = self.roots[source] / ('a.pdf' if source == 'ebooks' else 'a.flac')
            path.write_bytes(b'fixture')
        self.configure(roots=list(self.roots))
        with patch('library47_files.verify_copy', side_effect=Review('unknown codec')):
            self.finish()
        self.assertEqual(set(self.call('catalog')['counts']), set(media48.KINDS))
        self.assertEqual(self.call('status')['counts'], {'review': 5})

    def proof(self, title='Name', pcm='e' * 64):
        return {
            'checks': {'result': 'valid', 'rule': 1, 'stream40': [pcm, 44100, 16, 2, 44100]},
            'confirmed': True,
            'present': True,
            'checksum': 'e' * 64,
            'fingerprint': pcm,
            'metadata': {
                'title': title,
                'artist': 'Artist',
                'album': 'Album',
                'duration_ms': 1000,
                'extension': '.flac',
            },
        }

    def test_duplicate_by_whole_pcm_and_changed_file(self):
        self.configure()
        with media48.connection(self.ctx) as sql:
            files.schema(sql)
            for i, name in enumerate(('one.flac', 'different.flac')):
                evidence = dict(self.proof(), stamp=[1, i, 123, 4, 5, 1], path=str(self.root / name))
                files.store(sql, 'music-library', name, evidence, 600)
        pairs = self.call('findings')['rows']
        self.assertEqual(len(pairs), 1)
        self.assertEqual(pairs[0]['code'], 'identical')
        self.call('dismiss', id=pairs[0]['id'], hidden=True)
        self.assertEqual(self.call('findings')['rows'], [])
        self.assertEqual(len(self.call('findings', hidden=True)['rows']), 1)
        with media48.connection(self.ctx) as sql:
            files.forget(sql, pairs[0]['details']['mid'])
        self.assertEqual(self.call('findings', hidden=True)['rows'], [])

    def test_stream_difference_is_not_proof(self):
        with media48.connection(self.ctx) as sql:
            files.schema(sql)
            for i, name in enumerate(('one', 'two')):
                evidence = dict(self.proof(), stamp=[1, i], path=str(self.root / name))
                evidence['checks']['stream40'][1] += i
                files.store(sql, 'music-library', name, evidence, 600)
        self.assertEqual(self.call('findings')['rows'], [])

    def album_api(self, path):
        api = MagicMock()
        artist = {'id': 1, 'artistName': 'Artist', 'genres': ['Electronic']}
        album = {
            'id': 2,
            'artistId': 1,
            'title': 'Album',
            'monitored': True,
            'albumType': 'Single',
            'releaseDate': '2022-10-10',
        }
        release = {'id': 3, 'foreignReleaseId': 'album-id', 'media': [{'mediumNumber': 2, 'name': 'Bonus Disc'}]}
        track = {
            'id': 4,
            'artistName': 'Artist',
            'title': 'Name',
            'albumId': 2,
            'duration': 1000,
            'trackFileId': 5,
            'hasFile': True,
            'foreignRecordingId': 'recording-id',
            'foreignTrackId': 'track-id',
        }
        rows = [
            {
                'path': '/data/music/Artist/Album/song.flac',
                'id': 5,
                'size': path.stat().st_size,
                'albumId': 2,
                'artistId': 1,
            }
        ]
        missing = [dict(track, id=i, hasFile=False, mediumNumber=i - 5, trackFileId=0) for i in [6, 7]]
        api.album.return_value = album, release, [track, *missing], rows
        api.get.side_effect = lambda route, **p: {'artist': [artist], 'album': [album], 'artist/1': artist}[route]
        self.enterContext(patch('library47.Lidarr', return_value=api))
        self.enterContext(patch('library47_edit.Lidarr', return_value=api))
        self.enterContext(patch('library47_services.Lidarr', return_value=api))
        return api

    def test_catalogue_and_bonus(self):
        a = self.album / 'song.flac'
        a.write_bytes(b'fixture')
        api = self.album_api(a)
        self.configure(lidarr=True)
        with patch(
            'library47_files.analyze',
            return_value={k: v for k, v in self.proof().items() if k in ('metadata', 'checks', 'fingerprint')},
        ):
            self.finish()
        self.assertEqual(
            self.call('status')['counts'], {'single': 1, 'bonus': 1, 'tags': 1}, self.call('findings')
        )
        finding = self.call('findings', code='tags')['rows'][0]
        self.assertEqual(finding['details']['proposed']['date'], '2022')
        self.assertEqual(finding['details']['proposed']['genre'], 'Electronic')
        api.call.assert_not_called()

    def test_local_repair_with_reversible_tag_change(self):
        if not shutil.which('ffmpeg'):
            self.skipTest('ffmpeg is optional')
        path = self.album / 'song.flac'
        subprocess.run(
            [
                'ffmpeg',
                '-nostdin',
                '-v',
                'error',
                '-f',
                'lavfi',
                '-i',
                'sine=frequency=600:duration=1',
                '-metadata',
                'title=Old',
                '-metadata',
                'album=Album',
                '-metadata',
                'artist=Artist',
                str(path),
            ],
            check=True,
        )
        original = path.read_bytes()
        self.album_api(path)
        self.configure(lidarr=True, edit=True)
        self.finish()
        row = self.call('catalog')['rows'][0]
        plan = {'mid': row['id'], 'tags': {'title': 'Name', 'genre': 'Electronic', 'date': '2024'}}
        proposal = self.call('preview', **plan)
        self.assertEqual(proposal['before']['title'], 'Old')
        self.assertEqual(path.read_bytes(), original)
        with self.assertRaises(Review):
            self.call('apply', revision='stale', **plan)
        done = self.call('apply', revision=proposal['revision'], **plan)
        self.assertEqual(done['state'], 'edited')
        self.assertNotEqual(path.read_bytes(), original)
        entry = self.call('detail', mid=row['id'])
        self.assertEqual(entry['metadata']['title'], 'Name')
        with patch.object(services.Lidarr.return_value, 'call', return_value={'id': 38}):
            self.call('refresh', mid=row['id'], service='lidarr', receipt=entry['receipt'])
        rec = self.call('status')['backups'][0]
        self.call('restore', token=rec['token'], proof=rec['proof'])
        self.assertEqual(path.read_bytes(), original)
        actions = [r['repair']['action'] for r in self.call('detail', mid=row['id'])['repairs']]
        self.assertEqual(actions, ['restored', 'rescan_requested', 'edited'])

    def test_refresh_requires_explicit_confirmation(self):
        with self.assertRaises(Review):
            self.call('refresh', confirm=False)

    def test_service_album_and_track_lookup(self):
        self.db.put(
            'discovery',
            {
                'jellyfin': {'url': 'https://jelly.invalid', 'scope': 'a' * 32, 'secret': 'key'},
                'subsonic': {'url': 'https://nav.invalid', 'secret': 'key'},
            },
        )
        tracks = [
            {'title': 'Song', 'artist': 'Artist', 'ms': 10000, 'recording': 'rec', 'rel': 'Artist/A/song.flac'}
        ]
        with patch.object(
            services,
            'request',
            side_effect=[
                {'Items': [{'Id': 'aa', 'Name': 'A'}]},
                {
                    'Items': [
                        {
                            'Type': 'Audio',
                            'Name': 'Song',
                            'Album': 'A',
                            'Path': '/music/Artist/A/song.flac',
                            'RunTimeTicks': 100000000,
                        }
                    ]
                },
                {'subsonic-response': {'status': 'ok', 'searchResult3': {'album': [{'id': 'aa', 'name': 'A'}]}}},
                {
                    'subsonic-response': {
                        'status': 'ok',
                        'album': {
                            'id': 'aa',
                            'song': [
                                {
                                    'artist': 'Artist',
                                    'album': 'A',
                                    'title': 'Song',
                                    'duration': 10,
                                    'musicBrainzId': 'rec',
                                }
                            ],
                        },
                    }
                },
            ],
        ) as remote:
            for service in services.SERVICES:
                self.assertEqual(services.matches(self.db, self.ctx, service, 'A', tracks, lib.DEFAULT), [])
        self.assertEqual(remote.call_count, 4)

    def test_no_result_on_partial_service_read(self):
        self.db.put(
            'discovery', {'jellyfin': {'url': 'https://jelly.invalid', 'scope': 'a' * 32, 'secret': 'key'}}
        )
        with (
            patch.object(services, 'request', return_value={'Items': [], 'TotalRecordCount': 10}),
            self.assertRaises(Review),
        ):
            services.matches(self.db, self.ctx, 'jellyfin', 'A', [], lib.DEFAULT)

    def test_changed_artist_or_replaced_album_blocks_mutation(self):
        a = self.album / 'song.flac'
        a.write_bytes(b'fixture')
        api = self.album_api(a)
        self.configure(lidarr=True, edit=True)
        with patch.object(
            files,
            'analyze',
            return_value={k: v for k, v in self.proof().items() if k in ('metadata', 'checks', 'fingerprint')},
        ):
            self.finish()
        api.album.return_value[1]['id'] = 333
        with self.assertRaises(Review):
            self.call('preview', mid=self.call('catalog')['rows'][0]['id'], tags={'title': 'Other'})
        self.assertEqual(a.read_bytes(), b'fixture')

    def test_linked_source_fails_preview(self):
        a = self.album / 'song.flac'
        a.write_bytes(b'fixture')
        os.link(a, self.home / 'hardlink')
        self.album_api(a)
        self.configure(lidarr=True, edit=True)
        with patch.object(
            files,
            'analyze',
            return_value={k: v for k, v in self.proof().items() if k in ('metadata', 'checks', 'fingerprint')},
        ):
            self.finish()
        with self.assertRaises(Review):
            self.call('preview', mid=self.call('catalog')['rows'][0]['id'], tags={'title': 'Other'})

    def test_profile_changed_invalidates_scope(self):
        old = self.configure()['revision']
        self.configure(batch=8)
        with self.assertRaises(Review):
            self.call('schedule', profile=old)

    def test_mixed_quality_is_hint_only(self):
        import base64

        with media48.connection(self.ctx) as sql:
            files.schema(sql)
            for i, name in enumerate(('one.flac', 'two.mp3')):
                evidence = dict(self.proof(pcm=str(i) * 64), stamp=[1, i], path=str(self.root / name))
                evidence['checks']['chromaprint'] = base64.b64encode(b'0' * 440).decode()
                evidence['metadata']['extension'] = Path(name).suffix
                files.store(sql, 'music-library', name, evidence, 600)
        pair = self.call('findings')['rows'][0]
        self.assertEqual(pair['code'], 'similar')
        self.assertEqual(pair['details']['lower_quality'], str(self.root / 'two.mp3'))

    def make_verified_song(self):
        if not shutil.which('ffmpeg'):
            self.skipTest('ffmpeg is optional')
        path = self.album / 'song.flac'
        subprocess.run(
            [
                'ffmpeg',
                '-nostdin',
                '-v',
                'error',
                '-f',
                'lavfi',
                '-i',
                'sine=frequency=600:duration=1',
                '-metadata',
                'title=Old',
                '-metadata',
                'album=Album',
                '-metadata',
                'artist=Artist',
                '-metadata',
                'musicbrainz_trackid=recording-id',
                '-metadata',
                'musicbrainz_albumid=album-id',
                '-metadata',
                'musicbrainz_releasetrackid=track-id',
                str(path),
            ],
            check=True,
        )
        return path

    def test_confirmed_defect_repaired_only_with_same_edition(self):
        path = self.make_verified_song()
        original = path.read_bytes()
        archive = self.roots['music-archive'] / 'same.flac'
        archive.write_bytes(original)
        # Flip a bit only in the FLAC STREAMINFO checksum. PCM remains intact.
        damaged = original[:26] + bytes([original[26] ^ 1]) + original[27:]
        path.write_bytes(damaged)
        self.album_api(path)
        self.configure(lidarr=True, edit=True, roots=['music-library', 'music-archive'])
        self.finish()
        choices = self.call('findings', code='replacement')['rows']
        self.assertEqual(len(choices), 1, self.call('findings'))
        pick = choices[0]['details']
        p = {'mid': pick['mid'], 'donor': pick['donor'], 'replace': True}
        preview = self.call('preview', **p)
        self.assertEqual(path.read_bytes(), damaged)
        self.call('apply', revision=preview['revision'], **p)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(archive.read_bytes(), original)
        backup = self.call('status')['backups'][0]
        self.call('restore', token=backup['token'], proof=backup['proof'])
        self.assertEqual(path.read_bytes(), damaged)

    def test_replace_missing_cover_with_local_file_and_revalidate(self):
        import mutagen

        path = self.make_verified_song()
        subprocess.run(
            [
                'ffmpeg',
                '-nostdin',
                '-v',
                'error',
                '-f',
                'lavfi',
                '-i',
                'color=c=red:s=700x700',
                '-frames:v',
                '1',
                str(self.album / 'cover.png'),
            ],
            check=True,
        )
        self.album_api(path)
        self.configure(lidarr=True, edit=True)
        self.finish()
        target = self.call('catalog')['rows'][0]
        before = mutagen.File(path).info.md5_signature
        p = {'mid': target['id'], 'cover': 'cover.png'}
        plan = self.call('preview', **p)
        self.assertEqual(plan['cover']['width'], 700)
        self.call('apply', revision=plan['revision'], **p)
        self.assertEqual(mutagen.File(path).info.md5_signature, before)
        self.assertEqual(mutagen.File(path).pictures[0].data, (self.album / 'cover.png').read_bytes())
        with self.assertRaises(Review):
            self.call('preview', **p)

    def test_refresh_scoped_to_jellyfin_path_and_no_replay(self):
        path = self.make_verified_song()
        self.album_api(path)
        self.db.put(
            'discovery', {'jellyfin': {'url': 'https://jelly.invalid', 'scope': 'a' * 32, 'secret': 'key'}}
        )
        self.configure(lidarr=True, jellyfin=True)
        with patch.object(services, 'request', return_value={'Items': []}):
            self.finish()
        mid = self.call('catalog')['rows'][0]['id']
        p = {'mid': mid, 'service': 'jellyfin', 'receipt': self.call('detail', mid=mid)['receipt']}
        with patch.object(services, 'request', return_value=204) as api:
            self.call('refresh', **p)
            with self.assertRaises(Review):
                self.call('refresh', **p)
        api.assert_called_once()
        self.assertEqual(
            api.call_args.kwargs['data']['Updates'],
            [{'Path': '/music/Artist/Album/song.flac', 'UpdateType': 'Modified'}],
        )

    def test_large_lidarr_listing_split_across_utf8_chunks(self):
        import json

        data = [{'id': n, 'artistName': 'Große Bühne 😃 ' + str(n)} for n in range(1, 105)]
        encoded = json.dumps(data, ensure_ascii=False).encode()
        self.assertEqual(list(services._objects(encoded[i : i + 7] for i in range(0, len(encoded), 7))), data)
        for malformed in (b'[{},]', b'[{"id":2}', b'[{}]{}', b'{}', b'[1]'):
            with self.assertRaises(Review):
                list(services._objects([malformed]))

    def test_large_catalogue_does_not_exceed_shared_full_json_limit(self):
        api = MagicMock()
        api.get.side_effect = Review('API-Antwort zu groß für den begrenzten Arbeitsspeicher')
        api.cfg = self.db.config
        api.ctx = self.ctx
        with patch('requests.Session') as factory:
            get = factory.return_value.__enter__.return_value.get
            response = get.return_value.__enter__.return_value
            response.status_code = 200
            response.iter_content.return_value = [b'[{"id":1}', b',{"id":20}]']
            self.assertEqual(services.artists(api), [1, 20])
            self.assertEqual(get.call_args.args[0], 'https://lidarr.invalid/api/v1/artist')
            self.assertTrue(get.call_args.kwargs['stream'])
            self.assertFalse(get.call_args.kwargs['allow_redirects'])

    def test_recheck_only_if_explicit_or_file_changes(self):
        (self.album / 'unclear.mp3').write_bytes(b'unknown')
        self.configure()
        with patch('library47_files.verify_copy', side_effect=Review('inconclusive')) as codec:
            self.finish()
            mid = self.call('catalog')['rows'][0]['id']
            self.call('schedule')
            self.finish()
            self.assertEqual(codec.call_count, 1)
            self.call('recheck', mid=mid)
            self.call('schedule')
            self.finish()
            self.assertEqual(codec.call_count, 2)

    def test_receipt_reconciliation_never_retries_exchange(self):
        path = self.make_verified_song()
        self.album_api(path)
        self.configure(lidarr=True, edit=True)
        self.finish()
        p = {'mid': self.call('catalog')['rows'][0]['id'], 'tags': {'title': 'New'}}
        preview = self.call('preview', **p)
        original = path.read_bytes()
        with patch('library47_edit.exchange', side_effect=OSError('failure')) as swap:
            with self.assertRaises(OSError):
                self.call('apply', revision=preview['revision'], **p)
            rec = self.call('status')['backups'][0]
            self.assertEqual(rec['state'], 'pending')
            outcome = self.call('reconcile', token=rec['token'], proof=rec['proof'])
            self.assertEqual(outcome['state'], 'unchanged')
            self.assertEqual(swap.call_count, 1)
        self.assertEqual(original, path.read_bytes())

    def test_changed_window_interrupts_read_and_resumes(self):
        (self.album / 'one.flac').write_bytes(b'old')
        self.configure()

        def blackout(*args):
            self.ctx['maintenance'] = lambda: False
            return {}

        with patch.object(files, 'analyze', side_effect=blackout):
            self.tick()
        self.assertEqual(self.call('status')['summary']['state'], 'paused')
        self.assertEqual(self.call('catalog')['rows'], [])
        self.ctx['maintenance'] = lambda: True
        with patch.object(files, 'verify_copy', side_effect=Review('unknown')):
            self.finish()
        self.assertEqual(len(self.call('catalog')['rows']), 1)
