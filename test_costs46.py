import concurrent.futures
import threading
import time
import unittest

import ai22
import ai22_providers
import costs46
import test_ai22 as fixture


class Budgets(unittest.TestCase):
    setUp = fixture.Policy.setUp
    profile = fixture.Policy.profile
    task = fixture.Policy.task
    call = fixture.Policy.call

    def limit(self, day=0, month=0, rates=None, revision=0):
        self.call('budget46', day=day, month=month, revision=revision, rates=rates or [])

    def test_calendar_and_global_budget_across_connections(self):
        day, month = costs46.periods(1738497600)
        self.assertEqual(time.gmtime(day)[3:6], (0, 0, 0))
        self.assertEqual(time.gmtime(month)[2:6], (1, 0, 0, 0))
        a, b = self.profile('a', rate=1), self.profile('b', rate=1)
        self.task(a)
        self.limit(month=0.01)
        self.model.return_value = ai22_providers.Completion((fixture.VALID, 100, 10), 0.011)
        result = ai22.invoke('music.match', fixture.TEST, self.ctx)
        self.assertEqual(result['basis'], 'provider')
        self.assertEqual(result['cost'], 0.011)
        hit = ai22.invoke('music.match', fixture.TEST, self.ctx)
        self.assertEqual((hit['cost'], hit['tokens'], hit['basis']), (0, 0, 'cache'))
        self.task(b)
        self.assertEqual(ai22.invoke('music.match', fixture.TEST, self.ctx)['code'], 'budget')
        self.assertEqual(self.model.call_count, 1)
        self.assertGreater(self.call()['budget46']['spentMonth'], 0.011)
        self.assertNotIn(fixture.KEY, str(self.call()['budget46']))

    def test_model_rates_and_invalid_budget(self):
        a = self.profile('a')
        self.task(a)
        self.limit(day=0.05)
        self.assertEqual(ai22.invoke('music.match', fixture.TEST, self.ctx)['code'], 'price')
        self.limit(day=0.05, revision=1, rates=[dict(a, input=2, output=8)])
        result = ai22.invoke('music.match', fixture.TEST, self.ctx)
        self.assertEqual(result['basis'], 'estimate')
        self.assertAlmostEqual(result['cost'], (233 * 2 + 44 * 8) / 1e6)
        for kw in (
            dict(revision=1),
            dict(day=True, revision=2),
            dict(day=-0.01, revision=2),
            dict(revision=2, rates=[dict(a, input=3, output=2)] * 2),
        ):
            with self.assertRaises(ValueError):
                self.limit(**kw)

    def test_model_bound_rates_and_profile_fallback(self):
        p = self.profile('a', rate=5)
        self.limit(day=0.05, rates=[dict(p, input=2, output=0)])
        self.task(p)
        res = ai22.invoke('music.match', fixture.TEST, self.ctx)
        self.assertAlmostEqual(res['cost'], (233 * 2 + 44 * 5) / 1e6)
        self.call(
            'profile', id=p['profile'], name='a', provider='OpenAI', url='https://other.invalid', key='test'
        )
        budget = self.call()['budget46']
        self.assertFalse(budget['rates'])
        self.assertEqual(budget['revision'], 2)

    def test_malformed_and_unknown_dont_make_reservation_disappear(self):
        p = self.profile('a', rate=12)
        self.task(p)
        self.model.return_value = ('invalid', None, None)
        self.assertFalse(ai22.invoke('music.match', fixture.TEST, self.ctx)['ok'])
        state = self.call()
        self.assertGreater(state['attempts'][0]['cost'], 0)
        self.assertEqual(state['budget46']['receipts'][-1]['basis'], 'reserved')
        self.assertEqual(costs46.settle(0.04, (0, 0), 3, 5, float('nan')), (0.04, 8, 'reserved'))

    def test_budget_counts_inflight_attempt(self):
        p = self.profile('a', rate=5)
        self.task(p)
        ready = threading.Event()
        end = threading.Event()

        def busy(*args):
            ready.set()
            end.wait(5)
            return fixture.VALID, 10, 5

        self.model.side_effect = busy
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            result = pool.submit(ai22.invoke, 'music.match', fixture.TEST, self.ctx)
            self.assertTrue(ready.wait(3))
            try:
                current = self.call()['budget46']['spentDay']
                self.limit(day=current + 0.000001)
                self.assertEqual(ai22.invoke('music.match', fixture.TEST, self.ctx)['code'], 'budget')
                self.assertEqual(self.model.call_count, 1)
            finally:
                end.set()
            self.assertTrue(result.result()['ok'])

    def test_two_accounts_same_model_not_a_second_opinion(self):
        a = self.profile('a')
        b = self.profile('A')
        with self.assertRaises(ValueError):
            self.task(a, second=b, grants=[a, b])

    def test_lidarr_scoped_check_requires_shared_identity(self):
        p = self.profile('a')
        self.task(p, 'music.match.lidarr')
        exact = dict(
            title='Titel',
            artist='Artist',
            candidates=[dict(title='Titel', artist='Artist', id='track:778')],
        )
        self.assertEqual(ai22.invoke('music.match', exact, self.ctx, service='lidarr')['mode'], 'auto')
        self.assertEqual(
            ai22.invoke('music.match', dict(exact, artist='Other'), self.ctx, service='lidarr')['mode'],
            'review',
        )
