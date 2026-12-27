import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler, HTTPServer
from cryptography.fernet import Fernet
import arr23
import ai22
import mcp22
from operations22 import Operations
from runtime22 import context


class Engine(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ops = Operations(tmp.name, Fernet.generate_key())
        self.ctx = dict(context(self.ops), media_allowed=lambda: True)
        engine = os.getenv('BA_TEST_ARR')
        if engine:
            self.ctx['arr_test_engine'] = Path(engine)
        self.args = {'name': 'trigger_scan', 'args': {'service': 'lidarr'}}
        self.cfg = {
            'revision': 0,
            'kind': 'lidarr',
            'credential': 'private-key-1234567',
            'level': 'write',
            'grant': True,
            'url': 'http://127.0.0.1:7777',
        }
        self.value = dict(
            applied=False, tier='safe', target='lidarr', tool='trigger_scan', service='lidarr', noop=False
        )

    def call(self, action, **kw):
        return ai22.handle('arr.' + action, kw, self.ctx)

    def install(self):
        resp = self.call('save', **self.cfg)
        self.assertNotIn(self.cfg['credential'], str(resp))
        return self.call('toggle', revision=1, enabled=True)

    def stub(self):
        def run(ctx, **args):
            if args['action'] == 'validate':
                return {'ok': True}
            if args['action'] == 'catalog':
                return {
                    'tools': [
                        {'name': k, 'inputSchema': {'type': 'object'}} for k in ('trigger_scan', 'get_queue')
                    ]
                }
            if args['action'] == 'apply':
                return {'value': {'applied': True}}
            return {'value': self.value}

        fake = patch.object(arr23, '_run', side_effect=run)
        self.addCleanup(fake.stop)
        return fake.start()

    def test_optin_and_url_bound_secrets(self):
        self.assertFalse(self.call('state')['enabled'])
        with self.assertRaises(ValueError):
            self.call('read', revision=0, **self.args)
        self.stub()
        self.install()
        for change in (
            dict(url='http://elsewhere', credential=''),
            dict(grant=False),
            dict(url='http://169.254.169.254'),
        ):
            with self.assertRaises(ValueError):
                self.call('save', **{**self.cfg, 'revision': 2, **change})
        self.assertNotIn(self.cfg['credential'], str(self.call('state')))
        for file in self.ops.root.glob('operations.sqlite*'):
            self.assertNotIn(self.cfg['credential'].encode(), file.read_bytes())

    def test_no_replay_no_unapproved_writes(self):
        self.stub()
        self.install()
        value = self.call('preview', revision=2, **self.args)
        apply = {**self.args, 'revision': 2, 'agree': True, 'ticket': value['ticket'], 'target': 'lidarr'}
        for change in (
            dict(agree=False),
            dict(target='not-previewed'),
            dict(args={'service': 'sonarr'}),
            dict(ticket='x'),
            dict(revision=1),
            dict(args={'confirm': 'x'}),
        ):
            with self.assertRaises(ValueError):
                self.call('apply', **{**apply, **change})
        self.ctx['media_allowed'] = lambda: False
        with self.assertRaises(ValueError):
            self.call('apply', **apply)
        self.ctx['media_allowed'] = lambda: True
        self.call('apply', **apply)
        with self.assertRaises(ValueError):
            self.call('apply', **apply)

    def test_interrupted_write_survives_restart_and_requires_specific_review(self):
        stub = self.stub()
        self.install()
        preview = self.call('preview', revision=2, **self.args)
        with patch.object(arr23, '_run', side_effect=ValueError('Keine Antwort')):
            with self.assertRaisesRegex(ValueError, 'Keine Antwort'):
                self.call(
                    'apply', revision=2, ticket=preview['ticket'], agree=True, target='lidarr', **self.args
                )
        self.ctx = dict(context(self.ops), media_allowed=lambda: True)
        pending = self.call('state')['unresolved']
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]['tool'], 'trigger_scan')
        with self.assertRaisesRegex(ValueError, 'Offene Übertragungen'):
            self.call('preview', revision=2, **self.args)
        acknowledgement = dict(id=pending[0]['id'], checked=True, outcome='missing', revision=2)
        for patch_data in (dict(checked=False), dict(outcome='retry'), dict(id='x')):
            with self.assertRaises(ValueError):
                self.call('reconcile', **dict(acknowledgement, **patch_data))
        stub.reset_mock()
        state = self.call('reconcile', **acknowledgement)
        self.assertEqual(state['unresolved'], [])
        self.assertIn('nicht ausgeführt', state['events'][0]['status'])
        stub.assert_not_called()
        with self.assertRaises(ValueError):
            self.call('reconcile', **acknowledgement)
        self.assertIn('ticket', self.call('preview', revision=2, **self.args))

    def test_external_only_explicitly_granted_reads(self):
        self.stub()
        self.install()
        tools = arr23.diagnostics(self.ctx)
        self.assertEqual(list(tools), ['arr.get_queue.v2'])
        key = list(tools)[0]
        account = {'name': 'test', 'allowed': [key, 'arr.trigger_scan.v2']}

        def rpc(method, params={}):
            return mcp22.dispatch(dict(method=method, params=params, jsonrpc='2.0', id=3), account, self.ctx)

        self.assertEqual([x['name'] for x in rpc('tools/list')['result']['tools']], [key])
        self.assertIn('error', rpc('tools/call', {'name': 'arr.trigger_scan.v2'}))
        self.assertFalse(rpc('tools/call', {'name': key, 'arguments': {'limit': 2}})['result']['isError'])
        self.call('toggle', revision=2, enabled=False)
        self.assertIn('error', rpc('tools/call', {'name': key}))

    def test_original_resources_follow_grants(self):
        stub = self.stub()
        self.install()
        cfg = self.ops.get(arr23.CONFIG)
        cfg['catalog'].update(
            prompts=[dict(name='whats_wrong')],
            resources=[
                dict(uri='arr://docs/get_queue'),
                dict(uri='arr://instances'),
                dict(uri='arr://docs/delete_media'),
            ],
        )
        self.ops.put(arr23.CONFIG, cfg)
        account = {'name': 'test', 'allowed': ['arr.get_queue.v2']}

        def rpc(method, **params):
            return mcp22.dispatch(dict(method=method, params=params, jsonrpc='2.0', id=4), account, self.ctx)

        self.assertIn('resources', rpc('initialize')['result']['capabilities'])
        self.assertEqual(rpc('resources/list')['result']['resources'], [dict(uri='arr://docs/get_queue')])
        self.assertEqual(rpc('prompts/list')['result']['prompts'], [dict(name='whats_wrong')])
        self.assertIn('error', rpc('resources/read', uri='arr://instances'))
        self.assertIn('error', rpc('prompts/get', name='unknown'))
        stub.side_effect = None
        stub.return_value = {'value': {'contents': [{'text': 'queue help'}]}}
        self.assertIn('queue help', str(rpc('resources/read', uri='arr://docs/get_queue')))
        self.call('toggle', revision=2, enabled=False)
        self.assertIn('error', rpc('prompts/list'))

    def test_original_lidarr_preview_and_confirm(self):
        if not (Path(self.ctx.get('arr_test_engine', arr23.HOME)) / 'node_modules').is_dir():
            self.skipTest('Original-Engine benötigt npm ci in third_party/arr-mcp')
        self.assertEqual(arr23._run(self.ctx, action='info'), arr23.SURFACE)
        self.assertEqual(
            (len(arr23.SURFACE['tools']), len(arr23.SURFACE['writes']), len(arr23.SURFACE['services'])),
            (44, 25, 23),
        )
        calls = []

        class Lidarr(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                calls.append((self.path, json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
                self.send_response(201)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(b'{"id":11}')

        server = HTTPServer(('127.0.0.1', 0), Lidarr)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.cfg.update(url='http://127.0.0.1:' + str(server.server_port))
        cfg = self.install()
        self.assertGreater(len(cfg['catalog']['tools']), 20)
        self.assertNotIn(self.cfg['credential'], str(cfg))
        self.assertIn('value', self.call('resource', revision=2, name='arr://instances'))
        account = {'name': 'test', 'allowed': ['arr.get_stack_health.v2']}

        def rpc(method, **params):
            return mcp22.dispatch(dict(method=method, params=params, jsonrpc='2.0', id=1), account, self.ctx)

        self.assertIn('messages', rpc('prompts/get', name='whats_wrong')['result'])
        self.assertIn('contents', rpc('resources/read', uri='arr://instances')['result'])
        preview = self.call('preview', **self.args, revision=2)
        self.assertFalse(preview['value']['applied'])
        self.assertFalse(calls)
        apply = dict(
            self.args, ticket=preview['ticket'], target=preview['value']['target'], revision=2, agree=True
        )
        result = self.call('apply', **apply)
        self.assertTrue(result['value']['applied'])
        self.assertEqual(1, len(calls))
        self.assertEqual('/api/v1/command', calls[0][0])
        with self.assertRaises(ValueError):
            self.call('apply', **apply)
        self.assertEqual(1, len(calls))

    def test_gui_shares_only_matching_music_observations(self):
        import cleanup22, music22

        self.stub()
        self.install()
        with music22.database(self.ctx) as db:
            db.config.update(
                enabled=True, url=self.cfg['url'], secret=self.ctx['seal'](self.cfg['credential'])
            )
            db.put('config', db.config)
            opts = dict(cleanup22.DEFAULT, enabled=True)
            db.put('cleanup.config', opts)
            row = dict(
                id=14,
                downloadId='sample',
                title='Album',
                status='completed',
                trackedDownloadState='importFailed',
                downloadClient=db.config['client'],
                category=db.config['category'],
                albumId=5,
                artistId=2,
            )
            cleanup22.observe(db, self.ctx, [row], 300)
            record = music22.queue_record(row)
            key = music22.identity(db.config, record)
            db.save(dict(id=key, row=record, config=music22.digest(db.config)), 'review', 'mapping')
        req = dict(revision=2, name='get_queue', args={})
        self.assertNotIn('music_context', self.call('read', **req))
        summary = self.call('read', **req, music_context=True)['music_context']
        self.assertEqual(summary['count'], 1)
        self.assertEqual(summary['issues'][0]['job'], key)
        with music22.database(self.ctx) as db:
            db.put('config', dict(db.config, secret=self.ctx['seal']('different')))
        self.assertIsNone(self.call('read', **req, music_context=True)['music_context'])

    def test_existing_lidarr_is_linked_readonly_without_copying_credentials(self):
        import music22

        fake = self.stub()
        with music22.database(self.ctx) as db:
            db.put(
                'config',
                dict(
                    db.config,
                    enabled=True,
                    url=self.cfg['url'],
                    secret=self.ctx['seal'](self.cfg['credential']),
                ),
            )
        src = self.call('state')['sources']['music']
        self.assertNotIn(self.cfg['credential'], str(src))
        result = self.call('connect', revision=0, source='music', signature=src['signature'])
        self.assertTrue(result['profiles'][0]['linked'])
        self.assertNotIn('api_key', self.ops.get(arr23.CONFIG)['services']['lidarr'])
        self.assertEqual(fake.call_args.kwargs['services']['lidarr']['api_key'], self.cfg['credential'])
        result = self.call('toggle', revision=1, enabled=True)
        self.assertNotIn('ticket', self.call('preview', revision=2, **self.args))
        self.assertNotIn(self.cfg['credential'], str(result))
        with music22.database(self.ctx) as db:
            db.put('config', dict(db.config, secret=self.ctx['seal']('changed')))
        self.assertTrue(self.call('state')['profiles'][0]['changed'])
        with self.assertRaises(ValueError):
            self.call('read', name='get_queue', revision=2)
        self.call('toggle', revision=2, enabled=False)
        self.call('remove', revision=3, id='lidarr')
        with self.assertRaises(ValueError):
            self.call('connect', revision=4, source='music', signature=src['signature'])

    def test_no_helper_service_profile_or_raw_lidarr_import(self):
        self.stub()
        self.assertNotIn('cleanuparr', self.call('state')['surface']['services'])
        with self.assertRaises(ValueError):
            self.call('save', **dict(self.cfg, kind='cleanuparr'))
        self.install()
        cfg = self.ops.get(arr23.CONFIG)
        cfg['catalog']['tools'].append({'name': 'import_download'})
        self.ops.put(arr23.CONFIG, cfg)
        result = self.call('preview', revision=2, name='import_download', args={'service': 'lidarr'})
        self.assertTrue(result['refused'])
        self.assertNotIn('ticket', result)

    def test_masked_confirmation_preserves_original_plan(self):
        mocked = self.stub()
        self.cfg['credential'] = '123'
        self.value['target'] = 'lidarr:123'
        self.install()
        preview = self.call('preview', revision=2, **self.args)
        self.assertEqual(preview['value']['target'], 'lidarr:[entfernt]')
        self.call(
            'apply', revision=2, ticket=preview['ticket'], agree=True, target='lidarr:[entfernt]', **self.args
        )
        self.assertEqual(mocked.call_args.kwargs['expected']['target'], 'lidarr:123')
        self.assertEqual(mcp22._safe({'radarr/4k': 7, 'path/file': 9, '/private': 2}), {'radarr/4k': 7})
