"""Offline regression tests for shared service policies and import evidence."""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import ai22
import imports23_matches
import media69
import music22
import music_care
import music_lidarr
import music_metadata
import music_pipeline46 as pipe
import music_recovery
import music_routes52
import test_ai22 as fixture

ANSWER = (json.dumps(dict(confidence=.8, reason='Prüfen.', candidate_id=None)), 46, 8)


class Routes(unittest.TestCase):
    profile = fixture.Policy.profile
    task = fixture.Policy.task
    call = fixture.Policy.call

    def setUp(self):
        fixture.Policy.setUp(self)
        self.ctx.update(ai_busy=lambda: False, media_allowed=lambda: True,
                        ai=lambda t, p: ai22.invoke(t, p, self.ctx),
                        ai_scoped=lambda t, p, s: ai22.invoke(t, p, self.ctx, service=s))
        self.job = dict(row=dict(title='Aufnahme'), reason='Zuordnung')
        self.parent = self.profile('Standard')
        self.model.return_value = ANSWER

    def ask(self, task='music.match'):
        return music22.ask(None, None, self.ctx, self.job, task, {})

    def metadata(self, *, local=False):
        db, api = Mock(), Mock()
        db.config = {'enabled': True, 'protected_tags': []}
        tags = {} if local else dict(artist='Artist', title='Titel')
        proof = dict(tags=tags, samples=44100, rate=44100, pcm='x')
        db.get.return_value = dict(status='inspected', proof=proof, name='test', hash='abc')
        api.pages.return_value = []
        choices = [] if local else [dict(track=3, title='Titel', disc=1, position=1, seconds=1, score=90)]
        with patch('music_batch.verify_row', return_value=None), \
             patch('music_metadata.candidates', return_value=dict(entries=choices)):
            return music_metadata.handle(db, api, self.ctx, 'suggest', dict(id='x'*32, artist=1, album=1))

    def test_explicit_off_covers_imports_metadata_cleanup_and_legacy_adapters(self):
        for task in ('music.match', 'music.second', 'music.cleanup'):
            self.task(self.parent, task, mode='hint')
            self.task(None, task+'.lidarr', selection='off', grants=[])
            self.assertEqual(self.ask(task)['code'], 'off')
            self.assertFalse(self.call('preview', task=task+'.lidarr', data=fixture.TEST)['enabled'])
            test = self.call('check69.preview', task=task+'.lidarr')
            self.assertEqual(self.call('check69.run', task=task+'.lidarr', confirmed=True,
                                       preview_id=test['preview_id'])['code'], 'off')
            self.assertEqual(self.ctx['ai_scoped'](task, fixture.TEST, 'lidarr')['code'], 'off')
        self.task(None, 'music.cleanup.sonarr', selection='off', grants=[])
        with patch('music_care.read_profile', return_value=dict(summary='Zwei', tracks=[dict(title='T',status='ok')])):
            self.assertEqual(music_care.handle('care_ai', dict(service='sonarr'), self.ctx)['code'], 'off')
        self.assertEqual(self.metadata()['code'], 'off')
        self.ctx.pop('ai_scoped')
        self.assertEqual(self.ask()['code'], 'off')
        result = imports23_matches.question(self.ctx, 'music.match', dict(fixture.TEST,
                                               choices=fixture.TEST['candidates']), dict(confidence=80))
        self.assertEqual(result['decision'], 'needs_review')
        self.model.assert_not_called()

    def test_inheritance_includes_grants_fallback_and_second_opinion(self):
        backup, second = self.profile('Ersatz'), self.profile('Zweit')
        self.task(self.parent, mode='hint', fallback=[backup], second=second, grants=[self.parent,backup,second])
        self.task(None, 'music.match.lidarr', selection='inherit', grants=[])
        task = 'music.match.lidarr'
        preview = self.call('preview', task=task, data=fixture.TEST)
        check = self.call('check69.preview', task=task)
        self.assertEqual(preview['owner'], 'music.match')
        self.assertEqual(preview['routes'], check['routes'])
        self.assertEqual(len(preview['routes']), 3)
        for action in (lambda: self.call('check69.run', task=task, confirmed=True, preview_id=check['preview_id']),
                       lambda: self.call('run', task=task, data=fixture.TEST, preview_id=preview['preview_id']),
                       self.ask):
            self.model.reset_mock()
            self.model.side_effect = [ai22.AIError('timeout'), ANSWER, ANSWER]
            answer = action()
            self.assertTrue(answer['ok'], answer)
            self.assertEqual(answer['model'], 'Ersatz')
            self.assertEqual(answer['second']['model'], 'Zweit')
            self.assertEqual([x.args[2] for x in self.model.call_args_list], ['Standard','Ersatz','Zweit'])

    def test_revocation_while_running_prevents_fallback_and_second(self):
        backup, second = self.profile('Ersatz'), self.profile('Zweit')
        self.task(self.parent, fallback=[backup], second=second, grants=[self.parent,backup,second])
        def disable(*args, **kwargs):
            self.task(None, 'music.match.lidarr', selection='off', grants=[])
            return ANSWER
        self.model.side_effect = disable
        self.assertEqual(self.ask()['code'], 'stale')
        self.assertEqual(self.model.call_count, 1)
        self.assertEqual(self.call()['pending'], 0)

    def test_own_route_overrides_standard_and_stale_preview_is_refused(self):
        other = self.profile('Lidarr')
        self.task(self.parent, mode='hint')
        task = 'music.match.lidarr'
        preview = self.call('preview', task=task, data=fixture.TEST)
        self.task(other, task, mode='hint')
        self.assertEqual(self.call('run', task=task, data=fixture.TEST, preview_id=preview['preview_id'])['code'],
                         'stale')
        self.model.assert_not_called()
        self.assertEqual(self.ask()['model'], 'Lidarr')
        self.assertEqual(self.metadata()['model'], 'Lidarr')

    def test_confirmed_correction_is_displayed_without_a_score(self):
        corrected = dict(status='ok', confidence=85, correction69=dict(title='Example', artist='Demo'))
        with patch('music_routes52.consent', return_value={'names':False,'audio':False}), \
             patch('music_routes52.recognize', return_value={'1':corrected}), \
             patch('music_routes52.artists', return_value=[]):
            reply = self.metadata(local=True)
            self.assertTrue(reply['ok'])
            self.assertIsNone(reply['confidence'])
            self.assertEqual(reply['reason'], 'Bestätigte Korrektur · Demo · Example')
            self.assertTrue(reply['recognition52']['identity']['corrected'])
            direct = music_routes52.direct(Mock(), Mock(), self.ctx, [], [])
            self.assertEqual(direct['recognition52'][0]['title'], 'Example')
            self.assertIsNone(direct['recognition52'][0]['confidence'])
        self.model.assert_not_called()


class Local(dict):
    put = dict.__setitem__


class Targets(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, ADMIN_STATE_DIR=str(self.home)))
        self.ctx = dict(root=self.home, media_allowed=lambda: True, notify=Mock())
        self.store = Local()
        with music22.database(self.ctx) as db:
            db.put('config', dict(db.config, enabled=True))
        self.api = music_lidarr.Lidarr({}, self.ctx)
        self.api.check_idle = Mock()
        self.api.call = Mock(side_effect=AssertionError('unexpected command'))
        self.api.commands = Mock(return_value=[])
        with music22.database(self.ctx) as db:
            self.api.cfg = db.config
            db.put(pipe.KEY, {'scope':pipe._scope(db), 'options':dict(pipe.DEFAULT, enabled=True)})
            for seq in range(2):
                job = dict(id='j'+str(seq), sent_at=int(time.time()), work='private_dir',
                           row=dict(title='Album', albumId=3+seq),
                           config=music22.digest(db.config),
                           body=dict(files=[dict(path='/private/'+str(seq))]),
                           plan=dict(release=7, actions=[dict(track=1, old_id=None)]))
                db.save(job, 'sending', 'Übertragung')
                if seq:
                    pipe._store(db, pipe._new(db,job['id'],'watch','source',100), 'pending', 100)
                music22.reconcile(db,self.api,self.ctx,job,101)
            self.assertEqual(db.pending(), 2)
        self.api.album = Mock(return_value=({'title':'Album'}, {'id':7}, [dict(id=1,title='Lied')], []))
        self.api.pages = Mock(return_value=[])
        self.api.get = Mock(return_value=dict(id=4, status='completed'))

    def scan(self):
        return media69.scan(self.store, self.ctx, dict(limit=26))

    def track(self):
        rows = self.scan()
        self.assertEqual(len(rows), 2)
        self.assertNotIn('/private/', str(rows))
        self.assertNotIn('private_dir', str(rows))
        self.assertTrue(all(r['action']=='review' and r['risk']=='read' for r in rows))
        by_id = {r['details']['job70']: r for r in rows}
        self.assertEqual(set(by_id), {'j0','j1'})
        self.store['problems68.ledger'] = dict(items={
            k:dict(item=r, area='library', state='review') for k,r in by_id.items()})
        return by_id

    def verify(self, key, revision=None):
        with music22.database(self.ctx) as db:
            return music_recovery.resolution(db, self.api, self.ctx, db.job(key),
                dict(observe70=True, confirm=True, revision=revision), revision is not None)

    def test_recheck_does_not_send_and_only_matching_receipt_closes(self):
        rows = self.track()
        wait = self.verify('j0')
        self.assertEqual(wait['outcome'], 'waiting')
        with self.assertRaises(music22.Review):
            self.verify('j0', wait['revision'])
        self.api.commands.return_value = [dict(id=4, name='ManualImport', body=dict(files=[dict(path='/private/0')]))]
        path = '/data/music/album/title.flac'
        self.api.album.return_value = (dict(title='Album'),dict(id=7),[dict(id=1,title='Lied',trackFileId=14)],
                                       [dict(id=14,path=path)])
        self.assertEqual(self.verify('j0')['outcome'], 'waiting')
        self.api.pages.return_value = [dict(eventType='trackFileImported', trackId=1, albumId=3,
            data=dict(fileId='14',droppedPath='/private/0',importedPath=path))]
        preview = self.verify('j0')
        self.assertEqual(preview['outcome'], 'verified')
        self.assertTrue(all(r.get('state')!='resolved' for r in self.scan()))
        self.verify('j0', preview['revision'])
        done, pending = self.scan()
        self.assertEqual((done['key'],done['state']), (rows['j0']['key'],'resolved'))
        self.assertEqual(pending['key'],rows['j1']['key'])
        self.store['problems68.ledger']['items']['j0']['state'] = 'resolved'
        self.assertEqual([r['key'] for r in self.scan()], [rows['j1']['key']])
        with self.assertRaises(music22.Review):
            self.verify('j0', preview['revision'])
        self.api.call.assert_not_called()

    def test_held_is_still_open_and_failure_is_not_a_success(self):
        rows = self.track()
        with patch('music_recovery.time.time',return_value=time.time()+1801):
            preview = self.verify('j1')
            self.assertEqual(preview['outcome'], 'held')
            self.verify('j1', preview['revision'])
        self.assertEqual({r['key'] for r in self.scan()}, {r['key'] for r in rows.values()})
        self.api.commands.return_value = [dict(id=4, name='ManualImport', body=dict(files=[dict(path='/private/1')]))]
        self.api.get.return_value = dict(id=4,status='failed')
        preview = self.verify('j1')
        self.assertEqual(preview['outcome'], 'closed')
        self.verify('j1', preview['revision'])
        done, pending = self.scan()
        self.assertEqual((done['key'],done['state'],done['evidence']['state']),
                         (rows['j1']['key'],'resolved','failed'))
        self.assertIn('Fehlschlag', done['reason'])
        self.assertEqual(pending['key'], rows['j0']['key'])
        self.api.call.assert_not_called()

    def test_no_resolution_on_missing_data_or_different_submission(self):
        rows = self.track()
        with music22.database(self.ctx) as db:
            item = db.job('j0')
            db.save(item,'verified','Status ohne Beleg')
            other = db.job('j1')
            other.update(work='other', receipt={'1':dict(id=99)})
            db.save(other,'verified','Andere Übertragung')
        self.assertFalse(self.scan())
        self.assertTrue(all(r['state']=='review' for r in self.store['problems68.ledger']['items'].values()))

    def test_paginated_open_jobs(self):
        with patch.object(media69, 'MUSIC_PAGE', 1):
            ids = [row['details']['job70'] for _ in range(4) for row in self.scan()]
        self.assertEqual(ids, ['j0','j1','j0'])
