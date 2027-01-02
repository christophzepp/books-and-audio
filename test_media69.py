"""Private NVMe snapshots, positive closure and exact-file search evidence."""
import hashlib
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import audio66
import diagnosis69
import media48
import media69
import music22
import music_archive52 as archive
import music_pipeline46 as pipe
import music_recognition52 as recognition
import music_routes52 as routes
import series22
from music_audio import Review, stamp


class KV(dict):
    put = dict.__setitem__

    @staticmethod
    def clock():
        return 600


class Media(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.control = self.home / 'control'
        self.control.mkdir()
        self.enterContext(patch.dict(os.environ, ADMIN_STATE_DIR=str(self.home)))
        self.ctx = dict(root=self.home, media_allowed=lambda: self.fail('unexpected media access'))
        self.db = KV()

    def status(self, value):
        (self.control / 'status.json').write_text(json.dumps(value))

    def scan(self, limit=26):
        return media69.scan(self.db, self.ctx, dict(limit=limit))

    def test_only_complete_catalogue_can_close_a_numbering_group(self):
        path = self.home/'series22.sqlite'
        with series22.database(self.ctx) as db:
            series22.save(db, dict(id='7', series='A', title='Folge 7', source='/media/private',
                                   fileCount=1, book=dict(seriesNumber=7)))
            series22.put(db, 'baseline', True)
            series22.put(db, 'summary', dict(status='completed', more=True))
        self.assertFalse(any(i.get('state')=='resolved' for i in media69._series(path)))
        with series22.database(self.ctx) as db:
            series22.put(db, 'summary', dict(status='completed', more=False))
        done = [i['evidence']['code'] for i in media69._series(path) if i.get('state')=='resolved']
        self.assertIn('series_empty', done)

    def sample(self):
        secret = 'https://secret.example/path'
        self.status(dict(books=[dict(id='1', title='Buch', type='ebook', status='blocked', reason=secret),
                                dict(id='2', title=secret, type='audiobook', status='failed', reason='Identity changed')],
                         podcasts=dict(episodes=[dict(id='3', title='Folge', show='Reihe', can_review=True,
                                                      status='waiting', pine_status='waiting',
                                                      pine_reason_code='duration_mismatch', duration=600,
                                                      reason=secret, participants=['pinepods', 'jf'])])))
        with series22.database(self.ctx) as db:
            series22.put(db, 'catalog57.state', dict(config=dict(leader='listenarr', targets=['chaptarr']),
                views=dict(chaptarr=dict(checked=3, issue='Wachstum gesperrt.', count=300, baseline=50, blocked=250),
                           readarr=dict(checked=4, issue=secret))))
            for k, number in enumerate([1, 3, 3]):
                series22.save(db, dict(id=str(k), series='A', title='Folge 7', source='/media/private',
                                       fileCount=0, book=dict(seriesNumber=number)))
        media48.record(self.ctx, 'music', 'library47', 'a', metadata=dict(title='Titel', artist='Person'),
                       checks=dict(audio66=dict(state='suspect', windows=11, hits=10, cutoff_hz=14500, crest_db=6)))
        with music22.database(self.ctx) as db:
            proof = dict(identified=1, examples=[dict(matches=2, sound='indexed')])
            db.put(pipe.CASES + 'x', dict(scope=pipe._scope(db), recognition=proof, title='Album', state='manual'))
            db.put(pipe.CASES + 'y', dict(scope='old', recognition=proof, title='Alt', state='check'))
        with closing(sqlite3.connect(self.control / 'admin.sqlite')) as db, db:
            db.executescript('''CREATE TABLE floppy_monitor(scope TEXT,checked_at INTEGER);
                CREATE TABLE floppy_cases(scope TEXT,event_id TEXT,report TEXT,eligible INTEGER);
                INSERT INTO floppy_monitor VALUES('x',550), ('stale',100);''')
            case = json.dumps(dict(code='offered', title='Folge A', poll_count=2, reason=secret))
            db.executemany("INSERT INTO floppy_cases VALUES(?,'id',?,?)", [('x', case, 1), ('x', case, 0), ('stale', case, 1)])

    def test_all_routes_and_no_credentials(self):
        self.assertEqual(self.scan(), [])
        self.sample()
        rows = self.scan()
        self.assertEqual({r['task'] for r in rows}, diagnosis69.TASKS['library'])
        self.assertEqual(len(rows), 11)
        self.assertNotIn('secret', str(rows))
        self.assertNotIn('/media', str(rows))
        evidence = {r['evidence']['code']: r['evidence'] for r in rows}
        self.assertEqual(evidence['catalog_attention']['cause'], 'growth')
        self.assertEqual(evidence['series_empty']['count'], 3)
        self.assertEqual(evidence['podcast_review']['duration_seconds'], 600)
        self.assertEqual(evidence['podcast_review']['cause'], 'duration_mismatch')
        self.assertTrue(evidence['music_import']['fingerprint'])
        for row in rows:
            self.assertEqual((row['action'], row['risk']), ('review', 'read'))
            payload = diagnosis69.snapshot(row, 'library', 'review', [])
            self.assertIn('code=', payload['evidence'])
        self.assertEqual({self.scan(1)[0]['task'] for _ in range(8)}, diagnosis69.TASKS['library'])

    def test_only_positive_observation_closes_same_scope(self):
        import sync70
        item = dict(id='1', title='Buch', type='ebook', status='blocked', sync_scope='test')
        self.status(dict(books=[item]))
        row, = self.scan()
        self.db['problems68.ledger'] = dict(items={'first': dict(item=row, area='library', state='review')})
        for report in [dict(books=[]), dict(books=[dict(item, status='paused')]),
                       dict(books=[dict(item, status='ok')], bookorbit_scope=dict(profile_id='other'))]:
            self.status(report)
            self.assertEqual(self.scan(), [])
        self.status(dict(books=[dict(item, status='ok')]))
        self.assertEqual(self.scan(), [])  # legacy 'ok' is not a per-title receipt
        header = dict(at='1', run='run', scope='test')
        done = dict(item, status='ok', sync_result='unchanged')
        done['sync_receipt'] = sync70.seal(header, done)
        self.status(dict(books=[done], last_cycle='1', sync70=header))
        resolved, = self.scan()
        self.assertEqual((resolved['key'], resolved['state']), (row['key'], 'resolved'))

    def test_empty_and_rejected_snapshots(self):
        self.status(dict(books=[dict(id='a', type='ebook', status='waiting')], podcasts=dict(enabled=False,
                         episodes=[dict(id='b', status='blocked')])) )
        self.assertFalse(self.scan())
        (self.control / 'status.json').unlink()
        (self.control / 'status.json').symlink_to(self.home / 'missing')
        with self.assertRaises(ValueError):
            self.scan()

    def test_local_evidence_is_not_a_model_prediction(self):
        sample = dict(id='track', sha256='a'*64, pcm='b'*64, title='Original')
        key = audio66.file_key(sample)
        fix = dict(artist='Artist', title='Song')
        with music22.database(self.ctx) as db:
            db.put(audio66.CORRECTIONS, {key: dict(fix, source69=audio66.source_key(sample['sha256']))})
            db.put(pipe.KEY, dict(scope=pipe._scope(db), options=dict(pipe.DEFAULT, enabled=True, ai=True)))
        with patch('music_identity52.identify', return_value={'track':dict(status='unknown')}) as call:
            hint = recognition.recognize(self.ctx, [sample])['track']
        self.assertNotIn('Song', str(call.call_args.args[1]))
        self.assertNotIn(sample['sha256'], str(call.call_args.args[1]))
        self.assertEqual(hint['correction69'], fix)
        self.assertEqual(hint['status'], 'unknown')
        self.assertEqual(routes._search_hint(hint)['status'], 'corrected')
        self.assertTrue(routes.display(hint)['corrected'])
        track = dict(title='Song', artist='Artist', ms=100000, rec='r', tart=None, tid=1, ft='t', arid=2,
                     rel='rel', gid='g', aid=3, rid=4, artid='a', album='Abc', state='Official', active=1, file=0)
        source = dict(sample, path='unknown.mp3', tags={}, ms=100000)
        resolve = lambda h: archive.resolve_one(source, h, [track], (), (), ())['state']
        self.assertEqual(resolve(hint), 'review')
        self.assertEqual(resolve(dict(hint, acoustic={'recordings':['r']})), 'candidate')
        source['tags']['musicbrainz_trackid'] = 'another'
        self.assertEqual(resolve(dict(hint, acoustic={'recordings':['r']})), 'review')

    def test_exact_copies_only_and_media_gate(self):
        local = self.home / 'file'
        local.write_bytes(b'old')
        proof = hashlib.sha256(b'old').hexdigest()
        entry = dict(sha256=proof, pcm='d'*64, id='a')
        saved = {audio66.file_key(entry):dict(source69=audio66.source_key(proof), size69=3, artist='A', title='T')}
        by_size = dict(root=self.home, rel='file', signature=stamp(local.stat()), id='b')
        hints = audio66.correction_hints(self.ctx, saved, [entry, dict(entry, pcm='e'*64, id='c'),
                                                        dict(entry, pcm=None, id='d')])
        self.assertEqual(set(hints), {'a', 'd'})
        with self.assertRaises(Review):
            audio66.correction_hints(dict(media_allowed=lambda:False), saved, [by_size])
        ctx = dict(media_allowed=lambda:True)
        self.assertIn('b', audio66.correction_hints(ctx, saved, [by_size]))
        local.write_bytes(b'new')
        by_size.update(signature=stamp(local.stat()))
        self.assertFalse(audio66.correction_hints(ctx, saved, [by_size]))
        self.assertFalse(audio66.correction_hints(self.ctx, saved, [dict(by_size, rel='../outside')]))
