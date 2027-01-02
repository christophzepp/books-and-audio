"""Resumable, evidence-bound inventory and Listenarr physical moves."""
from collections import defaultdict
import json
from pathlib import PurePosixPath
import time
from urllib.error import HTTPError

import series_listenarr as n
import series22_library as media_library
from series22 import DEFAULTS, get, log, put, records, save
from series22_rules import binding, check_chapters, digest, existing_layout, lookup, plan, prior_decision, render

FIELDS = ('id', 'series', 'seriesNumber', 'season', 'seasonNumber', 'seriesMemberships',
          'seriesAsin', 'asin', 'title', 'subtitle', 'authors', 'basePath', 'format',
          'edition', 'year', 'releaseYear', 'fileCount')
PATH_CONFLICTS = {'Abweichender benutzerdefinierter Serienpfad', 'Folgenposition ungeklärt',
                  'Sonderfolge manuell bestätigen'}


def relevant(book):
    return (type(book.get('id')) is int and book['id'] > 0 and
            n.ROOT in PurePosixPath(book.get('basePath') or '/').parents)


def metadata(book):
    return {k: book[k] for k in FIELDS if k in book}


def fingerprint(book):
    return digest([metadata(book), book.get('updatedAt'), book.get('lastModified'), book.get('files')])


class Reservations:
    """Reserve projected paths including siblings which have not yet downloaded."""
    def __init__(self, library, config, rows):
        self.direct = defaultdict(set)
        self.nested = defaultdict(set)
        self.series = defaultdict(set)
        self.canonical = defaultdict(set)
        self.existing = {}
        self.bands = defaultdict(set)
        self.peers = {}
        self.pinned = {}
        self.kept_series = defaultdict(set)
        for book in library:
            if relevant(book):
                path = book['basePath']
                self.peers[path] = (None if path in self.peers or rows.get(str(book['id']), {}).get('decision')
                                    else book)
        for book in library:
            if not relevant(book):
                continue
            key = str(book['id'])
            self.add(key, book['basePath'])
            if not book.get('series'):
                continue
            override = prior_decision(rows.get(key, {}))
            try:
                existing = existing_layout(book, config, override, peers=self.peers)
                if existing:
                    source, band = existing
                    folder = n.identity(source.parent.name)
                    self.existing[key] = source
                    if band:
                        self.bands[folder].add((band, n.identity(book['series']), n.primary_series_asin(book)))
                    else:
                        self.canonical[folder].add(n.identity(book['series']))
                        rid = n.primary_series_asin(book)
                        if rid:
                            self.series[folder].add(str(rid))
            except (n.Defer, ValueError):
                pass  # Still reserve the original projected path below.
            try:
                if override and override['mode'] == 'keep':
                    # Keeping one existing subfolder does not reassign the
                    # parent series. Retain the native reservation, too.
                    try:
                        source = plan(book, config, override)
                        if str(source) == book['basePath']:
                            self.pinned[key] = source
                        kept = n.identity(source.relative_to(n.ROOT).parts[0])
                        self.kept_series[kept].add((n.identity(book['series']), n.primary_series_asin(book)))
                    except (n.Defer, ValueError):
                        pass
                    target = render(book, config, None)
                else:
                    target = plan(book, config, override) if override else render(book, config)
                self.add(key, target)
                folder = n.identity(target.relative_to(n.ROOT).parts[0])
                rid = n.primary_series_asin(book)
                r = lookup(book, config.get('rules', []))
                self.canonical[folder].add(n.identity(r.get('name') or book['series']))
                if rid:
                    self.series[folder].add(str(rid))
            except (n.Defer, ValueError):
                continue
        # A series split across provider catalogues may share a folder only
        # inside non-overlapping declared ranges, without other folder claims.
        self.ambiguous = set()
        for folder, claims in self.bands.items():
            ranges = sorted(band for band, _, _ in claims)
            if self.canonical[folder] or any(a[1] >= b[0] for a, b in zip(ranges, ranges[1:])):
                self.ambiguous.add(folder)

    def add(self, key, path):
        p = PurePosixPath(n.identity(path))
        self.direct[p].add(key)
        for parent in p.parents:
            self.nested[parent].add(key)

    def verify(self, key, source, target):
        folder = n.identity(target.relative_to(n.ROOT).parts[0])
        # A confirmed, unchanged episode path is not a request to merge
        # series. All direct and nested path claims still apply, even here.
        stationary = self.pinned.get(key) == source == target
        if source != target and any(name not in self.canonical[folder] or not rid
                                    or str(rid) not in self.series[folder]
                                    for name, rid in self.kept_series.get(folder, ())):
            raise n.TargetCollision('Verschiedene Reihen beanspruchen denselben Serienordner')
        if not stationary and (folder in self.ambiguous or len(self.series[folder]) > 1
                               or len(self.canonical[folder]) > 1):
            raise n.TargetCollision('Verschiedene Reihen beanspruchen denselben Serienordner')
        for path in (source, target):
            p = PurePosixPath(n.identity(path))
            if (self.direct[p] != {key} or self.nested[p] - {key}
                    or any(self.direct[parent] - {key} for parent in p.parents)):
                raise n.TargetCollision('Quelle oder Ziel mehrfach beansprucht')


def accept_existing(row, reservations):
    """Resolve only a naming conflict, with no approval, proof or media operation."""
    source = reservations.existing.get(row['id'])
    if (not source or str(source) != row['source'] or row.get('target') not in ('', None, str(source))
            or row.get('decision') or row.get('postcheck') or row.get('retry') or row.get('split')
            or row.get('proof') or row.get('files') or row.get('leftovers')
            or type(row.get('fileCount')) is not int or row['fileCount'] < 0
            or not (row['state'] == 'pending' and row['reason'] == 'Vorschau ausstehend'
                    or row['state'] == 'conflict' and row['reason'] in PATH_CONFLICTS)):
        return False
    reservations.verify(row['id'], source, source)
    if row['fileCount'] == 0:
        row.update(state='waiting', reason='Wartet auf abgeschlossenen Import')
    else:
        row.update(state='aligned', reason='Vorhandener Reihenpfad im Katalog bestätigt')
    row.update(target=str(source), auto=False, catalogueOnly=True)
    return True


def save_existing(db, row, old):
    """Never overwrite a GUI decision made during the catalogue pass."""
    db.execute('BEGIN IMMEDIATE')
    try:
        current = db.execute('SELECT value FROM episodes WHERE id=?', (row['id'],)).fetchone()
        if (row['version'] != get(db, 'version', 0) or (json.loads(current[0]) if current else {}) != old):
            db.rollback()
            return False
        save(db, row)
        db.commit()
        return True
    except Exception:
        db.rollback()
        raise


def exception(row, message, now):
    if row.get('state') != 'conflict' or row.get('reason') != message:
        row['first'] = now
    row.update(state='conflict', reason=message, last=now)


def inspect(api, row, cfg, reservations, libraries):
    """Produce a complete file/sidecar proof without changing paths."""
    book = api.call('library/' + row['id'])
    if any(book.get(k) != v for k, v in row['book'].items() if k != 'fileCount'):
        raise n.Defer('Katalog seit der Vorschau geändert')
    source = n.exact_path(book.get('basePath'))
    target = plan(book, cfg, row.get('decision'), peers=reservations.peers)
    if str(target) != row['target']:
        raise n.Defer('Ziel seit der Vorschau geändert')
    reservations.verify(row['id'], source, target)
    facts = n.file_facts(book, source)
    if row.get('fileCount') not in (None, len(facts)):
        raise n.Defer('Kapitelzahl im Katalog geändert')
    if target != source:
        n.check_activity(api, book['id'])
        if not row.get('decision') and source != n.native_source(api, book):
            if len(source.parts) != 4 or not n.already_sorted(book, source):
                raise n.Defer('Quellpfad weicht von der nativen Autorenvorlage ab')
    from media_activity import record
    record('series', row['title'], 'series_target')
    tree = n.folder_tree(api, source)
    row['files'] = sorted(name for name, folder in tree.items() if not folder)
    check_chapters(tree, facts)
    if source != target:
        n.check_free_target(api, target)
    row['libraries'] = libraries.compare(source, target, row['files'])
    return facts, tree, digest([row['signature'], str(target), facts, tree, row['libraries']])


def move(api, db, ctx, row, rows, cfg, facts, tree):
    book_id = int(row['id'])
    source, target = n.exact_path(row['source']), n.exact_path(row['target'])
    current = api.call('library')
    Reservations(current, cfg, rows).verify(row['id'], source, target)
    n.check_activity(api, book_id)
    last = api.call('library/' + row['id'])
    if (str(source) != last['basePath'] or binding(last) != binding(row['book'])
            or plan(last, cfg, row.get('decision')) != target or n.file_facts(last, source) != facts):
        raise n.Defer('Dateien oder Katalog seit der Freigabe geändert')
    if not ctx['media_allowed']() or (row['state'] == 'approved' and not ctx['maintenance']()):
        raise n.Defer('Wartungsfenster endete vor dem Umzug')
    # Serialize the last authorization check with UI edits. A move already sent is
    # never retried automatically: its receipt must first be reconciled.
    db.execute('BEGIN IMMEDIATE')
    try:
        actual = db.execute('SELECT value FROM episodes WHERE id=?', (row['id'],)).fetchone()
        if (row['version'] != get(db, 'version', 0) or not actual
                or json.loads(actual[0])['stamp'] != row['stamp']):
            raise n.Defer('Regeln oder Freigabe inzwischen geändert')
        row['state'] = 'moving'
        if row.get('libraries'):
            row['postcheck'] = {'source': str(source), 'target': str(target), 'proof': row['libraries']}
        save(db, row)
        log(db, 'Umzug begonnen', row['id'] + ' → ' + str(target))
        n.save_pending(book_id, source, target, facts, tree)
        db.commit()
    except Exception:
        db.rollback()
        raise
    try:
        result = n.move_result(api, book_id, source, target)
    except (n.Defer, HTTPError):
        n.PENDING.unlink()
        raise
    leftovers = []
    removed = n.verify_move(api, book_id, source, target, facts, tree, result,
                            cleanup=cfg['cleanup'], leftovers=leftovers)
    row.update(state='aligned', source=str(target), reason='Umzug bestätigt', leftovers=leftovers)
    if row.get('postcheck'):
        row.update(state='verifying', reason='Bibliotheksabgleich und Hörstände ausstehend')
    row['book']['basePath'] = str(target)
    save(db, row)
    n.PENDING.unlink()
    log(db, 'Umzug bestätigt', row['id'] + ' → ' + str(target))
    return removed


def reconcile(api, db, ctx):
    now = int(time.time())
    cfg = get(db, 'config', DEFAULTS)
    version = get(db, 'version', 0)
    baseline = get(db, 'baseline', False)
    night = ctx['maintenance']()
    allow = night or ctx['media_allowed']()
    moved = removed = checked = 0
    pending = n.load_pending()
    if pending:
        # A previous move may have required explicit overnight approval.
        # Keep its cleanup preferences and never issue the same move twice.
        if not night:
            return dict(status='waiting', more=False)
        with n.maintenance_guard():
            rest = []
            removed += n.resume_pending(api, pending, cleanup=cfg['cleanup'], leftovers=rest)
            recovered = records(db).get(str(pending['id']))
            if recovered and rest:
                recovered['leftovers'] = rest
                save(db, recovered)
            moved += 1
    library = api.call('library')
    if not isinstance(library, list):
        raise ValueError('Unvollständige Katalogantwort')
    previous = records(db)
    if not baseline:
        from listenarr_conflicts import read
        parked = read(n.PENDING.parent / 'listenarr-conflicts.json')
    else:
        parked = {}
    rows = {}
    candidates = []
    reservations = Reservations(library, cfg, previous)
    for book in library:
        if not relevant(book):
            continue
        key = str(book['id'])
        if key in rows:
            raise ValueError('Doppelte Listenarr-Kennung')
        old = previous.get(key) or {}
        try:
            active_rule = lookup(book, cfg.get('rules', [])) if book.get('series') else {}
        except n.Defer:
            active_rule = cfg['rules']
        signature = digest([fingerprint(book), cfg['template'], active_rule, media_library.enabled()])
        same = old.get('signature') == signature
        row = dict(old, id=key, title=str(book.get('title') or '')[:250],
                   series=str(book.get('series') or '')[:250], source=book['basePath'],
                   fileCount=book.get('fileCount'), version=version, book=metadata(book),
                   signature=signature, first=old.get('first', now), last=now)
        if old.get('decision'):
            row['decision'] = prior_decision(old)
        rows[key] = row
        if row.get('postcheck') and row['source'] == row['postcheck']['target']:
            if old['state'] != 'conflict' or old.get('retry'):
                row.update(state='verifying', reason='Bibliotheksabgleich und Hörstände ausstehend')
            same = True
        elif row.get('postcheck') and old['state'] != 'moving':
            row.pop('postcheck')
        if not same:
            row.pop('catalogueOnly', None)
            row.update(target='', files=[], proof=None, state='pending', reason='Vorschau ausstehend',
                       first=now, auto=bool(baseline and (not old or old['state']=='waiting')
                                            and not old.get('decision') and not old.get('catalogueOnly')))
            if not old and key in parked:
                exception(row, str(parked[key].get('reason') or 'Bestehender Zielkonflikt')[:240], now)
        if row.get('retry'):
            row.update(auto=False)
            row.pop('retry')
        accepted = False
        try:
            if not book.get('series'):
                raise n.Defer('Keine eindeutige Reihe im Hörspielstamm')
            accepted = accept_existing(row, reservations)
            if not accepted:
                target = plan(book, cfg, row.get('decision'), peers=reservations.peers)
                row['target'] = str(target)
                reservations.verify(key, n.exact_path(row['source']), target)
                if book.get('fileCount') == 0:
                    row.update(state='waiting', reason='Wartet auf abgeschlossenen Import')
                elif row.get('state') in ('pending', 'approved', 'verifying'):
                    candidates.append(row)
                elif row.get('state') == 'moving':
                    raise n.Defer('Auftragsbeleg oder Umzug gesondert prüfen')
        except (n.Defer, ValueError) as error:
            exception(row, str(error), now)
        if same and row['state'] == old.get('state') and row['state'] not in ('conflict', 'verifying'):
            row['last'] = old['last']
        if accepted:
            if not save_existing(db, row, old):
                return dict(status='waiting', more=True, moved=moved, checked=checked)
        elif old != row:
            save(db, row)
    for key in previous.keys() - rows.keys():
        if key.isdigit():
            db.execute('DELETE FROM episodes WHERE id=?', (key,))
    checked_config = False
    libraries = None
    more = False
    deadline = time.monotonic() + 16
    for row in candidates:
        initial = not baseline or row['state'] == 'approved' or not row.get('auto')
        if not allow or initial and not night:
            continue
        if row.get('auto') and now - row['first'] < cfg['quiet']:
            more = True
            continue
        if checked >= cfg['limit'] or (checked and time.monotonic() >= deadline):
            more = True
            break
        if get(db, 'version', 0) != version:
            break
        try:
            if not (ctx['maintenance']() if initial else ctx['media_allowed']()):
                break
            with n.maintenance_guard():
                if not checked_config:
                    n.validate_config(api)
                    checked_config = True
                checked += 1
                if libraries is None:
                    libraries = media_library.load()
                if row.get('postcheck'):
                    post = row['postcheck']
                    actual = libraries.compare(n.exact_path(post['target']), n.exact_path(post['source']), row['files'])
                    if actual != post['proof']:
                        raise n.Defer('Hörstände oder Bibliothekszuordnung nach dem Umzug abweichend')
                    row.pop('postcheck')
                    row.update(state='aligned', reason='Umzug und Hörstände bestätigt')
                    save(db, row)
                    log(db, 'Hörstände bestätigt', row['id'])
                    continue
                facts, tree, proof = inspect(api, row, cfg, reservations, libraries)
                row.pop('catalogueOnly', None)
                if row['source'] == row['target']:
                    row.update(state='aligned', reason='Zuordnung geprüft')
                elif row['state'] == 'approved' and proof != row.get('proof'):
                    raise n.Defer('Dateien seit der Freigabe geändert')
                elif (row['state'] == 'approved' or (row.get('auto') and
                      cfg['sources']['listenarr']['mode'] == 'active')):
                    removed += move(api, db, ctx, row, rows, cfg, facts, tree)
                    moved += 1
                else:
                    row.update(state='preview', reason='Vorschau zur Sammelfreigabe')
                row['proof'] = proof
        except (n.Defer, ValueError) as error:
            exception(row, str(error), now)
        except HTTPError as error:
            exception(row, 'Listenarr HTTP ' + str(error.code), now)
        save(db, row)
    if not baseline and night and not any(r['state'] == 'pending' for r in rows.values()):
        put(db, 'baseline', True)
    conflicts = [dict(id=k, title=r['title'], reason=r['reason']) for k,r in rows.items()
                 if r['state'] == 'conflict']
    return dict(moved=moved, empty_dirs_removed=removed, checked=checked, more=more,
                skipped=sum(r['state'] in ('aligned', 'waiting') for r in rows.values()),
                conflicts=len(conflicts), listenarr_conflicts=conflicts)
