"""Offline release evidence and Lidarr readback against an actual Store."""
from copy import deepcopy
import os
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import wave

from mutagen.id3 import TALB, TPE1, TPE2, TIT2, TXXX, UFID
from mutagen.wave import WAVE

import music22
import music_discovery53 as app
from music_audio import Review, sha256_file, stamp


def uuid(i):
    return '10000000-1000-1000-8000-' + str(i).zfill(12)


ARTIST, GROUP, RELEASE, TRACK, RECORDING = map(uuid, range(1, 6))


class Lidarr:
    def __init__(self):
        self.artist = dict(id=14, artistName='Gruppe', foreignArtistId=ARTIST, path='/data/music/Gruppe',
                           qualityProfileId=2, metadataProfileId=8, monitored=True, monitorNewItems='all', tags=[5])
        self.edition = dict(foreignReleaseId=RELEASE, trackCount=12, status='Official')
        self.album = dict(artist=dict(artistName='Gruppe', foreignArtistId=ARTIST), title='Album',
                          foreignAlbumId=GROUP, albumType='Album', images=[], releases=[self.edition])
        self.rows = {'album/lookup': [self.album], 'artist': [self.artist], 'importlistexclusion': [],
                     'rootfolder': [dict(path='/data/music')], 'album': [], 'track': [],
                     'qualityprofile': [dict(id=4)], 'metadataprofile': [dict(id=9)]}
        self.writes = []
        self.failure = ''
        self.queue_rows = []

    def queue(self):
        return self.queue_rows

    def check_idle(self):
        pass

    def get(self, route, **params):
        if route == 'album/lookup':
            assert params == {'term': 'lidarr:' + GROUP}
        if route in ('album', 'track'):
            assert params == {'artistId': 14}
        return deepcopy(self.rows[route])

    def call(self, route, data):
        self.writes.append((route, deepcopy(data)))
        if self.failure == 'timeout':
            raise TimeoutError('secret')
        who = data['artist']
        if not self.rows['artist']:
            self.artist = dict(who, id=14, path='/data/music/' + who['artistName'])
        if self.failure == 'changed':
            self.artist['tags'] = [6]
        self.rows['album/88'] = dict(data, id=88, artistId=14)
        self.rows['artist/14'] = self.artist
        return deepcopy(self.rows['album/88'])


class Add(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        base = Path(root.name).resolve()
        archive, self.library = base / 'rest', base / 'library'
        archive.mkdir()
        self.library.mkdir()
        self.source = archive / 'song.wav'
        self.ctx = {'media_allowed': lambda: True}
        sql = sqlite3.connect(':memory:', isolation_level=None)
        self.addCleanup(sql.close)
        self.db = music22.Store(sql)
        self.db.config.update(enabled=True, gate_confirmed=True, sole_owner=True, recommendations=True,
                              url='http://lidarr', secret='sealed', protected_tags=[4], quiet=0)
        self.options = deepcopy(app.pipeline.DEFAULT)
        self.options.update(enabled=True, catalogue=True)
        self.options['permissions']['add'] = True
        app.pipeline._save(self.db, dict(options=self.options))
        self.api = Lidarr()
        for p in (patch.object(app, 'ARCHIVE', archive), patch.object(music22, 'LIBRARY', self.library),
                  patch.object(os, 'fstatvfs', return_value=SimpleNamespace(f_flag=os.ST_RDONLY))):
            p.start()
            self.addCleanup(p.stop)
        self.row = dict(source=self.source.name, artist='Gruppe', title='Album', mbid=ARTIST, gid=GROUP,
                        ver=RELEASE, tid=TRACK, rec=RECORDING, known=[14, 'Gruppe'], typ=[])
        self.row['proof53'] = {k: self.row[k] for k in (*app.IDS, 'title', 'artist')}
        self.row['proof53'].update(official=True, song='Lied', ms=11000)
        self.tagged()

    def tagged(self, rec=RECORDING, release=RELEASE, track=TRACK, artist='Gruppe', title='Lied'):
        with wave.open(str(self.source), 'wb') as sound:
            sound.setparams((1, 2, 44100, 0, 'NONE', 'uncompressed'))
            sound.writeframes(bytes(2*44100*11))
        item = WAVE(self.source)
        item.add_tags()
        for frame, value in [(TIT2, title), (TPE1, artist), (TPE2, 'Gruppe'), (TALB, 'Album')]:
            item.tags.add(frame(encoding=3, text=[value]))
        if rec:
            item.tags.add(UFID(owner='http://musicbrainz.org', data=rec.encode()))
        for key, value in [('Album', release), ('Release Track', track)]:
            if value:
                item.tags.add(TXXX(encoding=3, desc='MusicBrainz ' + key + ' Id', text=[value]))
        item.save()
        self.row.update(stamp=stamp(self.source.stat()), sha=sha256_file(self.source))

    def submit(self, approval=None):
        return app.execute(self.ctx, self.db, self.api, self.row, approval=approval)

    def commit(self):
        preview = self.submit()
        self.assertEqual(preview['state'], 'ready')
        self.assertEqual(self.api.writes, [])
        self.assertNotIn('sealed', str(preview))
        return self.submit(preview['approve'])

    def new(self):
        self.api.rows['artist'] = []
        self.row.update(known=None, new_artist=ARTIST, quality=4, metadata=9)

    def test_existing_artist_unchanged_unmonitored_and_no_search(self):
        original = deepcopy(self.api.artist)
        result = self.commit()
        self.assertEqual(result['state'], 'created')
        self.assertEqual(result['artist_before'], result['artist_after'])
        self.assertEqual(original, self.api.artist)
        (route, body), = self.api.writes
        self.assertEqual(route, 'album')
        self.assertEqual(body['addOptions'], {'searchForNewAlbum': False})
        self.assertFalse(body['monitored'])
        self.assertNotIn('monitored', body['artist'])
        self.assertEqual(body['images'], [])
        self.assertEqual(sha256_file(self.source), self.row['sha'])
        self.assertRaises(Review, self.submit)

    def test_new_requires_explicit_artist_confirmation_no_separate_post(self):
        self.new()
        self.row.pop('new_artist')
        self.assertRaises(Review, self.submit)
        self.row['new_artist'] = ARTIST
        self.assertEqual(self.commit()['state'], 'created')
        (route, body), = self.api.writes
        self.assertEqual(route, 'album')
        self.assertNotIn('artistId', body)
        self.assertFalse(body['artist']['monitored'])
        self.assertEqual(body['artist']['monitorNewItems'], 'none')
        self.assertEqual(body['artist']['addOptions'], dict(monitor='none', searchForMissingAlbums=False))

    def test_alternative_requires_identical_embedded_recording(self):
        self.row.update(original_ver=uuid(8), original_tid=uuid(9))
        for rec in (None, uuid(12)):
            self.tagged(rec, uuid(8), uuid(9))
            self.assertRaises(Review, self.submit)
        self.tagged(RECORDING, uuid(8), uuid(7))
        self.assertRaises(Review, self.submit)
        self.tagged(RECORDING, uuid(8), uuid(9))
        result = self.commit()
        self.assertTrue(result['alternative'])
        self.assertEqual(result['state'], 'created')

    def test_without_recording_only_release_track_and_labels_match(self):
        self.tagged(None, track=None)
        self.assertRaises(Review, self.submit)
        self.tagged(None, title='Fremdes Lied')
        self.assertRaises(Review, self.submit)
        self.tagged(None)
        self.assertEqual(self.commit()['state'], 'created')

    def test_compilation_independent_performer(self):
        self.new()
        self.row.update(original_ver=uuid(8), original_tid=uuid(9), artist='Various Artists',
                        new_artist=app.VA, mbid=app.VA, typ=['Compilation'])
        self.api.album.update(artist=dict(artistName='Various Artists', foreignArtistId=app.VA),
                              secondaryTypes=['Compilation'])
        self.row['proof53'].update(artist='Various Artists', mbid=app.VA)
        self.tagged(RECORDING, uuid(8), uuid(9))
        self.assertRaises(Review, self.submit)
        self.row['proof53'].update(track_mbid=ARTIST, track_artist='Fremd')
        self.assertRaises(Review, self.submit)
        self.row['proof53']['track_artist'] = 'Gruppe'
        self.assertEqual(self.commit()['state'], 'created')

    def test_duplicate_release_name_occupied_track_and_path_conflicts(self):
        for extra in (dict(title='Al bum'), dict(foreignAlbumId=GROUP), dict(releases=[self.api.edition])):
            self.api.rows['album'] = [dict(dict(artistId=14, foreignAlbumId=uuid(42), title='Alt'), **extra)]
            self.assertRaises(Review, self.submit)
        self.api.rows['album'] = []
        self.api.rows['track'] = [dict(hasFile=True, foreignRecordingId=RECORDING)]
        self.assertRaises(Review, self.submit)
        self.api.rows['track'] = []
        self.new()
        self.api.rows['artist'] = [dict(self.api.artist, artistName='Grüppé', foreignArtistId=uuid(10))]
        self.assertRaises(Review, self.submit)
        self.api.rows['artist'] = []
        (self.library / 'GRUPPE').mkdir()
        self.assertRaises(Review, self.submit)
        self.assertEqual(self.api.writes, [])

    def test_approval_is_bound_to_options_profile_and_edition(self):
        self.assertRaises(Review, self.submit, 'a'*64)
        token = self.submit()['approve']
        self.api.artist['qualityProfileId'] = 7
        self.assertRaises(Review, self.submit, token)
        self.api.artist['qualityProfileId'] = 2
        self.api.edition['trackCount'] += 1
        self.assertRaises(Review, self.submit, token)
        self.api.edition['trackCount'] -= 1
        self.options['permissions']['add'] = False
        app.pipeline._save(self.db, dict(options=self.options))
        self.assertRaises(Review, self.submit, token)
        self.assertEqual(self.api.writes, [])

    def test_uncertain_response_is_not_replayed(self):
        self.api.failure = 'timeout'
        result = self.commit()
        self.assertEqual(result['state'], 'uncertain')
        self.assertNotIn('secret', str(result))
        self.assertRaises(Review, self.submit)
        self.assertEqual(len(self.api.writes), 1)

    def test_profile_readback_mismatch_is_uncertain(self):
        self.api.failure = 'changed'
        self.assertEqual(self.commit()['state'], 'uncertain')
        self.assertRaises(Review, self.submit)

    def test_existing_dated_album_path_and_track_ambiguity(self):
        folder = self.library / 'Gruppe' / 'Album (2005)'
        folder.mkdir(parents=True)
        self.assertRaises(Review, self.submit)
        folder.rmdir()
        self.api.edition.update(trackCount=1, tracks=[dict(foreignRecordingId=uuid(70),
                                                         foreignTrackId=TRACK, title='Lied')])
        self.assertRaises(Review, self.submit)
        self.api.edition['tracks'][0]['foreignRecordingId'] = RECORDING
        self.assertEqual(self.commit()['state'], 'created')

    def test_official_edition_exclusion_protected_artist_and_proof(self):
        self.api.edition['status'] = 'Bootleg'
        self.assertRaises(Review, self.submit)
        self.api.edition['status'] = 'Official'
        self.api.rows['importlistexclusion'] = [dict(foreignId=ARTIST)]
        self.assertRaises(Review, self.submit)
        self.api.rows['importlistexclusion'] = []
        self.api.artist['tags'] = [4]
        self.assertRaises(Review, self.submit)
        self.api.artist['tags'] = []
        for field, value in (('rec', uuid(12)), ('ms', 15000), ('official', False), ('mbid', uuid(16))):
            with self.subTest(field=field):
                old = self.row['proof53'][field]
                self.row['proof53'][field] = value
                self.assertRaises(Review, self.submit)
                self.row['proof53'][field] = old
        self.assertEqual(self.api.writes, [])

    def test_source_window_and_queue_rechecked(self):
        token = self.submit()['approve']
        self.api.queue_rows = [dict(albumId=0)]
        self.assertRaises(Review, self.submit, token)
        self.api.queue_rows = [dict(albumId=41, outputPath='/downloads/song.wav')]
        self.assertRaises(Review, self.submit, token)
        self.api.queue_rows = []
        self.ctx['media_allowed'] = lambda: False
        self.assertRaises(Review, self.submit, token)
        self.ctx['media_allowed'] = lambda: True
        with patch.object(os, 'fstatvfs', return_value=SimpleNamespace(f_flag=0)):
            self.assertRaises(Review, self.submit, token)
        self.row['sha'] = 'f' * 64
        self.assertRaises(Review, self.submit)
        self.source.write_bytes(b'changed')
        self.assertRaises(Review, self.submit, token)
        self.assertEqual(self.api.writes, [])
