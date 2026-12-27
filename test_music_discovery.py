"""No external services or real credentials are used by discovery tests."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import music22
import music_discovery as discovery

ARTIST='11111111-2222-3333-4444-555555555555'
ALBUM='22222222-2222-3333-4444-555555555555'


class Catalogue:
    def __init__(self):
        self.artist=dict(artistName='Test',foreignArtistId=ARTIST)
        self.album=dict(artist=self.artist,title='Album',foreignAlbumId=ALBUM)
        self.writes=[]
        self.artists=[]
        self.exclusions=[]

    def get(self, route, **params):
        return {'artist/lookup':[self.artist], 'album/lookup':[self.album], 'artist':self.artists,
                'importlistexclusion':self.exclusions,
                'rootfolder':[{'path':'/data/music'}], 'qualityprofile':[dict(id=4,name='Test')],
                'metadataprofile':[dict(id=7,name='Alles')],
                'album':[dict(id=1,title='Album')],'trackfile':[dict(id=2,path='/data/music/Original/song.flac')],
                'track':[dict(title='Song',albumId=1,trackFileId=2,duration=120000)]}[route]

    def call(self, route, data):
        self.writes.append((route,data))
        return dict(data,id=11)

    def check_idle(self):
        return True


class Discovery(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ctx=dict(root=Path(tmp.name),seal=lambda text:'sealed:'+text,
                      unseal=lambda value:value[7:],media_allowed=lambda:True)
        with music22.database(self.ctx) as db:
            db.put('config',dict(enabled=True,recommendations=True,playlist=True))

    def invoke(self, action, **data):
        return music22.handle('discovery_'+action,data,self.ctx)

    def test_explicit_config_no_secrets_in_view_and_no_token_retarget(self):
        result=self.invoke('save',source='plex',url='http://plex',scope='5',key='test-token')
        self.assertNotIn('test-token',str(result))
        with self.assertRaises(ValueError):
            self.invoke('save',source='plex',url='http://other',scope='5')
        result=self.invoke('save',source='plex',forget=True)
        self.assertFalse(result['sources']['plex']['configured'])

    def test_no_fetch_without_drive_permission(self):
        self.invoke('save',source='lastfm',key='user-token')
        self.ctx['media_allowed']=lambda:False
        with patch.object(discovery,'request') as remote, self.assertRaises(ValueError):
            self.invoke('fetch',source='lastfm',query='Test')
        remote.assert_not_called()

    def test_adapters_accept_only_bounded_candidate_metadata(self):
        row=dict(title='Song',artist='Test',album='Album',id=7,token='must-not-leak')
        fixtures={
            'lastfm':{'similarartists':{'artist':[dict(name='Test')]}},
            'listenbrainz':{'playlist':{'track':[dict(title='Song',creator='Test')]}},
            'spotify':{'items':[{'item':dict(name='Song',id='A',type='track',artists=[dict(name='Test')])}]},
            'deezer':{'data':[dict(title='Song',artist=dict(name='Test'),album=dict(title='Album'),id=7)]},
            'discogs':{'results':[dict(title='Test - Album',id=7)]},
            'youtube':{'items':[dict(snippet=dict(title='Song',channelTitle='Test'),id=dict(videoId='A'))]},
            'plex':{'MediaContainer':{'Metadata':[dict(title='Song',type='track',ratingKey='7')]}},
            'tautulli':{'response':{'data':{'data':[dict(user_id='5',media_type='track',title='Song')]}}},
            'jellyfin':{'Items':[dict(Type='Audio',Name='Song',UserData=dict(Played=True),Id='x')]},
            'subsonic':{'subsonic-response':{'status':'ok','similarSongs2':{'song':[row]}}},
            'qdrant':{'result':{'points':[dict(id=7,payload=row)]}},
            'sonarr':[row],'radarr':[row],
            'slskd':[dict(directories=[dict(files=[dict(filename='User/Album/Song.mp3')])])],
            'web':{'items':[row,row]},
            'triple':dict(data=dict(searchAlbums=dict(edges=[dict(node=dict(row,artistNames='Artist'))]))),
            'dabmusic':dict(albums=[row]),
            'invidious':[dict(row,type='playlist',playlistId='a',author='Artist')],
            'streamrip':dict(data=[row]),
            'lucida':dict(results=dict(success=True,results=dict(albums=[dict(row,artists=[dict(name='Artist')])]))),
        }
        self.assertEqual(set(fixtures),set(discovery.SOURCES))
        for name,value in fixtures.items():
            with self.subTest(name=name), patch.object(discovery,'request',return_value=value):
                self.invoke('save',source=name,key='test-token',url='http://local',scope='DE' if name in ('triple','lucida') else '5')
                query={'listenbrainz':ARTIST,'qdrant':'[1,2.4]'}.get(name,'Song')
                out=self.invoke('fetch',source=name,query=query)
                self.assertEqual(len(out['rows']),1)
                self.assertNotIn('must-not-leak',str(out))
                self.assertNotIn('test-token',str(out))

    def test_cannot_add_without_confirmation_or_replay(self):
        api=Catalogue()
        args=dict(kind='album',term='Album',id=ALBUM,metadata=7,quality=4)
        with patch.object(discovery,'Lidarr',return_value=api):
            with self.assertRaises(ValueError):
                self.invoke('add',**args)
            preview=self.invoke('preview',**args)
            self.assertTrue(preview['newArtist'])
            self.assertEqual(api.writes,[])
            api.album['title']='New'
            with self.assertRaises(ValueError):
                self.invoke('add',key=preview['key'],**args)
            self.assertEqual(api.writes,[])
            api.album['title']='Album'
            self.invoke('add',key=preview['key'],**args)
            self.assertFalse(api.writes[0][1]['monitored'])
            self.assertFalse(api.writes[0][1]['addOptions']['searchForNewAlbum'])
            with self.assertRaises(ValueError):
                self.invoke('add',key=preview['key'],**args)
            self.assertEqual(len(api.writes),1)

    def test_existing_artist_native_profiles_and_import_exclusions(self):
        api=Catalogue()
        args=dict(kind='album',term='Album',id=ALBUM)
        api.artists=[dict(api.artist,id=7,qualityProfileId=2,metadataProfileId=3,path='/data/music/Test')]
        with patch.object(discovery,'Lidarr',return_value=api):
            preview=self.invoke('preview',**args)
            self.assertFalse(preview['newArtist'])
            artist=preview['body']['artist']
            self.assertEqual((artist['qualityProfileId'],artist['metadataProfileId'],artist['rootFolderPath']),
                             (2,3,'/data/music'))
            for excluded in [ALBUM,ARTIST]:
                api.exclusions=[dict(foreignId=excluded)]
                with self.assertRaisesRegex(ValueError,'ausgeschlossen'):
                    self.invoke('add',key=preview['key'],**args)
            self.assertEqual(api.writes,[])

    def test_extended_provider_modes(self):
        song=dict(title='Song',artist='Artist',album='Album',id=7)
        fixtures={
            'lastfm':{'albums':('getTopAlbums',{'topalbums':{'album':[dict(name='Album',artist=dict(name='Artist'))]}})},
            'spotify':{kind:('/v1/search',{kind+'s':{'items':[dict(type=kind,id='ID',name='A',artists=[dict(name='Artist')])]}})
                       for kind in ('album','artist','track')},
            'youtube':{'playlist':('playlistItems',{'items':[dict(snippet=dict(title='Song',
                        videoOwnerChannelTitle='Artist',resourceId=dict(videoId='A')))]})},
            'subsonic':{'playlist':('getPlaylist',{'subsonic-response':{'status':'ok','playlist':{'entry':[song]}}}),
                        'search':('search3',{'subsonic-response':{'status':'ok','searchResult3':{'song':[song]}}})},
            'deezer':{'album':('/search/album',dict(data=[dict(title='Album',artist=dict(name='Artist'),id=4)])),
                      'artist':('/search/artist',dict(data=[dict(name='Artist',id=4)])),
                      'playlist':('/playlist/7/tracks',dict(data=[dict(title='Song',artist=dict(name='Artist'),album=dict(title='Album'),id=4)]))},
            'slskd':{'responses':('/responses',[dict(username='private',files=[dict(filename='private/Album/Song.mp3')])])},
        }
        for kind in ('album','artist','track'):
            group='top'+kind+'s'
            data={group:{kind:[dict(name='A',artist=dict(name='Artist'))]}}
            fixtures['lastfm']['top_'+kind+'s']=('user.get'+group,data)
        fixtures['youtube']['all']=('/youtube/v3/search',dict(items=[dict(id={'videoId':'a'},snippet=dict(title='Title',channelTitle='Artist'))]))
        for field in ('album','artist'):
            fixtures['subsonic'][field]=('/rest/search3.view',{'subsonic-response':{'status':'ok','searchResult3':{field:[dict(name='Name',artist='Artist',id=7)]}}})
        fixtures['spotify']['lists']=('/v1/users/7/playlists',dict(items=[dict(id='L',name='List')]))
        playlists=dict(playlists=[dict(playlist=dict(identifier='https://listenbrainz.org/playlist/'+ALBUM,title='Test'))])
        fixtures['listenbrainz']={
            'lists':('/playlists',playlists), 'created':('/createdfor',playlists),
            'suggested':('/recommendations',playlists),
            'recommendations':('/cf/recommendation/',dict(payload=dict(mbids=[dict(recording_mbid=ARTIST)]))),
            'artists':('/artists',dict(payload=dict(artists=[dict(artist_name='Artist')]))),
            'releases':('/releases',dict(payload=dict(releases=[dict(artist_name='Artist',release_name='Album')]))),
            'release-groups':('/release-groups',dict(payload=dict(release_groups=[dict(artist_name='Artist',release_group_name='Album')]))),
        }
        for mode in ('daily-jams','weekly-jams','weekly-exploration','weekly-new','monthly-exploration'):
            extension={'https://musicbrainz.org/doc/jspf#playlist':
                       dict(additional_metadata=dict(algorithm_metadata=dict(source_patch=mode)))}
            fixtures['listenbrainz'][mode]=('/playlist/'+ALBUM,dict(
                playlists=[dict(playlist=dict(identifier='https://listenbrainz.org/playlist/'+ALBUM,extension=extension))],
                playlist=dict(track=[dict(title='Song',creator='Artist')])))
        fixtures['triple']={'track':('amazon-music/search',dict(data=dict(searchTracks=dict(edges=[dict(node=dict(
                   song,album=dict(title='Album'),artistNames='Artist'))]))))}
        fixtures['dabmusic']={'all':('/api/search',dict(tracks=[song]))}
        fixtures['invidious']={'list':('/playlists/7',dict(title='Album',videos=[dict(song,videoId='id')])),
                              'video':('/api/v1/search',[dict(song,type='video',videoId='id')])}
        fixtures['lucida']={k:('/search',dict(results=dict(success=True,results=dict(
            albums=[dict(song,artists=[dict(name='Artist')])] )))) for k in ('deezer','amazon','soundcloud','qobuz','tidal','yandex')}
        fixtures['streamrip']={}
        for kind in ('album','track'):
            row=dict(song,is_album=True,artist={'name':'Artist'})
            for provider,route,content in [
                ('deezer','api.deezer.com',dict(data=[row])),
                ('tidal','openapi.tidal.com',dict(data=[{'id':1}],included=[dict(type=kind+'s',id=1,attributes=row)])),
                ('qobuz','www.qobuz.com',{kind+'s':{'items':[row]}}),
                ('soundcloud','api.soundcloud.com',dict(collection=[row]))]:
                fixtures['streamrip'][provider+'_'+kind]=(route,content)
        for key,modes in discovery.MODES.items():
            self.assertEqual(set(modes),set(fixtures[key]))
            self.invoke('save',source=key,key='my-token',url='http://local',app_id='a',qobuz_access='A',tidal_access='B',soundcloud_access='C',scope='DE' if key in ('triple','lucida') else '')
            for mode,(endpoint,data) in fixtures[key].items():
                with self.subTest(key=key,mode=mode),patch.object(discovery,'request',return_value=data) as remote:
                    reply=self.invoke('fetch',source=key,mode=mode,query=ARTIST if key=='slskd' else '7')
                    self.assertEqual(len(reply['rows']),1)
                    self.assertNotIn('private',str(reply))
                    self.assertNotIn('my-token',str(reply))
                    self.assertIn(endpoint,str(remote.call_args.args[:2]))
                    self.assertIsNone(remote.call_args.args[3])
        with patch.object(discovery,'request') as remote,self.assertRaises(ValueError):
            self.invoke('fetch',source='slskd',mode='responses',query='../search')
        remote.assert_not_called()

    def test_native_search_requires_live_preview_and_budget_and_never_grabs(self):
        api=Catalogue()
        artist=dict(api.artist,id=4,path='/data/music/Test',monitored=True)
        album=dict(api.album,id=7,artistId=4,artist=artist,monitored=True)
        indexer=dict(id=4,name='Provider',implementation='Tubifarry',enableInteractiveSearch=True)
        args=dict(localId=7,id=ALBUM)
        calls=[]
        def get(route,**params):
            calls.append((route,params))
            if route.startswith('wanted/'):
                other=dict(album,artist=dict(artist,path='/other/Test'))
                return dict(records=[album,other],totalRecords=30)
            return {'album/7':album,'indexer':[indexer],'release':[
                dict(indexerId=4,title='Candidate',approved=True,downloadUrl='secret',guid='private'),
                dict(indexerId=8,title='Unknown')]}[route]
        with patch.object(discovery,'Lidarr',return_value=api),patch.object(api,'get',get):
            self.invoke('limits',count=1,seconds=300)
            for kind in ('missing','cutoff'):
                listing=self.invoke('wanted',kind=kind)
                self.assertEqual(len(listing['rows']),1)
                self.assertTrue(listing['more'])
                self.assertEqual(listing['skipped'],1)
            with self.assertRaises(ValueError):
                self.invoke('releases',**args)
            preview=self.invoke('release_preview',**args)
            indexer['name']='Changed'
            with self.assertRaises(ValueError):
                self.invoke('releases',key=preview['key'],**args)
            self.assertNotIn('release',[r for r,p in calls])
            preview=self.invoke('release_preview',**args)
            result=self.invoke('releases',key=preview['key'],**args)
            self.assertEqual(calls[-1],('release',{'albumId':7}))
            self.assertEqual(len(result['rows']),1)
            self.assertNotIn('secret',str(result))
            self.assertNotIn('private',str(result))
            self.assertTrue(result['rows'][0]['approved'])
            with self.assertRaisesRegex(ValueError,'Suchlimit'):
                self.invoke('release_preview',**args)
            self.assertEqual(api.writes,[])

    def test_no_replay_after_uncertain_response(self):
        api=Catalogue()
        args=dict(kind='artist',term='Test',id=ARTIST,metadata=7,quality=4)
        with patch.object(discovery,'Lidarr',return_value=api), patch.object(api,'call',side_effect=TimeoutError) as send:
            preview=self.invoke('preview',**args)
            for _ in range(2):
                with self.assertRaises(ValueError):
                    self.invoke('add',key=preview['key'],**args)
            self.assertEqual(send.call_count,1)

    def test_playlist_excludes_ambiguous_titles_and_foreign_paths(self):
        api=Catalogue()
        api.artists=[dict(artistName='Test',id=3)]
        rows=[dict(title='Song',artist='Test',album='Album',kind='track'),
              dict(title='Song',artist='Test',album='Other',kind='track')]
        result=discovery.m3u(api,music22.DEFAULT,rows)
        self.assertIn('/data/music/Original/song.flac',result['playlist'])
        self.assertEqual(result['count'],1)
        self.assertEqual(len(result['skipped']),1)

    def test_plex_playlist_requires_fresh_selection_and_confirmation(self):
        self.invoke('save',source='plex',url='http://plex',scope='5',key='token')
        posts=[]
        def remote(url,params,headers,body=None,method=None):
            if url.endswith('/playlists'):
                self.assertEqual(method,'POST')
                posts.append(params)
                return {'MediaContainer':dict(Metadata=[dict(title='Mix')])}
            if url.endswith('/'):
                return {'MediaContainer':dict(machineIdentifier='plex-id')}
            return {'MediaContainer':dict(Metadata=[dict(title='Song',type='track',ratingKey='2')])}
        with patch.object(discovery,'request',side_effect=remote):
            result=self.invoke('fetch',source='plex',query='Song')
            args=dict(batch=result['batch'],ids=[result['rows'][0]['id']],title='Mix')
            preview=self.invoke('plex_preview',**args)
            self.assertEqual(posts,[])
            self.invoke('plex_create',key=preview['key'],**args)
            self.assertTrue(posts[0]['uri'].endswith('/library/metadata/2'))
            with self.assertRaises(ValueError):
                self.invoke('plex_create',key=preview['key'],**args)
            self.assertEqual(len(posts),1)

    def test_tubifarry_capability_probe_does_not_leak_api_values(self):
        class Fake:
            def get(self, route):
                if route=='system/status':
                    return dict(appName='Lidarr',version='3.1')
                if route=='metadata/schema':
                    return [dict(implementationName='Tubifarry Lyrics Enhancer')]
                if route=='metadataprovider':
                    return [dict(implementation='MetaMix',enable=True,
                                 fields=[dict(name='discogsKey',value='hidden-test-value')])]
                if route=='metadataprovider/schema':
                    raise RuntimeError('HTTP 404')
                return []
        result=discovery.capabilities(Fake())
        self.assertIn('metadataprovider/schema',result['unknown'])
        self.assertIn('metadata',result['features']['Liedtexte']['available'])
        self.assertEqual(result['features']['Liedtexte']['enabled'],[])
        self.assertIn('metadataprovider',result['features']['MetaMix']['enabled'])
        self.assertNotIn('hidden-test-value',str(result))
