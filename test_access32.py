"""No DNS traffic or live administration connections. In-memory HTTP requests only."""
import hashlib
import json
from types import SimpleNamespace
import subprocess
import time
import unittest
from unittest.mock import patch

import identity25
import inventory31
import test_mcp31 as fixtures


class Inventory(unittest.TestCase):
    call = fixtures.Scope.call

    def setUp(self):
        fixtures.Scope.setUp(self)
        self.resolver = self.ops.root / 'resolv.conf'
        self.resolver.write_text("nameserver 127.0.0.11\noptions ndots:0\n")
        self.enterContext(patch.object(inventory31, "RESOLV", self.resolver))
        self.run = self.enterContext(patch.object(inventory31.subprocess, "run"))
        self.opts = dict(revision=0, inventoryRevision=0, confirmed=True, enabled=True,
                         sources=['docker_dns'], network='172.18.0.0/16', interval=60,
                         dnsConsent=True, aliases=['lidarr'])

    def save(self, **updates):
        return self.call('directory31', **{**self.opts, **updates})

    def test_explicit_alias_and_docker_only(self):
        info = self.call('inventory31', revision=0, refresh=True)
        self.assertIn('lidarr', info['catalog'])
        for changes in (dict(dnsConsent=False), dict(confirmed=False), dict(network='0.0.0.0/0'),
                        dict(aliases=[]), dict(aliases=['lidarr', 'lidarr']), dict(aliases=[['lidarr']]),
                        dict(aliases=['url.invalid']), dict(aliases=['127.0.0.1']),
                        dict(aliases=['lidarr:8686']), dict(aliases=info['catalog'][:13])):
            with self.assertRaises(ValueError):
                self.save(**changes)
        self.resolver.write_text("nameserver 127.0.0.11\nnameserver 192.0.2.1\n")
        self.assertEqual(self.save()['failures'], ['Docker-DNS'])
        self.run.assert_not_called()

    def test_periodic_lookup_and_disable(self):
        self.run.return_value = SimpleNamespace(stdout=b'{"lidarr":["172.18.0.8","172.18.0.8",'
                                                        b'"172.18.0.255","203.0.113.8","172.18.255.255"]}')
        state = self.save()
        self.assertEqual(['http://172.18.0.255:8686','http://172.18.0.8:8686'],
                         [x['url'] for x in state['candidates']])
        self.assertEqual(state['candidates'][0]['status'], 'new')
        self.assertIn('lidarr', state['issues'])
        self.assertNotIn('203.0.113.8', str(self.ops.get(inventory31.KEY, {})))
        self.assertEqual(json.loads(self.run.call_args.kwargs['input']), dict(names=['lidarr'], family=4))
        self.assertNotIn('lidarr', str(self.run.call_args.args))
        self.assertEqual(state, self.call('inventory31', revision=0))
        self.run.assert_called_once()
        with patch.object(time,'time',return_value=time.time()+61):
            self.run.side_effect = subprocess.TimeoutExpired('node', 6)
            inventory31.refresh(self.ops)
            info = self.call('inventory31', revision=0)
            self.assertFalse(info['candidates'])
            self.assertEqual(info['failures'], ['Docker-DNS'])
        self.run.reset_mock()
        self.assertFalse(self.save(inventoryRevision=1, enabled=False)['aliases'])
        inventory31.refresh(self.ops, force=True)
        self.run.assert_not_called()

    def test_ipv6_mixed_results_and_invalid_output(self):
        self.run.return_value = SimpleNamespace(stdout=b'{"radarr":null,"sonarr":[],"lidarr":["fd00::4"]}')
        state = self.save(aliases=['lidarr','radarr','sonarr'], network='fd00::/64')
        self.assertEqual(json.loads(self.run.call_args.kwargs['input'])['family'], 6)
        self.assertEqual('http://[fd00::4]:8686', state['candidates'][0]['url'])
        self.assertEqual(set(state['issues']), {'radarr', 'sonarr'})
        self.run.return_value = SimpleNamespace(stdout=b'{"other":["fd00::6"]}')
        state = self.call('inventory31', revision=0, refresh=True)
        self.assertEqual(state['candidates'], [])
        self.assertEqual(state['failures'], ['Docker-DNS'])

    def test_offline_import_and_dns_share_one_suggestion(self):
        self.run.return_value = SimpleNamespace(stdout=b'{"lidarr":["172.18.0.8"]}')
        (self.ops.root / "dnssd.json").write_text(json.dumps([
            dict(service='_lidarr._tcp.local',address='172.18.0.8',port=8686)]))
        with patch.object(inventory31, 'ROOT', self.ops.root):
            state = self.save(sources=['docker_dns','dnssd'])
        self.assertEqual(len(state['candidates']), 1)
        self.assertEqual(state['candidates'][0]['origin'], 'DNS-SD + Docker-DNS · lidarr')
        cfg = {'services':{'lidarr':{'url':'http://lidarr:8686/'}}}
        matched = inventory31.handle(self.ctx, {}, cfg)
        self.assertEqual(matched['candidates'][0]['status'], 'added')


class Loopback(unittest.TestCase):
    request = fixtures.Access.request
    tearDown = fixtures.Access.tearDown
    bootstrap = fixtures.Access.bootstrap
    save = fixtures.Access.save

    def setUp(self):
        fixtures.Access.setUp(self)
        self.server.server_address = ('127.0.0.1',8790)
        self.opts = dict(action='identity25',loopback32=True,minutes=10)
        self.login = dict(username='testuser',password='valid-password-long')

    def enable(self):
        self.assertEqual(200, self.save(**self.opts)[0])
        self.jar = {}
        self.assertFalse(self.auth.sessions)
        return json.loads(self.request('GET','/api/session')[1])

    def test_only_explicit_binding_and_confirmation(self):
        self.server.server_address = ('0.0.0.0',8790)
        self.assertEqual(400, self.save(**self.opts,isolated32=True)[0])
        self.server.server_address = ('127.0.0.1',8790)
        settings = dict(**self.opts,password=self.login['password'])
        self.assertEqual(400,self.request('POST','/api/account',settings)[0])
        for extra in ({'local':'127.0.0.1/32'}, {'proxies':'10.0.0.0/8'}, {'only':True}, {'automatic31':True}):
            self.assertEqual(400,self.save(**self.opts,**extra)[0])
        for kwargs in (dict(host='100.64.0.2:8790'),dict(host='127.0.0.1:8080'),
                       dict(extra=[('X-Forwarded-For','127.0.0.1')]),dict(extra=[('Via','proxy')])):
            self.assertEqual(400,self.request('POST','/api/account',dict(settings,confirm=True),**kwargs)[0])
        self.assertFalse(identity25.read(self.server.operations)['loopback32'])

    def test_login_session_and_return_to_password(self):
        state = self.enable()
        self.assertEqual(set(state['providers']),{'automatic31','loopback32'})
        self.assertTrue(state['exclusive'])
        self.assertEqual(403,self.request('POST','/api/login',self.login)[0])
        for kwargs in (dict(csrf=False), dict(origin=False), dict(extra=[('Via','forwarder')]),
                       dict(host='100.64.0.2:8790')):
            self.assertNotEqual(200,self.request('POST','/api/identity/start',dict(kind='automatic31'),**kwargs)[0])
        self.assertEqual(200,self.request('POST','/api/identity/start',dict(kind='automatic31'))[0])
        self.assertEqual(200,self.request('GET','/api/status')[0])
        self.assertEqual(403,self.request('GET','/api/status',extra=[('Via','proxy')])[0])
        self.assertEqual(403,self.request('GET','/api/status',host='100.64.0.2:8790')[0])
        self.assertEqual(403,self.request('POST','/api/account',dict(action='identity25',minutes=10))[0])
        self.assertEqual(200,self.save(action='identity25',minutes=10,loopback32=False)[0])
        self.jar={}
        self.assertNotIn('providers',json.loads(self.request('GET','/api/session')[1]))
        self.assertEqual(200,self.request('POST','/api/login',self.login)[0])

    def test_changed_bind_rejects_cookie_and_requires_password(self):
        self.enable()
        self.assertEqual(200,self.request('POST','/api/identity/start',dict(kind='loopback32'))[0])
        self.server.server_address = ('0.0.0.0',8790)
        self.assertEqual(403,self.request('GET','/api/status')[0])
        self.jar={}
        state = json.loads(self.request('GET','/api/session')[1])
        self.assertFalse(state.get("exclusive"))
        self.assertFalse(state.get("providers"))
        self.assertNotEqual(200,self.request('POST','/api/identity/start',dict(kind='loopback32'))[0])
        self.assertEqual(200,self.request('POST','/api/login',self.login)[0])

    def test_second_factor_preserved(self):
        self.enable()
        self.auth.record['factor']=dict(secret='A'*32,step=-1,
                                      backups=[hashlib.sha256(b'backup').hexdigest()])
        state = json.loads(self.request('GET','/api/session')[1])
        self.assertEqual(set(state['providers']),{'loopback32'})
        self.assertEqual(403,self.request('POST','/api/identity/start',dict(kind='loopback32'))[0])
        self.assertEqual(200,self.request('POST','/api/identity/start',dict(kind='loopback32',otp='backup'))[0])
        self.assertFalse(self.auth.record['factor']['backups'])
        self.assertEqual(403,self.save(action='identity25',minutes=10,loopback32=False,code='backup')[0])

    def test_password_change_invalidates_local_consent(self):
        self.enable()
        self.assertEqual(200,self.request('POST','/api/identity/start',dict(kind='loopback32'))[0])
        state = json.loads(self.request('POST','/api/account',dict(action='state'))[1])
        self.assertTrue(state['active32'])
        self.assertNotIn('loopback_owner', str(state))
        self.assertEqual(200,self.save(action='credentials',new='valid-password-changed',confirmation='valid-password-changed')[0])
        self.jar={}
        state = json.loads(self.request('GET','/api/session')[1])
        self.assertFalse(state.get("providers"))
        self.assertFalse(state.get("exclusive"))


class Runtime(unittest.TestCase):
    def test_node_resolver_dispatch_with_fake_dns(self):
        import shutil
        node = shutil.which('node')
        if not node:
            self.skipTest('Node runtime missing')
        fake = """
        import assert from 'node:assert/strict';
        class Resolver {
          constructor(opts){assert.deepEqual(opts,{timeout:1000,tries:1});}
          setServers(servers){assert.deepEqual(servers,['127.0.0.11']);}
          async resolve4(host){
            if(host==='radarr.')throw {code:'ENODATA'};
            if(host==='sonarr.')throw {code:'ETIMEOUT'};
            assert.equal(host,'lidarr.');return ['172.18.1.1'];
          }
          async resolve6(host){assert.equal(host,'lidarr.');return ['fd00::4'];}
        }
        """
        script = inventory31._DOCKER_DNS.replace("import {Resolver} from 'node:dns/promises';",fake)
        self.assertNotIn("node:dns",script)
        for family, expected in ((4,dict(lidarr=['172.18.1.1'],radarr=[],sonarr=None)),(6,dict(lidarr=['fd00::4']))):
            proc = subprocess.run([node,'--input-type=module','-e',script],
                                  input=json.dumps(dict(names=list(expected),family=family)), text=True,
                                  timeout=6, check=True, capture_output=True)
            self.assertEqual(json.loads(proc.stdout),expected)
