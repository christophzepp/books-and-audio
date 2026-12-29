"""Fixture-driven, read-only Arr diagnostics. No live server connections."""
import contextlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

from cryptography.fernet import Fernet

import care23_arr
import cleanup22
import music22
import music_care as care
from operations22 import Operations
from runtime22 import context, execute


def row(code, **values):
    return {**dict(id=1, title='Test', size=1024, sizeleft=512, category=code, status='downloading',
                  downloadClient='Downloader', downloadId='nzo_'+code, outputPath='/private/'+code), **values}


class Arr(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ops = Operations(self.root, Fernet.generate_key())
        self.ctx = dict(context(self.ops), media_allowed=lambda: True, notify=Mock())
        self.entries = {}
        self.urls = {}
        self.services = []
        self.remote = patch.object(care, 'request', side_effect=self.api)
        self.get = self.remote.start()
        self.addCleanup(self.remote.stop)
        self.clock = patch.object(care23_arr, 'time', Mock(time=Mock(return_value=1000)))
        self.now = self.clock.start()
        self.addCleanup(self.clock.stop)

    def setup_profile(self, service, **updates):
        payload = dict(service=service, url='http://'+service, key='key-for-'+service)
        payload.update(updates)
        care.configure(self.ctx, payload)
        self.urls[payload['url']] = service
        self.entries.setdefault(service, [row(service)])
        if service not in self.services:
            self.services.append(service)

    def api(self, url, params, headers):
        # Positional signature accepts only GET request arguments.
        root, route = url.split('/api/')
        kind = self.urls[root]
        self.assertEqual(headers, {'X-Api-Key': 'key-for-'+kind})
        self.assertTrue(route.startswith(('v1/' if kind in ('lidarr','readarr') else 'v3/')))
        if route.endswith('system/status'):
            return dict(appName=kind.title(),version='4.0')
        if route.endswith('downloadclient'):
            return [dict(name='Downloader',enable=True,
                         fields=[dict(name='password',value='hidden-from-client'),
                                 dict(name=care23_arr.CATEGORY_FIELDS[kind][0],value=kind)])]
        self.assertTrue(route.endswith('/queue'))
        items = self.entries[kind]
        start = (params['page']-1)*100
        return dict(totalRecords=len(items),records=items[start:start+100],page=params['page'])

    def call(self, operation, **payload):
        return music22.handle('cleanup_care_arr_'+operation,payload,self.ctx)

    def start(self, custom=None):
        d = self.call('sources')
        selected = custom or [dict(id='care/'+kind,category=kind) for kind in self.services]
        return self.call('start', selection=selected, revision=d['revision'])

    def step(self, plan):
        return self.call('step', token=plan['token'],index=plan['index'])

    def finish(self, custom=None):
        result = self.start(custom)
        while not result['done']:
            result = self.step(result)
        return result

    def test_four_instances_one_at_a_time_and_status_with_polling(self):
        for kind in ('sonarr','radarr','readarr','lidarr'):
            self.setup_profile(kind)
        self.entries['sonarr'][0].update(status='failed')
        self.entries['radarr'][0].update(timeleft='2.02:33:00')
        self.entries['readarr'][0].update(title='test.exe')
        self.entries['lidarr'][0].update(category=None)
        progress = self.start()
        self.get.assert_not_called()
        for i, kind in enumerate(self.services):
            self.assertIn(kind.title(),progress['current'])
            self.assertEqual(progress['index'],i)
            progress = self.step(progress)
            if not progress['done']:
                self.assertEqual(self.call('sources')['pending'], progress)
                self.assertEqual(self.get.call_count,(i+1)*2)
        self.assertTrue(progress['done'])
        self.assertFalse(progress['partial'])
        self.assertEqual(self.get.call_count,9)
        for instance, flags in zip(progress['results'], [['Importfehler'],['Hohe Restlaufzeit'],['Dateimuster'],[]]):
            self.assertEqual(instance['inspected'],1)
            self.assertEqual(instance['rows'][0]['flags'],flags)
            self.assertEqual(instance['rows'][0]['progress'],50)
        self.assertNotIn('pending', self.call('sources'))
        for secret in ['key-for-', '/private/', 'nzo_', 'hidden-from-client']:
            self.assertNotIn(secret, str(progress))
            self.assertNotIn(secret.encode(), (self.root/'music.sqlite').read_bytes())
        self.ctx['notify'].assert_not_called()

    def test_book_forks_read_only_categories_per_enabled_download_client(self):
        def client(name, **fields):
            return dict(name=name, enable=True, fields=[dict(name=k, value=v) for k,v in fields.items()])
        profiles = [
            client('Readarr', musicCategory='redarr'),
            client('Bookshelf', musicCategory='bookshelf'),
            client('Chaptarr', audiobookCategory='chaptarr', ebookCategory='chaptarr', musicCategory='chaptarr'),
            client('Tidarr', audiobookCategory='chaptarr-tidarr', ebookCategory='', musicCategory=''),
            client('Mixed', audiobookCategory='a', ebookCategory='b'),
            client('Invalid', bookCategory='a', musicCategory='a '),
            client('Duplicate', musicCategory='bookshelf'),
            client('Duplicate', musicCategory='bookshelf-tidarr'),
            dict(client('Disabled', musicCategory='unused'), enable=False),
        ]
        get = Mock(return_value=profiles)
        result = care23_arr._categories(get, 'readarr', read_only=True)
        self.assertEqual(result, {'Readarr':'redarr', 'Bookshelf':'bookshelf', 'Chaptarr':'chaptarr',
                                  'Tidarr':'chaptarr-tidarr', 'Mixed':None, 'Invalid':None, 'Duplicate':None})
        get.assert_called_once_with('downloadclient')
        self.assertIsNone(care23_arr._categories(get, 'readarr')['Chaptarr'])
        self.assertIsNone(care23_arr._categories(get, 'sonarr', read_only=True)['Bookshelf'])

    def test_readarr_scan_keeps_explicit_tidarr_category_separate(self):
        self.setup_profile('readarr')
        self.entries['readarr'] = [
            row('a', category=None),
            row('b', category='redarr-tidarr', id=2),
        ]
        def read(url, params, headers):
            if url.endswith('/downloadclient'):
                return [dict(name='Downloader',enable=True,fields=[dict(name='musicCategory',value='redarr')])]
            return self.api(url, params, headers)
        self.get.side_effect = read
        result = self.finish([dict(id='care/readarr',category='redarr')])['results'][0]
        self.assertEqual(result['inspected'], 1)
        self.assertEqual(result['counts'].get('other'), 1)
        self.ctx['notify'].assert_not_called()

    def test_collisions_even_in_other_categories_and_hidden_rows(self):
        self.setup_profile('sonarr')
        self.setup_profile('radarr')
        self.entries['sonarr'] += [
            row('sonarr',id=2,title='other',downloadId='alt',outputPath='/one'),
            row('sonarr',id=3,title='excluded',downloadId='bad',outputPath='/two',category='other'),
            row('sonarr',id=4,title='unknown',downloadId=None,outputPath=None)]
        self.entries['radarr'] = [
            row('radarr',downloadId='NZO_SONARR',outputPath='/abc',category='other'),
            row('radarr',id=2,downloadId='another',outputPath='/one',requestedBy={'id':4})]
        result = self.finish()
        sonarr, radarr = result['results']
        self.assertEqual(sonarr['counts'],dict(collision=2,other=1,unknown=1))
        self.assertEqual(radarr['counts'],dict(other=1,protected=1))
        self.assertNotIn('excluded', str(result))
        self.assertNotIn('Test', str(result))

    def test_intervals_and_independent_strikes(self):
        self.setup_profile('sonarr')
        self.entries['sonarr'][0].update(timeleft='24:00:00')
        with music22.database(self.ctx) as db:
            db.put('config',dict(stalled=60, interval=60))
            db.put('cleanup.config',dict(cleanup22.DEFAULT, strikes=2))
            db.put('care.rules',dict(care23_arr.care23.RULES,speed=1))
        def one(when):
            self.now.time.return_value = when
            return self.finish()['results'][0]['rows'][0]
        self.assertEqual(one(1000)['strikes'], 1)
        self.assertFalse(one(1001)['fresh'])
        entry = one(1060)
        self.assertTrue(entry['alert'])
        self.assertEqual(entry['speed'],0)
        self.assertEqual(set(entry['flags']), {'Stillstand','Hohe Restlaufzeit','Langsame Übertragung'})
        self.entries['sonarr'][0].update(sizeleft=0,status='completed',timeleft=None)
        self.assertEqual(one(1120)['strikes'],0)

    def test_unsupported_category_users_and_false_progress(self):
        self.setup_profile('readarr',tags=['45'],users=['9'])
        self.entries['readarr'] = [
            row('readarr',id=1,title='Protected user', userId=9,tags=[]),
            row('readarr',id=2,title='Protected tag', tags=[45],userId=1,downloadId='two',outputPath=None),
            row('readarr',id=3,title='No ACL', downloadId='three',outputPath=None),
            row('readarr',id=4,title='Missing size',sizeleft=-3,downloadId='four',outputPath=None,
                tags=[],userId=2)]
        result = self.finish()['results'][0]
        self.assertEqual(result['counts']['protected'],3)
        self.assertEqual(result['rows'][0]['title'],'Missing size')
        self.assertIsNone(result['rows'][0]['progress'])
        self.assertNotIn('Protected', str(result))

    def test_incomplete_pagination_triggers_partial_no_votes(self):
        self.setup_profile('radarr')
        self.setup_profile('sonarr')
        self.entries['radarr'] = [row('radarr',id=i+1,downloadId=str(i),outputPath=None)
                                  for i in range(101)]
        self.entries['sonarr'][0].update(status='failed')
        result = self.finish()
        self.assertEqual(result['results'][0]['inspected'],101)
        self.assertEqual(len(result['results'][0]['rows']),100)
        self.now.time.return_value += 600
        self.entries['radarr'][-1]['id'] = 1
        self.assertTrue(self.finish()['partial'])
        self.entries['radarr'] = []
        self.assertEqual(self.finish()['results'][1]['rows'][0]['strikes'],2)

    def test_plan_replay_guard_media_lock_cancel_and_profile_change(self):
        self.setup_profile('radarr')
        self.setup_profile('readarr')
        progress = self.start()
        with self.assertRaises(ValueError):
            self.start()
        self.ctx['media_allowed'] = lambda: False
        with self.assertRaises(ValueError):
            self.step(progress)
        self.ctx['media_allowed'] = lambda: True
        with self.ctx['import_lock']() as free:
            self.assertTrue(free)
            with self.assertRaises(ValueError):
                self.step(progress)
        self.get.assert_not_called()
        self.step(progress)
        with self.assertRaises(ValueError):
            self.step(progress)
        self.call('cancel',token=progress['token'])
        next_run = self.start()
        self.setup_profile('radarr',revision=care.profile_scopes(self.ctx)['radarr'],url='http://changed')
        with self.assertRaises(ValueError):
            self.step(next_run)
        self.assertNotIn('pending', self.call('sources'))

    def test_profile_changes_in_flight_discard_results(self):
        self.setup_profile('readarr')
        def change(*args):
            if args[0].endswith('/queue'):
                self.setup_profile('readarr',revision=care.profile_scopes(self.ctx)['readarr'],url='http://other')
            return self.api(*args)
        self.get.side_effect = change
        with self.assertRaises(ValueError):
            self.finish()
        with music22.database(self.ctx) as db:
            self.assertIsNone(db.get(care23_arr.LAST))

    def test_active_music_tool_profiles_and_same_endpoint_guard(self):
        self.setup_profile('lidarr')
        self.urls['http://named'] = 'sonarr'
        self.entries['sonarr'] = [row('sonarr')]
        settings = dict(enabled=True,revision=1,services={
            'sonarr': [dict(name='extra',url='http://named',api_key='key-for-sonarr')]})
        self.ops.put('arr23.config',settings)
        with music22.database(self.ctx) as db:
            db.put('config',dict(enabled=True,url='http://lidarr',secret=self.ctx['seal']('key-for-lidarr'),
                                 category='lidarr'))
        selections = [dict(id='care/lidarr',category='lidarr'),dict(id='music/lidarr',category='lidarr'),
                      dict(id='tool/sonarr/extra',category='sonarr')]
        with patch('arr23._media') as validate:
            result = self.finish(selections)
        validate.assert_called_once()
        self.assertTrue(result['results'][0]['duplicate'])
        self.assertTrue(result['results'][1]['duplicate'])
        self.assertEqual(result['results'][2]['inspected'],1)
        self.assertNotIn('key-for-', str(self.call('sources')))

    def test_no_concurrent_write_when_dispatched_by_worker(self):
        self.setup_profile('sonarr')
        payload = self.start()
        job = self.ops.submit('music22', 'cleanup_care_arr_step', dict(token=payload['token'],index=0))
        def while_locked(*args):
            with self.ctx['import_lock']() as free:
                if free:
                    raise ValueError('worker lock absent')
            return self.api(*args)
        self.get.side_effect = while_locked
        self.assertTrue(execute(self.ops, 'music22', music22, self.ctx))
        result = self.ops.poll(job)
        self.assertEqual(result['state'],'done')
        self.assertFalse(result['result']['partial'])


    def test_existing_readarr_key_file_and_scoped_precedence(self):
        token = self.root/'readarr.key'
        token.write_text('key-for-readarr')
        self.urls['http://readarr'] = 'readarr'
        self.entries['readarr'] = [row('books')]
        with patch.dict('os.environ',{'SERIES_READARR_ORIGIN':'http://readarr','SERIES_READARR_KEY_FILE':str(token)}):
            initial = self.call('sources')
            self.assertNotIn(str(token),str(initial))
            chosen = [dict(id='series/readarr',category='books')]
            self.assertEqual(self.finish(chosen)['results'][0]['inspected'], 1)
            run = self.start(chosen)
            token.write_text('rotated')
            with self.assertRaises(ValueError):
                self.step(run)
            self.setup_profile('readarr',tags=['2'])
            self.assertNotIn('series/readarr',str(self.call('sources')))

    def test_invalid_selection_and_expired_ticket(self):
        self.setup_profile('sonarr')
        duplicate = dict(id='care/sonarr',category='series')
        for picks in [[duplicate,duplicate],[dict(duplicate,category='')],[dict(duplicate,id='outside')]]:
            with self.assertRaises(ValueError):
                self.start(picks)
        run = self.start()
        self.now.time.return_value += 601
        with self.assertRaises(ValueError):
            self.step(run)
        self.get.assert_not_called()
        self.assertNotIn('pending', self.call('sources'))

    def test_unknown_or_disabled_tool_profiles_emit_no_network_requests(self):
        self.ops.put('arr23.config',dict(enabled=False,revision=1,services={
            'radarr':dict(url='http://disabled',api_key='hidden')}))
        self.assertNotIn('radarr',str(self.call('sources')))
        self.get.assert_not_called()
