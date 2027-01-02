"""Private fixtures only. No live sockets, host changes, credentials or media."""
import contextlib
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from cryptography.fernet import Fernet
import host67 as host
from operations22 import Operations, digest
import problems68 as p
import server67 as server


class Queue(unittest.TestCase):
    def setUp(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.now = 1800000000
        self.db = Operations(root=path/'test', key=Fernet.generate_key(), clock=lambda: self.now)
        self.cfg = dict(p.DEFAULT, media='review', allow_remux=True, server='off')
        self.db.put(p.CONFIG, self.cfg)
        self.ctx = dict(ops=self.db, media_allowed=lambda: True, import_lock=lambda: contextlib.nullcontext(True))
        self.video = Mock()
        self.item = dict(key='episode', title='Folge 8', risk='write', action='remux',
                         reason='Lesefehler', details={'fingerprint': 'a'}, evidence={'count': 1})
        self.video.scan.return_value = [self.item]
        self.enterContext(patch.object(p, 'adapter', return_value=self.video))
        self.enterContext(patch.object(p, 'WAKE', threading.Event()))
        p.observe(self.db, 'media', [self.item], self.cfg)

    def row(self):
        row, = p.read(self.db)['items'].values()
        return row

    def request(self, action, **params):
        row = self.row()
        query = dict(revision=digest(self.cfg), confirm=True, id=row['id'], rev=row['rev'])
        return p.handle(action, {**query, **params}, self.ctx)

    def test_strict_rules_and_confirm(self):
        for bad in (dict(limit=True), dict(audio='../../tmp'), dict(allow_replace='yes'),
                    dict(interval=4), dict(extra=1), dict(server='yes')):
            with self.assertRaises(ValueError):
                self.request('settings', settings={**self.cfg, **bad})
        for payload in ({'confirm':1}, {'revision':'stale'}, {'rev':'stale'}):
            with self.assertRaises(ValueError):
                self.request('approve', **payload)
        self.assertFalse(p.allowed(dict(self.item, action='replace'), self.cfg))
        self.assertFalse(p.allowed(dict(self.item, action='unsupported'), self.cfg))

    def test_changed_evidence_revokes_authority(self):
        self.request('approve')
        before = self.row()
        p.observe(self.db, 'media', [dict(self.item, details={'fingerprint':'b'})], self.cfg)
        self.assertEqual(self.row()['state'], 'review')
        self.assertNotEqual(before['rev'], self.row()['rev'])
        p.decide(self.ctx, self.cfg, before)
        self.video.execute.assert_not_called()

    def test_policy_change_revokes_pending(self):
        self.request('approve')
        before = self.row()
        self.request('settings', settings=dict(self.cfg, allow_remux=False))
        self.assertEqual(self.row()['state'], 'manual')
        p.decide(self.ctx, self.cfg, before)
        self.video.execute.assert_not_called()

    def test_wait_for_window_then_confirm_and_deduplicate(self):
        self.request('approve')
        stop = threading.Event()
        p.tick(dict(self.ctx, media_allowed=lambda:False), stop)
        self.video.scan.assert_not_called()
        self.video.execute.assert_not_called()
        self.now += 301
        self.video.execute.return_value = dict(state='resolved', message='Prüfung erfolgreich')
        p.tick(self.ctx, stop)
        self.video.execute.assert_called_once()
        self.assertEqual(p.view(self.db, {})['open'], 0)
        self.assertEqual(p.view(self.db, {'filter':'resolved'})['total'], 1)
        p.observe(self.db, 'media', [dict(self.item, state='resolved')], self.cfg)
        self.assertEqual(self.row()['attempts'], 1)

    def test_concurrent_scan_skipped_when_import_locked(self):
        self.request('approve')
        p.tick(dict(self.ctx, import_lock=lambda:contextlib.nullcontext(False)), threading.Event())
        self.video.scan.assert_not_called()
        self.video.execute.assert_not_called()

    def test_uncertain_write_requires_reconciliation(self):
        self.request('approve')
        self.video.execute.side_effect = TimeoutError('secret')
        p.decide(self.ctx, self.cfg, self.row())
        self.assertEqual(self.row()['state'], 'uncertain')
        self.assertNotIn('secret', self.row()['note'])
        with self.assertRaises(ValueError):
            self.request('approve')
        with self.assertRaises(ValueError):
            self.request('hold')
        self.request('approve', checked=True)
        self.assertEqual(self.row()['state'], 'approved')

    def test_restart_recovers_without_replay(self):
        book = p.read(self.db)
        book['items'][self.row()['id']]['state'] = 'running'
        self.db.put(p.LEDGER, book)
        stop = threading.Event()
        stop.set()
        p.run(self.ctx, stop)
        self.assertEqual(self.row()['state'], 'uncertain')
        self.video.execute.assert_not_called()

    def test_ai_cannot_grant_and_receives_redacted_summary(self):
        self.cfg.update(ai='review')
        self.db.put(p.CONFIG, self.cfg)
        item = dict(self.item, reason='Lesefehler https://private.invalid/a password=test-secret')
        p.observe(self.db, 'media', [item], self.cfg)
        ai = self.ctx['ai_incident'] = Mock(return_value={'ok': True, 'reason':'Token: test-secret', 'action':'approve'})
        self.request('ai')
        task, content, scope = ai.call_args.args
        self.assertEqual(task, 'video.remux')
        self.assertRegex(scope, r'^[0-9a-f]{64}$')
        for private in ('test-secret', 'private.invalid', 'fingerprint'):
            self.assertNotIn(private, json.dumps(content))
        self.assertEqual(self.row()['state'], 'review')
        self.assertNotIn('test-secret', self.row()['ai']['text'])
        self.video.execute.assert_not_called()

    def test_auto_diagnosis_shares_batch_limit(self):
        self.cfg.update(ai='auto', media='auto', limit=1)
        self.db.put(p.CONFIG, self.cfg)
        ai = self.ctx['ai_incident'] = Mock(return_value={'ok':True, 'reason':'Analyse'})
        p.tick(self.ctx, threading.Event())
        ai.assert_called_once()
        self.video.execute.assert_not_called()
        self.now += self.cfg['interval']*60
        self.video.execute.return_value = dict(state='resolved', message='OK')
        p.tick(self.ctx, threading.Event())
        ai.assert_called_once()
        self.video.execute.assert_called_once()

    def test_missing_configured_host_and_recovery(self):
        profile = dict(connected=False, components=[], checks=[], backups=[])
        with patch.dict(os.environ, BA_SERVER67_SOCKET='/test', BA_SERVER67_CHECKS='{}'), \
                patch.object(server,'status', return_value=profile):
            missing, = server.scan(self.db, self.ctx, {})
            profile['connected'] = True
            recovered, = server.scan(self.db, self.ctx, {})
        self.assertEqual(missing['key'], recovered['key'])
        self.assertEqual(missing['state'], 'open')
        self.assertEqual(recovered['state'], 'resolved')

    def test_host_gate(self):
        with self.assertRaises(ValueError):
            self.request('host')
        self.video.submit.assert_not_called()


class Server(unittest.TestCase):
    def test_endpoint_rules_do_not_follow_redirects(self):
        config = {'health':'http://local.invalid/health','token':'http://local.invalid/?token=sample',
                  'invalid':'http://test:sample@local.invalid/'}
        with patch.dict(os.environ, BA_SERVER67_CHECKS=json.dumps(config)), \
                patch.object(server.http.client, 'HTTPConnection') as conn:
            conn.return_value.getresponse.return_value.__enter__.return_value.status = 302
            result = server.endpoints()
            conn.assert_called_once_with('local.invalid', None, timeout=4)
            self.assertEqual(result[0]['detail'], 'HTTP 302')
            self.assertFalse(any(row['ok'] for row in result))
            self.assertNotIn('sample', json.dumps(result))
            conn.return_value.close.assert_called_once()

    def test_idle_check_precedes_submission(self):
        ctx = dict(ops=Mock(), host=Mock())
        valid = dict(id='test', hash='f'*64)
        with patch('maintenance22._media_idle', return_value=False) as idle, patch.object(server,'host') as send:
            for job in (dict(valid, id='../test'), dict(valid, hash='short'), valid):
                with self.assertRaises(ValueError):
                    server.submit(ctx, job)
            send.assert_not_called()
            idle.return_value = True
            send.return_value = {'accepted':True}
            self.assertTrue(server.submit(ctx, dict(valid, command='ignored'))['ok'])
            send.assert_called_once_with(dict(valid, op='apply'))

    def test_unavailable_or_oversize_socket_result(self):
        with patch.object(server.socket, 'socket') as sock:
            conn = sock.return_value.__enter__.return_value
            data = conn.makefile.return_value.__enter__.return_value.readline
            for raw in (b'{"schema":2}', b'{"schema":1}' + b' '*131072, b'{}', b'bad'):
                data.return_value = raw
                self.assertEqual(server.host({'op':'status'}), {})
            conn.connect.side_effect = OSError()
            self.assertFalse(server.host({'op':'status'}))


class LocalHost(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        lib, root, state = (base/name for name in ('lib','approvals','state'))
        for folder in (lib, root, state):
            folder.mkdir()
        self.enterContext(patch.multiple(host, ROOT=root, STATE=state, LIBRARIES=(lib,)))
        self.enterContext(patch.object(host, 'trusted'))
        self.enterContext(patch.object(host, 'idle'))
        self.restart = self.enterContext(patch.object(host, 'restart'))
        self.path = lib/'runner.py'
        self.old = b'v=1'
        self.new = b'v=2'
        self.path.write_bytes(self.old)
        self.old_sha = host.sha(self.old)
        self.new_sha = host.sha(self.new)
        (root/self.new_sha).write_bytes(self.new)
        self.inventory = root/'inventory.json'
        self.inventory.write_text(json.dumps(dict(version='old', files={
            str(self.path): dict(version='old', sha=self.old_sha)})))
        self.job = dict(id='test',kind='update', label='Probe', until=time.time()+1800,
                        files={str(self.path):dict(before=self.old_sha,after=self.new_sha)},
                        version='new',units=['books-audio-host.service'])

    def test_expired_consumed_and_invalid_proposals(self):
        file = host.ROOT/'test.job.json'
        file.write_text(json.dumps(dict(self.job, until=0)))
        self.assertEqual(host.proposals(), {})
        file.write_text(json.dumps(self.job))
        self.assertEqual(host.inspect()['jobs'][0]['hash'], host.sha(file.read_bytes()))
        (host.STATE/'test').mkdir()
        self.assertEqual(host.proposals(), {})
        file.write_text(json.dumps(dict(self.job,id='../../a')))
        with self.assertRaises(ValueError):
            host.proposals()

    def test_update_and_rollback_on_unhealthy_restart(self):
        for rollback in (True, False):
            with self.subTest(rollback=rollback):
                folder = host.STATE/str(rollback)
                folder.mkdir()
                self.restart.side_effect = [OSError(), None] if rollback else [None]
                host.apply(self.job, folder)
                report = host.inspect()
                self.assertEqual(report['last']['state'], 'failed' if rollback else 'resolved')
                self.assertEqual(report['version'], 'old' if rollback else 'new')
                self.assertTrue(report['components'][0]['ok'])
                self.assertEqual(self.path.read_bytes(), self.old if rollback else self.new)
                self.assertEqual((folder/'0.old').read_bytes(), self.old)

    def test_unsafe_units_paths_and_mutated_artifact_rejected(self):
        with self.assertRaises(ValueError):
            host.path_of(str(self.path.parent/'..'/'outside.py'))
        with self.assertRaises(ValueError):
            host.apply(dict(self.job, units=['other.service']), host.STATE)
        (host.ROOT/self.new_sha).write_bytes(b'changed')
        with self.assertRaises(ValueError):
            host.apply(self.job, host.STATE)
        self.restart.assert_not_called()
        self.assertEqual(self.path.read_bytes(), self.old)

    def test_recovery_requires_size_and_hash_before_exposing_file(self):
        payload = b'approved contents'
        job = dict(self.job, container='kopia', object='a'*32, bytes=len(payload), sha=host.sha(payload))
        def restore(cmd, **kwargs):
            self.assertEqual(cmd[-2:], ['show', job['object']])
            kwargs['stdout'].write(payload)
        with patch.object(host.sp, 'run', side_effect=restore):
            for i, overrides in enumerate((dict(bytes=3), dict(sha='0'*64), {})):
                folder = host.STATE/str(i)
                folder.mkdir()
                if overrides:
                    with self.assertRaises(ValueError):
                        host.recover({**job, **overrides},folder)
                    self.assertFalse((folder/'recovered').exists())
                else:
                    host.recover(job,folder)
                    self.assertEqual((folder/'recovered').read_bytes(), payload)


if __name__ == '__main__':
    unittest.main()
