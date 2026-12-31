import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cryptography.fernet import Fernet

import catalog57 as c
import catalog_links57 as links
import catalog_match57 as match
import operations22
import runtime22
import series22


def book(i, **changes):
    return dict(dict(id=str(i), title=f'Band {i}', author='Autor', ids=[f'gr:{i}'],
                     files=False, automatic=True, monitored=False), **changes)


class Service:
    def __init__(self, items):
        self.items = items
        self.calls = []
        self.custom = False
        self.scope = 'installation'
        self.failed = False
        self.writes = []
        self.timeout = False

    def adapter(self, ctx):
        return self

    def snapshot(self):
        self.calls.append('read')
        if self.failed:
            raise OSError('secret key')
        return copy.deepcopy(self.items)

    def add(self, item):
        self.writes.append(('add', item['id']))
        if self.timeout:
            raise TimeoutError('secret key')
        self.items.append(dict(item, id='new' + item['id']))
        return True

    def remove(self, item):
        self.writes.append(('remove', item['id']))
        self.items.remove(item)
        return True


class Catalog(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ctx = dict(root=self.root, media_allowed=lambda: True)
        self.clock = self.enterContext(patch('catalog57.time.time', return_value=2000000))
        self.source = Service([book(1), book(2)])
        self.dest = Service([book(1)])
        self.extra = Service([book(4)])
        self.links = dict(listenarr=self.source, chaptarr=self.dest, readarr=self.extra)
        for name, service in self.links.items():
            service.url = 'http://' + name
        self.enterContext(patch.object(c, 'discover', return_value=self.links))
        self.config = dict(c.DEFAULTS, leader='listenarr', targets=['chaptarr'],
                           guards={'chaptarr':dict(enabled=True, absolute=3, percent=500)})

    def status(self):
        return series22.handle('status', {}, self.ctx)['catalog']

    def command(self, name, **more):
        payload = dict(revision=self.status()['revision'], **more)
        return series22.handle('catalog_' + name, payload, self.ctx)['catalog']

    def view(self, service='chaptarr'):
        return next(v for v in self.status()['services'] if v['id'] == service)

    def enroll(self):
        self.command('save', config=self.config)
        self.command('preview')
        for s in c.selected(self.config):
            self.command('confirm', service=s)

    def run_due(self):
        self.clock.return_value += 3600
        with series22.database(self.ctx) as db:
            c.tick(self.ctx, db)

    def test_opt_in_and_verified_incremental_sync(self):
        self.run_due()
        self.assertFalse(self.source.calls)
        self.command('save', config=self.config)
        self.run_due()
        self.assertFalse(self.dest.writes)
        self.assertFalse(self.extra.calls)
        self.enroll()
        self.assertTrue(self.view()['ready'])
        self.assertEqual(self.view()['missing'], 1)
        self.command('preview')
        self.assertFalse(self.dest.writes)
        self.run_due()
        self.assertEqual(self.view()['added'], 1)
        self.assertEqual(self.dest.writes, [('add','2')])
        self.assertEqual(len(self.dest.items), 2)
        self.run_due()
        self.assertEqual(self.view()['missing'], 0)
        self.assertFalse(self.view()['issue'])
        self.assertFalse(self.extra.calls or self.source.writes)
        self.assertEqual(len(self.dest.writes), 1)

    def test_leader_growth_blocks_every_destination_without_deleting_source(self):
        self.config['guards']['listenarr'] = dict(enabled=True, absolute=8, percent=50)
        self.config['targets'].append('readarr')
        self.enroll()
        self.source.items.append(book(50))
        self.run_due()
        self.run_due()
        self.assertEqual(self.view('listenarr')['blocked'], 1)
        self.assertFalse(any(s.writes for s in self.links.values()))
        self.command('preview')
        self.command('confirm', service='listenarr')
        self.run_due()
        self.assertEqual(len(self.dest.writes), 2)
        self.assertEqual(len(self.extra.writes), 3)
        self.assertFalse(self.source.writes)

    def test_burst_repairs_require_two_observations_and_provenance(self):
        self.enroll()
        self.dest.items.extend([book(2), book(3), book(4, files=True), book(5, monitored=True),
                                book(6, automatic=False), book(7, files=None), book(8, ids=[]),
                                book(9, title='Band 1')])
        self.command('preview')
        self.run_due()
        self.assertEqual(self.view()['blocked'], 8)
        self.assertFalse(self.dest.writes)
        self.dest.items[3]['files'] = False
        self.run_due()
        self.assertEqual(self.dest.writes, [('remove', '3')])
        self.assertEqual(self.view()['removed'], 1)
        self.clock.return_value += match.DAY + 1
        self.run_due()
        self.assertEqual(self.view()['blocked'], 7)
        self.assertFalse(self.source.writes)
        self.assertEqual(len(self.dest.writes), 1)

    def test_growth_disabled_is_per_service(self):
        self.config['guards']['chaptarr']['enabled'] = False
        self.config['guards']['readarr'] = dict(c.POLICY, enabled=True)
        self.enroll()
        for service in self.dest, self.extra:
            service.items.extend([book(i) for i in range(10,20)])
        self.run_due()
        self.run_due()
        self.assertFalse(self.view()['issue'])
        self.assertTrue(self.view('readarr')['issue'])
        self.assertFalse(self.extra.writes)
        self.assertEqual(self.dest.writes, [('add','2')])

    def test_previous_file_proof_cannot_be_forgotten_by_a_preview_or_loss(self):
        self.enroll()
        self.dest.items.extend(book(i) for i in [3,4,5])
        self.run_due()
        self.dest.items[1]['files'] = True
        self.command('preview')
        self.dest.items[1]['files'] = False
        first = self.dest.items.pop(0)
        self.dest.items[1]['monitored'] = True
        self.run_due()
        self.dest.items[1]['monitored'] = False
        self.dest.items.insert(0, first)
        self.run_due()
        self.run_due()
        self.assertEqual(self.dest.writes, [('remove','5')])

    def test_leader_account_switch_invalidates_target_and_history(self):
        self.enroll()
        self.dest.items.extend(book(i) for i in [3,4,5])
        self.run_due()
        self.source.scope = 'other account'
        self.assertFalse(self.view()['ready'])
        self.command('preview')
        self.command('confirm', service='listenarr')
        self.run_due()
        self.assertFalse(self.dest.writes)
        self.assertFalse(self.view()['ready'])

    def test_stale_preview_and_source_change_revoke_approval(self):
        self.enroll()
        self.command('preview')
        rev = self.status()['revision']
        self.dest.items[0]['title'] = 'geändert'
        with self.assertRaises(ValueError):
            self.command('confirm', service='chaptarr')
        self.source.scope = 'other instance'
        with self.assertRaises(ValueError):
            series22.handle('catalog_run', {'revision':rev}, self.ctx)
        self.run_due()
        self.assertFalse(self.dest.writes)
        self.assertFalse(self.view('listenarr')['ready'])
        self.command('save', config=dict(self.config, leader='readarr'))
        self.assertFalse(self.view()['ready'])

    def test_unavailable_leader_cannot_trigger_cleanup(self):
        self.enroll()
        self.dest.items.extend([book(i) for i in range(4,10)])
        self.run_due()
        self.source.failed = True
        self.run_due()
        self.assertNotIn('secret',json.dumps(self.status()))
        self.source.failed = False
        self.source.items.pop()
        self.run_due()
        self.assertFalse(self.dest.writes)
        self.assertTrue(self.view('listenarr')['issue'])

    def test_missing_window_and_write_uncertainty(self):
        self.enroll()
        self.ctx['media_allowed'] = lambda: False
        self.command('run')
        self.assertFalse(self.dest.writes)
        self.ctx['media_allowed'] = lambda: True
        self.dest.timeout = True
        self.run_due()
        self.assertIn('offen', self.view()['issue'])
        self.dest.timeout = False
        self.run_due()
        self.assertEqual(len(self.dest.writes), 1)
        self.command('preview')
        self.command('confirm', service='chaptarr')
        self.run_due()
        self.assertEqual(self.view()['added'], 1)

    def test_budget_and_repeated_runs(self):
        self.config['batch'] = 1
        self.source.items.extend([book(3), book(4)])
        self.enroll()
        for n in range(1,4):
            self.run_due()
            self.assertEqual(len(self.dest.writes), n)
        self.assertFalse(self.view()['issue'])

    def test_no_title_only_writes_or_ambiguous_editions(self):
        self.source.items.extend([book(3, ids=[]),book(4, ids=['gr:2']),book(6, title='Band 1')])
        self.enroll()
        self.run_due()
        self.assertFalse(self.dest.writes)
        self.assertEqual(self.view()['blocked'], 4)

    def test_invalid_settings(self):
        for bad in [dict(batch=True), dict(leader=''), dict(interval=0), dict(targets=['listenarr']),
                    dict(targets=['chaptarr'] * 2), dict(guards={'chaptarr':dict(c.POLICY,enabled=1)}),
                    dict(targets=['audiobookshelf']),dict(leader='xyz')]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.command('save', config=dict(self.config, **bad))
        self.dest.url = self.source.url
        with self.assertRaises(ValueError):
            self.command('save', config=self.config)

    def test_unknown_write_is_not_reported_as_success(self):
        self.enroll()
        with patch.object(self.dest,'add',return_value=True):
            self.run_due()
        self.assertEqual(self.view()['added'], 0)
        self.assertIn('offen', self.view()['issue'])

    def test_existing_unowned_entries_are_reported_but_protected(self):
        self.dest.items.extend(book(i) for i in [3,4,5])
        self.command('save', config=self.config)
        self.command('preview')
        self.assertIn('3 Titel ohne',self.view()['reason'])
        self.enroll()
        self.run_due()
        self.run_due()
        self.assertEqual(self.dest.writes,[('add','2')])

    def test_local_listenarr_reference_checks_label_format_and_conflicting_asins(self):
        ref = 'local:listenarr-9'
        row = book(9, ids=[ref], format='audiobook')
        self.source.items = [row]
        self.dest.items = [dict(row, id='123')]
        self.assertEqual(match.Snapshot(self.source).diff(match.Snapshot(self.dest)), ([], []))
        row['ids'] = [ref, 'asin:B123456789']
        for change in (dict(title='Anderes Buch'), dict(author='Anderer Autor'),
                       dict(format='ebook'), dict(ids=[ref,'asin:B987654321'])):
            self.dest.items = [dict(row, id='123', **change)]
            self.assertEqual(match.Snapshot(self.source).diff(match.Snapshot(self.dest)), ([], [row]))
        self.dest.items = [dict(row,id='123'), dict(row,id='456')]
        self.assertEqual(match.Snapshot(self.source).diff(match.Snapshot(self.dest)), ([], [row]))

    def test_small_target_loss_requires_repeat_before_restoring_title(self):
        self.source.items = [book(i) for i in range(1,11)]
        self.dest.items = copy.deepcopy(self.source.items)
        self.enroll()
        self.dest.items.pop()
        self.run_due()
        self.assertFalse(self.dest.writes)
        self.run_due()
        self.assertEqual(self.dest.writes,[('add','10')])
        self.run_due()
        self.assertFalse(self.view()['issue'])

    def test_unexpected_monitoring_after_add_halts_another_write(self):
        self.enroll()
        def unexpected(item):
            self.dest.items.append(dict(item, monitored=True))
            return True
        with patch.object(self.dest,'add',side_effect=unexpected):
            self.run_due()
        self.assertIn('offen', self.view()['issue'])


class Connections(unittest.TestCase):
    def test_stream_objects_and_reject_truncation(self):
        docs = [{'id':n, 'name':'🙂ü {},\n"'} for n in range(5)]
        raw = json.dumps(docs, ensure_ascii=False).encode()
        self.assertEqual(list(links._array(bytes([v]) for v in raw)),docs)
        for malformed in [b'[1]', b'[{},]',b'[{}', b'[][]', b'{}', b'[{]']:
            with self.assertRaises(ValueError):
                list(links._array([malformed]))

    def test_real_queue_encrypted_link_no_disclosure(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {'ADMIN_STATE_DIR':root},clear=True):
            ops = operations22.Operations(root=Path(root),key=Fernet.generate_key())
            ctx = runtime22.context(ops)
            def call(action, **payload):
                rev=series22.handle('status',{},ctx)['catalog']['revision']
                return series22.handle('catalog_'+action,dict(payload,revision=rev),ctx)['catalog']
            with patch.object(links.Link,'adapter',return_value=Service([book(2)])):
                result=call('connect',service='chaptarr',url='http://chaptarr:8789',key='sensitive-value')
            self.assertTrue(result['services'][0]['custom'])
            with series22.database(ctx) as db:
                c.tick(ctx, db)
            self.assertNotIn('sensitive-value',json.dumps(result))
            self.assertNotIn(b'sensitive-value',(Path(root)/'series22.sqlite').read_bytes())
            self.assertEqual(call('disconnect',service='chaptarr')['services'],[])

    def test_address_restrictions_and_unconfigured_devices(self):
        for bad in ['http://169.254.169.254','http://example.org','HTTP://example.org',
                    'https://user:pass@service','https://server/elsewhere']:
            with self.assertRaises(ValueError):
                links.custom_link('chaptarr',bad,'key')
        with self.assertRaises(ValueError):
            links.custom_link('chaptarr','http://chaptarr','bad\nKey')


class Integration(unittest.TestCase):
    def test_connections_scope_reused_and_no_credentials_in_view(self):
        from connection_manager import ConnectionManager
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            key = Fernet.generate_key()
            (directory/'key').write_bytes(key)
            profile = ConnectionManager(directory, {
                'bo_url':'http://bookorbit:9000','abs_url':'http://abs:80',
                'abs_version':'2.37.1','auto_discovery':dict(abs_library_id='reading',bo_library_ids=[1])
            }, dict(bo_username='private', bo_password='bo-secret', abs_token='private-token'), key)
            profile.seed()
            env = dict(ADMIN_STATE_DIR=root, ADMIN_KEY_FILE=str(directory/'key'),
                       LISTENARR_ORIGIN='http://listenarr:4545',LISTENARR_KEY_FILE=str(directory/'api'))
            (directory/'api').write_text('listenarr-private')
            with patch.dict(os.environ,env,clear=True):
                status = series22.handle('status',{},dict(root=directory))['catalog']
                scopes = {link.name:link.libraries for link in links._profiles()}
                self.assertEqual(scopes, dict(bookorbit=(1,), audiobookshelf=('reading',)))
            self.assertEqual({i['id'] for i in status['services']},{'audiobookshelf','bookorbit','listenarr'})
            for phrase in ['private','secret','http://']:
                self.assertNotIn(phrase,json.dumps(status))

    def test_rolling_window_and_sticky_quarantine(self):
        control = match.Snapshot(Service([book(1)]))
        evidence = match.trust(control,'instance')
        policy = dict(enabled=True, absolute=2, percent=500)
        pair = match.Snapshot(Service([book(1),book(2)]))
        self.assertFalse(match.Growth(pair, evidence, policy, 1).alert)
        group = match.Snapshot(Service([book(1),book(2),book(3)]))
        self.assertTrue(match.Growth(group,evidence,policy,match.DAY-1).alert)
        self.assertTrue(match.Growth(pair,evidence,policy,match.DAY*7).alert)
        self.assertFalse(match.Growth(control,evidence,policy,match.DAY*8).alert)

    def test_rebuilt_catalog_burst_at_incident_scale(self):
        class Large:
            def snapshot(self):
                for i in range(1,53655):
                    yield book(i,author='Na' if i>1934 else 'Autor')
        original = match.Snapshot(Service([book(i) for i in range(1,1935)]))
        evidence = match.trust(original,'same')
        snap = match.Snapshot(Large())
        policy = dict(c.POLICY, enabled=True)
        changed = match.Growth(snap,evidence,policy,1000)
        self.assertEqual(changed.count,51720)
        self.assertTrue(changed.alert)
        self.assertEqual(snap.eligible(original,changed),[])
        changed = match.Growth(snap,evidence,policy,2000)
        self.assertEqual(len(snap.eligible(original,changed)),51720)


class WorkerContract(unittest.TestCase):
    """Run the actual worker, transport, both adapters and state machine against scripted HTTP."""
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name)
        self.enterContext(patch.dict(os.environ, {'ADMIN_STATE_DIR':work.name}, clear=True))
        self.ops = operations22.Operations(root=root, key=Fernet.generate_key())
        self.ctx = dict(runtime22.context(self.ops),media_allowed=lambda:True)
        self.enterContext(patch('catalog_links57.validate_url', wraps=lambda u, **kw:u))
        self.transport = self.enterContext(patch('requests.Session.request',side_effect=self.serve))
        self.books = []
        self.actions = []
        self.author = dict(id=14, authorName='Autor')
        self.original = dict(title='Erster Band',id=4,authors=['Autor'],asin='B012345678',fileCount=1)
        self.result = dict(id=0,author=self.author,title='Erster Band',foreignBookId='gr:1',
                           asin='B012345678',mediaType='audiobook')
        self.asin_status = 404

    def serve(self, method, url, **kw):
        from unittest.mock import MagicMock
        self.assertFalse(kw['allow_redirects'])
        self.assertTrue(kw['stream'])
        self.assertEqual(kw['headers']['X-Api-Key'],'test-only')
        base,route = url.split('/api/v1/')
        code = 200
        if base == 'http://listenarr' and route == 'library':
            value = [self.original]
        elif route.startswith('library/by-asin/'):
            value, code = None,self.asin_status
        elif base == 'http://chaptarr' and method == 'GET':
            value = {'author':[self.author], 'book':self.books, 'book/lookup':[self.result],
                     'bookfile':[],'book/9':self.books[-1] if self.books else None}[route]
        elif method == 'POST' and route == 'book':
            payload = kw['json']
            self.assertFalse(payload['addOptions']['searchForNewBook'])
            self.assertEqual(payload['author']['id'],14)
            self.actions.append(method)
            value = dict(payload,id=6,hasFiles=False,statistics={'bookFileCount':0})
            self.books.append(value)
            code = 201
        elif method == 'DELETE' and route == 'book/9':
            self.assertEqual(kw['params']['deleteFiles'],'false')
            self.assertEqual(kw['params']['applyToBothFormats'],'false')
            self.actions.append(method)
            self.books.pop()
            value = None
        else:
            raise AssertionError((method,url))
        response=MagicMock()
        response.__enter__.return_value = response
        response.status_code = code
        raw = json.dumps(value).encode()
        response.iter_content.return_value = [raw[:3],raw[3:]]
        return response

    def send(self, action, **args):
        now = series22.handle('status',{},self.ctx)['catalog']
        job = self.ops.submit('series22','catalog_'+action,dict(args, revision=now['revision']))
        self.assertTrue(runtime22.execute(self.ops,'series22',series22,self.ctx))
        result = self.ops.poll(job)
        self.assertEqual(result['state'],'done',result)
        return result['result']['catalog']

    def test_from_encrypted_connections_to_verified_cleanup(self):
        for service in ('listenarr','chaptarr'):
            self.send('connect', service=service, url='http://'+service, key='test-only')
        self.send('save', config=dict(c.DEFAULTS,leader='listenarr',targets=['chaptarr'],
                                      guards={'chaptarr':dict(c.POLICY, enabled=True, absolute=1)}))
        self.send('preview')
        for service in ('listenarr','chaptarr'):
            self.send('confirm',service=service)
        self.send('run')
        self.assertEqual(self.actions,['POST'])
        self.books.append(dict(self.books[0],id=9,foreignBookId='gr:88',title='Ungewollter Titel',
                               asin='B098765432',addOptions={'addType':'automatic','searchForNewBook':False}))
        self.send('run')
        self.assertEqual(self.actions,['POST'])
        result = self.send('run')
        self.assertEqual(self.actions,['POST','DELETE'])
        self.assertEqual(result['services'][1]['removed'],1)
        self.assertNotIn('test-only',json.dumps(result))
        self.assertEqual([b['id'] for b in self.books],[6])

    def test_absence_only_on_exact_not_found(self):
        api = links.custom_link('listenarr','http://listenarr','test-only').adapter(self.ctx)
        path = '/api/v1/library/by-asin/B012345678'
        self.assertIsNone(api.request('GET',path))
        for status in (200, 204, 301, 500):
            self.asin_status = status
            with self.assertRaises((ValueError,RuntimeError)):
                api.request('GET',path)
