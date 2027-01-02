"""Offline review and diagnosis transitions. No provider, host or media I/O."""
import json
import threading
import unittest
from unittest.mock import patch

import ai22
import problems68
import test_ai22
import test_diagnosis69


class Routing(unittest.TestCase):
    def fixture(self, cls):
        x=cls()
        self.addCleanup(x.doCleanups)
        x.setUp()
        return x

    def diagnostic(self):
        x=self.fixture(test_diagnosis69.Routes)
        x.cfg.update(ai='auto',interval=5,media='review',night='off',server='off')
        x.db.put(problems68.CONFIG,x.cfg)
        def scan():
            x.now+=301
            problems68.tick(x.ctx, threading.Event())
            x.source.execute.assert_not_called()
            return x.row()['ai']
        x.scan=scan
        return x

    def test_26_resumes_once_after_grant_and_only_for_its_policy(self):
        x=self.diagnostic()
        self.assertEqual('off',x.scan()['code'])
        self.assertEqual('off',x.scan()['code'])
        x.grant()
        self.assertTrue(x.scan()['ok'])
        self.assertEqual(1,x.model.call_count)
        for i in range(2):
            x.scan()
        self.assertEqual(1,x.model.call_count)
        # Unrelated assignments and saving the same settings do not re-spend.
        x.grant('video.replace')
        rule=x.call()['tasks']['video.remux']
        x.call('task',task='video.remux',**rule)
        x.scan()
        self.assertEqual(0,x.model.call_count)
        self.assertEqual(len(x.row()['evaluations']),2)
        x.grant()
        x.scan()
        x.scan()
        self.assertEqual(1,x.model.call_count)
        self.assertEqual(3,len(x.row()['evaluations']))

    def test_26_revocation_and_legacy_denial(self):
        x=self.diagnostic()
        x.grant()
        self.assertTrue(x.scan()['ok'])
        rule=x.call()['tasks']['video.remux']
        x.call('task',task='video.remux',**dict(rule,grants=[]))
        self.assertEqual(x.scan()['code'],'denied')
        self.assertEqual(1,x.model.call_count)
        self.assertEqual(1,x.row()['ai_attempts'])
        ledger=problems68.read(x.db)
        ledger['items'][x.row()['id']].pop('ai_policy72')
        x.db.put(problems68.LEDGER,ledger)
        x.call('task',task='video.remux',**dict(rule,revision=rule['revision']+1))
        self.assertTrue(x.scan()['ok'])
        self.assertEqual(2,x.model.call_count)
        self.assertFalse(problems68.assess(x.ctx,x.cfg,x.row(),automatic=True))
        self.assertEqual(2,x.model.call_count)

    def policy(self):
        x=self.fixture(test_ai22.Policy)
        x.target=x.profile()
        x.task(x.target)
        x.run_match=lambda svc=None: ai22.invoke('music.match',test_ai22.TEST,x.ctx,service=svc)
        x.switch=lambda mode: x.task(None,'music.match.lidarr',selection=mode,grants=[])
        return x

    def test_27_disabled_override_and_independent_sibling_decisions(self):
        x=self.policy()
        self.assertEqual('pending',x.run_match('lidarr')['review'])
        row=x.call()['reviews'][0]
        self.assertEqual(('music.match.lidarr','music.match'),(row['task'],row['owner']))
        x.switch('off')
        self.assertEqual('off',x.run_match('lidarr')['code'])
        self.assertTrue(x.call()['reviews'][0]['stale'])
        with self.assertRaises(ValueError):
            x.call('decide',id=row['id'],decision='accepted')
        x.call('decide',id=row['id'],decision='declined')
        self.assertEqual('pending',x.run_match('sonarr')['review'])
        x.switch('inherit')
        self.assertEqual('pending',x.run_match('lidarr')['review'])
        self.assertEqual(2,x.call()['pending'])
        reviews={r['task']:r for r in x.call()['reviews'] if r['state']=='pending'}
        x.call('decide',id=reviews['music.match.lidarr']['id'],decision='declined')
        self.assertIsNone(x.run_match('lidarr')['candidate_id'])
        self.assertEqual('pending',x.run_match('sonarr')['review'])
        self.assertEqual('pending',x.run_match()['review'])
        x.task(x.target,mode='review')
        self.assertTrue(all(r['stale'] for r in x.call()['reviews']))

    def test_27_round_trip_during_provider_call_cannot_authorize(self):
        x=self.policy()
        def reply(*args,**kwargs):
            x.switch('off')
            x.switch('inherit')
            return test_ai22.VALID,100,20
        x.model.side_effect=reply
        self.assertEqual('stale',x.run_match('lidarr')['code'])
        self.assertEqual(0,x.call()['pending'])

    def test_27_ambiguous_historical_service_rows_may_only_be_dismissed(self):
        x=self.policy()
        x.run_match()
        row=x.call()['reviews'][0]
        with ai22.database(x.ctx) as c:
            c.execute('UPDATE proposals SET sealed=?',(x.ctx['seal'](json.dumps({'reason':'Legacy'})),))
        self.assertTrue(x.call()['reviews'][0]['stale'])
        with self.assertRaises(ValueError):
            x.call('decide',id=row['id'],decision='accepted')
        x.call('decide',id=row['id'],decision='declined')

    def test_28_exact_boundary_then_single_new_proposal(self):
        x=self.policy()
        with patch.object(ai22.time,'time',return_value=1900000000) as clock:
            x.run_match('lidarr')
            row=x.call()['reviews'][0]
            x.call('decide',id=row['id'],decision='accepted')
            x.run_match('sonarr')
            clock.return_value+=90*86400
            self.assertEqual('accepted',x.run_match('lidarr')['review'])
            clock.return_value+=1
            for i in range(2):
                self.assertEqual('pending',x.run_match('lidarr')['review'])
            reviews=x.call()['reviews']
            self.assertEqual(2,len(reviews))
            self.assertEqual(2,x.call()['pending'])
            self.assertEqual({clock.return_value,row['at']},{r['at'] for r in reviews})
