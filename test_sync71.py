"""Private end-to-end checks for the episode guard and participant-bound problem receipts."""
from pathlib import Path
import json
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest

from cryptography.fernet import Fernet
import admin_runtime
import media69
import podcast_guard71 as guard
import problems68
from operations22 import Operations, digest
import test_rpodder_sync27 as extra

ID = '_podcast:p:e'
PEERS = ['abs','jf','pinepods','gpodder']


class EpisodeGuard(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = sqlite3.connect(self.root / 'state.sqlite')
        self.addCleanup(self.db.close)
        self.db.executescript('CREATE TABLE state(id TEXT, value TEXT); '
                              'CREATE TABLE operations(book TEXT,value TEXT,status TEXT);')
        self.r = r = extra.RPodderExchangeTests()
        self.addCleanup(r.doCleanups)
        r.setUp()
        r.bridge.db = self.db
        r.bridge.load = lambda ident: {'pine_raw':{'native_episode_id':43}} if ident==ID else {}
        r.store.operations71 = Operations(self.root / 'app', Fernet.generate_key())
        r.cycle()

    def test_isolated_orphan_blocks_inbound_by_native_id_then_retries(self):
        r = self.r
        r.report.update(mapped=1,ok=False,blocked=[dict(id=ID, reason='orphan')],pine_metadata_orphaned=[ID])
        r.report['episodes'][0].update(id=ID+'2',delivery_lookup='e'*64)
        r.remote.append(321)
        state = r.cycle()
        self.assertEqual(len(state['_incoming']),1)
        self.assertEqual(state['stats']['conflicts'],1)
        self.assertEqual(r.pine.row['position'],45)
        r.report.update(blocked=[],pine_metadata_orphaned=[])
        self.assertFalse(r.cycle()['_incoming'])
        self.assertEqual(r.pine.row['position'],321)

    def test_separate_block_beats_clean_episode_in_reverse_direction(self):
        r = self.r
        r.report['episodes'][0]['id'] = ID
        r.report['blocked'] = [dict(id=ID)]
        r.pine.play(123)
        self.assertEqual(r.cycle()['stats']['conflicts'],1)
        self.assertFalse(r.remote.posts)
        r.report['blocked'] = []
        self.assertEqual(r.cycle()['stats']['conflicts'],0)
        self.assertEqual(len(r.remote.posts),1)

    def test_status_only_and_account_switch_cannot_discard_pending_work(self):
        from podcast_sync import PodcastCoordinator
        import podcast27
        r = self.r
        r.bridge.load = lambda ident: {'binding':'test'} if ident == '_podcast_status:'+ID else {}
        self.db.execute('INSERT INTO operations VALUES (?,?,?)',(guard.META+ID,'{}','pending'))
        coordinator = PodcastCoordinator.__new__(PodcastCoordinator)
        coordinator.b, coordinator.cfg, coordinator.pine = r.bridge, {}, r.pine
        coordinator.repair_metadata = lambda mapping,apply: {'outcome':'waiting'}
        mapping = dict(id=ID)
        with self.assertRaises(ValueError):
            coordinator.handle(mapping,True,30)
        self.assertEqual(mapping['_pine_reason_code'], guard.REASON)
        self.assertFalse(r.remote.posts or r.pine.log)
        saved = dict(url='http://one',username='reader',bidirectional=True,enabled=False,
                     _incoming={'one':{'timestamp':100}})
        payload = dict(provider='rpodder',url='http://two',username='reader',secret='test',
                       bidirectional=True,interval=900)
        with self.assertRaises(podcast27.Notice):
            podcast27._settings('rpodder',saved,payload)
        same = podcast27._settings('rpodder',saved,dict(payload,url='http://one'))
        self.assertEqual(same['_incoming'],saved['_incoming'])

    def test_unrelated_orphan_does_not_block_active_episode(self):
        r = self.r
        r.report.update(blocked=[dict(id=ID+'2')],pine_metadata_orphaned=[ID+'2'])
        r.remote.append(321)
        self.assertEqual(r.cycle()['stats']['conflicts'],0)
        self.assertEqual(r.pine.row['position'],321)

    def test_both_pending_records_guard_accounts_as_well_as_old_and_new_routes(self):
        r = self.r
        r.bridge.load = lambda ident: {}
        intent = dict(stage='intent',
                      before=dict(episode_id=93, metadata=dict(feedurl=extra.FEED,episodeurl=extra.URL)),
                      source=dict(mapping=dict(feed_url='new feed',enclosure_url='new media')))
        self.db.execute('INSERT INTO operations VALUES (?,?,?)',(guard.META+ID,json.dumps(intent),'pending'))
        self.db.execute('INSERT INTO state VALUES (?,?)',(guard.META+ID,json.dumps(intent)))
        self.db.commit()
        self.assertTrue(admin_runtime.Administration.podcast_pending(self))
        blocks = guard.restrictions(r.report,r.bridge)
        self.assertTrue({93,guard.token([extra.FEED,extra.URL]),guard.token(['new feed','new media'])} <= blocks)
        r.remote.append(321)
        self.assertEqual(r.cycle()['stats']['conflicts'],1)
        self.db.execute("UPDATE operations SET status='done'")
        self.db.commit()
        self.assertTrue(admin_runtime.Administration.podcast_pending(self))
        self.assertEqual(r.cycle()['stats']['conflicts'],1)
        raw = dict(at='1', mode='apply', episodes=[])
        guard.complete(raw,r.bridge,{})
        self.assertEqual(raw['pine_metadata_orphaned'],[ID])
        self.assertEqual(raw['blocked'][0]['id'],ID)
        self.db.execute('UPDATE state SET value=?',(json.dumps(dict(stage='done')),))
        self.db.commit()
        self.assertFalse(admin_runtime.Administration.podcast_pending(self))
        self.assertEqual(r.cycle()['stats']['conflicts'],0)
        self.assertEqual(r.pine.row['position'],321)


class ParticipantReceipts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ops = Operations(self.root / 'app', Fernet.generate_key(), lambda: 1700000000)
        self.pod = dict(enabled=True,pinepods_enabled=True,abs_library_id='A',jellyfin_library_id='J',
                        expected_abs_username='reader')
        self.bridge = SimpleNamespace(config=dict(podcasts=self.pod,
            jellyfin=dict(url='localhost',user_id='1'),pinepods=dict(url='localhost',username='alice')),db=None)

    def report(self, ident=ID, participants=PEERS, mode='apply', **kw):
        row = dict(id=ident,title='Title',status='in_progress',progress_status='unchanged',
                   pine_status='enrolled',participants=participants)
        row.update(kw)
        raw = dict(at='1',mode=mode,episodes=[row])
        guard.complete(raw,self.bridge,{})
        return raw

    def scan(self, raw):
        public = admin_runtime.public_podcasts(raw,self.pod,False,bridge=self.bridge)
        self.assertNotIn('alice',json.dumps(public))
        return self.observe(public)

    def observe(self, public):
        (self.root/'status.json').write_text(json.dumps(dict(podcasts=public)))
        found = list(media69._sync(self.root))
        problems68.observe(self.ops,'library',found,problems68.policy(self.ops))
        return found

    def issue(self):
        row, = self.scan(self.report(pine_status='waiting',pine_reason_code='feed_ambiguous',participants=PEERS[:2]))
        self.assertEqual(row['ref71'],digest(['sync71','podcasts',ID]))
        return digest(['library',row['key']])

    def test_success_must_be_identical_scope_same_episode_and_cover_all_peers(self):
        rid = self.issue()
        def outstanding():
            self.assertNotEqual(problems68.read(self.ops)['items'][rid]['state'],'resolved')
        for raw in [self.report(participants=PEERS[:2],pine_status='disabled'),
                    self.report(participants=PEERS[:3]),self.report(ident=ID+'2'),
                    self.report(mode='dry-run')]:
            self.scan(raw)
            outstanding()
        self.pod['abs_library_id'] = 'B'
        self.scan(self.report())
        outstanding()
        self.pod['abs_library_id'] = 'A'
        previous = self.report()
        self.bridge.config['pinepods']['username'] = 'bob'
        self.assertFalse(self.scan(previous))
        self.scan(self.report())
        outstanding()
        self.bridge.config['pinepods']['username'] = 'alice'
        self.pod['push_enabled'] = False
        self.scan(self.report())
        self.assertTrue(problems68.read(self.ops)['items'][rid]['receipt']['verified'])

    def test_mixed_and_missing_receipts_never_close(self):
        rid = self.issue()
        raw = self.report()
        raw['episodes'][0]['pine_mode'] = 'status_only'
        self.assertFalse(self.scan(raw))
        raw.pop(guard.HEADER)
        self.assertFalse(self.scan(raw))
        public = admin_runtime.public_podcasts(self.report(),self.pod,False,bridge=self.bridge)
        public['episodes'][0]['participants'].append('bo')
        self.assertFalse(self.observe(public))
        self.assertNotEqual(problems68.read(self.ops)['items'][rid]['state'],'resolved')

    def test_pending_intent_overrides_a_positive_cached_episode(self):
        raw = self.report(pine_reason_code=guard.REASON)
        public = admin_runtime.public_podcasts(raw,self.pod,False,bridge=self.bridge)
        row, = public['episodes']
        self.assertEqual(row['status'],'blocked')
        self.assertEqual(row['pine_status'],'blocked')
        self.assertFalse(row['can_edit_status'])
        self.assertNotIn('receipt71',row)
        self.assertEqual(self.observe(public)[0]['evidence']['cause'],guard.REASON)

    def test_orphan_becomes_one_diagnostic_and_requires_explicit_retirement(self):
        raw = dict(at='1', mode='apply', episodes=[], blocked=[dict(id=ID,reason='missing')],
                   pine_metadata_orphaned=[ID])
        guard.complete(raw, self.bridge,{})
        item, = self.scan(raw)
        self.assertEqual(item['evidence']['cause'],guard.REASON)
        rid = digest(['library',item['key']])
        row = problems68.read(self.ops)['items'][rid]
        self.assertTrue(problems68.public(row)['canRetire71'])
        req = dict(id=rid,rev=row['rev'],revision=digest(problems68.policy(self.ops)),confirm=True)
        with self.assertRaises(ValueError):
            problems68.handle('retire71',req,dict(ops=self.ops))
        problems68.handle('retire71',dict(req,removed=True),dict(ops=self.ops))
        resolved = problems68.read(self.ops)['items'][rid]
        self.assertEqual(resolved['state'],'resolved')
        self.assertFalse(resolved['receipt']['verified'])
        self.assertFalse(problems68.public(resolved)['canLearn'])
        self.scan(raw)
        self.assertNotEqual(problems68.read(self.ops)['items'][rid]['state'],'resolved')
