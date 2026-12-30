"""Non-archive recognition must discover candidates but never authorize a write."""

import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import imports23_matches
import imports25
import imports25_review
import music_evidence22
import music22
import music_batch
import music_pipeline46 as pipe
import music_routes52 as routes
from music_audio import Review, stamp

MBID = '755380db-8f02-40ab-8afb-9821a972ead6'


class Catalogue:
    def get(self, route, **kwargs):
        if route == 'artist':
            return [dict(id=2, artistName='Band', aliases=[{'name': 'Alias'}], path='/data/music/Band',
                         monitored=True)]
        if kwargs.get('artistId') != 2:
            raise AssertionError('unverified artist')
        if route == 'album':
            release = dict(id=5, monitored=True, foreignReleaseId=MBID, status='Official', trackCount=1)
            return [dict(artistId=2, title='LP', id=3, monitored=True, albumType='Album',
                         releases=[release], foreignAlbumId=MBID)]
        if route == 'track':
            return [dict(artistId=2, albumId=3, albumReleaseId=5, trackNumber='1', mediumNumber=1,
                         id=4, title='Titel', duration=120000, hasFile=False, trackFileId=0)]
        raise AssertionError(route)


def recognized(ctx, items, **kwargs):
    return {i['id']: dict(status='ok', artist='Alias', title='Titel', album='LP', confidence=99,
                          aliases=[], acoustic=dict(status='identified', matches=[{}])) for i in items}


class Routes(unittest.TestCase):
    def setUp(self):
        con = sqlite3.connect(':memory:', isolation_level=None)
        self.addCleanup(con.close)
        self.db = music22.Store(con)
        self.api = Catalogue()
        self.db.put(pipe.KEY, {'scope': pipe._scope(self.db), 'options': dict(pipe.DEFAULT, enabled=True, ai=True)})
        self.db.put(imports25.KEY+'profile', {'scope': imports25.scope(self.db), 'values': dict(names_ai=True)})
        self.ctx = {'media_allowed': lambda: True,
                    'ai': lambda *_: dict(ok=True, candidate_id='4', confidence=.99, mode='review', reason='ok')}
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'Alias - Titel.flac'
        self.path.write_bytes(b'local-fixture')
        self.sig = stamp(self.path.stat())
        self.entry = dict(id='sample', name=self.path.name, status='inspected', size=1, proof=dict(
            tags=dict(musicbrainz_albumid='', musicbrainz_releasetrackid=''), samples=120, rate=1))
        model = patch('music_recognition52.recognize', side_effect=recognized)
        self.recognize = model.start()
        self.addCleanup(model.stop)

    def test_watch_and_queue_when_lidarr_has_no_candidates(self):
        for kind in ('watch', 'queue'):
            with self.subTest(kind=kind):
                item = dict(kind=kind, title='', artist='', release='', binding='', candidates=[])
                tracks = [dict(duration=120000, ids=['', '', ''],
                               input52=dict(rel='Folder/' + self.path.name, stamp=self.sig))]
                routes.pipeline(self.db, self.api, self.ctx, item, tracks, pipe.active(self.db), lambda: None)
                report = item['recognition']
                self.assertEqual((report['identified'], report['tracks'][0]['track']), (1, 4))
                self.assertEqual(report['examples'][0]['sound'], 'identified')
                self.assertFalse(item['candidates'][0]['exact'])
                self.assertFalse(item['binding'])
                payload = self.recognize.call_args.args[1][0]
                self.assertEqual(payload['filename'], self.path.name)
                self.assertEqual(payload['signature'], self.sig)
                self.assertEqual(payload['root'], music22.DOWNLOADS)

    def test_fallback_queue_failure_and_protected_names(self):
        row = dict(kind='queue', title='', artist='', release='', candidates=[], queueName52='/private/Title')
        options = pipe.active(self.db)
        routes.pipeline(self.db, self.api, self.ctx, row, [], dict(options, ai=False), lambda: None)
        self.recognize.assert_not_called()
        self.recognize.side_effect = TimeoutError()
        routes.pipeline(self.db, self.api, self.ctx, row, [], options, lambda: None)
        self.assertEqual(self.recognize.call_args.args[1][0]['filename'], 'Title')
        self.assertEqual(row['recognition']['processed'], 0)
        self.assertEqual(row['candidates'], [])
        self.db.put(imports25.KEY+'profile', {})
        self.db.put('options43', dict(collections=True, variations=True, fingerprints=False, repairs=True))
        inp = routes.item(routes.consent(self.db), 1, {}, 120000, filename=self.path.name,
                          folder='Private', root=self.path.parent, rel=self.path.name, signature=self.sig)
        self.assertEqual((inp['filename'], inp['folder']), ('', ''))
        self.assertNotIn('rel', inp)

    def test_manual_missing_artist(self):
        self.db.put('audio-entry:sample', self.entry)
        with patch.object(imports23_matches, 'verify_row', return_value=self.path):
            item = imports23_matches.resolve(self.db, self.api, self.ctx, dict(id='sample', ai=True))
        self.assertEqual(item['artist_id'], 2)
        self.assertEqual(item['choices'][0]['id'], '4')
        self.assertTrue(item['catalog_title'])
        self.assertEqual(self.db.get('audio-entry:sample'), self.entry)

    def test_batch_with_no_ids_reviews_without_submitting(self):
        with patch.object(music_batch, 'verify_row', return_value=self.path):
            music_batch.resolve_automatic(self.db, self.api, self.ctx, self.entry)
        row = self.db.get('audio-entry:sample')
        self.assertEqual(row['recognition52']['choices'][0]['id'], '4')
        self.assertEqual(row['status'], 'inspected')
        self.assertEqual(self.recognize.call_args.args[1][0]['signature'], self.sig)

    def test_direct_and_media_window(self):
        src = [(Path(self.path.name), self.sig)]
        hints = routes.direct(self.db, self.api, self.ctx, src, [dict(duration=120)])
        self.assertEqual(hints['mode'], 'review')
        self.assertEqual(hints['songs52'][0]['track'], 4)
        self.ctx['media_allowed'] = lambda: False
        with self.assertRaises(Review):
            routes.direct(self.db, self.api, self.ctx, src, [dict(duration=120)])
        self.recognize.assert_called_once()

    def test_detached_rechecks_scope_and_never_reserves_a_completed_key(self):
        doc = dict(folder='Folder', entries={self.path.name: self.sig}, files=[
            dict(action='unmatched', path=self.path.name, ms=120000),
            dict(action='missing_album', path='protected.mp3', target={'albumId': 9}),
            dict(action='duplicate', path='duplicate.mp3')])
        guard = dict(scope=['Folder'], active=set(), albums=[9])
        args = self.ctx, routes.consent(self.db), doc, self.db.db, 'guard'
        with patch('music_orphans40.snapshot', return_value=guard) as current, \
                patch.object(routes, 'catalog_matches', return_value=[dict(track=4)]):
            rows = list(routes.detached(*args, root=self.path.parent))
            self.assertEqual(len(rows), 1)
            self.assertTrue(rows[0]['review_only'])
            self.assertEqual(rows[0]['candidates52'][0]['track'], 4)
            self.assertEqual(list(routes.detached(*args, skip={rows[0]['key']})), [])
            self.assertEqual(list(routes.detached(*args, reserve=lambda: False)), [])
            self.recognize.assert_called_once()
            current.side_effect = [guard, dict(guard, scope=[])]
            self.assertEqual(list(routes.detached(*args)), [])

    def test_detached_only_considers_active_official_edition_and_empty_track(self):
        db = self.db.db
        db.executescript("""
            CREATE TABLE Artists(ArtistMetadataId);
            CREATE TABLE ArtistMetadata(Id, Name);
            CREATE TABLE Albums(Id, Title, ArtistMetadataId);
            CREATE TABLE AlbumReleases(Id, AlbumId, Status, Monitored);
            CREATE TABLE Tracks(Id, Title, Duration, AlbumReleaseId, TrackFileId);
            INSERT INTO Artists VALUES(1);
            INSERT INTO ArtistMetadata VALUES(1, 'Alias');
            INSERT INTO Albums VALUES(2, 'LP', 1);
            INSERT INTO AlbumReleases VALUES(3,2,'Official',1),(4,2,'Bootleg',1),(5,2,'Official',0);
            INSERT INTO Tracks VALUES(6,'Titel',120000,3,0),(7,'Titel',120000,4,0),
                (8,'Titel',120000,5,0),(9,'Titel',120000,3,3),(10,'Titel',125000,3,0);
        """)
        hint = recognized(None, [{'id': 'id'}])['id']
        options = routes.catalog_matches(db, hint, 120000, {'albums': set()})
        self.assertEqual([o['track'] for o in options], [6])
        self.assertEqual(routes.catalog_matches(db, hint, 120000, {'albums': {2}}), [])

    def test_explicit_queue_lookup_without_catalogue_artist(self):
        row = dict(title='Unknown', status='completed', artistId=None, trackedDownloadState='importFailed',
                   sizeleft=0, outputPath='/downloads/Unknown')
        with patch.object(imports25_review, 'exact', return_value=(row, None, [])):
            result = imports25_review.suggestions(self.db, self.api, self.ctx, {})
            self.assertEqual(result['artists'][0]['id'], 2)
            payload = self.recognize.call_args.args[1][0]
            self.assertEqual(payload['filename'], 'Unknown')
            self.assertNotIn('rel', payload)
            row['sizeleft'] = 1
            self.assertEqual(imports25_review.suggestions(self.db, self.api, self.ctx, {})['artists'], [])
            self.recognize.assert_called_once()

    def test_untagged_audio_still_supplies_duration(self):
        class Untagged(dict):
            info = type('Info', (), {'length': 88.125})()
        with patch('mutagen.File', return_value=Untagged()):
            self.assertEqual(music_evidence22.metadata(None), {'duration': 88.12})

    def test_scope_and_explicit_alias_can_recheck_exact_album(self):
        item = dict(kind='watch', title='LP', artist='Alias', release=MBID, binding='original', candidates=[])
        tracks = [dict(duration=120000, ids=[MBID] * 3)]
        routes.pipeline(self.db, self.api, self.ctx, item, tracks, pipe.active(self.db), lambda: None)
        self.assertTrue(item['candidates'][0]['exact'])
        item.update(candidates=[], artist='Other')
        routes.pipeline(self.db, self.api, self.ctx, item, tracks, pipe.active(self.db), lambda: None)
        self.assertFalse(item['candidates'][0]['exact'])


class EntryPoints(unittest.TestCase):
    def test_real_watch_and_queue_route_uncertain_tracks(self):
        import test_music_pipeline46 as fixture
        if not fixture.fixture.CODECS:
            self.skipTest('ffmpeg and mutagen required')
        for example in (fixture.Observed, fixture.Queue):
            with self.subTest(case=example.__name__), patch('music_recognition52.recognize', side_effect=recognized), \
                    patch.object(routes, 'artists', return_value=[]):
                case = example('runTest')
                case.setUp()
                try:
                    if example is fixture.Queue:
                        case.cycle()
                    else:
                        case.unknown = case.absent = True
                        case.configure(ai=True)
                        case.scan(300, True)
                    item = case.status()['records'][0]
                    self.assertEqual(item['recognition']['identified'], 1)
                    self.assertFalse(case.service.bodies)
                finally:
                    case.doCleanups()
