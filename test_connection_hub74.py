"""Proof boundaries in the GUI/control worker pair, with synthetic services."""
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import admin_runtime
from admin_store import AdminStore
import connection_hub74 as hub
import test_minusabs74 as native
import test_connection_manager as profiles


class Proofs(unittest.TestCase):
    def setUp(self):
        profiles.ConnectionTests.setUp(self)
        key = self.root / 'key'
        key.write_bytes(self.key)
        self.store = AdminStore(self.root, key)
        self.manager.seed()
        self.store.list_connections = self.manager.public

    def summary(self, kind):
        return next(r for r in hub.core(self.store)['profiles'] if r['kind']==kind)

    def check(self, kind='audiobookshelf', probe=admin_runtime.probe):
        return hub.run_test(self.manager, self.store, dict(id=self.summary(kind)['id'],
                            expected_revision=self.manager.public()['revision']),probe,None)

    def test_partial_and_full_proofs_and_expiry(self):
        self.assertEqual(self.summary('audiobookshelf')['result'],'untested')
        with patch.object(admin_runtime,'ABSClient') as client:
            srv=client.return_value
            srv.version.return_value='2.37.1'
            srv._request.return_value=dict(id='test',username='reader',token='not-public')
            srv.libraries.return_value=[dict(id='other')]
            self.assertFalse(self.check()['ok'])
            view=self.summary('audiobookshelf')
            self.assertEqual(view['result'],'failed')
            self.assertEqual(set(view['steps']),{'address','login','transport'})
            srv.libraries.return_value=[dict(id='abs-library')]
            self.assertTrue(self.check()['ok'])
            view=self.summary('audiobookshelf')
            self.assertEqual(view['result'],'verified')
            with patch.object(hub.time,'time',return_value=view['checked']+86400):
                self.assertEqual(self.summary('audiobookshelf')['result'],'expired')
            self.assertNotIn('not-public',json.dumps(hub.core(self.store)))
            with self.store.db() as db:
                self.assertNotIn('not-public',str(hub._receipts(self.store,db)))

    def test_a_ping_is_not_proof_of_login(self):
        self.assertTrue(self.check(probe=lambda *args: dict(ok=True))['ok'])
        self.assertEqual(self.summary('audiobookshelf')['result'],'partial')

    def test_ntfy_acceptance_has_no_read_proof_or_private_topic(self):
        self.assertTrue(self.check('ntfy',lambda *args: dict(ok=True))['ok'])
        r=self.summary('ntfy')
        self.assertEqual(r['result'],'accepted')
        self.assertEqual(r['origin'],'https://notify.example')
        self.assertNotIn('login',r['steps'])
        self.assertNotIn('/books',json.dumps(hub.core(self.store)))

    def test_profile_change_invalidates_and_never_redirects_authentication(self):
        self.check('ntfy',lambda *args: dict(ok=True))
        before=self.manager.public()
        name=self.summary('bookorbit')['id']
        for field,value in (('url','https://other.invalid'),('username','another')):
            result=self.manager.mutate('update',dict(expected_revision=before['revision'],id=name,
                settings={field:value}),self.fail,self.fail)
            self.assertEqual(result['code'],'renew_credentials')
            self.assertEqual(self.manager.public(),before)
        self.assertTrue(self.manager.mutate('create',dict(expected_revision=before['revision'],
            name='Second',kind='bookorbit',settings={'url':'http://bo:3000','username':'reader','library_ids':[1,2]},
            secrets={'password':'demo'}))['ok'])
        self.assertEqual(self.summary('ntfy')['result'],'expired')
        self.assertIn('Mehrere Profile',str(hub.core(self.store)['conflicts']))

    def test_primary_ids_and_no_credential_material(self):
        data=copy.deepcopy(self.manager.public())
        data['podcasts'].update(enabled=True,primary_source='jf')
        self.store.list_connections=lambda:data
        s=hub.core(self.store)
        self.assertTrue(next(e for e in s['edges'] if e['mode']=='podcast')['ready'])
        self.assertNotIn('vorrangige Quelle fehlt',str(s))
        self.assertNotIn('SUPER-SECRET',json.dumps(s))
        data['podcasts'].update(primary_source='pinepods')
        self.assertIn('vorrangige Quelle fehlt',str(hub.core(self.store)))


class Routes(unittest.TestCase):
    request = native.RouteTests.request
    bootstrap = native.RouteTests.bootstrap
    tearDown = native.RouteTests.tearDown
    setUp = native.RouteTests.setUp

    def test_hub_post_auth_and_readable_empty_install(self):
        path='/api/connections74/'
        self.request('GET','/api/session')
        self.assertEqual(self.request('POST',path+'state',{})[0],401)
        self.bootstrap()
        for k in ('state','profiles','inventory','refresh','link','unlink'):
            self.assertEqual(self.request('GET',path+k)[0],404)
            self.assertEqual(self.request('POST',path+k,{},csrf=False)[0],403)
            self.assertEqual(self.request('POST',path+k,{},origin=False)[0],403)
        for k,v in [('state','profiles'),('profiles','sources'),('inventory','candidates')]:
            code,raw,headers=self.request('POST',path+k,{})
            self.assertEqual(code,200,raw)
            self.assertIn(('cache-control','no-store'),headers)
            self.assertIsInstance(json.loads(raw)[v],list)
        for action in ['link','unlink','preview','state']:
            self.assertEqual(self.request('POST',path+action,{'injected':1})[0],409)
        for f in ('roles74','connection_hub74'):
            self.assertEqual(self.request('GET','/'+f+'.js')[0],200)

    def test_supported_roles_match_registered_services(self):
        from music_clients import CLIENTS
        from music_discovery import SOURCES
        from arr23 import SURFACE
        from ai22_providers import PRESETS
        data=Path(__file__).with_name('admin_static').joinpath('roles74.js').read_text()
        items=json.loads(data.partition('= ')[2].strip().rstrip(';'))
        self.assertEqual(len(items),len(set(i['name'] for i in items)))
        html=Path(__file__).with_name('admin_static').joinpath('index.html').read_text()
        for item in items:
            self.assertIn('id="page-'+item['page']+'"',html)
            self.assertTrue(item['auth'])
        for key,source in [('tools',SURFACE['services']),('download',CLIENTS),('source',SOURCES),
                           ('core',profiles.SCHEMAS),('ai',PRESETS)]:
            self.assertEqual({i['name' if key=='ai' else 'kind'] for i in items if i['method']==key},set(source))
