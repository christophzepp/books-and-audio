import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import series22 as s
import series22_import as imports
import series22_rules as rules
import series22_worker as worker
from test_series_listenarr import NativeAPI


class Rules(unittest.TestCase):
    def setUp(self):
        self.book = dict(series='Reihe', seriesNumber='7', title='Titel', season=1)

    def test_staffel_alias_and_optional_components(self):
        self.assertEqual(str(rules.render(self.book, {})), '/audio-dramas/Reihe/Staffel 01/Folge 007 - Titel')
        r = rules.rule(dict(name='Name', aliases=['Reihe'], folder='Sonderpfad', edition='Lesung 2',
                            template='{Reihe}/[Staffel {Staffel:02}/]{Nr:04} {Titel} {Format} {Jahr}'))
        for nr, label in [('7,40', '0007.4'), ('7-8', '0007-0008')]:
            result = rules.render(dict(self.book, seriesNumber=nr, season=None, format='MP3', year=1984), {'rules':[r]})
            self.assertEqual(str(result), '/audio-dramas/Sonderpfad/'+label+' Titel MP3 1984 (Lesung 2)')
        with self.assertRaises(s.n.Defer):
            rules.render(dict(self.book,seriesAsin='B'),{'rules':[dict(r,id='A')]})

    def test_unknown_special_and_unsafe_layouts(self):
        for nr in [None,'','3.2.1','x','7-2','1/2']:
            with self.assertRaises(s.n.Defer):
                rules.render(dict(self.book,seriesNumber=nr),{})
        with self.assertRaises(s.n.Defer):
            rules.render(dict(self.book,title='Sonderfolge'),{})
        self.assertIn('Sonderfolge - Titel',str(rules.render(self.book,{},dict(mode='special'))))
        for bad in ['{Reihe}/../{Nr}{Titel}', '{Reihe}/.{Nr}{Titel}', '{Reihe}/{Titel.__class__}{Nr}',
                    '{Reihe}/{Staffel}/{Titel}{Nr}', 'X/{Nr}{Titel}', '{Reihe}/{Nr:999}{Titel}']:
            with self.assertRaises(ValueError):
                rules.template(bad)

    def test_chapter_separation_and_gaps(self):
        tree={'CD1/01.mp3':False,'CD2/01.mp3':False,'cover.jpg':False}
        self.assertEqual(len(rules.check_chapters(tree, tree)), 2)
        for name in ['CD1/03.mp3','CD1/01 Anhang.mp3','CD2/01.flac','.service','CD1/.temp']:
            with self.assertRaises(s.n.Defer):
                rules.check_chapters({**tree,name:False},{**tree,name:False})
        with self.assertRaises(s.n.Defer):
            rules.check_chapters(tree,{'CD1/01.mp3'})


class SeriesWorker(unittest.TestCase):
    def setUp(self):
        self.base = tempfile.TemporaryDirectory()
        self.addCleanup(self.base.cleanup)
        self.root=Path(self.base.name)
        self.api=NativeAPI()
        self.media=self.root/'writable'
        self.media.mkdir()
        self.night=True
        self.awake=False
        self.ctx=dict(root=self.root,maintenance=lambda:self.night,media_allowed=lambda:self.night or self.awake)
        for p in (patch.object(s.n,'PENDING',self.root/'offen.json'),patch.object(s.n,'MAINTENANCE_LOCKS',()),
                  patch.dict(s.os.environ,{'SERIES_DRAMA_MOUNT':str(self.media),'SERIES_RMAB_ORIGIN':'',
                                            'SERIES_INTAKE_ROOT':str(self.root/'intake')})):
            p.start()
            self.addCleanup(p.stop)
        self.db=self.enterContext(s.database(self.ctx))

    def status(self, view='all'):
        return s.handle('status',dict(view=view),self.ctx)

    def reconcile(self):
        return worker.reconcile(self.api, self.db, self.ctx)

    def approve(self):
        return s.handle('approve',dict(approval=self.status()['approval']),self.ctx)

    def test_resumable_inventory_bulk_approval_night_and_leftovers(self):
        old=self.media/'Autor'/'Serie'
        old.mkdir(parents=True)
        (old/'reste.nfo').write_text('kept')
        self.night=False
        self.awake=True
        self.assertEqual(self.reconcile()['checked'],0)
        self.assertEqual(self.status()['counts'],{'pending':1})
        self.assertEqual(self.api.calls,[('library',None,None)])
        self.night=True
        self.assertEqual(self.reconcile()['moved'],0)
        self.assertEqual(self.status()['counts'],{'preview':1})
        self.approve()
        self.night=False
        self.assertEqual(self.reconcile()['moved'],0)
        self.night=True
        self.assertEqual(self.reconcile()['moved'],1)
        self.assertTrue((old/'reste.nfo').is_file())
        self.assertTrue(self.status()['entries'][0]['leftovers'][0]['path'].endswith('reste.nfo'))
        self.reconcile()
        self.api.calls.clear()
        for _ in range(100):
            self.reconcile()
            self.status()
        self.assertEqual(self.api.calls,[('library',None,None)]*100)

    def test_approval_is_invalidated_by_later_catalog_change(self):
        self.reconcile()
        self.approve()
        original=self.api.call
        def changed(route,*args,**kw):
            value=original(route,*args,**kw)
            if route=='library/7':
                value['files'][0]['size']=567
            return value
        self.api.call=changed
        self.assertEqual(self.reconcile()['moved'],0)
        self.assertIn('geändert', self.status()['entries'][0]['reason'])

    def test_complete_catalogue_seasons_one_affected_episode_only(self):
        # 42 series, three seasons each, ten episodes per season.
        library={}
        for i in range(1260):
            show=i//30
            season=(i//10)%3+1
            nr=i%10+1
            row=dict(self.api.row(),id=i+100,title=f"Titel {i}",series=f"Reihe {show}",
                     season=season,seriesNumber=str(nr),authors=[f"Autor {i%13}"],asin=f"test{i}")
            row['basePath']=str(rules.render(row,{}))
            library[str(row['id'])]=row
        before=self.api.call
        details=[]
        def fake(route, body=None, query=None):
            if route=='library':
                return list(library.values())
            if route.startswith('library/'):
                key=route.split('/')[1]
                row=library[key]
                details.append(key)
                return dict(row,files=[dict(id=row['id'],size=100,durationSeconds=10,
                                            path=row['basePath']+'/01.mp3')])
            if route=='filesystem/browse':
                path=query['path']
                return dict(currentPath=path,items=[dict(path=path+'/01.mp3',name='01.mp3',isDirectory=False)])
            return before(route,body,query)
        self.api.call=fake
        s.put(self.db,'config',dict(s.DEFAULTS,limit=500))
        for _ in range(10):
            result=self.reconcile()
            self.assertEqual(result['moved'],0)
            if not result['more']:
                break
        self.assertEqual(len(details),1260)
        self.assertEqual(self.status()['counts'],{'aligned':1260})
        details.clear()
        self.assertEqual(self.reconcile()['checked'],0)
        library['122']['updatedAt']='new'
        self.assertEqual(self.reconcile()['checked'],1)
        self.assertEqual(details,['122'])

    def test_all_unresolved_cases_appear_and_decisions_are_reversible(self):
        row=self.api.row()
        self.api.extra=[dict(row,id=i,series='Reihe '+str(i),basePath='/audio-dramas/Autor/Reihe '+str(i)+'/Titel',
                             seriesNumber=None) for i in range(100,110)]
        self.api.extra.extend(dict(row,id=i,series='Reihe '+str(i),basePath='/audio-dramas/Fremd/'+str(i))
                              for i in range(200,206))
        self.assertEqual(self.reconcile()['conflicts'],16)
        self.assertEqual(self.status('issues')['total'],16)
        item=self.status('issues')['entries'][0]
        request=dict(id=item['id'],stamp=item['stamp'],mode='keep')
        proposal=s.handle('propose',request,self.ctx)
        self.assertEqual(proposal['target'],item['source'])
        s.handle('decide',dict(request,token=proposal['token']),self.ctx)
        decision=self.status('decisions')['entries'][0]
        self.assertEqual(decision['decision']['mode'],'keep')
        s.handle('undo',dict(id=item['id'],stamp=decision['stamp']),self.ctx)
        self.assertEqual(self.status('decisions')['total'],0)

    def test_catalogue_collision_and_conflicting_ids_block_only_affected_titles(self):
        self.api.extra=[dict(self.api.row(),id=11,fileCount=0,basePath='/audio-dramas/Else/Serie/Titel')]
        self.assertGreater(self.reconcile()['conflicts'],0)
        self.assertFalse(any(name=='filesystem/browse' for name,_,_ in self.api.calls))

    def test_rules_and_proposals_conflict_on_stale_confirmation(self):
        self.reconcile()
        current=self.status()
        config=copy.deepcopy(current['config'])
        config['rules']=[dict(name='Serie',season='1')]
        payload=dict(config=config,version=0)
        s.handle('configure',payload,self.ctx)
        with self.assertRaises(ValueError):
            s.handle('configure',payload,self.ctx)
        with self.assertRaises(ValueError):
            s.handle('approve',dict(approval=current['approval']),self.ctx)

    def test_new_titles_run_only_when_disks_are_known_awake(self):
        s.put(self.db,'baseline',True)
        s.put(self.db,'config',dict(s.DEFAULTS,quiet=0))
        self.night=False
        self.assertEqual(self.reconcile()['moved'],0)
        self.assertEqual([x[0] for x in self.api.calls],['library'])
        self.awake=True
        self.assertEqual(self.reconcile()['moved'],1)

    def test_native_custom_prefix_and_changed_or_mixed_roots(self):
        from series_arr import resolve
        config=copy.deepcopy(s.DEFAULTS)
        for source in s.ARR:
            config['sources'][source]['prefix']='/transfer/'+source
        s.handle('configure',dict(config=config,version=0),self.ctx)
        archive=s.ImportQueue(self.root)
        for source in s.ARR:
            prefix=config['sources'][source]['prefix']
            track=dict(id=4,path=prefix+'/Autor/Lied.mp3',size=42,bookId=5)
            event=dict(eventType='Download',book=dict(id=5),author=dict(id=6),bookFiles=[track])
            records={'book/5':dict(id=5,authorId=6,title='Titel'),
                     'series':[dict(id=1,title='Reihe',links=[dict(bookId=5,seriesId=1,position=3)])],
                     'bookfile':[track]}
            with patch.dict(s.os.environ,{'SERIES_'+source.upper()+'_ORIGIN':'http://private'}):
                job=imports.from_webhook(self.ctx,source,event)
                self.assertEqual(job['sender_prefix'],prefix)
                self.assertEqual(resolve(job,lambda route,params:records[route])[0],'Autor')
                archive.enqueue(job)
                other=dict(track,path=prefix+'-anders/Autor/Lied.mp3')
                with self.assertRaises(ValueError):
                    imports.from_webhook(self.ctx,source,dict(event,bookFiles=[track,other]))
                records['bookfile']=[other]
                with self.assertRaises(s.n.Defer):
                    resolve(job,lambda route,params:records[route])
            config['sources'][source]['prefix']+='/neu'
        s.handle('configure',dict(config=config,version=1),self.ctx)
        with patch('series_arr.lookup',side_effect=AssertionError('changed path')):
            imports.dispatch(archive,self.db,self.ctx,dict(moved=0,conflicts=0))
        self.assertEqual(archive.conflicts(),len(s.ARR))

    def test_internal_error_requires_completed_catalogue_for_recovery(self):
        messages=[]
        ctx=dict(self.ctx,notify=lambda key,body,level:messages.append((key,level)))
        with patch.object(s,'INSTANCE',(None,s.ImportQueue(self.root),None)), \
             patch.object(s.legacy,'STATE',self.root), patch.object(s.legacy,'options',return_value=(True,3600)), \
             patch.object(s,'process',side_effect=[RuntimeError(),dict(status='waiting'),dict(status='completed')]) as run:
            s.tick(ctx)
            s.tick(ctx)
            self.assertEqual(run.call_count,1)
            s.put(self.db,'wake',True)
            s.tick(ctx)
            self.assertEqual(messages,[('series22.organizer','critical')])
            s.put(self.db,'wake',True)
            s.tick(ctx)
            self.assertEqual(messages[-1],('series22.organizer','recovered'))

    def test_external_copy_honours_scope_and_idempotent_queue(self):
        config=copy.deepcopy(s.DEFAULTS)
        config['quiet']=0
        config['sources']['tidarr']=dict(prefix='/tidarr/radio',mode='active',intake='external')
        s.handle('configure',dict(config=config,version=0),self.ctx)
        task=dict(requestId='Import23',state='completed',target='audio-dramas',
                  files=['/tidarr/radio/Autor/Serie/7 - Titel/01.mp3'])
        self.assertIsNone(imports.from_webhook(self.ctx,'tidarr',dict(task,target='music')))
        receipt=imports.from_webhook(self.ctx,'tidarr',task)
        archive=s.ImportQueue(self.root)
        archive.enqueue(receipt)
        archive.enqueue(receipt)
        self.assertEqual(len(archive.queued()),1)
        original=self.root/'intake'/'tidarr'/'Autor'/'Serie'/'7 - Titel'/'01.mp3'
        original.parent.mkdir(parents=True)
        original.write_bytes(b'cd'*500)
        result=dict(moved=0,conflicts=0)
        self.night=False
        imports.dispatch(archive,self.db,self.ctx,result)
        self.assertEqual(list(self.media.iterdir()),[])
        self.night=True
        imports.dispatch(archive,self.db,self.ctx,result)
        dest=self.media/'Serie'/'Folge 007 - Titel'/'01.mp3'
        self.assertEqual(result['moved'],1)
        self.assertEqual(dest.read_bytes(),original.read_bytes())
        self.assertFalse(dest.samefile(original))
        self.assertEqual(archive.queued(),[])

    def test_library_assignment_and_changed_hearing_progress(self):
        from series22_library import Library
        original=Library()
        original.add('Audiobookshelf',[(s.n.exact_path(self.api.old),(False,40))])
        after=Library()
        after.add('Audiobookshelf',[(s.n.exact_path(self.api.new),(False,0))])
        with patch.object(worker.media_library,'load',return_value=original):
            self.reconcile()
            self.approve()
            self.assertEqual(self.reconcile()['moved'],1)
        self.assertEqual(self.status()['counts'],{'verifying':1})
        with patch.object(worker.media_library,'load',return_value=after):
            self.assertEqual(self.reconcile()['conflicts'],1)
        self.assertIn('Hörstände',self.status()['entries'][0]['reason'])
        self.assertEqual(sum(r[0]=='library/7/move' for r in self.api.calls),1)

    def test_volume_journal_migration_and_manual_recheck(self):
        (self.root/'listenarr-conflicts.json').write_text('{"7":{"reason":"Ziel belegt"}}')
        self.assertEqual(self.reconcile()['conflicts'],1)
        item=self.status()['entries'][0]
        self.assertEqual(item['reason'],'Ziel belegt')
        s.handle('retry',dict(id=item['id'], stamp=item['stamp']),self.ctx)
        self.assertEqual(self.reconcile()['checked'],1)
        self.assertEqual(self.status()['counts'],{'preview':1})

    def test_no_reinventory_for_unrelated_rule_edit(self):
        self.api.path=self.api.new
        self.reconcile()
        cfg=copy.deepcopy(s.DEFAULTS)
        cfg['rules']=[dict(name='Andere Serie',season='1')]
        s.handle('configure',dict(version=0,config=cfg),self.ctx)
        self.assertEqual(self.reconcile()['checked'],0)

    def split_case(self):
        config=copy.deepcopy(s.DEFAULTS)
        config['quiet']=0
        config['sources']['local']['mode']='active'
        s.handle('configure',dict(config=config,version=0),self.ctx)
        path='Eine Reihe/7 - Titel'
        folder=self.media/'.series-import'/'local'/'Autor'/path
        folder.mkdir(parents=True)
        for name in ['01.mp3','01.flac','cover.jpg','eintrag.nfo']:
            (folder/name).write_bytes((name+'-original').encode())
        prefix='/audio-dramas/.series-import/local/Autor/'+path+'/'
        receipt=imports.from_webhook(self.ctx,'local',dict(requestId='A',state='completed',
            target='audio-dramas',files=[prefix+'01.mp3',prefix+'01.flac']))
        archive=s.ImportQueue(self.root)
        key=archive.enqueue(receipt)
        imports.dispatch(archive,self.db,self.ctx,dict(moved=0,conflicts=0))
        row=self.status('issues')['entries'][0]
        self.assertIn('Gemischte',row['reason'])
        args=dict(id=key,stamp=row['stamp'])
        detail=s.handle('detail',args,self.ctx)
        self.assertTrue(detail['canSplit'])
        args['parts']=[dict(id=v['id'],number='6' if v['format']=='mp3' else '7',
                            title='Titel',edition=v['format'].upper()) for v in detail['variants']]
        args['art']=True
        return folder,archive,args

    def test_mixed_edition_split_keeps_originals_and_unknown_sidecars(self):
        folder,archive,args=self.split_case()
        preview=s.handle('splitPreview',args,self.ctx)
        self.assertEqual(len(preview['targets']),2)
        self.assertEqual(len(preview['leftovers']),1)
        with self.assertRaises(ValueError):
            s.handle('splitConfirm',dict(args,art=False,token=preview['token']),self.ctx)
        s.handle('splitConfirm',dict(args,token=preview['token']),self.ctx)
        result=dict(moved=0,conflicts=0)
        self.awake=True
        self.night=False
        imports.dispatch(archive,self.db,self.ctx,result)
        self.assertEqual(result['moved'],0)
        self.night=True
        imports.dispatch(archive,self.db,self.ctx,result)
        self.assertEqual(result['moved'],1)
        mp3=self.media/'Eine Reihe'/'Folge 006 - Titel (MP3)'
        flac=self.media/'Eine Reihe'/'Folge 007 - Titel (FLAC)'
        self.assertEqual((mp3/'01.mp3').read_bytes(),(folder/'01.mp3').read_bytes())
        self.assertFalse((mp3/'01.mp3').samefile(folder/'01.mp3'))
        self.assertFalse((flac/'01.mp3').exists())
        self.assertTrue((flac/'01.flac').exists())
        self.assertTrue((flac/'cover.jpg').exists())
        self.assertFalse((flac/'eintrag.nfo').exists())
        self.assertEqual(len(list(folder.iterdir())),4)
        self.assertEqual(archive.queued(),[])

    def test_split_preflights_all_targets_and_never_uses_changed_source(self):
        folder,archive,args=self.split_case()
        preview=s.handle('splitPreview',args,self.ctx)
        s.handle('splitConfirm',dict(args,token=preview['token']),self.ctx)
        (folder/'01.mp3').write_bytes(b'changed')
        imports.dispatch(archive,self.db,self.ctx,dict(moved=0,conflicts=0))
        self.assertFalse((self.media/'Eine Reihe').exists())
        self.assertIn('geändert',self.status('issues')['entries'][0]['reason'])

    def test_disallow_duplicate_or_missing_groups_in_split(self):
        _,_,args=self.split_case()
        args['parts']=[args['parts'][0]]*2
        with self.assertRaises(ValueError):
            s.handle('splitPreview',args,self.ctx)

    def test_no_catalogue_or_disk_when_disabled_and_no_disk_when_host_unverified(self):
        standby=dict(self.ctx,maintenance=lambda:False,media_allowed=lambda:False)
        with patch.object(s,'INSTANCE',(None,s.ImportQueue(self.root),None)), \
             patch.object(s.legacy,'STATE',self.root), patch.object(s.legacy,'options',return_value=(False,3600)), \
             patch.object(s,'process',side_effect=AssertionError('worker must not run')):
            s.tick(standby)
        with patch.object(s.n,'folder_tree',side_effect=AssertionError('media accessed')):
            self.assertEqual(worker.reconcile(self.api,self.db,standby)['checked'],0)
            self.status()

    def test_external_only_deployment_never_skips_later_native_inventory(self):
        archive=s.ImportQueue(self.root)
        with patch.dict(s.os.environ,{'LISTENARR_ORIGIN':''}):
            s.process(self.ctx,self.db,archive)
            self.assertTrue(self.status()['baseline'])
        with patch.dict(s.os.environ,{'LISTENARR_ORIGIN':'http://listenarr'}):
            self.assertFalse(self.status()['baseline'])
            self.assertEqual(self.reconcile()['moved'],0)
            self.assertEqual(self.status()['counts'],{'preview':1})

    def test_quiet_period_uses_nvme_instead_of_polling_media(self):
        config=copy.deepcopy(s.DEFAULTS)
        config['sources']['local']['mode']='active'
        s.handle('configure',dict(config=config,version=0),self.ctx)
        path='Autor/Eine Reihe/7 - Titel'
        folder=self.media/'.series-import'/'local'/path
        folder.mkdir(parents=True)
        (folder/'01.mp3').write_bytes(b'original')
        event=dict(requestId='A',state='completed',target='audio-dramas',
                   files=['/audio-dramas/.series-import/local/'+path+'/01.mp3'])
        archive=s.ImportQueue(self.root)
        archive.enqueue(imports.from_webhook(self.ctx,'local',event))
        result=dict(moved=0,conflicts=0)
        imports.dispatch(archive,self.db,self.ctx,result)
        self.assertEqual(result['checked'],1)
        with patch.object(imports.os,'open',side_effect=AssertionError('premature media access')):
            imports.dispatch(archive,self.db,self.ctx,result)
        self.assertEqual(result['checked'],1)
        self.assertEqual(self.status()['counts'],{'pending':1})

    def test_split_approval_never_survives_rule_change(self):
        folder,archive,args=self.split_case()
        preview=s.handle('splitPreview',args,self.ctx)
        s.handle('splitConfirm',dict(args,token=preview['token']),self.ctx)
        status=self.status()
        cfg=status['config']
        cfg['rules']=[dict(name='Eine Reihe',folder='Test')]
        s.handle('configure',dict(config=cfg,version=status['version']),self.ctx)
        imports.dispatch(archive,self.db,self.ctx,dict(moved=0,conflicts=0))
        self.assertFalse((self.media/'Test').exists())
        self.assertEqual(self.status()['counts'],{'conflict':1})

    def test_interrupted_move_resumes_at_night_respecting_disabled_cleanup(self):
        old=self.media/'Autor'/'Serie'
        old.mkdir(parents=True)
        self.api.path=self.api.new
        s.put(self.db,'config',dict(s.DEFAULTS,cleanup=False))
        s.n.save_pending(7,self.api.old,self.api.new,{'01.mp3':(42,100,10)},{'01.mp3':False})
        s.n.remember_job_id(7,self.api.old,self.api.new,'11111111-1111-1111-1111-111111111111')
        self.awake=True
        self.night=False
        self.assertEqual(self.reconcile()['status'],'waiting')
        self.assertFalse(self.api.calls)
        self.night=True
        self.assertEqual(self.reconcile()['moved'],1)
        self.assertTrue(old.is_dir())
        self.assertFalse(s.n.PENDING.exists())
        self.assertFalse(any(c[0]=='library/7/move' for c in self.api.calls))
