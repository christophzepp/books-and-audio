"""Integration with real coordinator, scoped agent evidence and synthetic, rotating URLs."""
import copy
import json
import os
import unittest
from unittest.mock import patch

import test_episode_review as fixtures
from pine_moves import Moves, REQUEST, MOVE, AUDIT, Refused, decision
from pinepods_client import EpisodeUnavailable, PinepodsClient
from podcast_status_sync import state_key
from podcast_sync import PodcastCoordinator, fingerprint, run


class Rotating(PinepodsClient):
    def __init__(self, m, completed):
        super().__init__('http://pinepods', 'reader', 'test', api_key='test', server_version='0.9.2')
        self._native_user_id=7
        self.feed,self.active=m['feed_url'],m['enclosure_url']
        self.completed=completed
        self.duration=1000
        self.posts=[]
        self.receipts=[]
        if completed:
            self.receipts.append(self.prepare_action(self.feed,self.active,dict(position=1000,status='finished'),1000,1900000000))

    def probe(self):return dict(device_exists=True,progress_sync_supported=True)
    def _request(self, method, path, **kw):
        if path.startswith('/api/data/return_pods/'):
            return dict(pods=[dict(podcastid=5,feedurl=self.feed)])
        raise AssertionError(path)
    def _native_catalog(self,feed,user,**kwargs):
        return 5,{self.active:[9]},0
    def _native_episode(self,feed,ep,duration,**kwargs):
        if (feed,ep)!=(self.feed,self.active):
            raise EpisodeUnavailable('episode_missing')
        return dict(duration=self.duration,account=self.identity,user_id=7,episode_id=9,podcast_id=5,downloaded=False,
            position=self.duration if self.completed else None, completed=self.completed,expected_duration=duration,
            metadata=dict(is_downloaded=False,is_youtube=False,episodeid=9,podcastid=5,feedurl=feed,
                          episodeurl=ep,episodeduration=self.duration,episodetitle='Renamed episode'))
    def inspect_episode_metadata(self,feed,ep,duration):return self._native_episode(feed,ep,duration)
    def actions(self,*a,**kw): return dict(actions=copy.deepcopy(self.receipts))
    def write_action(self, action, *a, **kw):
        self.posts.append(action.copy())
        self.receipts.append(dict(action))
        from pinepods_client import action_epoch
        return dict(accepted=True,timestamp=action_epoch(action))


class MovesTest(unittest.TestCase):
    def setup_episode(self,finished=False):
        e=self.e=fixtures.EpisodeReviewTests()
        e.setUp()
        self.addCleanup(e.doCleanups)
        e.abs.data['media']['episodes'][0]['guid']='episode-guid'
        _,self.m,_=e.configure()
        self.key=self.m['id']
        e.db.execute('DELETE FROM state')
        e.db.execute('DELETE FROM operations')
        e.db.commit()
        self.p=e.b.pinepods=Rotating(self.m,finished)
        self.addCleanup(self.p.close)
        e.abs.set(0,finished)
        e.jf.set(0,finished)
        if not finished:e.jf.row['UserData']['PlayCount']=0
        self.path=e.root/'proof.json'
        env=patch.dict(os.environ,{'BA_AUTO_PODCAST_ADDRESS':'1','BA_PINE_MOVE_PROOF':str(self.path)})
        env.start()
        self.addCleanup(env.stop)
        self.assertTrue(self.cycle()['ok'])
        self.p.active='https://example.org/new?id=private'
        self.assertFalse(self.cycle()['ok'])
        self.assertTrue(e.load(REQUEST+self.key))
        self.attest()

    def cycle(self,apply=True):
        self.e.clock+=2;self.e.gate['checked_at']=self.e.clock;self.e.write_gate()
        with patch('observation_snapshot.ObservationBatch.client',side_effect=lambda s:s):
            return run(self.e.b,apply=apply,settle=0)

    def attest(self):
        req=self.e.load(REQUEST+self.key)
        self.proof=dict(schema=1,scope=req['scope'],observed_at=self.e.clock,rows={fingerprint(req):dict(
            episode_id=9,source=fingerprint([self.p.feed,self.p.active]),guid=fingerprint('episode-guid'))})
        self.path.write_text(json.dumps(self.proof))

    def resolution(self):
        c=PodcastCoordinator(self.e.b)
        moves=Moves(c,[self.m])
        return moves.resolve(dict(self.m))

    def test_unheard_no_reset_repeated_changes_and_retired_guard(self):
        self.setup_episode()
        first=self.p.active
        for seq in range(2):
            out=self.cycle()
            self.assertTrue(out['ok'],out)
            self.assertEqual(out['episodes'][0]['delivery_lookup'],fingerprint([self.p.feed,self.p.active]))
            self.assertTrue(self.e.load(self.e.load(MOVE+self.key)['audit']))
            self.assertFalse(self.e.load(REQUEST+self.key))
            self.assertEqual(self.e.load('_pine_alias:'+self.key)['revision'],seq+1)
            if seq==0:
                self.p.active='https://new.example/another'
                self.assertFalse(self.cycle()['ok'])
                self.attest()
        self.p.receipts.append(dict(podcast=self.p.feed,episode=first,action='new',timestamp='2026-01-01T10:00:00Z'))
        self.assertFalse(self.cycle()['ok'])
        self.assertFalse(self.p.posts or self.e.abs.writes or self.e.jf.writes)

    def test_finished_only_send_one_receipt(self):
        self.setup_episode(True)
        out=self.cycle()
        self.assertTrue(out['ok'],out)
        self.assertEqual(out['synced'],1)
        self.assertEqual(self.cycle()['unchanged'],1)
        self.assertEqual([x['episode'] for x in self.p.posts],[self.p.active])
        self.assertFalse(self.e.abs.writes or self.e.jf.writes)

    def test_conflicting_native_proofs_expiry_and_dry_run(self):
        self.setup_episode(True)
        before=list(self.e.db.execute('SELECT * FROM state ORDER BY id'))
        self.cycle(False)
        for key,value in [('guid','z'*64),('episode_id',8),('source','b'*64)]:
            data=copy.deepcopy(self.proof)
            next(iter(data['rows'].values()))[key]=value
            self.path.write_text(json.dumps(data))
            self.assertFalse(self.cycle()['ok'])
        for changes in [dict(scope='a'*64),dict(observed_at=1),dict(observed_at=self.e.clock+300)]:
            self.path.write_text(json.dumps(dict(self.proof,**changes)))
            self.assertFalse(self.cycle()['ok'])
        self.assertFalse(self.p.posts or self.e.abs.writes or self.e.jf.writes)
        self.assertFalse(self.e.load(MOVE+self.key))
        self.assertEqual(dict(before)[REQUEST+self.key],dict(self.e.db.execute('SELECT * FROM state'))[REQUEST+self.key])

    def test_variant_evidence_retains_correct_cut_and_approval(self):
        self.setup_episode(True)
        self.p.duration=765
        self.assertTrue(self.resolution())
        note=self.e.load('_pine_transition:'+self.key)
        self.assertEqual(note['mode'],'personal_route')
        self.assertEqual(note['version']['own_duration'],765)
        self.assertEqual(self.e.load(state_key(self.key))['reviewed_source']['target'],'finished')
        self.assertFalse(self.e.load('_pine_alias:'+self.key))
        self.assertFalse(self.e.abs.writes or self.e.jf.writes or self.p.posts)
        self.assertEqual(self.cycle(False)['proposed'],1)

    def test_history_race_pending_account_collision_and_player(self):
        self.setup_episode(True)
        e=self.e
        old=e.load(self.key)
        for change in (dict(candidate={'id':'x'}),dict(pending={'id':'other'}),dict(manual_choice={'source':'abs'})):
            e.save(self.key,dict(old,**change))
            self.assertFalse(self.resolution())
        e.save(self.key,old)
        e.jf.active.add(self.m['jf']['id'])
        with self.assertRaises(Refused):self.resolution()
        e.jf.active.clear()
        e.save('_podcast:other:episode',dict(pine_raw=old['pine_raw']))
        with self.assertRaises(Refused):self.resolution()
        e.save('_podcast:other:episode',{})
        self.p.receipts.append(dict(podcast=self.p.feed,episode=self.m['enclosure_url'],action='new',timestamp='2031-02-01T10:00:00Z'))
        with self.assertRaises(Refused):self.resolution()
        self.assertFalse(e.load(MOVE+self.key))
        self.assertFalse(self.p.posts)

    def test_never_infer_reset_from_missing_or_overwrite_explicit_reset(self):
        local=dict(status='finished',position=100)
        fresh=dict(status='not_started',position=0,missing=True)
        for native,receipt in [(fresh,fresh),(local,dict(fresh,missing=False))]:
            with self.assertRaises(Refused):
                decision(dict(abs=local,jf=local,pinepods=native,gpodder=receipt),None,{},status_only=False,primary='pinepods')

    def test_deferred_cut_is_checked_once_in_maintenance(self):
        self.setup_episode(True)
        self.p.duration=765
        self.p._verify_sync_mode=lambda:'both'
        self.p._write_gpodder=self.p.write_action
        with patch('podcast_media_queue.podcast_window',return_value=(False,'today')):
            self.assertEqual(self.cycle()['file_checks_pending'],1)
            with patch.object(self.p,'_native_catalog',side_effect=AssertionError):
                self.assertEqual(self.cycle()['waiting'],1)
            self.assertFalse(self.p.posts)
        with patch('podcast_media_queue.podcast_window',return_value=(True,'today')):
            self.assertEqual(self.cycle()['synced'],1)
            self.assertEqual(self.cycle()['file_checks_pending'],0)
        self.assertFalse(self.e.load('_pine_move_wait:'+self.key))
        self.assertEqual(len(self.p.posts),1)

    def test_return_to_original_status_route_allows_new_activity(self):
        self.setup_episode(True)
        self.p._verify_sync_mode=lambda:'both'
        self.p._write_gpodder=self.p.write_action
        self.p.duration=765
        self.assertTrue(self.resolution())
        self.assertTrue(self.cycle()['ok'])
        self.p.active=self.m['enclosure_url']
        self.assertFalse(self.cycle()['ok'])
        self.attest()
        self.assertTrue(self.resolution())
        self.assertNotIn('old_actions',self.e.load('_pine_transition:'+self.key)['route'])
        self.assertTrue(self.cycle()['ok'])
        self.p.receipts.append(dict(self.p.receipts[0],timestamp='2033-06-01T10:00:00Z'))
        self.assertTrue(self.cycle()['ok'])

    def test_return_before_resolution_discards_request(self):
        self.setup_episode()
        self.p.active=self.m['enclosure_url']
        self.assertTrue(self.cycle()['ok'])
        self.assertFalse(self.e.load(REQUEST+self.key))
        self.assertFalse(self.e.load(MOVE+self.key))

    def test_disappearing_proof_and_progress(self):
        self.setup_episode(True)
        moves=Moves(PodcastCoordinator(self.e.b),[self.m])
        self.path.write_text('{}')
        with self.assertRaises(Refused):moves.resolve(self.m)
        self.assertFalse(self.e.load(MOVE+self.key))
        fresh=dict(status='not_started',position=0,missing=True)
        for peer in ('abs','jf','pinepods'):
            with self.assertRaises(Refused):
                decision(dict(abs=fresh,jf=fresh,pinepods=fresh,gpodder=fresh),None,
                         {peer:dict(status='finished',position=100)},status_only=True,primary='pinepods')

    def test_duplicate_local_guid(self):
        self.setup_episode()
        c=PodcastCoordinator(self.e.b)
        with self.assertRaises(Refused):
            Moves(c,[self.m,dict(self.m,id='another')]).resolve(self.m)
        self.assertFalse(self.e.load(MOVE+self.key))
