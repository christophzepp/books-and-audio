"""Offline Docker network inventory fixtures with no resolver, host or port access."""
import json
import time
import unittest
from unittest.mock import patch

import inventory31 as inv
import test_arr23 as arr


class Passive(unittest.TestCase):
    call = arr.Engine.call

    def setUp(self):
        arr.Engine.setUp(self)
        self.enterContext(patch.object(inv, "ROOT", self.ops.root))
        self.enterContext(patch.object(inv, "_docker_dns", side_effect=AssertionError))
        self.enterContext(patch("socket.getaddrinfo", side_effect=AssertionError))
        self.enterContext(patch("socket.create_connection", side_effect=AssertionError))
        self.file = self.ops.root / 'docker.json'
        self.file.write_text(json.dumps([{"Name":"private","Options":{"secret":"PRIVATE"},
            "Containers":{"id":{"Name":"jukebox","IPv4Address":"172.18.0.4/16","IPv6Address":"fd01::4/64",
                                "DNSNames":["lidarr","jukebox"],"ApiKey":"PRIVATE"},
                         "id2":{"Name":"radio","IPv4Address":"172.18.0.5/16","IPv6Address":"2001:db8::4/64"},
                         "id3":{"Name":"arr-sonarr-radarr","IPv4Address":"172.18.0.6/16"},
                         "id4":{"Name":"radarr","IPv4Address":"172.19.0.7/16"}}}]))
        self.opts = dict(revision=0, inventoryRevision=0, networks=["172.18.0.0/16","fd01::/64"],
                         source='docker',interval=60)

    def review(self, **params):
        return self.call("inventory31",passive33="review",**{**self.opts,**params})

    def save(self, proof, **params):
        return self.call("directory31",passive33="save",proof=proof,confirmed=True,**{**self.opts,**params})

    def read(self):
        return self.call("inventory31",revision=0,passive33="read")

    def test_scoped_dual_stack_and_manual_rules(self):
        resp = self.review()
        self.assertNotIn('PRIVATE',str(resp))
        self.assertEqual(self.read()['candidates'],[])
        self.assertEqual(resp['skipped'],2)
        candidates={r['name']:r for r in resp['candidates']}
        self.assertEqual(candidates['jukebox']['urls'],['http://172.18.0.4:8686','http://[fd01::4]:8686'])
        self.assertEqual(candidates['radio']['status'],'unknown')
        self.assertEqual(candidates['arr-sonarr-radarr']['status'],'ambiguous')
        rules=[dict(name='radio',target='jellyfin',port=9443,tls=True),
               dict(name='arr-sonarr-radarr',target='ignore',port=None,tls=False)]
        with self.assertRaises(ValueError):
            self.save(resp['proof'],rules=rules)
        updated=self.review(rules=rules)
        saved=self.save(updated['proof'],rules=rules)
        self.assertEqual(saved, self.read())
        self.assertNotIn('PRIVATE',str(self.ops.get(inv.PASSIVE,{})))
        self.assertEqual(saved['candidates'][0]['status'],'ignored')
        self.assertEqual(saved['candidates'][-1]['urls'],['https://172.18.0.5:9443'])
        with self.assertRaises(ValueError):
            self.save(updated['proof'],rules=rules)
        self.assertEqual(self.call('directory31',revision=0,passive33='clear',confirmed=True,
                                   inventoryRevision=1)['candidates'],[])

    def test_snapshot_rejects_configuration_and_invalid_addresses(self):
        self.opts.update(source='file', interval=0)
        row=dict(name='film',address='172.18.0.8',aliases=['jellyfin'])
        for bad in (dict(secret='PRIVATE'),dict(name='http://login:pw@host'),dict(aliases=['a=b']),
                    dict(port=False),dict(tls='no'),dict(address='fd01::4%eth0'),dict(address='192.0.2.1')):
            with self.assertRaises(ValueError):
                self.review(records=[dict(row,**bad)])
        with self.assertRaises(ValueError):
            self.review(records=[row],networks=['0.0.0.0/0'])
        resp=self.review(records=[row,row])
        self.assertEqual(len(resp['candidates']),1)
        self.save(resp['proof'],records=[row])
        self.assertEqual(self.review(inventoryRevision=1)['candidates'],resp['candidates'])

    def test_existing_profile_and_manual_link_never_return_credentials(self):
        self.file.write_text(json.dumps([dict(name='film',address='fd01::3',aliases=['series']),
                                         dict(name='shows',address='fd01::2')]))
        opts={**self.opts,'passive33':'review','rules':[dict(name='shows',target='profile:sonarr/wohn',
                                                             port=None,tls=False)]}
        config={'services':{'sonarr':[{'name':'wohn','url':'https://series:9443','password':'PRIVATE'}]}}
        resp=inv.handle(self.ctx,opts,config)
        self.assertEqual([x['status'] for x in resp['candidates']],['added','assigned'])
        self.assertNotIn('PRIVATE',str(resp))
        self.assertEqual(resp['candidates'][0]['urls'],['https://[fd01::3]:9443'])
        with self.assertRaises(ValueError):
            inv.handle(self.ctx,opts,{'services':{}})

    def test_stale_preview_and_failed_periodic_refresh(self):
        old=self.review()
        self.file.write_text(json.dumps([dict(name='plex',address='fd01::5')]))
        with self.assertRaises(ValueError):
            self.save(old['proof'])
        saved=self.save(self.review()['proof'])
        self.file.write_text('broken')
        with patch.object(time,'time',return_value=time.time()+65):
            inv.refresh(self.ops)
            self.assertTrue(self.read()['failure'])
            self.assertEqual(self.read()['candidates'], saved['candidates'])
        self.file.write_text(json.dumps([dict(name='radarr',address='172.18.0.14')]))
        with patch.object(time,'time',return_value=time.time()+130):
            inv.refresh(self.ops)
            self.assertFalse(self.read()['failure'])
            self.assertEqual(self.read()['candidates'][0]['kind'],'radarr')
