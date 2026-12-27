from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from cryptography.fernet import Fernet
import helpers23
import music22
from runtime22 import context
from operations22 import Operations


class Helpers(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ops = Operations(tmp.name, Fernet.generate_key())
        self.ctx = dict(context(self.ops), media_allowed=lambda: True)
        self.rev = 0

    def call(self, action, **kw):
        return music22.handle('helpers.' + action, dict(revision=self.rev, **kw), self.ctx)

    def confirmed(self, **kw):
        preview = self.call('preview', **kw)
        return self.call('apply', ticket=preview['ticket'], agree=True, **kw)

    def test_originals_integrity(self):
        self.ctx['media_allowed'] = lambda: False
        data = self.call('verify')
        self.assertEqual(len(data['checks']), 9)
        self.assertTrue(data['ok'], data)
        with patch('originals23.checksum', return_value='altered'):
            self.assertFalse(self.call('verify')['ok'])

    def test_mapper_resume_against_original(self):
        import imports23_mapper as mapper

        with music22.database(self.ctx) as db:
            root = db.config['library'].rstrip('/')
            rows = [dict(folder=root + '/' + k, state='pending') for k in ('B', 'C', 'Ä', 'A')]
            mapper.save(db, dict(scope=music22.digest(db.config), at=1, rows=rows))
        logs = dict(
            todo=''.join(row['folder'] + '\n' for row in rows), done=root + '/B\n', failed=root + '/C\n'
        )
        report = self.call('legacy', **logs)
        with tempfile.TemporaryDirectory() as folder:
            for name, text in logs.items():
                (Path(folder) / ('beets_' + name + '.log')).write_text(text)
            script = Path(__file__).parent.resolve() / 'third_party/imports/beets-remaining.sh'
            subprocess.run(['bash', script], cwd=folder, check=True)
            self.assertEqual(
                report['remaining'], (Path(folder) / 'beets_remaining.log').read_text().splitlines()
            )
        with self.assertRaises(ValueError):
            self.call('legacy', **dict(logs, todo='/etc/private'))
        with self.assertRaises(ValueError):
            self.call('legacy', **dict(logs, done=''), confirm=True, signature=report['signature'])
        self.call('legacy', **logs, confirm=True, signature=report['signature'])
        with music22.database(self.ctx) as db:
            stored = db.get(mapper.PLAN)['rows']
            self.assertEqual([x['folder'] for x in stored[:2]], [root + '/Ä', root + '/A'])
            self.assertTrue(all(x['state'] == 'pending' for x in stored))

    def test_agent_dry_only_and_redaction(self):
        row = music22.queue_record(
            dict(
                id=1,
                status='completed',
                title='Album',
                downloadId='internal-id',
                artistId=2,
                albumId=3,
                outputPath='/private/music',
            )
        )
        with music22.database(self.ctx) as db:
            db.config['enabled'] = True
            db.put('config', db.config)
            db.save(dict(id='j', row=row, config=music22.digest(db.config)), 'review', 'Problem')
        self.assertEqual(self.call('state')['jobs'][0]['title'], 'Album')
        seen = []

        def ask(task, payload):
            seen.append((task, payload))
            return {'ok': True, 'candidate_id': '3', 'reason': 'test'}

        self.ctx['ai'] = ask
        album = dict(id=3, title='Album', artistId=2, releases=[dict(id=4, monitored=True, trackCount=1)])
        with patch('import_agent23.Lidarr') as api:
            client = api.return_value
            client.preview.return_value = [
                {
                    'id': 7,
                    'path': '/private/music/test.flac',
                    'downloadId': 'internal-id',
                    'rejections': [{'reason': 'mismatch for /private/music/test.flac'}],
                }
            ]
            client.queue.return_value = [row]
            client.get.side_effect = lambda route, **kw: [album] if route == 'album' else album
            self.assertNotIn('proposal', self.call('agent', id='j'))
            result = self.call('agent', id='j', ai=True)
            self.assertEqual(result['proposal']['edition'], 4)
            self.assertNotIn('/private', str(seen))
            self.assertNotIn('internal-id', str(seen))
            self.assertFalse(client.call.called)
            client.queue.return_value = []
            with self.assertRaises(ValueError):
                self.call('agent', id='j', ai=True)
            self.assertEqual(len(seen), 1)

    def populate(self, count=2):
        with music22.database(self.ctx) as db:
            db.config['enabled'] = True
            db.put('config', db.config)
            for i in range(count):
                row = music22.queue_record(
                    dict(
                        id=i + 1,
                        status='completed',
                        title='Album' + str(i),
                        downloadId='internal-id' + str(i),
                        artistId=2,
                        albumId=3,
                        outputPath='/private/music',
                        downloadClient=db.config['client'],
                        sizeleft=0,
                        protocol='usenet',
                        trackedDownloadState='importFailed',
                    )
                )
                db.save(
                    dict(id=str(i), row=row, config=music22.digest(db.config)), 'review', 'close mismatch'
                )
        state = self.call('state')
        self.rev = state['revision']
        return {r['id']: r['snapshot'] for r in state['jobs']}

    def test_select_same_held_jobs_from_import_and_retry(self):
        import time

        with patch('music22.time.time', return_value=int(time.time()) - 5):
            selection = self.populate(107)
        state = self.call('state', focus='99')
        self.assertEqual(len(state['jobs']), 7)
        self.assertTrue(all(j['group'] == 'close' for j in state['jobs']))
        self.assertNotIn('/private', str(state))
        one = {'0': selection['0']}
        result = self.confirmed(op='pause', selection=one)
        job = next(j for j in result['jobs'] if j['id'] == '0')
        self.assertEqual(job['timer']['state'], 'paused')
        with self.assertRaises(ValueError):
            self.call('preview', op='retry', selection=one)
        one = {'0': job['snapshot']}
        self.confirmed(op='resume', selection=one)
        self.assertEqual(
            next(r for r in self.call('state')['jobs'] if r['id'] == '0')['timer']['state'], 'waiting'
        )

    def test_atomic_retry_and_no_replay_after_failure(self):
        selection = self.populate()
        p = dict(op='retry', selection=selection)
        response = self.call('preview', **p)
        self.assertEqual(len(response['titles']), 2)
        original = helpers23._change

        def fail(db, j, *params):
            original(db, j, *params)
            if j['id'] == '1':
                raise RuntimeError('interrupted')

        args = dict(agree=True, ticket=response['ticket'], **p)
        with patch.object(helpers23, '_change', fail), self.assertRaises(RuntimeError):
            self.call('apply', **args)
        self.assertEqual(len(self.call('state')['jobs']), 2)
        self.assertFalse(self.call('apply', **args)['jobs'])
        with self.assertRaises(ValueError):
            self.call('apply', **args)
        with music22.database(self.ctx) as db:
            self.assertEqual(db.get('last'), 0)
            self.assertEqual([j['status'] for j in db.jobs()], ['new', 'new'])

    def test_respect_automation_expiration_and_media_gate(self):
        import time

        self.populate(1)
        with self.assertRaises(ValueError):
            self.call('configure', settings=dict(auto=True, days=1, expire=1, attempts=0))
        data = self.call('configure', settings=dict(auto=True, days=1, expire=3, attempts=1))
        self.rev = data['revision']
        now = int(time.time())
        with music22.database(self.ctx) as db:
            db.put('last', now)
            self.assertFalse(helpers23.recheck_due(db, now + 2 * 86400))
            db.put('auto', True)
            db.put('tested', music22.digest(db.config))
            self.assertFalse(helpers23.recheck_due(db, now + 4 * 86400))
            db.put('review23.next', 0)
            with patch('music22.time.time', return_value=now - 2 * 86400):
                db.save(db.job('0'), 'review', 'still pending')
        self.ctx['media_allowed'] = lambda: False
        music22.tick(self.ctx)
        self.assertEqual(self.call('state')['jobs'][0]['timer']['state'], 'due')
        self.ctx['media_allowed'] = lambda: True
        with patch('music22.process', side_effect=AssertionError):
            music22.tick(self.ctx)
        with music22.database(self.ctx) as db:
            job = db.job('0')
            self.assertEqual(job['status'], 'new')
            db.save(job, 'review', 'still pending')
        self.assertEqual(self.call('state')['jobs'][0]['timer']['state'], 'expired')

    def test_selection_rejects_unconfirmed_stale_and_protected(self):
        selection = self.populate()
        with self.assertRaises(ValueError):
            self.call('preview', op='delete', selection=selection)
        with self.assertRaises(ValueError):
            self.call('apply', op='pause', selection=selection, agree=True)
        with music22.database(self.ctx) as db:
            db.save(dict(db.job('1'), work='/kept'), 'review', 'changed')
        with self.assertRaises(ValueError):
            self.call('preview', op='pause', selection=selection)
        with self.assertRaises(ValueError):
            self.call(
                'preview', op='retry', selection={j['id']: j['snapshot'] for j in self.call('state')['jobs']}
            )

    def test_bookmarked_correction_only_lists_files_of_that_job(self):
        self.populate(2)
        with music22.database(self.ctx) as db:
            for j in list(db.jobs()):
                db.save(
                    dict(j, input_files=[j['id'] + '.flac'], plan={'triage': 'mapping'}), 'review', 'mapping'
                )
            import cleanup22

            cfg = cleanup22.DEFAULT
            db.put(
                'cleanup.observations',
                {
                    'scope': cleanup22._scope(db.config, cfg),
                    'items': {'q': {'id': '1', 'flags': ['Importfehler']}},
                },
            )
        state = self.call('state')
        self.assertEqual(next(j for j in state['jobs'] if j['id'] == '1')['alerts'], ['Importfehler'])
        self.assertTrue(all(j['correctable'] for j in state['jobs']))
        result = music22.handle('imports.sources', dict(page=1, job='1'), self.ctx)
        self.assertEqual(result['total'], 1)
        self.assertEqual(result['jobs'][0]['files'], ['1.flac'])

    def test_beets_console_bounded_and_no_disk_on_render(self):
        self.ctx['media_allowed'] = lambda: False
        with patch('subprocess.run') as cli:
            self.assertFalse(self.call('console', op='list_copies')['choices'])
            for payload in [
                dict(op='import'),
                dict(op='list', ids=['/recording']),
                dict(op='stats', ids=['fake']),
                dict(op='version && echo test'),
            ]:
                with self.assertRaises(ValueError):
                    self.call('console', **payload)
            cli.assert_not_called()

    def test_readonly_beets_commands_on_staged_audio(self):
        import shutil, music_metadata

        if not (shutil.which('ffmpeg') and shutil.which('beet')):
            self.skipTest('ffmpeg und Beets erforderlich')
        with patch('music_metadata.stage', return_value=self.ops.root):
            key = 'a' * 32
            folder = self.ops.root / key
            folder.mkdir()
            path = folder / 'source.flac'
            subprocess.run(
                [
                    'ffmpeg',
                    '-nostdin',
                    '-loglevel',
                    'error',
                    '-f',
                    'lavfi',
                    '-i',
                    'sine=duration=2',
                    '-metadata',
                    'title=BooksDemo',
                    '-c:a',
                    'flac',
                    str(path),
                ],
                check=True,
            )
            data = path.read_bytes()
            row = dict(
                id=key, status='inspected', ext='.flac', hash=music_metadata.sha256_file(path), size=len(data)
            )
            with music22.database(self.ctx) as db:
                music_metadata.store(db, row)
            self.assertIn('BooksDemo', self.call('console', op='list', ids=[key])['output'])
            self.assertTrue(self.call('console', op='stats', ids=[key])['output'])
            self.assertEqual(data, path.read_bytes())
            path.write_bytes(b'changed')
            with self.assertRaises(ValueError):
                self.call('console', op='list', ids=[key])

    def test_trash_is_reversible_until_confirmed_purge_and_checks_identity(self):
        import time, music_metadata

        self.populate(0)

        def meta(op, **p):
            return music22.handle('metadata_' + op, p, self.ctx)

        with patch('music_metadata.stage', return_value=self.ops.root):
            key = 'b' * 32
            folder = self.ops.root / key
            folder.mkdir()
            path = folder / 'source.flac'
            path.write_bytes(b'copy')
            row = dict(
                id=key,
                created=123,
                status='inspected',
                ext='.flac',
                hash=music_metadata.sha256_file(path),
                name='Demo',
                bytes=4,
                size=4,
            )
            with music22.database(self.ctx) as db:
                music_metadata.store(db, row)
            args = dict(id=key, confirm=True, signature=meta('list')['entries'][0]['trash_id'])
            meta('trash', **args)
            self.assertFalse(meta('list')['entries'])
            removed = meta('list')['trash'][0]
            p = dict(args, signature=removed['signature'])
            with self.assertRaises(ValueError):
                meta('purge_trash', **p)
            path.write_bytes(b'edit')
            with self.assertRaises(ValueError):
                meta('recover', **p)
            path.write_bytes(b'copy')
            meta('recover', **p)
            self.assertFalse(meta('list')['trash'])
            self.assertEqual(meta('list')['entries'][0]['id'], key)
            meta('trash', **args)
            p['signature'] = meta('list')['trash'][0]['signature']
            with patch('music_trash23.time.time', return_value=int(time.time()) + 400 * 86400):
                meta('purge_trash', **p)
            self.assertFalse(path.exists())
            self.assertFalse(meta('list')['trash'])
