import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import pine_move_host as host
from tracking_guid_host import digest


USER = 'PineUser'
UPSTREAM = 'https://pods.example'
SCOPE = digest([UPSTREAM, USER])
FEED = 'https://publisher.example/channel?private=x'
MEDIA = 'https://media.example/Ärger.mp3?private=123'
GUID = 'médïa "unique"'
ROW = dict(schema=1, scope=SCOPE, user_id=2, podcast_id=4, episode_id=11,
           feed=digest(FEED), guid=digest(GUID))
PROOF = dict(episode_id=11, source=digest([FEED, MEDIA]), guid=digest(GUID))


class ProofTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.db_path = Path(root.name) / 'state.sqlite'
        self.output = Path(root.name) / 'pine-moves.json'
        db = sqlite3.connect(self.db_path)
        self.addCleanup(db.close)
        db.execute('CREATE TABLE state (id TEXT PRIMARY KEY, value TEXT NOT NULL)')
        account = dict(pinepods=dict(base_url=UPSTREAM, username=USER, native_user_id=2))
        db.executemany('INSERT INTO state VALUES(?,?)', [
            ('_podcast_accounts', json.dumps(account)),
            ('_pine_move_request:1', json.dumps(ROW)),
            ('_pine_move_request:2', json.dumps(dict(ROW, user_id=7))),
            ('_pine_move_request:3', json.dumps(dict(ROW, scope=digest('other')))),
            ('_other', 'unused')])
        db.commit()
        # Exercise the actual query offline. Emulate only PostgreSQL's encoding
        # functions, keeping joins, predicates and window counts identical.
        self.pg = sqlite3.connect(':memory:')
        self.addCleanup(self.pg.close)
        self.pg.create_function('to_json', 1, lambda x: json.dumps(x, ensure_ascii=False))
        self.pg.create_function('convert_to', 2, lambda x, enc: x.encode(enc))
        self.pg.create_function('sha256', 1, lambda b: hashlib.sha256(b).digest())
        self.pg.create_function('encode', 2, lambda b, enc: b.hex())
        self.pg.create_function('json_build_array', -1, lambda *args: json.dumps(args))
        self.pg.executescript("""
            ATTACH DATABASE ':memory:' AS public;
            CREATE TABLE public.Users(userid INTEGER PRIMARY KEY, username TEXT);
            CREATE TABLE public.Podcasts(podcastid INTEGER PRIMARY KEY, userid INTEGER, feedurl TEXT);
            CREATE TABLE public.DownloadedEpisodes(userid INTEGER, episodeid INTEGER);
            CREATE TABLE public.Episodes(episodeid INTEGER PRIMARY KEY, podcastid INTEGER,
                                         episodeurl TEXT, episodeguid TEXT);
        """)
        self.pg.executemany('INSERT INTO public.Users VALUES(?,?)', [(2, USER), (3, 'Another')])
        self.pg.executemany('INSERT INTO public.Podcasts VALUES(?,?,?)', [
            (4, 2, FEED), (5, 2, FEED + '2'), (6, 3, FEED)])
        self.pg.executemany('INSERT INTO public.Episodes VALUES(?,?,?,?)', [
            (11, 4, MEDIA, GUID), (12, 5, MEDIA + '2', GUID), (13, 6, MEDIA, GUID),
            (14, 4, MEDIA + '4', 'four')])

    def run_sql(self, args, *, input, **options):
        self.assertIn('default_transaction_read_only=on', ' '.join(args))
        for clear in (USER, FEED, MEDIA, GUID, UPSTREAM):
            self.assertNotIn(clear.encode(), input)
        response = '\n'.join(r[0] for r in self.pg.execute(input.decode()))
        return subprocess.CompletedProcess(args, 0, stdout=response.encode())

    def verify(self, *rows):
        return host.query_db('pods-db', list(rows), UPSTREAM, USER, run=self.run_sql)

    def test_scoped_read_only_worker_script(self):
        def fake(args, *, input, **options):
            self.assertNotIn(USER, args)
            script = input.replace(b'/state/state.sqlite', str(self.db_path).encode())
            return subprocess.run([sys.executable, '-I', '-B', '-', *args[-2:]], input=script, **options)
        before = self.db_path.read_bytes()
        self.assertEqual(host.required_from_container('worker', SCOPE, run=fake), [ROW])
        self.assertEqual(before, self.db_path.read_bytes())
        with self.assertRaises(ValueError):
            host.required(self.db_path, digest('wrong'), 20)
        with self.assertRaises(ValueError):
            host.required(self.db_path, SCOPE, 2)

    def test_matching_guid_distinct_podcasts_and_accounts(self):
        other = dict(ROW, podcast_id=5, episode_id=None, feed=digest(FEED + '2'))
        wrong_user = dict(ROW, user_id=3, podcast_id=6, episode_id=13)
        expected = {digest(ROW): PROOF, digest(other): dict(
            PROOF, episode_id=12, source=digest([FEED + '2', MEDIA + '2']))}
        self.assertEqual(self.verify(ROW, other, wrong_user), expected)

    def test_do_not_offer_local_downloads_as_streams(self):
        new = dict(ROW,episode_id=None)
        self.pg.execute('INSERT INTO public.DownloadedEpisodes VALUES(3,11)')
        self.assertIn(digest(new),self.verify(new))
        self.pg.execute('INSERT INTO public.DownloadedEpisodes VALUES(2,11)')
        self.assertEqual(self.verify(new),{})
        self.assertEqual(self.verify(ROW),{})
        self.pg.execute('DELETE FROM public.DownloadedEpisodes WHERE userid=2')
        self.assertIn(digest(ROW),self.verify(ROW))

    def test_missing_id_is_not_permission_to_ignore_pinned_ids(self):
        new = dict(ROW, episode_id=None)
        self.assertEqual(self.verify(new), {digest(new): PROOF})
        self.assertEqual(self.verify(ROW, new), {})
        self.assertEqual(self.verify(dict(ROW, episode_id=99)), {})
        self.assertEqual(self.verify(dict(ROW, podcast_id=5)), {})
        self.assertEqual(self.verify(dict(ROW, guid=digest('other'))), {})
        wrong_feed = dict(ROW, episode_id=14, guid=digest('four'), feed=digest('wrong'))
        self.assertEqual(self.verify(ROW, wrong_feed), {digest(ROW): PROOF})

    def test_duplicate_guid_url_or_subscription_cannot_pass_even_with_id(self):
        for url, guid in [(MEDIA, 'other'), (MEDIA + '3', GUID), ('', GUID), (MEDIA, None)]:
            self.pg.execute('INSERT INTO public.Episodes VALUES(99,4,?,?)', (url, guid))
            self.assertEqual(self.verify(ROW), {})
            self.pg.execute('DELETE FROM public.Episodes WHERE episodeid=99')
        self.pg.execute('INSERT INTO public.Podcasts VALUES(9,2,?)', (FEED,))
        self.assertEqual(self.verify(ROW), {})

    def test_invalid_or_inconsistent_rows_do_not_reach_database(self):
        for invalid in [dict(user_id=True), dict(user_id=1), dict(scope='bad'), dict(guid=''),
                        dict(podcast_id='7, 42'), dict(feed='x' * 64), dict(episode_id=0),
                        dict(episode_id=2**31), dict(schema=True), dict(extra='x')]:
            with self.assertRaises(ValueError):
                host.query_db('db', [dict(ROW, **invalid)], UPSTREAM, USER, run=self.fail)
        with self.assertRaises(ValueError):
            host.query_db('--option', [ROW], UPSTREAM, USER, run=self.fail)
        self.assertEqual(host.query_db('db', [], UPSTREAM, USER, run=self.fail), {})

    def test_partial_or_mismatched_results_rejected(self):
        valid = [digest(ROW), 11, PROOF['source']]
        for rows, code in [([valid], 1), ([valid, valid], 0), ([[digest(ROW), 3, PROOF['source']]], 0),
                           ([[digest('other'), 11, PROOF['source']]], 0)]:
            def result(args, **kw):
                return subprocess.CompletedProcess(args, code, stdout=b'\n'.join(json.dumps(r).encode() for r in rows))
            with self.assertRaises(ValueError):
                host.query_db('db', [ROW], UPSTREAM, USER, run=result)

    def test_atomic_export_omits_raw_data_and_clears_previous_result(self):
        with patch.object(host, 'required_from_container', return_value=[ROW]) as fetch, \
                patch.object(host, 'query_db', return_value=self.verify(ROW)), \
                patch.object(host.time, 'time', return_value=123):
            args = ('worker', 'db', UPSTREAM + '/', USER, self.output)
            self.assertEqual(host.refresh(*args), 1)
            self.assertEqual(json.loads(self.output.read_text()), {
                'schema': 1, 'scope': SCOPE, 'observed_at': 123, 'rows': {digest(ROW): PROOF}})
            self.assertEqual(self.output.stat().st_mode & 0o077, 0)
            fetch.side_effect = ValueError('failed')
            with self.assertRaises(ValueError):
                host.refresh(*args)
            self.assertEqual(json.loads(self.output.read_text())['rows'], {})
