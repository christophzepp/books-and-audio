"""Offline regression tests for Books & Audio's per-file search hints."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cryptography.fernet import Fernet

import ai22
from music_identity52 import identify

SOURCE = dict(id='internal-25', filename='02 - Demo Artist - A Demo.mp3', duration=189500)
HINT = dict(artist='Demo Artist', title='A Demo', album='Example',
            aliases=['D. Artist'], confidence=94, reason='Titel und Dateiname stimmen überein.')


def reply(*args):
    data = json.loads(args[4])
    return json.dumps({k: HINT for k in data}), 48, 39


class MusicIdentity52(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        vault = Fernet(Fernet.generate_key())
        self.ctx = dict(root=Path(tmp.name), seal=lambda text: vault.encrypt(text.encode()).decode(),
                        unseal=lambda sealed: vault.decrypt(sealed.encode()).decode())
        model = patch('ai22.providers.complete')
        self.complete = model.start()
        self.addCleanup(model.stop)
        self.complete.return_value = (json.dumps(dict(candidate_id=None, confidence=0, reason='Probe')), 24, 9)
        self.target = self.profile('model')
        self.configure()
        self.complete.reset_mock()
        self.complete.side_effect = reply

    def profile(self, name):
        pid = ai22.handle('profile', dict(provider='OpenAI', key='offline-only', name=name,
                                         url='https://api.openai.com/v1'), self.ctx)['id']
        status = ai22.handle('probe', dict(id=pid, model=name), self.ctx)
        self.assertTrue(status['ok'])
        with ai22.database(self.ctx) as conn:
            return ai22._ref(ai22._profiles(conn)[pid], name)

    def configure(self, **changes):
        task = 'music.match.lidarr'
        with ai22.database(self.ctx) as conn:
            revision = ai22._task(conn, task)['revision']
        fields = dict(task=task, selection='own', target=self.target, grants=[self.target],
                      revision=revision, mode='auto', tokens=2048, batch=50)
        ai22.handle('task', {**fields, **changes}, self.ctx)

    def test_filename_without_tags_catalog_or_local_ids_can_produce_search_terms(self):
        item = dict(SOURCE, folder='Demo Artist', album='Local Edition',
                    matches=['Other Matching Audio'], aliases=['D. Artist'],
                    candidates=[], path='/secret/drive', checksum='local-pcm')
        rows = identify(self.ctx, [item], openai_only=True)
        row = rows[SOURCE['id']]
        self.assertEqual(row, dict(**HINT, model='model', cached=False, status='ok', code=''))
        prompt = self.complete.call_args.args[4]
        self.assertEqual(json.loads(prompt), {'i1': dict(filename='02 - Demo Artist - A Demo',
                         folder='Demo Artist', duration=189500, album='Local Edition',
                         aliases=['D. Artist'], matches=['Other Matching Audio'])})
        with ai22.database(self.ctx) as db:
            usage = db.execute('SELECT task,route,status,tokens FROM ledger ORDER BY id DESC LIMIT 1').fetchone()
            self.assertEqual(tuple(usage), ('music.match.lidarr', 'identity52.primary', 'ok', 87))
            self.assertEqual(db.execute('SELECT count(*) FROM proposals').fetchone()[0], 0)
        self.assertNotIn(b'Demo Artist', (self.ctx['root'] / 'ai22.sqlite').read_bytes())
        again = identify(self.ctx, [dict(item, id='new')])
        self.assertTrue(again['new']['cached'])
        self.assertEqual(self.complete.call_count, 1)
        self.assertFalse(identify(self.ctx, [item], refresh=True)[item['id']]['cached'])
        self.assertEqual(self.complete.call_count, 2)

    def test_sanitized_and_unnamed_inputs(self):
        rows = [dict(id='track', artist='AC/DC', title='Tag', filename='C:\\private\\file',
                     folder='/unshared', aliases=['token=private', 'a@example.org', 'https://other.invalid'],
                     matches=['baf48a07-d6e3-480b-8fa4-b129ab23d2b9'], candidates=['<html>', 'abc/?bad']),
                dict(id='empty', filename='~/.secret')]
        hints = identify(self.ctx, rows)
        self.assertEqual(json.loads(self.complete.call_args.args[4]),
                         {'i1': dict(artist='AC DC', title='Tag')})
        self.assertEqual(hints['empty']['code'], 'no_data')
        self.assertRaises(ValueError, identify, self.ctx, [SOURCE, SOURCE])
        self.assertRaises(ValueError, identify, self.ctx, [dict(id=11)])
        self.assertEqual(self.complete.call_count, 1)

    def test_null_is_reviewed_but_unidentified(self):
        self.complete.side_effect = None
        self.complete.return_value = json.dumps({'i1': None, 'i2': HINT}), 100, 60
        response = identify(self.ctx, [dict(id='x', title='Unknown'), SOURCE])
        self.assertEqual(response['x']['status'], 'unknown')
        self.assertEqual(response['x']['model'], 'model')
        self.assertEqual(response[SOURCE['id']]['status'], 'ok')

    def test_no_grant_and_no_fallback_to_another_provider(self):
        self.configure(grants=[])
        self.assertEqual(identify(self.ctx, [SOURCE])[SOURCE['id']]['code'], 'denied')
        self.configure(selection='off')
        self.assertEqual(identify(self.ctx, [SOURCE])[SOURCE['id']]['code'], 'off')
        self.configure(fallback=[dict(profile=self.target['profile'], model='another')])
        self.assertEqual(identify(self.ctx, [SOURCE], openai_only=True)[SOURCE['id']]['code'], 'provider')
        self.complete.assert_not_called()

    def test_budget_and_revocation(self):
        ai22.handle('budget46', dict(day=.001, month=0, rates=[dict(**self.target, input=100, output=100)],
                                    revision=0), self.ctx)
        self.assertEqual(identify(self.ctx, [SOURCE])[SOURCE['id']]['code'], 'budget')
        self.complete.assert_not_called()
        ai22.handle('budget46', dict(day=0, month=0, rates=[], revision=1), self.ctx)

        def revoke(*args):
            self.configure(selection='off')
            return reply(*args)

        self.complete.side_effect = revoke
        result = identify(self.ctx, [SOURCE])
        self.assertEqual(result[SOURCE['id']]['code'], 'stale')
        with ai22.database(self.ctx) as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM answers').fetchone()[0], 0)

    def test_invalid_or_injected_responses_do_not_enter_cache(self):
        self.complete.side_effect = None
        bad = [
            '{}', '{"i1":null,"i1":null}', '{"i1":null,"i2":null}',
            *(json.dumps({'i1': dict(HINT, **change)}) for change in (
                {'confidence': 101}, {'confidence': True}, {'id': 'db:45'}, {'title': '/tmp/other'},
                {'artist': 'http://example.test'}, {'title': ' '}, {'aliases': ['token=secret']},
                {'album': 'file.mp3'}, {'delete': True})),
        ]
        for message in bad:
            self.complete.return_value = message, 30, 40
            hint = identify(self.ctx, [SOURCE])[SOURCE['id']]
            self.assertEqual(hint['status'], 'error')
            self.assertEqual(hint['code'], 'schema')
        self.assertEqual(self.complete.call_count, len(bad))

    def test_order_and_splitting(self):
        self.configure(batch=2, tokens=512)
        rows = [dict(id=f'local{i}', title=f'Title {i}') for i in range(5)]
        self.complete.side_effect = [('{"i1":', 50, 30), reply(None, None, None, None, '{"i1":0}'),
                                     reply(None, None, None, None, '{"i1":0}'),
                                     reply(None, None, None, None, '{"i1":0, "i2":0}'),
                                     reply(None, None, None, None, '{"i1":0}')]
        hints = identify(self.ctx, rows)
        self.assertEqual(list(hints), [i['id'] for i in rows])
        self.assertTrue(all(v['status'] == 'ok' for v in hints.values()))
        self.assertEqual([len(json.loads(c.args[4])) for c in self.complete.call_args_list], [2, 1, 1, 2, 1])

    def test_disagreeing_second_model_never_claims_a_match(self):
        self.complete.side_effect = None
        target = self.profile('second')
        self.configure(second=target, grants=[self.target, target])
        self.complete.side_effect = [(json.dumps(dict(i1=HINT)), 88, 52),
                                     (json.dumps(dict(i1=dict(HINT, artist='Other'))), 88, 52)]
        suggestion = identify(self.ctx, [SOURCE])[SOURCE['id']]
        self.assertEqual(suggestion['status'], 'unknown')
        self.assertEqual(suggestion['artist'], '')
        self.assertEqual(suggestion['code'], 'review')

    def test_905_inputs_independent_pages(self):
        rows = [dict(SOURCE, id=str(i), title=f'Song {i}') for i in range(905)]
        hints = identify(self.ctx, rows, openai_only=True)
        self.assertEqual(len(hints), len(rows))
        self.assertTrue(all(v['status'] == 'ok' and not v['cached'] for v in hints.values()))
        self.assertEqual(self.complete.call_count, 57)
        self.assertEqual(len(json.loads(self.complete.call_args.args[4])), 9)


if __name__ == '__main__':
    unittest.main()
