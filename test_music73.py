"""Offline handoffs – real local stores, synthetic media, simulated Lidarr."""
import base64
import os
import unittest
from unittest.mock import Mock, patch

import backup25
import imports23
import imports25
import media48
import media69
import music22
import music_batch
import music_import52 as importer
import music_pipeline46 as pipeline
import music_stage56
import test_backup71
import test_music22
import test_music71
import test_music72
import test_music_batch
import test_music_routes52
import test_music_wave_routes53
from music_audio import Review, digest
from music_lidarr import Lidarr


class Music73(unittest.TestCase):
    def fixture(self, cls):
        x = cls()
        self.addCleanup(x.doCleanups)
        x.setUp()
        return x

    @staticmethod
    def grant(db, allowed):
        pipeline._save(db, dict(options=dict(pipeline.DEFAULT, permissions={
            **pipeline.DEFAULT['permissions'], 'import': allowed})))

    def fallback(self, allowed):
        import mutagen
        x = self.fixture(test_music_batch.Batch)
        path = x.source / 'First.flac'
        test_music22.generate(path)
        f = mutagen.File(path, easy=True)
        f['artist'] = 'Artist'
        f.save()
        os.utime(path, (1000, 1000))
        x.call('batch_profile', **dict(x.profile, kind='fallback', auto=True))
        x.call('batch_scan', name='Archiv')
        with music22.database(x.ctx) as db:
            db.put('tested', digest(db.config))
            db.put('auto', True)
            self.grant(db, allowed)
        get = Lidarr.get

        def respond(api, route, **params):
            if route == 'manualimport':
                return [dict(path=params['folder'] + '/source.flac', size=path.stat().st_size,
                             quality=test_music22.QUALITY, artist=dict(id=2), album=dict(id=3),
                             albumReleaseId=5, tracks=[x.case.service.track], rejections=[])]
            return get(api, route, **params)

        self.enterContext(patch.object(Lidarr, 'get', respond))
        self.enterContext(patch('music_metadata.beet', return_value=dict(version='stub', description='')))
        return x

    @unittest.skipUnless(test_music22.CODECS, 'ffmpeg and mutagen required')
    def test_01_fallback_denied_then_reenabled(self):
        x = self.fallback(False)
        self.assertEqual(x.stage()[0]['status'], 'inspected')
        self.assertEqual(x.stage()[0]['status'], 'inspected')
        self.assertFalse(x.case.service.bodies)
        with music22.database(x.ctx) as db:
            self.grant(db, True)
        self.assertEqual(x.stage()[0]['status'], 'sent')
        self.assertEqual(len(x.case.service.bodies), 1)

    @unittest.skipUnless(test_music22.CODECS, 'ffmpeg and mutagen required')
    def test_01_revoked_during_preparation(self):
        x = self.fallback(True)
        def revoke(db, ctx):
            self.grant(db, False)
        with patch('safety50.library', side_effect=revoke) as check:
            music22.tick(x.ctx)
        check.assert_called()
        self.assertFalse(x.case.service.bodies)
        row, = x.call('metadata_list')['entries']
        self.assertIn('nicht freigegeben', row['auto_reason'])
        self.assertEqual(row['status'], 'inspected')

    def single(self):
        x = self.fixture(test_music72.Recovery)
        x.vacant()
        z = x.match['target']
        x.db.db.execute('DELETE FROM jobs')
        x.db.config.update(imports23=imports23.validated(dict(
            ACTIVE_FILTERS=['singles'], exceptions=dict(singles=[75]))))
        x.db.put('config', x.db.config)
        x.db.put('tested', digest(x.db.config))
        album, rel, tracks, files = x.x.albums[1]
        album.update(foreignAlbumId=z['gid'], title=z['album'], albumType='Single', anyReleaseOk=False)
        rel.update(status='Official', foreignReleaseId=z['rel'])
        tracks[0].update(foreignTrackId=z['ft'], title=z['title'], trackNumber=z['pos'],
                         mediumNumber=z['disc'], duration=z['ms'])
        artist = dict(id=z['arid'], foreignArtistId=z['artid'], path=x.db.config['library']+'/Band',
                      artistName=z['artist'], qualityProfileId=2)
        x.api.get.return_value = artist
        return x, artist

    def test_02_single_filter_and_artist_exception(self):
        x, artist = self.single()
        with self.assertRaisesRegex(Review, 'Single'):
            x.submit(confirm=True)
        x.api.call.assert_not_called()
        artist.update(tags=[75])
        self.assertEqual(importer._slot(x.ctx, x.db, x.api, dict(albumId=1), x.match['target']), ({},2,False))
        x.db.config.update(protected_tags=[75])
        with self.assertRaisesRegex(Review, 'geschützt'):
            importer._slot(x.ctx, x.db, x.api, dict(albumId=1), x.match['target'])

    def test_02_single_filter_checked_again_at_handoff(self):
        x, artist = self.single()
        artist.update(tags=[75])
        slot = importer._slot
        x.prepare()
        with patch.object(importer, '_slot', slot), patch.object(importer, 'upgrade',
                side_effect=lambda *args: artist.pop('tags')), self.assertRaisesRegex(Review, 'Single'):
            x.submit(confirm=True)
        x.api.call.assert_not_called()
        self.assertTrue(x.x.source.exists())

    def resumed(self):
        x = self.fixture(test_music72.Recovery)
        x.test_22_confirmed_resume_is_verified_separately_and_idempotent()
        self.assertEqual(x.call('history')['superseded73'], 29)
        self.assertEqual(x.call('history')['index_issue72'], '')
        return x

    def test_03_repeated_verification_crosses_clock_boundary(self):
        t = self.fixture(test_music71.Index)
        x = t.x
        t.db.save(t.job, 'uncertain', 'simulation')
        with patch('time.time', return_value=x.now):
            music22.reconcile(t.db, x.api, x.ctx, t.job, x.now)
        saved = t.db.job(t.job['id'])
        expires = saved['expires']
        for seconds in (1, 7):
            with patch('time.time', return_value=x.now + seconds):
                again = importer.finalize71(x.api, x.ctx, saved)
            self.assertEqual(again['timestamp'], x.now)
            self.assertEqual(saved['expires'], expires)
        self.assertEqual(t.decoder.call_count, 3)
        self.assertFalse(x.tick(expires - x.now - 1))
        self.assertTrue(x.stage.exists())
        self.assertTrue(x.tick(expires - x.now))
        self.assertFalse(x.stage.exists())
        self.assertEqual(x.source.read_bytes(), b'original')
        self.assertEqual(x.library.read_bytes(), b'tagged')
        x.api.call.assert_not_called()

    def test_03_resumed_releases_only_expired_copy(self):
        x = self.resumed()
        key = x.db.get('music72.resume.'+x.job['id'])
        new = x.db.job(key)
        self.assertFalse(list(media69._music_targets(x.db.db, {}, x.db)))
        self.assertTrue(x.x.tick())
        self.assertEqual(x.db.get(music_stage56.STATE)['held'], 0)
        self.assertFalse(x.x.stage.exists())
        self.assertEqual(x.db.job(key), new)
        self.assertTrue((music22.STAGE/new['work']/'1.mp3').is_file())
        self.assertEqual(x.x.source.read_bytes(), b'original')
        self.assertEqual(x.x.library.read_bytes(), b'new')
        self.assertEqual(x.db.job(x.job['id'])['superseded73'], 29)

    def test_03_resumed_manual_cleanup_and_old_conflict(self):
        x = self.resumed()
        old = media48.get(x.ctx, 'music', 'Lidarr-Archiv', '27-1-1')
        x.change(mapping=dict(old['mapping'], recording='other'))
        with self.assertRaisesRegex(ValueError, 'Medienindex'):
            x.call('purge')
        self.assertTrue(x.x.stage.exists())
        x.change(mapping=old['mapping'])
        x.call('purge')
        self.assertFalse(x.x.stage.exists())

    def test_03_resumed_resolves_inbox_without_extending_cleanup_scope(self):
        x = self.resumed()
        def issues(existing=None):
            return list(media69._music(x.ctx['root']/'music.sqlite', {}, existing=existing))
        pointer = 'music72.resume.'+x.job['id']
        key = x.db.get(pointer)
        x.db.put(pointer, None)
        old, = issues()
        x.db.put(pointer, key)
        cfg = dict(x.db.config, interval=3600+x.db.config['interval'])
        x.db.put('config', cfg)
        x.db.config = cfg
        x.db.put('tested', digest(cfg))
        closed, = issues({old['key']:dict(state='open', item=old)})
        self.assertEqual(closed['key'], old['key'])
        self.assertEqual(closed['state'], 'resolved')
        self.assertIn('#29', closed['reason'])
        with self.assertRaises(ValueError):
            x.call('purge')
        self.assertTrue(x.x.stage.exists())

    def test_03_resumed_requires_valid_successor_and_live_index(self):
        x = self.resumed()
        pointer = 'music72.resume.' + x.job['id']
        key = x.db.get(pointer)
        x.db.put(pointer, 'f'*64)
        self.assertTrue(x.call('history')['index_issue72'])
        x.db.put(pointer, key)
        media48.record(x.ctx, 'music', 'Lidarr-Archiv', '29-1-2', present=False)
        self.assertTrue(x.call('history')['index_issue72'])
        with self.assertRaisesRegex(ValueError, 'Medienindex'):
            x.call('purge')
        x.x.tick()
        self.assertTrue(x.x.stage.exists())

    def upload(self):
        x = self.fixture(test_music_wave_routes53.Intake)
        x.call('save', formats=['wav','flac'])
        data = x.path.read_bytes()
        key = x.call('metadata_start', name='Artist - Song.wav', size=len(data))['id']
        for pos in range(0,len(data),16000):
            x.call('metadata_chunk', id=key, chunk=base64.b64encode(data[pos:pos+16000]).decode(), offset=pos)
        proof = dict(tags=dict(title='', artist='', musicbrainz_trackid='', musicbrainz_albumid='',
                               tracknumber=''), samples=120, rate=1)
        with patch('music_metadata.verify_copy',return_value=proof), patch('music_metadata.beet', return_value={}), \
                patch('care23_media.identifiers', return_value={}):
            x.call('metadata_inspect', id=key)
        return x, key

    def test_04_wav_reversible_and_bound_upload_protected(self):
        x, key = self.upload()
        row, = x.call('metadata_list')['entries']
        x.call('metadata_trash', id=key, signature=row['trash_id'], confirm=True)
        item, = x.call('metadata_list')['trash']
        with self.assertRaisesRegex(ValueError,'Aufbewahrungsfrist'):
            x.call('metadata_purge_trash', id=key, signature=item['signature'], confirm=True)
        x.call('metadata_recover', id=key, signature=item['signature'], confirm=True)
        with music22.database(x.ctx) as db:
            db.put('batch',[dict(id=key)])
        self.assertTrue(x.call('metadata_list')['entries'][0]['protected_trash73'])
        with self.assertRaisesRegex(ValueError,'Papierkorb'):
            x.call('metadata_discard', id=key)

    def test_05_recognition_returns_reviewable_album_and_track(self):
        x, key = self.upload()
        api = test_music_routes52.Catalogue()
        album, = api.get('album',artistId=2)
        with patch.object(Lidarr,'album',return_value=(album,album['releases'][0],api.get('track',artistId=2),[])), \
                patch.object(Lidarr,'get',side_effect=api.get), patch.object(Lidarr,'pages',return_value=[]), \
                patch('music_recognition52.recognize',side_effect=test_music_routes52.recognized):
            answer=x.call('metadata_suggest',id=key,artist=2,album=3)
        self.assertEqual(answer['mode'], 'review')
        found = answer['recognition52']
        hit, = found['choices']
        self.assertEqual((found['artist'],hit['album_id'],hit['id']), (2,3,'4'))
        self.assertFalse(hit['existing'] or hit['conflict'])
        self.assertFalse(x.service.bodies)


class Archive73(unittest.TestCase):
    def setUp(self):
        self.x = test_backup71.Archive()
        self.addCleanup(self.x.doCleanups)
        self.ops = self.x.storage()
        self.ctx = dict(root=self.ops.root, media_allowed=lambda:True)
        self.db = self.enterContext(music22.database(self.ctx))
        self.db.config.update(enabled=True, url='http://lidarr.invalid')
        self.db.put('config',self.db.config)
        self.profile = dict(name='Musik',kind='mixed',owner=True,enabled=True,folder='/ssd_downloads/incoming')
        music_batch.configure(self.db, self.profile)

    def save(self, names, interval):
        imports25.configure(self.db, dict(revision=imports25.state(self.db)['revision'], confirm=True,
                                          config=dict(names_ai=names, interval=interval)))

    def test_27_interval_visible_approval_opaque(self):
        self.save(False,300)
        old = backup25.run(self.ops,'settings')
        name = 'music/imports25.profile'
        self.save(True,300)
        self.assertEqual(self.x.changes(old), dict(diff=[],approvals=[name],connections=[]))
        self.save(True,1200)
        self.assertEqual(self.x.changes(old), dict(diff=[name],approvals=[name],connections=[]))
        profile = backup25.export(self.ops)[name]['values']
        self.assertEqual(profile['interval'],1200)
        self.assertFalse(set(profile).intersection({'names_ai','auto','purge_filtered','delete_nzb','dry'}))
        self.assertTrue(imports25.settings(self.db)['names_ai'])

    def test_28_scan_ignored_real_interval_compared(self):
        old = backup25.run(self.ops,'settings')
        folder = self.x.root/'downloads'
        (folder/'incoming').mkdir(parents=True)
        api = Mock()
        api.queue.return_value = []
        with patch.object(music22,'DOWNLOADS',folder.resolve()):
            music_batch.tick(self.db,api,self.ctx,10000)
        self.assertEqual(self.db.get('inputs')['Musik']['count'],0)
        self.assertEqual(self.x.changes(old), dict(diff=[],approvals=[],connections=[]))
        music_batch.configure(self.db, dict(self.profile, interval=7200))
        self.assertEqual(self.x.changes(old)['diff'], ['music/inputs'])
