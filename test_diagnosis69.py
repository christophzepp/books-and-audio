"""End-to-end offline tests. Only provider transport and real media writes are replaced."""
import contextlib
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from cryptography.fernet import Fernet
import ai22
import diagnosis69 as d
import problems68 as p
import reports22
import runtime22
from operations22 import Operations, digest


class Routes(unittest.TestCase):
    def setUp(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.now = int(time.time())
        self.db = Operations(root=path/'test', key=Fernet.generate_key(), clock=lambda: self.now)
        self.cfg = dict(p.DEFAULT, media='review', allow_remux=True, server='off', ai='review')
        self.db.put(p.CONFIG, self.cfg)
        self.ctx = runtime22.context(self.db)
        self.ctx.update(media_allowed=lambda: True, import_lock=lambda: contextlib.nullcontext(True))
        self.model = self.enterContext(patch('ai22.providers.complete',
            return_value=(json.dumps(dict(candidate_id=None, confidence=.88, reason='Index prüfen')), 51, 22)))
        self.source = Mock()
        self.item = dict(key='internal-id', title='Private /data/Film.mkv', risk='replace', action='remux',
                         reason='Indexfehler', proposal='Container erneuern', details={'fingerprint': 'private'},
                         metadata={'title':'Private movie'}, evidence={'bytes': 2034, 'sha256':'secret789',
                         'seconds':83, 'audio_tracks':['aac:de:2','anything/secret'], 'status':'index'})
        self.source.scan.return_value = [self.item]
        self.enterContext(patch.object(p, 'adapter', return_value=self.source))
        self.enterContext(patch.object(p, 'WAKE', threading.Event()))
        p.observe(self.db, 'media', [self.item], self.cfg)

    def call(self, cmd='state', **params):
        return ai22.handle(cmd, params, self.ctx)

    def grant(self, task='video.remux', fields=None):
        target = self.call('profile', name=task, provider='OpenAI', url='https://example.org/v1',
                           key='private-test', fields=['diagnosis','metadata'])
        self.assertTrue(self.call('probe', id=target['id'], model='test')['ok'])
        profile = self.call()['profiles'][target['id']]
        target = dict(profile=target['id'], model='test', revision=profile['revision'])
        self.call('task', task=task, selection='own', mode='auto', target=target, grants=[target],
                  fields=fields or ['diagnosis'], revision=self.call()['tasks'][task]['revision'])
        self.model.reset_mock()

    def row(self):
        return p.read(self.db)['items'][digest(['media', self.item['key']])]

    def request(self, action, **params):
        row = self.row()
        query = dict(revision=digest(self.cfg), confirm=True, id=row['id'], rev=row['rev'])
        return p.handle(action, {**query, **params}, self.ctx)

    def test_real_router_scoped_cache_redaction_and_spend(self):
        self.grant()
        self.request('ai')
        result = self.row()['ai']
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['basis'], 'unknown')
        self.assertEqual(result['tokens'], 73)
        prompt = self.model.call_args.args[4]
        for value in ('Private', '/data', 'secret789', 'internal-id', 'fingerprint', 'anything'):
            self.assertNotIn(value, prompt)
        for value in ('Indexfehler', 'seconds=83', 'audio_1=aac:de:2', 'Verlauf'):
            self.assertIn(value, prompt)
        self.request('ai')
        self.assertTrue(self.row()['ai']['cached'])
        self.assertEqual(self.model.call_count, 1)
        for variation in (dict(key='other'), dict(details={'fingerprint':'new'})):
            answer = d.advise(self.ctx, {**self.item, **variation}, 'media', history=self.row()['history'],
                              revision=[self.row()['proof'],self.row()['rev']])
            self.assertFalse(answer['cached'])
        self.assertEqual(self.model.call_count, 3)
        self.assertEqual(self.call()['pending'], 0)
        self.source.execute.assert_not_called()
        report = reports22.metrics(self.db.root, self.now-60, self.now+60)
        self.assertIn('ohne Preis', report)
        self.assertIn('1 Cachetreffer', report)
        self.assertNotIn('KI-Kosten 0.0', report)

    def test_metadata_only_and_missing_issue_never_contact_provider(self):
        self.grant(fields=['metadata'])
        self.request('ai')
        self.assertEqual(self.row()['ai']['code'], 'diagnosis')
        answer = d.advise(self.ctx, dict(self.item,reason='https://private.example/a token=secret'), 'media')
        self.assertEqual(answer['code'], 'no_data')
        self.model.assert_not_called()

    def test_metadata_grant_and_bounded_history(self):
        self.grant(fields=['metadata','diagnosis'])
        history = [dict(state='held',message='should not be seen')]*30
        result = d.advise(self.ctx, self.item, 'media', history=history)
        self.assertTrue(result['ok'])
        prompt = self.model.call_args.args[4]
        self.assertIn('Private movie', prompt)
        self.assertEqual(prompt.count('held'), 10)
        self.assertNotIn('should not be seen', prompt)

    def test_decision_result_learning_and_revocation(self):
        with self.assertRaises(ValueError):
            self.request('learn')
        self.request('approve')
        self.source.execute.return_value = dict(state='resolved',message='Ton und Bild geprüft',performed=True)
        p.tick(self.ctx, threading.Event())
        receipt = self.row()['receipt']
        self.assertTrue(receipt['verified'])
        self.assertEqual(receipt['decision'], 'approved')
        self.request('learn')
        self.grant('maintenance.outcome')
        self.request('outcome')
        self.assertTrue(self.row()['outcome']['ok'])
        self.assertIn('Ton und Bild geprüft', self.model.call_args.args[4])
        self.assertIn('Indexfehler', self.model.call_args.args[4])
        other = dict(self.item, key='similar')
        different = dict(self.item, key='different', reason='Andere Ursache')
        p.observe(self.db, 'media', [other, different], self.cfg)
        rows = {r['id']:r for r in p.view(self.db, {})['entries']}
        case = rows[digest(['media','similar'])]
        self.assertEqual(case['state'], 'review')
        self.assertEqual(case['learned']['proposal'], self.item['proposal'])
        self.assertIsNone(rows[digest(['media','different'])]['learned'])
        self.grant()
        self.request('ai',id=case['id'],rev=case['rev'])
        self.assertIn('Vergleichbare bestätigte Korrektur', self.model.call_args.args[4])
        self.source.execute.assert_called_once()
        saved, = p.view(self.db, {})['examples']
        with self.assertRaises(ValueError):
            self.request('forget',id=saved['key'],rev='stale')
        self.request('forget',id=saved['key'],rev=saved['rev'])
        self.assertFalse(p.view(self.db, {})['examples'])

    def test_no_learning_on_ambiguous_or_unconfirmed_receipt(self):
        self.request('approve')
        self.source.execute.return_value = dict(state='resolved')
        p.decide(self.ctx, self.cfg, self.row())
        self.assertEqual(self.row()['state'], 'uncertain')
        self.assertFalse(self.row()['receipt']['verified'])
        with self.assertRaises(ValueError):
            self.request('learn')
        p.observe(self.db, 'media', [dict(self.item,state='resolved',reason='Wieder lesbar')], self.cfg)
        self.assertEqual(self.row()['item']['reason'], 'Indexfehler')
        self.assertEqual(self.row()['receipt']['source'], 'scan')
        with self.assertRaises(ValueError):
            self.request('learn')

    def test_bounded_retry_transient_only(self):
        self.cfg.update(ai='auto',interval=5)
        self.db.put(p.CONFIG, self.cfg)
        self.ctx['ai_incident'] = mock = Mock(return_value=dict(ok=False,code='http_503'))
        for step in (0, 301, 302, 605, 5000):
            self.now += step
            p.tick(self.ctx, threading.Event())
        self.assertEqual(mock.call_count, 3)
        self.assertEqual(self.row()['ai_retry'],0)
        mock.return_value = dict(ok=False, code='denied')
        self.request('ai')
        self.now += 4000
        p.tick(self.ctx, threading.Event())
        self.assertEqual(mock.call_count, 4)
        self.source.execute.assert_not_called()

    def test_changed_evidence_during_request_and_no_duplicate(self):
        def changed(*args):
            self.assertIsNone(p.assess(self.ctx, self.cfg, self.row()))
            p.observe(self.db, 'media', [dict(self.item, reason='Neuer Befund')], self.cfg)
            return dict(ok=True, reason='Alte Belege')
        self.ctx['ai_incident'] = Mock(side_effect=changed)
        with self.assertRaises(ValueError):
            self.request('ai')
        self.assertIsNone(self.row()['ai'])
        self.assertEqual(self.row()['item']['reason'], 'Neuer Befund')
        self.ctx['ai_incident'].assert_called_once()

    def test_legacy_config_and_unchanged_approval_survive_upgrade(self):
        old = {k:v for k,v in self.cfg.items() if k not in ('night','library')}
        self.db.put(p.CONFIG,old)
        self.assertEqual(p.policy(self.db), self.cfg)
        data = p.read(self.db)
        row, = data['items'].values()
        row.update(state='approved', grant=digest([row['proof'], old]))
        self.db.put(p.LEDGER,data)
        self.source.execute.return_value = dict(state='resolved',message='Bestätigt')
        p.tick(self.ctx,threading.Event())
        self.source.execute.assert_called_once()
        self.assertEqual(self.row()['state'], 'resolved')
        self.assertEqual(self.db.get(p.CONFIG), old)

    def test_legacy_video_approval_bound_to_exact_file_proof(self):
        old = dict(self.item, key='video63.123', details={'proof':'x'}, evidence={'bytes':2034})
        del old['metadata']
        p.observe(self.db, 'media', [old], self.cfg)
        def row():
            return p.read(self.db)['items'][digest(['media', old['key']])]
        self.request('approve', id=row()['id'], rev=row()['rev'])
        new = dict(old, evidence=dict(old['evidence'], check='index',duration_seconds=83,audio_tracks=['aac:de:2']))
        p.observe(self.db, 'media', [new], self.cfg)
        self.assertEqual(row()['state'],'approved')
        self.assertTrue(p.grant_valid(row(), self.cfg))
        p.observe(self.db, 'media', [dict(new, details={'proof':'changed'})], self.cfg)
        self.assertNotIn('grant',row())

    def test_untyped_legacy_server_records_do_not_leave_host(self):
        self.assertFalse(d.snapshot(dict(reason='Private Meldung'), 'server', 'review', []))

    def test_offline_areas_and_write_boundary(self):
        self.cfg.update(ai='auto', media='off', library='observe', night='observe')
        self.db.put(p.CONFIG,self.cfg)
        self.ctx.update(ai_incident=Mock(return_value={'ok':True,'reason':'OK'}),
                        media_allowed=Mock(side_effect=AssertionError),import_lock=Mock(side_effect=AssertionError))
        self.source.scan.side_effect = [[dict(self.item,task=task)] for task in ('music.quality','maintenance.snapraid')]
        self.source.daily.return_value=0
        with patch.object(self.db,'notify') as notify:
            p.tick(self.ctx,threading.Event())
            notify.assert_not_called()
        self.assertEqual([x.args[0] for x in self.ctx['ai_incident'].call_args_list],
                         ['music.quality','maintenance.snapraid'])
        self.ctx['media_allowed'].assert_not_called()
        self.ctx['import_lock'].assert_not_called()
        self.source.execute.assert_not_called()
        for key in ('library','night'):
            with self.assertRaises(ValueError):
                p.validate({**self.cfg,key:'auto'})

    def test_scanner_exception_is_a_case_not_a_media_repair(self):
        self.cfg.update(ai='auto',media='auto',limit=1)
        self.db.put(p.CONFIG,self.cfg)
        self.ctx['ai_incident']=Mock(return_value={'ok':True,'reason':'OK'})
        self.source.scan.side_effect=PermissionError('/private/confidential/my_movie.mp4')
        p.tick(self.ctx,threading.Event())
        case=p.read(self.db)['items'][digest(['media','scanner69.media'])]
        task,content,_=self.ctx['ai_incident'].call_args.args
        self.assertEqual(task,'maintenance.repair')
        self.assertNotIn('confidential',json.dumps([content,case]))
        self.assertIn('code=access',content['evidence'])
        self.source.execute.assert_not_called()
        self.now+=301
        self.source.scan.side_effect=None
        p.tick(self.ctx,threading.Event())
        updated=p.read(self.db)['items'][case['id']]
        self.assertEqual(updated['state'],'resolved')
        self.assertFalse(p.public(updated)['canLearn'])

    def test_series_hint_bound_to_one_active_catalog_issue(self):
        import series22
        self.cfg['library']='observe'
        self.db.put(p.CONFIG,self.cfg)
        self.ctx['ai_incident']=Mock(return_value={'ok':True,'reason':'Sammelausgabe prüfen'})
        row=dict(id='1',series='Reihe',title='Folge 5',source='/private',fileCount=1,
                 book=dict(seriesNumber=2),state='aligned')
        with series22.database(self.ctx) as db:
            series22.save(db,row)
            item,=series22.status(db,{'view':'numbering'})['entries']
        data=dict(proof=item['proof'],confirmed=True,reason='UNTRUSTED')
        result=series22.handle('numbering69',data,self.ctx)
        self.assertTrue(result['ok'])
        task,content,_=self.ctx['ai_incident'].call_args.args
        self.assertEqual(task,'series.numbering')
        self.assertIn('Katalog 2',content['issue'])
        self.assertNotIn('UNTRUSTED',str(content))
        self.assertNotIn('private',str(content))
        with series22.database(self.ctx) as db:
            series22.save(db,dict(row,title='Folge 2'))
        with self.assertRaises(ValueError):
            series22.handle('numbering69',data,self.ctx)
        self.ctx['ai_incident'].assert_called_once()
