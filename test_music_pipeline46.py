"""Offline intake, catalogue, advice and recheck tests with generated tones."""

import copy
import json
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

import ai22
import media48
import music22
import music_pipeline46 as app
import music_watch45 as watch
import test_music22 as fixture
import test_music_watch45 as intake
from music_audio import digest

GROUP = 'aaaaaaaa-2222-4333-8444-555555555555'
ARTIST = 'bbbbbbbb-2222-4333-8444-555555555555'
ANSWER = json.dumps({'confidence': 0.99, 'candidate_id': 'c1', 'reason': 'Ausgabe vollständig'})


class Basic(TestCase):
    call = fixture.MusicTest.call
    setUp = fixture.MusicTest.setUp

    def status(self):
        return self.call('pipeline46_status')

    def configure(self, **changes):
        status = self.status()
        options = copy.deepcopy(status['options'])
        if 'permissions' in changes:
            options['permissions'].update(changes.pop('permissions'))
        options.update({'enabled': True, 'interval': 300, **changes})
        return self.call('pipeline46_save', revision=status['revision'], confirmed=True, options=options)

    def test_scoped_consent(self):
        initial = self.status()
        self.assertNotIn('private', str(initial))
        for change in (
            {'permissions': {'add': True}},
            {'interval': 10},
            {'interval': True},
            {'permissions': {'delete': True}},
            {'second': True},
            {'enabled': 1},
        ):
            with self.assertRaises(ValueError):
                self.configure(**change)
        with music22.database(self.ctx) as db:
            self.assertTrue(app.allowed(db, 'import'))
            self.assertFalse(app.allowed(db, 'delete'))
        state = self.configure(permissions={'import': False})
        with self.assertRaises(ValueError):
            self.call(
                'pipeline46_save', revision=initial['revision'], options=state['options'], confirmed=True
            )
        self.call('save', interval=601)
        self.assertTrue(self.status()['summary']['stale'])
        with music22.database(self.ctx) as db:
            self.assertFalse(app.allowed(db, 'repair'))
            self.assertFalse(app.allowed(db, 'import'))

    def test_profile_only_read_no_download_probe(self):
        self.configure()
        self.allowed = False
        with (
            patch.object(app, '_probe_job', side_effect=AssertionError),
            patch.object(app, 'inventory', side_effect=AssertionError),
        ):
            music22.tick(self.ctx)
            self.assertFalse(self.status()['summary']['waiting'])

    def test_manual_policy_and_second_opinion(self):
        row = {
            'title': 'Record',
            'artist': 'Artist',
            'candidates': [
                {
                    'id': GROUP,
                    'title': 'Record',
                    'artist': 'Artist',
                    'year': '1990',
                    'edition': 'First',
                    'exact': True,
                    'tracks': 3,
                }
            ],
        }
        from test_ai22 import Policy

        suite = Policy()
        suite.setUp()
        self.addCleanup(suite.doCleanups)
        a, b = suite.profile('a'), suite.profile('b')
        suite.ctx['media_allowed'] = lambda: True
        cfg = {'ai': True, 'second': True}
        suite.task(a, 'music.match.lidarr')
        self.assertIsNone(app._answer(suite.ctx, row, [], cfg))
        self.assertIn('fehlt', row['ai']['warning'])
        suite.task(a, 'music.match.lidarr', second=b, grants=[a, b])
        suite.model.side_effect = [(ANSWER, 10, 2), (ANSWER.replace('"c1"', 'null'), 10, 2)]
        self.assertIsNone(app._answer(suite.ctx, row, [], cfg))
        self.assertTrue(row['ai']['warning'])
        suite.model.side_effect = None
        row.update(artist='Artist B')
        row['candidates'][0].update(artist='Artist B')
        self.assertEqual(app._answer(suite.ctx, row, [], cfg)['id'], GROUP)
        self.assertEqual(row['ai']['second'], 'b')
        self.assertFalse(row['ai']['cached'])
        self.assertEqual(app._answer(suite.ctx, row, [], cfg)['id'], GROUP)
        self.assertTrue(row['ai']['cached'])
        self.assertEqual(row['ai']['cost'], 0)
        suite.task(a, 'music.match.lidarr', mode='hint')
        self.assertIsNone(app._answer(suite.ctx, row, [], dict(cfg, second=False)))
        suite.task(a, 'music.match.lidarr', grants=[])
        suite.model.reset_mock()
        self.assertIsNone(app._answer(suite.ctx, row, [], cfg))
        suite.model.assert_not_called()


@skipUnless(fixture.CODECS, 'ffmpeg and mutagen required')
class Observed(TestCase):
    call = fixture.MusicTest.call
    save, scan = intake.Intake.save, intake.Intake.scan
    configure, status = Basic.configure, Basic.status

    def setUp(self):
        intake.Receipt.setUp(self)
        self.service.album.update(foreignAlbumId=GROUP)
        self.unknown = False
        self.hint = False
        self.absent = False
        self.excluded = False
        self.posts = []
        self.configure()

    def get(self, route, **params):
        if route in ('artist', 'artist/2'):
            artist = intake.Receipt.get(self, 'artist/2')
            artist.update(foreignArtistId=ARTIST, metadataProfileId=12)
            return [artist] if route == 'artist' else artist
        if route == 'album':
            return [] if self.absent else [self.service.album]
        if route == 'album/lookup':
            return [dict(self.service.album, id=0, artist=self.get('artist/2'))]
        if route == 'rootfolder':
            return [{'path': '/data/music'}]
        if route == 'importlistexclusion':
            return [{'foreignId': ARTIST}] if self.excluded else []
        if route == 'manualimport' and self.unknown and not (self.hint and params.get('artistId')):
            return []
        return intake.Receipt.get(self, route, **params)

    def enable_ai(self):
        model = patch('ai22.providers.complete', return_value=(ANSWER, 12, 8))
        self.addCleanup(model.stop)
        self.model = model.start()
        p = ai22.handle(
            'profile',
            {'name': 'Model', 'provider': 'OpenAI', 'url': 'https://example.org/v1', 'key': 'fake'},
            self.ctx,
        )
        ai22.handle('probe', {'id': p['id'], 'model': 'm'}, self.ctx)
        profile = ai22.handle('state', {}, self.ctx)['profiles'][p['id']]
        a = {'profile': p['id'], 'revision': profile['revision'], 'model': 'm'}
        ai22.handle(
            'task',
            {
                'task': 'music.match.lidarr',
                'selection': 'own',
                'mode': 'auto',
                'target': a,
                'grants': [a],
                'revision': 0,
            },
            self.ctx,
        )
        self.model.reset_mock()
        self.configure(ai=True)

    def test_verified_not_replayed(self):
        self.scan(300, True)
        self.assertEqual(len(self.service.bodies), 1, self.status())
        self.assertEqual(self.status()['records'][0]['state'], 'pending')
        self.service.ready = True
        self.dest.write_bytes(self.orig)
        music22.tick(self.ctx)
        with music22.database(self.ctx) as db:
            job = next(db.jobs())
            self.assertEqual(db.get(app.CASES + job['id'])['state'], 'verified')
        self.scan(1000, True)
        self.assertEqual(self.status()['summary']['verified'], 1)
        self.assertEqual(len(self.service.bodies), 1)
        self.assertEqual(self.path.read_bytes(), self.orig)
        proof = job['evidence'][0]
        record = media48.get(self.ctx, 'music', 'Lidarr-Inbox', digest([job['id'], proof['source40']]))
        self.assertTrue(record['confirmed'])
        self.assertEqual(record['checks']['stream40'], proof['stream40'])

    def test_safety_hook_retries_local_receipt_without_resending_import(self):
        import safety50

        self.scan(300, True)
        self.service.ready = True
        self.dest.write_bytes(self.orig)
        with patch.object(media48, 'record', side_effect=OSError):
            music22.tick(self.ctx)
        with music22.database(self.ctx) as db:
            job = next(db.jobs())
            self.assertEqual(job['status'], 'verified')
            self.assertIn('pipeline', db.get('receipt50')[job['id']][1])
            safety50.replay(db, self.ctx)
            self.assertFalse(db.get('receipt50'))
            self.assertEqual(db.get(app.CASES + job['id'])['state'], 'verified')
        self.assertEqual(len(self.service.bodies), 1)

    def test_media_gate_rechecked_after_advice(self):
        self.enable_ai()
        self.unknown = self.hint = True

        def finish(*args):
            self.allowed = False
            return ANSWER, 12, 8

        self.model.side_effect = finish
        self.scan(300, True)
        self.assertFalse(self.service.bodies)
        self.assertFalse(list(self.stage.iterdir()))

    def test_fingerprint_identical_sample_never_overrides_edition(self):
        self.unknown = True
        import music_fingerprint43

        with (
            patch.object(music_fingerprint43, 'MIN_SECONDS', 1),
            patch.object(
                music_fingerprint43.Fingerprints,
                'observe',
                return_value={
                    'status': 'indexed',
                    'matches': [{'kind': 'identical_sample'}],
                    'key': 'sample',
                },
            ) as observe,
        ):
            self.scan(300, True)
        self.assertEqual(observe.call_count, 1)
        self.assertEqual(self.status()['records'][0]['fingerprint']['sample'], 1)
        self.assertFalse(self.service.bodies)

    def test_audit_uses_one_query_for_many_deferrals(self):
        with music22.database(self.ctx) as db:
            for idx in range(125):
                row = app._new(db, digest(idx), 'watch', 'one', self.now)
                app._store(db, row, 'check', self.now, 'Ausgabe')
            calls = []
            db.db.set_trace_callback(calls.append)
            due = app.due_watch(db, self.now + 100)
            before = len(calls)
            self.assertFalse(any(due(digest(i)) for i in range(125)))
            self.assertEqual(len(calls), before)
            self.assertEqual(app.summary(db)['waiting'], 125)

    def test_ai_failure_cannot_grant_import(self):
        self.enable_ai()
        self.unknown = self.hint = True
        self.model.side_effect = TimeoutError
        self.scan(300, True)
        self.assertIn('error', self.status()['records'][0]['ai'])
        self.assertFalse(self.service.bodies)
        self.assertEqual(self.path.read_bytes(), self.orig)

    def test_unmatched_takes_artist_hint_only_with_real_proof(self):
        self.unknown = self.hint = True
        self.enable_ai()
        self.scan(300, True)
        case = self.status()['records'][0]
        self.assertEqual(case.get('hint'), 'KI', case)
        self.assertEqual(len(self.service.bodies), 1)
        prompt = self.model.call_args.args[4]
        self.assertIn('First', prompt)
        for hidden in ('incoming', 'release/', GROUP, ARTIST, *intake.IDS, 'private'):
            self.assertNotIn(hidden, prompt)
        self.assertEqual(self.path.read_bytes(), self.orig)

    def test_wrong_edition_cannot_import_even_with_ai(self):
        self.unknown = self.hint = True
        self.enable_ai()
        self.service.revision += 1
        self.scan(300, True)
        self.assertFalse(self.service.bodies)
        self.assertEqual(self.status()['summary']['waiting'], 1)
        self.assertFalse(list(self.stage.iterdir()))
        self.assertEqual(self.path.read_bytes(), self.orig)
        self.scan(301, True)
        self.assertEqual(self.status()['records'][0]['failures'], 1)
        self.scan(600, True)
        self.assertTrue(self.status()['records'][0]['ai']['cached'])
        self.assertEqual(self.status()['summary']['recurring'], 1)
        self.assertEqual(self.model.call_count, 1)

    def test_rule_review_retry_and_release(self):
        self.unknown = True
        self.scan(300, True)
        report = self.status()
        case = report['records'][0]
        self.assertTrue(case['binding'])
        payload = {
            'id': case['id'],
            'revision': report['revision'],
            'proof': case['proof'],
            'confirmed': True,
        }
        with self.assertRaises(ValueError):
            self.call('pipeline46_rule', choice='arbitrary', **payload)
        self.call('pipeline46_rule', choice='hold', **payload)
        self.unknown = False
        self.scan(301, True)
        self.assertFalse(self.service.bodies)
        self.assertEqual(self.status()['records'][0]['state'], 'hold')
        with self.assertRaises(ValueError):
            self.call('pipeline46_retry', **payload)
        rule = self.status()['rules'][0]
        self.call(
            'pipeline46_forget',
            id=rule['id'],
            proof=rule['proof'],
            revision=report['revision'],
            confirmed=True,
        )
        self.scan(1000, True)
        self.assertEqual(len(self.service.bodies), 1)

    def test_missing_import_right(self):
        self.configure(permissions={'import': False})
        self.scan(300, True)
        self.assertFalse(self.service.bodies)
        self.assertFalse(list(self.stage.iterdir()))
        self.assertEqual(self.path.read_bytes(), self.orig)

    def test_manual_preference_rechecks_all_ids(self):
        self.unknown = True
        self.scan(300, True)
        report = self.status()
        row = report['records'][0]
        self.call(
            'pipeline46_rule',
            id=row['id'],
            revision=report['revision'],
            confirmed=True,
            proof=row['proof'],
            choice=row['candidates'][0]['id'],
        )
        self.hint = True
        self.scan(301, True)
        self.assertEqual(len(self.service.bodies), 1)
        self.assertEqual(self.status()['records'][0]['hint'], 'Regel')

    def test_spurious_album_add_not_allowed(self):
        self.unknown = self.absent = True
        self.configure(catalogue=True)
        self.scan(300, True)
        self.assertEqual(self.status()['records'][0].get('catalogue'), 'passendes Album fehlt')
        self.assertFalse(self.service.bodies)
        self.configure(catalogue=True, permissions={'add': True})
        self.excluded = True
        self.scan(600, True)
        self.assertFalse(self.service.bodies)
        self.assertFalse(self.status()['summary']['albums'])

    def test_missing_album_add_confirm_and_import_later(self):
        self.unknown = self.absent = True
        self.configure(catalogue=True, permissions={'add': True})

        def add(route, data):
            self.posts.append((route, data))
            return self.service.album

        with patch.object(self.api, 'call', side_effect=add):
            self.scan(300, True)
        self.assertEqual(len(self.posts), 1, self.status())
        self.assertEqual(self.posts[0][0], 'album')
        self.assertEqual(self.posts[0][1]['artistId'], 2)
        self.assertEqual(self.posts[0][1]['addOptions'], {'searchForNewAlbum': False})
        self.assertEqual(self.status()['summary']['albums'], 1)
        self.assertFalse(self.service.bodies)
        self.absent = self.unknown = False
        self.scan(600, True)
        self.assertEqual(len(self.service.bodies), 1)

    def test_album_timeout_is_not_replayed(self):
        self.unknown = self.absent = True
        self.configure(catalogue=True, permissions={'add': True})
        with patch.object(self.api, 'call', side_effect=TimeoutError) as add:
            self.scan(300, True)
            self.scan(600, True)
            self.assertEqual(add.call_count, 1)
        self.assertFalse(self.service.bodies)
        self.assertIn('unklar', self.status()['records'][0]['catalogue'])

    def test_closed_window_or_changed_package(self):
        self.unknown = True
        self.scan(300, True)
        self.allowed = False
        self.scan(600, True)
        self.assertEqual(self.status()['records'][0]['failures'], 1)
        self.path.write_bytes(b'changed')
        os.utime(self.path, (1000, 1000))
        self.allowed = True
        self.scan(900, True)
        self.assertEqual(self.status()['records'][0]['state'], 'gone')
        self.assertFalse(self.service.bodies)


@skipUnless(fixture.CODECS, 'ffmpeg and mutagen required')
class Queue(TestCase):
    call = fixture.MusicTest.call
    status, configure = Basic.status, Basic.configure

    def setUp(self):
        fixture.MusicTest.setUp(self)
        self.path.unlink()
        fixture.generate(self.path)
        self.service.revision = 7
        self.configure(ai=True)
        music22.tick(self.ctx)
        self.now = int(self.path.stat().st_ctime) + 100

    def cycle(self, offset=0):
        with music22.database(self.ctx) as db:
            return app.tick(db, music22.Lidarr(db.config, self.ctx), self.ctx, self.now + offset)

    def test_strict_retry_then_regular_manual_preview(self):
        self.assertTrue(self.cycle())
        case = self.status()['records'][0]
        self.assertIn('error', case['ai'])
        self.assertEqual(case.get('tracks'), 1, case)
        self.assertFalse(self.cycle(50))
        self.service.revision = 5
        with patch.object(watch, '_copy', side_effect=AssertionError):
            self.assertTrue(self.cycle(301))
        self.assertEqual(self.call('status')['jobs'][0]['status'], 'new')
        music22.tick(self.ctx)
        self.assertEqual(self.call('status')['jobs'][0]['status'], 'ready')
        self.assertFalse(self.service.bodies)
        self.assertFalse(list(self.stage.iterdir()))

    def test_never_retry_uncertain_or_quarantined(self):
        with music22.database(self.ctx) as db:
            job = next(db.jobs())
            db.save(job, 'quarantine', 'Audioprüfung')
        self.assertTrue(self.cycle())
        self.assertEqual(self.status()['records'][0]['state'], 'manual')
        self.assertFalse(self.cycle(100000))
        self.assertFalse(self.service.bodies)
        self.assertEqual(self.call('status')['jobs'][0]['status'], 'quarantine')

    def test_active_client_prohibits_file_probe(self):
        self.service.active = True
        with patch.object(watch, '_copy') as copy:
            self.cycle()
            copy.assert_not_called()
        self.assertEqual(self.call('status')['jobs'][0]['status'], 'review')
        self.assertFalse(self.service.bodies)

    def test_edited_input_rechecked_on_copy(self):
        self.cycle()
        os.utime(self.path, (2000, 2000))
        with patch.object(watch, '_copy', wraps=watch._copy) as copy:
            self.cycle(301)
            self.assertEqual(copy.call_count, 1)

    def test_completed_but_no_album_only_diagnosed(self):
        old = self.call('status')['jobs'][0]['id']
        self.service.row['artistId'] = None
        self.service.row['albumId'] = None
        with music22.database(self.ctx) as db:
            music22.poll(db, music22.Lidarr(db.config, self.ctx), self.now)
            self.assertEqual(db.job(old)['status'], 'gone')
        with patch.object(watch, '_copy') as copy:
            self.assertTrue(self.cycle())
            copy.assert_not_called()
        self.assertIn('error', self.status()['records'][0]['ai'])
        self.assertFalse(self.service.bodies)

    def test_no_mutations_in_idle_loop(self):
        self.cycle()
        with music22.database(self.ctx) as db:
            api = music22.Lidarr(db.config, self.ctx)
            changes = db.db.total_changes
            with patch.object(app, '_probe_job', side_effect=AssertionError):
                for i in range(50):
                    self.assertFalse(app.tick(db, api, self.ctx, self.now + 1 + i))
            self.assertEqual(changes, db.db.total_changes)
