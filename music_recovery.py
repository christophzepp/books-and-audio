"""Reversible same-edition upgrades. Never replace a changed destination."""

from pathlib import Path, PurePosixPath
import secrets
import json
import time
from music_audio import Review, copy_checked, digest, mounted, relative, sha256_file, verify_copy
from music_lidarr import command, compare_audio, positive


def files(job):
    from music22 import STAGE

    token = job.get('work', '')
    if not token or Path(token).name != token or token in ('.', '..'):
        raise Review('Arbeitsverzeichnis nicht belegt')
    root = mounted(STAGE) / token
    if root.is_symlink() or not root.is_dir():
        raise Review('Arbeitsverzeichnis fehlt oder wurde ersetzt')
    paths = []
    records = [(e['path'], e['copy']) for e in job['evidence']]
    records.extend((b['copy'], b['hash']) for b in job.get('backups', []))
    for name, checksum in records:
        if Path(name).name != name:
            raise Review('Unerwarteter Dateiname')
        p = root / name
        if not p.is_file() or p.is_symlink() or p.stat().st_nlink != 1 or sha256_file(p) != checksum:
            raise Review('Datei geändert oder noch verknüpft')
        paths.append(p)
    if set(paths) != set(root.iterdir()):
        raise Review('Zusätzliche Dateien im Arbeitsverzeichnis')
    return paths


def release_storage(db, job, now, *, api=None, ctx=None):
    if (
        job['status'] not in ('verified', 'closed')
        or job.get('purged')
        or not job.get('expires')
        or job['expires'] > now
        or db.pending()
    ):
        raise Review('Nur abgelaufene Kopien bestätigter Importe entfernen')
    if 'archive52' in job or 'queue60' in job or 'media52' in job:
        # Never let a manually triggered purge use the legacy unindexed path.
        import music_stage56
        return music_stage56.manual(db, api, ctx, job, now)
    paths = files(job)
    if paths:
        for path in paths:
            path.unlink()
        paths[0].parent.rmdir()
    job.update(purged=True)
    db.save(job, job['status'], 'Belegte Arbeitskopien nach Rücknahmefrist entfernt')


def rollback(db, api, ctx, job, p):
    from music22 import STAGE, LIBRARY, require_window

    cfg = db.config
    now = int(time.time())
    album_open(db, job['row']['albumId'])
    if (
        job['status'] != 'verified'
        or not job.get('backups')
        or not job.get('receipt')
        or job.get('purged')
        or job.get('expires', 0) <= now
        or db.pending()
        or cfg['enabled'] is not True
        or digest(cfg) != job['config']
        or p.get('revision') != job['plan']['revision']
    ):
        raise Review('Kein aktueller, bestätigter Rücknahmenachweis')
    token = secrets.token_hex(16)
    row = job['row']
    undo_id = digest(['rollback', job['id']])
    prior = db.job(undo_id)
    if prior and (prior.get('work') or prior.get('sent_at') or prior.get('undo_for') != job['id']):
        raise Review('Rücknahme bereits angefordert')
    require_window(ctx)
    files(job)
    api.check_idle()
    if not api.verify(job):
        raise Review('Geänderte Zielbelegung')
    plan = dict(job['plan'])
    actions = []
    paths = []
    evidence = []
    backups = []
    work = STAGE / token
    work.mkdir(mode=0o750)
    draft = dict(
        id=undo_id,
        work=token,
        config=job['config'],
        row=dict(row, downloadClient='Rücknahme', downloadId=undo_id),
        undo_for=job['id'],
    )
    begin_work(draft, work)
    db.save(draft, 'preparing', 'Kopien für Rücknahme vorbereiten')
    try:
        for old in job['backups']:
            require_window(ctx)
            action = next(a for a in plan['actions'] if a['old'] == old['old'])
            receipt = job['receipt'][str(action['track'])]
            source_rel = relative(receipt['path'], cfg['library'])
            outgoing = work / ('out-' + str(receipt['id']) + source_rel.suffix)
            copied = copy_checked(LIBRARY, source_rel, outgoing)
            remember(draft, outgoing, copied)
            db.save(draft, 'preparing', draft['reason'])
            out_proof = verify_copy(outgoing)
            compare_audio(action, out_proof, cfg)
            previous = next(e for e in job['evidence'] if e['track'] == action['track'])
            if previous.get('pcm') != out_proof['pcm']:
                raise Review('Toninhalt des Ziels wurde seit dem Import verändert')
            path = work / old['copy']
            copied_old = copy_checked(STAGE, Path(job['work']) / old['copy'], path)
            remember(draft, path, copied_old)
            db.save(draft, 'preparing', draft['reason'])
            if copied_old != old['hash']:
                raise Review('Rücknahmekopie verändert')
            compare_audio(action, verify_copy(path), cfg)
            evidence.append(
                {
                    'track': action['track'],
                    'old': out_proof['tags'],
                    'changes': {},
                    'original': copied_old,
                    'copy': copied_old,
                    'path': path.name,
                }
            )
            backups.append({'old': receipt['path'], 'copy': outgoing.name, 'hash': copied})
            actions.append(
                dict(
                    action,
                    quality=action['old_quality'],
                    old_quality=action['quality'],
                    old_id=receipt['id'],
                    old=receipt['path'],
                )
            )
            paths.append(str(PurePosixPath(cfg['stage']) / token / path.name))
        plan.update(actions=actions, revision=undo_id)
        body = command(row, plan, paths)
        undo = dict(
            id=undo_id,
            row=dict(row, downloadClient='Rücknahme', downloadId=undo_id),
            config=job['config'],
            plan=plan,
            body=body,
            work=token,
            evidence=evidence,
            backups=backups,
            sent_at=now,
            trial=False,
            undo_for=job['id'],
        )
        require_window(ctx)
        api.check_idle()
        if not api.verify(job):
            raise Review('Ziel vor Übergabe geändert')
        import safety50
        safety50.library(db, ctx)
        require_window(ctx)
    except Exception:
        cleanup_failed(draft)
        db.save(draft, 'review', 'Rücknahme vor Übermittlung abgebrochen. Ursprünglichen Auftrag prüfen.')
        raise
    db.save(undo, 'sending', 'Bestätigte Rücknahme vorgemerkt')
    job['rollback'] = undo_id
    db.save(job, 'verified', 'Rücknahme eingeleitet')
    response = api.call('command', data=body)
    undo['command'] = positive(response['id'])
    db.save(undo, 'sent', 'Rücknahme übermittelt, Zielnachweise ausstehend')


def begin_work(job, directory):
    stat = directory.stat()
    job['prep'] = dict(directory=[stat.st_dev, stat.st_ino], files={})


def remember(job, path, sha):
    from music_audio import stamp

    if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
        raise Review('Arbeitskopie fehlt oder ist verknüpft')
    job['prep']['files'][path.name] = dict(hash=sha, stamp=stamp(path.stat()))


def release_preparation(job):
    """Only unsent temporary files. Foreign, in-flight, altered and linked data stay untouched."""
    from music22 import STAGE
    from music_audio import stamp

    info = job.get('prep')
    token = job.get('work', '')
    if (
        not info
        or not token
        or Path(token).name != token
        or token in ('.', '..')
        or job.get('sent_at')
        or job.get('command')
        or job.get('body')
    ):
        raise Review('Kein eindeutiger Nachweis für eine ungesendete Vorbereitung')
    directory = mounted(STAGE) / token
    if directory.is_symlink() or not directory.is_dir():
        raise Review('Arbeitsverzeichnis fehlt oder ist verknüpft')
    stat = directory.stat()
    if [stat.st_dev, stat.st_ino] != info['directory']:
        raise Review('Arbeitsordner ersetzt')
    paths = list(directory.iterdir())
    if any(p.name not in info['files'] for p in paths):
        raise Review('Weitere Dateien im Arbeitsverzeichnis. Ordner kontrollieren.')
    for path in paths:
        proof = info['files'][path.name]
        if (
            path.is_symlink()
            or not path.is_file()
            or path.stat().st_nlink != 1
            or stamp(path.stat()) != proof['stamp']
            or sha256_file(path) != proof['hash']
        ):
            raise Review('Geänderte oder verknüpfte Arbeitskopie bleibt geschützt')
    for path in paths:
        if path.is_symlink() or stamp(path.stat()) != info['files'][path.name]['stamp']:
            raise Review('Arbeitskopie während der Prüfung verändert')
        path.unlink()
    directory.rmdir()
    for key in ('work', 'prep', 'prep_error', 'evidence', 'backups', 'defect'):
        job.pop(key, None)


def cleanup_failed(job):
    if job.get('prep') and not job.get('sent_at') and not job.get('defect'):
        try:
            release_preparation(job)
        except (OSError, Review):
            job['prep_error'] = True


def album_open(db, album):
    hold = 'held:' + str(positive(album))
    owner = db.get(hold)
    if not owner:
        return
    # Repair pre-71 interruptions only with this exact job's terminal receipt.
    from music22 import target_token70, missing_index71
    job = db.job(owner) if isinstance(owner, str) else None
    if (job and job.get('id') == owner and job.get('row', {}).get('albumId') == album
            and not missing_index71(job, db)
            and ((job['status'] == 'verified' and job.get('receipt'))
                 or (job['status'] == 'closed' and job.get('resolution', {}).get('outcome') == 'closed'))):
        token = target_token70(owner, job.get('config'), job.get('sent_at'), job.get('work'))
        if db.get('music70.receipt.' + token) == job['status']:
            # Conditional reset prevents clobbering another submission.
            db.db.execute('UPDATE meta SET v=? WHERE k=? AND v=?', ('null', hold, json.dumps(owner)))
            if not db.get(hold):
                return
    raise Review('Für dieses Album ist noch eine frühere Übertragung ungeklärt')


def resolution(db, api, ctx, job, p, confirm):
    from music22 import require_window, reconcile, same_target71
    from music_activation53 import index_state72
    from music_lidarr import MissingResource

    cfg = db.config
    issue = index_state72(db, job)
    reindex = bool(issue)
    if not same_target71(db, job.get('config')):
        raise Review('Geändertes Lidarr-Zielprofil. Ursprüngliches Profil prüfen und wiederherstellen.')
    if issue == 'index_unavailable':
        raise Review('Medienindex nicht lesbar. Keine Zuordnung geändert.')
    if issue == 'index_conflict' and confirm:
        raise Review('Widersprüchliche Zuordnung im Medienindex. Keine automatische Änderung.')
    if not job.get('body') or not job.get('sent_at'):
        raise Review('Nicht übermittelte Arbeitskopie. Vorbereitung und Dateien prüfen.')
    if (job['status'] not in ('uncertain', 'held') and not reindex) or not cfg['enabled']:
        raise Review('Nur offene Aufträge des aktuellen Profils können geprüft werden')
    require_window(ctx)
    api.check_idle()
    command_id = job.get('command') or api.recover(job['body'], job.get('sent_at'), job=job)
    state = 'unbekannt'
    if command_id:
        try:
            current = api.get('command/' + str(positive(command_id)))
        except MissingResource:
            current = None
        if current:
            if current.get('id') != command_id or current.get('name', 'ManualImport') != 'ManualImport':
                raise Review('Unerwartete Auftragskennung')
            from music_lidarr import command_evidence71
            command_evidence71(dict(job, command=command_id), current)
            state = current.get('status')
            if state not in ('failed', 'aborted', 'cancelled', 'completed'):
                raise Review('Der Auftrag läuft noch')
    now = int(time.time())
    source = job['row']
    album_id = positive(source['albumId'])
    unavailable = ''
    checked = dict(job, command=command_id)
    try:
        album, release, tracks, files = api.album(source)
        if release['id'] != job['plan']['release']:
            raise Review('Ausgabe geändert. Aktuelle Zuordnung prüfen.')
        facts = {t['id']: t for t in tracks}
        affected = []
        for action in job['plan']['actions']:
            if action['track'] not in facts:
                raise Review('Trackposition hat sich geändert')
            track = facts[action['track']]
            affected.append(
                dict(
                    id=track['id'],
                    title=track['title'],
                    before=action.get('old_id') or 0,
                    after=track.get('trackFileId') or 0,
                )
            )
        submitted = {f['path'] for f in job['body']['files']}
        history = [
            h
            for h in api.pages('history', albumId=album_id)
            if h.get('eventType') == 'trackFileImported' and h.get('data', {}).get('droppedPath') in submitted
        ]
        complete = state == 'completed' and api.verify(checked)
        if complete and (job.get('archive52') or 'queue60' in job):
            from music_import52 import _copy_proof71
            _copy_proof71(checked, cfg)
        failed = (
            state in ('failed', 'aborted', 'cancelled')
            and not history
            and all(r['before'] == r['after'] for r in affected)
        )
    except (MissingResource, Review, FileNotFoundError) as exc:
        # A missing album or altered release must never be treated as an empty destination.
        # It can only be kept on hold, without granting a trial or repeating the request.
        unavailable = str(exc) if isinstance(exc, Review) else 'Zielbeleg nicht mehr abrufbar'
        album = {'title': job['plan'].get('album', '')}
        affected, files, history = [], [], []
        complete = failed = False
    if issue == 'index_conflict':
        return dict(title=album.get('title') or source.get('title', ''), command=command_id,
                    status=state, tracks=affected, outcome='conflict', events=len(history),
                    unavailable='Widerspruch im Medienindex. Zuordnung einzeln prüfen. Keine Änderung.')
    if reindex and not complete:
        raise Review('Kein eindeutiger Zielbeleg für den Medienindex. Arbeitskopie bleibt erhalten.')
    waiting = not complete and not failed and now - job['sent_at'] < 1800
    if waiting and (confirm or p.get('observe70') is not True):
        raise Review('Vor dem Zurückstellen mindestens 30 Minuten ab der Übermittlung warten')
    outcome = 'verified' if complete else 'closed' if failed else 'waiting' if waiting else 'held'
    revision = digest(
        [job['id'], job['config'], job['sent_at'], job.get('work'), job['body'], job['status'],
         command_id, state, affected, files, history, outcome, unavailable, checked.get('time71'),
         job.get('command_clock71'), job.get('evidence') if complete else None]
    )
    result = dict(
        title=album['title'] or source.get('title', ''),
        held=job['status'] == 'held',
        trial=bool(job.get('trial')),
        retry_at=job['sent_at'] + 1800 if waiting else None,
        command=command_id,
        time71=checked.get('time71') if complete else None,
        reindex71=reindex,
        status=state,
        tracks=affected,
        events=None if unavailable else len(history),
        unavailable=unavailable,
        outcome=outcome,
        revision=revision,
    )
    if not confirm:
        return result
    if p.get('confirm') is not True or p.get('revision') != revision:
        raise Review('Zustand geändert. Aktuelle Vorschau bestätigen.')
    require_window(ctx)
    api.check_idle()
    hold = 'held:' + str(album_id)
    if db.get(hold) not in (None, job['id']):
        raise Review('Andere Übertragung für dieses Album offen')
    if command_id:
        job['command'] = command_id
    job['resolution'] = result
    if outcome == 'verified':
        reconcile(db, api, ctx, job, now)
        if job['status'] != 'verified':
            raise Review('Neue Zielprüfung ausstehend')
    elif outcome == 'closed':
        job['expires'] = now + cfg['retention_days'] * 86400
        db.save(job, 'closed', 'Fehlschlag bestätigt. Keine Wiederholung, keine Testfreigabe.')
    else:
        db.save(
            job, 'held', 'Weitere Alben freigegeben. Diese Zuordnung bleibt gesperrt, keine Wiederholung.'
        )
    return result
