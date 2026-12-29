"""Client evidence only. No live connections, credentials or media."""

import os
import tempfile
import unittest
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from unittest.mock import patch

import booksab30
import lidarr29
import music22
import music_blocks32
import music_clients
import music_lidarr
import music_watch_sources45 as source
from music_audio import Retry, Review, digest


class Sources(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.mount = self.base / 'music-downloads'
        self.mount.mkdir()
        self.enterContext(patch.object(music22, 'DOWNLOADS', self.mount))
        self.enterContext(
            patch.dict(os.environ, BA22_ROOT=str(self.base), BA_BOOK30='1', BA_LIDARR29='1', BA_LIDARR29_LIVE='1')
        )
        self.ledger = booksab30.shared_state()
        booksab30.seed_sab(self.ledger, 'listenarr', ['book'])
        self.profile = {
            'kind': 'sabnzbd',
            'secret': 'test',
            'user': '',
            'url': 'http://sab:8080',
            'category': 'music',
            'prefix': '/downloads',
        }
        self.config = music22.DEFAULT | {
            'client': 'selected',
            'source': 'selected',
            'source_profile': self.profile.copy(),
            'inbox': '/ssd_downloads/complete',
            'url': 'http://lidarr:8686',
        }
        self.data = {'clients': {'selected': self.profile}}
        self.db = SimpleNamespace(config=self.config, get=self.data.get)
        self.sab = {'kind': 'sab', 'folder': self.config['inbox']}
        self.tidarr = {'kind': 'tidarr', 'folder': self.sab['folder'] + '/tidarr'}
        record = {
            'revision': 1,
            'config': dict(lidarr29.DEFAULT, enabled=True),
            'secrets': {'tidarr_key': 'simulated'},
        }
        self.enterContext(patch.dict(os.environ, BA_LIDARR29_APPROVAL=lidarr29.identity(record)))
        self.ops = SimpleNamespace(root=self.base, get={lidarr29.PROFILE: record}.get)
        self.ctx = {'ops': self.ops, 'unseal': lambda _: 'simulated'}
        self.native = self.enterContext(patch.object(music_lidarr, 'request'))
        self.fetch = self.enterContext(patch.object(music_clients.Session, 'fetch'))

    def folder(self, *names):
        for name in names:
            (self.mount / name).mkdir(parents=True, exist_ok=True)

    def packages(self, p=None):
        items = list(source.candidates(self.db, self.ctx, p or self.sab))
        for path, ident in items:
            self.assertIs(type(path), PurePosixPath)
            self.assertFalse(path.is_absolute())
            self.assertIs(type(ident), str)
        return [(str(path), ident) for path, ident in items]

    @staticmethod
    def slot(ident, **kw):
        return {
            'nzo_id': ident,
            'category': 'music',
            'storage': '/downloads/' + ident,
            'status': 'Completed',
            'fail_message': '',
        } | kw

    def serve(self, *slots, active=()):
        self.fetch.side_effect = [
            {'queue': {'slots': list(active), 'noofslots': len(active)}},
            {'history': {'slots': list(slots), 'noofslots': str(len(slots))}},
        ]

    @staticmethod
    def tid(ident, **kw):
        return {'id': ident, 'source': 'lidarr', 'type': 'album', 'status': 'finished'} | kw

    def queue(self, *items):
        self.native.return_value = {'queue': list(items), 'total': len(items), 'offset': 0}

    def test_sab_uses_selected_client_mapping_and_queue(self):
        self.folder(
            'album/set', 'foreign', 'failed', 'book', 'active', 'other', 'absent-category', 'stale', 'tidarr/77'
        )
        self.serve(
            self.slot('one', storage='/downloads/album/set'),
            self.slot('foreign', category='tv'),
            self.slot('failed', fail_message='invalid'),
            self.slot('book'),
            self.slot('active'),
            self.slot('other', downloadClient='wrong'),
            self.slot('absent-category', category=''),
            self.slot('stale', status='Verifying'),
            self.slot('tidarr_nzo_77', storage='/downloads/tidarr/77'),
            self.slot('gone'),
            active=[self.slot('ACTIVE', status='Downloading')],
        )
        self.assertEqual(self.packages(), [('album/set', 'one')])
        self.assertEqual([x.args[0] for x in self.fetch.call_args_list], ['/api', '/api'])
        params = [x.kwargs['params'] for x in self.fetch.call_args_list]
        self.assertEqual([x['mode'] for x in params], ['queue', 'history'])
        self.assertEqual(params[1]['category'], 'music')
        self.assertNotIn('category', params[0])
        self.native.assert_not_called()

    def test_sab_requires_exact_client_and_category(self):
        for change in ({'kind': 'nzbget'}, {'category': 'music2'}, {'prefix': '/elsewhere'}):
            self.data['clients']['selected'] = self.profile | change
            with self.assertRaises(Review):
                self.packages()
        self.data['clients']['selected'] = self.profile
        for changes in ({'client': 'other'}, {'source': ''}, {'category': ''}, {'category': '*'}):
            self.db.config = self.config | changes
            with self.assertRaises(Review):
                self.packages()
        self.fetch.assert_not_called()

    def test_sab_protected_unsafe_and_overlapping_folders(self):
        self.folder(
            'ok', 'album/cd', 'duplicate', 'other', 'tidarr/90', 'stage', 'live version', 'protected', '.hidden'
        )
        (self.mount / 'link').symlink_to(self.mount / 'ok')
        (self.mount / 'file').touch()
        self.config.update(
            stage=self.sab['folder'] + '/stage',
            imports24={'protect': [self.sab['folder'] + '/protected'], 'forbidden': [], 'system': []},
        )
        self.serve(
            *(self.slot(i) for i in ('ok', 'album', 'duplicate', 'stage', 'protected', 'link', 'file')),
            self.slot('hidden', storage='/downloads/.hidden'),
            self.slot('nested', storage='/downloads/album/cd'),
            self.slot('also', storage='/downloads/duplicate', category='podcast'),
            self.slot('unsafe', storage='/downloads/other/../ok'),
            self.slot('else', storage='/outside/ok'),
            self.slot('other', name='Hörspiel'),
            self.slot('live', storage='/downloads/live version'),
            self.slot('not_music', storage='/downloads/tidarr/90'),
        )
        self.assertEqual(self.packages(), [('ok', 'ok')])

    def test_sab_all_pages_complete_before_first_candidate(self):
        self.folder('one', 'two')
        self.fetch.side_effect = [
            {'queue': {'slots': [], 'noofslots': 0}},
            {'history': {'slots': [self.slot('one')], 'noofslots': 2}},
            {'history': {'slots': [self.slot('two')], 'noofslots': 2}},
        ]
        self.assertEqual(self.packages(), [('one', 'one'), ('two', 'two')])
        self.assertEqual(self.fetch.call_args.kwargs['params']['start'], 1)
        for last in (
            {'slots': [], 'noofslots': 2},
            {'slots': [self.slot('two')], 'noofslots': 3},
            {'slots': [self.slot('ONE')], 'noofslots': 2},
            {'slots': [self.slot('two')]},
            {'slots': [self.slot('two')], 'noofslots': 2, 'error': 'private'},
        ):
            self.fetch.side_effect = [
                {'queue': {'slots': [], 'noofslots': 0}},
                {'history': {'slots': [self.slot('one')], 'noofslots': 2}},
                {'history': last},
            ]
            with self.assertRaises(Review):
                next(source.candidates(self.db, self.ctx, self.sab))

    def test_tidarr_live_metadata_positive_only_and_recheck(self):
        self.folder('tidarr/12', 'tidarr/13', 'tidarr/14', 'tidarr/15', 'tidarr/16', 'tidarr/17', 'tidarr/18')
        self.queue(
            self.tid(12),
            self.tid('13', source='listenarr'),
            self.tid(14, status='processing'),
            self.tid(15, type='track'),
            self.tid(16, error='failed'),
            self.tid(17, title='Hörspiel'),
            self.tid(19),
        )
        self.assertEqual(self.packages(self.tidarr), [('tidarr/12', 'tidarr_nzo_12')])
        self.assertTrue(self.native.call_args.args[0].endswith('/api/queue/list'))
        self.assertEqual(self.native.call_args.args[1]['offset'], 0)
        self.assertEqual(self.native.call_args.args[2], {'X-Api-Key': 'simulated'})
        self.fetch.assert_not_called()
        self.queue()
        self.assertEqual(self.packages(self.tidarr), [])
        self.queue(self.tid('12'))
        with booksab30._db(self.ledger) as db:
            db.execute(
                "INSERT INTO jobs(ref,client,service,title,submitted,hidden) VALUES ('12','listenarr','tidarr','',0,1)"
            )
        self.assertEqual(self.packages(self.tidarr), [])
        self.assertEqual(self.native.call_count, 3)

    def test_tidarr_disallows_unconfirmed_host_profile(self):
        with patch.dict(os.environ, BA_LIDARR29_APPROVAL='old'), self.assertRaises(Review):
            self.packages(self.tidarr)
        self.native.assert_not_called()

    def test_tidarr_rejects_truncated_queue_or_ownership(self):
        self.folder('tidarr/1')
        first = {'queue': [self.tid(1)], 'offset': 0, 'total': 2}
        for last in (
            {'queue': [], 'offset': 1, 'total': 2},
            {'queue': [self.tid('1')], 'offset': 1, 'total': 2},
            {'queue': [self.tid(2)], 'offset': 0, 'total': 2},
            {'queue': [self.tid(2)], 'offset': 1, 'total': 1},
        ):
            self.native.side_effect = [first, last]
            with self.assertRaises(Review):
                next(source.candidates(self.db, self.ctx, self.tidarr))
        self.native.side_effect = None
        self.queue(self.tid('1'))
        (self.ledger / booksab30.DATABASE).unlink()
        with self.assertRaises(Review):
            self.packages(self.tidarr)

    def test_blocked_downloads_and_native_ids(self):
        self.folder('tidarr/44', 'done')
        self.data[music_blocks32.endpoint(self.config['url'])] = {
            'rule': {'download': digest('done'), 'native': '44'}
        }
        self.queue(self.tid('44'))
        self.serve(self.slot('done'))
        self.assertEqual(self.packages(self.tidarr), [])
        self.assertEqual(self.packages(), [])

    def test_errors_are_safe_and_no_fallback_to_unverified_scans(self):
        with self.assertRaises(Review):
            self.packages({'kind': 'folder'})
        self.fetch.side_effect = OSError('private URL with secret')
        self.native.side_effect = RuntimeError('private request')
        for p in (self.sab, self.tidarr):
            with self.assertRaises(Retry) as exc:
                self.packages(p)
            self.assertNotIn('private', str(exc.exception))
