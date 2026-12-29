"""Contract tests for scoped library care including an actual local HTTP exchange."""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import tempfile
import threading
from pathlib import Path
import unittest
from unittest.mock import patch, Mock

from cryptography.fernet import Fernet
import music_care as care
import music22


class Care(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        key=Fernet(Fernet.generate_key())
        self.ctx=dict(root=Path(tmp.name),seal=lambda text:key.encrypt(text.encode()).decode(),
                      unseal=lambda value:key.decrypt(value.encode()).decode(),
                      media_allowed=lambda:True,ai=Mock(return_value={'reason':'ok'}))

    def configure(self,name='sonarr',**values):
        params=dict(service=name,url='http://local',key='test-token',scope='7' if name=='plex' else 'a'*32,
                    users=['5'],tags=['25'])
        return music22.handle('discovery_care_save',{**params,**values},self.ctx)

    def test_scoped_http_get_and_secret_storage(self):
        calls=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass
            def do_GET(self):
                calls.append((self.path,self.headers.get('X-Api-Key')))
                self.send_response(200)
                self.send_header('Content-Type','application/json')
                self.end_headers()
                self.wfile.write(b'{"appName":"Sonarr","version":"4","url":"hidden-url","key":"test-token"}')
        try:
            loopback=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        except PermissionError:
            self.skipTest('Sandbox erlaubt keine lokale Loopback-Verbindung')
        with loopback as server:
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                profile=self.configure(url='http://127.0.0.1:'+str(server.server_port))
                result=care.read_profile(self.ctx,'sonarr')
            finally:
                server.shutdown()
                thread.join(2)
        self.assertEqual(calls,[('/api/v3/system/status','test-token')])
        self.assertEqual(result['tracks'][0]['version'],'4')
        self.assertNotIn('test-token',str(profile)+str(result))
        self.assertNotIn('hidden-url',str(result))
        self.assertNotIn(b'test-token',(self.ctx['root']/'care22.sqlite').read_bytes())

    def test_unconfigured_and_unknown_routes_never_hit_the_network(self):
        with patch.object(care,'request') as remote:
            for name,action in [('sonarr','queue'),('sonarr','../../'),('unknown','status')]:
                with self.assertRaises(ValueError):
                    care.read_profile(self.ctx,name,action)
            self.configure()
            with self.assertRaises(ValueError):
                care.read_profile(dict(self.ctx,media_allowed=lambda:False),'sonarr')
            remote.assert_not_called()

    def test_profile_change_invalidates_scope_rejects_stale_and_protects_token(self):
        self.configure()
        before=care.profile_scopes(self.ctx)
        self.assertEqual(care.profile_names(self.ctx),['sonarr'])
        with self.assertRaises(ValueError):
            self.configure(revision=before['sonarr'],url='http://elsewhere',key='')
        self.configure(revision=before['sonarr'],key='other-token')
        self.assertNotEqual(before,care.profile_scopes(self.ctx))
        with self.assertRaises(ValueError):
            self.configure(revision=before['sonarr'],tags=['2'])
        self.configure(revision=care.profile_scopes(self.ctx)['sonarr'],remove=True)
        self.assertFalse(care.profile_names(self.ctx))

    def test_statuses_and_no_accidental_read_of_diagnostics_values(self):
        samples={'plex':{'MediaContainer':{'version':'1'}},'seerr':{'version':'1'},
                 'bazarr':{'data':{'bazarr_version':'1'}},'jellyfin':{'Version':'1','Id':'a'*32}}
        for name,label in care.SERVICES.items():
            with self.subTest(name=name):
                self.configure(name)
                with patch.object(care,'api',return_value=samples.get(name,dict(appName=label,version='1'))):
                    self.assertEqual(care.read_profile(self.ctx,name)['tracks'][0]['version'],'1')

    def test_recommendations_and_ki_omit_protected_users(self):
        self.configure()
        queue=[dict(title='Private',userId='5'),dict(title='Tagged',tags=[25]),
               dict(title='Sample',trackedDownloadState='importFailed',downloadId='1',year=2020)]
        history=[dict(downloadId='1',eventType='downloadFailed',year=2021,sourceTitle='Other')]
        with patch.object(care,'api',side_effect=lambda cfg,service,path,params:
                          dict(records=queue if path.endswith('/queue') else history)):
            result=care.read_profile(self.ctx,'sonarr','recommendations')
            self.assertNotIn('Private',str(result))
            self.assertNotIn('Tagged',str(result))
            self.assertEqual(result['tracks'][0]['score'],70)
            care.handle('care_ai',dict(service='sonarr',view='recommendations'),self.ctx)
            self.assertEqual(len(self.ctx['ai'].call_args.args[1]['candidates']),1)

    def test_storage_and_projection_do_not_probe_host_or_disclose_local_paths(self):
        self.configure('radarr')
        data=[dict(path='/mnt/private',freeSpace=1000,totalSpace=1500)]
        with patch.object(care,'api',return_value=data):
            with patch.object(care.time,'time',return_value=86400):
                first=care.read_profile(self.ctx,'radarr','storage')
            self.assertNotIn('/mnt/private',str(first))
            data[0].update(freeSpace=900)
            with patch.object(care.time,'time',return_value=172800):
                second=care.read_profile(self.ctx,'radarr','storage')
            self.assertEqual(second['tracks'][0]['daysLeft'],9)

    def test_jellyfin_care_and_discovery_use_same_personal_authorization(self):
        import music_discovery
        expected = 'MediaBrowser Token="test-token"'
        self.configure('jellyfin')
        with patch.object(care, 'request', side_effect=[{'Id':'a'*32}, {'Version':'1'}]) as get:
            result = care.read_profile(self.ctx, 'jellyfin')
        self.assertNotIn('test-token', str(result))
        self.assertEqual([call.args[0] for call in get.call_args_list],
                         ['http://local/Users/'+'a'*32, 'http://local/System/Info/Public'])
        for call in get.call_args_list:
            self.assertEqual(call.args[2], {'Authorization':expected})
            self.assertNotIn('test-token', str(call.args[:2]))
        cfg = dict(url='http://local', secret=self.ctx['seal']('test-token'), scope='a'*32)
        with patch.object(music_discovery, 'request', return_value={'Items':[]}) as get:
            self.assertEqual(list(music_discovery.feed('jellyfin', cfg, self.ctx, 'song', 5)), [])
        url, params, headers, body = get.call_args.args
        self.assertEqual(url, 'http://local/Items')
        self.assertIsNone(body)
        self.assertEqual(params['userId'], 'a'*32)
        self.assertNotIn('test-token', str(params))
        self.assertNotIn('X-Emby-Token', headers)
        self.assertEqual(headers['Authorization'], expected)

    def test_jellyfin_rejects_malformed_authorization_before_http(self):
        import music_discovery
        with patch.object(care,'request') as remote, patch.object(music_discovery,'request') as search:
            for key in ('', 'token"', 'token\\', 'token,Token=x', 'token\nHeader:x'):
                with self.assertRaises(ValueError):
                    care.api(dict(key=key,url='http://local'),'jellyfin','/Users/Me')
                with self.assertRaises(ValueError):
                    cfg=dict(url='http://local',scope='a'*32,secret=self.ctx['seal'](key))
                    list(music_discovery.feed('jellyfin',cfg,self.ctx,'song',1))
            remote.assert_not_called()
            search.assert_not_called()

    def test_jellyfin_filters_unplayed_history_and_plex_scope(self):
        self.configure('jellyfin')
        rows={'Items':[dict(Type='Audio',Name='Played',UserData={'Played':True}),
                       dict(Type='Audio',Name='Not played',UserData={'Played':False})]}
        with patch.object(care,'api',return_value=rows):
            j=care.read_profile(self.ctx,'jellyfin','history')
            self.assertEqual(j['count'],1)
            self.assertEqual(j['tracks'][0]['title'],'Played')
        self.configure('plex')
        plex={'MediaContainer':dict(Metadata=[dict(title='Other',librarySectionID=99),
                                             dict(title='Ok',librarySectionID=7),
                                             dict(title='Hidden',librarySectionID=7,accountID=5)])}
        with patch.object(care,'api',return_value=plex):
            result=care.read_profile(self.ctx,'plex','history')
            self.assertEqual(result['count'],1)
            self.assertEqual(result['tracks'][0]['title'],'Ok')

    def test_seerr_requests_always_protected_and_csv_formula_is_text(self):
        self.configure('seerr')
        with patch.object(care,'api',return_value={'results':[dict(id=4,type='movie',status=1)]}):
            self.assertTrue(care.read_profile(self.ctx,'seerr','requests')['tracks'][0]['protected'])
        self.configure('readarr')
        with patch.object(care,'api',return_value=[dict(authorName='=cmd')]):
            text=care.handle('care_csv',dict(service='readarr',view='library'),self.ctx)['csv']
            self.assertIn("'=cmd",text)

    def test_backup_restores_profile_without_reactivating_old_mcp_grants(self):
        result=self.configure()
        first=result['profiles']['sonarr']['revision']
        saved=care.handle('care_backup',dict(service='sonarr',revision=first),self.ctx)
        snapshot=saved['profiles']['sonarr']['snapshot']['revision']
        self.configure(revision=first,url='https://alternate',key='change')
        current=care.profile_scopes(self.ctx)['sonarr']
        payload=dict(service='sonarr',snapshot=snapshot,revision=current)
        with self.assertRaises(ValueError):
            care.handle('care_restore',dict(payload,revision=first),self.ctx)
        restored=care.handle('care_restore',payload,self.ctx)['profiles']['sonarr']
        self.assertEqual(restored['url'],'http://local')
        self.assertEqual(restored['snapshot']['url'],'https://alternate')
        self.assertNotIn(restored['revision'],(first,current))
        self.assertNotIn('test-token',str(restored))

    def test_package_groups_refresh_protection_approval_and_weekly_report(self):
        self.configure()
        revision=care.profile_scopes(self.ctx)['sonarr']
        queue=[dict(downloadId='id',episodeId=1,title='Ep1'),dict(downloadId='id',episodeId=2,title='Ep2'),
               dict(downloadId='other',episodeId=3,title='Protected',tags=[25])]
        history=[dict(downloadId='id',episodeId=1,eventType='downloadFolderImported')]
        with patch.object(care,'api',side_effect=lambda cfg,service,path,params:
                          dict(records=queue if path.endswith('/queue') else history)):
            result=care.read_profile(self.ctx,'sonarr','packages')
            self.assertEqual(result['count'],2)
            package=result['tracks'][0]
            self.assertIn('1 Folgen ohne Importnachweis',package['evidence'])
            self.assertNotIn('Protected',str(result))
            payload=dict(service='sonarr',revision=revision,decision='keep',selection=[package['ref']],reason='Warten')
            with self.assertRaises(ValueError):
                care.handle('care_mark',dict(payload,reason=''),self.ctx)
            self.assertEqual(care.handle('care_mark',payload,self.ctx)['saved'],1)
            marked=care.handle('care_read',dict(service='sonarr',view='packages'),self.ctx)
            self.assertIn('Warten',marked['tracks'][0]['decision'])
            weekly=care.read_profile(self.ctx,'sonarr','weekly')
            self.assertIn('2 Pakete',weekly['tracks'][0]['status'])
            queue[0]['userId']='5'
            with self.assertRaises(ValueError):
                care.handle('care_mark',payload,self.ctx)
            self.assertNotIn('Warten',str(care.read_profile(self.ctx,'sonarr','packages')))
