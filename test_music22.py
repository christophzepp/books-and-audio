import copy
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

import music22 as app
import music_audio as audio
from music_lidarr import Lidarr, upgrade, Review, relative

CODECS = bool(shutil.which('ffmpeg') and importlib.util.find_spec('mutagen'))
QUALITY = {'quality': {'id': 2, 'name': 'FLAC'}}
PROFILE = {
    'id': 12,
    'items': [{'quality': {'id': 1}, 'allowed': True}, dict(QUALITY, allowed=True)],
    'upgradeAllowed': True,
    'cutoff': 2,
}


def generate(path):
    import mutagen

    subprocess.run(
        [
            'ffmpeg',
            '-nostdin',
            '-v',
            'error',
            '-f',
            'lavfi',
            '-i',
            'sine=frequency=440:duration=1',
            '-metadata',
            'title=First',
            str(path),
        ],
        check=True,
    )
    file = mutagen.File(path, easy=True)
    file['musicbrainz_albumid'] = 'm-release'
    file['musicbrainz_trackid'] = 'm-recording'
    file['musicbrainz_releasetrackid'] = 'm-track'
    file.save()
    os.utime(path, (1000, 1000))


class Service:
    def __init__(self, path):
        self.path = path
        self.row = dict(
            id=1,
            downloadId='SAB_1',
            downloadClient='SABnzbd',
            artistId=2,
            albumId=3,
            title='Artist - Test',
            sizeleft=0,
            status='completed',
            protocol='usenet',
            trackedDownloadState='importFailed',
            outputPath='/ssd_downloads/incoming/release',
        )
        self.track = dict(
            id=4,
            artistId=2,
            albumId=3,
            title='First',
            mediumNumber=1,
            trackNumber='1',
            foreignTrackId='m-track',
            foreignRecordingId='m-recording',
            duration=1000,
            hasFile=False,
            trackFileId=0,
        )
        self.album = dict(
            id=3,
            title='Album',
            artistId=2,
            foreignAlbumId='m-album',
            releases=[dict(id=5, monitored=True, trackCount=2, foreignReleaseId='m-release')],
        )
        self.profile = copy.deepcopy(PROFILE)
        self.ready = False
        self.revision = 5
        self.calls = []
        self.bodies = []
        self.drop = False
        self.active = False
        self.unmapped = []
        self.commands = []

    def request(self, url, params, headers, data=None, method=None, auth=None):
        self.calls.append(url.split('/api/v1/')[-1])
        if url.startswith('http://sab/'):
            row = dict(nzo_id='SAB_1', category='music', status='Completed', storage=self.row['outputPath'])
            return {'history': {'slots': [row]}, 'queue': {'slots': [row] if self.active else []}}
        route = self.calls[-1]
        if route == 'system/status':
            return dict(appName='Lidarr', version='3.1.6.5079')
        if route == 'queue':
            return dict(records=[self.row], totalRecords=1)
        if route == 'history':
            entries = [dict(id=7, eventType='grabbed', artistId=2, albumId=3, downloadId='SAB_1')]
            if self.ready:
                entries.append(
                    dict(
                        id=9,
                        eventType='trackFileImported',
                        albumId=3,
                        trackId=4,
                        data=dict(
                            fileId='10',
                            droppedPath=self.bodies[0]['files'][0]['path'],
                            importedPath='/data/music/A/First.flac',
                        ),
                    )
                )
            return dict(records=entries, totalRecords=len(entries))
        if route == 'artist/2':
            return dict(id=2, artistName='Artist', qualityProfileId=12)
        if route == 'qualityprofile/12':
            return self.profile
        if route == 'album/3':
            return self.album
        if route == 'track':
            return [
                dict(self.track, hasFile=self.ready, trackFileId=10 if self.ready else 0),
                dict(self.track, id=6, title='Missing', trackNumber='2'),
            ]
        if route == 'trackfile':
            if params.get('unmapped') == 'true':
                return self.unmapped
            return [dict(id=10, path='/data/music/A/First.flac', quality=QUALITY)] if self.ready else []
        if route == 'manualimport':
            return [
                dict(
                    path=self.row['outputPath'] + '/First.flac',
                    size=self.path.stat().st_size,
                    artist={'id': 2},
                    album={'id': 3},
                    albumReleaseId=self.revision,
                    tracks=[self.track],
                    downloadId='SAB_1',
                    quality=QUALITY,
                    rejections=[],
                )
            ]
        if route == 'command' and data:
            self.bodies.append(data)
            if self.drop:
                raise TimeoutError
            return dict(id=8)
        if route == 'command':
            return self.commands
        if route == 'command/8':
            return dict(id=8, status='completed')
        raise AssertionError('Unknown route ' + route)


class MusicTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        self.allowed = True
        self.notes = []
        self.ctx = dict(
            root=home / 'db',
            media_allowed=lambda: self.allowed,
            seal=lambda s: 'enc:' + s,
            unseal=lambda s: s[4:],
            notify=lambda *a: self.notes.append(a),
            ai=lambda t, p: {'task': t, 'fields': list(p)},
        )
        self.download = home / 'inbox'
        self.stage = home / 'work'
        self.stage.mkdir()
        self.path = self.download / 'incoming/release/First.flac'
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(b'preview data')
        os.utime(self.path, (1000, 1000))
        self.service = Service(self.path)
        for obj, key, value in [(app, 'STAGE', self.stage), (app, 'DOWNLOADS', self.download)]:
            p = patch.object(obj, key, value)
            p.start()
            self.addCleanup(p.stop)
        net = patch('music_lidarr.request', side_effect=self.service.request)
        net.start()
        self.addCleanup(net.stop)
        self.call(
            'save',
            enabled=True,
            url='http://lidarr',
            sab_url='http://sab',
            key='private',
            sab_key='private2',
            gate_confirmed=True,
            sole_owner=True,
        )

    def call(self, action, **kw):
        return app.handle(action, kw, self.ctx)

    def preview(self):
        app.tick(self.ctx)
        self.case = self.call('status')['jobs'][0]
        self.assertEqual(self.case['status'], 'ready', self.case['reason'])
        return self.case

    def trial(self):
        self.preview()
        self.call('trial', id=self.case['id'], revision=self.case['revision'])
        app.tick(self.ctx)

    def test_idle_100_cycles_and_ui_never_touch_media(self):
        self.allowed = False
        with patch.object(app, 'inventory', side_effect=AssertionError):
            for _ in range(100):
                app.tick(self.ctx)
                self.call('status')
            self.assertEqual(self.service.calls, ['system/status', 'queue'])
        self.allowed = True
        job = self.preview()
        info = self.call('history', id=job['id'])
        self.assertEqual(info['plan']['missing'], ['Missing'])
        self.assertEqual(len(info['plan']['actions']), 1)
        for _ in range(100):
            app.tick(self.ctx)
        self.assertEqual(self.service.calls.count('manualimport'), 1)
        self.assertEqual(self.service.bodies, [])

    def test_different_edition_fails_closed(self):
        self.service.revision = 8
        app.tick(self.ctx)
        item = self.call('status')['jobs'][0]
        self.assertEqual(item['status'], 'review')
        self.assertIn('Ausgabe', item['reason'])
        self.assertEqual(self.service.bodies, [])

    def test_active_sab_and_hold(self):
        self.service.active = True
        self.trial()
        self.assertIn('arbeitet', self.call('status')['jobs'][0]['reason'])
        self.assertFalse(self.service.bodies)

    def test_webhook_untrusted_and_refresh(self):
        self.preview()
        self.call('webhook', eventType='ImportFailure', path='/etc', downloadId='forged')
        self.call('webhook', eventType='ImportFailure')
        app.tick(self.ctx)
        self.assertEqual(self.service.calls.count('manualimport'), 1)
        self.assertEqual(self.service.calls.count('queue'), 2)
        with self.assertRaises(ValueError):
            self.call('webhook', eventType='delete')
        self.assertEqual(self.call('status')['jobs'][0]['download'], 'SAB_1')

    def test_changed_since_approval(self):
        item = self.preview()
        self.call('trial', id=item['id'], revision=item['revision'])
        self.path.write_bytes(b'updated')
        os.utime(self.path, (1000, 1000))
        app.tick(self.ctx)
        self.assertFalse(self.service.bodies)
        self.assertNotEqual(item['revision'], self.call('status')['jobs'][0]['revision'])

    def test_key_and_automatic_boundaries(self):
        self.assertNotIn('private', str(self.call('status')))
        with self.assertRaises(ValueError):
            self.call('save', url='http://other')
        with self.assertRaises(ValueError):
            self.call('auto', enabled=True)
        with self.assertRaises(ValueError):
            self.call('save', quiet=1)
        with self.assertRaises(ValueError):
            self.call('save', url='http://user:pass@bad/', key='other')
        with self.assertRaises(ValueError):
            self.call('save', protected_tags=[True])

    def test_metadata_and_paths_protected(self):
        for p in [
            '/ssd_downloads',
            '/ssd_downloads/..',
            '/ssd_downloads/x//file',
            '/ssd_downloads_other/path',
            '/ssd_downloads/../audio',
            '/ssd_downloads/x\n',
        ]:
            with self.assertRaises(Review):
                relative(p, '/ssd_downloads')
        self.path.with_name('escape').symlink_to(self.path)
        app.tick(self.ctx)
        self.assertIn('Verknüpfung', self.call('status')['jobs'][0]['reason'])

    def test_profile_order(self):
        low = {'quality': {'id': 1}}
        self.assertTrue(upgrade(PROFILE, low, QUALITY))
        self.assertFalse(upgrade(PROFILE, QUALITY, low))
        self.assertFalse(upgrade(dict(PROFILE, upgradeAllowed=False), low, QUALITY))
        self.assertFalse(upgrade(dict(PROFILE, cutoff=1), low, QUALITY))
        with self.assertRaises(Review):
            upgrade(PROFILE, None, {'quality': {'id': 3}})

    def test_folder_limited_rescan(self):
        self.service.unmapped = [dict(id=11, path='/data/music/A/First.mp3', size=790)]
        entry = self.call('unmapped')['groups'][0]
        self.allowed = False
        with self.assertRaises(ValueError):
            self.call('rescan', **entry)
        self.allowed = True
        self.call('rescan', **entry)
        with self.assertRaises(ValueError):
            self.call('rescan', **entry)
        self.assertEqual(self.service.bodies[0]['folders'], ['/data/music/A'])
        self.assertFalse(self.service.bodies[0]['addNewArtists'])

    @unittest.skipUnless(CODECS, 'ffmpeg and mutagen required')
    def test_trial_real_audio_to_destination_and_auto(self):
        self.path.unlink()
        generate(self.path)
        old = self.path.read_bytes()
        self.trial()
        self.assertEqual(len(self.service.bodies), 1, self.call('status'))
        body = self.service.bodies[0]
        self.assertFalse(body['replaceExistingFiles'])
        self.assertEqual(body['importMode'], 'copy')
        self.assertNotIn('downloadId', body['files'][0])
        self.assertTrue(body['files'][0]['disableReleaseSwitching'])
        self.assertEqual(body['files'][0]['trackIds'], [4])
        self.assertEqual(old, self.path.read_bytes())
        self.assertEqual(self.call('status')['pending'], 1)
        app.tick(self.ctx)
        self.assertFalse(self.call('status')['auto'])
        self.service.ready = True
        app.tick(self.ctx)
        self.assertTrue(self.call('status')['auto'])
        self.assertEqual(self.call('status')['jobs'][0]['status'], 'verified')
        self.call('save', cover=False)
        self.assertFalse(self.call('status')['tested'])

    @unittest.skipUnless(CODECS, 'ffmpeg and mutagen required')
    def test_ambiguous_network_never_submits_twice(self):
        self.path.unlink()
        generate(self.path)
        self.service.drop = True
        self.trial()
        for _ in range(5):
            app.tick(self.ctx)
        self.assertEqual(self.call('status')['jobs'][0]['status'], 'uncertain')
        with self.assertRaises(ValueError):
            self.call('retry', id=self.case['id'])
        self.service.commands = [dict(name='ManualImport', id=8, body=self.service.bodies[0])]
        self.service.ready = True
        app.tick(self.ctx)
        self.assertTrue(self.call('status')['tested'])
        self.assertEqual(len(self.service.bodies), 1)

    @unittest.skipUnless(CODECS, 'ffmpeg and mutagen required')
    def test_edited_mp3_and_flac_identical_pcm(self):
        self.path.unlink()
        for ext in ('.mp3', '.flac'):
            p = self.path.with_suffix(ext)
            generate(p)
            base = audio.verify_copy(p)
            edits = audio.edit_copy(
                p,
                {'file': p.name, 'tags': {'artist': 'Correct'}},
                dict(app.DEFAULT, gain=True, convert=True),
                base,
                p.parent,
                Path(''),
                {},
            )
            self.assertEqual(audio.verify_copy(p)['pcm'], base['pcm'])
            self.assertEqual(edits['artist'], 'Correct')
            self.assertIn('replaygain_track_gain', edits)

    def test_live_queue_shapes(self):
        # Nine synthetic jobs matching the observed counts only, never real identifiers.
        for i, count in enumerate([12, 12, 1, 0, 0, 0, 0, 0, 0]):
            tracks = [
                dict(title=str(n), id=n, hasFile=n < count, trackFileId=100 + n if n < count else 0)
                for n in range(12)
            ]
            files = [dict(id=n + 100, path=f'/data/music/A/{n}.flac') for n in range(count)]
            snapshot = Lidarr.snapshot((self.service.album, {'id': i}, tracks, files))
            self.assertEqual(len(snapshot['have']), count)
            self.assertEqual(len(snapshot['missing']), 12 - count)
        self.call('save', upgrades=False)
        self.path.unlink()
        self.path.parent.rmdir()
        with patch.object(
            Lidarr,
            'album',
            return_value=(
                self.service.album,
                {'id': 5},
                tracks,
                [dict(id=100 + n, path='/data/music/A') for n in range(12)],
            ),
        ):
            for t in tracks:
                t.update(hasFile=True, trackFileId=t['id'] + 100)
            app.tick(self.ctx)
        self.assertEqual(self.call('status')['jobs'][0]['status'], 'finished')
        self.assertFalse(self.service.bodies)

    def test_retry_after_unsettled_files(self):
        os.utime(self.path, None)
        app.tick(self.ctx)
        job = self.call('status')['jobs'][0]
        self.assertEqual(job['status'], 'retry')
        os.utime(self.path, (1000, 1000))
        with patch('music22.time.time', return_value=time.time() + 180):
            app.tick(self.ctx)
        self.assertEqual(self.call('status')['jobs'][0]['status'], 'ready')

    def test_upload_limits(self):
        with self.assertRaises(ValueError):
            self.call('metadata_start', name='../source.mp3', size=10)
        with self.assertRaises(ValueError):
            self.call('metadata_start', name='file.mp3', size=2**31)
        row = self.call('metadata_start', name='Source.mp3', size=2)
        with self.assertRaises(ValueError):
            self.call('metadata_chunk', id=row['id'], chunk='QUJD', offset=0)
        self.call('metadata_chunk', id=row['id'], chunk='QUI=', offset=0)
        with self.assertRaises(ValueError):
            self.call('metadata_chunk', id=row['id'], chunk='QUI=', offset=0)
        self.call('metadata_discard', id=row['id'])
        self.assertEqual(self.call('metadata_list')['entries'], [])

    @unittest.skipUnless(CODECS and shutil.which('beet'), 'Beets CLI, ffmpeg and mutagen required')
    def test_real_beets_upload_and_unmodified_audio(self):
        import base64

        self.path.unlink()
        generate(self.path)
        orig = self.path.read_bytes()
        info = self.call('metadata_start', name='First.flac', size=len(orig))
        for i in range(0, len(orig), 4096):
            result = self.call(
                'metadata_chunk', id=info['id'], offset=i, chunk=base64.b64encode(orig[i : i + 4096]).decode()
            )
        self.assertEqual(result['status'], 'ready')
        report = self.call('metadata_inspect', id=info['id'])
        self.assertIn('First', report['beets']['description'])
        self.assertEqual(report['hash'], audio.sha256_file(self.path))
        choices = self.call('metadata_candidates', id=info['id'], artist=2, album=3)
        self.assertEqual(choices['entries'][0]['track'], 4)
        self.assertEqual(orig, self.path.read_bytes())
        self.assertFalse(self.service.bodies)

    def test_defect_quarantine_not_a_client_delete(self):
        import music_defects

        self.service.row['indexer'] = 'Indexer'
        prev = self.preview()
        work = self.stage / 'isolated'
        work.mkdir()
        (work / 'test.flac').write_bytes(b'test')
        actions = []

        def block(api, route, params):
            actions.append((route, params))

        self.ctx['replacement'] = lambda *args: self.fail('External helper requested')
        with app.database(self.ctx) as db:
            job = db.job(prev['id'])
            refresh_info = job['plan']
            job.update(
                defect={'copy': 'test.flac', 'hash': audio.sha256_file(work / 'test.flac')}, work='isolated'
            )
            db.put('auto', True)
            db.put('tested', audio.digest(db.config))
            api = Lidarr(db.config, self.ctx)

            def pages(kind, **params):
                if kind == 'queue':
                    return [] if actions else [self.service.row]
                if kind == 'history':
                    return [dict(id=7, sourceTitle=self.service.row['title'], data={'indexer': 'Indexer'})]
                if not actions or len(actions) > 1:
                    return []
                return [
                    dict(
                        id=55,
                        artistId=2,
                        albumIds=[3],
                        sourceTitle=self.service.row['title'],
                        indexer='Indexer',
                    )
                ]

            original_get = api.get
            self.service.album['monitored'] = True
            def get(route, **kw):
                if route == 'artist/2':
                    return dict(id=2, artistName='Artist', monitored=True, foreignArtistId='artist')
                if route == 'importlistexclusion':
                    return []
                return original_get(route,**kw)

            with (
                patch.object(api, 'get', side_effect=get),
                patch.object(api, 'pages', side_effect=pages),
                patch.object(api, 'plan', return_value=refresh_info),
                patch.object(music_defects, 'delete', side_effect=block),
            ):
                music_defects.quarantine(db, api, self.ctx, job, int(time.time()))
                self.assertEqual(job['replacement']['state'], 'sent')
                self.assertEqual(job['replacement']['id'], 8)
                self.assertEqual(self.service.bodies, [dict(name='AlbumSearch', albumIds=[3])])
                self.assertEqual(actions[0][0], 'queue/1')
                self.assertEqual(actions[0][1]['removeFromClient'], 'false')
                self.assertEqual(actions[0][1]['skipRedownload'], 'true')
                with self.assertRaises(Review):
                    music_defects.replacement(db, self.ctx, job, int(time.time()))
                with self.assertRaises(Review):
                    music_defects.restore(db, api, self.ctx, job, 66)
                music_defects.restore(db, api, self.ctx, job, 55)
                self.assertEqual(actions[-1][0], 'blocklist/55')
                self.assertEqual(job['status'], 'stopped')

    def test_alternate_clients(self):
        import music_clients
        from types import SimpleNamespace
        from xmlrpc.client import dumps

        def fetch(route, **kw):
            return {
                '': dumps(([['a' * 40, 'name', 0, 100, 100, 0, 2000, 0, 1, 10, 'music',
                              '/downloads/name', '/downloads', 0, 0]],), methodresponse=True).encode(),
                '/api/v1/auth/login': dict(token='fixture.token'),
                '/api/v1/categories': dict(categories=[dict(index=1, name='music',save_path='/downloads')]),
                '/api/v1/downloads': dict(downloads=[]),
                '/api/v1/shared': dict(shared=[dict(hash='b'*32, name='name', incomplete=False,
                                                   directory='/downloads', size_bytes=100)]),
                '/api/v2/torrents/info': [
                    dict(
                        hash='AB',
                        name='name',
                        category='music',
                        content_path='/downloads/name',
                        state='stoppedUP',
                        progress=1,
                        ratio=2,
                        seeding_time=90000,
                    )
                ],
                '/api/v2/auth/login': b'Ok.',
                '/api/v0/transfers/downloads': [
                    dict(
                        username='a',
                        directories=[dict(directory='name', files=[dict(state='Completed, Succeeded')])],
                    )
                ],
                '/transmission/rpc': dict(
                    result='success',
                    arguments=dict(
                        torrents=[
                            dict(
                                hashString='AB',
                                name='name',
                                status=0,
                                labels=['music'],
                                downloadDir='/downloads',
                                uploadRatio=2,
                                secondsSeeding=90000,
                                percentDone=1,
                                error=0,
                            )
                        ]
                    ),
                ),
                '/jsonrpc': dict(
                    result=[
                        dict(NZBID=1, NZBName='name', Category='music', Status='SUCCESS/ALL', DestDir='/d')
                    ]
                ),
                '/api': dict(
                    history=dict(slots=[dict(nzo_id='s', name='n', status='Completed', storage='/d')]),
                    queue=dict(slots=[]),
                ),
                '/json': dict(
                    result=True
                    if kw.get('json', {}).get('id') == 1
                    else {
                        'torrents': {
                            'AB': dict(
                                name='name',
                                label='music',
                                save_path='/downloads',
                                state='Paused',
                                progress=100,
                                ratio=2,
                                seeding_time=90000,
                            )
                        }
                    }
                ),
                '/gui/token.html': b'<div id="token">test</div>',
                '/gui/': dict(
                    torrents=[
                        ['AB', 0, 'name', 0, 1000, 0, 0, 2000, 0, 0, 0, 'music']
                        + [0] * 14
                        + ['/downloads/name']
                    ]
                ),
            }[route]

        session = SimpleNamespace(
            user='test', key='test', fetch=fetch, http=SimpleNamespace(close=lambda: None)
        )
        with patch.object(music_clients, 'Session', return_value=session):
            for kind in music_clients.CLIENTS:
                cfg = dict(kind=kind, category='music', seed_ratio=1, seed_hours=24)
                result = music_clients.inspect(cfg, self.ctx)
                self.assertTrue(result[-1]['complete'], kind)
                if kind in ('soularr', 'slskd', 'utorrent', 'rtorrent', 'amule'):
                    self.assertFalse(result[0]['eligible'])
                if kind in ('transmission', 'qbittorrent', 'deluge'):
                    self.assertTrue(result[0]['eligible'])
                    cfg['seed_ratio'] = 4
                    self.assertFalse(music_clients.inspect(cfg, self.ctx)[0]['eligible'])
        self.call(
            'profile', name='Other', kind='nzbget', url='https://nzbget', category='music', key='zz-secret'
        )
        self.assertNotIn('zz-secret', str(self.call('profiles')))
        self.call('save', client='Other', source='Other')
        with self.assertRaises(ValueError):
            self.call('profile', name='Other', remove=True)

    @unittest.skipUnless(CODECS, 'ffmpeg and mutagen required')
    def test_quality_upgrade_with_verified_downgrade_and_expiry(self):
        library = self.stage.parent / 'library'
        library.mkdir()
        old = library / 'Before.mp3'
        generate(old)
        self.path.unlink()
        generate(self.path)
        existing = dict(
            id=19,
            path='/data/music/Before.mp3',
            size=old.stat().st_size,
            quality={'quality': {'id': 1, 'name': 'MP3'}},
        )
        original = self.service.request

        def server(url, params, headers, data=None, method=None, auth=None):
            if not self.service.ready and url.endswith('/trackfile'):
                return [existing]
            response = original(url, params, headers, data, method, auth)
            if not self.service.ready and url.endswith('/track'):
                response[0].update(hasFile=True, trackFileId=19)
            return response

        (library / 'A').mkdir()
        with patch.object(app, 'LIBRARY', library), patch('music_lidarr.request', side_effect=server):
            self.trial()
            self.assertEqual(len(self.service.bodies), 1, self.call('status'))
            self.service.ready = True
            app.tick(self.ctx)
            job = self.call('history', id=self.case['id'])
            self.assertEqual(job['status'], 'verified')
            self.assertEqual(job['backups'][0]['hash'], audio.sha256_file(old))
            with self.assertRaises(ValueError):
                self.call('purge', id=job['id'])
            work = self.stage / job['work']
            copied = work / job['evidence'][0]['path']
            shutil.copyfile(copied, library / 'A/First.flac')
            with (
                patch('music_recovery.verify_copy', side_effect=Review('Ziel unbestätigt')),
                self.assertRaises(ValueError),
            ):
                self.call('rollback', id=job['id'], revision=job['plan']['revision'])
            self.assertEqual(list(self.stage.iterdir()), [work])
            self.call('rollback', id=job['id'], revision=job['plan']['revision'])
            self.assertEqual(self.service.bodies[1]['files'][0]['quality'], existing['quality'])
            self.assertEqual(self.service.bodies[1]['files'][0]['trackIds'], [4])
            with self.assertRaises(ValueError):
                self.call('rollback', id=job['id'], revision=job['plan']['revision'])

    @unittest.skipUnless(CODECS, 'ffmpeg and mutagen required')
    def test_purge_only_unchanged_owned_files_after_retention(self):
        self.path.unlink()
        generate(self.path)
        self.trial()
        self.service.ready = True
        app.tick(self.ctx)
        job = self.call('history', id=self.case['id'])
        work = self.stage / job['work']
        unknown = work / 'keep.jpg'
        unknown.write_bytes(b'unknown')
        with patch('music22.time.time', return_value=job['expires'] + 1):
            with self.assertRaises(ValueError):
                self.call('purge', id=job['id'])
            self.assertTrue(unknown.exists())
            unknown.unlink()
            self.call('purge', id=job['id'])
        self.assertFalse(work.exists())
        self.assertTrue(self.path.exists())

    def test_discography_gaps_are_read_only(self):
        item = self.preview()
        candidate = dict(self.service.track, id=42, albumId=15, trackFileId=90, hasFile=True)
        other = dict(
            candidate, id=43, title='Missing', foreignRecordingId='different-recording', duration=9500
        )
        base = self.service.request

        def server(url, params, headers, data=None, method=None, auth=None):
            if url.endswith('/track') and params.get('artistId'):
                return [candidate, other]
            if url.endswith('/album'):
                return [{'id': 15, 'artistId': 2, 'title': 'Alternative', 'albumType': 'Single'}]
            return base(url, params, headers, data, method, auth)

        with patch('music_lidarr.request', side_effect=server):
            report = self.call('gaps', id=item['id'], ai=True)
            self.call('gaps', id=item['id'])
        self.assertEqual(len(report['gaps']), 2)
        self.assertEqual(report['gaps'][0]['alternatives'][0]['status'], 'Gleiche Aufnahme')
        self.assertEqual(report['gaps'][1]['alternatives'][-1]['status'], 'Nur gleicher Titel')
        self.assertEqual(report['ai']['task'], 'music.gaps')
        self.assertEqual(len(self.call('history', id=item['id'])['gapHistory']), 1)
        self.assertFalse(self.service.bodies)

    def test_nine_stale_queue_items_survive_one_pass(self):
        self.call('save', upgrades=False)
        counts = [12, 12, 1, 0, 0, 0, 0, 0, 0]
        rows = [
            dict(
                self.service.row,
                albumId=i + 10,
                downloadId='synthetic-' + str(i),
                id=1000 + i,
                outputPath=f'/ssd_downloads/incoming/release-{i}',
            )
            for i in range(len(counts))
        ]

        def album(row):
            n = counts[row['albumId'] - 10]
            tracks = [
                dict(title=str(i), hasFile=i < n, trackFileId=100 + i if i < n else 0) for i in range(12)
            ]
            files = [dict(id=100 + i, path=f'/data/music/A/{i}.flac') for i in range(n)]
            return self.service.album, {'id': 5}, tracks, files

        with (
            patch.object(Lidarr, 'queue', return_value=rows),
            patch.object(Lidarr, 'album', side_effect=album),
        ):
            for _ in range(9):
                app.tick(self.ctx)
            self.call('poll')
        status = self.call('status')
        self.assertEqual(status['counts'], {'finished': 2, 'review': 7})
        self.assertEqual(sorted(j['missing'] for j in status['jobs']), [0, 0, 11] + [12] * 6)
        self.assertFalse(self.service.bodies)


if __name__ == '__main__':
    unittest.main()
