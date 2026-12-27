"""Client contract fixtures. All network and file roots isolated."""
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch, Mock
from xmlrpc.client import dumps, loads

import music22
import music_clients
from care23_profiles import TORRENT_FIELDS, FILE_FIELDS


def response(*rows):
    return dumps((rows,), methodresponse=True).encode()


def rt(key="a", name="Album", path="/downloads/Album"):
    return [key * 40, name, 1, 200, 200, 0, 2500, 1, 1, int(time.time()) - 7800,
            "music", path, "/downloads", 1, 1]


def amule():
    shared = dict(hash="c" * 32, name="Single.flac", size_bytes=1000, incomplete=False,
                  uploaded_bytes_total=2000, shared_since_at=int(time.time()) - 9000)
    return [
        dict(token="valid.session.token"),
        dict(categories=[dict(index=2, name="music", save_path="/music/")], total=1),
        dict(downloads=[dict(hash="b" * 32, name="Partial.flac", status="downloading", category_index=2)]),
        dict(shared=[shared]),
        dict(shared, directory="/music"),
    ]


class Profiles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ctx = dict(root=self.root, seal=lambda v: 'sealed:' + v, unseal=lambda v: v[7:],
                        media_allowed=lambda: True, notify=Mock())
        self.fetch = patch('music_clients.Session.fetch')
        self.http = self.fetch.start()
        self.addCleanup(self.fetch.stop)
        self.add_profile('rt', 'rtorrent', '/downloads')
        self.add_profile('ed', 'amule', '/music')

    def add_profile(self, name, kind, prefix):
        self.call('profile', name=name, kind=kind, prefix=prefix, url='http://client/RPC2',
                  category='music', key='abc123', user='tester', seed_ratio=1, seed_hours=0)

    def call(self, operation, **payload):
        return music22.handle(operation, payload, self.ctx)

    def test_profile_types_and_media_gate(self):
        result = self.call('profiles')
        self.assertIn('rtorrent', result['types'])
        self.assertIn('amule', result['types'])
        self.assertNotIn('abc123', str(result))
        self.assertEqual(set(self.call('cleanup_care_status')['peers']), {'rt', 'ed'})
        self.ctx['media_allowed'] = lambda: False
        for op, args in [('inspect', dict(name='rt')), ('inspect', dict(name='ed')),
                         ('cleanup_care_cross', dict(profiles=['rt'])),
                         ('cleanup_care_manifest', dict(name='ed'))]:
            with self.assertRaises(ValueError):
                self.call(op, **args)
        self.http.assert_not_called()

    def test_rt_i8_and_manifest(self):
        data = response(rt()).replace(b'<int>200</int>', b'<i8>4500000000</i8>')
        self.http.side_effect = [data, data, data, response(['bad.exe', 100, 1, 1, 1])]
        result = self.call('inspect', name='rt')
        self.assertNotIn('/downloads', str(result))
        item = result['entries'][0]
        self.assertTrue(item['complete'])
        self.assertFalse(item['eligible'])
        self.assertEqual(item['ratio'], 2.5)
        self.assertGreaterEqual(item['seconds'], 7800)
        rows = self.call('cleanup_care_manifest', name='rt')
        files = self.call('cleanup_care_manifest', name='rt', ticket=rows['rows'][0]['ticket'])
        self.assertEqual(files['hits'], 1)
        for i, call in enumerate(self.http.call_args_list):
            self.assertEqual(call.args[0], '')
            self.assertEqual(call.kwargs['auth'], ('tester','abc123'))
            args, method = loads(call.kwargs['data'])
            self.assertEqual(method, 'f.multicall' if i == 3 else 'd.multicall2')
            self.assertEqual(args, ('a'*40, '', *FILE_FIELDS) if i == 3 else ('', 'main', *TORRENT_FIELDS))

    def test_refuses_untrusted_or_incomplete_responses(self):
        for bad in [b'<!DOCTYPE test><x/>', b'\0', response(rt(), rt()), response(rt()[:2])]:
            self.http.side_effect = [bad]
            with self.assertRaises(ValueError):
                self.call('inspect', name='rt')
        for bad in [dict(token='invalid\nheader'), dict(token='')]:
            self.http.side_effect = [bad]
            with self.assertRaises(ValueError):
                self.call('inspect', name='ed')
        fake = amule()
        fake[3]['total'] = 2500
        self.http.side_effect = fake
        with self.assertRaises(ValueError):
            self.call('inspect', name='ed')

    def test_amule_login_active_shared_and_directory(self):
        fake = amule()
        self.http.side_effect = fake
        result = self.call('inspect', name='ed')
        self.assertNotIn('token', str(result))
        self.assertNotIn('/music', str(result))
        active, shared = result['entries']
        self.assertFalse(active['complete'])
        self.assertTrue(shared['complete'])
        self.assertEqual(shared['category'], 'music')
        self.assertEqual(shared['ratio'], 2)
        self.assertFalse(shared['eligible'])
        self.assertEqual([call.args[0] for call in self.http.call_args_list], [
            '/api/v1/' + s for s in ('auth/login', 'categories', 'downloads', 'shared', 'shared/' + 'c'*32)])
        self.assertEqual(self.http.call_args_list[0].kwargs['json'], {'password': 'abc123'})
        for call in self.http.call_args_list[1:]:
            self.assertNotIn('json', call.kwargs)
            self.assertNotIn('data', call.kwargs)
            self.assertEqual(call.kwargs['headers']['Authorization'], 'Bearer valid.session.token')

    def test_neither_profile_can_be_imported_or_stopped(self):
        for name, kind in [('ed', 'amule'), ('rt','rtorrent')]:
            with self.assertRaises(ValueError):
                music_clients.require_complete({}, self.ctx, {'kind': kind}, {})
            revision = self.call('cleanup_care_seed_rules', name=name)['revision']
            self.call('cleanup_care_seed_save', name=name, revision=revision, rule='watch', priority=0,
                      minSeedTime=0, maxSeedTime=1, minSeeders=0, maxInactiveDays=-1,
                      maxRatio=1, privacyType='Both')
            self.http.side_effect = amule() if name == 'ed' else [response(rt())]
            result = self.call('cleanup_care_seeding', name=name)
            self.assertNotIn('stamp', str(result))
            self.assertTrue(result['rows'])

    def test_cross_profile_alias_including_other_categories_and_ancestors(self):
        rows = [rt("a", "One", "/downloads/Single.flac"), rt("b", "Two", "/downloads/Album"),
                rt("f", "Three", "/downloads/Album/Track.flac")]
        rows[0][10] = "other"
        self.http.side_effect = [response(*rows), *amule()]
        with patch("care23_cross._physical") as physical:
            result = self.call('cleanup_care_cross', profiles=['rt','ed'])
        physical.assert_not_called()
        self.assertFalse(result['partial'])
        self.assertEqual(result['hits'], 2)
        self.assertNotIn('/downloads', str(result))
        self.assertNotIn('a'*40, str(result))
        self.assertIn("Gleicher Zielpfad",str(result))
        self.assertIn("Überlappende Zielordner",str(result))

    def test_cross_hardlinks_symlink_and_same_identifier(self):
        self.add_profile('rt2', 'rtorrent', '/mnt')
        box = self.root / 'downloads'
        for name in ['Album','Bonus']:
            (box/name).mkdir(parents=True)
        track = box / 'Album' / 'a.flac'
        track.write_bytes(b'content')
        (box/'Bonus'/'b.flac').hardlink_to(track)
        (box/'Bonus'/'alias').symlink_to(self.root)
        self.http.side_effect = [response(rt()),response(rt('a','Alt','/mnt/Bonus'))]
        with patch.object(music22, 'DOWNLOADS', box):
            result = self.call('cleanup_care_cross',profiles=['rt','rt2'],physical=True)
        self.assertTrue(result['partial'])
        self.assertEqual(result['hits'],1)
        self.assertEqual(result['scanned'],5)
        self.assertIn('Gleiche Download-Kennung',str(result))
        self.assertIn('Hardlink',str(result))
        self.assertEqual(track.read_bytes(),b'content')

    def test_ambiguous_profile_selection_and_missing_data(self):
        for invalid in [[], ['rt','rt'], [None], ['other'], 'rt']:
            with self.assertRaises(ValueError):
                self.call('cleanup_care_cross',profiles=invalid)
        self.http.assert_not_called()
        self.http.side_effect = [response(rt(path='/other/path'))]
        self.assertTrue(self.call('cleanup_care_cross',profiles=['rt'])['partial'])


    def test_amule_category_priority_and_bounded_detail_queries(self):
        def all_shares():
            data = amule()
            data[1] = dict(categories=[dict(index=5, name='also', save_path='/music'),
                                       dict(index=2, name='music', save_path='/music/')])
            sample = data[3]['shared'][0]
            rows = [dict(sample, hash=f'{n:032x}') for n in range(10)]
            return [*data[:3], dict(shared=rows), *(dict(entry, directory='/music') for entry in rows[:8])]
        self.http.side_effect = all_shares()
        result = self.call('cleanup_care_manifest', name='ed')
        self.assertEqual(self.http.call_count, 12)
        self.assertEqual(result['total'], 9)
        self.assertEqual(result['unresolved'], 2)
        self.http.side_effect = all_shares()
        result = self.call('cleanup_care_cross', profiles=['ed'])
        self.assertTrue(result['partial'])

    def test_incomplete_client_does_not_report_clear(self):
        self.http.side_effect = [response(rt()), RuntimeError('private.token')]
        with self.assertRaisesRegex(ValueError, 'abgebrochen') as error:
            self.call('cleanup_care_cross', profiles=['rt','ed'])
        self.assertNotIn('private.token', str(error.exception))

    def test_metadata_time_budget(self):
        self.http.side_effect = [response(rt())]
        with patch.object(music22, 'DOWNLOADS', self.root), patch('care23_cross.time.monotonic',
                                                                   side_effect=[1.0,12.0]):
            result = self.call('cleanup_care_cross', profiles=['rt'],physical=True)
        self.assertTrue(result['partial'])
        self.assertEqual(result['scanned'],0)
