"""One real, gap-only Lidarr trial on explicit consent for the current profile.

Consent does not mark a profile as tested. Normal verification in music22
remains the only authority for enabling unattended queue imports.
"""

from pathlib import PurePosixPath

from music_audio import Review, digest

KEY = 'first_trial45'


def _record(db):
    value = db.get(KEY)
    return value if value and value.get('profile') == digest(db.config) else {}


def _requirements(db):
    cfg = db.config
    if not (cfg['enabled'] and cfg['url'] and cfg.get('secret')):
        return 'Lidarr-Zugang einrichten und Musikprüfung aktivieren.'
    if not (cfg['gate_confirmed'] and cfg['sole_owner']):
        return 'Audioprüfung und alleinige Zuständigkeit zuerst bestätigen.'
    if cfg['source']:
        profile = db.get('clients', {}).get(cfg['source'])
        if not profile or profile != cfg.get('source_profile'):
            return 'Aktuelles Downloadprofil erneut bestätigen.'
    elif not (cfg['sab_url'] and cfg.get('sab_secret')):
        return 'SABnzbd-Zugang oder alternatives Downloadprofil einrichten.'
    if (
        db.pending()
        or db.db.execute(
            "SELECT 1 FROM jobs WHERE status IN ('trial','approved','preparing') LIMIT 1"
        ).fetchone()
    ):
        return 'Zuerst den laufenden Import abschließen.'
    return ''


def status(db):
    profile = digest(db.config)
    record = _record(db)
    if db.get('tested') == profile:
        return {
            'profile': profile,
            'state': 'active' if db.get('auto') else 'paused',
            'armed': False,
            'available': False,
            'reason': 'Testimport bestätigt.',
        }
    if record.get('job'):
        job = db.job(record['job']) or {}
        if job.get('status') in ('sending', 'sent', 'uncertain'):
            state, reason = (
                'awaiting',
                'Testimport übermittelt. Lidarr muss Verlauf und neue Trackdateien bestätigen.',
            )
        else:
            state, reason = (
                'blocked',
                'Testimport nicht abschließend bestätigt. Auftrag prüfen und Vormerkung aufheben.',
            )
    elif reason := _requirements(db):
        state = 'blocked'
    elif record:
        state, reason = (
            'armed',
            'Wartet im Medienfenster auf einen eindeutigen Lidarr-Fehlimport mit fehlenden Titeln.',
        )
    else:
        state, reason = (
            'off',
            'Der erste Testimport kann manuell oder für eine eindeutige Lücke automatisch erfolgen.',
        )
    return {
        'profile': profile,
        'state': state,
        'reason': reason,
        'armed': bool(record),
        'available': state == 'off',
    }


def configure(db, payload):
    if (
        set(payload) != {'profile', 'enabled'}
        or type(payload['enabled']) is not bool
        or payload['profile'] != digest(db.config)
    ):
        raise Review('Aktuelles Musikprofil laden und erneut bestätigen')
    with db.db:
        db.db.execute('BEGIN IMMEDIATE')
        _set_enabled(db, payload['enabled'])


def _set_enabled(db, enabled):
    if not enabled:
        # A receipt arriving after cancellation may prove the test, never re-enable automation.
        db.put('auto', False)
        return
    state = status(db)
    if state['armed']:
        return
    if not state['available']:
        raise Review(state['reason'])
    db.put('auto', False)
    db.put(KEY, {'profile': state['profile']})
    db.put('last', 0)
    # Bring existing safe previews back through the ordinary queue. No writes
    # to external services, media probes or approvals in the setup action.
    for (key,) in db.db.execute("SELECT id FROM jobs WHERE status='ready'").fetchall():
        job = db.job(key)
        if gap_only(db, job):
            db.save(job, 'new', 'Vorschau für den automatischen Testimport erneut prüfen')


def gap_only(db, job):
    from music22 import identity, ready

    plan = job.get('plan') or {}
    row = job.get('row') or {}
    actions = plan.get('actions') or []
    return bool(
        job.get('config') == digest(db.config)
        and job.get('status') in ('ready', 'new')
        and ready(db.config, row)
        and job.get('id') == identity(db.config, row)
        and not any(
            job.get(k)
            for k in (
                'work',
                'command',
                'body',
                'defect',
                'block_requested',
                'undo_for',
                'arr25_mapping',
                'manifest40',
                'sent_at',
                'prep_error',
            )
        )
        and (job.get('snapshot') or {}).get('missing')
        and plan.get('issues') == []
        and plan.get('triage') == 'clean'
        and not plan.get('policy_block')
        and not plan.get('rejections24')
        and len(plan.get('history', [])) == 1
        and plan.get('revision')
        and plan.get('mbid')
        and plan.get('group')
        and actions
        and all(
            a.get('old_id', 0) is None
            and not a.get('old')
            and not a.get('old_quality')
            and a['tags'].get('musicbrainz_albumid') == plan['mbid']
            and a['tags'].get('musicbrainz_releasetrackid')
            and a['tags'].get('musicbrainz_trackid')
            for a in actions
        )
        and len({a['track'] for a in actions}) == len(actions)
        and {a['track'] for a in actions}
        == {t['track'] for t in plan['tracks'] if t['status'] == 'ergänzen'}
    )


def candidate(db, job):
    record = _record(db)
    return bool(
        record
        and not record.get('job')
        and not db.get('auto')
        and db.get('tested') != record['profile']
        and not _requirements(db)
        and gap_only(db, job)
    )


def check_queue(row, queue):
    target = PurePosixPath(row['outputPath'])
    for item in queue:
        if item.get('downloadId') == row['downloadId']:
            continue  # refresh() separately requires exactly one match and an unchanged row.
        path = item.get('outputPath')
        if item.get('albumId') == row['albumId'] or (
            path and (target.is_relative_to(path) or PurePosixPath(path).is_relative_to(target))
        ):
            raise Review('Testimport angehalten. Weiterer Auftrag für dieses Album oder diesen Ordner.')


def reserve(db, job, body):
    record = _record(db)
    if (
        not record
        or record.get('job')
        or job['config'] != record['profile']
        or job.get('backups')
        or body.get('importMode') != 'copy'
        or body.get('replaceExistingFiles') is not False
        or any('downloadId' in item or not item.get('disableReleaseSwitching') for item in body['files'])
    ):
        raise Review('Automatischer Testimport nicht mehr freigegeben')
    # Consume the one-shot before sending, including across restart or timeout.
    db.put(KEY, dict(record, job=job['id']))


def may_activate(db, job):
    return not job.get(KEY) or _record(db).get('job') == job['id']


def edition(path, job, item, proof, cfg, ctx):
    """Retain the original recording and credit on a canonical, gap-only work copy."""
    from music22 import require_window, Lidarr
    from music_orphans40 import need
    from music_orphan_apply40 import stream_info
    from music_watch45 import canonical_copy

    require_window(ctx)
    row = job['row']
    album, release, tracks, _ = Lidarr(cfg, ctx).album(row)
    found = [t for t in tracks if t['id'] == item['track']]
    need(len(found) == 1 and album.get('monitored') is True and not album.get('secondaryTypes')
         and job['plan']['release'] == release['id'] and not item.get('old_id')
         and not found[0].get('trackFileId') and found[0].get('hasFile') is False,
         'Keine freie Position für die Editionskorrektur')
    t = found[0]
    target = dict(artist=job['plan']['artist'], album=album['title'], title=t['title'],
                  recording=t['foreignRecordingId'], mbtrack=t['foreignTrackId'],
                  mbrelease=release['foreignReleaseId'], status=release.get('status'),
                  number=t['trackNumber'], disc=t['mediumNumber'], ms=t['duration'])
    ms = round(1000 * proof['samples'] / proof['rate'])
    fixed, edits = canonical_copy(path, job, proof['tags'], ms, target, release.get('title', ''))
    need(stream_info(fixed) == stream_info(proof), 'Tonspur bei Editionskorrektur verändert')
    return fixed, edits


def physical(job, ctx, cfg):
    """A first unattended submission never opens the gate on API status alone."""
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from music_audio import copy_checked, mounted, relative, verify_copy
    from music22 import STAGE, LIBRARY, require_window
    from music_orphans40 import need

    require_window(ctx)
    with TemporaryDirectory(dir=mounted(STAGE)) as scratch:
        evidence = job['evidence']
        need(evidence and {p['track'] for p in evidence} == {a['track'] for a in job['plan']['actions']},
             'Tonbelege unvollständig')
        for proof in evidence:
            require_window(ctx)
            tid = str(proof['track'])
            rel = relative(job['receipt'][tid]['path'], cfg['library'])
            tmp = Path(scratch) / (tid + rel.suffix)
            signature = copy_checked(LIBRARY, rel, tmp)
            need(verify_copy(tmp)['pcm'] == proof['pcm'], 'Tonspur des Testimports abweichend')
            proof['target45'] = signature
            tmp.unlink()
