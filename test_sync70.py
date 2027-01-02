"""Cross-module tests. All sources, credentials and targets are fixtures."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

import admin_runtime as admin
import audio66_series
import jellyfin_ebook
import media69
import series22
import series22_rules as rules
import sync70
import test_delivery_monitor
import test_sync


class TitleReceipts(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.control = self.root/'control'
        self.control.mkdir()
        a = self.admin = admin.Administration.__new__(admin.Administration)
        a.root, a.folders, a.base_config = self.root, None, {}
        a.manager = Mock()
        a.manager.public.return_value = dict(profiles=[])
        a.store = Mock()
        a.store.control = self.control
        a.store.paused.return_value = False
        a.schedule = Mock()
        a.schedule.public.return_value = {}
        a.schedule.organizer_status.return_value = {}
        a._published_snapshots = {}
        self.audio = dict(abs_id='1', title='Titel', bo_id=1, bo_library_id=2)
        self.ebook = dict(file_id=3, bo_id=4, title='Titel')
        bridge = self.bridge = Mock()
        bridge.account70 = 'a'
        bridge.config = dict(jellyfin=dict(ebooks=[self.ebook], user_id='j', ebook_library_id='l'))
        bridge.load.return_value = {}
        bridge.list_mappings.return_value = [self.audio]
        bridge.db = sqlite3.connect(':memory:')
        self.addCleanup(bridge.db.close)
        bridge.db.executescript('CREATE TABLE native_readalong_enrollments(id TEXT); '
                                'CREATE TABLE events(id TEXT,at TEXT,book TEXT,kind TEXT,detail TEXT)')

    def publish(self, report):
        (self.root/'last-run.json').write_text(json.dumps(report))
        with patch.object(admin, 'snapshot', lambda *_: {}):
            self.admin.publish(self.bridge)
        self.status = json.loads((self.control/'status.json').read_text())
        return {r['task']:r for r in media69._sync(self.control)}

    def test_same_title_different_results_and_missing_evidence(self):
        issues = self.publish(dict(at='1', blocked=[dict(abs_id='1',title='Titel',reason='Konflikt')],
                       ebooks=dict(blocked=[dict(file_id=3,title='Titel',reason='Konflikt')])))
        self.assertEqual(set(issues), {'audiobooks.match', 'books.match'})
        for report in [{}, dict(at='2',mode='apply',waiting=1), dict(at='3',mode='apply',unchanged=2)]:
            self.assertFalse(self.publish(report))
            self.assertEqual([x['status'] for x in self.status['books']], ['waiting','waiting'])
        for action in ('waiting','skipped','proposed'):
            report = dict(at='4', mode='apply')
            run = sync70.start(self.bridge, report)
            sync70.record(run,'audiobook',self.audio,action)
            sync70.record(run,'ebook',self.ebook,'synced')
            result = self.publish(report)
            self.assertEqual(list(result), ['books.match'])
            self.assertEqual(result['books.match']['key'], issues['books.match']['key'])
            self.assertEqual(result['books.match']['state'], 'resolved')
        report = dict(at='5',mode='apply')
        run = sync70.start(self.bridge, report)
        sync70.record(run,'audiobook',self.audio,'unchanged')
        result = self.publish(report)
        self.assertEqual(list(result), ['audiobooks.match'])
        self.assertEqual(result['audiobooks.match']['key'], issues['audiobooks.match']['key'])
        self.assertEqual(result['audiobooks.match']['state'],'resolved')
        self.assertNotIn('rows', self.status['sync70'])
        for altered in [dict(at='6'),dict(mode='dry-run'),dict(fatal='failure')]:
            self.assertFalse(self.publish(dict(report, **altered)))
        self.bridge.account70 = 'b'
        self.assertFalse(self.publish(report))
        self.bridge.account70 = 'a'
        with patch.dict(self.bridge.config['jellyfin'], ebook_library_id='new'):
            self.assertFalse(self.publish(report))
        for change in (dict(bo_id=12),dict(bo_library_id=12),dict(fingerprint='different'),dict(title='andere Ausgabe')):
            with patch.dict(self.audio, change):
                self.assertFalse(self.publish(report))
        sync70.record(run, 'audiobook', self.audio, 'unchanged')
        self.assertFalse(self.publish(report))

    def test_identical_audio_titles_do_not_share_wait_state(self):
        second = dict(self.audio, abs_id='2')
        self.bridge.list_mappings.return_value = [self.audio,second]
        report = dict(at='1', mode='apply', native_readalong=[dict(abs_id='1',title='Titel')])
        run = sync70.start(self.bridge, report)
        sync70.record(run,'audiobook',self.audio,'waiting')
        sync70.record(run,'audiobook',second,'unchanged')
        self.assertEqual(list(self.publish(report)), ['audiobooks.match'])
        first, other, ebook = self.status['books']
        self.assertEqual((first['status'],other['status'],ebook['status']), ('waiting','ok','waiting'))
        self.assertEqual(self.status['summary']['waiting'], 2)
        self.assertTrue(sync70.confirmed(self.status,other))
        self.assertFalse(sync70.confirmed(self.status,dict(other,id=first['id'])))
        self.assertFalse(sync70.confirmed(dict(self.status,last_cycle='2'),other))

    def test_audio_worker_unchanged(self):
        fixture = test_sync.SyncIntegrationTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        result = fixture.cycle()
        key = sync70.identity('audiobook', fixture.mapping)
        self.assertEqual(result['sync70']['rows'][key], 'unchanged')
        self.assertTrue(sync70.header(fixture.bridge, result)['run'])
        self.assertFalse(fixture.abs.writes or fixture.bo.writes)

    def test_ebook_worker_preserves_waiting_and_success(self):
        worker = jellyfin_ebook.EbookCoordinator.__new__(jellyfin_ebook.EbookCoordinator)
        worker.b = self.bridge
        worker.handle = Mock(side_effect=['waiting','unchanged',RuntimeError('conflict')])
        mappings = [dict(self.ebook, file_id=i) for i in range(3)]
        run = sync70.start(self.bridge, dict(at='3'))
        with patch('ebook_discovery.refresh', return_value=(mappings,None)), patch('media48.observe'):
            worker.cycle(True, 0, run=run)
        self.assertEqual([run['rows'][sync70.identity('ebook',m)] for m in mappings],
                         ['waiting','unchanged','blocked'])

    def test_podcast_real_problem_vs_media_window(self):
        episodes = [dict(id='_podcast:'+str(i),status='in_progress',progress_status='unchanged',
                         pine_reason_code=code, pine_status='waiting',duration=1320)
                    for i,code in enumerate(['feed_ambiguous','media_identity_mismatch',
                                            'episode_identity_unresolved','media_check_scheduled'])]
        view = admin.public_podcasts(dict(episodes=episodes),dict(enabled=True,pinepods_enabled=True),False)
        self.assertEqual((view['pine_attention'], view['pine_waiting']), (3, 4))
        self.assertEqual([bool(x.get('item_blocked')) for x in view['episodes']], [True]*3+[False])
        (self.control/'status.json').write_text(json.dumps(dict(podcasts=view)))
        cases = list(media69._sync(self.control))
        self.assertEqual([x['evidence']['cause'] for x in cases],[x['pine_reason_code'] for x in episodes[:3]])
        self.assertTrue(all(x['evidence']['duration_seconds']==1320 for x in cases))

    def test_floppy_acknowledged_event_still_requires_target_without_push(self):
        t = test_delivery_monitor.OpenDeliveriesTests()
        self.addCleanup(t.doCleanups)
        t.setUp()
        t.item['position']=30
        for _ in range(3):
            t.poll()
            t.page()
        t.snapshot(verified=False)
        t.page()
        item, = media69._delivery(t.store.control,t.now)
        self.assertEqual(item['evidence']['cause'],'target_unconfirmed')
        self.assertEqual(item['evidence']['duration_seconds'],600)
        t.configure(True)
        t.page()
        self.assertEqual(list(media69._delivery(t.store.control,t.now)),[item])
        self.assertEqual(t.send(),0)
        t.configure(False)
        t.snapshot(verified=True)
        self.assertFalse(t.page()['rows'])
        closed, = media69._delivery(t.store.control,t.now)
        self.assertEqual((closed['key'],closed['state']),(item['key'],'resolved'))

    def test_push_is_independent_of_delivery_diagnostics(self):
        t = test_delivery_monitor.OpenDeliveriesTests()
        self.addCleanup(t.doCleanups)
        t.setUp()
        t.block()
        t.poll()
        t.poll()
        t.page()
        item, = media69._delivery(t.store.control,t.now)
        self.assertEqual(item['evidence']['duration_seconds'],600)
        self.assertEqual(item['evidence']['cause'],'tracking_rss_identity_ambiguous')
        self.assertEqual(t.send(),0)
        t.configure(True)
        t.page()
        self.assertEqual(list(media69._delivery(t.store.control,t.now)),[item])
        self.assertEqual(t.send(),0)
        t.poll()
        t.poll()
        t.page()
        t.configure(False)
        t.page()
        self.assertEqual(list(media69._delivery(t.store.control,t.now)),[item])
        self.assertEqual(t.send(),0)


class SeriesProof(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        source = '/audio-dramas/A/Folge 008 - Test'
        self.book = dict(id=5,series='A',title='Test',seriesNumber='7',basePath=source,edition='v1')
        self.row = dict(id='5',title='Test',series='A',book=self.book,source=source,
                        fileCount=1,state='aligned',target=source)
        self.row['decision'] = series22.decision(dict(mode='assign',number='8'),self.row)

    def check_views(self, valid):
        with series22.database({'root':self.root}) as db:
            series22.put(db,'baseline',True)
            series22.put(db,'summary',dict(status='completed',more=False))
            series22.save(db,self.row)
            result = series22.status(db,{'view':'numbering'})
        self.assertEqual(result['numbering'],0 if valid else 1)
        item, = [r for r in media69._series(self.root/'series22.sqlite') if r['evidence']['code']=='series_conflict']
        self.assertEqual(item.get('state')=='resolved',valid)
        self.assertEqual(item['evidence']['count'],0 if valid else 1)

    def test_valid_decision_edition_or_proof_changed(self):
        self.assertEqual(str(rules.plan(self.book,{},self.row['decision'])),self.row['target'])
        self.check_views(True)
        for obj, change in [(self.book,dict(edition='v2')), (self.row['decision'],dict(proof70='changed')),
                            (self.row['decision'],dict(number='9'))]:
            with patch.dict(obj,change):
                with self.assertRaises(rules.n.Defer):
                    rules.plan(self.book,{},self.row['decision'])
                self.check_views(False)
        with patch.dict(self.row,target='/other'):
            self.check_views(False)

    def test_keep_and_special_do_not_hide_missing_audio(self):
        for mode in ('keep','special','unnumbered'):
            row = self.row
            row['decision'] = series22.decision(dict(mode=mode),row)
            row['target'] = str(rules.plan(self.book,{},row['decision']))
            self.check_views(True)
            with patch.dict(row,fileCount=0):
                self.assertEqual([x['code'] for x in audio66_series.findings({'5':row})],['series_empty'])

    def test_old_decision_bound_before_refresh_and_effective_number_counted(self):
        decision = self.row['decision']
        del decision['proof70']
        decision['identity'] = rules._legacy_binding(self.book)
        upgraded = rules.prior_decision(self.row)
        self.check_views(True)
        with self.assertRaises(rules.n.Defer):
            rules.plan(dict(self.book,edition='v2'),{},upgraded)
        duplicate = dict(self.row, id='6', book=dict(self.book,id=6,seriesNumber='8'),decision=None)
        cases = list(audio66_series.findings({'5':self.row,'6':duplicate}))
        self.assertEqual([r['code'] for r in cases], ['series_duplicate'])
