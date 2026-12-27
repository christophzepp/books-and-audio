"""Replay the playlist editor, scheduler, and confirmation with network access stubbed."""
from unittest.mock import patch
import time

from test_discovery23_native import Case
import discovery23_playlists as mixes
import music_discovery
import music22


class Playlists(Case):
    def setUp(self):
        super().setUp()
        with music22.database(self.ctx) as db:
            db.put('config',dict(db.config,playlist=True,recommendations=True))
        self.music('save',source='plex',url='http://plex',scope='7',key='test')
        self.music('save',source='lastfm',key='lastfm-key')
        self.music('save',source='qdrant',url='http://qdrant',scope='artists',key='qdrant-key')
        self.cfg=dict(name='Workout',genres=['Hip-Hop'],aliases={'Rap':'Hip Hop'},blocked=['Blocked'],
                      min_artists=2,per_artist=1,sonic=True)
        self.artists=[('One','Rap'), ('Two','Hip_Hop'), ('Three','Rap'), ('Blocked','Rap'),('Extra','Rock')]
        self.remote=self.swap(mixes,'request',side_effect=self.read)
        self.sonic=True
        self.last_calls=0
        self.posts=[]
        self.tracks={}
        self.playlists=[]

    def music(self,action,**kw):
        return music22.handle('discovery_'+action,kw,self.ctx)

    def mix(self,action='list',**kw):
        if action!='list' and 'revision' not in kw:
            kw['revision']=self.mix()['revision']
        return self.invoke('pow_mix_'+action,**kw)

    def save(self,**changes):
        config=self.cfg|changes
        result=self.mix('save',config=config,confirm=True,consent=True)
        return result['rows'][-1]['id']

    def open(self,key):
        self.mix('generate',id=key)
        return self.mix('open',id=key)

    def read(self,url,params,headers,data=None,method=None):
        def media(rows):
            return dict(MediaContainer=dict(Metadata=rows))
        if url.endswith('/points/scroll'):
            self.assertEqual(headers['api-key'],'qdrant-key')
            self.assertNotIn('X-Plex-Token',headers)
            self.assertFalse(data['with_vector'])
            self.assertEqual(data['filter']['must'][0]['key'],'is_monitored_lidarr')
            if 'offset' in data:
                self.assertEqual(data['offset'],42)
                return dict(result=dict(points=[dict(payload=dict(artist_name='Three',genres='Rap',
                                                                    is_monitored_lidarr=True))]))
            return dict(result=dict(points=[dict(payload=dict(artist_name=name,genres=['Rap'],
                                                  is_monitored_lidarr=name=='One')) for name in ('One','Two')],
                                    next_page_offset=42))
        if params.get('method')=='artist.getSimilar':
            self.assertEqual(params['artist'],'One')
            self.assertEqual(params['api_key'],'lastfm-key')
            self.assertNotIn('X-Plex-Token',headers)
            self.last_calls+=1
            return dict(similarartists=dict(artist=[dict(name=x) for x in ('Two','Two','Blocked','Extra','Other')]))
        self.assertEqual(headers['X-Plex-Token'],'test')
        if url.endswith('/nearest'):
            if not self.sonic:
                raise RuntimeError('Unavailable')
            self.assertEqual(params['maxDistance'],.25)
            return media([dict(ratingKey='12'),dict(ratingKey='22'),dict(ratingKey='8888')])
        if url=='http://plex/':
            return dict(MediaContainer=dict(machineIdentifier='media'))
        if url.endswith('/playlists'):
            if method=='POST':
                self.posts.append(params)
                return media([dict(title=params['title'])])
            return media(self.playlists)
        if '/library/metadata/' in url:
            return media([self.tracks[int(k)] for k in url.rsplit('/',1)[1].split(',')])
        self.assertEqual(url,'http://plex/library/sections/7/all')
        if params['type']==8:
            return media([dict(type='artist',ratingKey=i,title=name,Genre=[dict(tag=g)])
                          for i,(name,g) in enumerate(self.artists,1)])
        key=int(params['artist'])
        rows=[dict(type='track',ratingKey=key*10+i,grandparentRatingKey=key,
                title='Title '+str(i),grandparentTitle=self.artists[key-1][0],parentTitle='Album',
                librarySectionID=7) for i in [1,2]]
        self.tracks.update({r['ratingKey']:r for r in rows})
        return media(rows+[rows[0],dict(rows[0],ratingKey=1234,librarySectionID=1234)])

    def test_named_multiple_templates_aliases_minimum_and_revision(self):
        stale=self.mix()['revision']
        key=self.save()
        self.remote.assert_not_called()
        with self.assertRaises(ValueError):
            self.mix('remove',revision=stale,id=key,confirm=True)
        with self.assertRaises(ValueError):
            self.save(name=' WORKOUT ')
        with self.assertRaises(ValueError):
            self.save(name='Test',hours=0)
        second=self.save(name='Focus',genres=['Rock','Rap'],excluded=['Hip-Hop'])
        self.assertEqual(len(self.mix()['rows']),2)
        with self.assertRaisesRegex(ValueError,'Mindestzahl'):
            self.mix('generate',id=second)
        result=self.open(key)
        self.assertEqual(result['name'],'Workout')
        self.assertEqual([r['ref'] for r in result['rows']],['12','31','22'])
        self.assertFalse(self.posts)
        self.assertFalse(self.last_calls)
        self.sonic=False
        result=self.open(key)
        self.assertEqual([r['ref'] for r in result['rows']],['11','31','21'])
        self.assertIn('Keine Klangdaten',self.mix()['rows'][0]['note'])
        self.mix('remove',id=key,confirm=True)
        self.assertFalse(self.posts)
        with self.assertRaises(ValueError):
            self.music('plex_preview',ids=[result['rows'][0]['id']],batch=result['batch'],title='Test')

    def test_seed_requires_consent_and_no_genre_minimum_for_seed(self):
        cfg=self.cfg|dict(genres=[],seed='One')
        with self.assertRaises(ValueError):
            self.mix('save',config=cfg)
        with self.assertRaises(ValueError):
            self.save(seed='One')
        self.remote.assert_not_called()
        key=self.save(**cfg)
        result=self.open(key)
        self.assertEqual([r['artist'] for r in result['rows']],['One','Two','Extra'])
        self.assertEqual(self.last_calls,1)
        self.assertNotIn('lastfm-key',str(result))
        other=self.save(name='Profile',seed='Missing',genres=[])
        with self.assertRaises(ValueError):
            self.mix('generate',id=other)
        self.assertEqual(self.last_calls,1)
        self.music('save',source='lastfm',key='changed')
        self.assertFalse(self.mix()['rows'][0]['valid'])
        self.assertIsNone(self.mix()['rows'][0]['config'])
        with self.assertRaises(ValueError):
            self.mix('open',id=key)
        with self.assertRaises(ValueError):
            self.music('plex_preview',ids=[result['rows'][0]['id']],batch=result['batch'],title='Title')

    def test_lidarr_monitored_only_duplicate_and_protected_artists(self):
        self.api.get=lambda path:[dict(artistName=name,monitored=name!='Two',tags=[8] if name=='Blocked' else [],
                                        genres=[genre]) for name,genre in self.artists]
        key=self.save(catalogue='lidarr',blocked=[])
        self.assertEqual([r['artist'] for r in self.open(key)['rows']],['One','Three'])
        self.artists.append(('one','Rock'))
        with self.assertRaises(ValueError):
            self.mix('generate',id=key)

    def test_qdrant_read_only_and_bounded_schedule(self):
        with self.assertRaises(ValueError):
            self.mix('save',config=self.cfg|dict(scheduled=True))
        key=self.save(catalogue='qdrant',scheduled=True)
        self.ctx['media_allowed']=lambda:False
        self.assertFalse(self.tick())
        with self.assertRaises(ValueError):
            self.mix('generate',id=key)
        self.remote.assert_not_called()
        self.ctx['media_allowed']=lambda:True
        self.assertTrue(self.tick())
        self.assertFalse(self.tick())
        rows=self.mix('open',id=key)['rows']
        self.assertEqual([r['artist'] for r in rows],['One','Three'])
        self.remote.side_effect=TimeoutError('secret')
        with patch.object(time,'time',return_value=time.time()+90000):
            self.assertTrue(self.tick())
            self.assertFalse(self.tick())
        status=self.mix()['rows'][0]['note']
        self.assertIn('bleibt erhalten',status)
        self.assertNotIn('secret',status)
        self.assertEqual(rows,self.mix('open',id=key)['rows'])
        self.assertFalse(self.posts)

    def test_plex_save_only_after_fresh_confirmation_and_name_check(self):
        result=self.open(self.save())
        params=dict(title=result['name'],ids=[r['id'] for r in result['rows']],batch=result['batch'])
        self.swap(music_discovery,'request',side_effect=self.read)
        key=self.music('plex_preview',**params)['key']
        self.playlists=[dict(title=' WorkOUT ')]
        with self.assertRaisesRegex(ValueError,'Namen'):
            self.music('plex_create',key=key,**params)
        self.playlists=[]
        self.tracks[12]['librarySectionID']='6'
        with self.assertRaises(ValueError):
            self.music('plex_create',key=key,**params)
        self.assertFalse(self.posts)
        self.tracks[12]['librarySectionID']='7'
        self.music('plex_create',key=key,**params)
        self.assertEqual(len(self.posts),1)
        with self.assertRaises(ValueError):
            self.music('plex_create',key=key,**params)
        self.assertEqual(len(self.posts),1)


    def test_bulk_rejected_atomically_for_duplicate_or_automatic_entry(self):
        second=dict(name='Rock',genres=['Rock'])
        for bad in (dict(second,name='Workout'),dict(second,scheduled=True),dict(second,genres=[])):
            with self.assertRaises(ValueError):
                self.mix('bulk',configs=[self.cfg,bad],confirm=True)
            self.assertFalse(self.mix()['rows'])
        result=self.mix('bulk',configs=[self.cfg,second])
        self.assertEqual(len(result['rows']),2)
        self.remote.assert_not_called()

    def test_worker_preferences_do_not_orphan_playlists_or_interrupt_unrelated_selection(self):
        first=self.save(name='Genre')
        second=self.save(name='Mixed')
        with music22.database(self.ctx) as db:
            db.put('config',dict(db.config,interval=900,max_mb=200))
        selection=self.open(first)
        self.mix('generate',id=second)
        self.swap(music_discovery,'request',side_effect=self.read)
        preview=self.music('plex_preview',ids=[selection['rows'][0]['id']],batch=selection['batch'],title='Mix')
        self.assertEqual(preview['count'],1)
        self.assertFalse(self.posts)
