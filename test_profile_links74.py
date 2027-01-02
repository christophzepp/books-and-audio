"""Cross-module runtime tests with synthetic, isolated profiles and no network traffic."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cryptography.fernet import Fernet

import arr23
import care24
import care24_seeker
import catalog57
import catalog_links57
from connection_manager import ConnectionManager
import music22
import music_care
import music_clients
import music_discovery
import music_lidarr
from operations22 import Operations
import profile_links74 as links
import runtime22
import series22


TOKEN = 'synthetic-key-74'
URL = 'http://host:8787'
USER = 'example-private-account'


class Profiles(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.key = Fernet.generate_key()
        (self.home / 'key').write_bytes(self.key)
        self.enterContext(patch.dict(os.environ, dict(
            ADMIN_STATE_DIR=str(self.home), ADMIN_KEY_FILE=str(self.home / 'key'),
            SERIES_READARR_ORIGIN='', SERIES_CHAPTARR_ORIGIN='', LISTENARR_ORIGIN='',
            SERIES_BOOKSHELF_ORIGIN='', SERIES_ABS_ORIGIN='')))
        self.ops = Operations(self.home / 'runtime', self.key)
        self.ctx = dict(runtime22.context(self.ops), media_allowed=lambda: True)
        self.node = self.enterContext(patch.object(arr23, '_run', return_value={}))
        self.dns = self.enterContext(patch('socket.getaddrinfo',
                                          return_value=[(2, 1, 6, '', ('10.0.0.1', 8787))]))
        self.net = self.enterContext(patch('requests.Session.request', side_effect=AssertionError))

    def tearDown(self):
        self.net.assert_not_called()

    def tool(self, kind, token=TOKEN, **args):
        rev = self.ops.get(arr23.CONFIG, arr23.DEFAULT)['revision']
        arr23.handle('save', dict(revision=rev, kind=kind, url=URL, credential=token, **args), self.ctx)

    def state(self):
        data = links.public(self.ops)
        for hidden in (TOKEN, USER, 'ref74:', 'api_key', 'password', 'secret'):
            self.assertNotIn(hidden, json.dumps(data))
        return data

    def request(self, area, target, **fields):
        data = self.state()
        source = next(s for s in data['sources'] if s['id'].startswith(area + '-'))
        self.assertIn(target, [t['id'] for t in source['targets']])
        return dict(source=source['id'], revision=data['revision'], target=target, fields=fields,
                    confirm=True)

    def link(self, area, target, **fields):
        data = links.handle('link', self.request(area, target, **fields), self.ops)
        self.assertTrue(all(x['valid'] for x in data['links']))
        return data

    def unlink(self, area):
        data = self.state()
        entry = next(s for s in data['links'] if s['id'].startswith(area + '-'))
        return links.handle('unlink', dict(id=entry['id'], revision=data['revision'], confirm=True), self.ops)

    def test_inventory_read_only_no_dns_or_network_no_hidden_url(self):
        self.tool('sonarr', name='main')
        self.dns.reset_mock()
        files = set(self.ops.root.iterdir())
        data = self.state()
        self.assertEqual(len(data['sources']), 1)
        self.assertEqual(files, set(self.ops.root.iterdir()))
        self.dns.assert_not_called()
        raw = self.ops.get(arr23.CONFIG)
        raw['services']['sonarr'][0]['url'] = URL + '/sensitive-path'
        self.ops.put(arr23.CONFIG, raw)
        self.assertNotIn('sensitive-path', str(self.state()))
        raw['services']['sonarr'][0]['url'] = URL + '?token=' + TOKEN
        self.ops.put(arr23.CONFIG, raw)
        self.assertEqual(self.state()['sources'], [])

    def test_three_separate_grants_live_adapters_and_stale_credential(self):
        self.tool('sonarr', name='main')
        self.link('tool', 'queue', name='Test', category='tv')
        self.link('tool', 'care')
        self.link('tool', 'discovery')
        self.dns.assert_not_called()
        with music22.database(self.ctx) as db:
            cfg = next(iter(db.get(care24.PROFILES).values()))
            self.assertTrue(cfg['dry'])
            self.assertFalse(cfg['enabled'])
            disc = db.get('discovery')['sonarr']
        for target in (cfg, disc):
            marker = target['secret']
            self.assertTrue(links.linked(marker))
            self.assertNotIn(TOKEN, str(self.ctx['unseal'](marker[len(links.PREFIX):])))
        with patch.object(care24_seeker, 'request', return_value={}) as get:
            cached = care24_seeker.Api(cfg, self.ctx)
            cached.call('queue')
            self.assertEqual(get.call_args.args[2]['X-Api-Key'], TOKEN)
            self.assertEqual(get.call_args.args[0], URL + '/api/v3/queue')
        with patch.object(music_discovery, 'request', return_value=[]) as get:
            list(music_discovery.feed('sonarr', disc, self.ctx, 'demo', 2))
            self.assertIn(TOKEN, get.call_args.args[2].values())
        self.assertEqual(music_care._profile(self.ctx, 'sonarr')[0]['key'], TOKEN)
        self.assertNotIn(TOKEN, str(music_care.public(self.ctx)))
        self.assertNotIn('ref74:', str(music_care.public(self.ctx)))
        self.assertNotIn('sonarr', arr23._sources(self.ctx))
        self.unlink('queue')
        with self.assertRaises(ValueError):
            cached.call('queue')
        with self.assertRaises(ValueError):
            care24_seeker.Api(cfg, self.ctx)
        self.assertEqual(len(self.state()['links']), 2)
        self.tool('sonarr', token='changed', name='main')
        self.assertFalse(any(row['valid'] for row in self.state()['links']))
        with self.assertRaises(ValueError):
            music_care._profile(self.ctx, 'sonarr')
        with self.assertRaises(ValueError):
            list(music_discovery.feed('sonarr', disc, self.ctx, 'demo', 2))
        self.unlink('care')
        self.assertEqual(self.unlink('discovery')['links'], [])

    def test_stale_replay_wrong_kind_overwrite_and_untrusted_fields(self):
        self.tool('lidarr')
        req = self.request('tool', 'music')
        for change in (dict(confirm=False), dict(target='catalog'), dict(fields={'url':'http://other'}),
                       dict(fields={'key':'other'}), dict(url='http://elsewhere'), dict(revision='fake')):
            with self.assertRaises(ValueError):
                links.handle('link', dict(req, **change), self.ops)
        music_care.configure(self.ctx, dict(service='lidarr', url=URL, key='independent'))
        with self.assertRaises(ValueError):
            links.handle('link', req, self.ops)
        req = self.request('tool', 'music')
        with self.assertRaises(ValueError):
            links.handle('link', dict(req, target='care'), self.ops)
        self.assertEqual(music_care._profile(self.ctx, 'lidarr')[0]['key'], 'independent')

    def test_music_no_activation_and_reject_redirect_or_public_http(self):
        self.tool('lidarr')
        self.link('tool', 'music')
        with music22.database(self.ctx) as db:
            cfg = db.config
            self.assertFalse(cfg['enabled'])
            self.assertFalse(db.get('auto'))
        with patch.object(music_lidarr, 'request', return_value={}) as get:
            music_lidarr.Lidarr(cfg, self.ctx).get('album')
            self.assertEqual(get.call_args.args[2]['X-Api-Key'], TOKEN)
            with self.assertRaises(ValueError):
                music_lidarr.Lidarr(dict(cfg, url='http://other'), self.ctx).get('album')
            self.dns.return_value = [(2, 1, 6, '', ('8.8.8.8', 8787))]
            with self.assertRaises(ValueError):
                music_lidarr.Lidarr(cfg, self.ctx).get('album')
            self.assertEqual(get.call_count, 1)
        self.unlink('music')
        with music22.database(self.ctx) as db:
            self.assertNotIn('secret', db.config)

    def test_download_password_and_user_bound_no_overwrite(self):
        self.tool('qbittorrent', username=USER)
        self.link('tool', 'client', name='Download', category='tv')
        with music22.database(self.ctx) as db:
            client = db.get('clients')['Download']
            self.assertNotIn(TOKEN, str(client))
            session = music_clients.Session(client, self.ctx)
            self.addCleanup(session.http.close)
            self.assertEqual((session.user, session.key), (USER, TOKEN))
            for change in (dict(user='other'), dict(kind='transmission'), dict(url='http://other')):
                with self.assertRaises(ValueError):
                    music_clients.Session(dict(client, **change), self.ctx)
        with self.assertRaises(ValueError):
            self.link('tool', 'client', name='Download', category='changed')
        self.unlink('client')
        with self.assertRaises(ValueError):
            session.fetch('/api/v2/torrents/info')

    def test_download_to_tool_read_only_username_password_and_revocation(self):
        with music22.database(self.ctx) as db:
            music_clients.configure(db, self.ctx, dict(kind='nzbget', name='A', url=URL,
                                                       user=USER, key=TOKEN, category='music'))
        self.link('client', 'tool')
        cfg = self.ops.get(arr23.CONFIG)
        self.assertNotIn(TOKEN, str(cfg))
        self.assertNotIn(USER, str(cfg))
        resolved = arr23._resolve(self.ctx, cfg)['services']['nzbget']
        self.assertEqual((resolved['password'], resolved['username']), (TOKEN, USER))
        self.assertFalse(any(resolved['permissions'].values()))
        with music22.database(self.ctx) as db:
            music_clients.configure(db, self.ctx, dict(name='A', remove=True))
        self.assertFalse(self.state()['links'][0]['valid'])
        with self.assertRaises(ValueError):
            arr23._resolve(self.ctx, cfg)
        self.unlink('tool')

    def test_existing_native_arr_link_is_adopted(self):
        music_care.configure(self.ctx, dict(service='radarr', url=URL, key=TOKEN))
        choice = arr23._sources(self.ctx)['radarr']
        arr23.handle('connect', dict(source='radarr', revision=0, signature=choice['signature']), self.ctx)
        self.assertTrue(self.state()['links'][0]['valid'])
        self.unlink('tool')
        self.assertEqual(music_care._profile(self.ctx, 'radarr')[0]['key'], TOKEN)

    def test_direct_and_client_sabnzbd_separate_and_revocable(self):
        self.tool('sabnzbd')
        self.link('tool', 'sab')
        self.link('tool', 'client', name='SAB', category='music')
        with music22.database(self.ctx) as db:
            cfg = db.config
            client = db.get('clients')['SAB']
            self.assertNotEqual(cfg['sab_secret'], client['secret'])
            self.assertEqual(self.ctx['unseal'](cfg['sab_secret']), TOKEN)
        self.unlink('sab')
        self.assertEqual(self.ctx['unseal'](client['secret']), TOKEN)
        self.unlink('client')

    def test_catalogue_reference_no_writes_or_fallback(self):
        music_care.configure(self.ctx, dict(service='readarr', url=URL, key=TOKEN))
        self.link('care', 'catalog')
        with series22.database(self.ctx) as db:
            saved = series22.get(db, catalog57.CUSTOM)
            self.assertNotIn(TOKEN, str(self.ctx['unseal'](saved['readarr'])))
            self.assertEqual(catalog_links57.discover(self.ctx, db)['readarr'].key, TOKEN)
            self.assertFalse(catalog57.selected(series22.get(db, catalog57.STATE).get('config', catalog57.DEFAULTS)))
        music_care.configure(self.ctx, dict(service='readarr', revision=music_care.profile_scopes(self.ctx)['readarr'],
                                            remove=True))
        with series22.database(self.ctx) as db:
            self.assertIsNone(catalog_links57.discover(self.ctx, db)['readarr'])
        self.unlink('catalog')

    def test_native_catalogue_to_queue_rotation_and_duplicate_guard(self):
        key = self.home / 'readarr'
        key.write_text(TOKEN)
        with patch.dict(os.environ, SERIES_READARR_ORIGIN=URL, SERIES_READARR_KEY_FILE=str(key)):
            self.link('catalog', 'queue', name='Books', category='audio')
            with music22.database(self.ctx) as db:
                cfg = next(iter(db.get(care24.PROFILES).values()))
            self.assertEqual(care24_seeker.Api(cfg, self.ctx).key, TOKEN)
            key.write_text('replacement')
            with self.assertRaises(ValueError):
                care24_seeker.Api(cfg, self.ctx)

    def test_scope_and_tag_protections(self):
        music_care.configure(self.ctx, dict(service='lidarr', url=URL, key=TOKEN, tags=['4']))
        self.assertFalse(self.state()['sources'])
        music_care.configure(self.ctx, dict(service='plex', url=URL, key=TOKEN, scope='7'))
        req = self.request('care', 'discovery')
        with self.assertRaises(ValueError):
            links.handle('link', dict(req, fields={'scope':'99'}), self.ops)
        self.link('care', 'discovery')
        with music22.database(self.ctx) as db:
            cfg = db.get('discovery')['plex']
        self.assertEqual(cfg['scope'], '7')
        with self.assertRaises(ValueError):
            list(music_discovery.feed('plex', dict(cfg, scope='8'), self.ctx, 'x', 5))

    def test_environment_bound_tool_rotation(self):
        with patch.dict(os.environ, BA_MEDIA_SAMPLE=TOKEN):
            self.tool('bazarr', token='', source24='env:SAMPLE')
            self.link('tool', 'care')
            self.assertEqual(music_care._profile(self.ctx, 'bazarr')[0]['key'], TOKEN)
            os.environ['BA_MEDIA_SAMPLE'] = 'changed'
            self.assertFalse(self.state()['links'][0]['valid'])
            with self.assertRaises(ValueError):
                music_care._profile(self.ctx, 'bazarr')

    def test_soularr_download_profile_exposes_only_its_slskd_api(self):
        with music22.database(self.ctx) as db:
            music_clients.configure(db, self.ctx, dict(name='A', kind='soularr', url=URL, key=TOKEN))
        self.assertEqual(self.state()['sources'][0]['kind'], 'slskd')
        self.link('client', 'discovery')
        with music22.database(self.ctx) as db:
            profile = db.get('discovery')['slskd']
        with patch.object(music_discovery, 'request', return_value=[]) as get:
            list(music_discovery.feed('slskd', profile, self.ctx, '', 3))
        self.assertEqual(get.call_args.args[0], URL + '/api/v0/transfers/downloads')
        self.assertEqual(get.call_args.args[2]['X-API-Key'], TOKEN)

    def test_disk_tamper_cannot_redirect_reference(self):
        self.tool('lidarr')
        self.link('tool', 'music')
        with music22.database(self.ctx) as db:
            marker = db.config['secret']
            db.put('config', dict(db.config, url='http://elsewhere'))
        self.assertFalse(self.state()['links'][0]['valid'])
        with self.assertRaises(ValueError):
            self.ctx['unseal'](marker)

    def test_ledger_invalid_after_service_address_change_or_credentials_removed(self):
        self.tool('sonarr')
        self.link('tool', 'care')
        self.link('tool', 'discovery')
        arr23.handle('save', dict(revision=1, kind='sonarr', url='http://another-host', credential=TOKEN),
                     self.ctx)
        self.assertFalse(any(row['valid'] for row in self.state()['links']))
        with self.assertRaises(ValueError):
            music_care._profile(self.ctx, 'sonarr')
        arr23.handle('remove', dict(revision=2, id='sonarr'), self.ctx)
        self.assertFalse(any(row['valid'] for row in self.state()['links']))

    def test_central_jellyfin_user_preserved_and_disable_blocks(self):
        account = 'a' * 32
        config = dict(jellyfin=dict(url=URL, user_id=account, username=USER, enabled=True,
                                    version='10.11.0', audio_library_id='audio'))
        manager = ConnectionManager(self.home, config, dict(jellyfin_token=TOKEN), self.key)
        manager.seed()
        self.link('core', 'care')
        profile, _ = music_care._profile(self.ctx, 'jellyfin')
        self.assertEqual((profile['scope'], profile['key']), (account, TOKEN))
        manager.mutate('deactivate', dict(id='jellyfin-default', expected_revision=manager.public()['revision']),
                       lambda *args: dict(ok=True), lambda *args: True)
        with self.assertRaises(ValueError):
            music_care._profile(self.ctx, 'jellyfin')

    def test_recreating_the_same_source_does_not_restore_grants(self):
        self.tool('lidarr')
        self.link('tool', 'music')
        self.tool('sonarr')
        self.assertTrue(self.state()['links'][0]['valid'])
        arr23.handle('remove', dict(id='lidarr', revision=2), self.ctx)
        self.tool('lidarr')
        self.assertFalse(self.state()['links'][0]['valid'])
        self.unlink('music')
        self.link('tool', 'music')

    def test_hub_roundtrip_category_and_target_revocation(self):
        import connection_hub74
        self.tool('transmission', token='demo password', username=USER)
        view = connection_hub74.handle('profiles', {}, None, self.ops)
        req = dict(revision=view['revision'], source=view['sources'][0]['id'], target='client',
                   fields=dict(name='T1', category='music'), confirm=True)
        result = connection_hub74.handle('link', req, None, self.ops)
        self.assertNotIn('demo password', str(result))
        with music22.database(self.ctx) as db:
            profile = db.get('clients')['T1']
            with self.assertRaises(ValueError):
                music_clients.configure(db, self.ctx, dict(name='T1', url=URL, kind='transmission',
                                                           category='other', user=USER))
            self.assertEqual(self.ctx['unseal'](profile['secret']), 'demo password')
        connection_hub74.handle('unlink', dict(id=result['links'][0]['id'], revision=result['revision'],
                                                confirm=True), None, self.ops)
        with self.assertRaises(ValueError):
            self.ctx['unseal'](profile['secret'])

    def test_active_catalogue_cannot_be_unlinked(self):
        music_care.configure(self.ctx, dict(service='readarr', url=URL, key=TOKEN))
        self.link('care', 'catalog')
        with series22.database(self.ctx) as db:
            state = series22.get(db, catalog57.STATE)
            state['config'] = dict(catalog57.DEFAULTS, leader='readarr')
            catalog57._save(db, state)
        self.assertFalse(self.state()['links'][0]['removable'])
        with self.assertRaises(ValueError):
            self.unlink('catalog')
        with series22.database(self.ctx) as db:
            self.assertEqual(catalog_links57.discover(self.ctx, db)['readarr'].key, TOKEN)
