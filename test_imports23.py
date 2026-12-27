"""Local-only import suite. Lidarr and metadata traffic stay within test doubles."""

import hashlib
import json
import os
import shutil
import unittest
from unittest.mock import patch

import imports23
import imports23_mapper as mapper
import imports23_matches as matches
import music22
import music_audio
import music_batch
import music_lidarr
import test_music22 as fixture


class Imports(unittest.TestCase):
    setUp = fixture.MusicTest.setUp
    call = fixture.MusicTest.call

    def change(self, **options):
        old = self.call('imports.settings')
        return self.call(
            'imports.configure',
            revision=old['revision'],
            policy=old['policy'],
            options=old['options'] | options,
            confirm=True,
        )

    def test_exact_upstreams_and_used_configuration(self):
        manifest = json.loads((mapper.UPSTREAM.parent / 'sources.json').read_text())
        for file, record in manifest.items():
            self.assertRegex(record['origin'], r'/blob/[0-9a-f]{40}/')
            self.assertEqual(
                hashlib.sha256((mapper.UPSTREAM.parent / file).read_bytes()).hexdigest(), record['sha256']
            )
        settings = mapper.beet_settings(
            dict(imports23.OPTIONS, media=['CD'], countries=['DE'], match_percent=96)
        )
        self.assertEqual(settings['match']['strong_rec_thresh'], 0.04)
        self.assertEqual(settings['match']['preferred']['media'], ['CD'])
        self.assertEqual(settings['plugins'], [])
        self.assertFalse(settings['import']['move'])
        self.assertEqual(settings['import']['quiet_fallback'], 'skip')

    def test_policy_per_category_allow_lists_and_tags(self):
        for category, title in [
            ('records', 'Side A'),
            ('instrumental', 'First (Instrumental)'),
            ('remix', 'First (Club Mix)'),
            ('singles', 'Artist-SINGLE-2025'),
            ('karaoke', 'Karaoke'),
        ]:
            conf = imports23.validated(dict(ACTIVE_FILTERS=[category], exceptions={category: [45]}))
            cfg = {'imports23': conf}
            self.assertIn(imports23.LABELS[category], imports23.filter_reason(cfg, {}, {}, [title]))
            self.assertIsNone(imports23.filter_reason(cfg, {'tags': [45]}, {}, [title]))
            for allowed in ('First (Radio Mix)', 'First (Original Vocal Mix)', 'LP Version', 'Help'):
                self.assertIsNone(imports23.filter_reason(cfg, {}, {}, [allowed]))
        cfg = {
            'imports23': imports23.validated(dict(ACTIVE_FILTERS=['records'], VINYL_RELEASE_TAGS=['Demo']))
        }
        self.assertTrue(imports23.filter_reason(cfg, {}, dict(title='Demo'), []))
        for bad in (
            dict(ACTIVE_FILTERS=['fake']),
            dict(SINGLES_MAX_TRACKS=True),
            dict(exceptions={'records': [0]}),
            dict(REMIX_LET_THROUGH=['*']),
            dict(REMIX_LET_THROUGH=['a * * b']),
        ):
            with self.assertRaises(ValueError):
                imports23.validated(bad)

    def test_current_profile_only_policy_digest_and_waiting_job(self):
        old = self.call('imports.settings')
        with music22.database(self.ctx) as db:
            db.put('tested', music_audio.digest(db.config))
            db.put('auto', True)
        policy = dict(old['policy'], ACTIVE_FILTERS=['singles'])
        self.call('imports.configure', policy=policy, options=old['options'], revision=old['revision'])
        with self.assertRaisesRegex(ValueError, 'Einstellungen'):
            self.call('imports.configure', policy=policy, options=old['options'], revision=old['revision'])
        music22.tick(self.ctx)
        status = self.call('status')
        self.assertFalse(status['tested'] or status['auto'])
        self.assertIn('Lidarr Cleaner', status['jobs'][0]['reason'])
        snapshot = self.call('imports.queue')
        self.assertEqual(snapshot['counts'], {'Import blockiert': 1})
        self.assertEqual(snapshot['rows'][0]['triage'], 'clean')
        self.assertNotIn('private', json.dumps(snapshot))
        self.assertEqual(self.service.bodies, [])
        for bad in ({'interval': 10}, {'confidence': 101}, {'takeout_search': 1}):
            with self.assertRaises(ValueError):
                self.change(**bad)

    def test_queue_complete_not_just_failed_downloads(self):
        self.allowed = False
        with music22.database(self.ctx) as db:
            rows = [
                dict(self.service.row, size=100, sizeleft=40, status='downloading'),
                dict(self.service.row, downloadClient='Torrent', id=2, albumId=None),
                dict(self.service.row, status='failed', id=3),
                dict(self.service.row, trackedDownloadState='importPending', id=4),
            ]
            imports23.census(db, rows, 100)
            imports23.census(db, rows, 200)
        report = self.call('imports.queue')
        self.assertEqual(len(report['counts']), 4)
        self.assertEqual(report['rows'][0]['percent'], 60)
        self.assertEqual(report['rows'][0]['since'], 100)
        self.assertFalse(self.service.calls)
        with self.assertRaisesRegex(ValueError, 'Medienfenster'):
            self.call('imports.gaps.start')
        with self.assertRaisesRegex(ValueError, 'Medienfenster'):
            self.call('imports.mapper.scan', disk=True)
        self.assertFalse(self.service.calls)

    def test_importarr_timing_permission_mapping_and_clean(self):
        result = {'actions': [], 'issues': [], 'incoming': []}

        def verify(rows):
            imports23.inspect_plan({}, {}, {}, rows, {}, result)

        for pending in (
            [],
            [{'additionalFile': True}],
            [{'rejections': [{'reason': 'Still being unpacked'}]}],
        ):
            with self.assertRaises(music_audio.Retry):
                verify(pending)
        verify([{'rejections': [{'reason': 'Disk full'}]}])
        self.assertEqual(result['triage'], 'env')
        self.assertRegex(result['issues'][0], 'Speicher')
        verify([{'rejections': ['Has missing tracks']}])
        self.assertEqual(result['triage'], 'mapping')
        verify([{'rejections': []}])
        self.assertEqual(result['triage'], 'clean')

    def test_takeout_only_partial_album_with_real_track_and_single_objection(self):
        with music22.database(self.ctx) as db:
            source = dict(kind='takeout', enabled=True)
            task = dict(source='download', channel='Takeout', revision=music_batch.profile_revision(source))
            db.put('inputs', {'Takeout': source})
            row = dict(
                batch=task,
                proof=dict(
                    tags=dict(musicbrainz_albumid='m-release', musicbrainz_releasetrackid='m-track')
                ),
            )
            allow = imports23.partial_allowed
            track = self.service.track
            release = self.service.album['releases'][0]
            r = dict(rejections=[dict(reason='Has missing tracks')])
            self.assertTrue(allow(db, row, r, track, release))
            self.assertFalse(allow(db, row, r, dict(track, hasFile=True), release))
            self.assertFalse(allow(db, row, r, track, dict(release, foreignReleaseId='other')))
            self.assertFalse(
                allow(
                    db, row, dict(rejections=[*r['rejections'], dict(reason='disk full')]), track, release
                )
            )
            self.assertFalse(allow(db, dict(row, batch={}), r, track, release))

    def test_search_only_after_verified_takeout_never_replay_unknown(self):
        self.change(takeout_search=True)
        self.service.album['monitored'] = True
        self.service.ready = True
        with music22.database(self.ctx) as db:
            source = dict(kind='takeout', enabled=True)
            db.put('inputs', {'Takeout': source})
            task = dict(channel='Takeout', revision=music_batch.profile_revision(source))
            key = music_audio.digest(db.config)
            job = dict(
                id='job01',
                config=key,
                row=self.service.row,
                takeout23=task,
                plan=dict(actions=[dict(track=4)], release=5),
            )
            db.save(job, 'verified', 'Test')
            db.put('tested', key)
            db.put('auto', True)
            api = music_lidarr.Lidarr(db.config, self.ctx)
            imports23.takeout_verified(db, job, 1)
            self.assertFalse(imports23.search_tick(db, api, self.ctx, 2))
            self.assertFalse(
                imports23.search_tick(db, api, self.ctx, 5000)
            )  # original queue entry still present
            with patch.object(api, 'queue', return_value=[]):
                self.service.drop = True
                with self.assertRaises(Exception):
                    imports23.search_tick(db, api, self.ctx, 10000)
                self.assertFalse(imports23.search_tick(db, api, self.ctx, 20000))
            self.assertEqual(self.service.bodies, [dict(name='AlbumSearch', albumIds=[3])])
        self.assertEqual(self.call('imports.queue')['searches'][0]['state'], 'unknown')

    def catalog(self, amount=1):
        a = self.service.album
        b = dict(a, id=8, title='Compilation')
        owned = dict(self.service.track, id=9, albumId=8, trackFileId=11, hasFile=True)
        tracks = [dict(self.service.track, id=i + 20) for i in range(amount)] + [owned]

        def get(obj, route, **params):
            if route == 'album':
                return [a, b]
            if route == 'track':
                return tracks
            if route == 'wanted/missing':
                return {'records': [a], 'totalRecords': 1}
            raise AssertionError(route)

        return patch.object(music_lidarr.Lidarr, 'get', get)

    def test_artist_gap_report_restart_pages_ai_readonly(self):
        payloads = []

        def ai(task, payload):
            payloads.append(payload)
            return dict(ok=True, candidate_id='9', confidence=0.90, reason='gleiche Aufnahme')

        self.ctx['ai'] = ai
        with self.catalog(111):
            first = self.call('imports.gaps.start')
            self.assertIsNone(first['finished'])
            last = self.call('imports.gaps.next')
            self.assertEqual(last['tracks'], 111)
            page = self.call('imports.gaps', page=5)
            self.assertEqual(len(page['items']), 11)
            key = page['items'][0]['key']
            self.assertEqual(self.call('imports.gaps.ai', key=key, page=5)['recommended'], '9')
            self.assertNotIn('download', str(payloads))
            self.assertNotIn('/data', str(payloads))
            self.ctx['ai'] = lambda *args: dict(ok=True, candidate_id='9', confidence=0.33)
            self.assertIsNone(self.call('imports.gaps.ai', key=key, page=5)['recommended'])
            self.assertFalse(self.service.bodies)
            with self.assertRaisesRegex(ValueError, 'aktuell'):
                self.call('imports.gaps.ai', key='stale')

    def test_artist_cooldown_without_origin_reads_and_manual_refresh(self):
        self.change(interval=900, cooldown=60)
        with self.catalog(), music22.database(self.ctx) as db:
            api = music_lidarr.Lidarr(db.config, self.ctx)
            matches.schedule(db, api, self.ctx, 10000)
            self.assertEqual(matches.report(db, {})['cached'], 0)
            with patch('imports23_matches.catalog', side_effect=AssertionError):
                matches.schedule(db, api, self.ctx, 11000)
                report = matches.report(db, {})
                self.assertEqual(report['cached'], 1)
                self.assertEqual(report['items'][0]['choices'][0]['id'], '9')
        with self.catalog():
            self.assertEqual(self.call('imports.gaps.start')['cached'], 0)

    def test_versions_and_unicode_safety(self):
        target = dict(self.service.track, title='夜の音')
        other = [
            dict(target, id=5),
            dict(target, id=6, title='夜の音 (Live)'),
            dict(target, id=7, duration=11000),
        ]
        rows = matches.choices(target, other, {3: self.service.album}, 82)
        self.assertEqual(rows[0]['id'], '5')
        self.assertTrue(all(c['conflict'] for c in rows[1:]))
        self.assertEqual(
            matches.choices(
                target,
                [dict(target, id=6, title='夜の音', foreignRecordingId='different')],
                {3: self.service.album},
                82,
            )[0]['conflict'],
            True,
        )

    def test_mapper_disk_no_symlinks_cache_once_and_rescan_once(self):
        root = self.stage.parent / 'library'
        (root / 'Known').mkdir(parents=True)
        (root / 'New').mkdir()
        (root / 'Known' / 'first.flac').write_bytes(b'123')
        (root / 'New' / 'second.flac').write_bytes(b'123')
        os.utime(root / 'New' / 'second.flac', (1000, 1000))
        (root / 'Alias').symlink_to(root / 'New', target_is_directory=True)
        actual = music_lidarr.Lidarr.get
        calls = []

        def get(obj, route, **params):
            if route == 'album':
                calls.append(route)
                return [{'path': '/data/music/Known'}]
            return actual(obj, route, **params)

        with patch.object(music22, 'LIBRARY', root), patch.object(music_lidarr.Lidarr, 'get', get):
            self.call('imports.mapper.scan', disk=True)
            state = self.call('imports.mapper.scan', disk=True)
            self.assertEqual(len(calls), 1)
            self.assertEqual(state['counts'], {'outside': 1})
            self.assertEqual(state['rows'][0]['folder'], '/data/music/New')
            self.assertFalse(self.service.bodies)
            params = dict(folder='/data/music/New', revision=state['revision'])
            with self.assertRaisesRegex(ValueError, 'Vorschau'):
                self.call('imports.mapper.rescan', **params)
            self.call('imports.mapper.rescan', confirm=True, **params)
            with self.assertRaisesRegex(ValueError, 'Vorschau'):
                self.call('imports.mapper.rescan', confirm=True, **params)
            self.assertEqual(len(self.service.bodies), 1)
            self.assertEqual(self.service.bodies[0]['folders'], ['/data/music/New'])

    def test_mapper_batch_revalidates_unchanged_files_after_resume(self):
        root = self.stage.parent / 'library'
        (root / 'Loose').mkdir(parents=True)
        file = root / 'Loose' / 'Song.flac'
        file.write_bytes(b'abc')
        os.utime(file, (1000, 1000))
        self.service.unmapped = [dict(id=11, path='/data/music/Loose/Song.flac', size=3)]
        with patch.object(music22, 'LIBRARY', root):
            first = self.call('imports.mapper.scan')
            resumed = self.call('imports.mapper.resume', confirm=True, revision=first['revision'])
            self.assertEqual(resumed['counts'], {'queued': 1})
            with music22.database(self.ctx) as db:
                task = db.get('batch')[0]
                self.service.unmapped = []
                with self.assertRaisesRegex(ValueError, 'zugeordnet'):
                    music_batch.validate(db, music_lidarr.Lidarr(db.config, self.ctx), self.ctx, task)
            self.assertFalse(self.service.bodies)
            self.assertEqual(file.read_bytes(), b'abc')

    @unittest.skipUnless(fixture.CODECS and shutil.which('beet'), 'Codecs and Beets required')
    def test_recovery_stage_rechecks_queue_reuses_proofs_and_suggests_on_copy(self):
        self.path.unlink()
        fixture.generate(self.path)
        pristine = self.path.read_bytes()
        with patch.object(
            music_lidarr.Lidarr,
            'preview',
            return_value=[
                dict(
                    path=self.service.row['outputPath'] + '/First.flac',
                    size=len(pristine),
                    rejections=[dict(reason='Track not recognized')],
                )
            ],
        ):
            music22.tick(self.ctx)
        job = self.call('imports.sources')['jobs'][0]
        params = dict(job=job['id'], index=0, confirm=True)
        self.service.active = True
        with self.assertRaises(ValueError):
            self.call('imports.stage', **params)
        self.service.active = False
        self.assertEqual(self.call('imports.stage', **params)['added'], 1)
        self.assertEqual(self.call('imports.stage', **params)['added'], 0)
        music22.tick(self.ctx)
        row = self.call('imports.sources')['entries'][0]
        with self.catalog():
            # Recovery validation also requires a fresh queue and client check.
            with patch('music_batch.validate'):
                match = self.call('imports.resolve', id=row['id'], artist=2)
                self.assertEqual(match['choices'][0]['score'], 100)
        with self.assertRaisesRegex(ValueError, 'MusicBrainz'):
            self.call('imports.mapper.preview', id=row['id'])

        def changed(home, folder, options):
            import mutagen

            audio = mutagen.File(next(folder.iterdir()), easy=True)
            audio['artist'] = 'Artist'
            audio.save()

        with patch('imports23_mapper.run_beets', side_effect=changed):
            suggestion = self.call('imports.mapper.preview', id=row['id'], external=True)
        self.assertEqual(suggestion['items'][0]['proposal']['tags'], {'artist': 'Artist'})
        self.assertEqual(self.path.read_bytes(), pristine)
        self.assertFalse(self.service.bodies)
        self.path.write_bytes(b'new')
        with self.assertRaises(ValueError):
            self.call('imports.stage', **params)

    def test_explicit_opt_in_and_verified_artist_discovery(self):
        old = self.call('imports.settings')
        with self.assertRaisesRegex(ValueError, 'bestätigen'):
            self.call(
                'imports.configure',
                revision=old['revision'],
                policy=old['policy'],
                options=old['options'] | dict(resolve_ai=True),
            )
        with self.assertRaisesRegex(ValueError, 'KI-Vergleich'):
            self.change(automatic=True)
        with patch.object(
            music_lidarr.Lidarr,
            'get',
            return_value=[{'id': 5, 'artistName': 'Beyoncé'}, {'id': 6, 'artistName': 'Radiohead'}],
        ):
            result = self.call('imports.artists', term='Beyonce - Album - 2025')
            self.assertEqual(result['artists'], [dict(id=5, name='Beyoncé', exact=True, protected=False)])

    def test_ai_review_daily_quota_and_stale_catalog(self):
        import imports23_review

        self.change(gaps_ai=True, daily=1)
        requests = []

        def ask(*args):
            requests.append(args)
            return dict(
                ok=True, mode='review', candidate_id='9', confidence=0.98, reason='gleiche Aufnahme'
            )

        self.ctx['ai'] = ask
        with self.catalog(3):
            self.call('imports.gaps.start')
        with music22.database(self.ctx) as db:
            api = music_lidarr.Lidarr(db.config, self.ctx)
            self.allowed = False
            imports23_review.schedule(db, api, self.ctx, 3000)
            self.assertFalse(requests)
            self.allowed = True
            imports23_review.schedule(db, api, self.ctx, 3000)
            imports23_review.schedule(db, api, self.ctx, 6000)
            self.assertEqual(len(requests), 1)
            imports23_review.schedule(db, api, self.ctx, 90000)
            self.assertEqual(len(requests), 2)
        self.assertEqual(
            [x['state'] for x in self.call('imports.queue')['history']], ['Nur Bericht', 'Nur Bericht']
        )
        self.assertFalse(self.service.bodies)

    @unittest.skipUnless(fixture.CODECS and shutil.which('beet'), 'Codecs and Beets required')
    def test_automatic_music_match_uses_real_copy_without_repeat(self):
        import mutagen

        self.path.unlink()
        fixture.generate(self.path)
        audio = mutagen.File(self.path, easy=True)
        audio['artist'] = 'Artist'
        audio['album'] = 'Album'
        audio.save()
        os.utime(self.path, (1000, 1000))
        pristine = self.path.read_bytes()
        self.change(resolve_ai=True, automatic=True)
        with music22.database(self.ctx) as db:
            db.put('auto', True)
            db.put('tested', music_audio.digest(db.config))
        actual = music_lidarr.Lidarr.get

        def get(obj, route, **params):
            if route == 'album':
                return [self.service.album]
            if route == 'track' and 'artistId' in params:
                return [self.service.track]
            if route == 'manualimport':
                if params['folder'] == self.service.row['outputPath']:
                    return [
                        dict(
                            path=params['folder'] + '/First.flac',
                            size=len(pristine),
                            rejections=[{'reason': 'Track not recognized'}],
                        )
                    ]
                return [
                    dict(
                        path=params['folder'] + '/source.flac',
                        size=len(pristine),
                        quality=fixture.QUALITY,
                        artist={'id': 2},
                        album={'id': 3},
                        albumReleaseId=5,
                        tracks=[self.service.track],
                        rejections=[],
                    )
                ]
            return actual(obj, route, **params)

        self.ctx['ai'] = lambda *args: dict(
            ok=True, mode='auto', candidate_id='4', confidence=0.99, reason='Genau eine passende Fassung'
        )
        with patch.object(music_lidarr.Lidarr, 'get', get):
            music22.tick(self.ctx)
            self.assertFalse(self.service.bodies)
            music22.tick(self.ctx)
            self.assertEqual(len(self.service.bodies), 1, self.call('imports.queue')['history'])
            self.assertEqual(self.call('imports.queue')['history'][0]['state'], 'Übermittelt')
            self.assertEqual(self.service.bodies[0]['name'], 'ManualImport')
            self.service.ready = True
            music22.tick(self.ctx)
            self.assertIn('verified', [j['status'] for j in self.call('status')['jobs']])
            music22.tick(self.ctx)
            self.assertEqual(len(self.service.bodies), 1)
        self.assertEqual(self.path.read_bytes(), pristine)

    @unittest.skipUnless(fixture.CODECS and shutil.which('beet'), 'Codecs and Beets required')
    def test_mapper_resume_unindexed_album_on_isolated_copy(self):
        import mutagen

        root = self.stage.parent / 'library'
        (root / 'Unknown').mkdir(parents=True)
        file = root / 'Unknown' / 'First.flac'
        fixture.generate(file)
        before = file.read_bytes()
        original = music_lidarr.Lidarr.get

        def get(obj, route, **params):
            if route == 'album':
                return []
            return original(obj, route, **params)

        lookups = []

        def changed(home, folder, options):
            lookups.append(options)
            for path in folder.iterdir():
                data = mutagen.File(path, easy=True)
                data['genre'] = 'Rock'
                data['artist'] = 'Artist'
                data.save()

        with (
            patch.object(music22, 'LIBRARY', root),
            patch.object(music_lidarr.Lidarr, 'get', get),
            patch('imports23_mapper.run_beets', side_effect=changed),
        ):
            state = self.call('imports.mapper.scan', disk=True)
            data = {
                'revision': state['revision'],
                'disk': True,
                'beets': True,
                'confirm': True,
                'genres': True,
                'automatic': True,
            }
            with self.assertRaisesRegex(ValueError, 'MusicBrainz'):
                self.call('imports.mapper.resume', **data)
            with self.assertRaisesRegex(ValueError, 'Last.fm'):
                self.call('imports.mapper.resume', **data, external=True)
            staged = self.call('imports.mapper.resume', **data, external=True, lastfm=True)
            self.assertEqual(staged['counts'], {'queued': 1})
            self.allowed = False
            music22.tick(self.ctx)
            self.assertFalse(lookups)
            self.allowed = True
            with music22.database(self.ctx) as db:
                api = music_lidarr.Lidarr(db.config, self.ctx)
                music_batch.tick(db, api, self.ctx, 1)
                self.assertTrue(mapper.schedule(db, api, self.ctx))
            active = self.call('imports.mapper.state')
            row = active['rows'][0]
            self.assertEqual(row['beets']['state'], 'corrections', row)
            report = self.call(
                'imports.mapper.suggestions', revision=active['revision'], group=row['group']
            )
            self.assertTrue(report['items'][0]['verified'])
            with music22.database(self.ctx) as db:
                api = music_lidarr.Lidarr(db.config, self.ctx)
                music_batch.tick(db, api, self.ctx, 2)
                self.assertEqual(db.get('batch'), [])
                self.assertFalse(mapper.schedule(db, api, self.ctx))
                latest = db.get('audio-entry:' + report['items'][0]['proposal']['ids'][0])
                derived = db.get('audio-entry:' + latest['derived'])
                self.assertEqual(derived['proof']['tags']['genre'], 'Rock')
                self.assertEqual(derived['proof']['pcm'], latest['proof']['pcm'])
                self.assertEqual(derived['source'], 'library')
                self.assertEqual(derived['batch']['source'], 'unindexed')
            self.assertEqual(len(lookups), 1)
            self.assertTrue(lookups[0]['genres'])
            self.assertFalse(self.service.bodies)
            self.assertEqual(file.read_bytes(), before)

    @unittest.skipUnless(shutil.which('beet'), 'Beets CLI required')
    def test_real_mapper_cli_settings_in_private_directory_without_remote_calls(self):
        folder = self.stage / 'empty'
        folder.mkdir()
        mapper.run_beets(self.stage, folder, imports23.OPTIONS)
        self.assertTrue((self.stage / 'config.yaml').is_file())
        self.assertEqual(list(folder.iterdir()), [])

    def test_mapper_cancel_while_standby(self):
        root = self.stage.parent / 'library'
        (root / 'Loose').mkdir(parents=True)
        file = root / 'Loose' / 'Song.flac'
        file.write_bytes(b'abc')
        os.utime(file, (1000, 1000))
        self.service.unmapped = [dict(id=11, path='/data/music/Loose/Song.flac', size=3)]
        with patch.object(music22, 'LIBRARY', root):
            first = self.call('imports.mapper.scan')
            resumed = self.call(
                'imports.mapper.resume', confirm=True, revision=first['revision'], beets=True, external=True
            )
            self.allowed = False
            canceled = self.call('imports.mapper.cancel', revision=resumed['revision'], confirm=True)
            self.assertEqual(canceled['rows'][0]['beets']['state'], 'cancelled')
            with music22.database(self.ctx) as db:
                self.assertFalse(db.get('mapper23_active'))

    def test_paginated_wanted_list_refuses_duplicate_or_changed_records(self):
        def row(i):
            return dict(id=i, artistId=i, albumId=i)

        with patch.object(
            music_lidarr.Lidarr,
            'get',
            side_effect=[
                dict(records=[row(1)], totalRecords=3),
                dict(records=[row(2)], totalRecords=3),
                dict(records=[row(2)], totalRecords=3),
                dict(records=[row(3)], totalRecords=4),
                dict(records=[row(3)], totalRecords=3),
            ],
        ):
            self.assertTrue(self.call('imports.gaps.start')['loading'])
            self.assertEqual(self.call('imports.gaps.next')['received'], 2)
            with self.assertRaisesRegex(ValueError, 'Doppelte'):
                self.call('imports.gaps.next')
            with self.assertRaisesRegex(ValueError, 'geändert'):
                self.call('imports.gaps.next')
            last = self.call('imports.gaps.next')
            self.assertFalse(last['loading'])
            self.assertEqual(last['artists'], 3)
            self.assertFalse(last['items'])

    def test_switch_lidarr_requires_new_approvals(self):
        self.change(resolve_ai=True, automatic=True, gaps_ai=True, takeout_search=True, interval=900)
        self.call('save', url='http://second', key='test')
        opts = self.call('imports.settings')['options']
        for field in ('resolve_ai', 'automatic', 'gaps_ai', 'takeout_search', 'interval'):
            self.assertFalse(opts[field])

    def test_mapper_plugin_activation_and_regex_escaping(self):
        opts = dict(imports23.OPTIONS, media=['CD(1)'], featuring=True, genres=True)
        result = mapper.beet_settings(opts)
        self.assertEqual(result['plugins'], ['lastgenre', 'ftintitle'])
        self.assertEqual(result['match']['preferred']['media'], [r'CD\(1\)'])
        self.assertIs(result['lastgenre']['whitelist'], True)
        self.assertIs(result['lastgenre']['force'], False)

    def test_blocked_policy_and_environment_cannot_be_submitted_via_recovery(self):
        for label in ('Track mismatch', 'disk full'):
            with self.subTest(label=label):
                with music22.database(self.ctx) as db:
                    db.db.execute('DELETE FROM jobs')
                    db.put('last', 0)
                data = self.call('imports.settings')
                policy = dict(
                    data['policy'], ACTIVE_FILTERS=['singles'] if label == 'Track mismatch' else []
                )
                self.call(
                    'imports.configure', policy=policy, options=data['options'], revision=data['revision']
                )
                with patch.object(
                    music_lidarr.Lidarr,
                    'preview',
                    return_value=[
                        dict(
                            path=self.service.row['outputPath'] + '/First.flac',
                            size=self.path.stat().st_size,
                            rejections=[dict(reason=label)],
                        )
                    ],
                ):
                    music22.tick(self.ctx)
                job = self.call('status')['jobs'][0]
                self.assertEqual(self.call('imports.sources')['jobs'], [])
                with self.assertRaisesRegex(ValueError, 'geeignete'):
                    self.call('imports.stage', job=job['id'], index=0, confirm=True)
        self.assertTrue(any(note[0].startswith('music-environment-') for note in self.notes))
        self.assertFalse(self.service.bodies)

    @unittest.skipUnless(fixture.CODECS and shutil.which('beet'), 'Codecs and Beets required')
    def test_takeout_import_uses_verified_partial_and_delayed_search(self):
        import mutagen

        source = self.download / 'Takeout'
        source.mkdir()
        path = source / 'First.flac'
        fixture.generate(path)
        audio = mutagen.File(path, easy=True)
        audio['artist'] = 'Artist'
        audio.save()
        os.utime(path, (1000, 1000))
        pristine = path.read_bytes()
        self.change(takeout_search=True)
        self.call(
            'batch_profile',
            kind='takeout',
            name='Takeout',
            enabled=True,
            owner=True,
            auto=True,
            folder='/ssd_downloads/Takeout',
        )
        self.call('batch_scan', name='Takeout')
        with music22.database(self.ctx) as db:
            db.put('tested', music_audio.digest(db.config))
            db.put('auto', True)
        self.service.album['monitored'] = True
        actual = music_lidarr.Lidarr.get

        def get(obj, route, **params):
            if route == 'manualimport':
                return [
                    dict(
                        path=params['folder'] + '/source.flac',
                        size=len(pristine),
                        quality=fixture.QUALITY,
                        artist={'id': 2},
                        album={'id': 3},
                        albumReleaseId=5,
                        tracks=[self.service.track],
                        rejections=[dict(reason='Has missing tracks')],
                    )
                ]
            return actual(obj, route, **params)

        with (
            patch.object(music_lidarr.Lidarr, 'queue', return_value=[]),
            patch.object(music_lidarr.Lidarr, 'get', get),
        ):
            music22.tick(self.ctx)
            self.assertEqual(len(self.service.bodies), 1, self.call('batch_list'))
            self.service.ready = True
            music22.tick(self.ctx)
            waiting = self.call('imports.queue')['searches'][0]
            self.assertEqual(waiting['state'], 'waiting')
            with music22.database(self.ctx) as db:
                api = music_lidarr.Lidarr(db.config, self.ctx)
                db.put('auto', False)
                self.assertFalse(imports23.search_tick(db, api, self.ctx, waiting['after']))
                db.put('auto', True)
                self.assertTrue(imports23.search_tick(db, api, self.ctx, waiting['after']))
            self.assertEqual(self.service.bodies[-1], dict(name='AlbumSearch', albumIds=[3]))
            self.assertEqual(self.call('imports.search_status', command=8)['state'], 'completed')
            self.assertEqual(path.read_bytes(), pristine)

    def scan_fixture(self, db, *, job='verified-one'):
        library = self.stage.parent / 'library'
        path = library / 'A' / 'Album' / 'File.flac'
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_bytes(b'copy')
        st = (library / 'A').stat()
        self.enterContext(patch.object(music22, 'LIBRARY', library))
        verified = dict(
            id=job,
            rescan23=True,
            config=music_audio.digest(db.config),
            plan=dict(reimport=dict(directory='/data/music/A', identity=[st.st_dev, st.st_ino])),
            receipt={'3': {'path': '/data/music/A/Album/File.flac'}},
            receipt_check={'stamp': music_audio.stamp(path.stat())},
        )
        db.save(verified, 'verified', 'OK')
        mapper.reimport_verified(db, verified, 1000)
        return path, music_lidarr.Lidarr(db.config, self.ctx)

    def test_scoped_scans_coalesce_pause_and_confirm(self):
        with music22.database(self.ctx) as db:
            path, api = self.scan_fixture(db)
            self.scan_fixture(db, job='verified-two')
            pending = mapper.scan_history(db, api, 'rescans', {})['rows']
            self.assertEqual(len(pending), 1)
            self.assertEqual(pending[0]['count'], 2)
            self.assertFalse(mapper.post_import_scan(db, api, self.ctx, 1000))
            self.allowed = False
            self.assertFalse(mapper.post_import_scan(db, api, self.ctx, 100000))
            self.allowed = True
            self.assertTrue(mapper.post_import_scan(db, api, self.ctx, 100000))
            self.assertFalse(mapper.post_import_scan(db, api, self.ctx, 200000))
            self.assertEqual(self.service.bodies[0]['folders'], ['/data/music/A/Album'])
        scan = self.call('imports.mapper.rescans')['rows'][0]
        self.assertEqual(scan['state'], 'sent')
        params = dict(folder=scan['folder'], revision=scan['revision'])
        with self.assertRaises(ValueError):
            self.call('imports.mapper.scan_status', **params)
        with patch.object(
            music_lidarr.Lidarr,
            'get',
            return_value=dict(id=8, name='RescanFolders', body=self.service.bodies[0], status='completed'),
        ):
            self.assertEqual(
                self.call('imports.mapper.scan_status', **params)['rows'][0]['state'], 'completed'
            )
        self.assertEqual(path.read_bytes(), b'copy')

    def test_scoped_rescan_cancel_and_changes(self):
        with music22.database(self.ctx) as db:
            path, api = self.scan_fixture(db)
            scan = mapper.scan_history(db, api, 'rescans', {})['rows'][0]
            args = dict(folder=scan['folder'], revision=scan['revision'])
            with self.assertRaises(ValueError):
                mapper.scan_history(db, api, 'scan_cancel', args)
            mapper.scan_history(db, api, 'scan_cancel', dict(args, confirm=True))
            self.assertFalse(mapper.post_import_scan(db, api, self.ctx, 100000))
            self.scan_fixture(db, job='new')
            path.write_bytes(b'other')
            self.assertFalse(mapper.post_import_scan(db, api, self.ctx, 100000))
        self.assertEqual(self.call('imports.mapper.rescans')['rows'][0]['state'], 'changed')
        self.assertFalse(self.service.bodies)

    def test_lost_scan_response_no_resubmission(self):
        self.service.drop = True
        with music22.database(self.ctx) as db:
            path, api = self.scan_fixture(db)
            with self.assertRaises(TimeoutError):
                mapper.post_import_scan(db, api, self.ctx, 100000)
            self.assertFalse(mapper.post_import_scan(db, api, self.ctx, 200000))
        self.assertEqual(self.call('imports.mapper.rescans')['rows'][0]['state'], 'unknown')
        self.assertEqual(len(self.service.bodies), 1)

    def test_inventory_archive_video_program_unknown_and_links_without_mutation(self):
        self.path.unlink()
        (self.path.parent / 'set.rar').write_bytes(b'archive')
        (self.path.parent / 'video.mkv').write_bytes(b'video')
        (self.path.parent / 'a.exe').write_bytes(b'program')
        (self.path.parent / 'other.xyz').write_bytes(b'unknown')
        (self.path.parent / 'other.flac').symlink_to(self.path.parent / 'set.rar')
        (self.path.parent / 'cover.jpg').write_bytes(b'cover')
        job = self.call('poll')['jobs'][0]['id']
        self.allowed = False
        with self.assertRaises(ValueError):
            self.call('imports.inventory', job=job)
        self.allowed = True
        result = self.call('imports.inventory', job=job)
        self.assertIn('Entpacken', result['summary'])
        self.assertIn('Skripte', result['warnings'][0])
        self.assertEqual(
            {i['kind'] for i in result['items']},
            {'archive', 'program', 'unknown', 'extra', 'special', 'video'},
        )
        self.assertEqual(len(list(self.path.parent.iterdir())), 6)
        self.assertFalse(self.service.bodies)

    def test_inventory_requires_stable_queue_and_completed_client(self):
        self.service.row['artistId'] = None
        job = self.call('poll')['jobs'][0]['id']
        self.service.active = True
        with self.assertRaises(ValueError):
            self.call('imports.inventory', job=job)
        self.service.active = False
        first = self.call('imports.inventory', job=job)
        self.assertEqual(first['items'][0]['kind'], 'audio')
        self.path.unlink()
        self.assertIn('leer', self.call('imports.inventory', job=job)['summary'])
        self.path.parent.rmdir()
        self.assertTrue(self.call('imports.inventory', job=job)['missing'])
        self.service.row['id'] = 2
        with self.assertRaises(ValueError):
            self.call('imports.inventory', job=job)

    def test_beet_config_overlay_and_ignored_media(self):
        self.change(media=['Digital Media'], ignored_media=['Vinyl'], duplicate_action='keep')
        cfg = self.call('imports.beets_config')
        self.assertEqual(cfg['match']['ignored_media'], ['Vinyl'])
        self.assertEqual(cfg['import']['duplicate_action'], 'keep')
        with self.assertRaises(ValueError):
            self.change(media=['Vinyl'])
        with self.assertRaises(ValueError):
            self.change(duplicate_action='remove')
        with self.assertRaises(ValueError):
            self.change(ignored_media=['Vinyl: hook'])

    def test_beet_exact_match_survives_yaml_and_accepts_only_zero_distance(self):
        import math
        import yaml

        self.change(match_percent=100)
        settings = yaml.safe_load(yaml.safe_dump(self.call('imports.beets_config')))
        threshold = settings['match']['strong_rec_thresh']
        self.assertLess(0, threshold)
        self.assertFalse(math.nextafter(0.0, 1.0) < threshold)
        self.change(match_percent=99)
        self.assertEqual(self.call('imports.beets_config')['match']['strong_rec_thresh'], 0.01)

    def test_beet_ignored_media_use_literal_musicbrainz_format_names(self):
        import re
        import yaml

        formats = ['Digital Media', 'Blu-ray', 'CD+G', 'Enhanced CD']
        self.change(ignored_media=formats, media=['CD-R'])
        settings = yaml.safe_load(yaml.safe_dump(self.call('imports.beets_config')))
        self.assertEqual(settings['match']['ignored_media'], formats)
        self.assertEqual(settings['match']['preferred']['media'], [re.escape('CD-R')])

    def test_candidate_dates_durations_and_bound_gap_decisions(self):
        song = dict(self.service.track, albumReleaseId=5)
        album = dict(self.service.album, releaseDate='2022-01-03T00:00:00Z')
        c = matches.choices(song, [dict(song, duration=1300)], {3: album}, 82)[0]
        self.assertEqual(c['year'], '2022')
        self.assertEqual(c['duration_delta'], 0.3)
        self.ctx['ai'] = lambda *args: dict(
            ok=True, candidate_id='9', confidence=0.98, reason='gleiche Aufnahme'
        )
        with self.catalog():
            previous = self.call('imports.gaps.start')
            report = self.call('imports.gaps.start')
            with self.assertRaisesRegex(ValueError, 'geändert'):
                self.call('imports.gaps', revision=previous['revision'])
            self.call('imports.gaps.ai', key=report['items'][0]['key'], revision=report['revision'])
            summary = self.call('imports.gaps')['items'][0]['assessment']
            self.assertEqual(summary['verdict'], 'likely_duplicate')
            self.assertIn('Compilation', summary['title'])

    def test_lidarr_client_suggestions_never_copy_secrets_or_overwrite(self):
        entry = dict(
            id=7,
            name='Music',
            implementation='Nzbget',
            enable=True,
            fields=[
                dict(name=k, value=v)
                for k, v in dict(
                    host='nzbget',
                    port=6789,
                    useSsl=True,
                    urlBase='/v1/',
                    username='user',
                    musicCategory='music',
                    password='never-return',
                    apiKey='never-return',
                ).items()
            ],
        )
        bad = dict(
            entry,
            name='Invalid',
            fields=entry['fields'] + [dict(name='host', value='name:never-return@host')],
        )
        with patch.object(music_lidarr.Lidarr, 'get', return_value=[entry, bad]):
            report = self.call('imports.clients')
            self.assertNotIn('never-return', str(report))
            self.assertEqual(len(report['suggestions']), 1)
            row = report['suggestions'][0]
            self.assertEqual(row['url'], 'https://nzbget:6789/v1')
            settings = dict(category='music', key='own-secret', prefix='/queue', revision=row['revision'])
            with self.assertRaises(ValueError):
                self.call('imports.add_client', **settings)
            entry['id'] = 8
            with self.assertRaises(ValueError):
                self.call('imports.add_client', **settings, confirm=True)
            entry['id'] = 7
            self.call('imports.add_client', **settings, confirm=True)
            with self.assertRaises(ValueError):
                self.call('imports.add_client', **settings, confirm=True)
            self.assertNotIn('own-secret', str(self.call('imports.clients')))
            profile = self.call('profiles')['profiles'][0]
            self.assertEqual(profile['profile']['user'], 'user')
            self.assertNotIn('secret', profile['profile'])

    def test_automatic_ai_ignores_paused_downloads(self):
        import imports23_review

        self.change(resolve_ai=True)
        with music22.database(self.ctx) as db:
            row = self.service.row
            job = dict(
                id='waiting',
                row=row,
                config=music_audio.digest(db.config),
                input_snapshot='x',
                input_files=['song.flac'],
                plan=dict(triage='mapping', revision='first', history=[1]),
            )
            db.save(job, 'review', 'Test')
            self.assertTrue(imports23_review.blocked(db, 5000, imports23.OPTIONS))
            job['pause23'] = dict(paused=True, row=music_audio.digest(row))
            db.save(job, 'review', 'Test')
            self.assertIsNone(imports23_review.blocked(db, 5000, imports23.OPTIONS))

    def test_nameless_single_only_with_unique_numbered_folder_duration(self):
        track = self.service.track
        album = dict(
            self.service.album,
            title='Spiral 16',
            releases=[dict(self.service.album['releases'][0], trackCount=1)],
        )
        albums = {3: album}
        check = matches.lone_track
        rows = check('/inbox/Spiral 16', albums, [track], {}, 1, 2000)
        self.assertEqual(rows[0]['title'], 'First')
        self.assertIsNone(rows[0]['score'])
        self.assertFalse(check('/inbox/Spiral 1', albums, [track], {}, 1, 2000))
        self.assertFalse(check('/inbox/Spiral 16', albums, [track], {}, 10, 2000))
        self.assertFalse(check('/inbox/Spiral 16', albums, [track, dict(track, id=5)], {}, 1, 2000))
        self.assertFalse(
            check('/inbox/Spiral 16', albums, [track], {'musicbrainz_trackid': 'mismatch'}, 1, 2000)
        )

    def shares_setup(self):
        with music22.database(self.ctx) as db:
            db.config['recommendations'] = True
            db.put('config', db.config)
            db.put('discovery', dict(slskd=dict(url='http://shares.local', secret='enc:temporary')))
        previous = self.call('imports.shares')
        self.assertFalse(previous['enabled'])
        self.assertNotIn('temporary', str(previous))
        with self.assertRaises(ValueError):
            self.call('imports.share_settings', revision=previous['revision'], enabled=True, delay=60)
        return self.call(
            'imports.share_settings', revision=previous['revision'], enabled=True, delay=60, confirm=True
        )

    def test_share_scan_debounced_authenticated_and_limited_to_window(self):
        import imports23_shares as shares

        self.assertTrue(self.shares_setup()['enabled'])
        with music22.database(self.ctx) as db, patch('music_lidarr.request', return_value=204) as req:
            job = dict(id='one', config=music_audio.digest(db.config))
            db.save(job, 'ready', 'Test')
            shares.mark_verified(db, job, 88)
            self.assertEqual(shares.settings(db)['state'], 'idle')
            for n in (100, 110):
                job['id'] = str(n)
                db.save(job, 'verified', 'Test')
                shares.mark_verified(db, job, n)
            self.assertEqual(shares.settings(db)['count'], 2)
            shares.tick(db, self.ctx, 161)
            self.allowed = False
            shares.tick(db, self.ctx, 172)
            req.assert_not_called()
            self.allowed = True
            shares.tick(db, self.ctx, 173)
            shares.tick(db, self.ctx, 200)
            req.assert_called_once_with(
                'http://shares.local/api/v0/shares',
                {},
                {'X-API-Key': 'temporary'},
                method='PUT',
                status_only=True,
            )
            self.assertEqual(shares.settings(db)['state'], 'requested')
            shares.mark_verified(db, job, 220)
            self.assertEqual(shares.settings(db)['state'], 'requested')

    def test_share_changed_target_or_ambiguous_request_never_replay(self):
        import imports23_shares as shares

        self.shares_setup()
        with (
            music22.database(self.ctx) as db,
            patch('music_lidarr.request', side_effect=[409, 403, TimeoutError()]) as req,
        ):
            for n, state in enumerate(('busy', 'denied', 'unknown', 'disabled')):
                job = dict(id=str(n), config=music_audio.digest(db.config))
                db.save(job, 'verified', 'Test')
                shares.mark_verified(db, job, 100)
                if state == 'disabled':
                    db.put('discovery', dict(slskd=dict(url='http://other.local', secret='enc:new')))
                shares.tick(db, self.ctx, 180)
                shares.tick(db, self.ctx, 380)
                self.assertEqual(shares.settings(db)['state'], state)
            self.assertEqual(req.call_count, 3)
