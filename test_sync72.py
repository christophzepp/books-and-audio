"""Beta 72. Private fixtures, real profile persistence, no external services."""
from contextlib import nullcontext
import json
import os
from unittest import TestCase
from unittest.mock import patch

from cryptography.fernet import Fernet
import requests

import attention49
import managed40
import media69
import minuspod_routes27
import overview70
import podcast27 as ctl
import podcast_sync
import problems68 as problems
import sync70
from operations22 import Operations
from pinepods_client import PinepodsClient
import test_delivery_monitor as deliveries
import test_minuspod_routes27 as minus
import test_rpodder_sync27 as rp
import test_sync70 as books


class Fixture(TestCase):
    def fixture(self, cls):
        x = cls()
        self.addCleanup(x.doCleanups)
        x.setUp()
        return x

    def ledger(self, root, **kwargs):
        self.enterContext(patch.dict(os.environ, ADMIN_STATE_DIR=str(root)))
        self.enterContext(patch.object(managed40, 'selected', return_value=False))
        ops = Operations(root/'app', Fernet.generate_key(), **kwargs)
        self.cfg = dict(problems.DEFAULT, library='observe')
        ops.put(problems.CONFIG,self.cfg)
        return ops


class RPodder(Fixture):
    def start_profile(self, bidirectional=True):
        x = self.fixture(rp.RPodderExchangeTests)
        ctl._save(x.store,'rpodder',dict(ctl._read(x.store,'rpodder'),bidirectional=bidirectional))
        x.remote.probe = lambda: dict(devices=1,subscriptions=1)
        self.enterContext(patch.object(ctl,'RPodderClient',side_effect=lambda *a:nullcontext(x.remote)))
        x.cycle()
        return x

    def save(self,x,**changes):
        profile = dict(provider='rpodder',url='http://rpodder',username='reader',
                       secret='',interval=300,bidirectional=True)
        return ctl.handle('save',dict(profile,**changes),x.store)['rpodder']

    def test_01_paused_changes_never_replay_with_or_without_prior_conflict(self):
        for conflict in (False,True):
            for position in (748,None):
                with self.subTest(conflict=conflict,position=position):
                    x = self.start_profile()
                    if conflict:
                        x.report['episodes'][0]['pine_status']='waiting'
                        x.remote.append(100)
                        self.assertTrue(x.cycle()['_incoming'])
                    ctl.handle('disable',dict(provider='rpodder',confirm=True),x.store)
                    x.now+=500
                    x.remote.append(position)
                    x.report['episodes'][0]['pine_status']='enrolled'
                    x.now+=301
                    self.assertTrue(self.save(x)['baseline72'])
                    x.catalog.side_effect = TimeoutError()
                    self.assertTrue(x.cycle(healthy=False)['_resume72'])
                    x.catalog.side_effect=x.inventory
                    x.cycle()
                    self.assertFalse(x.cycle()['_incoming'])
                    self.assertEqual(x.pine.row['position'],45)
                    self.assertFalse(x.pine.log or x.remote.posts)
                    x.remote.append(260)
                    self.assertEqual(x.cycle()['stats']['received'],1)
                    self.assertEqual(x.pine.row['position'],260)

    def test_01_uncertain_write_retains_exact_receipt_without_resending(self):
        x = self.start_profile()
        x.remote.append(410)
        x.pine.lost=True
        pending=x.cycle()['_uncertain']
        self.assertTrue(pending)
        ctl.handle('disable',dict(provider='rpodder',confirm=True),x.store)
        with self.assertRaises(ctl.Notice):
            self.save(x,bidirectional=False)
        x.pine.lost=False
        x.pine.log[0]['device']='foreign'
        self.save(x)
        self.assertEqual(x.cycle()['_uncertain'],pending)
        x.pine.log[0]['device']=x.pine.device_id
        self.assertFalse(x.cycle()['_uncertain'])
        self.assertEqual(len(x.pine.log),1)
        self.assertFalse(x.remote.posts)

    def test_13_readonly_observations_and_legacy_inbox_allow_new_baseline(self):
        for legacy in (False,True):
            with self.subTest(legacy=legacy):
                x=self.start_profile(False)
                x.remote.append(100)
                observed=x.cycle()
                self.assertFalse(observed['_incoming'] or observed['_uncertain'])
                self.assertEqual(len(observed['_observed72']),1)
                if legacy:
                    observed['_incoming']=observed.pop('_observed72')
                    ctl._save(x.store,'rpodder',observed)
                    ctl.handle('disable',dict(provider='rpodder',confirm=True),x.store)
                self.assertEqual(ctl.handle('state',{},x.store)['rpodder']['observations72'],1)
                self.save(x)
                self.assertFalse(x.cycle()['_incoming'])
                self.assertEqual(x.pine.row['position'],45)
                self.assertFalse(x.remote.posts or x.pine.log)
                x.remote.append(220)
                x.cycle()
                self.assertEqual(x.pine.row['position'],220)


class MinusPod(Fixture):
    def setUp(self):
        self.x=x=self.fixture(minus.MinusPodRouteTests)
        self.uid=5
        x.inspect()
        self.provider=dict(provider='minuspod')
        self.enterContext(patch.object(requests.Session,'request',side_effect=self.request))
        ctl.handle('save',dict(self.provider, **minus.PROFILE,interval=900),x.store)

    def request(self,method,url,**kw):
        uid=self.uid
        data={
            'http://pine/api/data/get_user':dict(status='success',retrieved_id=uid),
            f'http://pine/api/data/user_details_id/{uid}':dict(UserID=uid,Username='reader'),
            f'http://pine/api/data/return_pods/{uid}':dict(pods=self.x.pods)
        }
        if url not in data:
            return self.x.request(method,url,**kw)
        self.assertEqual(method.upper(),'GET')
        response=requests.Response()
        response.status_code=200
        response._content=json.dumps(data[url]).encode()
        response._content_consumed=True
        return response

    def preview(self):
        return ctl.handle('preview',self.provider,self.x.store)['minuspod']['preview']['token']

    def approve(self,token):
        return ctl.handle('approve',dict(self.provider,token=token,ids=['show'],confirm=True),
                          self.x.store)['minuspod']['stats']

    def runtime(self):
        x=self.x
        cfg=dict(x.state['effective_config'],podcasts=dict(x.host,abs_library_id='lib',pinepods_enabled=True))
        ctl.merge_approved(x.store,cfg)
        pine=PinepodsClient('http://pine','reader','test',api_key='local',server_version='0.9.2')
        self.addCleanup(pine.close)
        pod=cfg['podcasts']
        return podcast_sync.original_feed(minus.URL,'show',pod,routes=podcast_sync.verified_routes(pod,pine))

    def test_02_account_and_subscription_change_invalidate_preview_and_runtime(self):
        token=self.preview()
        self.uid=8
        with self.assertRaises(ctl.Notice):
            self.approve(token)
        token=self.preview()
        self.x.pods[0]['podcastid']=48
        with self.assertRaises(ctl.Notice):
            self.approve(token)
        self.assertEqual(self.approve(self.preview())['approved'],1)
        self.assertEqual(self.runtime(),minus.SOURCE)
        self.uid=5
        self.assertEqual(self.x.inspect()['stats']['approved'],0)
        with self.assertRaises(podcast_sync.FeedRouteError):
            self.runtime()
        self.assertEqual(self.approve(self.preview())['conflicts'],0)
        self.assertEqual(self.runtime(),minus.SOURCE)
        self.x.pods=[]
        self.assertEqual(self.x.inspect()['stats']['approved'],0)
        with self.assertRaises(podcast_sync.FeedRouteError):
            self.runtime()

    def test_02_legacy_pins_require_review_and_mismatched_owner_is_rejected(self):
        x=self.x
        ctl._put(x.store,ctl.ROUTES,{x.scope:[minus.pin()]})
        view=x.inspect()
        self.assertEqual(view['stats']['approved'],0)
        self.assertEqual(view['stale'],['show'])
        with self.assertRaises(podcast_sync.FeedRouteError):
            self.runtime()
        self.approve(self.preview())
        self.assertEqual(ctl._get(x.store,ctl.ROUTES),{x.scope:[minus.pin()]})
        self.assertEqual(self.runtime(),minus.SOURCE)
        x.pods[0]['userid']=8
        with self.assertRaises(minuspod_routes27.MinusPodError):
            x.inspect()
        with self.assertRaises(podcast_sync.FeedRouteError):
            self.runtime()


class Floppy(Fixture):
    def test_14_only_proven_successor_retires_unoffered_intermediates(self):
        x=self.fixture(deliveries.OpenDeliveriesTests)
        ops=self.ledger(x.root,clock=lambda:x.now)
        def scan():
            x.page()
            rows=media69.scan(ops,dict(root=ops.root),dict(limit=26))
            problems.observe(ops,'library',rows,self.cfg)
            return list(problems.read(ops)['items'].values())
        x.block()
        x.poll()
        x.poll()
        first,=scan()
        self.assertEqual(first['state'],'review')
        x.item['position']=39
        x.poll()
        x.poll()
        self.assertEqual(len(scan()),2)
        x.relay.resolver=deliveries.ExactResolver()
        x.item['position']=79
        x.poll()
        scan()
        x.poll()
        x.snapshot(verified=True,account='foreign')
        self.assertTrue(all(row['state']=='review' for row in scan()))
        x.snapshot(verified=False)
        self.assertEqual(len(scan()),3)
        x.snapshot(verified=True)
        rows=scan()
        self.assertTrue(all(row['state']=='resolved' for row in rows))
        self.assertEqual(sum('Ersetzt.' in r['receipt']['message'] for r in rows),2)
        with x.store.db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM floppy_verified69').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT count(*) FROM floppy_superseded72').fetchone()[0],2)
            db.execute("DELETE FROM settings WHERE key='floppy_backfill72'")
            db.execute("DELETE FROM floppy_superseded72")
        x.page()
        migrated=list(media69._delivery(x.store.control,x.now))
        self.assertEqual(sum(r['evidence'].get('cause')=='superseded' for r in migrated),2)

    def test_14_other_listen_cannot_close_a_supersession(self):
        x=self.fixture(deliveries.OpenDeliveriesTests)
        x.block()
        x.poll()
        x.poll()
        x.page()
        x.item['position']=72
        x.relay.resolver=deliveries.ExactResolver()
        x.poll()
        x.page()
        x.poll()
        with x.relay.db() as db:
            db.execute('UPDATE native_tracking_events SET generation=generation+1 WHERE '
                       'event_id IN (SELECT event_id FROM native_tracking_superseded)')
        x.snapshot(verified=True)
        x.page()
        closed,=media69._delivery(x.store.control,x.now)
        self.assertEqual(closed['evidence']['state'],'verified')


class Books(Fixture):
    def test_15_stale_account_and_changed_mapping_cannot_propose_initial_review(self):
        x=self.fixture(books.TitleReceipts)
        report=dict(at='1',mode='apply',blocked=[dict(abs_id='1',title='Titel',reason='A',initial_review=True)],
                    ebooks=dict(blocked=[dict(file_id=3,title='Titel',reason='A',initial_review=True)]))
        run=sync70.start(x.bridge,report)
        sync70.record(run,'audiobook',x.audio,'blocked')
        sync70.record(run,'ebook',x.ebook,'blocked')
        self.assertEqual(len(x.publish(report)),2)
        self.assertTrue(all(row['initial_review'] for row in x.status['books']))
        x.bridge.account70='b'
        self.assertFalse(x.publish(report))
        self.assertFalse(x.status['blocked'] or x.status['sync70'].get('run'))
        self.assertEqual(x.status['summary']['waiting'],2)
        self.assertFalse(any(row['initial_review'] or row['reason']=='A' for row in x.status['books']))
        x.bridge.account70='a'
        x.audio['bo_id']=77
        x.ebook['bo_id']=88
        self.assertFalse(x.publish(report))
        self.assertFalse(x.status['blocked'])
        self.assertEqual(x.status['summary']['waiting'],2)

    def test_16_same_abs_id_separate_accounts_visible_before_and_after_scan(self):
        x=self.fixture(books.TitleReceipts)
        ops=self.ledger(x.root)
        self.enterContext(patch.object(attention49,'music',return_value=[]))
        def current():
            return {r['title']:r for r in attention49.sources(None,dict(ops=ops),False)
                    if r['title'].startswith('Titel ')}
        for name in ('A','B'):
            x.bridge.account70=name
            x.audio.update(title='Titel '+name)
            report=dict(at=name,mode='apply',blocked=[dict(abs_id='1',title=x.audio['title'],reason='Konflikt')])
            sync70.record(sync70.start(x.bridge,report),'audiobook',x.audio,'blocked')
            rows=x.publish(report)
            if name=='B':
                before=current()
                self.assertEqual(set(before),{'Titel A','Titel B'})
                self.assertIn('Früheres Konto',before['Titel A']['reason'])
                self.assertNotIn('case70',before['Titel B'])
            problems.observe(ops,'library',list(rows.values()),self.cfg)
        self.assertEqual(len(current()),2)
        self.assertTrue(all('case70' in entry for entry in current().values()))
        result=dict(at='3',mode='apply')
        sync70.record(sync70.start(x.bridge,result),'audiobook',x.audio,'unchanged')
        problems.observe(ops,'library',list(x.publish(result).values()),self.cfg)
        self.assertEqual(set(current()),{'Titel A'})
