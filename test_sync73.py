"""Cross-module regressions against private, disconnected inventories."""
import copy
import json
import os
from unittest.mock import patch

import admin_runtime
import attention49
import catalog_match57
import managed40
import media69
import minuspod27
import overview70
import podcast27
import podcast_sync
import problems68
import series22
import series22_rules
import sync70
import test_catalog57 as catalog
import test_delivery_monitor
import test_minuspod_routes27 as minus
import test_sync70
import test_sync71
import test_sync72


class CatalogComparison(test_sync72.Fixture):
    def setUp(self):
        x = self.x = self.fixture(catalog.Catalog)
        self.ops = self.ledger(x.root)
        self.log = []
        x.ctx.update(notify=lambda *a:self.log.append(a))

    def observe(self):
        rows = list(media69._series(self.x.root/'series22.sqlite'))
        problems68.observe(self.ops, 'library', rows, self.cfg)
        return [r['state'] for r in problems68.read(self.ops)['items'].values()
                if 'Chaptarr' in r['item']['title']]

    def test_14_common_asin_requires_unique_compatible_edition(self):
        x = self.x
        item = catalog.book(1, ids=['asin:B000000123','gr:123'], format='audiobook')
        x.source.items = [item]
        x.dest.items = [dict(item, id='2', ids=['asin:B000000123'])]
        x.enroll()
        x.run_due()
        self.assertEqual(x.view()['blocked'],0)
        for change in (dict(format='ebook'),dict(title='Anderes Werk',format='ebook'),
                       dict(author='Andere Person'),dict(ids=['asin:B000000123','gr:99'])):
            with self.subTest(change=change), patch.dict(x.dest.items[0],change):
                x.run_due()
                self.assertEqual(x.view()['blocked'],1)
                self.assertEqual(x.view()['missing'],0)
                self.assertEqual(self.observe(),['review'])
        x.run_due()
        self.assertEqual(self.observe(),['resolved'])
        self.assertFalse(x.dest.writes)
        snap = catalog_match57.Snapshot
        for ids in (['asin:B000000123'], ['gr:123']):
            with self.subTest(ids=ids):
                duplicate = dict(item,id='3',ids=ids)
                dest = snap(catalog.Service([*x.dest.items,duplicate]))
                self.assertEqual(snap(x.source).diff(dest),([], [item]))
                self.assertTrue(dest.coverage(item))  # Keep the no-delete guard.

    def test_14_inconsistent_readback_cannot_authorise_new_baseline(self):
        x = self.x
        x.source.items[1].update(ids=['asin:B000000124','gr:2'], format='audiobook')
        x.enroll()
        def add(row):
            x.dest.items.append(dict(row, ids=['asin:B000000124','gr:8']))
            return True
        with patch.object(x.dest,'add',side_effect=add) as send:
            x.run_due()
            x.run_due()
            self.assertEqual(send.call_count,1)
        self.assertIn('offen',x.view()['issue'])
        self.assertEqual(x.view()['added'],0)

    def test_15_reference_is_not_a_comparison_receipt(self):
        x = self.x
        x.source.items.extend([catalog.book(3,ids=[]),catalog.book(4,ids=['gr:2']),
                               catalog.book(6,title='Band 1')])
        x.enroll()
        x.run_due()
        self.assertEqual(self.observe(),['review'])
        x.command('preview')
        x.command('confirm',service='chaptarr')
        self.assertTrue(x.view()['comparison_pending'])
        self.assertEqual(x.view()['blocked'],4)
        self.assertEqual(self.observe(),['review'])
        x.run_due()
        self.assertEqual(self.observe(),['review'])
        self.assertFalse(x.dest.writes)

    def test_16_readable_target_requires_confirmed_import(self):
        x = self.x
        x.enroll()
        x.dest.failed = True
        x.run_due()
        self.assertEqual(self.observe(),['review'])
        x.dest.failed = False
        with patch.object(x.dest,'add',return_value=False):
            for _ in range(2):
                x.run_due()
                self.assertEqual((x.view()['deferred'],x.view()['missing']),(1,1))
                self.assertEqual(self.observe(),['review'])
                self.assertEqual(self.log[-1][-1],'critical')
        self.log.clear()
        x.ctx['media_allowed'] = lambda:False
        x.run_due()
        self.assertEqual(self.observe(),['review'])
        self.assertFalse(any(k.endswith('chaptarr') for k,*rest in self.log))
        x.ctx['media_allowed'] = lambda:True
        x.run_due()
        self.assertEqual(x.view()['added'],1)
        self.assertEqual(x.view()['missing'],0)
        self.assertEqual(self.observe(),['resolved'])
        self.assertEqual(self.log[-1][-1],'recovered')

    def test_17_normalized_folder_and_numbering_agree(self):
        root = self.x.root
        cfg = series22.settings(dict(series22.DEFAULTS,rules=[dict(name='Reihe',season='1',aliases=['Alias'])]))
        for series,season in [('Reihe',1),('Reihe','01'),('Reihe',None),('Alias',1),('Reihe',2),('Reihe',0)]:
            with self.subTest(series=series,season=season):
                targets = []
                with series22.database(dict(root=root)) as db:
                    series22.put(db,'baseline',True)
                    series22.put(db,'config',cfg)
                    series22.put(db,'summary',dict(status='completed',more=False))
                    for i,name,s in ((1,'Reihe',1),(2,series,season)):
                        book = dict(id=i,title='Titel',series=name,seriesNumber='7',season=s)
                        path = str(series22_rules.render(book,cfg))
                        targets.append(path)
                        series22.save(db,dict(id=str(i),series=name,title='Titel',book=dict(book,basePath=path),
                                              fileCount=1,source=path,target=path,state='aligned'))
                    result = series22.status(db,{'view':'numbering'})
                entry = next(r for r in media69._series(root/'series22.sqlite')
                             if r['evidence']['code']=='series_duplicate')
                same = targets[0] == targets[1]
                self.assertEqual(same,season not in (0,2))
                self.assertEqual(result['numbering'],int(same))
                self.assertEqual(entry['evidence']['count'],int(same))
                self.assertEqual(entry.get('state')=='resolved',not same)


class ApprovedSources(test_sync72.Fixture):
    def setUp(self):
        self.t = self.fixture(test_sync72.MinusPod)
        self.x = self.t.x
        self.t.approve(self.t.preview())

    def test_18_same_proxy_changed_removed_and_reapproved_source(self):
        x, t = self.x, self.t
        self.assertEqual(t.runtime(),minus.SOURCE)
        source = 'https://other.example.net/other.xml'
        x.feeds[0]['sourceUrl'] = source
        x.pods.append(dict(podcastid=43,feedurl=source))
        view = x.inspect()
        self.assertEqual(view['stats']['approved'],0)
        self.assertEqual(view['stale'],['show'])
        with self.assertRaisesRegex(podcast_sync.FeedRouteError,'geändert'):
            t.runtime()
        t.approve(t.preview())
        self.assertEqual(t.runtime(),source)
        x.feeds.clear()
        self.assertEqual(x.inspect()['stats'],dict(feeds=0,matched=0,approved=0,conflicts=1))
        with self.assertRaisesRegex(podcast_sync.FeedRouteError,'Quelle fehlt'):
            t.runtime()

    def test_18_one_inventory_failure_does_not_clear_routes(self):
        x, t = self.x, self.t
        cfg = dict(x.state['effective_config'],podcasts=dict(x.host,abs_library_id='lib',pinepods_enabled=True))
        podcast27.merge_approved(x.store,cfg)
        self.assertNotIn(minus.PROFILE['secret'], json.dumps(copy.deepcopy(cfg)))
        before = podcast27.approved(x.store,cfg)
        with patch.object(minuspod27.MinusPodClient,'feeds',side_effect=minuspod27.MinusPodError('timeout')):
            with self.assertRaisesRegex(podcast_sync.FeedRouteError,'nicht verfügbar'):
                t.runtime()
        self.assertEqual(podcast27.approved(x.store,cfg),before)
        self.assertEqual(t.runtime(),minus.SOURCE)

    def test_18_sibling_routes_survive_a_single_missing_source(self):
        x, t = self.x, self.t
        url = minus.BASE+'/music'
        source = 'https://other.example.net/rss'
        x.feeds.append(dict(slug='music',feedUrl=url,sourceUrl=source,title='Musik'))
        x.pods.append(dict(podcastid=43,feedurl=source))
        x.rows.append(minus.item('second',url))
        podcast27.handle('approve',dict(t.provider,token=t.preview(),ids=['second'],confirm=True),x.store)
        x.feeds.pop()
        x.calls.clear()
        self.assertEqual(t.runtime(),minus.SOURCE)
        self.assertEqual(x.calls.count('http://minus:8000/api/v1/feeds'),1)
        self.assertEqual(x.inspect()['stats'],dict(feeds=1,matched=1,approved=1,conflicts=1))

    def test_18_last_mapping_lost_refreshes_only_minus_without_writes(self):
        x = self.x
        x.feeds.clear()
        podcast27._save(x.store,'rpodder',dict(enabled=True,requested=True))
        with patch('rpodder_sync27.exchange') as exchange:
            podcast27.tick(x.store,None,dict(mode='apply',mapped=0))
            exchange.assert_not_called()
        state = podcast27.handle('state',{},x.store)['minuspod']
        self.assertEqual(state['stats'],dict(feeds=0,matched=0,approved=0,conflicts=1))
        self.assertEqual(podcast27._get(x.store,podcast27.ROUTES)[x.scope],[minus.pin()])


class EpisodeAndBookStatus(test_sync72.Fixture):
    def test_19_foreign_scope_never_hides_current_episode(self):
        x = self.fixture(test_sync71.ParticipantReceipts)
        self.enterContext(patch.dict(os.environ,ADMIN_STATE_DIR=str(x.root)))
        self.enterContext(patch.object(managed40,'selected',return_value=False))
        self.enterContext(patch.object(attention49,'music',return_value=[]))
        x.root = x.root/'control'
        x.root.mkdir()
        for user,scan in [('alice',True),('bob',False),('bob',True)]:
            x.bridge.config['pinepods']['username'] = user
            raw = x.report(pine_status='blocked',pine_reason_code='feed_ambiguous',
                           participants=test_sync71.PEERS[:2],title='Episode '+user)
            public = admin_runtime.public_podcasts(raw,x.pod,False,bridge=x.bridge)
            (x.root/'status.json').write_text(json.dumps({'podcasts':public}))
            if scan:
                x.observe(public)
            entries = [r for r in attention49.sources(None,dict(ops=x.ops),False)
                       if r['title'].startswith('Episode ')]
            current, = [r for r in entries if r['page']=='podcasts']
            self.assertEqual(current['title'],'Episode '+user)
            self.assertEqual('case70' in current,scan)
            if user=='bob':
                old, = [r for r in entries if r['title']=='Episode alice']
                self.assertEqual(old['page'],'problems68')
                self.assertIn('Früheres Konto',old['reason'])

    def test_31_empty_current_list_distinct_from_missing_or_broken(self):
        x = self.fixture(test_sync70.TitleReceipts)
        ops = self.ledger(x.root)
        report = dict(at='1',mode='apply',blocked=[dict(abs_id='1',title='Titel',reason='Konflikt')])
        sync70.record(sync70.start(x.bridge,report),'audiobook',x.audio,'blocked')
        problems68.observe(ops,'library',list(x.publish(report).values()),self.cfg)
        x.bridge.account70 = 'b'
        x.bridge.config['jellyfin']['ebooks'] = []
        x.bridge.list_mappings.return_value = []
        x.publish(dict(at='2',mode='apply'))
        self.assertEqual(x.status['books'],[])
        def entry():
            row, = overview70.status(ops)['entries']
            return row
        self.assertEqual(entry()['page'],'problems68')
        self.assertIn('Früheres Konto',entry()['reason'])
        path = x.control/'status.json'
        path.unlink()
        self.assertNotIn('Früheres Konto',entry()['reason'])
        for report in ('{','{}','{"books":null}'):
            path.write_text(report)
            self.assertNotIn('Früheres Konto',entry()['reason'])


class FloppyReceipts(test_sync72.Fixture):
    def setUp(self):
        self.x = x = self.fixture(test_delivery_monitor.OpenDeliveriesTests)
        self.ops = self.ledger(x.root,clock=lambda:x.now)
        x.configure(True)
        self.check(30,False)
        self.assertEqual(self.case()['state'],'review')

    def check(self,position,verified):
        x = self.x
        x.item['position'] = position
        x.poll()
        x.page()
        x.poll()
        x.snapshot(verified=verified)
        x.page()
        findings = list(media69._delivery(x.store.control,x.now))
        problems68.observe(self.ops,'library',findings,self.cfg)

    def case(self):
        return next(iter(problems68.read(self.ops)['items'].values()))

    def test_20_later_position_supersedes_ack_without_false_receipt(self):
        self.check(79,True)
        self.check(79,True)
        self.assertEqual(self.case()['state'],'resolved')
        self.assertIn('Ersetzt.',self.case()['receipt']['message'])
        with self.x.store.db() as db:
            prior, new = db.execute('SELECT event_id,successor FROM floppy_superseded72').fetchone()
            self.assertNotEqual(prior,new)
            self.assertEqual([r[0] for r in db.execute('SELECT event_id FROM floppy_verified69')],[new])
            db.execute("UPDATE settings SET value='previous' WHERE key='floppy_backfill72'")
            db.execute("DELETE FROM floppy_superseded72")
        self.x.page()
        with self.x.store.db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM floppy_superseded72').fetchone()[0],1)

    def test_20_same_play_without_new_evidence_remains_unconfirmed(self):
        self.check(79,False)
        self.assertEqual(self.case()['state'],'review')
        with self.x.store.db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM floppy_superseded72').fetchone()[0],0)

    def test_20_same_episode_after_reset_does_not_close_old_position(self):
        with self.x.relay.db() as db:
            db.execute('UPDATE native_tracking_events SET generation=generation+1 WHERE sequence=1')
        self.check(79,True)
        self.assertEqual(self.case()['state'],'review')

    def test_20_changed_wire_identity_or_account_is_not_a_successor(self):
        with self.x.relay.db() as db:
            db.execute("UPDATE native_delivery_receipts SET wire_hash='previous'")
        self.check(79,True)
        self.assertEqual(self.case()['state'],'review')

    def test_20_changed_target_profile_does_not_close_original_case(self):
        self.x.env['FLOPPY_EVIDENCE_USER'] = 'another'
        self.check(79,True)
        self.assertEqual(self.case()['state'],'review')
