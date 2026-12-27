"""Offline proof of service identity, import scope, revalidation and independent receipts."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import discovery23_manual as manual
import music_care as care
import music22


class ImportTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ctx=dict(root=Path(tmp.name), seal=lambda v:'sealed:'+v,
                      unseal=lambda v:v[7:], media_allowed=lambda:True)
        self.service='radarr'
        self.verified=False
        self.row=dict(id=14, title='Movie 2020', movieId=4, status='completed',
                      trackedDownloadState='importFailed',downloadId='abc',outputPath='/downloads/job')
        self.files=[dict(movieId=4,path='/downloads/job/film.mkv',quality=dict(quality=dict(id=2)),size=100)]
        self.target=dict(title='Movie',year=2020,id=4,path='/library/movie',monitored=True)
        self.episode=dict(id=3,seriesId=4,title='Episode',monitored=True)
        self.root='/library'
        self.events=[]
        self.auth()
        for module in (care,manual):
            binding=patch.object(module,'api',side_effect=self.read)
            binding.start()
            self.addCleanup(binding.stop)
        submit=patch.object(manual,'request',return_value=dict(name='ManualImport',id=8,status='queued'))
        self.writer=submit.start()
        self.addCleanup(submit.stop)

    def auth(self):
        care.configure(self.ctx,dict(service=self.service,key='secret',url='http://arr',tags=['75']))

    def read(self,cfg,service,path,params=None):
        self.assertEqual(service,self.service)
        endpoint=path.split('/',3)[-1]
        if endpoint=='manualimport':
            self.assertEqual(params,{'filterExistingFiles':'true','downloadId':'abc'})
        data={'movie':[self.target], 'movie/4':dict(self.target,hasFile=self.verified),
              'series/4':self.target,'episode/3':dict(self.episode,hasFile=self.verified),
              'author/4':self.target, 'book/3':dict(id=3,authorId=4,title='Book',monitored=True),
              'book':[dict(id=3,authorId=4,title='Book',monitored=True)], 'bookfile':[],
              'queue':dict(records=[self.row],totalRecords=1), 'system/status':dict(appName=self.service.title()),
              'manualimport':self.files,'rootfolder':[dict(path=self.root)], 'command':[],
              'command/8':dict(name='ManualImport',status='completed',id=8),
              'history':dict(records=self.events)}
        return data[endpoint]

    def call(self,action,**kw):
        return music22.handle('discovery_plus_pow_'+action,kw,self.ctx)

    def allow(self,root='/downloads'):
        profile=self.call('manual_settings')['profiles'][self.service]
        return self.call('manual_allow',service=self.service,root=root,
                         active=True,confirm=True,revision=profile['revision'])

    def selection(self):
        result=self.call('imports',service=self.service)
        return dict(entry=result['rows'][0]['entry'],service=self.service)

    def preview(self):
        val=self.selection()
        d=self.call('manual_preview',**val)
        return dict(val,key=d['key'],confirm=True)

    def test_explicit_scope_and_verified_copy(self):
        item=self.selection()
        with self.assertRaises(ValueError):
            self.call('manual_preview',**item)
        self.allow()
        args=self.preview()
        result=self.call('manual_copy',**args)
        self.assertNotIn('secret',str(result))
        self.assertEqual(result['history'][0]['status'],'Eingereicht')
        body=self.writer.call_args.kwargs['data']
        self.assertEqual(body['importMode'],'copy')
        self.assertFalse(body['replaceExistingFiles'])
        self.assertEqual(body['files'][0]['movieId'],4)
        with self.assertRaises(ValueError):
            self.call('manual_copy',**args)
        self.writer.assert_called_once()
        key=result['history'][0]['key']
        with self.assertRaises(ValueError):
            self.call('manual_verify',key=key)
        self.events=[dict(eventType='downloadFolderImported',downloadId='abc',movieId=4,date='2099-01-01T00:00:00Z')]
        with self.assertRaises(ValueError):
            self.call('manual_verify',key=key)
        self.verified=True
        self.assertEqual(self.call('manual_verify',key=key)['history'][0]['status'],'Bestätigt')

    def test_disabled_outside_window(self):
        self.allow()
        args=self.preview()
        self.ctx['media_allowed']=lambda:False
        with self.assertRaises(ValueError):
            self.call('manual_copy',**args)
        self.writer.assert_not_called()

    def test_unconfirmed_timeout_does_not_repeat(self):
        self.allow()
        self.writer.side_effect=OSError('secret')
        args=self.preview()
        self.assertEqual(self.call('manual_copy',**args)['history'][0]['status'],'Unbestätigt')
        with self.assertRaises(ValueError):
            self.preview()
        self.writer.assert_called_once()

    def test_refuse_library_overlap_and_unsafe_inputs(self):
        for bad in ('/','/data','../music','/downloads/../music'):
            with self.assertRaises(ValueError):
                self.allow(bad)
        self.allow()
        for bad in ('/library/movie/file.mkv','/downloads/../movie/file.mkv',
                    '/downloads/else/file.mkv','/downloads/job/archive.scr'):
            self.files[0]['path']=bad
            with self.assertRaises(ValueError):
                self.preview()
        self.files[0]['path']='/downloads/job/file.mkv'
        self.root='/downloads/library'
        with self.assertRaises(ValueError):
            self.preview()
        self.writer.assert_not_called()

    def test_changed_files_targets_tags_or_profile_stop_writes(self):
        self.allow()
        args=self.preview()
        self.files[0]['size']=130
        with self.assertRaises(ValueError):
            self.call('manual_copy',**args)
        self.files[0]['size']=100
        self.target['tags']=[75]
        with self.assertRaises(ValueError):
            self.call('manual_copy',**args)
        self.target['tags']=[]
        self.verified=True
        with self.assertRaises(ValueError):
            self.call('manual_copy',**args)
        self.verified=False
        old=care.public(self.ctx)['profiles'][self.service]
        care.configure(self.ctx,dict(service=self.service,url='http://arr2',revision=old['revision'],key='other'))
        self.assertFalse(self.call('manual_settings')['profiles'][self.service]['active'])
        with self.assertRaises(ValueError):
            self.call('manual_copy',**args)
        self.writer.assert_not_called()

    def test_sonarr_approved_missing_episode_only(self):
        self.service='sonarr'
        self.auth()
        self.allow()
        self.row.update(seriesId=4,episodeId=3,series=self.target,episode=self.episode,title='Movie.S01E03.Episode')
        self.files[0].update(seriesId=4,episodeIds=[3])
        self.files.append(dict(path='/downloads/job/covered.mkv',rejections=[dict(reason='Not an upgrade for existing episode file')]))
        args=self.preview()
        self.call('manual_copy',**args)
        body=self.writer.call_args.kwargs['data']
        self.assertEqual(len(body['files']),1)
        self.assertEqual(body['files'][0]['episodeIds'],[3])

    def test_readarr_never_imports_unmonitored_entries(self):
        self.service='readarr'
        self.auth()
        self.allow()
        self.row.update(authorId=4,bookId=3,title='Author - Book')
        self.files[0].update(authorId=4,bookId=3,path='/downloads/job/book.epub')
        args=self.preview()
        self.target['monitored']=False
        with self.assertRaises(ValueError):
            self.call('manual_copy',**args)
        self.target['monitored']=True
        self.call('manual_copy',**args)
        self.assertEqual(self.writer.call_args.kwargs['data']['files'][0]['bookId'],3)
