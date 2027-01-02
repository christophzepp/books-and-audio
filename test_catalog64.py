import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch,Mock
import json

import catalog64 as c
from music_audio import Review
from operations22 import Operations
from cryptography.fernet import Fernet


class Catalog(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve()
        self.path=self.root/'TV'/'S03E08.mkv'
        self.path.parent.mkdir()
        self.path.write_bytes(b'film')
        self.db=Operations(root=self.root/'db',key=Fernet.generate_key())
        self.ctx=dict(media_allowed=lambda:True)
        self.enterContext(patch.dict(os.environ,BA_VIDEO_ROOTS63=str(self.root),
                                     BA_VIDEO_WRITES63=json.dumps({str(self.root):str(self.root)})))
        self.parent=dict(id=9,title='TV',path=str(self.path.parent))
        self.episode=dict(id=2,tvdbId=12,seasonNumber=3,episodeNumber=8,
                          episodeFile=dict(id=10,path=str(self.path)),title='Episode')
        self.row=dict(Id='1'*32,Type='Episode',Name='Episode',Path=str(self.path),ProviderIds=dict(Tvdb='12'),
                      ParentIndexNumber=3,IndexNumber=8,MediaStreams=[dict(Type='Audio',Language='ger')])
        self.arr=Mock(kind='episode',signature='arr')
        self.arr.name='sonarr'
        self.arr.call.side_effect=lambda route,*a:[self.parent] if route=='series' else (
            self.parent if route=='series/9' else [self.episode])
        self.jf=Mock(signature='jf',write=True,user=None)
        self.enterContext(patch.object(c,'services',return_value={'sonarr':self.arr,'jellyfin':self.jf}))
        self.jelly_rows=c.jelly_rows
        self.enterContext(patch.object(c,'jelly_rows',return_value=([self.row],True)))
        self.enterContext(patch.object(c,'jelly_item',return_value=self.row))

    def test_overrides_and_host_lock(self):
        opts=dict(master='arr',master_episode='nfo',master_movie='inherit')
        self.assertEqual(c.master(opts,'episode'),'nfo')
        self.assertEqual(c.master(opts,'movie'),'arr')
        self.assertEqual(c.scan(self.db,self.ctx,opts)[0]['action'],'review')
        with patch.dict(os.environ,BA_VIDEO_MASTER_EPISODE='jellyfin'):
            self.assertEqual(c.master(opts,'episode'),'jellyfin')
        with self.assertRaises(Review):
            c.master(dict(opts,master_episode='other'),'episode')

    def test_readback_resolves_only_corrected_findings(self):
        opts={'allow_refresh':True}
        found=c.scan(self.db,self.ctx,opts)
        self.db.put('problems68.ledger',{'items':{str(i):dict(item=x,area='catalog',state='review')
                                                   for i,x in enumerate(found)}})
        c.execute(self.db,self.ctx,opts,found[0])
        updated=c.scan(self.db,self.ctx,dict(opts,subtitles='es'))
        self.assertEqual([x['key'] for x in updated if x.get('state')=='resolved'],[found[0]['key']])
        self.row['MediaStreams'].append(dict(Type='Subtitle',Language='deu'))
        self.assertTrue(all(x['state']=='resolved' for x in c.scan(self.db,self.ctx,opts)))
        self.row['ProviderIds']['Tvdb']='88'
        self.assertFalse(any(x.get('state')=='resolved' for x in c.scan(self.db,self.ctx,opts)))

    def test_shared_path_blocks_before_and_after_proposal(self):
        item=c.scan(self.db,self.ctx,{})[0]
        self.arr.call.side_effect=lambda route,*a:[self.parent] if route=='series' else (
            self.parent if route=='series/9' else [self.episode,dict(self.episode,id=3,episodeNumber=9)])
        self.assertEqual(c.scan(self.db,self.ctx,{'limit':1})[0]['evidence']['check'],'shared')
        with self.assertRaises(Review):
            c.execute(self.db,self.ctx,{'allow_refresh':True},item)
        self.assertFalse(self.path.with_suffix('.nfo').exists())

    def test_large_series_pages_and_repeated_pages(self):
        series={'Items':[dict(Id='folder',Path=self.parent['path'])]}
        page=lambda i:dict(Items=[dict(self.row,Id=str(i))],TotalRecordCount=2)
        self.jf.call.side_effect=[series,page(1),page(2),series,page(1),page(1)]
        rows,complete=self.jelly_rows(self.jf,self.parent,True,{})
        self.assertTrue(complete)
        self.assertEqual([x['Id'] for x in rows],['1','2'])
        self.assertEqual(self.jf.call.call_args.args[1]['startIndex'],1)
        self.assertEqual(self.jelly_rows(self.jf,self.parent,True,{}),([],False))

    def test_scan_and_repair(self):
        opts={'allow_refresh':True}
        found=c.scan(self.db,self.ctx,opts)
        self.assertEqual([x['action'] for x in found],['refresh','bazarr'])
        self.assertEqual(c.execute(self.db,self.ctx,opts,found[0])['state'],'waiting')
        self.assertEqual(c.nfo(self.path)[0].findtext('season'),'3')
        self.assertEqual(c.execute(self.db,self.ctx,opts,found[0])['state'],'resolved')
        self.assertEqual(self.jf.call.call_count,1)
        self.assertNotIn('UserData',str(self.jf.call.call_args))

    def test_provider_conflict_never_autowrites(self):
        self.row['ProviderIds']['Tvdb']='11'
        self.assertEqual(c.scan(self.db,self.ctx,{})[0]['action'],'review')
        self.assertFalse(self.path.with_suffix('.nfo').exists())

    def test_wrong_episode_and_backup(self):
        path=self.path.with_suffix('.nfo')
        raw=b'<episodedetails><title>Episode</title><season>3</season><episode>9</episode><plot>abc</plot></episodedetails>'
        path.write_bytes(raw)
        found=c.scan(self.db,self.ctx,{})[0]
        self.assertEqual(found['action'],'refresh')
        c.execute(self.db,self.ctx,{'allow_refresh':True},found)
        meta,_=c.nfo(self.path)
        self.assertEqual(meta.findtext('episode'),'8')
        self.assertEqual(meta.findtext('plot'),'abc')
        self.assertEqual(next(self.path.parent.glob('*.bak')).read_bytes(),raw)

    def test_bazarr_checks_exact_series_and_language(self):
        api=Mock()
        api.call.return_value={'data':[dict(sonarrEpisodeId=2,sonarrSeriesId=9,missing_subtitles=[dict(code2='de')])]}
        ref=dict(service='sonarr',parent=9,target=2,language='de')
        with self.assertRaises(Review):
            c.bazarr(api,dict(ref,parent=10))
        c.bazarr(api,ref)
        self.assertEqual(api.call.call_args.kwargs['method'],'PATCH')

    def test_ambiguous_and_empty(self):
        self.path.unlink()
        with patch.object(c,'jelly_rows',return_value=([self.row,self.row],True)):
            found=c.scan(self.db,self.ctx,{})
        self.assertEqual([x['evidence']['check'] for x in found],['empty','ambiguous'])
