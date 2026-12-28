"""Offline and loopback fixtures, never use configured endpoints."""
from email.message import Message
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import subprocess
import threading
import time
import unittest
from unittest.mock import patch

from cryptography.fernet import Fernet
import ai22
import arr23
import inventory31
import management31
import mcp22
import mcp31
import mcp_access24 as access
from operations22 import Operations
import test_admin_web as web
import test_arr23 as arr


class Scope(unittest.TestCase):
    setUp = arr.Engine.setUp
    call = arr.Engine.call
    install = arr.Engine.install
    stub = arr.Engine.stub

    def grant(self, uses=1):
        self.install()
        token = mcp22.handle('add', dict(name='bot', allowed=[], actions=['trigger_scan'],
                                         allow_once=True, days=1), self.ctx)['token']
        self.assertIsNone(mcp22.authenticate(token,self.ctx))
        mcp22.handle('configure', dict(revision=1,external=True), self.ctx)
        self.actor = mcp22.authenticate(token, self.ctx)
        self.assertFalse(mcp31.tools(self.ctx,self.actor))
        v = self.call('preview',revision=2,**self.args)
        approval = dict(revision=2,**self.args,target=v['value']['target'],ticket=v['ticket'],
                        account='bot',uses=uses,minutes=5,agree=True)
        for override in [dict(uses=11),dict(minutes=0),dict(agree=False),dict(target='elsewhere')]:
            with self.assertRaises((ValueError, ai22.AIError)):
                self.call('authorize31', **{**approval, **override})
        self.approved = self.call('authorize31', **approval)
        self.assertEqual([s['name'] for s in mcp31.tools(self.ctx,self.actor)],['trigger_scan'])

    def invoke(self, **args):
        p = dict(name='trigger_scan',arguments=dict({'service':'lidarr'}, **args))
        req = dict(method='tools/call',id=1,jsonrpc='2.0',params=p)
        return mcp22.dispatch(req,self.actor,self.ctx)['result']

    def test_scoped_preview_replay_effect_and_revoke(self):
        self.stub()
        self.grant(2)
        self.assertNotIn('confirm_token',self.invoke(dry_run=True)['structuredContent'])
        ticket = self.invoke()['structuredContent']['confirm_token']
        self.assertTrue(self.invoke(service='other',confirm=ticket)['isError'])
        self.assertTrue(self.invoke(confirm=ticket)['structuredContent']['applied'])
        self.assertTrue(self.invoke(confirm=ticket)['isError'])
        self.assertEqual(1,mcp31.public(self.ctx,2)[0]['left'])
        self.value['target']='different'
        self.assertTrue(self.invoke()['isError'])
        self.value['target']='lidarr'
        ticket = self.invoke()['structuredContent']['confirm_token']
        self.call('revoke31',id=self.approved['id'])
        self.assertTrue(self.invoke(confirm=ticket)['isError'])
        self.assertFalse(mcp31.public(self.ctx,2))

    def test_stale_epoch_and_limits(self):
        self.stub()
        self.grant()
        with patch.object(time,'time',return_value=time.time()+301):
            self.assertFalse(mcp31.tools(self.ctx,self.actor))
        mcp22.handle('remove',dict(revision=2,name='bot'),self.ctx)
        self.assertFalse(mcp31.tools(self.ctx,self.actor))
        self.assertTrue(self.invoke()['isError'])

    def test_original_engine_automatic_confirm_once(self):
        if not (Path(self.ctx.get('arr_test_engine', arr23.HOME)) / 'node_modules').is_dir():
            self.skipTest('arr-mcp dependencies not installed')
        calls=[]
        class Lidarr(BaseHTTPRequestHandler):
            def log_message(self,*a):
                pass
            def do_POST(self):
                calls.append((self.path,json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
                self.send_response(201)
                self.send_header('Content-Type','application/json')
                self.end_headers()
                self.wfile.write(b'{"id":11}')
        server=HTTPServer(('127.0.0.1',0), Lidarr)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.cfg.update(url='http://127.0.0.1:'+str(server.server_port))
        self.grant()
        ticket=self.invoke()['structuredContent']['confirm_token']
        self.assertFalse(calls)
        self.assertTrue(self.invoke(confirm=ticket)['structuredContent']['applied'])
        self.assertTrue(self.invoke(confirm=ticket)['isError'])
        self.assertEqual([p for p,b in calls],['/api/v1/command'])

    def test_local_inventory(self):
        root=self.ops.root
        docker=root/'docker.json'
        docker.write_text(json.dumps([{'Containers':{'id':{
            'Name':'my-lidarr-1','IPv4Address':'192.168.1.5/24','other':'must not persist'}}}]))
        dns=root/'dnssd.json'
        dns.write_text(json.dumps([dict(service='_lidarr._tcp.local',address=ip,port=8686,tls=False)
                             for ip in ['192.168.1.5','192.168.2.3']]))
        config=dict(revision=0,inventoryRevision=0,confirmed=True,enabled=True,
                    sources=['docker','dnssd'],network='192.168.1.0/24',interval=60)
        with patch.object(inventory31,'ROOT',root):
            self.assertFalse(self.call('inventory31',revision=0)['enabled'])
            for mod in (dict(confirmed=False),dict(network='0.0.0.0/0'),dict(interval=59)):
                with self.assertRaises(ValueError):
                    self.call('directory31',**{**config,**mod})
            result=self.call('directory31',**config)
            self.assertNotIn('must not persist',str(self.ops.get(inventory31.KEY,{})))
            self.assertEqual([r['origin'] for r in result['candidates']],['DNS-SD + Docker'])
            dns.unlink()
            dns.symlink_to(docker)
            self.assertFalse(self.call('inventory31',revision=0)['failures'])
            with patch.object(time,'time',return_value=time.time()+62):
                inventory31.refresh(self.ops)
                self.assertEqual(['DNS-SD'],self.call('inventory31',revision=0)['failures'])
            self.call('directory31',revision=0,inventoryRevision=1,enabled=False)
            self.assertEqual([],self.call('inventory31',revision=0)['candidates'])

    def test_oauth_pinning_and_scopes(self):
        data=dict(name='issuer',enabled=True,issuer='https://auth.example.invalid',
                  jwks_uri='https://auth.example.invalid/jwks',audience='aud',subject='subject',
                  client='app',scope='read',write_scope='write',delete_scope='delete',
                  allowed=['read'],allow_once=True,days=1,actions=['trigger_scan'])
        tools={'read':('read',lambda:None)}
        with self.assertRaises(ai22.AIError):
            access.settings(dict(data,write_scope='read'),tools,[])
        provider=access.settings(data,tools,[])
        cfg=dict(oauth=provider,external=True,revision=1,transport={'hosts':['app.invalid'],'proxies':[]})
        headers=Message()
        headers['Host']='app.invalid'
        self.assertEqual(['read','write'],access.metadata(cfg,headers,'127.0.0.1')['scopes_supported'])
        headers.replace_header('Host','another.invalid')
        self.assertIsNone(access.metadata(cfg,headers,'127.0.0.1'))
        claims=dict(expires=int(time.time())+60)
        self.assertFalse(mcp31.oauth_account(cfg,claims)['actions'])
        self.assertEqual(['trigger_scan'],mcp31.oauth_account(cfg,dict(claims,write=True))['actions'])

    def test_original_jwks_probe_without_network(self):
        folder=Path(self.ctx.get('arr_test_engine',arr23.HOME))
        if not (folder/'node_modules').is_dir():
            self.skipTest('arr-mcp dependencies not installed')
        js="""globalThis.fetch=async()=>new Response(JSON.stringify({keys:[
           {kty:'RSA',kid:'one',alg:'RS256',e:'AQAB',n:'private-material'}
        ]}));await import('./booksOAuth.mjs');"""
        result=subprocess.run(['node','--input-type=module','-e',js],cwd=folder,
            input=json.dumps(dict(test=True,policy={'jwks_uri':'https://auth.invalid/key'})),
            capture_output=True,text=True,timeout=10,check=True)
        self.assertEqual('ok',json.loads(result.stdout)['outcome'])
        self.assertNotIn('private-material',result.stdout)


class Access(unittest.TestCase):
    tearDown=web.WebTests.tearDown
    request=web.WebTests.request
    bootstrap=web.WebTests.bootstrap

    def setUp(self):
        web.WebTests.setUp(self)
        self.server.operations=Operations(self.root/'ops', Fernet.generate_key())
        self.bootstrap()

    def save(self,**opts):
        return self.request('POST','/api/account',dict(password='valid-password-long',
                                                      confirm=True,**opts))

    def test_direct_only_one_host_and_logout(self):
        cfg=dict(action='identity25',automatic31=True,minutes=10)
        self.assertEqual(400,self.save(**cfg,local='127.0.0.0/8')[0])
        self.assertEqual(200,self.save(**cfg,local='127.0.0.1/32')[0])
        self.jar={}
        r=self.request('GET','/api/session',extra=[('Via','proxy')])
        self.assertNotIn(b'automatic31',r[1])
        self.assertIn(b'automatic31',self.request('GET','/api/session')[1])
        self.assertEqual(200,self.request('POST','/api/identity/start',dict(kind='automatic31'))[0])
        self.assertTrue(json.loads(self.request('GET','/api/session')[1])['authenticated'])

    def test_key_issue_expiry_and_if_match(self):
        issue=dict(action='keys31',change='add',name='bot',days=1,role='manage',revision=0)
        code,body,_=self.save(**issue)
        self.assertEqual(200,code)
        key=json.loads(body)['key']
        self.assertNotIn(key,str(self.server.operations.get(management31.KEY,{})))
        session,self.jar=self.jar,{}
        def api(method='GET',payload=None,path='',token=key,tag=''):
            return self.request(method,'/api/v1/key'+path,payload,origin=False,csrf=False,
                          extra=[('X-Api-Key',token),('If-Match',tag)])
        self.assertEqual(403,api()[0])
        self.jar=session
        self.assertEqual(200,self.save(action='keys31',change='switch',enabled=True,revision=1)[0])
        self.jar={}
        tag=dict(api()[2])['etag']
        payload=dict(role='read',days=1,name='reader')
        self.assertEqual(412,api('POST',payload)[0])
        self.assertEqual(403,api('POST',dict(payload,role='manage'),tag=tag)[0])
        code,body,headers=api('POST',payload,tag=tag)
        self.assertEqual(201,code)
        reader=json.loads(body)['key']
        self.assertEqual(403,api(token=reader)[0])
        self.assertEqual(412,api('DELETE',path='/reader',tag=tag)[0])
        self.assertEqual(200,api('DELETE',path='/reader',tag=dict(headers)['etag'])[0])
        self.assertEqual(401,api(token=reader)[0])
        with patch.object(time,'time',return_value=time.time()+86401):
            self.assertEqual(401,api()[0])
