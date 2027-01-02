"""Regression coverage for diagnosis inputs and pending work, using local fixtures."""
import json
import os
import unittest
import tempfile
from pathlib import Path
from cryptography.fernet import Fernet
from operations22 import Operations
from unittest.mock import patch

import ai22
import booksources30
import diagnosis69
import lidarr29
import links71
import media69
import problems68 as p
import server67
import service_checks72 as checks
import test_ai72
import test_diagnosis69
import tracking26


class Diagnosis(unittest.TestCase):
    def setUp(self):
        self.t = test_ai72.Routing()
        self.addCleanup(self.t.doCleanups)

    def test_24_missing_price(self):
        self.check_correction('price')

    def test_24_cap_too_low(self):
        self.check_correction('budget')

    def check_correction(self, reason):
        x = self.t.diagnostic()
        x.grant()
        route = x.call()['tasks']['video.remux']['effective']
        rate = dict(route, input=100, output=100)
        x.call('budget46', day=0.01, month=0, revision=0, rates=[rate] if reason=='budget' else [])
        self.assertEqual(x.scan()['code'], reason)
        self.assertEqual(x.scan()['code'], reason)
        self.assertEqual(x.model.call_count, 0)
        self.assertEqual(len(x.row()['evaluations']), 1)
        x.call('budget46', day=2 if reason=='budget' else 0.01, month=0, revision=1,
               rates=[rate] if reason=='budget' else [dict(route, input=0.01, output=0.01)])
        self.assertEqual(x.scan()['code'], 'ok')
        x.call('budget46', day=4, month=0, revision=2, rates=[rate])
        self.assertEqual(x.scan()['code'], 'ok')
        self.assertEqual(x.model.call_count, 1)
        self.assertEqual(len(x.row()['evaluations']), 2)

    def test_24_only_spending_limit_reopens_on_new_day(self):
        x = self.t.diagnostic()
        x.grant()
        route = x.call()['tasks']['video.remux']['effective']
        x.call('budget46', day=0.01, month=0, revision=0, rates=[dict(route, input=100, output=100)])
        with patch.object(ai22.time, 'time', return_value=1900000000) as clock:
            self.assertEqual(x.scan()['code'], 'budget')
            x.scan()
            clock.return_value += 86400
            x.scan()
            x.scan()
            self.assertEqual(len(x.row()['evaluations']), 2)
            self.assertEqual(x.model.call_count, 0)

    def test_25_identical_http_errors_carry_distinct_operations(self):
        x = self.t.fixture(test_diagnosis69.Routes)
        x.grant('maintenance.server')
        x.db.put(tracking26.POLICY, dict(enabled=True, rev=1))
        for key in [booksources30.PROFILE, lidarr29.PROFILE]:
            x.db.put(key, dict(revision=1))
        affected = {checks.TRACK:'progress_fetch', checks.MUSIC:'music_search', checks.BOOK+'listenarr':'book_search'}
        for key in affected:
            for i in range(3):
                checks.record(x.db, key, 1, x.now+i, 503)
        for key, item in links71.incident_rows(x.db):
            self.assertTrue(diagnosis69.advise(x.ctx, item, 'server')['ok'])
            payload = x.model.call_args.args[4]
            self.assertIn('operation='+affected[key], payload)
            self.assertNotIn('listenarr', payload)
        self.assertEqual(x.model.call_count, 3)

    def test_26_podcast_preview_never_inherits_book_count(self):
        x = self.t.fixture(test_diagnosis69.Routes)
        x.grant('podcasts.match')
        with patch.dict(os.environ, ADMIN_STATE_DIR=str(x.db.root)):
            d = x.db.root/'control'
            d.mkdir(exist_ok=True)
            for books, pods in [(0, 2), (4, 0)]:
                (d/'status.json').write_text(json.dumps(dict(
                    summary=dict(podcasts_blocked=pods, blocked=books, healthy=False),
                    blocked=[{}]*books, podcasts=dict(enabled=True, blocked=[{}]*pods))))
                self.assertEqual(x.call('preview', task='podcasts.match')['data']['count'], pods)


class Capacity(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(p, 'CAPACITY', 2))
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.o = Operations(root, Fernet.generate_key())
        self.ctx = dict(ops=self.o, root=root)
        self.enterContext(patch.dict(os.environ, ADMIN_STATE_DIR=str(root)))
        self.o.put(p.CONFIG, dict(p.DEFAULT, library='observe', server='observe', media='off', limit=2))
        self.cfg = p.policy(self.o)
        control = self.o.root/'control'
        control.mkdir(exist_ok=True)
        data = [dict(abs_id=str(i+1), status="blocked", title='A', type='audiobook', item_blocked=True) for i in range(7)]
        (control/'status.json').write_text(json.dumps(dict(books=data)))
        self.incoming = list(media69._sync(control))
        p.observe(self.o, 'library', self.incoming[:2], self.cfg)

    def test_29_later_rows_rotate_into_backlog(self):
        for size in (2, 4, 5, 5):
            p.observe(self.o, 'library', media69.scan(self.o, self.ctx, self.cfg), self.cfg)
            self.assertEqual(len(p.read(self.o)['backlog72']['library']), size)
            self.assertEqual(sum(not row['item']['key'].startswith('capacity72.') for row in p.read(self.o)['items'].values()), 2)

    def test_30_resolution_precedes_capacity(self):
        key = 'dav26.'+'a'*20+'.drift'
        def scan():
            with patch.object(server67, 'status', return_value=dict(checks=[], backups=[], components=[], history=[])), \
                    patch.object(server67, 'endpoints', return_value=[]):
                rows = server67.scan(self.o, self.ctx, self.cfg)
            p.observe(self.o, 'server', rows, self.cfg)
        self.o.notify(key, 'drift', 'critical')
        scan()
        ident = next(iter(p.read(self.o)['backlog72']['server']))
        self.o.notify(key, 'ok', 'recovered')
        scan()
        self.assertFalse(p.read(self.o)['backlog72']['server'])
        p.observe(self.o, 'library', [dict(self.incoming[0], state="resolved")], self.cfg)
        for _ in range(3):
            scan()
            self.assertNotIn(ident, p.read(self.o)['items'])
