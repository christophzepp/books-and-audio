"""Importarr previews only. Tests stay within a temporary library and a local Lidarr double."""

import unittest
from unittest.mock import patch, Mock
import music22
import test_music22 as fixture


class Agent(unittest.TestCase):
    call = fixture.MusicTest.call

    def setUp(self):
        fixture.MusicTest.setUp(self)
        self.service.album['releases'][0]['trackCount'] = 1
        self.service.album['statistics'] = dict(trackCount=1)
        self.ctx['ai'] = Mock(return_value={'ok': True, 'candidate_id': '3', 'reason': 'Titel'})

        def service(url, params, headers, data=None, method=None, auth=None):
            route = url.split('/api/v1/')[-1]
            if route == 'album':
                return [self.service.album]
            result = self.service.request(url, params, headers, data, method, auth)
            if route == 'manualimport':
                result[0].update(
                    id=34,
                    artist=dict(id=2, artistName='Artist'),
                    album=dict(id=3, title='Album'),
                    rejections=[dict(reason='Track not recognized')],
                )
            if route == 'track':
                return result[:1]
            return result

        stub = patch('music_lidarr.request', side_effect=service)
        stub.start()
        self.addCleanup(stub.stop)

    def recommend(self):
        music22.tick(self.ctx)
        self.job = self.call('imports.sources')['jobs'][0]['id']
        r = self.call('helpers.agent', id=self.job, ai=True)
        self.assertTrue(r['dry_run'])
        self.assertEqual(self.service.bodies, [])
        args = self.ctx['ai'].call_args.args[1]
        self.assertEqual(args['artist'], 'Artist')
        self.assertEqual(args['tracks'], ['First'])
        self.assertEqual(args['candidates'][0]['tracks'], 1)
        self.assertNotIn('/ssd_downloads', str(args))
        self.assertNotIn('SAB_1', str(args))
        self.params = dict(id=self.job, ticket=r['proposal']['ticket'])

    def test_scoped_preview(self):
        self.recommend()
        data = self.call('helpers.agent', **self.params, handoff='tracks')
        self.assertEqual(data['edition'], 5)
        self.assertEqual(data['tracks'][0]['id'], 4)
        self.assertEqual(data['files'], ['First.flac'])
        self.assertEqual(self.ctx['ai'].call_count, 1)
        for kwargs in [
            dict(handoff='tracks', ticket='fake'),
            dict(handoff='preview', index=0, track=123),
            dict(handoff='preview', index=True, track=4),
            dict(handoff='apply'),
        ]:
            with self.assertRaises(ValueError):
                self.call('helpers.agent', **self.params | kwargs)
        with (
            patch('import_agent23.time.time', return_value=9_000_000_000),
            self.assertRaisesRegex(ValueError, 'abgelaufen'),
        ):
            self.call('helpers.agent', **self.params, handoff='tracks')
        self.allowed = False
        with self.assertRaises(ValueError):
            self.call('helpers.agent', **self.params, handoff='tracks')
        self.allowed = True
        self.service.album['releases'][0]['id'] = 8
        with self.assertRaisesRegex(ValueError, 'Ausgabe'):
            self.call('helpers.agent', **self.params, handoff='tracks')
        with music22.database(self.ctx) as db:
            self.assertFalse(db.get('batch'))
        self.assertFalse(self.service.bodies)

    def test_expired_on_new_review_and_no_occupied_positions(self):
        self.recommend()
        self.service.ready = True
        with self.assertRaisesRegex(ValueError, 'freie Titelposition'):
            self.call('helpers.agent', **self.params, handoff='tracks')
        self.service.ready = False
        self.call('helpers.agent', id=self.job, ai=False)
        with self.assertRaisesRegex(ValueError, 'abgelaufen'):
            self.call('helpers.agent', **self.params, handoff='tracks')
        self.assertEqual(self.ctx['ai'].call_count, 1)

    @unittest.skipUnless(fixture.CODECS, 'ffmpeg and mutagen required')
    def test_copy_compare_and_approve_correction_only(self):
        self.path.unlink()
        fixture.generate(self.path)
        pristine = self.path.read_bytes()
        self.recommend()
        params = dict(self.params, handoff='preview', index=0, track=4)
        with self.assertRaisesRegex(ValueError, 'Arbeitskopie'):
            self.call('helpers.agent', **params)
        self.call('imports.stage', job=self.job, index=0, confirm=True)
        music22.tick(self.ctx)
        view = self.call('helpers.agent', **params)
        self.assertEqual(view['preview']['changes'][0]['after']['album'], 'Album')
        submit = dict(view['body'], revision=view['preview']['revision'])
        self.service.album['releases'][0]['id'] = 77
        with self.assertRaisesRegex(ValueError, 'Ausgabe'):
            self.call('batch_apply', **submit)
        self.service.album['releases'][0]['id'] = 5
        self.assertEqual(self.call('batch_apply', **submit)['added'], 1)
        music22.tick(self.ctx)
        with music22.database(self.ctx) as db:
            original = db.get('audio-entry:' + submit['ids'][0])
            corrected = db.get('audio-entry:' + original['derived'])
            self.assertEqual(corrected['proof']['tags']['album'], 'Album')
            self.assertEqual(corrected['proof']['pcm'], original['proof']['pcm'])
        self.assertEqual(self.path.read_bytes(), pristine)
        self.assertFalse(self.service.bodies)
        self.assertEqual(self.ctx['ai'].call_count, 1)
