"""Read the control plane, never media. Mutations go through the ordinary guarded approval path."""

import heapq
import json
import os
import re
import time
from pathlib import Path

from music_audio import Review, digest
import safety50
from operations22 import digest as incident_digest

GROUPS = ('critical', 'decision', 'retry', 'window', 'running', 'fixed')
PAGES = (
    'music22',
    'books',
    'audiobooks',
    'podcasts',
    'series22',
    'maintenance22',
    'ai22',
    'ntfy35',
    'problems68',
    'deliveries',
    'cardcal26',
    'livetv26',
)
SIZE = 40


def label(value):
    text = ' '.join(str(value or '').split())
    text = re.sub(r'(?:\w+://|/|\bsk-)\S+', '[…]', text, flags=re.I)
    text = re.sub(r'(?i)\b(?:bearer|password|token|key|secret|api.key|passwort)\s*[:= ]\s*\S+', '[…]', text)
    return text[:200]


def row(page, group, title, reason, stamp=0, **extra):
    return dict(
        page=page, group=group, title=label(title), reason=label(reason), at=int(stamp or 0), **extra
    )


def music_group(state, window):
    if state in ('verified', 'finished', 'closed', 'gone', 'rolled_back'):
        return 'fixed'
    if state in ('uncertain', 'quarantine', 'failed', 'held'):
        return 'critical'
    if state in ('approved', 'new', 'trial'):
        return 'running' if window else 'window'
    if state in ('sent', 'sending', 'preparing'):
        return 'running'
    if state == 'retry':
        return 'retry'
    return 'decision'


def eligible(db, job):
    import music_auto45

    try:
        return (
            job.get('status') == 'ready'
            and db.get('tested') == digest(db.config)
            and db.config['enabled']
            and db.config['sole_owner']
            and db.config['gate_confirmed']
            and music_auto45.gap_only(db, job)
        )
    except (Review, ValueError, TypeError, KeyError, AttributeError):
        return False


def approval(job):
    return dict(id=job['id'], revision=job['plan']['revision'], proof=digest(job))


def music(db, window, catchup=False, linked=None):
    import music_watch45

    pending = db.pending()
    for key, state, stamp, title, reason, due in db.db.execute("""
        SELECT id,status,updated,json_extract(data,'$.row.title'),json_extract(data,'$.reason'),
               json_extract(data,'$.next') FROM jobs ORDER BY updated DESC,id"""):
        item = row(
            'music22',
            music_group(state, window or catchup),
            title or 'Musikimport',
            reason,
            stamp,
            job=key,
            state=state,
            due=int(due or 0) if state == 'retry' else 0,
        )
        if state == 'ready' and not pending:
            job = db.job(key)
            if eligible(db, job):
                item.update(approval=approval(job), tracks=len(job['plan']['actions']))
        # A diagnosis describes this job, not a second import. Keep its separate
        # explanation and deep link, and use the most urgent outstanding group.
        if linked and key in linked:
            issues = linked.pop(key)
            item['diagnostics72'] = [{k: issue[k] for k in ('case70', 'title', 'reason')} for issue in issues]
            item['group'] = min([item['group'], *(issue['group'] for issue in issues)], key=GROUPS.index)
            item['at'] = max(item['at'], *(issue['at'] for issue in issues))
        yield item
    if db.get('error'):
        yield row('music22', 'critical', 'Lidarr-Warteschlange', db.get('error'), db.get('last'))
    orphaned = db.get('skippedReceipts50', {})
    if orphaned:
        yield row(
            'music22',
            'decision',
            'Nicht nachtragbare Belege',
            str(len(orphaned)) + ' ältere Aufträge ohne aktuellen Zielbeleg. Verlauf prüfen.',
        )
    for profile in db.get(music_watch45.KEY, {}).get('profiles', []):
        if not profile.get('enabled'):
            continue
        snap = music_watch45._state(db, profile)
        if snap.get('error'):
            yield row('music22', 'critical', profile['name'], snap['error'], snap['at'])
        for item in snap['items'].values():
            state = item.get('state')
            if state not in ('held', 'due', 'seen', 'quiet') or item.get('job') and db.job(item['job']):
                continue
            group = (
                'decision'
                if state == 'held'
                else 'retry'
                if state == 'quiet'
                else 'running'
                if window
                else 'window'
            )
            folder = Path(item.get('rel') or '').name
            yield row(
                'music22',
                group,
                folder or profile['name'],
                item.get('reason') or profile['name'],
                item.get('at', snap['at']),
                due=item.get('next', 0),
            )


def sync(covered=()):
    import sync70
    path = Path(os.environ.get('ADMIN_STATE_DIR', '/admin-state')) / 'control' / 'status.json'
    if not path.exists():
        return
    if path.is_symlink() or path.stat().st_size > 8 * 1024 * 1024:
        raise ValueError()
    snapshot = json.loads(path.read_bytes())
    review_keys = sync70.review_keys(path.parent, snapshot)
    if (snapshot.get('admin') or {}).get('reason'):
        yield row('books', 'critical', 'Buchabgleich', snapshot['admin']['reason'])
    if (snapshot.get('podcasts') or {}).get('fatal'):
        yield row('podcasts', 'critical', 'Podcastabgleich', snapshot['podcasts']['fatal'])
    for name in ('books', 'podcasts'):
        data = snapshot if name == 'books' else snapshot.get('podcasts') or {}
        blocked = data.get('blocked') or []
        items = data.get(name if name == 'books' else 'episodes') or []
        seen = set()
        for idx, item in enumerate([*blocked, *items]):
            if not isinstance(item, dict):
                continue
            key = item.get('id') or item.get('abs_id') or (item.get('title'), item.get('type'))
            if name == 'books' and item.get('file_id') is not None:
                key = 'ebook:' + str(item['file_id'])
            if key in seen:
                continue
            state = item.get('status')
            if not (
                (name == 'podcasts' and item.get('can_review'))
                or item.get('initial_review')
                or item.get('item_blocked')
                or item.get('pine_status') == 'blocked'
                or idx < len(blocked)
                or state in ('review', 'pending_review', 'blocked', 'failed', 'error')
            ):
                continue
            seen.add(key)
            ref = review_keys.get(name, {}).get(key)
            if ref and ref in covered:
                continue
            page = (
                'podcasts'
                if name == 'podcasts'
                else 'books'
                if item.get('type') == 'ebook' or item.get('file_id') is not None
                else 'audiobooks'
            )
            yield row(
                page,
                'critical' if state in ('failed', 'error') else 'decision',
                item.get('title') or 'Fortschrittsabgleich',
                item.get('reason')
                or item.get('pine_reason')
                or item.get('pine_status_reason')
                or 'Zuordnung prüfen',
            )


def control(ops):
    if not ops:
        return
    import overview70
    status=overview70.status(ops)
    covered = {item.get('monitor71') for item in status['entries']}
    for case in status['entries']:
        yield row(case['page'],case['group'],case['title'],case['reason'],case['at'],
                  case70=case['id'],reports70=case['category']=='report',
                  **{k:case[k] for k in ('ref71','notices71','dav71','musicJob72') if k in case})
    with ops.transaction(False) as con:
        for key, message, stamp in con.execute('SELECT k,message,stamp FROM incidents WHERE active=1'):
            if key in status['covered'] or incident_digest(['monitor',key]) in covered:
                continue
            page = next(
                (
                    name
                    for prefix, name in (
                        ('music', 'music22'),
                        ('series', 'series22'),
                        ('ai22', 'ai22'),
                        ('maintenance', 'maintenance22'),
                        ('plan40', 'maintenance22'),
                    )
                    if key.startswith(prefix)
                ),
                'ntfy35',
            )
            yield row(page, 'critical', 'Offene Störung', message, stamp)
        for task, state, stamp, reason in con.execute("""
            SELECT task,state,stamp,reason FROM (
                SELECT task,state,stamp,reason,row_number() OVER (PARTITION BY task ORDER BY stamp DESC,id DESC) AS rn
                FROM runs) current_runs WHERE rn=1"""):
            group = dict(
                done='fixed',
                deferred='window',
                running='running',
                sent='running',
                failed='critical',
                unknown='critical',
            ).get(state, 'decision')
            yield row('maintenance22', group, task, reason or state, stamp)
        for peer, action, state, stamp in con.execute("""
            SELECT peer,action,state,updated FROM (
                SELECT peer,action,state,updated,row_number() OVER
                    (PARTITION BY peer,action,fingerprint ORDER BY updated DESC,id DESC) AS rn
                FROM jobs) current_jobs WHERE state IN ('running','queued') OR (rn=1 AND state IN ('unknown','error'))"""):
            if action.startswith(('attention49_', 'safety50_')):
                continue
            group = 'critical' if state == 'unknown' else 'decision' if state == 'error' else 'running'
            yield row(
                peer if peer in PAGES else 'deliveries',
                group,
                action,
                dict(
                    unknown='Ausgang unklar',
                    error='Auftrag abgewiesen',
                    queued='Vorgemerkt',
                    running='Läuft',
                )[state],
                stamp,
            )
    from reports22 import indicator

    for page, path, name, sql in (
        ('ai22', 'ai22.sqlite', 'KI-Vorschläge', "SELECT count(*) FROM proposals WHERE state='pending'"),
        (
            'series22',
            'series22.sqlite',
            'Hörspielzuordnungen',
            "SELECT count(*) FROM episodes WHERE json_extract(value,'$.state') IN ('conflict','preview')",
        ),
    ):
        import pgmodules31

        if not pgmodules31.present(ops.root / path):
            continue
        count = indicator(ops.root / path, sql)
        if count != '0':
            yield row(
                page,
                'decision' if count != '?' else 'critical',
                name,
                count + ' zur Prüfung' if count != '?' else 'Zustand nicht lesbar',
            )


def sources(db, ctx, window, catchup=False):
    import music_pipeline46, library47, recovery50

    projected = set()
    linked = {}
    for source, page in (
        (control(ctx.get('ops')), 'maintenance22'),
        (music(db, window, catchup, linked), 'music22'),
        (sync(projected), 'books'),
    ):
        try:
            for item in source:
                ref = item.pop('ref71',None)
                if ref and item.get('case70'):
                    projected.add(ref)
                job = item.pop('musicJob72', None)
                if job and item.get('case70'):
                    linked.setdefault(job, []).append(item)
                    continue
                yield item
        except Exception:
            yield row(
                page,
                'critical',
                'Übersicht unvollständig',
                'Dieser Bereich konnte nicht vollständig gelesen werden.',
            )
    # Keep a visible diagnosis even if its parent is missing or unreadable.
    for issues in linked.values():
        yield from issues
    try:
        pipe = music_pipeline46.summary(db)
        if pipe['stale'] or pipe['waiting']:
            yield row(
                'music22',
                'decision' if pipe['stale'] else 'retry',
                'Musikanalyse',
                'Profil neu bestätigen' if pipe['stale'] else f"{pipe['waiting']} offene Analysen",
                due=pipe['next'],
            )
        lib = library47.summary(db)
        if lib['errors'] or lib['pending']:
            yield row(
                'music22',
                'critical' if lib['errors'] else 'decision',
                'Bibliothekspflege',
                f"{lib['pending']} offen · {lib['errors']} Fehler",
                lib['updated'],
            )
        recovery = recovery50.summary(db)
        if recovery['paused'] or recovery['critical'] or recovery['held'] or recovery['due']:
            yield row(
                'music22',
                'critical' if recovery['paused'] or recovery['critical'] else 'decision',
                'Papierkorb und Rücknahme',
                recovery['reason']
                or f"{recovery['held']} zurückgestellt · {recovery['due']} Fristen abgelaufen",
            )
    except Exception:
        yield row(
            'music22',
            'critical',
            'Modulstatus unvollständig',
            'Musikanalyse, Pflege oder Papierkorb prüfen.',
        )


def number(d, k, limit):
    value = d.get(k, 0)
    if type(value) is not int or not 0 <= value <= limit:
        raise Review('Ungültiger Seitenbereich')
    return value


def _music_window(db, ctx, window):
    """Report the worker's own admission decision. No file or client probes."""
    if window or not ctx.get('music_queue_allowed'):
        return False, ''
    try:
        import managed40
        if db.get('halt50'):
            return False, 'Die Musikautomatik wurde nach Fehlern angehalten.'
        if db.get('error'):
            return False, 'Lidarr-Warteschlange konnte nicht vollständig abgerufen werden.'
        if ctx['music_queue_allowed']():
            return True, 'Nachholfenster für Musikaufträge und Papierkorb geöffnet.'
        ops = ctx['ops']
        cfg = ops.get('schedule', {})
        if cfg.get('paused'):
            return False, 'Die Wartung ist pausiert.'
        plan = managed40.read(ops.clock(), cfg)
        if plan['ready']:
            names = (('stacks-backup','Stack-Sicherung'), ('snapraid-guard','SnapRAID'),
                     ('storage-maintenance-retry','Speicherwartung'), (managed40.MEDIA,'Nachtlauf'))
            for states, description in ((('failed', 'skipped'), 'Letzten Lauf prüfen'),
                                        (('running', 'started', 'pending'), 'Aktive Wartung')):
                affected = [label for key,label in names if plan['jobs'][key]['status'] in states]
                if affected:
                    return False, description+' · '+', '.join(affected)
            return False, 'Musikaufträge warten auf ein freies Zeitfenster und bestätigte Schutzprüfungen.'
    except (OSError, ValueError, RuntimeError, TimeoutError, KeyError, TypeError):
        pass
    return False, 'Der aktuelle Wartungsstatus ist nicht verfügbar.'


def listing(db, ctx, p):
    group, page, q = p.get('group', ''), p.get('page', ''), p.get('q', '')
    if group not in ('', *GROUPS) or page not in ('', *PAGES) or not isinstance(q, str) or len(q) > 150:
        raise Review('Filter prüfen')
    offset = number(p, 'offset', 1000000)
    counts = dict.fromkeys(GROUPS, 0)
    try:
        window = bool(ctx['media_allowed']())
    except (OSError, ValueError, RuntimeError, TimeoutError):
        window = False

    catchup, note = _music_window(db, ctx, window)

    def selected():
        for i, item in enumerate(sources(db, ctx, window, catchup)):
            if (page and item['page'] != page) or q.strip().casefold() not in (
                item['title'] + ' ' + item['reason'] + ' ' +
                ' '.join(x['title']+' '+x['reason'] for x in item.get('diagnostics72', ()))
            ).casefold():
                continue
            counts[item['group']] += 1
            if not group or item['group'] == group:
                yield (GROUPS.index(item['group']), -item['at'], i, item)

    items = heapq.nsmallest(offset + SIZE, selected())
    return dict(
        items=[r[-1] for r in items[offset:]],
        counts=counts,
        offset=offset,
        total=counts[group] if group else sum(counts.values()),
        window=window,
        music_catchup=catchup,
        music_window_note=note,
        check=db.get(safety50.KEY, {}),
        hours=db.get(safety50.LIMIT, 24),
        pause=digest(db.get('halt50')) if db.get('halt50') else '',
        stalled=db.get('stalled50.count', 0),
        at=int(time.time()),
    )


def history(db, ctx, p):
    offset = number(p, 'offset', 1000000)
    if p.get('job'):
        key = p['job']
        if not isinstance(key, str) or len(key) > 200 or not db.job(key):
            raise Review('Auftrag nicht bekannt')
        rows = db.db.execute(
            'SELECT at,status,reason FROM journal WHERE id=? ORDER BY at DESC,rowid DESC LIMIT ? OFFSET ?',
            (key, SIZE + 1, offset),
        )
        events = [dict(at=t, state=label(s), reason=label(r)) for t, s, r in rows]
    else:
        from overview70 import channel_label
        with ctx['ops'].transaction(False) as con:
            events = [
                dict(at=int(t), state=label(s), reason=label(peer + ' · ' +
                     (channel_label(a) if peer=='Zustellung' else a)))
                for t, s, peer, a in con.execute(
                    """
                SELECT created,state,peer,action FROM (
                    SELECT created,state,peer,action,CAST(seq AS TEXT) AS ident FROM journal
                    UNION ALL SELECT stamp,state,'Wartung',task,id FROM runs
                    UNION ALL SELECT stamp,state,'Zustellung',channel,CAST(seq AS TEXT) FROM deliveries
                ) activity ORDER BY created DESC,peer,ident DESC LIMIT ? OFFSET ?""",
                    (SIZE + 1, offset),
                )
            ]
    return dict(events=events[:SIZE], more=len(events) > SIZE, offset=offset)


def approve(db, ctx, p):
    from music22 import approve_import, Lidarr, blocks

    choices = p.get('choices')
    if (
        p.get('confirmed') is not True
        or not isinstance(choices, list)
        or not 1 <= len(choices) <= 20
        or not all(isinstance(c, dict) and isinstance(c.get('id'), str) for c in choices)
        or len(set(c['id'] for c in choices)) != len(choices)
    ):
        raise Review('1 bis 20 unterschiedliche Vorschauen ausdrücklich bestätigen.')
    if not safety50.ensure(db, ctx, int(time.time())):
        raise Review('Zuerst die Startprüfung klären')
    api = Lidarr(db.config, ctx)
    albums = set()
    for choice in choices:
        job = db.job(choice['id'])
        if not job or not eligible(db, job) or approval(job) != choice or job['row']['albumId'] in albums:
            raise Review('Vorschau verändert oder Album mehrfach ausgewählt. Liste neu laden.')
        albums.add(job['row']['albumId'])
        blocks.check(db, job['row'], api=api)
    # No external writes in a transaction. Either all current previews are queued or none.
    with db.db:
        db.db.execute('BEGIN IMMEDIATE')
        for choice in choices:
            job = db.job(choice['id'])
            if not job or not eligible(db, job) or approval(job) != choice:
                raise Review('Vorschau hat sich geändert. Keine Freigabe erteilt.')
            approve_import(db, job, 'approve', choice)
    return dict(queued=len(choices))


def handle(db, ctx, action, p):
    if action == 'list':
        return listing(db, ctx, p)
    if action == 'history':
        return history(db, ctx, p)
    if action == 'approve':
        return approve(db, ctx, p)
    raise Review('Unbekannte Aktion für Handlungsbedarf')
