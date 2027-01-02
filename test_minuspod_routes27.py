"""Private connections to confirmed GUI suggestions through three real API clients."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cryptography.fernet import Fernet
import requests

from admin_store import AdminStore
from minuspod27 import MinusPodError
from minuspod_routes27 import inspect_routes
import podcast27
from podcast_sync import original_feed


BASE = 'https://proxy.example.net'
URL = BASE + '/news?key=private-value'
SOURCE = 'https://publisher.example.org/episodes.xml'
PROFILE = {'url': 'http://minus:8000', 'proxy_base': BASE, 'secret': 'mp_' + 't' * 43}


def pin(key='show', proxy=URL, source=SOURCE):
    return {'library_id': 'lib', 'podcast_id': key, 'proxy_sha256': hashlib.sha256(proxy.encode()).hexdigest(),
            'original_feed': source}


def item(key='show', url=URL, title='ABS News'):
    return {'id': key, 'libraryId': 'lib', 'mediaType': 'podcast',
            'media': {'metadata': {'feedUrl': url, 'title': title}}}


class MinusPodRouteTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        key = self.root / 'secret.key'
        key.write_bytes(Fernet.generate_key())
        self.store = AdminStore(self.root, key)
        self.state = {'effective_config': {'abs_url': 'http://abs', 'abs_version': '2.37.1',
                    'pinepods': {'url': 'http://pine', 'username': 'reader', 'enabled': True, 'server_version': '0.9.2'},
                    'podcasts': {'abs_library_id': 'lib', 'enabled': True, 'pinepods_enabled': True,
                                 'feed_routes': [pin()]}},
                    'effective_credentials': {'abs_token': 'abs-secret', 'pinepods_api_key': 'native-secret',
                                              'pinepods_password': 'password'}}
        self.host = {'expected_abs_username': 'reader', 'expected_abs_user_id': 'person'}
        self.gui = []
        self.rows = [item()]
        self.feeds = [{'slug': 'news', 'title': 'Not the display title', 'sourceUrl': SOURCE, 'feedUrl': URL}]
        self.pods = [{'podcastid': 42, 'feedurl': SOURCE}]
        self.user = {'username': 'reader', 'id': 'person'}
        self.pine_user = {'UserID': 5, 'Username': 'reader'}
        self.calls = []
        cfg = self.state['effective_config']
        self.scope = podcast27.scope_key(dict(cfg, podcasts=dict(cfg['podcasts'], **self.host)))
        for p in (patch.dict(os.environ, {'BA22_CONFIG': str(self.root)}),
                  patch.object(requests.Session, 'request', self.request)):
            p.start()
            self.addCleanup(p.stop)

    def request(self, method, url, **kwargs):
        self.assertEqual(method.upper(), 'GET')
        self.assertFalse(kwargs['allow_redirects'])
        self.calls.append(url)
        endpoints = {
            'http://minus:8000/api/v1/feeds': dict(feeds=self.feeds, total=len(self.feeds),
                                                   totalPages=1, page=1, offset=0),
            'http://abs/status': dict(app='audiobookshelf', serverVersion='2.37.1'),
            'http://abs/api/me': self.user,
            'http://abs/api/libraries': {'libraries': [{'id': 'lib', 'mediaType': 'podcast'}]},
            'http://abs/api/libraries/lib/items': dict(total=len(self.rows), results=self.rows),
            'http://abs/api/items/show': item(),
            'http://pine/api/data/get_user': dict(status='success', retrieved_id=5),
            'http://pine/api/data/user_details_id/5': self.pine_user,
            'http://pine/api/data/gpodder/status': dict(gpodder_enabled=True, sync_type='both',
                                                      external_enabled=True, external_url='https://cloud.example.net'),
            'http://pine/api/sync/target': {'target': dict(kind='nextcloud', enabled=True,
                                                        username='backup', url='https://cloud.example.net')},
            'http://pine/api/data/return_pods/5': dict(pods=self.pods),
        }
        self.assertIn(url, endpoints)
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps(endpoints[url]).encode()
        response._content_consumed = True
        return response

    def inspect(self):
        (self.root / 'config.json').write_text(json.dumps({'podcasts': self.host}))
        if self.gui:
            podcast27._put(self.store, podcast27.ROUTES, {self.scope: self.gui})
        encrypted = self.store.encode(self.state)
        path = self.store.control / 'connections.enc'
        path.write_bytes(encrypted)
        result = inspect_routes(self.store, PROFILE)
        self.assertEqual(path.read_bytes(), encrypted)
        self.assertNotIn('private-value', str(result))
        self.assertNotIn(PROFILE['secret'], str(result))
        return result

    def test_exact_fresh_subscription_uses_one_inventory_and_ignores_stale_snapshot(self):
        view = self.inspect()
        self.assertEqual(view['stats'], dict(feeds=1, matched=1, approved=0, conflicts=0))
        self.assertEqual(view['routes'], {'show': pin()})
        self.assertEqual(view['candidates'], [dict(id='show', title='ABS News', host='publisher.example.org')])
        self.assertEqual(view['scope'], self.scope)
        self.assertNotIn('http://abs/api/items/show', self.calls)
        self.assertEqual(self.calls.count('http://pine/api/data/return_pods/5'), 1)
        cfg = {'abs_library_id': 'lib', 'feed_routes': list(view['routes'].values()), 'pinepods_enabled': True}
        self.assertEqual(original_feed(URL, 'show', cfg), SOURCE)

    def test_missing_inventory_details_use_authoritative_item(self):
        self.rows = [{'id': 'show'}]
        self.assertEqual(self.inspect()['routes'], {'show': pin()})
        self.assertEqual(self.calls.count('http://abs/api/items/show'), 1)

    def test_manual_pin_and_gui_preserved_but_not_confirmed_if_subscription_missing(self):
        self.host['feed_routes'] = [pin(source='https://other.example.net/reviewed')]
        self.gui.append(pin())
        self.rows.append(item('other', BASE + '/another?key=private-value'))
        self.gui.append(pin('other', BASE + '/another?key=private-value', 'https://another.example.net/old'))
        self.pods = []
        view = self.inspect()
        self.assertEqual(view['stats'], dict(feeds=1, matched=0, approved=0, conflicts=2))
        self.assertEqual(podcast27._get(self.store, podcast27.ROUTES)[self.scope], self.gui)
        self.assertFalse(view['routes'])
        self.assertFalse(view['candidates'])

    def test_host_rebuild_supersedes_stale_gui_ids_addresses_and_targets(self):
        from types import SimpleNamespace
        from admin_runtime import Administration
        host = pin()
        other = pin('other', BASE + '/other', 'https://other.example.net/rss')
        self.host['feed_routes'] = [host]
        self.gui = [pin('former', URL, 'https://earlier.example.net/rss'),
                    pin('other-previous', BASE + '/previous', SOURCE), other]
        self.assertEqual(self.inspect()['stats']['approved'], 1)
        admin = SimpleNamespace(base_config={'podcasts': self.host}, store=self.store)
        with patch.dict(os.environ, {'BA22_ROOT': str(self.root)}):
            cfg = Administration.podcast_effective(admin, self.state['effective_config'])
        self.assertEqual(cfg['podcasts']['feed_routes'], [host, other])
        self.assertEqual(podcast27.approved(self.store, cfg), self.gui)

    def test_control_approval_refreshes_inventory_and_stores_only_exact_pin(self):
        self.inspect()
        provider = dict(provider='minuspod')
        podcast27.handle('save', dict(provider, **PROFILE, interval=900), self.store)
        first = podcast27.handle('preview', provider, self.store)['minuspod']['preview']
        self.assertNotIn(URL, str(first))
        self.assertNotIn(SOURCE, str(first))
        self.pods = []
        with self.assertRaises(podcast27.Notice):
            podcast27.handle('approve', dict(provider, token=first['token'], ids=['show'], confirm=True), self.store)
        self.assertEqual(podcast27._get(self.store, podcast27.ROUTES), {})
        self.pods = [dict(podcastid=42, feedurl=SOURCE)]
        fresh = podcast27.handle('preview', provider, self.store)['minuspod']['preview']
        result = podcast27.handle('approve', dict(provider, token=fresh['token'], ids=['show'], confirm=True), self.store)
        self.assertEqual(result['minuspod']['stats']['approved'], 1)
        self.assertEqual(podcast27._get(self.store, podcast27.ROUTES), {self.scope: [pin()]})
        self.assertFalse(self.inspect()['routes'])

    def test_multiple_or_absent_subscription_never_a_candidate(self):
        for pods in ([], self.pods + [dict(podcastid=43, feedurl=SOURCE)]):
            self.pods = pods
            view = self.inspect()
            self.assertEqual(view['stats']['conflicts'], 1)
            self.assertFalse(view['routes'])

    def test_stale_signature_and_reserved_target_do_not_reassign(self):
        for reserved in (pin(proxy=URL + 'different'), pin(key='unavailable'), pin('previous', URL + 'old')):
            self.host['feed_routes'] = [reserved]
            view = self.inspect()
            self.assertEqual(view['stats']['conflicts'], 1)
            self.assertFalse(view['routes'])
        self.host['feed_routes'] = []
        self.rows.append(item('direct', SOURCE))
        self.assertEqual(self.inspect()['stats']['conflicts'], 1)

    def test_changed_personal_user_and_cross_library_denied(self):
        self.pine_user['Username'] = 'another'
        with self.assertRaises(MinusPodError):
            self.inspect()
        self.pine_user['Username'] = 'reader'
        self.user['id'] = 'someone'
        with self.assertRaises(MinusPodError):
            self.inspect()
        self.user['id'] = 'person'
        self.rows[0]['libraryId'] = 'elsewhere'
        with self.assertRaises(MinusPodError):
            self.inspect()

    def test_excludes_titles_containing_secrets(self):
        self.rows = [item(title=PROFILE['secret'] + URL)]
        self.assertEqual(self.inspect()['candidates'][0]['title'], 'Podcast')
        self.rows = [item(url=URL + 'changed', title='Mistake ' + URL)]
        self.assertEqual(self.inspect()['conflicts'][0]['title'], 'Podcast')
