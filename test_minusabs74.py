"""Reverse-proxy free, in-memory MinusPod 2.107.3 / ABS 3.0.1 contract tests."""
import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cryptography.fernet import Fernet
import requests

import minusabs74 as native
from admin_store import AdminStore
import operations22
import podcast27 as pod
import test_admin_web as web

TOKEN = 'mp_' + 'X' * 43
PRIVATE = 'subscriber-private'
ADMIN = 'admin-private'
PERSONAL = 'personal-private'
BASE = 'http://minuspod:8000/prefix'
FEED = 'https://rss.example.org/show?key=' + PRIVATE
URL = 'https://rss.example.org/episodes/show/episode-v3.mp3?key=' + PRIVATE
ACCESS = dict(kind='access', url=BASE, secret=TOKEN)
MP = BASE + '/api/v1'
ABS = 'http://abs:80'
SOURCE = 'https://original.example.org/news'


class NativeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        key = self.root / 'key'
        key.write_bytes(Fernet.generate_key())
        self.store = AdminStore(self.root, key)
        self.cfg = dict(enabled=True, serverUrl='http://abs:80', libraryId='library', folderId='folder',
                        syncSubscribed=True, syncYoutube=False, syncLocal=False, address='local',
                        updateMaxEpisodes=False, enforceEpisodeLimit=False, removeOnDelete=False,
                        maxEpisodesToKeep=10, apiKeyConfigured=True, feedAuthEnabled=True,
                        status=dict(state='idle', counts=dict(episodes=23, podcasts=8),
                                    enabledAt='2026-10-15T12:05:00Z', lastError=None))
        self.private = dict(effective_config=dict(abs_url=ABS, abs_version='3.0.1',
                            podcasts=dict(abs_library_id='library')), effective_credentials={'abs_token': PERSONAL})
        self.host = dict(expected_abs_username='reader', expected_abs_user_id='user')
        self.save_config()
        self.probe = dict(ok=True, reachable=True, detail='never display ' + PRIVATE)
        self.feed = dict(slug='show', feedType='subscribed', feedUrl=FEED, remoteFeedUrl=None, sourceUrl=SOURCE,
                         title='Beispiel', audiobookshelfSyncExcluded=False)
        self.feeds = [self.feed]
        self.media = dict(metadata=dict(feedUrl=FEED), autoDownloadEpisodes=True, maxEpisodesToKeep=0,
                          episodes=[dict(enclosure=dict(url=URL), audioFile=dict(metadata=dict(size=123)))])
        self.item = dict(id='item', libraryId='library', mediaType='podcast', media=self.media,
                         episodeDownloadsQueued=[], episodesDownloading=[])
        self.items = [self.item]
        self.ready = [dict(episodeId='episode'), dict(episodeId='other')]
        self.response = dict(ran=True, ok=True, detail='ok', created=0, pushed=1, updated=2, removed=0, trimmed=0)
        self.requests = []
        self.writes = []
        self.fail = None
        self.http = {}
        self.folders = [dict(id='folder', path='/path/not-for-the-browser')]
        self.user = dict(id='user', username='reader', permissions={'update':True}, isActive=True)
        for mock in (patch.dict(os.environ, {'BA22_CONFIG': str(self.root)}),
                     patch.object(requests.Session, 'request', autospec=True, side_effect=self.request)):
            mock.start()
            self.addCleanup(mock.stop)
        pod._put(self.store, 'podcast27.minuspod', dict(url=BASE, enabled=True, secret=TOKEN))

    def save_config(self):
        (self.store.control / 'connections.enc').write_bytes(self.store.encode(self.private))
        (self.root / 'config.json').write_text(json.dumps(dict(podcasts=self.host)))

    def request(self, session, method, url, **kw):
        self.assertFalse(kw['allow_redirects'])
        self.assertTrue(kw['verify'])
        self.assertFalse(session.trust_env)
        self.requests.append((method, url, kw.get('json')))
        self.assertTrue(url.startswith((MP, ABS)))
        header = kw.get('headers', session.headers)['Authorization']
        self.assertEqual(header, 'Bearer ' + (TOKEN if url.startswith(MP) else PERSONAL))
        entry = (method, url, kw.get('json'))
        if method != 'GET' and url != MP + native.API + '/test':
            self.writes.append(entry)
            if self.fail == url:
                raise requests.Timeout('private ' + PRIVATE)
        path = MP + native.API
        if url == path and method == 'PUT':
            payload = dict(kw['json'])
            if 'apiKey' in payload:
                self.cfg['apiKeyConfigured'] = bool(payload.pop('apiKey'))
            self.cfg.update(payload)
            body = self.cfg
        elif url == MP + '/feeds/show' and method == 'PATCH':
            self.feed.update(kw['json'])
            body = self.feed
        elif url == ABS + '/api/items/item/media' and method == 'PATCH':
            self.media.update(kw['json'])
            body = dict(updated=True, libraryItem=self.item)
        elif url == MP + '/feeds/show/episodes':
            self.assertEqual(kw['params']['status'], 'processed')
            offset = kw['params']['offset']
            body = dict(episodes=self.ready[offset:offset+500], total=len(self.ready), offset=offset)
        else:
            body = {
                path: self.cfg, path + '/test': self.probe, path + '/sync': self.response,
                path + '/libraries': dict(libraries=[dict(id='library', name='Podcasts', folders=self.folders)]),
                MP + '/feeds': dict(feeds=self.feeds, total=len(self.feeds), totalPages=1, page=1, offset=0),
                ABS + '/status': dict(serverVersion='3.0.1', app='audiobookshelf'),
                ABS + '/api/me': self.user,
                ABS + '/api/libraries': dict(libraries=[dict(id='library', mediaType='podcast')]),
                ABS + '/api/libraries/library/items': dict(results=self.items, total=len(self.items)),
                ABS + '/api/items/item': self.item,
            }[url]
        response = requests.Response()
        response.status_code = self.http.get(url, 200)
        response._content = json.dumps(body).encode()
        response._content_consumed = True
        return response

    def send(self, action, **data):
        result = native.handle(action, data, self.store)
        for word in (TOKEN, PRIVATE, ADMIN, PERSONAL, FEED, URL, SOURCE, 'not-for-the-browser', 'never display'):
            self.assertNotIn(word, json.dumps(result))
        return result

    def preview(self, body):
        return dict(proposal=body, token=self.send('preview', proposal=body)['preview']['token'],
                    confirm=True, acceptRisk=True)

    def form(self, kind, **kw):
        return dict(kind=kind, revision=self.send('refresh')['revision'], **kw)

    def policy(self, **kw):
        return self.form('settings', settings=dict({k: self.cfg[k] for k in native.FIELDS}, **kw))

    def single(self, mode, limit=0):
        status = self.send('refresh', compare=True)
        row = status['report']['rows'][0]
        return dict(kind='feed', id=row['id'], revision=status['revision'], feedRevision=row['revision'],
                    mode=mode, limit=limit)

    def test_prefill_is_reachability_only_for_both_companions(self):
        for provider in pod.PROVIDERS:
            pod._put(self.store, 'podcast27.' + provider, dict(url=BASE, healthy=True, checked=1))
            status = pod.handle('state', {}, self.store)[provider]
            self.assertTrue(status['reachable74'])
            self.assertFalse(status.get('healthy') or status['authenticated74'] or status['enabled'])
        self.assertFalse(self.send('state')['configured'])
        self.assertFalse(self.requests)

    def test_abs_only_with_inactive_profiles_reads_no_minus_and_distinguishes_evidence(self):
        stored = dict(url=BASE, proxy_base='https://rss.example.org', enabled=False)
        pod._put(self.store, 'podcast27.minuspod', stored)
        self.items = []
        for i in range(20):
            entry = copy.deepcopy(self.item)
            entry['id'] = 'item' + str(i)
            media = entry['media']
            media['metadata']['title'] = 'Podcast Nr. ' + str(i)
            media['autoDownloadEpisodes'] = i < 8
            media['episodes'] = []
            if i:
                media['metadata']['feedUrl'] = f'https://minuspod-rss.example.org/feed{i}?auth=' + PRIVATE
            self.items.append(entry)
        self.items[1]['media']['metadata']['title'] = PRIVATE
        # A previous MinusPod episode on a publisher feed does not establish current delivery.
        self.items[2]['media'].update(metadata=dict(title='Archiv', feedUrl=SOURCE),
                                      episodes=[dict(enclosure=dict(url=URL.replace('rss.', 'minuspod-rss.'))),
                                                dict(enclosure=dict(url=URL.replace('v3', 'v4')))])
        response = self.send('refresh', absOnly=True)
        self.assertFalse(response['configured'])
        report = response['absReport']
        self.assertEqual([report[k] for k in ('total', 'automatic', 'possible', 'duplicate', 'unknown')],
                         [20, 8, 8, 1, 0])
        first = report['rows'][0]
        self.assertEqual((first['title'], first['feed'], first['episodes']), ('Archiv', False, 1))
        self.assertFalse(any('push' in r or 'editable' in r for r in report['rows']))
        self.assertTrue(all(method == 'GET' and url.startswith(ABS+'/') for method, url, _ in self.requests))
        self.assertEqual(pod._get(self.store, 'podcast27.minuspod'), stored)
        self.assertFalse(pod._get(self.store, native.STORE))

    def test_abs_only_ignores_lookalikes_and_rejects_bad_requests(self):
        self.media['metadata'] = dict(title=FEED, feedUrl='https://other.example.org/minuspod-rss')
        self.media['episodes'][0]['enclosure']['url'] = URL.replace('rss.', 'minuspod-rss-other.')
        report = self.send('refresh', absOnly=True)['absReport']
        self.assertEqual((report['automatic'], report['possible']), (1, 0))
        self.requests.clear()
        for payload in (dict(absOnly=1), dict(absOnly=False), dict(absOnly=True, compare=True),
                        dict(absOnly=True, libraryId='foreign')):
            with self.assertRaises(native.Notice):
                self.send('refresh', **payload)
        self.assertFalse(self.requests)

    def test_abs_only_rechecks_library_and_preserves_unknowns(self):
        self.items = [dict(id='item')]
        self.media['metadata']['feedUrl'] = 'https://minuspod-rss.example.org/show'
        report = self.send('refresh', absOnly=True)['absReport']
        self.assertEqual((report['automatic'], report['possible']), (1, 1))
        self.assertEqual(self.requests[-1][1], ABS+'/api/items/item')
        with patch.dict(self.item, media=dict(self.media, episodes=None)):
            report = self.send('refresh', absOnly=True)['absReport']
            self.assertEqual((report['automatic'], report['possible'], report['partial']), (1, 1, 1))
        for invalid in [dict(libraryId='foreign'), dict(isMissing=True),
                        dict(media=dict(self.media, autoDownloadEpisodes=1))]:
            with patch.dict(self.item, invalid):
                report = self.send('refresh', absOnly=True)['absReport']
                self.assertEqual((report['automatic'], report['possible'], report['unknown']), (0, 0, 1))
                self.assertIsNone(report['rows'][0]['auto'])
        self.user['id'] = 'other'
        with self.assertRaises(native.Notice):
            self.send('refresh', absOnly=True)
        self.assertFalse(self.writes)

    def test_standalone_access_no_pinepods_no_credential_storage_before_approval(self):
        pod._put(self.store, 'podcast27.minuspod', {})
        self.assertTrue(self.send('test', proposal=ACCESS)['tested'])
        command = self.preview(ACCESS)
        self.assertNotIn(TOKEN, str(pod._get(self.store, native.STORE)))
        self.assertTrue(self.send('apply', **command)['dedicated'])
        self.assertTrue(self.send('refresh')['settings']['apiKeyConfigured'])
        self.assertFalse(self.writes)
        self.assertNotIn(TOKEN.encode(), self.store.path.read_bytes())
        with self.assertRaises(native.Notice):
            self.send('apply', **command)
        self.assertFalse(self.send('apply', **self.preview(dict(kind='forget')))['configured'])

    def test_standalone_validation(self):
        for payload in [dict(ACCESS, url='http://public.example.net'), dict(ACCESS, url=BASE+'?key=x'),
                        dict(ACCESS, secret=''), dict(ACCESS, extra=True)]:
            with self.assertRaises(native.Notice):
                self.send('preview', proposal=payload)
        self.assertFalse(self.requests)

    def test_probe_http_200_refused_and_wrong_destination(self):
        self.probe['ok'] = False
        for action in ['test', 'preview']:
            with self.assertRaisesRegex(native.Notice, 'Adminzugang'):
                self.send(action, proposal=self.form('target', serverUrl='', apiKey=ADMIN))
        other = self.form('target', serverUrl='https://other.example.org', apiKey='')
        before = len(self.requests)
        with self.assertRaises(native.Notice):
            self.send('test', proposal=other)
        self.assertEqual(self.requests[before:][0][1], MP+native.API)
        self.assertEqual(len(self.requests[before:]), 1)
        self.assertFalse(self.writes)

    def test_target_rotation_and_clear_are_separate_from_personal_abs(self):
        command = self.preview(self.form('target', serverUrl='', apiKey=ADMIN))
        self.assertNotIn(ADMIN, str(pod._get(self.store, native.STORE)))
        self.send('apply', **command)
        self.assertEqual(self.writes[0][2], dict(serverUrl=ABS, apiKey=ADMIN))
        self.assertTrue(all(url.startswith(MP) for _, url, _ in self.requests))
        self.assertNotIn(ADMIN, str(pod._get(self.store, native.STORE)))
        with self.assertRaises(native.Notice):
            self.preview(self.form('clear'))
        self.cfg['enabled'] = False
        self.send('apply', **self.preview(self.form('clear')))
        self.assertFalse(self.cfg['apiKeyConfigured'])

    def test_library_selection_and_risky_retention_need_separate_confirmation(self):
        self.folders.append(dict(id='alternative',path='/new'))
        with self.assertRaises(native.Notice):
            self.preview(self.policy(folderId='no'))
        for wrong in [True, -1, 1001, 1.5]:
            with self.assertRaises(native.Notice):
                self.preview(self.policy(maxEpisodesToKeep=wrong))
        body = self.policy(folderId='alternative', syncYoutube=True, syncLocal=True, address='remote',
                           enforceEpisodeLimit=True, maxEpisodesToKeep=8, updateMaxEpisodes=True, removeOnDelete=True)
        command = self.preview(body)
        with self.assertRaises(native.Notice):
            self.send('apply', **dict(command, acceptRisk=False))
        self.assertFalse(self.writes)
        self.send('apply', **command)
        self.assertEqual(len(self.writes), 1)
        self.assertEqual(self.writes[0][0], 'PUT')
        self.assertNotIn('apiKey', self.writes[0][2])
        self.assertTrue(self.cfg['enforceEpisodeLimit'])
        with self.assertRaises(native.Notice):
            self.send('apply', **command)

    def test_reject_stale_pause_or_tampered_preview(self):
        command = self.preview(self.policy(syncLocal=True))
        with self.assertRaises(native.Notice):
            self.send('apply', **dict(command, confirm=1))
        with patch.object(self.store, 'paused', return_value=True), self.assertRaises(native.Notice):
            self.send('apply', **command)
        with patch.object(native.time, 'time', return_value=100), self.assertRaises(native.Notice):
            self.send('apply', **command)
        with self.assertRaises(native.Notice):
            self.send('apply', **dict(command, proposal=self.policy(syncYoutube=True)))
        self.cfg['folderId'] = 'moved'
        with self.assertRaises(native.Notice):
            self.send('apply', **command)
        self.assertFalse(self.writes)

    def test_aggregate_is_not_the_per_episode_evidence(self):
        self.cfg['status']['lastError'] = 'unknown:' + PRIVATE
        self.feed['title'] = URL
        self.media['episodes'].append(copy.deepcopy(self.media['episodes'][0]))
        self.item['episodeDownloadsQueued'] = [dict(url=URL.replace('episode-v3','other'))]
        status = self.send('refresh', compare=True)
        self.assertEqual(status['status']['episodes'], 23)
        report = status['report']
        self.assertEqual([report[k] for k in ('overlap', 'noPin', 'unlimited', 'audio', 'duplicate', 'queued')],
                         [1, 1, 1, 1, 1, 1])
        self.assertFalse(report['rows'][0]['editable'])
        self.assertFalse(self.writes)
        self.host['feed_routes'] = [dict(library_id='library', podcast_id='item', original_feed=SOURCE,
                                        proxy_sha256=hashlib.sha256(FEED.encode()).hexdigest())]
        self.media['episodes'][0]['audioFile']['metadata']['size'] = 0
        self.media['episodes'].pop()
        self.save_config()
        report = self.send('refresh', compare=True)['report']
        self.assertEqual(report['noPin'], 0)
        self.assertEqual(report['audio'], 0)
        self.assertEqual(report['unverified'], 1)

    def test_ambiguous_rotated_or_wrong_user_blocks_control(self):
        proposal = self.single('abs')
        self.items.append(dict(self.item, id='another'))
        self.assertEqual(self.send('refresh', compare=True)['report']['ambiguous'], 1)
        self.items.pop()
        self.media['metadata']['feedUrl'] = FEED+'z'
        self.assertEqual(self.send('refresh', compare=True)['report']['ambiguous'], 1)
        with self.assertRaises(native.Notice):
            self.preview(proposal)
        self.user['id'] = 'other'
        self.assertIn('comparisonIssue', self.send('refresh', compare=True))
        self.assertFalse(self.writes)

    def test_disable_before_switch_and_verify_both_sides(self):
        self.send('apply', **self.preview(self.single('manual', 10)))
        self.assertEqual([e[1] for e in self.writes], [MP+'/feeds/show', ABS+'/api/items/item/media'])
        self.assertEqual(self.writes[0][2], {'audiobookshelfSyncExcluded':True})
        self.assertEqual(self.writes[1][2], {'autoDownloadEpisodes':False, 'maxEpisodesToKeep':10})
        self.send('apply', **self.preview(self.single('abs',10)))
        self.writes.clear()
        self.send('apply', **self.preview(self.single('push',10)))
        self.assertEqual([e[1] for e in self.writes], [ABS+'/api/items/item/media', MP+'/feeds/show'])
        self.assertFalse(self.media['autoDownloadEpisodes'] or self.feed['audiobookshelfSyncExcluded'])

    def test_stale_feed_or_active_download_invalidates_ticket(self):
        command = self.preview(self.single('push'))
        self.item['episodesDownloading'] = [dict(url=URL)]
        with self.assertRaises(native.Notice):
            self.send('apply', **command)
        self.item['episodesDownloading'] = []
        self.feed['sourceUrl'] = 'https://another.example.org'
        with self.assertRaises(native.Notice):
            self.send('apply', **command)
        self.assertFalse(self.writes)

    def test_partial_write_journal_survives_reload_no_replay(self):
        command = self.preview(self.single('manual'))
        self.fail = ABS+'/api/items/item/media'
        with self.assertRaisesRegex(native.Notice, 'nicht vollständig'):
            self.send('apply', **command)
        self.assertTrue(self.send('state')['pending'])
        with self.assertRaises(native.Notice):
            self.send('apply', **command)
        self.assertEqual(len(self.writes), 2)
        self.send('apply', **self.preview(dict(kind='ack')))
        self.assertFalse(self.send('state')['pending'])

    def test_sync_once_ran_false_http_200_not_success(self):
        self.response.update(ran=False, ok=True, detail='unknown:' + PRIVATE)
        command = self.preview(self.form('sync'))
        self.assertFalse(self.writes)
        with self.assertRaises(native.Notice):
            self.send('apply', **command)
        self.assertFalse(self.send('sync', **command)['last']['ok'])
        with self.assertRaises(native.Notice):
            self.send('sync', **command)
        self.response.update(ran=True, ok=True, detail='ok')
        last = self.send('sync', **self.preview(self.form('sync')))['last']
        self.assertTrue(last['ok'])
        self.assertEqual(last['pushed'], 1)
        self.assertEqual(len(self.writes), 2)

    def test_only_authenticated_api_explicit_approval(self):
        with pod._exclusive(self.store, native.STORE), self.assertRaises(native.Notice):
            self.send('state')
        for action in ('apply', 'write', 'sync', 'test', 'preview'):
            with self.assertRaises(native.Notice):
                self.send(action)
        self.assertFalse(self.requests)

    def test_reject_unsafe_or_changed_approval_before_any_write(self):
        body = self.policy(maxEpisodesToKeep=0, updateMaxEpisodes=True)
        p = self.send('preview', proposal=body)['preview']
        self.assertIn('0 wird übertragen', ' '.join(p['warnings']))
        for value in (False, None, 1, 'true'):
            with self.assertRaises(native.Notice):
                self.send('apply', proposal=body, token=p['token'], confirm=True, acceptRisk=value)
        self.cfg['enforceEpisodeLimit'] = True
        with self.assertRaises(native.Notice):
            self.send('apply', proposal=body, token=p['token'], confirm=True, acceptRisk=True)
        self.assertFalse(self.writes)

    def test_inherited_cleanup_needs_risk_approval_even_for_single_run(self):
        self.cfg.update(enforceEpisodeLimit=True, removeOnDelete=True)
        command = self.preview(self.form('sync'))
        with self.assertRaises(native.Notice):
            self.send('sync', **dict(command, acceptRisk=False))
        self.assertFalse(self.writes)
        self.send('sync', **command)
        self.assertEqual(self.writes, [('POST', MP+native.API+'/sync', {})])

    def test_no_partial_switch_on_known_read_only_personal_profile(self):
        self.user['permissions']['update'] = False
        with self.assertRaisesRegex(native.Notice, 'Änderungsrecht'):
            self.preview(self.single('manual', 5))
        self.assertFalse(self.writes)
        # Excluding an already auto-downloading feed only changes MinusPod.
        self.send('apply', **self.preview(self.single('abs')))
        self.assertEqual(self.writes, [('PATCH', MP+'/feeds/show', dict(audiobookshelfSyncExcluded=True))])

    def test_missing_folder_and_changed_settings_prevent_retention_policy(self):
        command = self.preview(self.policy(maxEpisodesToKeep=5))
        self.folders.clear()
        with self.assertRaises(native.Notice):
            self.send('apply', **command)
        self.assertTrue(self.send('refresh')['libraryIssue'])
        self.assertFalse(self.writes)

    def test_bad_nonce_expiry_or_tampered_target_cannot_initiate_another_probe(self):
        body = self.form('target', serverUrl='', apiKey=ADMIN)
        command = self.preview(body)
        self.requests.clear()
        for change in (dict(token='c'*64), dict(proposal=dict(body, serverUrl='https://other.example.org'))):
            with self.assertRaises(native.Notice):
                self.send('apply', **dict(command, **change))
        with patch.object(native.time, 'time', return_value=200), self.assertRaises(native.Notice):
            self.send('apply', **command)
        self.assertFalse(self.requests)

    def test_inventory_does_not_confirm_damaged_audio_or_expose_episode_urls(self):
        self.ready[0].update(title=PRIVATE)
        self.ready[1].update(title=URL)
        self.media['episodes'][0]['audioFile']['invalid'] = True
        self.item['episodeDownloadsQueued'] = [dict(url=URL, failed=True)]
        report = self.send('refresh',compare=True)['report']
        self.assertEqual((report['audio'],report['queued'],report['unverified']), (0,0,2))
        self.assertEqual(len(report['rows'][0]['sample']), 2)
        self.item['isMissing'] = True
        report = self.send('refresh',compare=True)['report']
        self.assertTrue(report['partial'])
        self.assertFalse(report['rows'][0]['editable'])

    def test_pagination_redaction_unavailable_and_duplicate_rows(self):
        self.ready = [dict(episodeId='n'+str(i)) for i in range(510)]
        report = self.send('refresh',compare=True)['report']
        self.assertEqual(report['unverified'], 510)
        self.assertEqual(len(report['rows'][0]['sample']), 50)
        self.ready.append(self.ready[0])
        report = self.send('refresh',compare=True)['report']
        self.assertTrue(report['partial'])
        self.assertNotIn('audio',report['rows'][0])
        self.http[MP+native.API] = 401
        with self.assertRaisesRegex(native.Notice, 'abgelehnt'):
            self.send('refresh')
        self.assertFalse(self.writes)

    def test_reject_redirect_rate_limit_and_unapproved_endpoint_changes(self):
        for status in (301, 302, 307, 401, 403, 429, 500):
            self.http[MP+native.API] = status
            with self.assertRaises(native.Notice):
                self.send('refresh')
        self.http.clear()
        command = self.preview(self.form('sync'))
        pod._put(self.store, 'podcast27.minuspod', dict(url=BASE, enabled=True, secret='mp_'+'q'*43))
        with self.assertRaises(native.Notice):
            self.send('sync', **command)
        self.assertFalse(self.writes)

    def test_validate_manual_run_rejection_and_old_profile_receipt(self):
        command = self.preview(self.form('sync'))
        self.http[MP+native.API+'/sync'] = 409
        with self.assertRaises(native.Notice):
            self.send('sync', **command)
        self.assertTrue(self.send('state')['pending'])
        self.send('apply', **self.preview(dict(kind='ack')))
        self.http.clear()
        self.send('sync', **self.preview(self.form('sync')))
        pod._put(self.store, 'podcast27.minuspod', {})
        self.assertFalse(self.send('state')['last'])


class RouteTests(unittest.TestCase):
    request = web.WebTests.request
    bootstrap = web.WebTests.bootstrap
    tearDown = web.WebTests.tearDown

    def setUp(self):
        web.WebTests.setUp(self)
        key = self.root / 'key'
        key.write_bytes(Fernet.generate_key())
        self.store = self.server.store = AdminStore(self.root, key)
        self.server.operations = operations22.Operations(self.root / 'ops', Fernet.generate_key())

    def test_private_post_routes_no_store(self):
        path = '/api/minusabs74/'
        self.request('GET', '/api/session')
        self.assertEqual(self.request('POST', path+'state', {})[0], 401)
        self.bootstrap()
        for action in ('state','apply','test','refresh','preview','sync'):
            self.assertEqual(self.request('GET', path+action)[0], 404)
            self.assertEqual(self.request('POST', path+action, {}, csrf=False)[0], 403)
            self.assertEqual(self.request('POST', path+action, {}, origin=False)[0], 403)
        code, raw, headers = self.request('POST', path+'state', {})
        self.assertEqual(code, 200, raw)
        self.assertIn(('cache-control','no-store'), headers)
        self.assertFalse(json.loads(raw)['configured'])
        self.assertEqual(self.request('POST', path+'apply', {})[0], 409)
        self.assertEqual(self.request('GET', '/minusabs74.js')[0], 200)


if __name__ == '__main__':
    unittest.main()
