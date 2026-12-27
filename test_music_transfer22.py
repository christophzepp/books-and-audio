"""Contract tests with temporary mounts and fake services, no online media."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import hashlib

import music22
import music_discovery as discovery
import music_transfer22 as t

SEARCH='12345678-2222-3333-4444-555555555555'


class Transfers(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.stage=self.root/'nvme'
        self.stage.mkdir()
        (self.root/'slskd').mkdir()
        self.enterContext(patch.object(music22,'STAGE',self.stage))
        self.enterContext(patch.object(music22,'DOWNLOADS',self.root))
        self.ctx=dict(root=self.root,seal=lambda s:'encrypted'+s,unseal=lambda s:s[9:],media_allowed=lambda:True)
        with music22.database(self.ctx) as db:
            db.put('config',dict(enabled=True,recommendations=True,quiet=0))
        self.api=type('Api',(),{'queue':lambda self:[]})()
        self.raw=b'fake-contents'
        self.sent=[]
        self.title='Audio'
        self.peer=dict(username='Artist',files=[dict(filename='Record\\Audio.mp3',size=len(self.raw))])

    def invoke(self,action,**kw):
        return discovery.handle(action,kw,self.ctx)

    def enable(self,*sources):
        for src in sources:
            self.invoke('save',source=src,url='https://owner',key='test-secret')
        self.invoke('transfer_settings',enabled=list(sources),count=5,seconds=300,mb=1,folder='slskd')

    def select(self,src,data,mode='default'):
        with patch.object(discovery,'request',return_value=data):
            r=self.invoke('fetch',source=src,query=SEARCH,mode=mode)
        return dict(batch=r['batch'],ids=[r['rows'][0]['id']])

    def queue(self,args):
        preview=self.invoke('transfer_preview',**args)
        with self.assertRaises(ValueError):
            self.invoke('transfer_confirm',key=preview['key'],**args)
        result=self.invoke('transfer_confirm',key=preview['key'],authorized=True,**args)
        with self.assertRaises(ValueError):
            self.invoke('transfer_confirm',key=preview['key'],authorized=True,**args)
        return result

    def tick(self):
        with music22.database(self.ctx) as db:
            discovery.transfer_tick(db,self.api,self.ctx)
        return self.invoke('transfer_status')['jobs'][0]

    def stream(self,session,content=None):
        response=session.return_value.__enter__.return_value.get.return_value.__enter__.return_value
        response.status_code=200
        response.headers={'Content-Type':'audio/mpeg'}
        response.iter_content.return_value=[self.raw if content is None else content]

    def test_explicit_owned_files_for_spotify_youtube_and_web(self):
        self.enable('spotify','youtube','web')
        data={'youtube':dict(items=[dict(snippet=dict(title='Audio',channelTitle='Artist'),id=dict(videoId='ID'))]),
              'spotify':dict(items=[dict(item=dict(type='track',name='Audio',artists=[dict(name='Artist')],id='ID'))]),
              'web':dict(items=[dict(title='Audio',id='ID')])}
        for src in data:
            args=self.select(src,data[src])
            manifest=dict(source=src,title='Audio',id='ID',size=len(self.raw),suffix='mp3',
                          sha256=hashlib.sha256(self.raw).hexdigest(),authorized=False)
            with patch.object(t,'request',return_value=manifest),patch.object(t.requests,'Session') as session:
                with self.assertRaises(ValueError):
                    self.invoke('transfer_preview',**args)
                manifest['authorized']=True
                self.queue(args)
                self.ctx['media_allowed']=lambda:False
                self.assertEqual(self.tick()['state'],'queued')
                session.assert_not_called()
                self.ctx['media_allowed']=lambda:True
                self.stream(session)
                job=self.tick()
                self.assertEqual(job['state'],'ready',job)
                sent=session.return_value.__enter__.return_value.get.call_args
                self.assertEqual(sent.args[0],'https://owner/originals/'+src+'/ID.mp3')
                self.assertFalse(sent.kwargs['allow_redirects'])
                self.assertEqual((self.stage/job['entry']/'source.mp3').read_bytes(),self.raw)
        self.assertEqual(len(music22.handle('metadata_list',{},self.ctx)['entries']),3)

    def test_subsonic_changed_original_and_short_body_rejected(self):
        self.enable('subsonic')
        song=dict(title='Audio',id='ID',artist='Artist',suffix='mp3',size=len(self.raw))
        data={'subsonic-response':dict(status='ok',song=song,similarSongs2=dict(song=[song]))}
        with patch.object(t,'request',return_value=data),patch.object(t.requests,'Session') as session:
            args=self.select('subsonic',data)
            j=self.queue(args)
            song['title']='Changed'
            self.assertEqual(self.tick()['state'],'review')
            session.assert_not_called()
            song['title']='Audio'
            self.invoke('transfer_check',id=j['id'])
            self.stream(session,b'short')
            self.assertEqual(self.tick()['state'],'review')
            sent=session.return_value.__enter__.return_value.get.call_args
            self.assertEqual(sent.args[0],'https://owner/rest/download.view')
            self.assertEqual(sent.kwargs['params']['id'],'ID')
            self.assertNotIn('test-secret',str(self.invoke('transfer_status')))
            self.assertEqual(music22.handle('metadata_list',{},self.ctx)['entries'][0]['status'],'interrupted')

    def test_bounded_peer_group_requires_all_limits(self):
        self.enable("slskd")
        self.peer["files"].append(dict(filename="Record\\Another.mp3",size=5))
        with patch.object(discovery,"request",return_value=[self.peer]):
            r=self.invoke("fetch",source="slskd",query=SEARCH,mode="responses")
        args=dict(ids=[row["id"] for row in r["rows"]],batch=r["batch"])
        with patch.object(t,"request",return_value=[self.peer]) as req:
            plan=self.invoke("transfer_group_preview",**args)
            self.assertEqual(len(plan["rows"]),2)
            with self.assertRaises(ValueError):self.invoke("transfer_group_confirm",**args,key=plan["key"],authorized=True)
            self.assertFalse(self.invoke("transfer_status")["jobs"])
            self.invoke("transfer_settings",enabled=["slskd"],count=5,seconds=300,mb=1,folder="slskd",external="https://external",concurrent=2)
            plan=self.invoke("transfer_group_preview",**args)
            with self.assertRaises(ValueError):self.invoke("transfer_group_confirm",**args,key=plan["key"])
            group=self.invoke("transfer_group_confirm",**args,key=plan["key"],authorized=True)
            self.assertEqual(len(group["jobs"]),2)
            self.assertEqual(req.call_count,5)

    def test_slskd_batch_id_and_transfer_checked_without_blind_resend(self):
        self.enable('slskd')
        args=self.select('slskd',[self.peer],'responses')
        def remote(url,params,headers,data=None):
            if url.endswith('/responses'):
                return [self.peer]
            if data:
                self.sent.append(data)
                raise TimeoutError
            job=self.sent[0]
            transfer=dict(self.peer['files'][0],id=SEARCH,username='Artist',batchId=job['id'],
                          state='Completed, Succeeded',bytesTransferred=len(self.raw))
            return dict(job,transfers=[transfer])
        with patch.object(t,'request',side_effect=remote):
            j=self.queue(args)
            self.assertEqual(self.tick()['state'],'review')
            self.assertEqual(self.sent[0]['id'],j['id'])
            folder=self.root/'slskd'/'books-audio'/j['id']
            folder.mkdir(parents=True)
            original=folder/'Audio.mp3'
            original.write_bytes(self.raw)
            self.invoke('transfer_check',id=j['id'])
            ready=self.tick()
            self.assertEqual(ready['state'],'ready',ready)
            self.assertFalse((self.stage/ready['entry']/'source.mp3').samefile(original))
            self.assertEqual(len(self.sent),1)
            import os,time,imports25_files
            with patch.object(imports25_files,"DOWNLOAD_WRITE",self.root),music22.database(self.ctx) as db:
                def action(act,**kw):return t.handle(db,self.api,self.ctx,"empty_"+act,dict(id=j["id"],**kw))
                old=time.time()-90000
                os.utime(folder,(old,old))
                with self.assertRaises(ValueError):action("preview")
                original.unlink()
                os.utime(folder,(old,old))
                plan=action("preview")
                action("confirm",confirm=True,key=plan["key"])
                self.assertFalse(folder.exists())
