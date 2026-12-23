"""Integration contracts without contacting any metadata provider."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

import music22
import music_sources22 as src

ID='11111111-2222-3333-4444-555555555555'


class Providers(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ctx=dict(root=Path(tmp.name),seal=lambda text:'sealed:'+text,
                      unseal=lambda value:value[7:],media_allowed=lambda:True)
        with music22.database(self.ctx) as db:
            db.put('config',dict(enabled=True,recommendations=True,playlist=True,lyrics=True))
        self.job=dict(id='Example')
        self.track=dict(track=2,duration=120000,tags=dict(artist='Artist',album='Album',
                           title='Title',musicbrainz_albumid=ID))
        self.plan=dict(mbid=ID,artist='Artist',album='Album',actions=[self.track])

    def invoke(self,action,**kw):
        return music22.handle('discovery_'+action,kw,self.ctx)

    def test_external_opt_in_scope_and_technical_gates(self):
        with patch.object(src,'download') as call:
            with music22.database(self.ctx) as db:
                self.assertEqual(src.prepare(db,self.ctx,self.job,self.plan),{})
            state=self.invoke('enrichment')
            params=dict(config=dict(lyrics=True,cover=True,limit=1),revision=state['revision'])
            with self.assertRaises(ValueError):
                self.invoke('enrich_save',**params)
            self.invoke('enrich_save',consent=True,**params)
            with music22.database(self.ctx) as db:
                src.prepare(db,dict(self.ctx,media_allowed=lambda:False),self.job,self.plan)
                src.prepare(db,self.ctx,self.job,dict(self.plan,issues=['Unklar']))
                db.config['secret']='Different-profile'
                src.prepare(db,self.ctx,self.job,self.plan)
            call.assert_not_called()

    def test_release_artwork_and_exact_lyrics_only(self):
        self.invoke('enrich_save',consent=True,revision=self.invoke('enrichment')['revision'],
                    config=dict(lyrics=True,cover=True,limit=1))
        reply=dict(artistName='Artist',albumName='Album',trackName='Title',duration=120,plainLyrics='test')
        with patch.object(src,'download',side_effect=[b'image',reply]) as get:
            with music22.database(self.ctx) as db:
                response=src.prepare(db,self.ctx,self.job,self.plan)
            self.assertEqual(response,{'2':{'cover':b'image','lyrics':'test'}})
            self.assertIn(ID,get.call_args_list[0].args[0])
            self.assertNotIn('plainLyrics',str(self.job))
        for changed in [dict(albumName='Live'),dict(duration=115),dict(instrumental=True)]:
            with patch.object(src,'download',return_value=dict(reply,**changed)):
                self.assertIsNone(src.lyric(self.track))

    def test_cover_redirect_does_not_follow_foreign_location(self):
        with patch.object(src.requests,'Session') as session:
            client=session.return_value.__enter__.return_value
            reply=client.get.return_value.__enter__.return_value
            reply.status_code=302
            reply.headers={'Location':'https://example.org/no-redirect'}
            with self.assertRaises(ValueError):
                src.download(src.COVER+'/release/'+ID+'/front-500')
            self.assertEqual(client.get.call_count,1)

    def test_metamix_foreign_ids_never_replace_musicbrainz_ids(self):
        self.invoke('save',source='deezer')
        self.invoke('save',source='discogs',key='test')
        api=Mock()
        api.get.side_effect=lambda route,**kw: ([dict(foreignArtistId=ID,artistName='Artist',id=7)]
                if route=='artist' else [{'title':'Known'}])
        urls=['https://www.discogs.com/artist/123-Link','https://deezer.com/artist/234',
              'https://other.invalid/artist/234']
        def remote(url,params,headers):
            if url.startswith(src.MB):
                return dict(id=ID,relations=[dict(url=dict(resource=u)) for u in urls])
            if url=='https://api.deezer.com/artist/234/albums':
                self.assertNotIn('Authorization',headers)
                return dict(data=[dict(title='Known',id=5)])
            if url=='https://api.discogs.com/artists/123/releases':
                return dict(releases=[dict(role='Main',title='New',id=10)])
            raise AssertionError(url)
        with patch('music_discovery.Lidarr',return_value=api),patch.object(src,'request',side_effect=remote):
            result=self.invoke('metamix',artist=ID)
        self.assertEqual([x['status'] for x in result['rows']],['Titel bereits im Katalog','Mögliche Kataloglücke'])
        api.call.assert_not_called()

    def test_plex_smart_playlist_rechecks_dynamic_rule_and_prevents_replay(self):
        self.invoke('save',source='plex',url='http://plex',scope='7',key='secret')
        sent=[]
        def remote(url,params,headers,method=None):
            if url.endswith('/genre'):
                return {'MediaContainer':dict(Directory=[dict(title='Rock',key='55')])}
            if url.endswith('/'):
                return {'MediaContainer':{'machineIdentifier':'server'}}
            if url.endswith('/playlists'):
                self.assertEqual(method,'POST')
                sent.append(params)
                return {'MediaContainer':{'Metadata':[dict(smart=True,title='Mix')]}}
            return {'MediaContainer':{'Metadata':[dict(type='track',title='Song',ratingKey=3,librarySectionID=7)]}}
        with patch.object(src,'request',side_effect=remote):
            params=dict(title='Mix',genre='Rock',limit=10)
            preview=self.invoke('smart_preview',**params)
            with self.assertRaises(ValueError):
                self.invoke('smart_create',key=preview['key'],**dict(params,limit=7))
            self.invoke('smart_create',key=preview['key'],**params)
            with self.assertRaises(ValueError):
                self.invoke('smart_create',key=preview['key'],**params)
        self.assertEqual(len(sent),1)
        self.assertIn('genre=55',sent[0]['uri'])
        self.assertEqual(sent[0]['smart'],1)
