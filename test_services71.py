"""Private, offline integration checks for domain results despite healthy processes."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cryptography.fernet import Fernet
import cardcal26
import livetv26
from operations22 import Operations
import services71
import test_rpodder_sync27 as extra


class Results(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ops = Operations(self.root, Fernet.generate_key(), lambda: 1700000000)

    def notices(self, key):
        with self.ops.transaction(False) as con:
            return [r[0] for r in con.execute("SELECT level FROM notices WHERE k=? ORDER BY seq", (key,))]

    def fact(self, key):
        result = self.ops.get('services71.' + key, {})
        self.assertEqual(set(result), {'status','cause','count','at'})
        return result

    def connector(self):
        r = extra.RPodderExchangeTests()
        self.addCleanup(r.doCleanups)
        r.setUp()
        r.store.operations71 = self.ops
        r.cycle()
        return r

    def test_conflict_despite_reachable_then_reconciled(self):
        key = services71.PODCASTS
        r = self.connector()
        r.remote.append(321)
        r.pine.play(123)
        for _ in range(2):
            self.assertEqual(r.cycle()['stats']['conflicts'], 1)
        self.assertEqual(self.notices(key), ['critical'])
        self.assertEqual(self.fact(key)['cause'], 'podcast_conflict')
        self.assertFalse(r.remote.posts or r.pine.log)
        r.pine.play(321)
        self.assertEqual(r.cycle()['stats']['conflicts'], 0)
        self.assertEqual(self.fact(key)['status'], 'ok')
        self.assertEqual(self.notices(key), ['critical','recovered'])

    def test_anonymous_incidents_reach_the_correct_module(self):
        import links71
        for key, cause, page in [(services71.PODCASTS,'podcast_conflict','podcasts'),
                                 (services71.TASKS,'task_failed','cardcal26'),
                                 (services71.STREAMS,'stream_unavailable','livetv26')]:
            services71._publish(self.ops,key,cause,2)
            result = dict(links71.incident_rows(self.ops,current=True))[key]
            self.assertEqual(result['page71'],page)
            self.assertEqual(result['evidence']['count'],2)
            self.assertEqual(result['evidence']['cause'],cause)
            self.assertEqual(len(result['notices71']),1)

    def test_lost_receipt_despite_accepted_write(self):
        key = services71.PODCASTS
        r = self.connector()
        r.remote.lost = True
        r.pine.play(132)
        self.assertTrue(r.cycle()['_uncertain'])
        self.assertEqual(self.fact(key)['cause'], 'podcast_unconfirmed')
        r.remote.lost = False
        r.cycle()
        self.assertEqual(self.notices(key), ['critical','recovered'])
        self.assertEqual(len(r.remote.posts),1)

    def test_tasks_error_disables_automation_and_stays_visible_until_reenabled(self):
        key = services71.TASKS
        previous = dict(enabled=True,automatic=True,busy=True,interval=900)
        self.ops.put(cardcal26.POLICY,previous)
        cardcal26._record(self.ops, previous, cardcal26._failure('once','task-run-failed'), '')
        stopped = self.ops.get(cardcal26.POLICY,{})
        self.assertFalse(stopped['automatic'])
        self.assertTrue(stopped['autoStopped71'])
        self.assertEqual(self.fact(key)['cause'],'automatic_stopped')
        cardcal26._record(self.ops,stopped,dict(action='check',status='ok',counts={},conflicts=0), '')
        self.assertEqual(self.notices(key),['critical'])
        with patch.object(cardcal26,'_probe',return_value=(None,{},'')):
            self.assertTrue(cardcal26.handle('state',{},self.ops)['autoStopped71'])
        services71.tasks(self.ops,dict(automatic=True,runs=[dict(status='ok')]))
        self.assertEqual(self.notices(key),['critical','recovered'])

    def test_streams_only_same_channel_repeats_count_and_stale_is_no_receipt(self):
        key = services71.STREAMS
        now = [0]
        fail = set()
        def fetch(url):
            if url in fail:
                raise TimeoutError('private detail')
            return b'#EXTM3U\n'
        cache = livetv26.MasterCache({'private-channel':'secret','test':'other'}, fetcher=fetch,
                                     clock=lambda:now[0],cache=10,stale=80,
                                     observe=services71.StreamChecks(self.ops))
        cache.get('private-channel')
        fail.add('secret')
        now[0] = 15
        with self.assertLogs(level='WARNING'):
            for _ in range(2):
                cache.get('private-channel')
            self.assertFalse(self.notices(key))
            cache.observe = services71.StreamChecks(self.ops)
            for _ in range(2):
                self.assertEqual(cache.get('private-channel'),b'#EXTM3U\n')
        cache.get('test')
        self.assertEqual(self.notices(key),['critical'])
        self.assertEqual(self.fact(key)['count'],1)
        self.assertNotIn('private-channel',str(self.ops.get(services71.STREAM_STATUS,{})))
        fail.clear()
        cache.get('private-channel')
        self.assertEqual(self.notices(key),['critical','recovered'])
        self.assertEqual(self.fact(key)['status'],'ok')
