"""Contract checks against the MinusPod 2.105.1 /api/v1/feeds response."""
import hashlib
import json
import unittest
from unittest.mock import patch

import requests

from minuspod27 import MinusPodClient, MinusPodError, route_candidates
from podcast_sync import FeedRouteError, original_feed

BASE = 'https://rss.example.org/podcasts'
URL = BASE + '/news?key=private-value'
SOURCE = 'https://publisher.example.org/episodes.xml'
TOKEN = 'mp_' + 'a' * 43
ROW = {'slug': 'news', 'sourceUrl': SOURCE, 'feedUrl': URL, 'remoteFeedUrl': None,
       'title': 'News', 'feedType': 'subscribed', 'sourceGuidStatus': 'declared'}


def response(*rows):
    return {'feeds': list(rows), 'total': len(rows), 'totalPages': 1, 'page': 1, 'offset': 0}


class MinusPodTests(unittest.TestCase):
    def create_client(self):
        client = MinusPodClient('http://minuspod:8000/prefix/', TOKEN)
        self.addCleanup(client.close)
        return client

    def request(self, data, status=200):
        client = self.create_client()
        with patch.object(client.session, 'get') as get:
            resp = get.return_value.__enter__.return_value
            resp.status_code = status
            body = data if isinstance(data, bytes) else json.dumps(data).encode()
            resp.iter_content.return_value = [body[:6], body[6:]]
            result = client.feeds()
            self.assertFalse(client.session.trust_env)
            get.assert_called_once_with('http://minuspod:8000/prefix/api/v1/feeds',
                                        headers={'Authorization': 'Bearer ' + TOKEN, 'Accept': 'application/json'},
                                        timeout=(5, 20), verify=True, allow_redirects=False, stream=True)
            return result

    def test_inventory_and_real_coordinator_lookup(self):
        rows = self.request(response({**ROW, 'otherUnneededData': 'private'}))
        self.assertEqual(rows, [ROW])
        plan = route_candidates(rows, BASE + '/', 'library', {'id': URL, 'direct': SOURCE})
        self.assertEqual(plan, dict(routes=[dict(library_id='library', podcast_id='id',
                                               original_feed=SOURCE, proxy_sha256=hashlib.sha256(URL.encode()).hexdigest())],
                                    issues=[], unrelated=1))
        self.assertNotIn('private-value', str(plan))
        cfg = {'pinepods_enabled': True, 'abs_library_id': 'library', 'feed_routes': plan['routes']}
        self.assertEqual(original_feed(URL, 'id', cfg), SOURCE)
        with self.assertRaises(FeedRouteError):
            original_feed(URL + '2', 'id', cfg)

    def test_public_health_without_credentials_or_cookie(self):
        for token in (None, '', TOKEN):
            with MinusPodClient(BASE, token) as client, patch.object(client.session, 'get') as get:
                client.session.cookies.set('session', 'private')
                resp = get.return_value.__enter__.return_value
                resp.status_code = 200
                resp.iter_content.return_value = [b'{"status":"healthy"}']
                self.assertIs(client.health(), True)
                self.assertFalse(client.session.cookies)
                if not token:
                    with self.assertRaises(MinusPodError):
                        client.feeds()
                get.assert_called_once_with(BASE + '/api/v1/health', headers={'Accept': 'application/json'},
                                            timeout=(5, 20), verify=True, allow_redirects=False, stream=True)

    def test_degraded_health_is_never_an_inventory_success(self):
        with self.create_client() as client, patch.object(client.session, 'get') as get:
            resp = get.return_value.__enter__.return_value
            for resp.status_code, body in ((200, b'{"status":"degraded"}'), (200, b'null'),
                                           (503, b'{"status":"healthy"}')):
                resp.iter_content.return_value = [body]
                with self.assertRaises(MinusPodError):
                    client.health()

    def test_incomplete_ambiguous_and_invalid_responses(self):
        self.assertEqual(self.request(response()), [])
        for bad in (None, {}, [], b'<html>private-value</html>', response(ROW, ROW),
                    response({**ROW, 'slug': 'news/..'}), response({**ROW, 'sourceUrl': None}),
                    {**response(ROW), 'total': True}, {**response(ROW), 'totalPages': 2},
                    {**response(ROW), 'total': 4}, {**response(ROW), 'offset': 1}):
            with self.assertRaises(MinusPodError) as err:
                self.request(bad)
            self.assertNotIn('private-value', str(err.exception))
        with patch.object(MinusPodClient, 'MAX_BODY', 8), self.assertRaises(MinusPodError):
            self.request(response(ROW))

    def test_credential_and_base_validation(self):
        for url in ('http://public.example.org', 'https://user:pw@example.org',
                    'https://example.org/a/../b', 'https://example.org/a%2Fb',
                    'https://example.org/?key=private-value', 'https://example.org/#x'):
            with self.assertRaises(MinusPodError) as err:
                MinusPodClient(url, TOKEN)
            self.assertNotIn('private-value', str(err.exception))
        for value in (False, 'not-a-token', TOKEN + '\n', TOKEN[:-1]):
            with self.assertRaises(MinusPodError):
                MinusPodClient(BASE, value)

    def test_no_sensitive_error_body_or_redirect_token(self):
        for code in (301, 302, 307, 401, 403, 429, 500):
            with self.assertRaises(MinusPodError) as err:
                self.request({'error': URL + TOKEN}, code)
            self.assertEqual(err.exception.status, code)
            self.assertNotIn(TOKEN, str(err.exception))
            self.assertNotIn('private-value', str(err.exception))
        with self.create_client() as client:
            with patch.object(client.session, 'get', side_effect=requests.ConnectionError(URL + TOKEN)):
                with self.assertRaises(MinusPodError) as err:
                    client.feeds()
                self.assertNotIn(TOKEN, str(err.exception))
        with self.assertRaises(MinusPodError):
            client.feeds()

    def test_exact_key_host_prefix_and_path(self):
        changed = {'key': URL + 'X', 'unsafe': URL + '&key=y', 'missing': URL.partition('?')[0],
                   'other': URL.replace('rss.', 'mirror.'), 'prefix': URL.replace('/podcasts', '/podcasts2'),
                   'slug': URL.replace('news', 'News'), 'escape': URL.replace('news', '%6eews')}
        plan = route_candidates([ROW], BASE, 'library', changed)
        self.assertFalse(plan['routes'])
        self.assertEqual(plan['unrelated'], 2)
        self.assertEqual({i['podcast_id'] for i in plan['issues']}, {'key', 'unsafe', 'missing', 'slug', 'escape'})
        self.assertNotIn('private-value', str(plan))

    def test_unrelated_local_recents_private_and_malformed_sources(self):
        rows = [{**ROW, 'sourceUrl': s} for s in ('local://news', 'https://example.org/?key=private-value',
                                                'https://user:pw@example.org', URL.partition('?')[0])]
        rows += [{**ROW, 'feedType': kind} for kind in ('local', 'recents', 'youtube')]
        rows += [{**ROW, 'sourceGuidStatus': 'private'}, {**ROW, 'slug': 'other'}]
        for row in rows:
            plan = route_candidates(self.request(response(row)), BASE, 'library', {'id': URL})
            self.assertEqual(plan['routes'], [])
            self.assertEqual(len(plan['issues']), 1)
            self.assertNotIn('private-value', str(plan))

    def test_duplicates_cannot_be_chosen_by_order(self):
        other = {**ROW, 'slug': 'other', 'feedUrl': URL.replace('news', 'other')}
        for feeds, args in (([ROW], {'one': URL, 'two': URL}),
                            ([ROW, other], {'one': URL}),
                            ([ROW, other], {'one': URL, 'two': other['feedUrl']})):
            plan = route_candidates(feeds, BASE, 'library', args)
            self.assertEqual(plan['routes'], [])
            self.assertEqual(len(plan['issues']), len(args))

    def test_unsigned_and_remote_require_explicit_base_and_exact_address(self):
        relay = 'https://relay.example.org'
        remote = relay + '/0123456789abcdef?key=private-value'
        public = URL.partition('?')[0]
        feeds = [{**ROW, 'feedUrl': public, 'remoteFeedUrl': remote}]
        self.assertEqual(len(route_candidates(feeds, BASE, 'library', {'id': public})['routes']), 1)
        self.assertFalse(route_candidates(feeds, BASE, 'library', {'id': remote})['routes'])
        self.assertEqual(len(route_candidates(feeds, relay, 'library', {'id': remote})['routes']), 1)
