"""Authenticated editor and sole organizer scheduler. GUI and journals live on NVMe."""
import pgmodules31
from collections import Counter, defaultdict
from contextlib import contextmanager, closing
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import time

from admin_store import atomic
from series_imports import ARR, ImportQueue
import series_listenarr as n
import series_organizer as legacy
from series22_rules import DEFAULT, binding, clean, digest, groups, number, render, rule, template

SOURCES = ('listenarr', 'tidarr', *sorted(ARR), 'shelfmark', 'readmeabook', 'local')
DEFAULTS = dict(template=DEFAULT, rules=[], limit=80, quiet=90, cleanup=True, start="", end="",
                sources={name: {'mode': 'active' if name not in ('local', 'tidarr') else 'off',
                                  'prefix': '/audio-dramas/.series-import/' + name,
                                  'intake': 'library'} for name in SOURCES})
INSTANCE = None


def settings(data):
    if not isinstance(data, dict):
        raise ValueError('Einstellungen fehlen.')
    if (type(data.get('limit')) is not int or not 1 <= data['limit'] <= 500
            or type(data.get('quiet')) is not int or not 0 <= data['quiet'] <= 86400
            or type(data.get('cleanup')) is not bool):
        raise ValueError('Pro Lauf 1–500 Titel und 0–86.400 Sekunden Ruhezeit wählen.')
    if not isinstance(data.get('rules'), list) or len(data['rules']) > 500:
        raise ValueError('Höchstens 500 Regeln pro Bibliothek.')
    rules = [rule(item) for item in data['rules']]
    if len({(r['id'], n.identity(r['name'])) for r in rules}) != len(rules):
        raise ValueError('Doppelte Reihenregel.')
    sources = {}
    for name in SOURCES:
        spec = data.get('sources', {}).get(name)
        if (not isinstance(spec, dict) or spec.get('mode') not in ('active', 'review', 'off')
                or spec.get('intake') not in ('library', 'external')):
            raise ValueError('Importquellen prüfen.')
        try:
            prefix = n.exact_path(clean(spec.get('prefix'), required=True))
        except n.Defer as error:
            raise ValueError('Absoluten Containerpfad eintragen.') from error
        if len(prefix.parts) < 3 or (name == 'listenarr' and spec['intake'] != 'library'):
            raise ValueError('Nur freigegebene Hörspielordner verwenden.')
        sources[name] = dict(mode=spec['mode'], intake=spec['intake'], prefix=str(prefix))
    start, end = data.get('start', ''), data.get('end', '')
    if start or end:
        from maintenance22 import clock
        if clock(start) == clock(end):
            raise ValueError('Beginn und Ende müssen sich unterscheiden.')
    return dict(template=template(data.get('template')), limit=data['limit'], rules=rules, start=start, end=end,
                quiet=data['quiet'], cleanup=data['cleanup'], sources=sources)


@contextmanager
def database(ctx):
    path = Path(ctx['root']) / 'series22.sqlite'
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError('Ungültiger Zustandspfad.')
    if not pgmodules31.present(path):
        path.touch(mode=0o600, exist_ok=True)
    with closing(pgmodules31.open_db(path, timeout=10, isolation_level=None)) as db:
        db.execute('CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS episodes(id TEXT PRIMARY KEY, value TEXT NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS history(at INTEGER, action TEXT, entry TEXT)')
        yield db


def get(db, key, fallback=None):
    item = db.execute('SELECT value FROM meta WHERE key=?', (key,)).fetchone()
    return json.loads(item[0]) if item else fallback


def put(db, key, value):
    db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', (key, json.dumps(value, ensure_ascii=False)))


def log(db, action, entry):
    db.execute('INSERT INTO history VALUES (?,?,?)', (int(time.time()), action, entry))


def records(db):
    return {key: json.loads(value) for key, value in db.execute('SELECT id,value FROM episodes')}


def save(db, row):
    row['stamp'] = digest([row.get(k) for k in ('id', 'signature', 'source', 'target', 'package', 'split',
                                               'proof', 'decision', 'state', 'reason', 'first')])
    db.execute('INSERT OR REPLACE INTO episodes VALUES (?,?)',
               (row['id'], json.dumps(row, ensure_ascii=False, separators=(',', ':'))))


def approval_set(rows):
    return digest(sorted((key, row['stamp']) for key, row in rows.items() if row['state'] == 'preview'))


def inventory_ready(db, rows):
    # An external-only deployment has no Listenarr inventory to review.
    # Never mark an absent native catalogue as scanned for a later activation.
    native = (os.environ.get('LISTENARR_ORIGIN') and
              get(db, 'config', DEFAULTS)['sources']['listenarr']['mode'] != 'off')
    if not native and not any(k.isdigit() for k in rows):
        return True
    return get(db, 'baseline', False)


def status(db, payload):
    from series22_library import enabled as library_names
    rows = records(db)
    counts, progress = Counter(), defaultdict(Counter)
    preview, issues, summary = [], [], []
    for row in rows.values():
        state = row['state']
        counts[state] += 1
        progress[row['series'] or 'Ohne Reihe'][state] += 1
        info = {k: row.get(k) for k in ('id', 'title', 'series', 'source', 'target', 'state', 'reason',
                                         'first', 'last', 'stamp', 'decision', 'leftovers', 'fileCount', 'version',
                                         'catalogueOnly')}
        summary.append(info)
        if state == 'preview':
            preview.append(info)
        if state == 'conflict' or row.get('leftovers'):
            issues.append(info)
    from audio66_series import findings
    numbering = [dict(row, proof=digest(row)) for row in findings(rows, get(db, 'config', DEFAULTS))]
    kind = payload.get('view', 'issues')
    without_files = [item for item in summary if item['id'].isdigit() and item['fileCount'] == 0]
    result = {'numbering': numbering, 'issues': issues, 'preview': preview, 'all': summary,
              'withoutFiles': without_files,
              'decisions': [item for item in summary if item['decision']]}.get(kind, [])
    page = payload.get('page', 0)
    if type(page) is not int or page < 0:
        raise ValueError('Seite ungültig.')
    query = clean(payload.get('query', '')).casefold()
    if query:
        result = [r for r in result if query in (r['title'] + ' ' + r['series']).casefold()]
    enabled, interval = legacy.options()
    libraries = (['Listenarr'] if os.environ.get('LISTENARR_ORIGIN') else []) + library_names()
    return dict(libraries=libraries, config=get(db, 'config', DEFAULTS), version=get(db, 'version', 0),
                enabled=enabled, interval=interval, counts=counts, progress=progress,
                numbering=len(numbering), entries=result[page*50:(page+1)*50], total=len(result), withoutFiles=len(without_files),
                approval=approval_set(rows), baseline=inventory_ready(db, rows),
                summary=get(db, 'summary', {}), history=list(db.execute(
                    'SELECT at,action,entry FROM history ORDER BY rowid DESC LIMIT 20')))


def decision(payload, row):
    mode = payload.get('mode')
    if mode not in ('keep', 'assign', 'special', 'unnumbered'):
        raise ValueError('Ausnahme auswählen.')
    result = dict(mode=mode, identity=binding(row['book']), source=row['source'])
    for k in ('season', 'number', 'edition'):
        val = clean(payload.get(k, ''))
        if val:
            result[k] = val
    if mode == 'assign':
        try:
            number(result.get('number'), 3)
        except n.Defer as error:
            raise ValueError(str(error)) from error
    if str(row['book'].get('id', '')).isdigit():
        result['proof70'] = digest(result)
    return result


def handle(action, payload, ctx):
    if not isinstance(payload, dict):
        raise ValueError('Ungültige Eingabe.')
    if action=='numbering69':
        import diagnosis69, problems68
        from audio66_series import findings
        policy=problems68.policy(ctx['ops'])
        if payload.get('confirmed') is not True or policy['library']=='off' or policy['ai'] not in ('review','auto'):
            raise ValueError('Unter Probleme und Reparaturen die Bibliotheksprüfung und KI-Bewertung aktivieren.')
        with database(ctx) as db:
            rows=records(db)
            config=get(db,'config',DEFAULTS)
        hits=[row for row in findings(rows,config) if digest(row)==payload.get('proof')]
        if len(hits)!=1:
            raise ValueError('Hinweis ist mehrdeutig oder veraltet. Bitte die Liste aktualisieren.')
        row=hits[0]
        from media69 import SERIES
        code=row.get('code')
        if code not in SERIES:
            raise ValueError('Unbekannte Katalogprüfung')
        item=dict(key=payload['proof'],task='series.numbering',action='review',reason=row['reason'],
                  proposal=SERIES[code][1],evidence=dict(code=code),
                  metadata=dict(series=row['series'],title=row['title']))
        return diagnosis69.advise(ctx,item,area='library')
    with database(ctx) as db:
        import catalog57
        if action == 'status':
            return dict(status(db, payload), catalog=catalog57.status(ctx, db))
        if action in catalog57.ACTIONS:
            return catalog57.handle(action, payload, ctx, db)
        if action == 'preview':
            cfg = settings(payload.get('config'))
            book = {key: clean(payload.get(key, '')) for key in
                    ('series', 'title', 'seriesNumber', 'season', 'edition', 'format', 'year')}
            try:
                return {'target': str(render(book, cfg))}
            except n.Defer as error:
                raise ValueError(str(error)) from error
        if action != 'suggest':
            db.execute('BEGIN IMMEDIATE')
        version = get(db, 'version', 0)
        cfg = get(db, 'config', DEFAULTS)
        if action == 'configure':
            if payload.get('version') != version:
                raise ValueError('Regeln inzwischen geändert. Bitte neu laden.')
            cfg = settings(payload.get('config'))
            if cfg != get(db, 'config', DEFAULTS):
                entries = records(db)
                if any(r.get('split', {}).get('done') and r['state'] != 'aligned' for r in entries.values()):
                    raise ValueError('Begonnene Aufteilung vor der Regeländerung abschließen.')
                put(db, 'config', cfg)
                put(db, 'version', version + 1)
                # No prior approval may survive an edit to the rule or the source.
                for row in entries.values():
                    if row['state'] in ('approved', 'preview'):
                        row.pop('split', None)
                        row.update(state='pending', auto=False, reason='Neue Regelversion erfordert erneute Vorschau')
                        save(db, row)
                log(db, 'Regeln gespeichert', str(version + 1))
        elif action == 'approve':
            rows = records(db)
            if (not inventory_ready(db, rows) or payload.get('approval') != approval_set(rows)
                    or not any(r['state'] == 'preview' for r in rows.values())):
                raise ValueError('Die Sammelvorschau ist unvollständig oder veraltet.')
            for row in rows.values():
                if row['state'] == 'preview':
                    row.update(state='approved', reason='Zur Wartung freigegeben')
                    save(db, row)
                    log(db, 'Freigegeben', row['id'] + ' → ' + row['target'])
        elif action in ('detail', 'retry', 'decide', 'undo', 'suggest', 'propose', 'splitPreview', 'splitConfirm'):
            key = clean(payload.get('id'), required=True)
            data = db.execute('SELECT value FROM episodes WHERE id=?', (key,)).fetchone()
            row = json.loads(data[0]) if data else None
            if not row or payload.get('stamp') != row.get('stamp'):
                raise ValueError('Eintrag inzwischen geändert. Bitte neu laden.')
            from series22_split import partitions, prepare
            if action == 'detail':
                return {'variants': partitions(row), 'files': row.get('files', []),
                        'canSplit': bool(row.get('package') and row['state']=='conflict' and not key.isdigit()),
                        'split': row.get('split',{}).get('targets'),
                        'version': row['version'], 'proof': row.get('proof'), 'book': row.get('book')}
            if action == 'suggest':
                ai = ctx.get('ai')
                if not ai:
                    raise ValueError('KI ist nicht verfügbar.')
                result = ai('series.chapters' if payload.get('chapters') else 'series.match',
                            {'title': row['title'], 'series': row['series'],
                             'episode': str(row['book'].get('seriesNumber') or ''),
                             'context': row['reason'], 'chapters': [dict(format=g['format'], tracks=len(g['files']))
                                for g in groups(row.get('files', []))[:30]], 'candidates': [
                                 {'id': str(i), 'title': r['name']} for i, r in enumerate(cfg['rules'][:30])]})
                return {'reason': result.get('reason') or 'Keine Empfehlung verfügbar.'}
            if row['state'] == 'moving':
                raise ValueError('Ein Verschiebeauftrag wird bereits geprüft.')
            if action in ('splitPreview','splitConfirm'):
                if row.get('version') != version:
                    raise ValueError('Ziel mit den aktuellen Regeln erneut prüfen.')
                try:
                    split = prepare(row, cfg, payload)
                except n.Defer as error:
                    raise ValueError(str(error)) from error
                token = digest([version,row['stamp'],split])
                if action == 'splitPreview':
                    return dict(targets=split['targets'],leftovers=split['leftovers'],token=token)
                if payload.get('token') != token:
                    raise ValueError('Aufteilung zuerst in der aktuellen Vorschau bestätigen.')
                old = row.get('split', {})
                if old.get('done'):
                    if old['package'] != split['package'] or old['targets'] != split['targets']:
                        raise ValueError('Begonnene Aufteilung nur unverändert fortsetzen.')
                    split['done'] = old['done']
                row.update(state='approved', reason='Aufteilung zur Wartung freigegeben',
                           split=split, target=' · '.join(split['targets']))
                save(db,row)
                log(db,'Aufteilung bestätigt',key)
                put(db,'wake',True)
                db.commit()
                return {'ok':True}
            if row.get('split',{}).get('done'):
                raise ValueError('Begonnene Aufteilung zuerst abschließen.')
            row.pop('split',None)
            if action in ('decide', 'propose'):
                override = decision(payload, row)
                try:
                    target = row['source'] if override['mode'] == 'keep' else str(render(row['book'], cfg, override))
                except n.Defer as error:
                    raise ValueError(str(error)) from error
                if action == 'propose':
                    return {'target': target, 'token': digest([version, override, target, row['stamp']])}
                if payload.get('token') != digest([version, override, target, row['stamp']]):
                    raise ValueError('Bitte zuerst die aktuelle Vorschau der Ausnahme bestätigen.')
                row.update(decision=override, target=target)
            elif action == 'undo':
                row.pop('decision', None)
            row.update(state='pending', reason='Erneute Prüfung vorgemerkt', retry=True)
            save(db, row)
            log(db, {'retry': 'Zielprüfung', 'undo': 'Ausnahme entfernt',
                     'decide': 'Ausnahme gespeichert'}[action], key)
        else:
            raise ValueError('Unbekannte Hörspielaktion.')
        put(db, 'wake', True)
        db.commit()
        return {'ok': True}


def process(ctx, db, archive):
    from series22_worker import reconcile
    from series22_import import dispatch
    result = dict(status='completed', moved=0, skipped=0, conflicts=0, empty_dirs_removed=0)
    cfg = get(db, 'config', DEFAULTS)
    if os.environ.get('LISTENARR_ORIGIN') and cfg['sources']['listenarr']['mode'] != 'off':
        api = n.Client(os.environ['LISTENARR_ORIGIN'])
        api.login()
        try:
            result.update(reconcile(api, db, ctx))
        finally:
            if api.csrf:
                api.call('account/logout', {})
    dispatch(archive, db, ctx, result)
    if ctx.get('root'):
        try:
            from media48 import observe
        except ImportError:
            pass  # standalone worker
        else:
            # A matching catalogue path is no proof of a physical media inventory.
            rows = (json.loads(v) for (v,) in db.execute('SELECT value FROM episodes'))
            observe('drama', ((row, None) for row in rows if not row.get('catalogueOnly')), ctx)
    return result


def window(ctx, cfg):
    if not cfg.get('start'):
        return ctx
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from maintenance22 import clock, DEFAULTS as schedule
    def allowed():
        settings = ctx['ops'].get('schedule', schedule)
        now = datetime.fromtimestamp(ctx['ops'].clock(), ZoneInfo(settings['zone']))
        start, end = clock(cfg['start']), clock(cfg['end'])
        return (now.hour * 60 + now.minute - start) % 1440 < (end - start) % 1440
    return dict(ctx, media_allowed=lambda: allowed() and ctx['media_allowed'](),
                maintenance=lambda: allowed() and ctx['maintenance']())


def tick(ctx):
    """The worker owns the same lock, webhook, queue and pending receipt as beta 21."""
    global INSTANCE
    if INSTANCE is None:
        os.umask(0o022)  # As in the original dedicated worker, media servers must read published directories.
        legacy.STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
        lock = (legacy.STATE / 'organizer.lock').open('a')
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            archive = ImportQueue(legacy.STATE)
            archive.series_ctx = ctx
            http = legacy.serve_imports(archive)
        except Exception:
            lock.close()
            raise
        INSTANCE = (lock, archive, http)
    archive = INSTANCE[1]
    enabled, interval = legacy.options()
    with database(ctx) as db:
        # Catalog protection runs independently of the radio-drama organizer.
        import catalog57
        catalog57.tick(ctx, db)
        old = get(db, 'summary', {})
        now = int(time.time())
        if not enabled:
            if old.get('status') != 'disabled':
                info = dict(status='disabled', enabled=False, checked_at=now)
                atomic(legacy.STATE / 'status.json', info)
                put(db, 'summary', info)
            return
        from listenarr_conflicts import read
        retries = read(legacy.SETTINGS.parent / 'listenarr-retries.json')
        signal = get(db, 'retries', {})
        if signal != retries:
            for key, row in records(db).items():
                if key in retries and retries[key] != signal.get(key) and row['state'] == 'conflict':
                    row.update(state='pending', reason='Erneute Zielprüfung vorgemerkt', retry=True)
                    save(db, row)
            put(db, 'retries', retries)
            put(db, 'wake', True)
        ctx = window(ctx, get(db, 'config', DEFAULTS))
        night = ctx['maintenance']()
        due = (now - old.get('checked_at', 0) >= interval or get(db, 'wake', False)
               or old.get('status') == 'disabled' or night and not old.get('night')
               or old.get('more') and (night or ctx['media_allowed']()))
        if not due:
            return
        put(db, 'wake', False)
        from media_activity import recording, count, spool_series
        with recording() as activity:
            count('series_runs')
            try:
                info = process(ctx, db, archive)
            except Exception as error:
                db.rollback()
                info = dict(status='error', message=type(error).__name__)
            finally:
                spool_series(legacy.STATE, activity)
        if ctx.get('notify'):
            if info['status']=='error':
                # The runtime owns series22.cycle and clears it on a successful scheduler tick.
                # Only a completed catalogue pass proves recovery from an organizer failure.
                ctx['notify']('series22.organizer','Hörspielprüfung fehlgeschlagen · ' + info['message'],'critical')
            elif info['status']=='completed':
                ctx['notify']('series22.organizer','Hörspielprüfung wieder verfügbar','recovered')
        info.update(enabled=True, checked_at=now, night=night)
        atomic(legacy.STATE / 'status.json', info)
        put(db, 'summary', {k:v for k,v in info.items() if k != 'listenarr_conflicts'})
