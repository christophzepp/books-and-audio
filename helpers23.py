# Review scheduling adapted from Lidarr Cleaner held_items.HeldItems.status.
# Use the existing queue snapshot instead of walking held directories on each tick.
import secrets
import time
from music_audio import digest
from music22 import Review, database, ready
from third_party.imports.held import reason_group, display_reason

CHANGED = 'Die Auswahl ist abgelaufen oder hat sich geändert. Bitte erneut prüfen.'
KEY = 'review23'
DEFAULT = dict(days=3, expire=30, attempts=3, auto=False)
DAY = 86400


def _settings(db):
    return DEFAULT | db.get(KEY + ':' + digest(db.config), {})


def _selectable(db, j):
    from imports24 import guard
    import music_blocks32

    return (
        j.get('config') == digest(db.config)
        and j.get('status') == 'review'
        and not any(
            j.get(k) for k in ('work', 'undo_for', 'block_requested', 'prep_error', 'sent_at', 'defect')
        )
        and bool(ready(db.config, j.get('row', {})))
        and not guard(db.config, j['row'].get('outputPath'))
        and not music_blocks32.matches(music_blocks32.active(db), j['row'])
    )


def _schedule(j, settings, now):
    prev = j.get('pause23', {})
    policy = prev if prev.get('row') == digest(j['row']) else {}
    first = policy.get('first', j['updated'])
    last = max(policy.get('last', 0), j['updated'])
    count = policy.get('count', 0)
    when = last + settings['days'] * DAY
    state = (
        'expired'
        if now >= first + settings['expire'] * DAY or count >= settings['attempts']
        else ('paused' if policy.get('paused') else 'due' if now >= when else 'waiting')
    )
    return dict(first=first, last=last, count=count, when=when, state=state, row=digest(j['row']))


def _state(db, p):
    cfg = _settings(db)
    now = int(time.time())
    import cleanup22

    options = db.get('cleanup.config', cleanup22.DEFAULT)
    observations = db.get('cleanup.observations', {})
    valid = observations.get('scope') == cleanup22._scope(db.config, options)
    alarms = {
        row['id']: row['flags']
        for row in observations.get('items', {}).values()
        if valid and row.get('id') and row.get('flags')
    }
    jobs = []
    offset = p.get('offset', 0)
    if type(offset) != int or not 0 <= offset <= 1000000:
        raise Review('Ungültige Seite')
    for j in db.jobs(
        "status IN ('review','ready','retry','waiting') AND json_extract(data,'$.config')=?",
        (digest(db.config),),
        limit=101,
        offset=offset,
        order="CASE WHEN status='review' THEN 0 ELSE 1 END,updated DESC",
    ):
        row = j.get('row', {})
        reason = display_reason(j.get('reason') or '')
        group, label = reason_group(reason)
        jobs.append(
            dict(
                id=j['id'],
                title=row.get('title') or 'Ohne Titel',
                bytes=row.get('size') if type(row.get('size')) in (int,float) and row['size']>=0 else None,
                status=j['status'],
                checkable=bool(row.get('downloadId') and row.get('status') == 'completed'),
                reason=reason,
                group=group,
                label=label,
                warnings=row.get('warnings', []),
                alerts=alarms.get(j['id'], []),
                correctable=bool(
                    j['status'] == 'review'
                    and j.get('input_files')
                    and (j.get('plan') or {}).get('triage') == 'mapping'
                    and not (j.get('plan') or {}).get('policy_block')
                ),
                timer=_schedule(j, cfg, now) if _selectable(db, j) else None,
                snapshot=digest(j),
            )
        )
    focus = p.get('focus')
    if focus and not any(j['id'] == focus for j in jobs[:100]):
        if not isinstance(focus, str) or len(focus) > 128:
            raise Review(CHANGED)
        row = db.db.execute(
            """SELECT rn FROM (
            SELECT id,row_number() OVER (ORDER BY CASE WHEN status='review' THEN 0 ELSE 1 END,updated DESC,id) AS rn
            FROM jobs WHERE status IN ('review','ready','retry','waiting') AND json_extract(data,'$.config')=?
        ) WHERE id=?""",
            (digest(db.config), focus),
        ).fetchone()
        if row:
            return _state(db, dict(offset=((row[0] - 1) // 100) * 100))
        raise Review(CHANGED)
    return dict(
        jobs=jobs[:100],
        more=len(jobs) > 100,
        offset=offset,
        settings=cfg,
        revision=digest([db.config, cfg]),
        enabled=db.config['enabled'],
        history=db.get(KEY + '.log', [])[:20],
    )


def _change(db, j, op, settings, now):
    info = _schedule(j, settings, now)
    info.update(last=now, paused=op == 'pause')
    if op == 'resume':
        info.update(first=now, count=0)
    if op == 'retry':
        info['count'] += 1
        j.update(attempts=0)
        j.pop('plan', None)
        db.put('last', 0)
    j['pause23'] = info
    db.save(
        j,
        'new' if op == 'retry' else 'review',
        'Erneute Prüfung vorgemerkt' if op == 'retry' else j['reason'],
    )


def _log(db, op, count, now):
    db.put(KEY + '.log', [dict(at=now, op=op, count=count)] + db.get(KEY + '.log', [])[:49])


def recheck_due(db, now):
    cfg = _settings(db)
    if (
        not cfg['auto']
        or not db.config['enabled']
        or not db.get('auto')
        or db.get('tested') != digest(db.config)
        or db.pending()
        or now < db.get(KEY + '.next', 0)
        or next(db.jobs("status IN ('new','trial','approved','preparing','retry')", limit=1), None)
    ):
        return False
    db.put(KEY + '.next', now + db.config['interval'])
    for j in db.jobs(
        "status='review' AND updated<=? AND json_extract(data,'$.config')=?",
        (now - cfg['days'] * DAY, digest(db.config)),
        order='updated',
        limit=-1,
    ):
        if _selectable(db, j) and _schedule(j, cfg, now)['state'] == 'due':
            _change(db, j, 'retry', cfg, now)
            _log(db, 'scheduled', 1, now)
            return True
    return False


def handle(action, p, ctx):
    if action == 'verify':
        import originals23

        return originals23.verify()
    with database(ctx) as db:
        if action == 'state':
            return _state(db, p)
        if action == 'console':
            from console23 import run

            return run(db, ctx, p)
        if action == 'agent':
            from import_agent23 import inspect

            return inspect(db, ctx, p)
        if action == 'legacy':
            return _legacy(db, p)
        cfg = _settings(db)
        revision = digest([db.config, cfg])
        if p.get('revision') != revision:
            raise Review(CHANGED)
        if action=='held':
            from imports24_held import migrate

            return migrate(db,ctx,p,revision)
        if action == 'configure':
            data = p.get('settings')
            if (
                not isinstance(data, dict)
                or data.keys() != DEFAULT.keys()
                or type(data['auto']) != bool
                or any(type(data[k]) != int for k in ('days', 'expire', 'attempts'))
                or not (1 <= data['days'] < data['expire'] <= 365 and 1 <= data['attempts'] <= 10)
            ):
                raise Review('Intervalle zwischen 1 und 365 Tagen und höchstens 10 Versuche wählen.')
            db.put(KEY + ':' + digest(db.config), data)
            return _state(db, p)
        op = p.get('op')
        selection = p.get('selection')
        if (
            action not in ('preview', 'apply')
            or op not in ('pause', 'resume', 'retry')
            or not isinstance(selection, dict)
            or not 1 <= len(selection) <= 100
        ):
            raise Review('Bitte bis zu 100 offene Prüfungen wählen.')
        jobs = []
        for key, signature in selection.items():
            j = db.job(key)
            if not j or digest(j) != signature or not _selectable(db, j):
                raise Review(CHANGED)
            jobs.append(j)
        now = int(time.time())
        token = digest([revision, op, selection])
        if action == 'preview':
            ticket = secrets.token_urlsafe(24)
            db.put(KEY + '.ticket', dict(ticket=ticket, signature=token, until=now + 120))
            return dict(ticket=ticket, titles=[j['row']['title'] for j in jobs], op=op)
        proof = db.get(KEY + '.ticket', {})
        if (
            not proof
            or proof['ticket'] != p.get('ticket')
            or proof['until'] <= now
            or proof['signature'] != token
            or p.get('agree') is not True
        ):
            raise Review(CHANGED)
        # One transaction, including journal and ticket. Store.save normally commits each item.
        with db.db:
            db.db.execute('BEGIN IMMEDIATE')
            db.put(KEY + '.ticket', {})
            for j in jobs:
                _change(db, j, op, cfg, now)
            _log(db, op, len(jobs), now)
        return _state(db, {})


def _legacy(db, p):
    """Port of beets_lidarr_cleanup.sh:62, restricted to groups in a verified local plan."""
    from music_audio import relative
    import imports23_mapper as mapper

    plan = db.get(mapper.PLAN, {})
    if plan.get('scope') != digest(db.config):
        raise Review('Zuerst die Mapper-Vorschau für das aktuelle Musikprofil laden.')

    def paths(key):
        text = p.get(key, '')
        if not isinstance(text, str) or len(text) > 64000:
            raise Review('Bitte eine Textliste pro Feld laden.')
        rows = set(text.lstrip('\ufeff').splitlines()) - {''}
        for folder in rows:
            relative(folder, db.config['library'])
        return rows

    todo, done, failed = (paths(k) for k in ('todo', 'done', 'failed'))
    if not todo:
        raise Review('Die Liste der bisherigen Aufträge fehlt.')
    remaining = sorted(todo - (done | failed))
    available = {row['folder'] for row in plan['rows'] if row['state'] in ('pending', 'outside')}
    first = available.intersection(remaining)
    signature = digest([plan['revision'], p.get('todo'), p.get('done'), p.get('failed')])
    if p.get('confirm') is True:
        if not first or p.get('signature') != signature:
            raise Review(CHANGED)
        plan['rows'].sort(key=lambda row: row['folder'] not in first)
        mapper.save(db, plan)
    return dict(
        total=len(todo),
        remaining=remaining,
        matched=len(first),
        failed=len(failed & todo),
        queued=[f for f in remaining if f in first],
        signature=signature,
    )
