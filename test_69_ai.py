"""Offline checks for scoped AI routing, actual cost receipts and the authenticated UI."""
import json
import time
import unittest
import uuid
from unittest.mock import patch

from cryptography.fernet import Fernet

import ai22
import costs46
import music_identity52
import runtime22
import test_ai22 as fixture
from ai22_providers import AIError, Completion
from operations22 import Operations


ANSWER = json.dumps(dict(confidence=.8, reason='Zielbestätigung fehlt.', candidate_id=None))
TASK = 'maintenance.kopia'
PAYLOAD = dict(issue='Beleg fehlt', status='waiting', evidence=['records=0'], title='Privater Titel',
               service='Privater Dienst', path='/private/file')


class Scoped(unittest.TestCase):
    setUp = fixture.Policy.setUp
    profile = fixture.Policy.profile
    task = fixture.Policy.task
    call = fixture.Policy.call

    def enable(self, **kw):
        model = self.profile(fields=['diagnosis', 'metadata'], **kw)
        self.task(model, TASK)
        self.model.return_value = (ANSWER, 19, 7)
        return model

    def advise(self, scope='a'*64, **changes):
        return ai22.invoke(TASK, {**PAYLOAD, **changes}, self.ctx, case_scope=scope)

    def test_new_tasks_do_not_inherit_grants(self):
        target = self.profile(fields=['diagnosis'])
        self.task(target, 'maintenance.repair', fields=['diagnosis'])
        for area in ai22.AREAS:
            self.call('area', area=area, target=target)
        state = self.call()
        self.assertEqual(len(ai22.INCIDENT_ONLY), 15)
        self.assertEqual(set(state['health69']), set(ai22.TASKS))
        for task in ai22.INCIDENT_ONLY:
            self.assertEqual(state['tasks'][task]['fields'], ['diagnosis'])
            self.assertEqual(state['tasks'][task]['grants'], [])
            self.assertEqual(state['health69'][task]['code'], 'denied')
            self.assertEqual(ai22.invoke(task, PAYLOAD, self.ctx, case_scope='b'*64)['code'], 'denied')
        self.model.assert_not_called()
        self.assertEqual(self.call()['tasks']['maintenance.repair']['grants'], [target])

    def test_incident_scope_separates_cache_without_metadata_tools_or_grants(self):
        self.enable()
        with ai22.database(self.ctx) as conn:
            rule = ai22.load(conn, 'task:' + TASK)
            ai22.save(conn, 'task:' + TASK, dict(rule, tools=['module_status'], rounds=1))
        with patch('mcp22.diagnostic') as tools:
            answer = self.advise()
            self.assertTrue(answer['ok'])
            self.assertEqual(answer['mode'], 'hint')
            self.assertEqual(answer['input_tokens'], 19)
            self.assertFalse(answer['cached'])
            self.assertEqual(answer['basis'], 'unknown')
            self.assertTrue(self.advise()['cached'])
            self.assertFalse(self.advise('b'*64)['cached'])
            tools.assert_not_called()
        self.assertEqual(self.model.call_count, 2)
        prompt = self.model.call_args.args[4]
        self.assertEqual(json.loads(prompt), dict(issue='Beleg fehlt', status='waiting', evidence=['records=0']))
        self.assertNotIn('a'*64, str(self.model.call_args))
        state = self.call()
        self.assertEqual(state['pending'], 0)
        self.assertNotIn('Privater Titel', str(state))
        self.assertEqual(state['health69'][TASK]['live']['case_scope'], 'b'*64)
        self.assertEqual(state['attempts'][1]['saved_tokens'], 26)

    def test_missing_issue_or_diagnosis_is_blocked_locally(self):
        p = self.enable()
        for change in (dict(issue=''), dict(issue='  '), dict(issue='/local/path'), dict(issue=2),
                       dict(candidates=[]), dict(scope='server-local')):
            self.assertFalse(self.advise(**change)['ok'])
        self.task(p, TASK, fields=['metadata'])
        self.assertEqual(self.advise()['code'], 'diagnosis')
        self.assertEqual(self.call()['health69'][TASK]['code'], 'diagnosis')
        self.model.assert_not_called()

    def test_production_case_and_second_never_create_proposals(self):
        a, b = [self.profile(name=n, fields=['diagnosis']) for n in ('a', 'b')]
        self.task(a, 'books.match', grants=[a,b], second=b, mode='review')
        self.model.return_value = ANSWER, 12, 4
        result = ai22.invoke('books.match', PAYLOAD, self.ctx, case_scope='f'*64)
        self.assertTrue(result['ok'])
        self.assertEqual(result['mode'], 'hint')
        self.assertEqual(result['second']['mode'], 'hint')
        self.assertIsNone(result['candidate_id'])
        self.assertEqual(self.call()['pending'], 0)

    def test_synthetic_check_ignores_client_data_and_mcp_and_never_uses_cache(self):
        self.enable()
        self.ctx['ai_context'] = lambda task: self.fail('No real example requested')
        with patch('mcp22.diagnostic') as tools:
            view = self.call('check69.preview', task=TASK)
            args = dict(task=TASK, preview_id=view['preview_id'], data=PAYLOAD)
            self.assertEqual(self.call('check69.run', **args)['code'], 'preview')
            self.model.assert_not_called()
            for _ in range(2):
                result = self.call('check69.run', confirmed=True, **args)
                self.assertTrue(result['ok'])
                self.assertEqual(result['mode'], 'hint')
                self.assertFalse(result['cached'])
            tools.assert_not_called()
        self.assertEqual(self.model.call_count, 2)
        self.assertNotIn('Beleg fehlt', str(self.model.call_args))
        self.assertEqual(json.loads(self.model.call_args.args[4]), view['data'])
        self.assertEqual(self.model.call_args.args[3], view['system'])
        status = self.call()['health69'][TASK]
        self.assertNotIn('live', status)
        self.assertEqual(status['check']['status'], 'ok')
        with ai22.database(self.ctx) as conn:
            for table in ('answers', 'proposals'):
                self.assertEqual(conn.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0], 0)

    def test_inherited_arr_uses_parent_and_changed_grant_fails_closed(self):
        a = self.profile()
        self.task(a)
        self.model.return_value = ANSWER, 16, 5
        task = 'music.match.lidarr'
        view = self.call('check69.preview', task=task)
        self.assertEqual(view['owner'], 'music.match')
        args = dict(task=task, preview_id=view['preview_id'], confirmed=True)
        self.assertTrue(self.call('check69.run', **args)['ok'])
        self.task(a, task, grants=[])
        self.assertEqual(self.call('check69.run', **args)['code'], 'stale')
        view = self.call('check69.preview', task=task)
        self.assertEqual(self.call('check69.run', **dict(args, preview_id=view['preview_id']))['code'], 'denied')
        self.assertEqual(self.model.call_count, 1)
        self.assertEqual(self.call()['health69'][task]['check']['status'], 'denied')

    def test_stale_price_and_insufficient_budget_fail_without_paid_call(self):
        p = self.enable()
        args = dict(task=TASK, confirmed=True, preview_id=self.call('check69.preview', task=TASK)['preview_id'])
        self.call('budget46', revision=0, day=.0001, month=0, rates=[])
        self.assertEqual(self.call('check69.run', **args)['code'], 'stale')
        self.assertEqual(self.call()['health69'][TASK]['code'], 'price')
        self.assertEqual(self.advise()['code'], 'price')
        self.call('budget46', revision=1, day=.0001, month=0, rates=[dict(p, input=100, output=100)])
        args['preview_id'] = self.call('check69.preview', task=TASK)['preview_id']
        self.assertEqual(self.call('check69.run', **args)['code'], 'budget')
        self.assertEqual(self.call()['health69'][TASK]['check']['basis'], 'blocked')
        self.model.assert_not_called()

    def test_fallback_costs_and_cache_estimates_are_separate(self):
        a = self.profile('a', fields=['diagnosis'], rate=2)
        b = self.profile('b', fields=['diagnosis'])
        self.task(a, TASK, fallback=[b], grants=[a,b])
        self.model.side_effect = [AIError('timeout'), Completion((ANSWER, 22, 16), .004), AIError('timeout')]
        self.assertEqual(self.advise()['basis'], 'provider')
        cached = self.advise()
        self.assertEqual((cached['cost'], cached['tokens'], cached['avoided']), (0, 0, .004))
        state = self.call()
        self.assertEqual(state['health69'][TASK]['failure']['status'], 'timeout')
        self.assertEqual(state['health69'][TASK]['success']['profile'], b['profile'])
        provider = next(t for t in state['totals'] if t['task']==TASK and t['model']=='b')
        self.assertEqual(provider['provider'], .004)
        self.assertEqual(provider['avoided'], .004)
        self.assertEqual(provider['cache'], 1)
        self.assertEqual(provider['saved_tokens'], 38)
        self.assertEqual(provider['unknown'], 0)
        self.assertGreater(state['budget46']['usageDay']['reserved'], 0)

    def test_persistent_basis_and_expiry(self):
        now = int(time.time())
        with ai22.database(self.ctx) as conn:
            for i in range(155):
                rid = conn.execute('INSERT INTO ledger(at,status,cost,task) VALUES(?,?,?,?)',
                                   (now, 'ok', .25, TASK)).lastrowid
                costs46.receipt(conn, rid, 'provider' if i < 2 else 'estimate', 12, 8)
            conn.execute('INSERT INTO ledger(at,status,cost,task) VALUES(?,?,?,?)', (now,'ok',0,TASK))
            usage = costs46.usage(conn, now-1, now+1)
            self.assertEqual(usage['provider'], .5)
            self.assertEqual(usage['estimate'], 153*.25)
            self.assertEqual(usage['unknown'], 1)
            self.assertEqual(len(ai22.load(conn, 'receipts46')), 150)
            conn.execute('UPDATE ledger SET at=? WHERE id=?', (now - 91*86400, 1))
        self.enable()
        with ai22.database(self.ctx) as conn:
            self.assertIsNone(ai22.load(conn, 'receipt69:1'))
            self.assertTrue(ai22.load(conn, 'receipt69:2'))

    def test_identity52_is_visible_with_real_ledger_route_and_cache(self):
        from test_music_identity52 import SOURCE, reply
        p = self.profile()
        self.task(p, 'music.match.lidarr')
        self.model.side_effect = reply
        for _ in range(2):
            music_identity52.identify(self.ctx, [SOURCE])
        state = self.call()
        h = state['health69']['music.match.lidarr']
        self.assertEqual(h['success']['route'], 'identity52.primary')
        self.assertEqual(h['live']['basis'], 'cache')
        aggregate = next(r for r in state['totals'] if r['task']=='music.match.lidarr')
        self.assertEqual((aggregate['tokens'], aggregate['unknown'], aggregate['saved_tokens']), (87, 1, 87))
        self.assertNotIn('Demo Artist', str(state))

    def test_authenticated_gui_worker_round_trip(self):
        from test_admin_web import WebTests
        web = WebTests()
        web.setUp()
        self.addCleanup(web.tearDown)
        ops = web.server.operations = Operations(web.root, Fernet.generate_key())
        self.ctx = runtime22.context(ops)
        self.assertEqual(web.request('GET', '/ai22.js')[0], 200)
        web.bootstrap()
        self.enable()

        def dispatch(action, params):
            job = dict(module='ai22', id=uuid.uuid4().hex, action=action, payload=params)
            self.assertEqual(web.request('POST','/api/modules',job,csrf=False)[0],403)
            self.assertEqual(web.request('POST','/api/modules',job)[0],202)
            self.assertTrue(runtime22.execute(ops, 'ai22', ai22, self.ctx))
            code, body, _ = web.request('GET', '/api/modules/'+job['id'])
            self.assertEqual(code, 200)
            result = json.loads(body)
            self.assertEqual(result['state'], 'done', result)
            self.assertNotIn(fixture.KEY, str(result))
            return result['result']

        view = dispatch('check69.preview', dict(task=TASK))
        self.assertTrue(dispatch('check69.run', dict(task=TASK, confirmed=True, preview_id=view['preview_id']))['ok'])
        self.assertTrue(self.ctx['ai_incident'](TASK, PAYLOAD, 'b'*64)['ok'])
        h = dispatch('state', {})['health69'][TASK]
        self.assertEqual(h['check']['status'], h['live']['status'])
        self.assertEqual(h['live']['basis'], 'unknown')
