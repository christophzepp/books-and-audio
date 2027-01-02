"""Resumable library care. Scheduling is separate from all explicit write permissions."""

import json
import time

import library47_files as files
import library47_services as services
import media48
import safety50
from music_audio import Retry, Review, digest, relative
from music_lidarr import Lidarr

KEY = 'library47.profile'
STATE = 'library47.state'
DEFAULT = {
    'enabled': False,
    'roots': ['music-library'],
    'interval': 20,
    'batch': 25,
    'seconds': 12,
    'min_cover': 600,
    'lidarr': True,
    'jellyfin': False,
    'subsonic': False,
    'jf_root': '/music',
    'service_hours': 48,
    'edit': False,
}
RANGES = {
    'interval': (1, 720),
    'batch': (1, 50),
    'seconds': (2, 120),
    'min_cover': (200, 3000),
    'service_hours': (1, 720),
}
ACTIVE = ('queued', 'running', 'paused')


def scope(db, opts):
    cfg = db.get('discovery', {})
    return digest([db.config, {s: cfg.get(s) for s in services.SERVICES if opts[s]}, opts])


def profile(db):
    saved = db.get(KEY, {})
    opts = DEFAULT | saved.get('options', {})
    stamp = scope(db, opts)
    return opts, bool(saved and saved.get('scope') != stamp), digest([stamp, saved])


def summary(db):
    opts, stale, _ = profile(db)
    run = db.get(STATE, {})
    return {
        'enabled': opts['enabled'],
        'state': 'stale' if stale else run.get('state', 'idle'),
        'pending': run.get('pending', 0),
        'reviewed': run.get('reviewed', 0),
        'errors': run.get('errors', 0) + int(stale),
        'message': 'Profil erneut bestätigen' if stale else run.get('message', ''),
        'updated': run.get('updated', 0),
    }


def configure(db, p):
    opts = p.get('options')
    if not isinstance(opts, dict) or set(opts) != set(DEFAULT) or p.get('confirm') is not True:
        raise Review('Vollständige Pflegeeinstellungen bestätigen')
    if any(type(v) is not type(DEFAULT[k]) for k, v in opts.items()):
        raise Review('Ungültiger Einstellungswert')
    if any(not low <= opts[k] <= high for k, (low, high) in RANGES.items()):
        raise Review('Zeit- oder Prüfgrenze überschritten')
    roots = opts['roots']
    if (
        not roots
        or len(roots) > len(files.ROOTS)
        or not all(isinstance(s, str) and s in files.ROOTS for s in roots)
        or len(roots) != len(set(roots))
    ):
        raise Review('Medienordner auswählen')
    if (
        opts['lidarr']
        and 'music-library' not in roots
        or any(opts[s] for s in ('jellyfin', 'subsonic', 'edit'))
        and not opts['lidarr']
    ):
        raise Review('Für Musikdienste ist die Lidarr-Bibliothek erforderlich')
    relative(opts['jf_root'], '/')
    if '://' in opts['jf_root'] or len(opts['jf_root']) > 250:
        raise Review('Lokalen Jellyfin-Bibliothekspfad angeben')
    for s in services.SERVICES:
        if opts[s] and not db.get('discovery', {}).get(s, {}).get('secret'):
            raise Review('Zugang unter Musikquellen einrichten')
    db.put(KEY, {'options': opts, 'scope': scope(db, opts)})
    db.put(STATE, {'state': 'queued' if opts['enabled'] else 'idle', 'updated': int(time.time())})


def record_counts(sql, state):
    state['pending'] = sql.execute('SELECT count(*) FROM findings47 WHERE hidden=0').fetchone()[0]
    state['errors'] = sql.execute("""SELECT count(*) FROM findings47
        WHERE code IN ('error','defect','service_error')""").fetchone()[0]
    state['remaining'] = sql.execute('SELECT count(*) FROM work47').fetchone()[0]
    state['reviewed'] = state.get('checked', 0) + state.get('cached', 0)


def status(db, ctx, offset=0):
    opts, stale, revision = profile(db)
    with media48.connection(ctx) as sql:
        files.schema(sql)
        from library47_edit import backups

        counts = dict(sql.execute('SELECT code,count(*) FROM findings47 WHERE hidden=0 GROUP BY code'))
        return {
            'options': opts,
            'revision': revision,
            'stale': stale,
            'run': db.get(STATE, {}),
            'summary': summary(db),
            'counts': counts,
            'backups': backups(sql, offset),
            'offset': offset,
            'music_active': db.config['enabled'],
            'connected': {s: bool(db.get('discovery', {}).get(s, {}).get('secret')) for s in services.SERVICES},
        }


def begin(sql, opts, now):
    sql.execute('DELETE FROM work47')
    sql.execute('DELETE FROM visited47')
    sql.execute("DELETE FROM findings47 WHERE scope GLOB 'run/*'")
    for source in opts['roots']:
        files.enqueue(sql, 0, source, '')
        files.enqueue(sql, 2, source, 'complete')
    if opts['lidarr']:
        files.enqueue(sql, 3, 'lidarr', 'artists')
    return {
        'state': 'running',
        'started': now,
        'updated': now,
        'origins': {},
        'failed': [],
        'cached': 0,
        'checked': 0,
        'skipped': 0,
        'missing': 0,
        'albums': 0,
        'message': 'Ordner prüfen',
        'last_slice': now,
    }


def unit(sql, db, ctx, opts, run, now, job):
    uid, phase, source, task, data = job
    body = json.loads(data)
    if phase == 0:
        files.walk(sql, db.config, source, task, run, opts['min_cover'], ctx)
    elif phase == 1:
        ev = files.read(ctx, db.config, source, task, body['stamp'])
        mid = files.store(sql, source, task, ev, opts['min_cover'])
        prior = body.get('previous')
        if prior and prior['checksum'] != ev['checksum']:
            same = bool(prior['fingerprint'] and prior['fingerprint'] == ev.get('fingerprint'))
            files.issue(sql, 'file/' + str(mid), 'changed_file', ev['metadata'].get('title') or task,
                        mid=mid, path=ev['path'], previous=prior['checksum'], current=ev['checksum'],
                        pcm_equal=same, reason='Dateiinhalt seit der letzten Prüfung geändert')
        run['checked'] += 1
    elif phase == 2:
        if source not in run['failed']:
            root = files.root_of(source)
            st = root.stat()
            if [st.st_dev, st.st_ino] != run['origins'][source]:
                raise Review('Einbindung geändert')
            if source == 'music-library':
                safety50.library(db, ctx)
            if (
                not sql.execute('SELECT 1 FROM visited47 WHERE source=? LIMIT 1', (source,)).fetchone()
                and sql.execute('SELECT 1 FROM media WHERE source=? AND present=1 LIMIT 1', (source,)).fetchone()
            ):
                raise Review('Zuvor belegte Quelle unerwartet leer')
            missing = files.missing(sql, source)
            run['missing'] += missing
            if missing == 256:
                return
    elif 'music-library' not in run['failed']:
        api = Lidarr(db.config, ctx)
        if phase == 3:
            for artist_id in services.artists(api):
                files.enqueue(sql, 4, 'lidarr', artist_id)
        elif phase == 4:
            services.check_artist(sql, api, db, int(task))
        elif phase == 5:
            services.catalog(sql, api, db, ctx, opts, int(task), body['artistId'], now)
            run['albums'] += 1
    sql.execute('DELETE FROM work47 WHERE id=?', (uid,))


def tick(db, ctx, now):
    """Advance only inside a real maintenance window. No scans from dashboard refreshes."""
    if not db.get(KEY):
        return False
    opts, stale, _ = profile(db)
    run = db.get(STATE, {})
    if not opts['enabled'] or stale or not db.config['enabled'] or db.pending():
        return False
    if run.get('state') not in ACTIVE and now < run.get('finished', 0) + opts['interval'] * 3600:
        return False
    if now - run.get('last_slice', 0) < 20 or not ctx['maintenance']() or not ctx['media_allowed']():
        return False
    start = time.monotonic()
    with media48.connection(ctx) as sql:
        files.schema(sql)
        if run.get('state') not in ('running', 'paused'):
            run = begin(sql, opts, now)
            sql.commit()
        run.update(state='running', last_slice=now, updated=now)
        count = 0
        for _ in range(150):
            if count >= opts['batch'] or time.monotonic() - start >= opts['seconds']:
                break
            if not ctx['maintenance']() or not ctx['media_allowed']():
                run.update(state='paused', message='Wartungsfenster geschlossen')
                break
            job = sql.execute('SELECT * FROM work47 ORDER BY phase,id LIMIT 1').fetchone()
            if not job:
                run.update(state='finished', finished=now, message='Prüfung abgeschlossen')
                break
            if ctx.get('progress43'):
                ctx['progress43']()
            uid, phase, source, task, _body = job
            run['message'] = ('Ordner', 'Dateinachweise', 'Inventur', 'Lidarr', 'Künstler', 'Albumprüfung')[phase]
            count += int(phase == 1 or phase >= 3)
            try:
                unit(sql, db, ctx, opts, run, now, job)
            except Retry:
                sql.rollback()
                run.update(state='paused', message='Dienst belegt, erneute Prüfung im Wartungsfenster')
                break
            except Exception as exc:  # noqa: BLE001 - isolate each archive item and redact upstream data
                sql.rollback()
                if phase <= 2 and source not in run['failed']:
                    run['failed'].append(source)
                files.issue(sql, 'run/' + str(uid), 'error', source, task=task, reason=type(exc).__name__)
                sql.execute('DELETE FROM work47 WHERE id=?', (uid,))
            sql.commit()
        record_counts(sql, run)
        if run['errors'] and run.get('finished'):
            run['message'] = 'Mit offenen Prüfungen abgeschlossen'
        db.put(STATE, run)
    return True


def findings(sql, p):
    offset = max(0, int(p.get('offset', 0)))
    code = str(p.get('code', ''))
    rows = []
    for uid, kind, title, data, at in sql.execute(
        """SELECT id,code,title,details,at FROM findings47
      WHERE hidden=? AND (?='' OR code=?) ORDER BY at DESC,id LIMIT 26 OFFSET ?""",
        (int(p.get('hidden') is True), code, code, offset),
    ):
        rows.append({'id': uid, 'code': kind, 'title': title, 'details': json.loads(data), 'at': at})
    return {'offset': offset, 'rows': rows[:25], 'more': len(rows) > 25}


def handle(db, ctx, action, p):
    if action == 'status':
        return status(db, ctx, max(0, int(p.get('offset', 0))))
    if action == 'catalog':
        return media48.catalog(ctx, p)
    if action == 'detail':
        m = media48.detail(ctx, p['mid'], p.get('offset', 0))
        m['receipt'] = digest([m['stamp'], m['mapping']])
        return m
    if action == 'findings':
        with media48.connection(ctx) as sql:
            files.schema(sql)
            return findings(sql, p)
    opts, stale, revision = profile(db)
    if p.get('profile') != revision:
        raise Review('Pflegeprofil wurde geändert. Bitte neu laden.')
    if action == 'save':
        configure(db, p)
        return status(db, ctx)
    if stale or not opts['enabled'] or not db.config['enabled']:
        raise Review('Musikmodul und aktuelles Pflegeprofil aktivieren')
    if action == 'schedule':
        if db.get(STATE, {}).get('state') in ACTIVE:
            raise Review('Prüfung bereits eingeplant')
        db.put(STATE, {'state': 'queued', 'updated': int(time.time())})
        return status(db, ctx)
    import library47_edit as edit

    with media48.connection(ctx) as sql:
        files.schema(sql)
        if action == 'preview':
            return edit.plan(sql, db, ctx, opts, p)[1]
        if p.get('confirm') is not True:
            raise Review('Bestätigung erforderlich')
        if action in ('apply', 'restore', 'reconcile'):
            result = {'apply': edit.apply, 'restore': edit.restore, 'reconcile': edit.reconcile}[action](
                sql, db, ctx, opts, p
            )
            sql.commit()
            run = db.get(STATE, {})
            record_counts(sql, run)
            db.put(STATE, run)
            return result
        if action == 'refresh':
            m = edit.row(sql, p['mid'])
            if digest([m['stamp'], m['mapping']]) != p.get('receipt'):
                raise Review('Nachweis geändert')
            services.refresh(db, ctx, sql, opts, m, p['service'])
            return {'ok': True}
        if action == 'recheck':
            m = media48.unpack(
                sql.execute(media48.SELECT + 'WHERE id=? AND present=1', (int(p['mid']),)).fetchone()
            )
            if not m or m['source'] not in opts['roots'] or (m['checks'].get('result') != 'review'
                    and digest([m['stamp'], m['mapping']]) != p.get('receipt')):
                raise Review('Kein offener Dateinachweis')
            media48._write(sql, m['kind'], m['source'], m['item'], checks=dict(m['checks'], retry=True))
            return {'ok': True}
        if action == 'dismiss':
            sql.execute(
                """UPDATE findings47 SET hidden=? WHERE id=? AND code NOT IN ('error','defect','service_error')""",
                (int(p.get('hidden') is True), p['id']),
            )
            run = db.get(STATE, {})
            record_counts(sql, run)
            db.put(STATE, run)
            return {'ok': True}
    raise Review('Unbekannte Bibliotheksaktion')
