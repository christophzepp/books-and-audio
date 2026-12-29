"""Non-destructive startup checks and bounded recovery for the music worker."""

import os
import time
from pathlib import Path

import pgmodules31
from music_audio import Review, digest

KEY = 'selfcheck50'
LIMIT = 'stalled50.hours'


def mounts():
    with open('/proc/self/mountinfo', encoding='utf-8') as src:
        result = {}
        for line in src:
            fields = line.split()
            path = fields[4].replace('\\040', ' ').replace('\\134', '\\')
            result[path] = (fields[0], fields[2], fields[3], fields[5].split(',')[0])
        return result


def signatures(db):
    import music22

    if not db.config['enabled']:
        return {}
    table = mounts()
    return {str(path): table.get(str(path)) for path in (music22.DOWNLOADS, music22.LIBRARY, music22.STAGE)}


def examine(db, ctx, now, accept=None):
    """Only application assets, the state database and mount metadata. Never list media here."""
    import music22
    import versions25

    checks = []

    def test(name, fn):
        try:
            ok = bool(fn())
        except Exception:
            ok = False
        checks.append(dict(name=name, ok=ok))

    test('Programmdateien und Oberfläche', lambda: versions25.check()['ok'])

    def database():
        if pgmodules31.active(Path(ctx['root']) / 'music.sqlite'):
            return db.db.execute('SELECT count(*) FROM jobs').fetchone()[0] >= 0
        return db.db.execute('PRAGMA quick_check(1)').fetchone()[0] == 'ok'

    test('Datenbank der Musikaufträge', database)
    test(
        'Privater Zustandsspeicher',
        lambda: not Path(ctx['root']).is_symlink() and os.access(ctx['root'], os.W_OK | os.X_OK),
    )
    mounts_id = ''
    proposed = ''
    changed = []
    if db.config['enabled']:
        try:
            actual = signatures(db)
            mounts_id = digest(actual)
        except (OSError, ValueError, IndexError):
            actual = {}
        for path, label, mode in (
            (music22.DOWNLOADS, 'Downloadquelle', 'ro'),
            (music22.LIBRARY, 'Musikbibliothek', 'ro'),
            (music22.STAGE, 'Arbeitskopien', 'rw'),
        ):
            test(label + ' · ' + mode, lambda: actual[str(path)][-1] == mode)
        if all(r['ok'] for r in checks):
            # Linux allocates a fresh mount ID on container recreation. Bind root,
            # device and mode must match even when a replacement is non-empty.
            identity = {path: digest(sig[1:]) for path, sig in actual.items()}
            previous = db.get('mounts50')
            if previous and previous != identity:
                proposed = digest([previous, identity, db.config])
                changed = sorted(path for path in identity if previous.get(path) != identity[path])
            if accept is not None and (not proposed or proposed != accept):
                raise Review('Einbindungen haben sich geändert. Erneut überprüfen.')
            if previous is None or accept is not None:
                db.put('mounts50', identity)
                proposed = ''
                changed = []
            test('Gerät und Quellordner unverändert', lambda: not proposed)
    if accept is not None and (not db.config['enabled'] or not all(r['ok'] for r in checks)):
        raise Review('Aktive Einbindungen und Programmdateien prüfen.')
    result = dict(
        ok=all(r['ok'] for r in checks),
        at=now,
        checks=checks,
        proposal=proposed,
        changed=changed,
        version=(versions25.ROOT / 'VERSION').read_text().strip(),
        mounts=mounts_id,
        enabled=db.config['enabled'],
    )
    db.put(KEY, result)
    ctx['checked50'] = result
    bad = [item['name'] for item in checks if not item['ok']]
    ctx['notify'](
        'music-selfcheck50',
        'Startprüfung erfolgreich'
        if not bad
        else 'Automatischer Musikimport angehalten. Bitte prüfen · ' + ', '.join(bad),
        'critical' if bad else 'recovered',
    )
    return result


def ensure(db, ctx, now):
    if not ctx.get('production50'):
        return True
    previous = ctx.get('checked50', {})
    changed = previous.get('enabled') != db.config['enabled']
    if not changed and db.config['enabled']:
        try:
            changed = previous.get('mounts') != digest(signatures(db))
        except (OSError, IndexError, ValueError):
            changed = True
    if changed or not previous or (not previous['ok'] and now - previous['at'] >= 300):
        previous = examine(db, ctx, now)
    return previous['ok']


def library(db, ctx):
    """Fail closed on an unexpectedly empty or substituted library. Called inside the window."""
    if not ctx.get('production50') or not db.config['enabled']:
        return
    import music22

    current = ctx.get('checked50') or db.get(KEY, {})
    if not current.get('ok') or current.get('mounts') != digest(signatures(db)):
        raise Review('Einbindungen haben sich geändert. Startprüfung wiederholen.')
    try:
        root = music22.mounted(music22.LIBRARY)
        with os.scandir(root) as items:
            present = any(
                not item.name.startswith('.') and item.name != 'lost+found' and not item.is_symlink()
                for item in items
            )
        # A first ever import into an empty collection is legitimate.
        key = 'knownLibrary50.' + digest([db.config['url'], db.config['library']])
        known = db.get(key, False)
        if present and not known:
            db.put(key, True)
        if not present and (
            known or db.db.execute("SELECT 1 FROM jobs WHERE status='verified' LIMIT 1").fetchone()
        ):
            raise Review('Zuvor belegte Musikbibliothek ist leer. Einbindung prüfen.')
    except (OSError, Review):
        ctx['notify'](
            'music-empty50',
            'Musikbibliothek leer oder nicht verfügbar. Schreibvorgang gesperrt.',
            'critical',
        )
        raise Review('Musikbibliothek und Einbindung vor dem Import prüfen.') from None
    ctx['notify']('music-empty50', 'Musikbibliothek wieder verfügbar.', 'recovered')


def resume(db, job):
    from music_recovery import cleanup_failed

    # Evidence that anything may have been sent takes priority over all retry rules.
    if any(job.get(k) for k in ('sent_at', 'command', 'body', 'receipt')):
        state = 'uncertain' if job.get('body') and job.get('sent_at') else 'held'
        db.save(job, state, 'Übertragung nicht ausgeschlossen. Kein erneuter Versand.')
        return
    if any(job.get(k) for k in ('defect', 'undo_for', 'arr25_mapping', 'manifest40', 'monitor45')):
        db.save(job, 'held', 'Unterbrochener Sonderauftrag. Arbeitskopie bleibt erhalten.')
        return
    eligible = (
        job.get('before50') == 'new'
        and job.get('config') == digest(db.config)
        and not job.get('resumed50')
        and job.get('prep')
        and job.get('work')
        and not any(a.get('old_id') for a in job.get('plan', {}).get('actions', []))
    )
    cleanup_failed(job)
    if eligible and not any(job.get(k) for k in ('prep', 'work', 'prep_error')):
        job['resumed50'] = True
        db.save(job, 'new', 'Ungesendete Vorbereitung einmalig zur vollständigen Neuprüfung vorgemerkt')
    else:
        db.save(job, 'review', 'Unterbrochene Arbeitskopie prüfen')


def stalled(db, ctx, now):
    """Track age by the last transition, not the most recent polling timestamp."""
    if not ctx.get('production50') or now - ctx.get('stalledCheck50', 0) < 300:
        return
    import music_watch45

    threshold = now - db.get(LIMIT, 24) * 3600
    count = db.db.execute(
        """
        SELECT count(*) FROM jobs j LEFT JOIN (
            SELECT id,max(at) AS last_seen FROM journal WHERE at>? GROUP BY id
        ) q ON q.id=j.id WHERE j.status IN ('uncertain','held','review','quarantine','ready',
        'preparing','sent','sending','retry','new','approved','trial') AND q.last_seen IS NULL
        """,
        (threshold,),
    ).fetchone()[0]
    # Monitor records may be reobserved without a timestamp. Preserve the first blocked observation.
    previous = db.get('stalled50.first', {})
    held = {}
    saved_jobs = set()
    profiles = db.get(music_watch45.KEY, {}).get('profiles', [])
    if profiles:
        saved_jobs = {r[0] for r in db.db.execute('SELECT id FROM jobs')}
    for p in profiles:
        if not p.get('enabled'):
            continue
        for key, item in music_watch45._state(db, p).get('items', {}).items():
            if item.get('job') in saved_jobs:
                continue
            if item.get('state') in ('held', 'due', 'pending', 'quiet'):
                name = digest([p['name'], key, item['state']])
                held[name] = previous.get(name, now)
    if held != previous:
        db.put('stalled50.first', held)
    count += sum(first <= threshold for first in held.values())
    if count or db.get('stalled50.count', 0):
        ctx['notify'](
            'music-stalled50',
            f'{count} länger wartende Musikeinträge. Handlungsbedarf prüfen.'
            if count
            else 'Keine überfälligen Musikeinträge mehr.',
            'critical' if count else 'recovered',
        )
        if count != db.get('stalled50.count', 0):
            db.put('stalled50.count', count)
    ctx['stalledCheck50'] = now


def handle(db, ctx, action, payload):
    if action == 'confirm_mounts':
        state = db.get(KEY, {})
        proof = payload.get('proof')
        if not proof or proof != state.get('proposal') or payload.get('confirmed') is not True:
            raise Review('Geänderte Einbindungen einzeln prüfen und bestätigen.')
        return examine(db, ctx, int(time.time()), accept=proof)
    if action == 'resume':
        value = db.get('halt50')
        if (
            not value
            or payload.get('confirmed') is not True
            or payload.get('proof') != digest(value)
            or db.pending()
        ):
            raise Review('Aktuelle Sperre und offene Übertragungen prüfen.')
        db.put('halt50', None)
        db.put('halt50.cursor', last_sequence(db))
        ctx['notify']('music-rate50', 'Musikautomatik nach Prüfung fortgesetzt.', 'recovered')
        return dict(ok=True)
    if action == 'check':
        return examine(db, ctx, int(time.time()))
    if action == 'hours':
        hours = payload.get('hours')
        if type(hours) is int and 1 <= hours <= 720:
            db.put(LIMIT, hours)
            return dict(hours=hours)
    raise Review('Für die Benachrichtigung 1 bis 720 Stunden wählen.')


def record(db, ctx, job, now, hooks=('recovery', 'pipeline')):
    """Only reconstruct local receipts, never retry a remote command here."""
    if not job.get('id'):
        return
    pending = db.get('receipt50', {})
    failed = []
    for name in hooks:
        try:
            if name == 'recovery':
                import recovery50

                recovery50.verified(db, job, now)
            elif name == 'pipeline':
                import music_pipeline46

                music_pipeline46.receipt(db, ctx, job, now)
        except Exception:
            failed.append(name)
    if failed:
        pending[job['id']] = [now, failed]
    elif job['id'] in pending:
        del pending[job['id']]
    else:
        return
    db.put('receipt50', pending)
    ctx['notify'](
        'music-receipt50',
        'Import bestätigt. Lokale Folgebelege stehen aus.'
        if pending
        else 'Ausstehende lokale Folgebelege wurden ergänzt.',
        'critical' if pending else 'recovered',
    )


def replay(db, ctx):
    pending = db.get('receipt50', {})
    if not pending:
        return
    cursor = db.get('receipt50.cursor', '')
    keys = sorted(pending)
    for key in ([k for k in keys if k > cursor] + [k for k in keys if k <= cursor])[:3]:
        job = db.job(key)
        if job and job.get('status') == 'verified':
            at, hooks = pending[key]
            record(db, ctx, job, at, hooks)
        else:
            obsolete = db.get('skippedReceipts50', {})
            obsolete[key] = pending[key]
            db.put('skippedReceipts50', obsolete)
            remaining = db.get('receipt50', {})
            remaining.pop(key, None)
            db.put('receipt50', remaining)
        db.put('receipt50.cursor', key)
    if not db.get('receipt50'):
        ctx['notify']('music-receipt50', 'Nachtragbare Belege wurden bearbeitet.', 'recovered')


def last_sequence(db):
    return int(db.db.execute('SELECT coalesce(max(rowid),0) FROM journal').fetchone()[0])


def breaker(db, ctx, now):
    """Stop the automatic queue after five consecutive failures on distinct jobs."""
    if not ctx.get('production50'):
        return False
    if db.get('halt50'):
        return True
    since = db.get('halt50.cursor')
    if since is None:
        db.put('halt50.cursor', last_sequence(db))
        return False
    failed = set()
    for seq, key, state in db.db.execute(
        """
        SELECT rowid,id,status FROM journal WHERE rowid>? AND at>=? AND
        status IN ('verified','retry','quarantine','uncertain') ORDER BY rowid DESC LIMIT 100
    """,
        (since, now - 3600),
    ):
        if state == 'verified':
            db.put('halt50.cursor', seq)
            return False
        failed.add(key)
        if len(failed) >= 5:
            db.put('halt50', dict(at=now, seq=seq))
            ctx['notify'](
                'music-rate50',
                'Automatik pausiert. Fünf verschiedene Musikaufträge mit Fehlern innerhalb einer Stunde.',
                'critical',
            )
            return True
    return False
