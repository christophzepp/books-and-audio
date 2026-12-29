"""Private, offline fixture for the album AI advice pass."""

import hashlib
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from cryptography.fernet import Fernet

import ai22
import music_advice43 as advice
from music_audio import Review

VALID = json.dumps({'candidate_id': 'c1', 'confidence': 0.97, 'reason': 'Abgleich der ersten Ausgabe'})
SECRET = 'DO-NOT-DISCLOSE'


class Advice(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        c = Fernet(Fernet.generate_key())
        self.ctx = {
            'root': base,
            'seal': lambda s: c.encrypt(s.encode()).decode(),
            'unseal': lambda s: c.decrypt(s.encode()).decode(),
            'notify': lambda *a, **k: None,
        }
        mock = patch('ai22.providers.complete', return_value=(VALID, 33, 12))
        self.model = mock.start()
        self.addCleanup(mock.stop)
        self.args = SimpleNamespace(
            manifest=base / 'scan',
            out=base / 'results',
            catalog=base / 'catalog',
            guard=base / 'guard',
            limit=12,
            all=False,
        )
        self.docs = []
        db = sqlite3.connect(self.args.catalog)
        db.executescript("""
        CREATE TABLE Artists(ArtistMetadataId,Monitored);
        CREATE TABLE ArtistMetadata(Id,Name);
        CREATE TABLE Albums(Id,ArtistMetadataId,Title,AlbumType,SecondaryTypes,Monitored);
        CREATE TABLE AlbumReleases(Id,AlbumId,ForeignReleaseId,Title,TrackCount,Status,ReleaseDate);
        CREATE TABLE Tracks(AlbumReleaseId,MediumNumber,TrackNumber,Title,Duration);
        INSERT INTO Artists VALUES(1,1);
        INSERT INTO ArtistMetadata VALUES(1,'Artist');
        """)
        for i in range(1, 4):
            album = 'Test ' + str(i)
            db.execute("INSERT INTO Albums VALUES(?,1,?,'Album','[]',1)", (i, album))
            for n in (1, 2):
                rid = i * 10000 + n
                uid = f'12345678-abcd-1234-0000-{rid:012d}'
                db.execute(
                    "INSERT INTO AlbumReleases VALUES(?,?,?,?,1,'Official',?)",
                    (rid, i, uid, album, str(1989 + n)),
                )
                db.execute("INSERT INTO Tracks VALUES(?,1,'1','Name',100000)", (rid,))
            item = {
                'path': SECRET + '.flac',
                'tags': {
                    'artist': 'Artist',
                    'album': album,
                    'title': 'Name',
                    'tracknumber': '1',
                    'secret': SECRET,
                },
                'ms': 100000,
            }
            group = {
                'artist': 'Artist',
                'album': album,
                'tracks': 1,
                'status': 'ambiguous',
                'albumId': i,
                'alternatives': [i * 10000 + 1, i * 10000 + 2],
                'additional': SECRET,
            }
            self.docs.append(
                {
                    'folder': SECRET + str(i),
                    'status': 'scanned',
                    'expanded43': True,
                    'files': [item],
                    'album_groups43': [group],
                }
            )
        db.commit()
        db.close()
        self.save()

    def save(self, **guard):
        self.args.manifest.write_text(''.join(json.dumps(doc) + '\n' for doc in self.docs))
        self.args.proof = hashlib.sha256(self.args.manifest.read_bytes()).hexdigest()
        data = {
            'checked': time.time(),
            'complete': True,
            'scope': [x['folder'] for x in self.docs],
            'albums': [],
            'folders': [],
        }
        self.args.guard.write_text(json.dumps({**data, **guard}))

    def enable(self, task='music.match', grants=True, url='https://example.org/v1', api_key=SECRET, **cost):
        pid = ai22.handle(
            'profile',
            dict(name='A', provider='OpenAI', url=url, key=api_key, **cost),
            self.ctx,
        )['id']
        self.assertTrue(ai22.handle('probe', {'id': pid, 'model': 'A'}, self.ctx)['ok'])
        profile = ai22.handle('state', {}, self.ctx)['profiles'][pid]
        target = {'profile': pid, 'revision': profile['revision'], 'model': 'A'}
        ai22.handle(
            'task',
            {
                'task': task,
                'target': target,
                'selection': 'own',
                'mode': 'auto',
                'grants': [target] if grants else [],
                'revision': 0,
            },
            self.ctx,
        )
        self.model.reset_mock()

    def records(self):
        return list(map(json.loads, self.args.out.read_text().splitlines()))

    def test_require_openai_rejects_relabelled_proxy(self):
        self.enable()
        self.args.openai_only = True
        self.assertEqual(advice.run(self.args, self.ctx)['stopped'], 'provider')
        self.model.assert_not_called()
        self.assertFalse(self.args.out.exists())

    def test_require_openai_uses_validated_profile_and_key(self):
        self.enable(task='music.match.lidarr', url='https://api.openai.com/v1', api_key='test-only-credential')
        self.args.openai_only = True
        self.assertEqual(advice.run(self.args, self.ctx)['counts']['suggestion'], 3)
        self.assertEqual(self.model.call_args.args[1], 'test-only-credential')
        self.assertNotIn('test-only-credential', self.args.out.read_text())

    def test_api_scope_minimal_metadata_and_resume(self):
        self.enable(task='music.match.lidarr')
        self.args.limit = 1
        before = self.args.catalog.read_bytes()
        first = advice.run(self.args, self.ctx)
        self.assertEqual((first['stopped'], first['reserved']), ('limit', 1))
        prompt = self.model.call_args.args[4]
        self.assertNotIn(SECRET, prompt)
        self.assertNotIn('10001', prompt)
        self.assertNotIn('12345678-abcd', prompt)
        self.assertNotIn('flac', prompt)
        self.assertEqual([x['id'] for x in json.loads(prompt)['candidates']], ['c1', 'c2'])
        (row,) = self.records()
        self.assertEqual(row['release'], 10001)
        self.assertTrue(row['review_only'])
        self.assertEqual(row['status'], 'suggestion')
        self.args.all = True
        second = advice.run(self.args, self.ctx)
        self.assertEqual(second['counts']['resumed'], 1)
        self.assertEqual(second['reserved'], 2)
        again = advice.run(self.args, self.ctx)
        self.assertEqual(again['counts']['resumed'], 3)
        self.assertEqual(self.model.call_count, 3)
        self.assertEqual(self.args.catalog.read_bytes(), before)
        self.assertEqual(self.args.out.stat().st_mode & 0o077, 0)

    def test_scope_and_budget(self):
        self.assertEqual(advice.run(self.args, self.ctx)['stopped'], 'off')
        self.enable(daily=1, rate=3)
        with ai22.database(self.ctx) as conn:
            conn.execute('UPDATE ledger SET cost=1')
            conn.commit()
        self.assertEqual(advice.run(self.args, self.ctx)['stopped'], 'budget')
        self.assertTrue(self.records()[0]['retry'])
        self.model.assert_not_called()

    def test_scoped_disable_and_structured_country_tags(self):
        self.assertEqual(advice._countries('[\n  "France",\n  "Spain"\n]'), 'France, Spain')
        self.enable()
        ai22.handle('task', {'task': 'music.match.lidarr', 'revision': 0, 'selection': 'off'}, self.ctx)
        self.assertEqual(advice.run(self.args, self.ctx)['stopped'], 'off')
        self.model.assert_not_called()

    def test_no_grant(self):
        self.enable(grants=False)
        self.assertEqual(advice.run(self.args, self.ctx)['stopped'], 'denied')
        self.model.assert_not_called()

    def test_reject_stale_guard_tampering_and_path(self):
        self.enable()
        self.args.manifest.write_bytes(b'changed')
        with self.assertRaises(Review):
            advice.run(self.args, self.ctx)
        self.save(checked=0)
        with self.assertRaises(Review):
            advice.run(self.args, self.ctx)
        self.docs[0]['files'][0]['tags']['title'] = '/private/audio.flac'
        self.docs[1]['album_groups43'][0]['alternatives'] = [30001]
        self.save(albums=[3])
        result = advice.run(self.args, self.ctx)
        self.assertEqual(result['counts'], {'held': 2, 'active': 1})
        self.model.assert_not_called()

    def test_unknown_model_identity_no_action(self):
        self.enable()
        self.model.return_value = (VALID.replace('c1', 'c9'), 30, 10)
        out = advice.run(self.args, self.ctx)
        self.assertEqual(out['counts']['held'], 3)
        self.assertTrue(all(x['release'] is None for x in self.records()))

    def test_indistinguishable_editions_cannot_be_chosen(self):
        self.enable()
        db = sqlite3.connect(self.args.catalog)
        db.execute("""INSERT INTO AlbumReleases VALUES(10003,1,
                      '12345678-abcd-1234-0000-000000010003','Test 1',1,'Official','1990')""")
        db.execute("INSERT INTO Tracks VALUES(10003,1,'1','Name',100000)")
        db.execute("UPDATE AlbumReleases SET ReleaseDate='1990' WHERE AlbumId=2")
        db.execute("UPDATE AlbumReleases SET Status='Bootleg' WHERE Id=30001")
        db.commit()
        db.close()
        self.docs[0]['album_groups43'][0]['alternatives'].append(10003)
        self.save()
        out = advice.run(self.args, self.ctx)
        self.assertEqual(out['counts'], {'held': 2, 'uncertain': 1})
        self.assertEqual(self.model.call_count, 1)
        self.assertEqual(self.records()[0]['indistinguishable'], [10001, 10003])
        self.assertTrue(all(x['release'] is None for x in self.records()))

    def test_all_advances_even_if_elapsed_time_exceeds_fifteen_minutes(self):
        self.enable()
        self.args.limit = 1
        self.args.all = True
        clock = [100.0]
        original = advice.write_line

        def delayed(*args):
            original(*args)
            clock[0] += 1000

        with (
            patch.object(advice, 'write_line', side_effect=delayed),
            patch('time.monotonic', side_effect=lambda: clock[0]),
        ):
            out = advice.run(self.args, self.ctx)
        self.assertEqual(out['reserved'], 3)
        self.assertEqual(self.model.call_count, 3)
        self.assertEqual(len(self.records()), 3)

    def test_policy_change_interrupts_before_next_call(self):
        self.enable()
        original = advice.write_line

        def revoke(*args):
            original(*args)
            if len(self.records()) == 1:
                ai22.handle('task', {'task': 'music.match', 'revision': 1, 'selection': 'off'}, self.ctx)

        with patch.object(advice, 'write_line', side_effect=revoke):
            out = advice.run(self.args, self.ctx)
        self.assertIn(out['stopped'], ('off', 'stale'))
        self.assertEqual(self.model.call_count, 1)


if __name__ == '__main__':
    unittest.main()
