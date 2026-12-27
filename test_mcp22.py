"""MCP scopes, proposal queue and actual HTTP lifecycle on an isolated loopback port."""
import http.client
from http.server import HTTPServer
import json
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import ai22
import mcp22


class MCP(unittest.TestCase):
    def test_only_named_instances_may_have_slash_in_result_key(self):
        names = ('etc/passwd', 'private/names', 'lidarr/../file', 'radarr/4k', 'lidarr/music',
                 'whisparr/test', 'lidarr/secret')
        self.assertEqual(mcp22._safe(dict.fromkeys(names, 1)), {'radarr/4k': 1, 'lidarr/music': 1})

    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ctx=dict(root=tmp.name,notify=lambda *a,**k:None,media_allowed=lambda:True,mcp_tools={
            'status':('Status',lambda:dict(status='ok',secret='hidden',sessionToken='hidden')),
            'private':('Private',lambda:dict(status='private'))})

    def state(self):
        return ai22.handle('state',{},self.ctx)['mcp']

    def change(self,action,**kw):
        return ai22.handle('mcp.'+action,dict(revision=self.state()['revision'],**kw),self.ctx)

    def test_token_is_claimed_only_once_across_pollers(self):
        from concurrent.futures import ThreadPoolExecutor
        from cryptography.fernet import Fernet
        from operations22 import Operations
        now=[1000]
        ops=Operations(self.ctx['root'],Fernet.generate_key(),clock=lambda:now[0])
        payload=dict(name='client',allowed=['status'],revision=self.state()['revision'])
        job=ops.submit('ai22','mcp.add',payload)
        self.assertEqual(ops.poll(job)['state'],'queued')
        _,action,data=ops.claim('ai22')
        self.assertEqual(ops.poll(job)['state'],'running')
        issued=ai22.handle(action,data,self.ctx)
        ops.finish(job,issued)
        with ThreadPoolExecutor(max_workers=8) as pool:
            replies=list(pool.map(ops.poll,[job]*12))
        self.assertEqual([r['result'] for r in replies if r['state']=='done'],[issued])
        self.assertEqual(str(replies).count(issued['token']),1)
        self.assertEqual(ops.submit('ai22','mcp.add',payload,job),job)
        self.assertIsNone(ops.claim('ai22'))
        self.assertNotIn(issued['token'],str(ops.poll(job)))
        self.assertNotIn(issued['token'],str(ops.journal()))
        with ops.transaction(False) as con:
            self.assertIsNone(con.execute('SELECT result FROM jobs WHERE id=?',(job,)).fetchone()[0])
        other=ops.submit('ai22','state',{})
        ops.claim('ai22')
        ops.finish(other,{'settings':'ok'})
        self.assertEqual(ops.poll(other)['result'],{'settings':'ok'})
        self.assertEqual(ops.poll(other)['result'],{'settings':'ok'})
        expired=ops.submit('ai22','mcp.add',dict(payload,name='expired'))
        ops.claim('ai22')
        ops.finish(expired,{'token':'expired-secret'})
        now[0]+=121
        self.assertEqual(ops.poll(expired)['state'],'error')
        self.assertNotIn('expired-secret',str(ops.poll(expired)))

    def test_scopes_and_proposals(self):
        initial=self.state()
        self.assertFalse(initial['internal'] or initial['external'])
        with self.assertRaises(ValueError):
            self.change('test',tool='status')
        token=self.change('add',name='assistant',allowed=['status','lidarr.suggest_search'])['token']
        self.assertIsNone(mcp22.authenticate(token,self.ctx))
        self.change('configure',internal=True,allowed=['status'])
        self.assertEqual(self.change('test',tool='status')['result'],{'status':'ok'})
        self.assertIsNone(mcp22.authenticate(token,self.ctx))
        self.change('configure',external=True,internal=False)
        with self.assertRaises(ValueError):
            self.change('test',tool='status')
        account=mcp22.authenticate(token,self.ctx)
        self.assertIsNotNone(account)
        def request(method,**params):
            return mcp22.dispatch(dict(method=method,id=1,jsonrpc='2.0',params=params),account,self.ctx)
        tools=request('tools/list')['result']['tools']
        self.assertEqual(set(r['name'] for r in tools),{'status','lidarr.suggest_search'})
        self.assertIn('error',request('tools/call',name='private'))
        self.assertIn('error',request('tools/call',name='status',arguments={'cmd':'ignored'}))
        self.assertNotIn('hidden',str(request('tools/call',name='status')))
        for _ in range(2):
            self.assertFalse(request('tools/call',name='lidarr.suggest_search',
                                     arguments={'id':73,'reason':'Bitte prüfen'})['result']['isError'])
        pending=mcp22.pending(self.ctx)
        self.assertEqual(len(pending),1)
        self.assertEqual(pending[0]['target'],'73')
        self.change('review',id=pending[0]['id'])
        self.assertFalse(mcp22.pending(self.ctx))
        self.assertNotIn(token,str(self.state()))
        self.change('remove',name='assistant')
        self.assertIsNone(mcp22.authenticate(token,self.ctx))
        self.assertFalse(self.state()['external'])

    def test_central_review_and_dedicated_mcp_share_one_queue(self):
        token=self.change('add',name='assistant',allowed=['lidarr.suggest_search'])['token']
        self.change('configure',external=True)
        account=mcp22.authenticate(token,self.ctx)
        for target in [73,74]:
            params={'name':'lidarr.suggest_search','arguments':{'id':target,'reason':'Bitte prüfen'}}
            result=mcp22.dispatch(dict(method='tools/call',id=target,jsonrpc='2.0',params=params),account,self.ctx)
            self.assertFalse(result['result']['isError'])
        dedicated=self.state()['requests']
        self.assertEqual(len(dedicated),2)
        with patch.object(mcp22,'catalog',side_effect=AssertionError('No service calls during review')):
            central=ai22.handle('list',{},self.ctx)
            self.assertEqual(central,{'requests':dedicated})
            self.assertNotIn(token,str(central))
            choice={'id':dedicated[0]['id'],'decision':'declined'}
            with self.assertRaises(ValueError):
                ai22.handle('mcp.review',dict(choice,decision='execute'),self.ctx)
            self.assertTrue(ai22.handle('mcp.review',choice,self.ctx)['reviewed'])
            with self.assertRaises(ValueError):
                ai22.handle('mcp.review',choice,self.ctx)
        remaining=self.state()
        self.assertEqual(remaining['requests'],dedicated[1:])
        self.assertEqual(remaining['events'][0]['status'],'verworfen')
        self.change('review',id=dedicated[1]['id'])
        self.assertEqual(ai22.handle('list',{},self.ctx),{'requests':[]})
        self.assertEqual(self.state()['events'][0]['status'],'geprüft')

    def test_lidarr_scoped_read_and_key_rotation(self):
        import music22
        self.ctx['unseal']=lambda v:'key'
        with music22.database(self.ctx) as db:
            db.put('config',dict(url='http://lidarr:8686',secret='sealed-one'))
        key=next(k for k in self.state()['catalog'] if k.startswith('lidarr.queue.'))
        self.change('configure',internal=True,allowed=[key])
        with patch('music_lidarr.Lidarr.get',return_value={'records':[dict(title='Album',apiKey='hidden')]}) as get:
            result=self.change('test',tool=key)['result']
            self.assertEqual(result['tracks'],[dict(title='Album')])
            get.assert_called_once_with('queue')
            with music22.database(self.ctx) as db:
                db.put('config',dict(url='http://lidarr:8686',secret='sealed-two'))
            with self.assertRaises(ValueError):
                self.change('test',tool=key)
            get.assert_called_once()

    def test_media_stack_scope_and_sleep_gate(self):
        import music_care
        from cryptography.fernet import Fernet
        c=Fernet(Fernet.generate_key())
        self.ctx.update(seal=lambda s:c.encrypt(s.encode()).decode(),unseal=lambda s:c.decrypt(s.encode()).decode())
        music_care.configure(self.ctx,dict(service='sonarr',url='http://sonarr:8989',key='test-key'))
        tools=self.state()['catalog']
        key=next(k for k in tools if k.startswith('care.sonarr.status.'))
        self.assertFalse(any(k.startswith('care.radarr.') for k in tools))
        self.change('configure',internal=True,allowed=[key])
        with patch('music_care.request',return_value={'appName':'Sonarr','version':'4','secret':'private'}) as get:
            self.ctx['media_allowed']=lambda:False
            with self.assertRaises(ValueError):
                self.change('test',tool=key)
            get.assert_not_called()
            self.ctx['media_allowed']=lambda:True
            reply=self.change('test',tool=key)
            self.assertEqual(reply['result']['tracks'][0]['version'],'4')
            self.assertNotIn('private',str(reply))
            self.assertNotIn('test-key',str(self.state()))
            get.assert_called_once_with('http://sonarr:8989/api/v3/system/status',{}, {'X-Api-Key':'test-key'})

    def test_service_identity_change_requires_new_grants(self):
        scope={'sonarr':'account-1'}
        care=SimpleNamespace(MCP_ACTIONS={'sonarr':{'history':'Verlauf','queue':'Warteschlange'}},
                             profile_scopes=lambda ctx:scope,
                             read_profile=lambda ctx,svc,op:dict(service=svc,status=op,token='filtered'))
        with patch.dict('sys.modules',music_care=care):
            names=self.state()['catalog']
            history=next(k for k in names if k.startswith('care.sonarr.history.'))
            queue=next(k for k in names if k.startswith('care.sonarr.queue.'))
            token=self.change('add',name='care',allowed=[history])['token']
            self.change('configure',external=True,internal=True,allowed=[history])
            self.assertEqual(self.change('test',tool=history)['result'],dict(service='sonarr',status='history'))
            account=mcp22.authenticate(token,self.ctx)
            request=dict(jsonrpc='2.0',id=4,method='tools/call',params=dict(name=history))
            self.assertIn('result',mcp22.dispatch(request,account,self.ctx))
            self.assertNotIn('filtered',str(mcp22.dispatch(request,account,self.ctx)))
            with self.assertRaises(ValueError):
                self.change('test',tool=queue)
            scope['sonarr']='account-2'
            self.assertIn('error',mcp22.dispatch(request,account,self.ctx))
            with self.assertRaises(ValueError):
                self.change('test',tool=history)

    def test_http_disabled_lifecycle_authorization_and_origin(self):
        def loopback(addr,handler):
            return HTTPServer(('127.0.0.1',0),handler)
        with patch('socket.getfqdn',return_value='localhost'), patch.object(mcp22,'HTTPServer',side_effect=loopback):
            mcp22.tick(self.ctx)
            self.assertIsNone(mcp22._server)
            token=self.change('add',name='client',allowed=['status'])['token']
            self.change('configure',external=True)
            mcp22.tick(self.ctx)
            try:
                def post(method='initialize',auth=token,headers=None):
                    conn=http.client.HTTPConnection('127.0.0.1',mcp22._server.server_port,timeout=3)
                    try:
                        message=dict(jsonrpc='2.0',method=method,params={'protocolVersion':'2025-06-18'})
                        if method!='notifications/initialized':
                            message.update(id=1)
                        conn.request('POST','/mcp',json.dumps(message),{'Content-Type':'application/json',
                                     'Authorization':'Bearer '+auth,**(headers or {})})
                        with conn.getresponse() as res:
                            return res.status,res.read()
                    finally:
                        conn.close()
                self.assertEqual(post(auth='wrong')[0],401)
                self.assertEqual(post(headers={'Origin':'https://example.invalid'})[0],403)
                self.assertEqual(post(headers={'MCP-Protocol-Version':'1'})[0],400)
                status,body=post()
                self.assertEqual(status,200)
                self.assertEqual(json.loads(body)['result']['protocolVersion'],'2025-06-18')
                self.assertEqual(post(method='notifications/initialized')[0],202)
                self.change('configure',external=False)
                self.assertEqual(post()[0],401)
            finally:
                self.change('configure',external=False)
                mcp22.tick(self.ctx)
            self.assertIsNone(mcp22._server)
