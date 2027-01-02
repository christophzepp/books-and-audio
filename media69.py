"""Read-only, bounded diagnoses from NVMe snapshots. Never opens a referenced media path."""
import json
import math
import os
import sqlite3
import time
from collections import Counter
from contextlib import closing
from itertools import zip_longest
from pathlib import Path

import diagnosis69
import sync70
import pgmodules31
from operations22 import digest

CURSORS = 'media69.cursors'
MAX_JSON = 8 * 1024 * 1024
MUSIC_PAGE = 128
SERIES_PAGE = 256
BOOK_CAUSES = {
    'identity': 'identity_changed', 'identität': 'identity_changed',
    'dauer': 'duration_mismatch', 'duration': 'duration_mismatch',
    'missing': 'missing', 'fehlt': 'missing', 'progress': 'progress', 'fortschritt': 'progress',
    'multiple': 'ambiguous', 'mehrdeutig': 'ambiguous', 'conflict': 'conflict', 'konflikt': 'conflict',
    'unavailable': 'unavailable', 'gesperrt': 'blocked', 'edition': 'edition',
}
SERIES = {
    'series_conflict': ('Nummern widersprechen sich', 'Titelnummer, Ordner und Katalogangaben vergleichen.'),
    'series_duplicate': ('Mehrfach belegte Nummer', 'Fassungen, Staffel und Sammelausgaben vergleichen.'),
    'series_gap': ('Lücke zwischen Katalogfolgen', 'Sonderfolgen und Zählweise der Reihe prüfen.'),
    'series_empty': ('Im Katalog ohne Datei', 'Bestand und Katalogzuordnung prüfen. Ein Katalogeintrag kann beabsichtigt sein.'),
}


def _metadata(row):
    from music_acoustic52 import _text
    fields = {'artist': 'artist', 'title': 'title', 'series': 'series', 'show': 'series'}
    return {target: value for k, target in fields.items()
            if (value := diagnosis69.safe(_text(row.get(k)), 120))}


def _finding(task, code, identity, title, reason, proposal, data, *, resolved=False, cause='', **stats):
    # The opaque key is local. No paths, provider exceptions or account IDs in model input.
    evidence = {'code': code}
    if cause:
        evidence['cause'] = cause
    for key, value in stats.items():
        if type(value) is bool or (type(value) in (int, float) and abs(value) < 10**12 and math.isfinite(value)):
            evidence[key] = value
        elif key == 'state' and value in ('review', 'blocked', 'failed', 'verified', 'manual', 'quarantine',
                                         'check', 'suspect', 'no_pattern', 'uncertain', 'hold', 'pending'):
            evidence[key] = value
    row = dict(task=task, key=digest([code, identity]), title=title, action='review', risk='read',
               cost='lokal', duration='Sekunden', details={}, metadata=_metadata(data), evidence=evidence,
               reason=reason, proposal=proposal)
    if resolved:
        row.update(state='resolved', reason='Erneute Prüfung bestätigt den Abschluss.')
    return row


def _safe_file(path):
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError('Unsicherer Zustandspfad')
    return path.is_file()


def _sync(control):
    import podcast_guard71 as guard
    path = control / 'status.json'
    if not _safe_file(path):
        return
    with path.open('rb') as handle:
        raw = handle.read(MAX_JSON + 1)
    if len(raw) > MAX_JSON:
        raise ValueError('Statusbericht zu groß')
    report = json.loads(raw)
    if report.get('paused'):
        return
    podcast = report.get('podcasts') or {}
    active = {}
    profiles = control / 'connections-public.json'
    if _safe_file(profiles):
        with profiles.open('rb') as handle:
            connections = json.loads(handle.read(MAX_JSON))
        for profile in connections.get('profiles', []):
            if profile.get('active'):
                active.setdefault(profile.get('kind'), []).append(str(profile.get('id')))
    for kind, source, table in [('books', report, 'books'), ('podcasts', podcast, 'episodes')]:
        relevant = ['audiobookshelf', 'jellyfin', 'bookorbit' if kind == 'books' else 'pinepods']
        scope = digest([report.get('bookorbit_scope') if kind == 'books' else None,
                        {key: sorted(active.get(key, ())) for key in relevant}])
        if source.get('paused') or source.get('enabled') is False or source.get('fatal'):
            continue
        if kind == 'books' and (source.get('admin') or {}).get('reason'):
            continue
        seen = set()
        peers = source.get(guard.HEADER) or {}
        if kind == 'podcasts' and peers.get('stale'):
            continue
        rows = guard.projected(source) if kind == 'podcasts' else source.get(table) or []
        for row in rows:
            if not isinstance(row, dict):
                continue
            ident = row.get('id') or row.get('abs_id')
            if not ident or ident in seen:
                continue
            seen.add(ident)
            status = row.get('status')
            if status in ('paused', 'disabled'):
                continue
            target = [scope, ident]
            if kind == 'podcasts':
                blocked = bool(row.get('item_blocked') or row.get('can_review') or sync70.podcast_issue(row)
                               or status in ('blocked', 'error', 'failed', 'review', 'pending_review'))
                if not blocked and (status == 'waiting' or row.get('pine_status') in ('waiting', 'joining')):
                    continue
                cause = next((row[k] for k in ('pine_reason_code', 'pine_status_reason_code')
                              if row.get(k) in sync70.PODCAST_CAUSES), '')
                task, code, name = 'podcasts.match', 'podcast_review', 'Podcast'
                proposal = 'Folgenkennung, Feed, Laufzeit und beteiligte Dienste im Podcastabgleich prüfen.'
            elif row.get('type') in ('ebook', 'audiobook'):
                if row.get('sync_scope'):
                    target.append(row['sync_scope'])
                reason = str(row.get('reason') or '').lower()
                cause = next((label for phrase, label in BOOK_CAUSES.items() if phrase in reason),
                             'initial_review' if row.get('initial_review') else '')
                audio = row['type'] == 'audiobook'
                task = 'audiobooks.match' if audio else 'books.match'
                code, name = ('audiobook_review', 'Hörbuch') if audio else ('ebook_review', 'E-Book')
                blocked = bool(row.get('initial_review') or row.get('item_blocked'))
                proposal = 'Bibliothek, Ausgabe und Zuordnung im Fortschrittsabgleich prüfen.'
            else:
                continue
            if not blocked and status not in ('blocked', 'review', 'failed', 'error', 'pending_review', 'ok', 'synced'):
                continue
            blocked = blocked or status in ('blocked', 'failed', 'error')
            fixed = status in ('ok', 'synced') and not blocked
            if fixed and kind == 'books' and not sync70.confirmed(report, row):
                continue
            participants = (None,)
            if kind == 'podcasts':
                participants = (guard.success(source,row) if fixed else
                                ('pine' if guard.impacts_pine(row) else 'core',))
            for peer in participants:
                if peer:
                    target = sync70.podcast_target(active, peers, ident, peer)
                item = _finding(task, code, target, name + ' · Zuordnung', 'Zuordnung im Fortschrittsabgleich offen.',
                               proposal, row, state='verified' if fixed else 'blocked', resolved=fixed,
                               blocked=blocked, count=len(row.get('participants') or []), cause=cause,
                               status_only=row.get('pine_mode') == 'status_only', duration_seconds=row.get('duration'),
                               retryable=row.get('can_retry_conflict'))
                item['ref71'] = item['key'] if kind == 'books' else digest(['sync71',kind,str(ident)])
                if peer:
                    item['evidence']['source'] = 'pinepods' if peer=='pine' else 'abs_jellyfin'
                    if cause == guard.REASON:
                        item.update(reason='Bestätigung der PinePods-Medienkorrektur steht aus.',
                                    proposal='Folgenkennung prüfen und Abschluss der Metadatenkorrektur bestätigen lassen.')
                yield item


def _delivery(control, now):
    from delivery_monitor import INTERVAL, REASONS
    path = control / 'admin.sqlite'
    if not _safe_file(path):
        return
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=1)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='floppy_cases'").fetchone():
            return
        rows = db.execute("""SELECT DISTINCT f.scope,f.event_id,f.report FROM floppy_cases f
            JOIN floppy_monitor m ON m.scope=f.scope WHERE m.checked_at>0
            AND m.checked_at BETWEEN ? AND ? ORDER BY f.event_id""", (now - 5 * INTERVAL, now))
        for scope, event, raw in rows:
            case = json.loads(raw)
            code = case.get('code')
            if code not in REASONS or case.get('poll_count') != 2:
                continue
            reason, proposal = REASONS[code]
            yield _finding('podcasts.delivery', 'podcast_delivery', [scope, event], 'Podcast · Floppy',
                           reason, proposal, case, count=2, state='pending', cause=code,
                           duration_seconds=case.get('duration'))
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='floppy_verified69'").fetchone():
            for scope, event in db.execute('''SELECT v.scope,v.event_id FROM floppy_verified69 v
                    JOIN floppy_monitor m ON m.scope=v.scope WHERE v.verified_at BETWEEN ? AND ?
                    AND NOT EXISTS(SELECT 1 FROM floppy_cases f WHERE f.scope=v.scope AND f.event_id=v.event_id)''',
                    (now - 30*86400, now)):
                yield _finding('podcasts.delivery', 'podcast_delivery', [scope, event], 'Podcast · Floppy',
                               '', '', {}, resolved=True, state='verified')
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='floppy_superseded72'").fetchone():
            for scope, event in db.execute('''SELECT s.scope,s.event_id FROM floppy_superseded72 s
                    JOIN floppy_monitor m ON m.scope=s.scope
                    JOIN floppy_verified69 v ON v.scope=s.scope AND v.event_id=s.successor
                    WHERE s.verified_at BETWEEN ? AND ? AND v.verified_at=s.verified_at
                    AND NOT EXISTS(SELECT 1 FROM floppy_verified69 own WHERE own.scope=s.scope AND own.event_id=s.event_id)
                    AND NOT EXISTS(SELECT 1 FROM floppy_cases f WHERE f.scope=s.scope AND f.event_id=s.event_id)''',
                    (now - 30*86400, now)):
                item = _finding('podcasts.delivery', 'podcast_delivery', [scope, event], 'Podcast · Floppy',
                                '', '', {}, resolved=True, cause='superseded')
                item['reason'] = 'Ersetzt. Floppy hat den neueren Hörstand desselben Hörvorgangs bestätigt.'
                yield item


def _series(path, progress=None):
    from audio66_series import findings
    from catalog_links57 import LABELS
    if not (_safe_file(path) or pgmodules31.present(path)):
        return
    with closing(pgmodules31.open_db(path, read=True, timeout=1)) as db:
        db.execute("BEGIN" if isinstance(db, sqlite3.Connection) else "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
        row = db.execute("SELECT value FROM meta WHERE key='catalog57.state'").fetchone()
        if row:
            state = json.loads(row[0])
            cfg = state.get('config') or {}
            selected = set(cfg.get('targets', ())) | {cfg.get('leader')}
            selected.update(k for k, v in cfg.get('guards', {}).items() if v.get('enabled'))
            for name, view in state.get('views', {}).items():
                if cfg and name not in selected:
                    continue
                if name not in LABELS or not view.get('checked') or view.get('preview'):
                    continue
                pending = view.get('comparison_pending') or 'warten auf eine verlässliche Quelle' in (view.get('reason') or '')
                if pending and not view.get('issue'):
                    # Do not replace the last conflict or mark it fixed on a partial comparison.
                    continue
                missing = bool(view.get('missing') or view.get('deferred'))
                fixed = bool(view.get('count') and view.get('baseline') is not None
                             and not view.get('issue') and not view.get('blocked') and not missing)
                if fixed or view.get('issue') or view.get('blocked') or missing:
                    issue = view.get('issue') or ''
                    cause = next((code for word, code in [('Wachstum', 'growth'), ('Schreibergebnis', 'uncertain'),
                                  ('Referenzbestand', 'baseline'), ('fehlen', 'missing'), ('Leerer', 'empty'),
                                  ('nicht vollständig', 'unavailable')] if word in issue),
                                 'ambiguous' if view.get('blocked') else 'missing' if missing else '')
                    finding = _finding('books.catalog', 'catalog_attention', [name, view.get('scope')],
                                   'Buchkatalog · ' + LABELS[name],
                                   'Titelübernahme noch nicht bestätigt.' if missing and not issue else 'Katalogprüfung erfordert eine Entscheidung.',
                                   'Referenzbestand, Wachstum und mehrdeutige Zuordnungen prüfen.', {},
                                   count=view.get('count'), baseline=view.get('baseline'), blocked=view.get('blocked'),
                                   missing=view.get('missing'), resolved=fixed, cause=cause)
                    finding.setdefault('state', 'open')
                    finding.update(page71='series22', monitor71=digest(['monitor', 'series22.catalog.' + name]))
                    yield finding
        # Compare whole seasons. A truncated page would introduce fictitious gaps.
        # Exclude package proofs and file lists. A single episode can contain many tracks.
        query = """SELECT id, json_extract(value,'$.series'),json_extract(value,'$.title'),
                  json_extract(value,'$.source'),json_extract(value,'$.fileCount'),json_extract(value,'$.book'),
                  json_extract(value,'$.decision'),json_extract(value,'$.target')
                  FROM episodes WHERE id>? AND json_extract(value,'$.series')<>'' ORDER BY id LIMIT ?"""
        seen = 0

        def episodes():
            nonlocal seen
            last = ''
            while True:
                batch = db.execute(query, (last, SERIES_PAGE)).fetchall()
                for ident, series, title, source, count, book, decision, target in batch:
                    last = ident
                    if not str(ident).isdigit():
                        continue
                    seen += 1
                    yield dict(id=ident, series=series, title=title, source=source,
                               decision=json.loads(decision or 'null'), target=target,
                               fileCount=int(count) if count is not None else None, book=json.loads(book or '{}'))
                if len(batch) < SERIES_PAGE:
                    break
                if progress and (seen == SERIES_PAGE or seen % (16*SERIES_PAGE) == 0):
                    progress(seen)

        from series22 import get
        summary = get(db, 'summary', {})
        config = get(db, 'config', {})
        complete = (get(db, 'baseline', False) is True and summary.get('status') == 'completed'
                    and summary.get('more') is False and not get(db, 'wake', False))
        counts, examples = Counter(), {}
        for item in findings(episodes(), config):
            code = item['code']
            counts[code] += 1
            examples.setdefault(code, item)
        if not seen:
            return
    for code, (reason, proposal) in SERIES.items():
        if counts[code] or complete:
            yield _finding('series.numbering', code, 'series22', 'Hörspiele · ' + str(counts[code]) + ' Hinweise',
                           reason, proposal, examples.get(code, {}), count=counts[code], resolved=not counts[code])


def _quality(path, cursors):
    if not _safe_file(path):
        return
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=1)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        rows = db.execute("""SELECT id,source,item,data FROM media WHERE id>? AND kind='music' AND present=1
                             AND length(data)<=131072 ORDER BY id LIMIT ?""",
                          (cursors.get('quality', 0), MUSIC_PAGE)).fetchall()
        cursors['quality'] = rows[-1][0] if len(rows) == MUSIC_PAGE else 0
    for mid, source, item, raw in rows:
        record = json.loads(raw)
        report = (record.get('checks') or {}).get('audio66') or {}
        state = report.get('state')
        if state not in ('suspect', 'no_pattern') or report.get('windows', 0) < 6:
            continue
        yield _finding('music.quality', 'music_quality', [mid, source, item], 'Musik · Audioqualität',
                       'Wiederkehrende Frequenzgrenze bei hoher nomineller Qualität.',
                       'Quelle und Mastering vergleichen. Der Messwert allein belegt keinen Defekt.',
                       record.get('metadata') or {}, state=state, resolved=state == 'no_pattern',
                       **{k: report.get(k) for k in ('cutoff_hz', 'hits', 'windows', 'crest_db')})


def _music_targets(db, cursors, profile, existing=None):
    # A missing receipt is an issue even if analysis never created a case.
    # Bound both scans separately so receipt history cannot hide open jobs.
    from music22 import target_token70, same_target71, digest as music_digest
    from music_activation53 import index_reader72, index_details73
    unresolved_index = {key for key, case in (existing or {}).items() if case.get('state') != 'resolved'
                        and ((case['item'].get('details') or {}).get('index72')
                             or case['item'].get('evidence', {}).get('cause') == 'index_missing')}
    # Keep unresolved submissions on a separate cursor. Even a very large
    # archive should not delay the review of a timed-out Lidarr command.
    rows = db.execute("""SELECT id,status,json_extract(data,'$.config'),json_extract(data,'$.sent_at'),
        json_extract(data,'$.work'),substr(json_extract(data,'$.row.title'),1,180)
        FROM jobs WHERE id>? AND status IN ('uncertain','held')
        ORDER BY id LIMIT ?""",
        (cursors.get('musicTarget70', ''), MUSIC_PAGE)).fetchall()
    cursors['musicTarget70'] = rows[-1][0] if len(rows) == MUSIC_PAGE else ''
    copies = db.execute("""SELECT id,data FROM jobs WHERE status='verified' AND id>?
             AND (json_extract(data,'$.archive52') IS NOT NULL OR json_extract(data,'$.queue60') IS NOT NULL)
             AND (json_extract(data,'$.purged') IS NULL OR json_extract(data,'$.index_recovered71') IS NOT NULL
                  OR json_extract(data,'$.superseded73') IS NOT NULL)
             ORDER BY id LIMIT ?""", (cursors.get('musicIndex72', ''), MUSIC_PAGE)).fetchall()
    cursors['musicIndex72'] = copies[-1][0] if len(copies) == MUSIC_PAGE else ''
    with index_reader72(profile) as lookup:
        for ident, raw in copies:
            job = json.loads(raw)
            parent = target_token70(ident, job.get('config'), job.get('sent_at'), job.get('work'))
            token = music_digest(['index71', parent])
            # A historical recovery marker is not evidence that the current index still matches.
            key = digest(['music_target', token])
            check_again = key in unresolved_index or (existing is None and job.get('index_recovered71'))
            if job.get('purged') and not check_again:
                continue
            issue, replacement = index_details73(profile, job, lookup, include_purged=True)
            if not issue and not check_again:
                continue
            unresolved_index.add(key)
            text = {'profile_changed':'Ursprüngliches Lidarr-Profil prüfen.',
                    'index_missing':'Medienbeleg fehlt. Auftrag und Zieldatei erneut vergleichen.',
                    'index_unavailable':'Medienindex nicht lesbar. Zustandsspeicher prüfen.',
                    'index_conflict':'Aufnahme oder Zieldatei widerspricht dem Medienindex. Keine Neuzuordnung.',
                    '':'Medienindex und Zielbeleg stimmen wieder überein.'}[issue]
            row = _finding('music.import', 'music_target', token, 'Musik · Medienindex prüfen',
                           text, 'Zuordnung und Zielbeleg vergleichen. Kein neuer Import.',
                           {'title': job.get('row', {}).get('title')}, state='hold' if issue else 'verified',
                           cause=issue, resolved=not issue)
            row['details'].update(job70=ident, index72=True)
            if replacement:
                row['reason'] = 'Durch bestätigte Wiederaufnahme abgelöst · Lidarr #' + str(replacement['command'])
            yield row
    profiles = {}
    for ident, status, cfg, sent, work, title in rows:
        if cfg not in profiles:
            profiles[cfg] = same_target71(profile, cfg)
        matches = profiles[cfg]
        token = target_token70(ident, cfg, sent, work)
        held = status == 'held'
        text = ('Der Zielbeleg fehlt. Nur dieses Album bleibt gesperrt.' if held else
                'Der Zielbeleg fehlt. Weitere Importe warten auf die Prüfung.')
        label, cause = 'Musik · Lidarr-Zielbeleg fehlt', 'receipt_missing'
        proposal = 'Auftrag, Importhistorie und Zieldateien erneut vergleichen. Kein neuer Import.'
        if not matches:
            label, cause = 'Musik · Lidarr-Zielprofil geändert', 'profile_changed'
            text = 'Der alte Import ist keinem bestätigten Zielprofil zugeordnet.'
            proposal = 'Ursprüngliches Profil prüfen und wiederherstellen. Keine Übernahme oder Löschung.'
        row = _finding('music.import', 'music_target', token, label, text, proposal, {'title': title},
                       state='hold' if held else 'uncertain', cause=cause)
        row['details']['job70'] = ident
        yield row
    prefix = 'music70.receipt.'
    receipts = db.execute("""SELECT k,v FROM meta WHERE k>? AND k GLOB 'music70.receipt.*'
        ORDER BY k LIMIT ?""", (cursors.get('musicReceipt70', prefix), MUSIC_PAGE)).fetchall()
    cursors['musicReceipt70'] = receipts[-1][0] if len(receipts) == MUSIC_PAGE else prefix
    for key, raw in receipts:
        if digest(['music_target', key[len(prefix):]]) in unresolved_index:
            continue
        status = json.loads(raw)
        if status not in ('verified', 'closed'):
            continue
        row = _finding('music.import', 'music_target', key[len(prefix):], 'Musik · Lidarr-Zielprüfung',
                       '', '', {}, state='verified' if status == 'verified' else 'failed', resolved=True)
        row['reason'] = ('Lidarr-Import durch Historie und Zieldateien bestätigt.' if status == 'verified' else
                         'Lidarr-Fehlschlag bestätigt. Ziel unverändert, kein erneuter Import.')
        yield row


def _music(path, cursors, *, existing=None):
    if not (_safe_file(path) or pgmodules31.present(path)):
        return
    from music22 import DEFAULT, Store
    from music_pipeline46 import _scope
    with closing(pgmodules31.open_db(path, read=True, timeout=1)) as db:
        class ReadProfile:
            get = Store.get
            job = Store.job
        profile = ReadProfile()
        profile.db = db
        profile.index_root = path.parent
        profile.config = DEFAULT | profile.get('config', {})
        scope = _scope(profile)
        yield from _music_targets(db, cursors, profile, existing)
        rows = db.execute("""SELECT k,v,j.status FROM meta LEFT JOIN jobs j
            ON j.id=substr(k,length('pipeline46.case.')+1)
            WHERE k>? AND k GLOB 'pipeline46.case.*' AND length(v)<=131072 ORDER BY k LIMIT ?""",
            (cursors.get('music', 'pipeline46.case.'), MUSIC_PAGE)).fetchall()
        cursors['music'] = rows[-1][0] if len(rows) == MUSIC_PAGE else 'pipeline46.case.'
    for key, raw, status in rows:
        row = json.loads(raw)
        if row.get('scope') != scope:
            continue
        state = row.get('state')
        fixed = status == 'verified' or (status in (None, 'finished') and state == 'verified')
        if not fixed and (status and status not in ('review', 'quarantine')
                          or state not in ('check', 'manual', 'hold')):
            continue
        causes = {'Position bereits belegt': 'occupied', 'Ausgabe oder Position unklar': 'edition',
                  'Qualitätsprofil': 'quality', 'Tags oder Laufzeit': 'duration_or_tags',
                  'Audioprüfung': 'audio', 'Freigabe oder Schutzregel': 'policy',
                  'Eingang oder Dienst nicht bereit': 'unavailable'}
        proof = row.get('recognition') or {}
        examples = proof.get('examples') or []
        finding = _finding('music.import', 'music_import', [key, row.get('scope')], 'Musik · Importprüfung',
                       'Die Zuordnung zur Ausgabe ist noch offen.',
                       'Originalangaben, Fingerabdrücke und freie Positionen in Lidarr vergleichen.',
                       row, state='verified' if fixed else state, resolved=fixed, count=row.get('tracks'),
                       cause=causes.get(row.get('issue'), 'unmapped'), failures=row.get('failures'),
                       recognized=proof.get('identified'), matches=sum(x.get('matches', 0) for x in examples),
                       aliases=sum(bool(x.get('corrected')) for x in examples),
                       fingerprint=any(x.get('sound') in ('indexed', 'cached') for x in examples))
        if status:
            finding['details']['job70'] = key.removeprefix('pipeline46.case.')
        yield finding


def scan(db, ctx, opts):
    """Cover tasks fairly. Only a positive observation may close the same case."""
    root = Path(ctx.get('root') or db.root)
    if root.is_symlink():
        raise ValueError('Unsicherer Zustandspfad')
    control = Path(os.environ.get('ADMIN_STATE_DIR', '/admin-state')) / 'control'
    previous = db.get(CURSORS, {})
    cursors = previous.copy()
    ledger = db.get('problems68.ledger', {})
    pending = ledger.get('backlog72', {}).get('library', {})
    existing = {r['item']['key']: r for r in ledger.get('items', {}).values()
                if r.get('area') == 'library' and r.get('item')}
    limit = min(26, max(1, opts.get('limit', 12)))
    groups = {}
    for source in (_sync(control), _delivery(control, int(db.clock() if hasattr(db, 'clock') else time.time())),
                   _series(root / 'series22.sqlite', ctx.get('series_progress72')), _music(root / 'music.sqlite', cursors, existing=existing),
                   _quality(root / 'media48' / 'media.sqlite', cursors)):
        for row in source:
            prev = existing.get(row['key']) or {}
            finished = row.get('state') == 'resolved'
            buffered = pending.get(digest(['library',row['key']])) if pending and not prev else None
            if finished and ((not prev and buffered is None) or prev.get('state') == 'resolved'):
                continue
            # A queued observation is already known. Prefer new cases and
            # recheck promoted placeholders before revisiting old findings.
            promoted = prev.get('item',{}).get('evidence',{}).get('code') == 'waiting72'
            rank = 0 if finished else 1 if promoted else 2 if not prev and buffered is None else 3
            groups.setdefault(row['task'], []).append((rank, prev.get('seen', buffered or 0), row))
    # Rotate first task too, so a configured limit of one cannot starve the other seven.
    tasks = sorted(groups)
    if tasks:
        offset = cursors.get('first', 0) % len(tasks)
        tasks = tasks[offset:] + tasks[:offset]
        cursors['first'] = offset + 1 if len(tasks) > limit else 0
    queues = [sorted(groups[task], key=lambda x: (x[:2], x[2]['key'])) for task in tasks]
    page = [entry[2] for batch in zip_longest(*queues) for entry in batch if entry][:limit]
    if cursors != previous:
        db.put(CURSORS, cursors)
    return page
