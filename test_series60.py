"""Existing Listenarr layouts are evidence for staying in place only."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import series22 as s
import series22_rules as rules
import series22_worker as worker
from test_series_listenarr import NativeAPI


def existing(series='Serie', position='7', label='007', title='Titel', folder=None, display=None,
             key=7, rid='S', count=1):
    folder = folder or series
    return dict(id=key, basePath=f'/audio-dramas/{folder}/{folder} - {label} - {display or title}',
                series=series, seriesNumber=position, title=title, fileCount=count, asin='A' + str(key),
                seriesMemberships=[dict(isPrimary=True, seriesName=series, seriesNumber=position, seriesAsin=rid)])


class ExistingLayout(unittest.TestCase):
    def assert_matches(self, book):
        self.assertEqual(str(rules.plan(book, {})), book['basePath'])

    def assert_deferred(self, book, cfg=None):
        with self.assertRaises((s.n.Defer, ValueError)):
            rules.plan(book, cfg or {})

    def test_exact_numeric_membership_and_confirmed_labels(self):
        for book in (existing(), existing(position='7,50', label='007.5'),
                     existing(position='7-9', label='007–009'),
                     existing(title='07: Der Test!', display='Der Test!'),
                     existing(title='Serie, Folge 7: Der Test!', display='Der Test!'),
                     existing(title='Marke, Serie, Folge 7: Der Test!', display='Der Test!'),
                     existing(series='Die drei ???', folder='Die drei Fragezeichen',
                              title='Die drei ??? und der Test', display='der Test'),
                     existing(series='Serie 1-50', folder='Serie'),
                     existing(position='Extra 7', folder='Serie – Extra',
                              title='Serie, Extra, Folge 7: Titel', display='Titel'),
                     existing(display='Titel (Ausgabe 7)')):
            with self.subTest(book=book):
                self.assert_matches(book)
        basic = existing()
        basic.pop('seriesMemberships')
        self.assert_matches(basic)
        primary_only = existing()
        primary_only.pop('seriesNumber')
        self.assert_matches(primary_only)
        self.assert_deferred(dict(primary_only, seriesMemberships=[]))

    def test_uncertain_or_conflicting_metadata_and_unknown_titles(self):
        for book in (existing(label='008'), existing(folder='Anders'), existing(display='Anders'),
                     existing(display='Titel (Zweitausgabe)'), existing(display='Titel (Ausgabe 8)'),
                     existing(title='Serie, Folge 8: Titel', display='Titel'),
                     existing(series='Serie 8-50', folder='Serie'),
                     existing(position='Text 7'), existing(position=None), existing(position='7-4'),
                     dict(existing(), seasonNumber=2), dict(existing(), edition='Andere'),
                     dict(existing(), seriesAsin='T'), dict(existing(), basePath='/fremd/Serie/Serie - 007 - Titel'),
                     dict(existing(), basePath='/audio-dramas/Serie/../Serie - 007 - Titel'),
                     dict(existing(), seriesMemberships=existing(position='8')['seriesMemberships']),
                     dict(existing(), seriesMemberships=existing(series='Andere')['seriesMemberships']),
                     dict(existing(), seriesMemberships=existing()['seriesMemberships'] * 2)):
            with self.subTest(book=book):
                self.assert_deferred(book)
        self.assert_deferred(existing(), {'rules': [rules.rule(dict(name='Serie', folder='Eigener Pfad'))]})
        self.assert_deferred(existing(), {'template': '{Reihe}/{Nr:04} {Titel}'})

    def test_missing_position_and_special_need_independent_support(self):
        unnumbered = existing(position=None, label='Ohne Folgennummer')
        self.assert_matches(unnumbered)
        for book in (dict(unnumbered, seriesMemberships=[]), dict(unnumbered, asin=None),
                     existing(position=None, label='Sonderfolge'), existing(position='?', label='Sonderfolge'),
                     existing(position='Adventskalender', label='2022'), existing(position='1', label='Sonderfolge'),
                     existing(position=None, label='Ohne Folgennummer', title='Folge 8: Titel')):
            self.assert_deferred(book)
        with patch.object(s.n, 'SPECIAL_ASINS', {'A7'}):
            self.assert_matches(existing(position=None, label='Sonderfolge'))
            self.assert_deferred(unnumbered)
        self.assert_matches(existing(position='Adventskalender', label='Sonderfolge'))
        self.assert_matches(existing(position='XMAS 2', label='Sonderfolge', display='XMAS 002 - Titel'))
        self.assert_deferred(existing(position='XMAS 2', label='Sonderfolge', display='XMAS 003 - Titel'))
        with self.assertRaises(s.n.Defer):
            rules.render(unnumbered, {})

    def test_manual_override_still_governs(self):
        book = existing()
        override = dict(mode='assign', number='4', identity=rules.binding(book), source=book['basePath'])
        self.assertEqual(rules.plan(book, {}, override).name, 'Folge 004 - Titel')
        override['mode'] = 'keep'
        self.assertEqual(str(rules.plan(book, {}, override)), book['basePath'])
        with self.assertRaises(s.n.Defer):
            rules.plan(dict(book, asin='B'), {}, override)

    def test_collection_requires_box_number_and_explicit_range(self):
        book = existing(position=None, label='007–009', title='Serie 3er Detektivbox 3. Folgen 7-9',
                        display='3. Detektivbox (Eigene Zusammenstellung)')
        self.assert_matches(book)
        self.assert_deferred(dict(book, title='Serie 3er Detektivbox 4. Folgen 7-9'))
        self.assert_deferred(dict(book, title='Serie 3er Detektivbox 3. Folgen 8-10'))
        self.assert_deferred(dict(book, seriesNumber='9-11'))
        self.assert_deferred(dict(book, asin=None))
        self.assert_matches(existing(position='Minifälle', label='010', title='Test (Mini-Fall 10)'))
        self.assert_deferred(existing(position='Minifälle', label='009', title='Test (Mini-Fall 10)'))
        self.assert_matches(existing(position='Die komplette Staffel 1', label='Ohne Folgennummer',
                                     title='Serie - Die komplette Staffel 1', display='Die komplette Staffel 1'))
        self.assert_deferred(existing(position='Die komplette Staffel 2', label='Ohne Folgennummer',
                                      title='Serie - Die komplette Staffel 1', display='Die komplette Staffel 1'))

    def test_second_edition_depends_on_first_and_must_be_distinct(self):
        first = existing()
        second = existing(key=8, display='Titel (Zweitausgabe)')
        for variant in (first, dict(first, asin=second['asin']), dict(first, seriesNumber='8'),
                        dict(first, title='Unbekannt')):
            peers = {first['basePath']: variant}
            result = rules.existing_layout(second, {}, peers=peers)
            self.assertEqual(bool(result), variant == first)
        self.assert_matches(existing(folder='Serie (Neuausgabe)'))
        self.assert_deferred(existing(folder='Serie (Andere Ausgabe)'))
        self.assert_matches(existing(title='Hallo / Hello', display='Hallo - Hello (Deutsch-Englisch)'))
        self.assert_deferred(existing(title='Hallo', display='Hallo (Deutsch-Englisch)'))


class ExistingWorkflow(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(s.n, 'PENDING', root / 'move.json'))
        self.enterContext(patch.object(s.n, 'MAINTENANCE_LOCKS', ()))
        self.ctx = dict(root=root, maintenance=lambda: False, media_allowed=lambda: False)
        self.db = self.enterContext(s.database(self.ctx))
        self.api = NativeAPI()
        self.api.path = existing()['basePath']

    def reconcile(self):
        return worker.reconcile(self.api, self.db, self.ctx)

    def test_recognises_unchanged_conflicts_no_media_or_approval(self):
        self.api.extra = [existing(key=8, position='8', label='008', count=0),
                          existing(key=9, position='9', label='019', count=0)]
        with patch.object(worker, 'existing_layout', return_value=None), \
                patch.object(rules, 'existing_layout', return_value=None):
            self.assertEqual(self.reconcile()['conflicts'], 3)
        before = s.records(self.db)
        self.api.calls.clear()
        result = self.reconcile()
        self.assertEqual((result['moved'], result['checked'], result['conflicts']), (0, 0, 1))
        self.assertEqual(self.api.calls, [('library', None, None)])
        after = s.records(self.db)
        self.assertEqual(s.approval_set(before), s.approval_set(after))
        row = after['7']
        self.assertEqual(row['source'], row['target'])
        self.assertEqual(row['signature'], before['7']['signature'])
        self.assertNotEqual(row['stamp'], before['7']['stamp'])
        self.assertTrue(row['catalogueOnly'])
        self.assertFalse(row.get('proof') or row.get('decision') or row.get('auto'))
        status = s.status(self.db, dict(view='withoutFiles'))
        self.assertEqual(status['counts'], dict(aligned=1, waiting=1, conflict=1))
        self.assertEqual(status['withoutFiles'], 2)
        self.assertEqual({r['id'] for r in status['entries']}, {'8', '9'})
        self.reconcile()
        self.assertEqual(row, s.records(self.db)['7'])
        self.api.extra[0]['fileCount'] = 1
        self.assertEqual(self.reconcile()['moved'], 0)
        self.assertEqual(s.records(self.db)['8']['state'], 'aligned')

    def test_no_catalogue_only_media_confirmation_and_explicit_recheck(self):
        self.reconcile()
        rows = []
        with patch.dict(s.os.environ, LISTENARR_ORIGIN=''), patch('series22_import.dispatch'), \
                patch('media48.observe', side_effect=lambda _, entries, ctx: rows.extend(entries)):
            s.process(self.ctx, self.db, None)
        self.assertEqual(rows, [])
        row = s.records(self.db)['7']
        s.handle('retry', dict(id='7', stamp=row['stamp']), self.ctx)
        self.assertEqual(self.reconcile()['checked'], 0)
        self.ctx.update(maintenance=lambda: True, media_allowed=lambda: True)
        result = self.reconcile()
        self.assertEqual((result['checked'], result['moved']), (1, 0))
        row = s.records(self.db)['7']
        self.assertTrue(row['proof'])
        self.assertFalse(row.get('catalogueOnly'))

    def test_no_auto_resolution_of_other_issues_and_approvals(self):
        book = existing()
        reservations = worker.Reservations([book], s.DEFAULTS, {})
        item = dict(id='7', source=book['basePath'], target='', state='conflict', fileCount=1,
                    reason='Abweichender benutzerdefinierter Serienpfad')
        for change in (dict(reason='Kapitel fehlen'), dict(decision={'mode': 'keep'}),
                       dict(state='approved'), dict(state='preview'), dict(state='moving'), dict(retry=True),
                       dict(postcheck={'proof': 'xyz'}), dict(leftovers=['datei.nfo']), dict(proof='abc'),
                       dict(target='/audio-dramas/Serie/anderes Ziel'), dict(fileCount=None)):
            row = dict(item, **change)
            before = deepcopy(row)
            self.assertFalse(worker.accept_existing(row, reservations))
            self.assertEqual(row, before)

    def test_duplicate_and_nested_sources_and_competing_series_are_blocked(self):
        for other in (existing(key=8, count=0),
                      dict(existing(key=8), basePath=self.api.path + '/Kapitel'),
                      existing(key=8, position='8', label='008', rid='T')):
            self.api.row = existing
            self.api.extra = [other]
            self.assertGreater(self.reconcile()['conflicts'], 0)
            self.assertEqual(s.records(self.db)['7']['state'], 'conflict')
        self.assertFalse(any(c[0] != 'library' for c in self.api.calls))

    def test_numbered_catalogues_require_disjoint_ranges(self):
        self.api.row = lambda: existing(series='Serie 1-50', folder='Serie')
        self.api.extra = [existing(key=8, position='51', label='051', series='Serie 51-', folder='Serie', rid='T')]
        self.assertEqual(self.reconcile()['conflicts'], 0)
        self.api.extra = [existing(key=8, position='51', label='051', series='Serie 50-', folder='Serie', rid='T')]
        self.assertEqual(self.reconcile()['conflicts'], 2)

    def test_concurrent_gui_change_wins(self):
        self.reconcile()
        stale = s.records(self.db)['7']
        s.handle('retry', dict(id='7', stamp=stale['stamp']), self.ctx)
        self.assertFalse(worker.save_existing(self.db, stale, stale))
        self.assertTrue(s.records(self.db)['7']['retry'])

    def test_waiting_entry_cannot_grant_a_later_move(self):
        s.put(self.db, 'baseline', True)
        self.api.catalog_file_count = 0
        self.reconcile()
        self.api.path = self.api.old
        self.api.catalog_file_count = 1
        self.ctx.update(maintenance=lambda: True, media_allowed=lambda: True)
        self.assertEqual(self.reconcile()['moved'], 0)
        row = s.records(self.db)['7']
        self.assertEqual(row['state'], 'preview')
        self.assertFalse(row['auto'])


class PinnedPaths(unittest.TestCase):
    def test_explicit_keep_is_bound_to_one_exact_path_only(self):
        first = existing()
        other = existing(key=8, rid='S2', label='008', position='8')
        path = Path(first['basePath'])
        keep = dict(mode='keep', source=str(path), identity=rules.binding(first))
        rows = {'7': dict(decision=keep)}
        reservations = worker.Reservations([first,other],s.DEFAULTS,rows)
        reservations.verify('7',path,path)
        with self.assertRaises(s.n.TargetCollision):
            reservations.verify('7',path,path.with_name("Neu"))
        with self.assertRaises(s.n.TargetCollision):
            reservations.verify('8',Path(other['basePath']),Path(other['basePath']))
        for collision in [path,path/'Kapitel',path.parent]:
            sibling = dict(other,basePath=str(collision))
            with self.assertRaises(s.n.TargetCollision):
                worker.Reservations([first,sibling],s.DEFAULTS,rows).verify('7',path,path)
        with self.assertRaises(s.n.Defer):
            rules.plan(dict(first,asin='new'),s.DEFAULTS,keep)

    def test_pinned_offshoot_does_not_relabel_stationary_siblings(self):
        main = existing()
        variant = existing(series='Separate edition', key=8, rid='S2', label='008', position='8', folder='Serie')
        rows = {'8': dict(decision=dict(mode='keep', source=variant['basePath'], identity=rules.binding(variant)))}
        r = worker.Reservations([main,variant],s.DEFAULTS,rows)
        for book in (main,variant):
            path = Path(book['basePath'])
            r.verify(str(book['id']),path,path)
        with self.assertRaises(s.n.TargetCollision):
            r.verify('7',Path(main['basePath']),Path(main['basePath']).with_name('New'))
