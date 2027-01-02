"""Only fresh, matching evidence can close a service incident."""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

import booksources30 as books
import lidarr29
import livetv26 as tv
import services71
import test_booksources30
import test_dav26
import test_lidarr29
import test_livetv26 as sample
import test_services72
from lidarr29_engine import indexer


class ConfirmedRecovery(unittest.TestCase):
    def setUp(self):
        self.h = test_services72.Handovers()
        self.addCleanup(self.h.doCleanups)

    def verify_search(self, ops, backend, search, key):
        self.assertEqual(search("Erste"), 200)
        backend.side_effect = OSError()
        for _ in range(3):
            self.assertEqual(search("Zweite"), 503)
        self.assertIn(key, self.h.active(ops))
        before = backend.call_count
        self.assertEqual(search("Erste"), 200)
        self.assertEqual(backend.call_count, before)
        self.assertIn(key, self.h.active(ops))
        backend.side_effect = None
        self.assertEqual(search("Dritte"), 200)
        self.assertGreater(backend.call_count, before)
        self.assertNotIn(key, self.h.active(ops))

    def test_21_book_cache_is_not_a_probe(self):
        x = self.h.fixture(test_booksources30.BookSources)
        self.enterContext(patch.dict(os.environ, BA_BOOK30_LIVE="1"))
        x.save("prowlarr", "P"*32)
        cat = books.bookindex30.Catalog(x.backend, x.root/'catalog.sqlite')
        self.enterContext(patch.object(books, 'source', return_value=(x.backend, cat.lookup, 'binding')))
        self.enterContext(patch.object(books.bookindex30, 'releases', return_value=[]))

        def search(q):
            req = self.h.request(SimpleNamespace(ops=x.ops, gate=None),
                                 "/prowlarr/api?t=search&q="+q+"&cat=3030", "P"*32)
            books.Handler.serve_api(req)
            return req.send_response.call_args.args[0]

        self.verify_search(x.ops, x.backend.search, search, "book30.search.prowlarr")

    def test_21_music_cache_is_not_a_probe(self):
        x = self.h.fixture(test_lidarr29.Profile)
        x.config["interval"] = 300
        x.save()
        p = x.ops.get(lidarr29.PROFILE)
        lidarr29.compare(x.ops, p, lambda *_: dict(state="match", checks=[dict(passed=True)]*7))
        self.enterContext(patch.dict(os.environ, BA_LIDARR29_LIVE="1", BA_LIDARR29_APPROVAL=lidarr29.permit(x.ops)))
        with patch.object(lidarr29, 'Operations', return_value=x.ops), patch.object(lidarr29, 'binding'), \
                patch.object(lidarr29.threading.Thread, 'start'), patch.object(indexer, 'serve') as serve:
            lidarr29.worker('indexer', p['revision'], os.getpid())
        native = Mock(key="testonly", parts=urlsplit("http://example.test"))
        native.get.return_value = b'{"albums":{"items":[]}}'
        guard = Mock()
        guard.current.return_value = set()
        guard.blocked_titles.return_value = set()
        server = SimpleNamespace(search=indexer.Search(native, guard, 'DE'), access_key=b'testonly',
                                 shadow=False, observe72=serve.call_args.args[0]['observe72'])

        def search(q):
            req = self.h.request(server, '/api?t=music&artist=Example&album='+q, 'testonly')
            indexer.Handler.dispatch(req)
            return req.send_response.call_args.args[0]

        self.verify_search(x.ops, native.get, search, 'lidarr29.search')

    def test_22_equal_totals_do_not_resolve_conflicting_content(self):
        x = self.h.fixture(test_dav26.DAVCases)
        x.setup_pair(direction="both")
        x.dav.add("left", "one", "A")
        x.dav.add("right", "one", "B")
        self.assertEqual(x.preview()['counts'], {'conflict': 1})
        key = 'dav26.' + x.pair
        self.assertIn(key+'.drift', self.h.active(x.ops))
        x.call('count', id=x.pair)
        self.assertEqual(x.run_job()['counts'], {})
        self.assertIn(key+'.drift', self.h.active(x.ops))
        x.dav.add("left", "two", "C")
        x.call('count', id=x.pair)
        x.run_job()
        self.assertIn(key+'.count', self.h.active(x.ops))
        x.preview()
        self.assertNotIn(key+'.count', self.h.active(x.ops))
        self.assertIn(key+'.drift', self.h.active(x.ops))

    def test_23_playback_observes_same_resolution_as_manual_check(self):
        x = self.h.fixture(sample.Offline)
        x.post("apply", **x.form())
        slug = 'test-1'
        body = tv.select_master(sample.MASTER.replace('1920x1080', '1280x720'), sample.URL)
        with patch.object(tv, 'fetch_master', return_value=body):
            for _ in range(3):
                self.assertFalse(x.post('check', revision=1, slug=slug)['matches'])
        obs = services71.StreamChecks(x.ops, revision=1)
        for playlist, count in [(body, 1), (tv.select_master(sample.MASTER, sample.URL), 0)]:
            cache = tv.MasterCache({slug: sample.URL}, fetcher=lambda _: playlist, observe=obs)
            self.assertEqual(cache.get(slug), playlist)
            self.assertEqual(x.post("status")["streamFailures71"], count)
            self.assertEqual('livetv26.streams' in self.h.active(x.ops), bool(count))
