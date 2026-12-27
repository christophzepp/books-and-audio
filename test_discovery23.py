"""Offline contracts for Powarr and Tubifarry in the real SQLite and music dispatch paths."""
import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

import discovery23 as scheduler
import discovery23_powarr as powarr
import discovery23_tubifarry as tubi
from music_audio import digest
import music22
import music_care as care
import music_discovery

A = '11111111-2222-3333-4444-555555555555'
B = '22222222-2222-3333-4444-555555555555'


class Lidarr:
    def __init__(self):
        self.items = [dict(id=10,artistId=5,title='Released',foreignAlbumId=B,monitored=True,
                      releaseDate='2022-01-01',statistics=dict(trackFileCount=1,totalTrackCount=2),
                      artist=dict(id=5,artistName='Artist',foreignArtistId=A,
                                  path='/data/music/Artist',monitored=True,tags=[]))]
        self.running, self.exclusions, self.commands, self.reads = [], [], [], []
        self.fail = False

    def get(self, route, **kwargs):
        self.reads.append(route)
        if route=='system/status':
            return dict(appName='Lidarr',version='3.0')
        if route=='artist':
            return [self.items[0]['artist']]
        if route=='importlistexclusion':
            return self.exclusions
        if route in ('wanted/missing','wanted/cutoff'):
            return dict(totalRecords=len(self.items),records=self.items)
        if route=='album/10':
            return copy.deepcopy(self.items[0])
        if route in ('indexer','indexer/schema'):
            raise RuntimeError('No indexer')
        return []

    def queue(self):
        return self.running

    def call(self, route, data):
        self.commands.append((route,data))
        if self.fail:
            raise OSError('secret')
        return dict(id=19,status='queued')

    def check_idle(self):
        return True


class Discovery23(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ctx=dict(root=Path(tmp.name), seal=lambda v:'sealed:'+v,
                      unseal=lambda v:v[7:], media_allowed=lambda:True)
        with music22.database(self.ctx) as db:
            cfg=dict(enabled=True, gate_confirmed=True, sole_owner=True,
                     playlist=True, recommendations=True, url='http://lidarr',secret='sealed:supersecret',
                     protected_tags=[5])
            db.put('config',cfg)
            db.put('tested',digest(music22.DEFAULT|cfg))
            db.put('auto',True)
        self.api=Lidarr()
        stub=patch.object(music_discovery,'Lidarr',return_value=self.api)
        stub.start()
        self.addCleanup(stub.stop)

    def invoke(self, action, **data):
        return music22.handle('discovery_plus_'+action,data,self.ctx)

    def setplan(self, checked=False, **fields):
        s=self.invoke('state')
        return self.invoke('save',revision=s['revision'],confirm=True,checked=checked,
                           plan=s['plan']|dict(enabled=True)|fields)

    def tick(self):
        with music22.database(self.ctx) as db:
            return music_discovery.transfer_tick(db, self.api, self.ctx)

    def test_idle_without_consent(self):
        self.assertFalse(self.invoke('state')['plan']['enabled'])
        self.invoke('pow_state')
        self.assertFalse(self.tick())
        self.assertFalse(self.api.reads)
        with music22.database(self.ctx) as db:
            db.put('tested',None)
        with self.assertRaises(ValueError):
            self.setplan()

    def test_optional_task_obeys_pause_and_drive(self):
        self.setplan()
        self.ctx['media_allowed']=lambda:False
        self.assertFalse(self.tick())
        with self.assertRaises(ValueError):
            self.invoke('preview')
        self.ctx['media_allowed']=lambda:True
        with music22.database(self.ctx) as db:
            db.put('auto',False)
        self.assertFalse(self.tick())
        self.assertFalse(self.api.reads)

    def test_search_bidirectional_quota_and_cooldown(self):
        self.setplan(minutes=5)
        self.assertEqual(self.invoke('preview')['rows'][0]['kind'],'partial')
        self.assertFalse(self.api.commands)
        self.assertTrue(self.tick())
        self.assertEqual(self.api.commands,[('command',dict(name='AlbumSearch',albumIds=[10]))])
        self.assertFalse(self.tick())
        with patch.object(scheduler.time,'time',return_value=self.invoke('state')['last']['at']+4500):
            self.assertTrue(self.tick())
            self.assertEqual(len(self.api.commands),1)
        with music22.database(self.ctx) as db:
            self.assertEqual(db.get('discovery-searches')[0]['id'],B)

    def test_stale_plan_and_invalid_inputs(self):
        before=self.invoke('state')
        self.setplan(minutes=30)
        with self.assertRaises(ValueError):
            self.invoke('save',plan=before['plan'],revision=before['revision'])
        for changes in (dict(minutes=1),dict(count=True),dict(cache='off'),dict(partial=False,missing=False)):
            with self.assertRaises(ValueError):
                self.setplan(**changes)

    def test_queue_exclusions_and_tags_without_plugins(self):
        self.setplan()
        self.api.exclusions=[dict(foreignId=A)]
        self.assertFalse(self.invoke('preview')['rows'])
        self.api.exclusions=[]
        self.api.running=[dict(albumId=10)]
        self.assertFalse(self.invoke('preview')['rows'])
        self.api.running=[]
        self.api.items[0]['artist']['tags']=[5]
        self.assertFalse(self.invoke('preview')['rows'])
        self.assertFalse(self.api.commands)

    def test_timed_out_search_never_automatically_repeats(self):
        self.setplan()
        self.api.fail=True
        self.tick()
        self.assertTrue(self.invoke('state')['last']['uncertain'])
        self.assertFalse(self.tick())
        self.setplan(enabled=False)
        with self.assertRaises(ValueError):
            self.setplan()
        self.setplan(checked=True)
        self.tick()
        self.assertEqual(len(self.api.commands),1)
        self.assertNotIn('secret',str(self.invoke('state')))

    def test_conversion_rules(self):
        sample=dict(codec='flac',sample=96000,quality=16,
                    rules=[dict(key='flac:24:>48000',value='flac:16:44100')])
        self.assertEqual(self.invoke('tubi_rules',**sample)['rule']['sample'],44100)
        self.assertNotIn('rule',self.invoke('tubi_rules',**sample,tag='no-conversion'))
        self.assertEqual(self.invoke('tubi_rules',**sample,tag='opus-192')['rule']['quality'],192)
        for key,value in (('lossy','flac'),('mp3','flac'),('all:24','aac'),('flac','flac:32:cbr'),
                          ('flac','opus:888'),('flac','flac:16:99999')):
            with self.assertRaises(ValueError):
                tubi.parse(key,value)

    def scoped(self,service):
        cfg=dict(scope='1',tags=['private'],users=[],key='hidden')
        for obj in (patch.object(care,'_profile',return_value=(cfg,'rev')),
                    patch.object(care,'profile_scopes',return_value={service:'rev'})):
            obj.start()
            self.addCleanup(obj.stop)
        return cfg

    def test_jellyfin_weighted_scores_duplicates_and_protection(self):
        cfg=self.scoped('jellyfin')
        item=dict(Name='Track',AlbumId='1',UserData=dict(PlayCount=3),MediaSources=[dict(Size=100)])
        records={'Items':[item,dict(item, UserData={}), dict(Name='Private',Tags=['private'])]}
        with patch.object(care,'api',return_value=records):
            data=self.invoke('pow_library',service='jellyfin',kind='Audio')
            self.assertEqual(len(data['rows']),2)
            self.assertTrue(all(x['duplicate'] and x['series_watched'] for x in data['rows']))
            self.assertNotIn('Private',str(data))
            cfg['users']=['1']
            with self.assertRaises(ValueError):
                self.invoke('pow_library',service='jellyfin',kind='Audio')

    def test_plex_original_weighting(self):
        self.scoped('plex')
        records={'MediaContainer':dict(Metadata=[dict(title='Film',addedAt=10,viewCount=0)])}
        with patch.object(care,'api',return_value=records):
            data=self.invoke('pow_library',service='plex',kind='Movie')
            self.assertEqual(data['rows'][0]['score'],55.)
            with self.assertRaises(ValueError):
                self.invoke('pow_library',service='plex',kind='Movie',weights=powarr.WEIGHTS|dict(max_age_days_reference=0))

    def test_import_music_history_title_protection_and_dual_gate(self):
        self.scoped('lidarr')
        row=dict(title='Artist - Album',downloadId='123',trackedDownloadState='importFailed')
        def read(cfg,service,path,params):
            return {'queue':dict(records=[row]),'history':dict(records=[dict(downloadId='123',albumId=42)]),
                     'album':[dict(id=42,artistName='Artist',title='Album')]}[path.split('/')[-1]]
        self.ctx['ai']=Mock(return_value=dict(ok=True,reason='Ok',candidate_id='first',confidence=.98))
        with patch.object(care,'api',side_effect=read):
            data=self.invoke('pow_imports',service='lidarr',ai=True)
            self.assertTrue(data['rows'][0]['strong'])
            self.assertNotIn('123',str(self.ctx['ai'].call_args))
            row['title']='Artist - Totally Different'
            self.assertFalse(self.invoke('pow_imports',service='lidarr',ai=True)['rows'][0]['strong'])

    def test_match_episodes_packs_films_books(self):
        opts=powarr.SimpleNamespace(title_weight=.6,number_weight=.4,anime_absolute_numbering=True)
        row=dict(title='Show.S02E07.Finale',series=dict(title='Show'),episode=dict(
            seasonNumber=2,episodeNumber=7,title='Finale'),downloadId='id')
        self.assertGreater(powarr.match('sonarr',row,[],[],[row],opts)[1],.8)
        row['title']='Show.S02.Complete'
        self.assertIn('S02',powarr.match('sonarr',row,[],[],[row],opts)[0])
        row['title']='Film.2021.1080p'
        self.assertEqual(powarr.match('radarr',row,[dict(title='Film',year=2020)],[],[],opts)[1],0)
        row['title']='Author - Book'
        self.assertGreater(powarr.match('readarr',row,[dict(title='Book',authorName='Author',id=1)],
                                        [],[],opts)[1],.7)

    def test_artist_discovery_feedback_and_cache(self):
        for source in ('lastfm','deezer'):
            music22.handle('discovery_save',dict(source=source,key='exampletoken'),self.ctx)
        def lastfm(url,args,headers):
            if 'deezer' in url:
                return dict(data=[dict(id=3,name='Seed' if 'search' in url else 'Tip')])
            if args['method']=='artist.getInfo':
                return dict(artist=dict(tags=dict(tag=[dict(name='Soul')]),stats=dict(listeners='200')))
            return dict(similarartists=dict(artist=[dict(name='Tip',match='.85'),dict(name='Artist',match='1')]))
        with patch.object(powarr,'request',side_effect=lastfm) as read:
            with self.assertRaises(ValueError):
                self.invoke('pow_radio',seeds=['Seed'])
            read.assert_not_called()
            query=dict(seeds=['Seed'],consent=True,deezer=True)
            batch=self.invoke('pow_radio',**query)
            self.assertEqual(len(batch['rows']),1)
            rec=batch['rows'][0]
            self.assertEqual(rec['bucket'],'close')
            self.assertEqual(len(rec['sources']),2)
            self.assertNotIn('exampletoken',str(batch))
            count=read.call_count
            self.invoke('pow_vote',batch=batch['batch'],id=rec['id'],value='more')
            second=self.invoke('pow_radio',**query)
            self.assertGreater(second['rows'][0]['score'],rec['score'])
            self.assertEqual(read.call_count,count)
            with self.assertRaises(ValueError):
                self.invoke('pow_vote',batch=batch['batch'],id=rec['id'],value='known')
            self.invoke('pow_vote',batch=second['batch'],id=rec['id'],value='known')
            self.assertFalse(self.invoke('pow_radio',**query)['rows'])

    def test_sonarr_upgrade_candidates_by_show(self):
        self.scoped('sonarr')
        ep=dict(seriesId=1,series=dict(title='Show',monitored=True),episodeFile=dict(
            size=120,quality=dict(quality=dict(name='SD'))))
        source=dict(totalRecords=3, records=[ep,ep,dict(ep,tags=['private'])])
        with patch.object(powarr.catalogue,'api',return_value=source):
            result=self.invoke('pow_upgrades',service='sonarr')
        self.assertEqual(result['rows'],[dict(title='Show',episodes=2,quality='SD',size=240,id=1,year=None,monitored=True)])

    def test_named_library_rules_strict_validation_and_stale_changes(self):
        self.scoped('plex')
        settings=self.invoke('pow_state')['filters']
        rule=dict(name='Alt',match='all',conditions=[dict(field='title',op='contains',value='show'),
                 dict(field='days_in_library',op='gt',value=5)])
        saved=self.invoke('pow_rule_save',revision=settings['revision'],rule=rule)
        with self.assertRaises(ValueError):
            self.invoke('pow_rule_save',revision=settings['revision'],rule=rule)
        records={'MediaContainer':dict(Metadata=[dict(title='The Show',addedAt=10),dict(title='Show'),
                                                    dict(title='Film',addedAt=10)])}
        ident=saved['rules'][0]['id']
        with patch.object(care,'api',return_value=records):
            data=self.invoke('pow_library',service='plex',kind='Movie',rule=ident)
            self.assertEqual(len(data['rows']),1)
            self.assertEqual(data['rows'][0]['title'],'The Show')
        rule['conditions'][0]['field']='notAField'
        with self.assertRaises(ValueError):
            self.invoke('pow_rule_save',revision=saved['revision'],rule=rule)
        self.assertEqual(self.invoke('pow_rule_delete',id=ident,revision=saved['revision'])['rules'],[])

    def test_plex_template_and_aliases_exclude_artists_and_deduplicate(self):
        music22.handle('discovery_save',dict(source='plex',url='http://plex',scope='7',key='test-token'),self.ctx)
        track=dict(type='track',ratingKey=1,title='Song',grandparentTitle='Added',librarySectionID=7)
        def read(url,params,headers):
            if url.endswith('/genre'):
                return {'MediaContainer':dict(Directory=[dict(title='Rap',key='5'),dict(title='Hip_Hop',key=7)])}
            return {'MediaContainer':dict(Metadata=[track,dict(track,ratingKey=2,grandparentTitle='Skip'),
                                                   dict(track,ratingKey=3,librarySectionID=12)])}
        with patch.object(powarr.catalogue,'request',side_effect=read):
            batch=self.invoke('pow_playlist',genres=['Hip-Hop'],aliases={'Rap':'Hip Hop'},blocked=['skip'])
        self.assertEqual([x['artist'] for x in batch['rows']],['Added'])
        with music22.database(self.ctx) as db:
            profile,rows=music_discovery.selection(db,dict(batch=batch['batch'],ids=[batch['rows'][0]['id']]))
            self.assertEqual(profile,'plex')
            self.assertEqual(rows[0]['title'],'Song')

    def test_soundtracks_require_consent_filter_compilations_and_cache(self):
        import discovery23_sources as sources
        music22.handle('discovery_save',dict(source='radarr',url='http://radarr',key='my-token'),self.ctx)
        with patch.object(music_discovery,'request',return_value=[dict(title='A Movie',id=1)]):
            batch=music22.handle('discovery_fetch',dict(source='radarr',query='Movie'),self.ctx)
        args=dict(batch=batch['batch'],ids=[batch['rows'][0]['id']],strong=True)
        group={'id':A,'title':'A Movie OST','primary-type':'Album','secondary-types':['Soundtrack']}
        result={'releases':[{'release-group':group},{'release-group':group},
                            {'release-group':dict(group,id=B,**{'secondary-types':['Soundtrack','Compilation']})}]}
        with patch.object(sources,'request',return_value=result) as remote:
            with self.assertRaises(ValueError):
                music22.handle('discovery_soundtrack',args,self.ctx)
            remote.assert_not_called()
            args['consent']=True
            found=music22.handle('discovery_soundtrack',args,self.ctx)
            self.assertEqual([r['id'] for r in found['rows']],[A])
            self.assertTrue(music22.handle('discovery_soundtrack',args,self.ctx)['cached'])
            remote.assert_called_once()
            self.assertNotIn('my-token',str(remote.call_args))

    def test_slskd_explicit_search_limit_and_censored_results(self):
        import discovery23_sources as sources
        music22.handle('discovery_save',dict(source='slskd',url='http://slskd',key='my-token'),self.ctx)
        p=dict(term='Free Example',files=100,peers=10,maxQueue=10,minRate=0,tracks=1,seconds=10)
        def read(url,params,headers,data=None):
            if data:
                self.assertEqual(data['searchTimeout'],10000)
                return dict(id=data['id'])
            song=dict(size=8000,filename='private/song.flac')
            response=dict(username='private',files=[song,dict(song,filename='hidden.mp3',isLocked=True),
                                                    dict(song,filename='bad.exe')])
            return dict(id=url.split('/')[-1],searchText=p['term'],isComplete=True,responses=[response])
        with patch.object(sources,'request',side_effect=read) as remote:
            with self.assertRaises(ValueError):
                self.invoke('peer_start',**p)
            remote.assert_not_called()
            item=self.invoke('peer_start',consent=True,**p)
            with self.assertRaises(ValueError):
                self.invoke('peer_start',consent=True,**p)
            found=self.invoke('peer_results',id=item['id'])
            self.assertEqual(remote.call_count,2)
            self.assertNotIn('private',str(found))
            self.assertNotIn('my-token',str(found))
            self.assertEqual([r['title'] for r in found['rows']],['song.flac'])

    def test_locked_results_filtered_and_rechecked_before_download(self):
        import music_transfer22 as transfer
        music22.handle('discovery_save',dict(source='slskd',url='http://slskd',key='test'),self.ctx)
        song=dict(size=8000,filename='record/song.mp3')
        peers=[dict(username='peer',files=[song,dict(song,filename='locked.mp3',isLocked=True)])]
        with patch.object(music_discovery,'request',return_value=peers):
            results=music22.handle('discovery_fetch',dict(source='slskd',query=A,mode='responses'),self.ctx)
        self.assertEqual(len(results['rows']),1)
        row=results['rows'][0]
        self.assertEqual(row['title'],'song.mp3')
        profile=dict(url='http://slskd',secret='sealed:test')
        with patch.object(transfer,'request',return_value=peers):
            self.assertEqual(transfer.descriptor(row,'slskd',A,profile,self.ctx)['size'],8000)
            song['isLocked']=True
            with self.assertRaises(ValueError):
                transfer.descriptor(row,'slskd',A,profile,self.ctx)

    def test_recording_is_not_an_album_and_requires_consent(self):
        music22.handle('discovery_save',dict(source='listenbrainz'),self.ctx)
        with patch.object(music_discovery,'request',return_value=dict(payload=dict(mbids=[dict(recording_mbid=A)]))):
            batch=music22.handle('discovery_fetch',dict(source='listenbrainz',mode='recommendations',query='a'),self.ctx)
        self.assertEqual(batch['rows'][0]['kind'],'recording')
        args=dict(batch=batch['batch'],ids=[batch['rows'][0]['id']])
        body={'id':A,'artist-credit':[dict(name='Music')],'title':'Demo','releases':[dict(title='LP')]}
        with patch.object(music_discovery,'request',return_value=body) as remote:
            with self.assertRaises(ValueError):
                music22.handle('discovery_recording',args,self.ctx)
            remote.assert_not_called()
            self.assertEqual(music22.handle('discovery_recording',dict(args,consent=True),self.ctx)['albums'],['LP'])
