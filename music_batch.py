"""Resumable NVMe work-copy queues for mixed sets, Takeout, fallback and unmapped tracks.

Every batch is a frozen inventory. The source must still identify the same file
before each copy or edit. Neither the source nor the library is ever modified.
"""

import os
from pathlib import Path, PurePosixPath
import time

from music_activation53 import intake_formats
from music_audio import (
    Review,
    copy_checked,
    digest,
    edit_copy,
    inventory,
    norm,
    opened,
    relative,
    sha256_file,
    stamp,
    verify_copy,
)
from music_catalog import unassigned
from music_lidarr import positive
import music_metadata as meta

KINDS = ('mixed', 'takeout', 'fallback', 'client', 'tidarr')
EDITABLE = ('artist', 'albumartist', 'album', 'title', 'discnumber', 'tracknumber', 'genre')


def check_window(ctx):
    if ctx.get('progress43'):
        ctx['progress43']()
    if not ctx['media_allowed']():
        raise Review('Medienfenster geschlossen oder Wartung gesperrt')


def configure(db, p):
    cfg = db.config
    inputs = db.get('inputs', {})
    name = p.get('name')
    if not isinstance(name, str) or not name.isprintable() or not name.strip() or len(name) > 80:
        raise Review('Einen Namen für den Eingang angeben')
    if p.get('remove') is True:
        inputs.pop(name, None)
    else:
        if name not in inputs and len(inputs) >= 16:
            raise Review('Höchstens 16 zusätzliche Eingänge')
        kind = p.get('kind')
        folder = p.get('folder')
        relative(folder, cfg['inbox'])
        if kind not in KINDS or p.get('owner') is not True:
            raise Review('Exklusive Zuständigkeit für den freigegebenen Eingang bestätigen')
        path = PurePosixPath(folder)
        monitored = [x['folder'] for x in db.get('monitor45', {}).get('profiles', [])
                     if x['kind'] != 'sab']
        for other in [cfg['stage'], cfg['library'], *monitored] + [
            item['folder'] for key, item in inputs.items() if key != name
        ]:
            if path.is_relative_to(other) or PurePosixPath(other).is_relative_to(path):
                raise Review('Dieser Eingang überlappt mit einem anderen Pfad')
        interval = positive(p.get('interval', 3600))
        if not 300 <= interval <= 604800:
            raise Review('Eingangsintervall zwischen 300 und 604800 Sekunden wählen')
        minimum = p.get('minimum_age',0)
        if type(minimum) is not int or not 0<=minimum<=604800:
            raise Review('Mindestalter zwischen 0 und 604800 Sekunden wählen')
        entry = dict(
            kind=kind,
            folder=folder,
            interval=interval,
            enabled=p.get('enabled') is True,
            owner=True,
            auto=p.get('auto') is True,
            at=0,
        )
        if minimum:
            entry['minimum_age'] = minimum
        if kind == 'tidarr':
            entry['category'] = 'music'
            entry['scope'] = digest(db.config)
        if kind == 'client':
            source = p.get('client')
            profile = db.get('clients', {}).get(source)
            if not profile or profile['kind'] in ('soularr', 'slskd', 'rtorrent', 'amule') or source == cfg['client']:
                raise Review('Ein separates prüfbares Downloadprofil auswählen')
            if not profile.get('category'):
                raise Review('Clientprofil benötigt eine eindeutige Kategorie')
            entry.update(client=source, profile=digest(profile), category=profile['category'])
        inputs[name] = entry
    if profile_revision(inputs.get(name, {})) != profile_revision(db.get('inputs', {}).get(name, {})):
        db.put('tidarr_events', [x for x in db.get('tidarr_events', []) if x['name'] != name])
    db.put('inputs', inputs)


def profile_revision(entry):
    return digest({k: v for k, v in entry.items() if k not in ('at', 'error', 'count')})


def queue(db, files, channel, revision, source, *, preview=False):
    known = db.get('staged', {})
    pending = db.get('batch', [])
    identities = {j['id'] for j in pending}
    added = 0
    for item in files:
        key = digest([channel, item, revision, source, db.config])
        if key in identities or key in known:
            continue
        if len(pending) >= 250:
            raise Review('Mehr als 250 offene Aufträge. Eingänge aufteilen oder Warteschlange abarbeiten.')
        pending.append(
            dict(
                id=key,
                channel=channel,
                revision=revision,
                source=source,
                file=item,
                state='waiting',
                config=digest(db.config),
            )
        )
        identities.add(key)
        added += 1
    if not preview:
        db.put('batch', pending)
    return {'added': added, 'total': len(files), 'pending': len(pending)}


def check_overlap(folder, jobs, client, client_id):
    hits = []
    for job in jobs:
        path = job.get('outputPath')
        if not path:
            continue
        if folder.is_relative_to(path) or PurePosixPath(path).is_relative_to(folder):
            hits.append(job)
    if not hits:
        return
    if len(hits) != 1 or not client or not client_id:
        raise Review('Lidarr verarbeitet diesen Eingang oder die Zuordnung ist unklar')
    job = hits[0]
    if (
        job['outputPath'] != str(folder)
        or job.get('downloadClient') != client
        or str(job.get('downloadId')).casefold() != client_id.casefold()
        or job.get('status') != 'completed'
        or job.get('trackedDownloadState') != 'importFailed'
    ):
        raise Review('Keine eindeutige Freigabe durch Lidarr')


def tidarr(db, event):
    """Only queue declared completed music manifests in a single explicitly dedicated input."""
    cfg = db.config
    request = event.get('requestId')
    files = event.get('files')
    if not (
        cfg['enabled']
        and event.get('source') == 'tidarr'
        and event.get('state') == 'completed'
        and event.get('target') == 'music'
        and event.get('category', 'music') == 'music'
        and isinstance(request, str)
        and request.strip()
        and request.isprintable()
        and len(request) <= 160
        and isinstance(files, list)
        and 1 <= len(files) <= min(cfg['max_tracks'], 250)
        and all(
            isinstance(f, str) and f.isprintable() and Path(f).suffix.lower()[1:] in intake_formats(cfg)
            for f in files
        )
        and len(set(files)) == len(files)
    ):
        raise Review('Vollständigen Tidarr-Musikauftrag und Audiodateien angeben')
    for f in files:
        relative(f, cfg['inbox'])
    inputs = db.get('inputs', {})
    valid = [
        name
        for name, entry in inputs.items()
        if entry['kind'] == 'tidarr'
        and entry['enabled']
        and entry.get('owner')
        and entry.get('scope') == digest(cfg)
        and all(PurePosixPath(f).is_relative_to(entry['folder']) and f != entry['folder'] for f in files)
    ]
    if len(valid) != 1:
        raise Review('Kein eindeutiger freigegebener Tidarr-Musikeingang')
    name = valid[0]
    entry = inputs[name]
    key = digest([name, request, profile_revision(entry)])
    known = db.get('tidarr_received', {})
    rev = digest(sorted(files))
    if key in known:
        if known[key] != rev:
            raise Review('Tidarr-Auftrag mit veränderter Dateiliste erneut gemeldet')
        return dict(ok=True, duplicate=True)
    inbox = db.get('tidarr_events', [])
    if len(inbox) >= 16:
        raise Review('Tidarr-Warteschlange voll')
    inbox.append(dict(name=name, files=sorted(files), id=key))
    known[key] = rev
    entry['at'] = 0
    db.put('tidarr_events', inbox)
    db.put('tidarr_received', dict(list(known.items())[-1000:]))
    db.put('inputs', inputs)
    return dict(ok=True, count=len(files))


def inspect_folder(db, api, ctx, name, *, preview=False):
    from imports25_audio import allowed
    from imports25_held import protect_paths
    held=protect_paths(db)
    extra=allowed(db)
    from music22 import DOWNLOADS
    from music_clients import inspect
    from imports24 import guard

    cfg = db.config
    entry = db.get('inputs', {}).get(name)
    if not entry or not entry['enabled']:
        raise Review('Aktiven Eingang auswählen')
    if guard(cfg,entry['folder']):
        raise Review('Geschützter Eingangsordner.')
    quiet = max(cfg['quiet'],entry.get('minimum_age',0))
    check_window(ctx)
    if any(
        PurePosixPath(entry['folder']).is_relative_to(x) or PurePosixPath(x).is_relative_to(entry['folder'])
        for x in [cfg['stage'], cfg['library']]
    ):
        raise Review('Ordner überschneidet sich mit der Bibliothek oder dem Arbeitsbereich')
    base = relative(entry['folder'], cfg['inbox'])
    if entry['kind'] == 'tidarr':
        if preview:
            raise Review('Für Tidarr die vorgemerkten Meldungen ansehen.')
        if entry['scope'] != digest(cfg):
            raise Review('Musikprofil geändert. Tidarr-Eingang erneut bestätigen.')
        inbox = db.get('tidarr_events', [])
        event = next((x for x in inbox if x['name'] == name), None)
        if not event:
            return dict(added=0, total=0)
        # Rotate pending events before any failure so one incomplete release cannot starve the rest.
        inbox.remove(event)
        db.put('tidarr_events', inbox + [event])
        jobs = api.queue()
        selected = []
        for path in event['files']:
            if guard(cfg,path):
                raise Review('Geschützte Datei im Tidarr-Auftrag.')
            check_window(ctx)
            suffix = relative(path, entry['folder'])
            if any(norm(term) in norm(str(suffix)) for term in cfg['exclude']):
                raise Review('Tidarr-Datei entspricht einem Ausschlussfilter')
            check_overlap(PurePosixPath(path), jobs, None, None)
            with opened(DOWNLOADS, base / suffix) as fd:
                st = os.fstat(fd)
            if st.st_size <= 0 or st.st_mtime > time.time() - quiet:
                raise Review('Tidarr-Datei ist noch nicht vollständig oder in der Ruhezeit')
            selected.append(dict(path=path, stamp=stamp(st), folder=path, download=None))
        if sum(item['stamp'][2] for item in selected) > cfg['max_mb'] * 1048576:
            raise Review('Tidarr-Auftrag über Größenlimit')
        stats = queue(db, selected, name, profile_revision(entry), 'download')
        db.put('tidarr_events', inbox)
        return stats
    locations = [(base, None)]
    if entry['kind'] == 'client':
        profile = db.get('clients', {}).get(entry['client'])
        if not profile or digest(profile) != entry['profile'] or entry['client'] == cfg['client']:
            raise Review('Clientprofil geändert. Eingang erneut bestätigen.')
        locations = []
        for item in inspect(profile, ctx):
            if not item['eligible']:
                continue
            folder = relative(item['path'], profile['prefix'])
            if folder.is_relative_to(base):
                locations.append((folder, item['id']))
    matches = []
    lidarr_jobs = api.queue()
    if len(locations) > 50:
        raise Review('Mehr als 50 Clientordner. Die Eingänge weiter aufteilen.')
    for folder, client_id in locations:
        absolute = PurePosixPath(cfg['inbox']) / folder
        if guard(cfg,absolute):
            continue
        if any(absolute.is_relative_to(h) for h in held):
            continue
        check_overlap(absolute, lidarr_jobs, entry.get('client'), client_id)
        check_window(ctx)
        entries = inventory(DOWNLOADS, folder, dict(cfg,quiet=quiet), allow_empty=True)
        for filename, proof in sorted(entries.items()):
            if guard(cfg,absolute / filename) or any((absolute/filename).is_relative_to(h) for h in held):
                continue
            if Path(filename).suffix[1:].lower() not in intake_formats(cfg) and Path(filename).suffix.lower() not in extra:
                continue
            if any(norm(term) in norm(filename) for term in cfg['exclude']):
                continue
            matches.append(
                dict(path=str(absolute / filename), stamp=proof, download=client_id, folder=str(absolute))
            )
    return queue(db, matches, name, profile_revision(entry), 'download',preview=preview)


def unmapped(db, api, ctx, p, *, groups=None):
    from music22 import LIBRARY

    check_window(ctx)
    if groups is None:
        groups = unassigned(db.config, api)
    ids = p.get('ids')
    if not isinstance(ids, list) or not 1 <= len(ids) <= 20 or any(k not in groups for k in ids):
        raise Review('Auswahl ungültig oder Ordner seit der Vorschau geändert')
    matches = []
    for group in ids:
        info = groups[group]
        for file_id, name, size in info['files']:
            absolute = str(PurePosixPath(info['folder']) / name)
            with opened(LIBRARY, relative(absolute, db.config['library'])) as fd:
                st = os.fstat(fd)
            if st.st_size != size or st.st_mtime > time.time() - db.config['quiet']:
                raise Review('Dateiänderung oder abweichende Größe vor der Nachbearbeitung')
            matches.append(
                dict(path=absolute, stamp=stamp(st), folder=info['folder'], file_id=file_id, group=group)
            )
            if len(matches) > 250:
                raise Review('Pro Stapel höchstens 250 Dateien auswählen')
    return queue(db, matches, 'Lidarr', digest(db.config), 'library')


def validate(db, api, ctx, task, *, groups=None):
    root, rel = _validate_snapshot(db, api, ctx, task, groups=groups)
    if task['source'] == 'reassign':
        from imports25_review import source_sha256

        file = task['file']
        if source_sha256(ctx, root, rel, file['stamp']) != file['source_sha256']:
            raise Review('Dateiinhalt geändert. Neue Auswahl erforderlich.')
    return root, rel


def _validate_snapshot(db, api, ctx, task, *, groups=None):
    """Validate metadata and admission. Callers must also verify the selected bytes."""
    from music22 import DOWNLOADS, LIBRARY
    from music_clients import require_complete
    from imports24 import guard

    check_window(ctx)
    cfg = db.config
    file = task['file']
    import music_blocks32
    music_blocks32.guard_path(db, file.get('path'))
    if guard(cfg,file.get('path')):
        raise Review('Geschützte Quelldatei.')
    if task['config'] != digest(cfg):
        raise Review('Importprofil geändert, neuen Stapel bilden')
    if task['source'] in ('read', 'unindexed'):
        root, base = LIBRARY, cfg['library']
    elif task['source']=='tagroot':
        from imports25_review import tag_file,BASE
        if tag_file(db,ctx,file['alias'],file['name'])!=file:
            raise Review('Datei im zusätzlichen Prüfordner geändert.')
        root=BASE/file['alias']
        base=str(root)
    elif task['source']=='reassign':
        from imports25_review import files
        selected = file.copy()
        expected = selected.pop('source_sha256', None)
        if not isinstance(expected, str) or len(expected) != 64:
            raise Review('Inhaltsnachweis fehlt. Datei neu auswählen.')
        if selected not in files(db, api, ctx, selected):
            raise Review('Warteschlangendatei wurde inzwischen geändert.')
        root,base=DOWNLOADS,cfg['inbox']
    elif task['source'] == 'library':
        group = (unassigned(cfg, api) if groups is None else groups).get(file['group'])
        record = (file['file_id'], PurePosixPath(file['path']).name, file['stamp'][2])
        if not group or group['folder'] != file['folder'] or record not in group['files']:
            raise Review('Datei in Lidarr inzwischen zugeordnet oder verändert')
        root, base = LIBRARY, cfg['library']
    elif task['source'] == 'recovery':
        from imports23_matches import recovery_file

        if recovery_file(db, api, ctx, file['job'], file['index']) != file:
            raise Review('Der fehlgeschlagene Download hat sich geändert')
        root, base = DOWNLOADS, cfg['inbox']
    elif task['source'] == 'manual':
        root, base = DOWNLOADS, cfg['inbox']
        target = PurePosixPath(file['path'])
        if any(target.is_relative_to(r['outputPath']) for r in api.queue() if r.get('outputPath')):
            raise Review('Lidarr verarbeitet diesen Pfad bereits')
        if any(target.is_relative_to(e['folder']) for e in db.get('inputs', {}).values()):
            raise Review('Für diesen Pfad den vorgesehenen Eingang verwenden')
    else:
        entry = db.get('inputs', {}).get(task['channel'])
        if not entry or not entry['enabled'] or profile_revision(entry) != task['revision']:
            raise Review('Eingang geändert oder abgeschaltet')
        root, base = DOWNLOADS, cfg['inbox']
        check_overlap(PurePosixPath(file['folder']), api.queue(), entry.get('client'), file.get('download'))
        if entry['kind'] == 'client':
            profile = db.get('clients', {}).get(entry['client'])
            if not profile or digest(profile) != entry['profile'] or entry['client'] == cfg['client']:
                raise Review('Clientprofil inzwischen geändert')
            ref = dict(downloadId=file['download'], downloadClient=entry['client'], outputPath=file['folder'])
            require_complete(
                dict(cfg, client=entry['client'], source=entry['client'], category=entry['category']),
                ctx,
                profile,
                ref,
            )
    rel = relative(file['path'], base)
    check_window(ctx)
    with opened(root, rel) as fd:
        if stamp(os.fstat(fd)) != file['stamp']:
            raise Review('Datei geändert. Neue Vorschau erforderlich.')
    return root, rel


def manual(db, api, ctx, p, root, rel):
    from imports25_audio import allowed
    path = p['path']
    with opened(root, rel) as fd:
        st = os.fstat(fd)
    if st.st_mtime > time.time() - db.config['quiet']:
        raise Review('Ruhezeit noch nicht erreicht')
    if (rel.suffix.lower() not in ('.mp3', '.flac') and rel.suffix.lower()[1:] not in intake_formats(db.config)
            and rel.suffix.lower() not in allowed(db)):
        raise Review('Format nicht für den Musikimport freigegeben')
    item = dict(path=path, stamp=stamp(st))
    source = 'read' if p.get('source') == 'library' else 'manual'
    validate(db, api, ctx, dict(file=item, config=digest(db.config), source=source))
    return queue(db, [item], 'Einzeldatei', digest(db.config), source)


def submit(db, ctx, row, p):
    check_window(ctx)
    if (
        row.get('derived')
        or (row.get('source') == 'library' and (not row.get('parent') or p.get('reimport') is not True))
        or not p.get('revision')
        or p['revision'] != row.get('preview')
    ):
        raise Review('Aktuelle Vorschau für eine importierbare Kopie erforderlich')
    if db.pending() or db.get('tested') != digest(db.config):
        raise Review('Abgeschlossener Testimport erforderlich')
    tasks = db.get('batch', [])
    if len(tasks) >= 250 or any(t['source'] == 'submit' and t['proposal']['id'] == row['id'] for t in tasks):
        raise Review('Übergabe bereits vorgemerkt oder Warteschlange voll')
    proposal = {k: p[k] for k in ('artist', 'album', 'track', 'revision', 'id')}
    if row.get('source') == 'library':
        proposal['reimport'] = True
        if p.get('rescan') is True:
            proposal['rescan'] = True
    tasks.append(
        dict(
            id=digest(proposal),
            source='submit',
            channel='Einzelimport',
            file=dict(path=row['name']),
            state='waiting',
            proposal=proposal,
        )
    )
    db.put('batch', tasks)
    return dict(status='waiting')


def work(db, api, ctx, task):
    # copy_checked computes the content digest while copying. Do not read twice.
    root, rel = _validate_snapshot(db, api, ctx, task)
    row = meta.create(db, rel.name, task['file']['stamp'][2])
    if task['source'] == 'read':
        row.update(source='library')
    elif task['source'] == 'unindexed':
        # A local disk discovery is not proof of a Lidarr assignment. No direct import.
        row.update(source='library', batch=task)
    else:
        row.update(batch=task, source=task['source'])
    path = meta.path_of(row)
    try:
        sha = copy_checked(root, rel, path, task['file']['stamp'])
        if task['source'] == 'reassign' and sha != task['file']['source_sha256']:
            raise Review('Dateiinhalt geändert. Neue Auswahl erforderlich.')
    except Exception:
        if path.is_file() and not path.is_symlink() and path.stat().st_nlink == 1:
            path.unlink()
        path.parent.rmdir()
        raise
    row.update(status='ready', bytes=row['size'], hash=sha)
    meta.store(db, row)
    known = db.get('staged', {})
    known[task['id']] = row['id']
    db.put('staged', dict(list(known.items())[-2000:]))
    row = meta.inspect(db, row)
    entry = db.get('inputs', {}).get(task['channel'], {})
    if (
        task['source'] == 'download'
        and entry.get('auto')
        and db.get('auto')
        and db.get('tested') == digest(db.config)
        and not db.pending()
    ):
        run_auto(db, api, ctx, row)
    return row


def automatic_allowed(db):
    from music_pipeline46 import allowed

    return allowed(db, 'import')


def run_auto(db, api, ctx, row):
    # Keep inspected files available for manual review and later re-enablement.
    if not automatic_allowed(db):
        return
    # Mark before the first network call. Ambiguous results never cause automatic replay.
    row['auto_check'] = int(time.time())
    meta.store(db, row)
    try:
        verify_row(db, api, ctx, row)
        resolve_automatic(db, api, ctx, row)
    except Exception as exc:
        latest = db.get('audio-entry:' + row['id'])
        latest['auto_reason'] = (
            str(exc)[:240] if isinstance(exc, Review) else 'Übertragung nicht bestätigt. Verlauf prüfen.'
        )
        if latest.get('recognition52'):
            latest['auto_reason'] = (latest['auto_reason'] + ' · ' + latest['recognition52']['description'])[:480]
        meta.store(db, latest)
        raise


def staged_before_trial(db, api, ctx):
    if not db.get('auto') or db.get('tested') != digest(db.config) or not automatic_allowed(db):
        return False
    profiles = db.get('inputs', {})
    if not any(item.get('enabled') and item.get('auto') for item in profiles.values()):
        return False
    for (key,) in db.db.execute(
        "SELECT k FROM meta WHERE k LIKE 'audio-entry:%' ORDER BY rowid LIMIT 250"
    ).fetchall():
        row = db.get(key)
        task = row.get('batch') or {}
        entry = profiles.get(task.get('channel'), {})
        if (
            row.get('source') != 'download'
            or row['status'] != 'inspected'
            or row.get('parent')
            or row.get('derived')
            or row.get('preview')
            or row.get('auto_check')
            or not entry.get('enabled')
            or not entry.get('auto')
            or task.get('revision') != profile_revision(entry)
            or task.get('config') != digest(db.config)
        ):
            continue
        try:
            run_auto(db, api, ctx, row)
        except Exception:
            ctx['notify']('music-batch-' + row['id'], 'Einzelprüfung ausstehend · ' + row['name'], 'info')
        return True
    return False


def _review52(db, api, ctx, row):
    from music_routes52 import staged
    from music_pipeline46 import active

    if not (active(db) or {}).get('ai'):
        return
    path = verify_row(db, api, ctx, row)
    result = staged(db, api, ctx, row, path)
    if result:
        row.update(recognition52=result, auto_reason=result['description'][:240])
        meta.store(db, row)


def resolve_automatic(db, api, ctx, row):
    """Only import exact album-release and track IDs through Lidarr, never a score alone."""
    from imports23 import partial_allowed

    if not automatic_allowed(db):
        raise Review('Automatische Übernahme nicht freigegeben')
    tags = row['proof']['tags']
    if (db.config.get('imports24',{}).get('takeout_flac')
            and all(tags.get(k) for k in ('musicbrainz_albumid','musicbrainz_trackid','musicbrainz_releasetrackid'))):
        from imports24_upgrade import attempt

        if attempt(db,api,ctx,row):
            return
    if not tags['musicbrainz_albumid'] or not tags['musicbrainz_releasetrackid'] or (
        db.config.get('imports24',{}).get('expanded') and db.config.get('imports24',{}).get('tag_match')
        and not tags.get('title')):
        if db.config.get('imports24',{}).get('tag_match'):
            from imports24_matching import strict_target

            try:
                p, ids = strict_target(db,api,ctx,row)
            except Review:
                _review52(db, api, ctx, row)
                raise
            check_window(ctx)
            plan = meta.propose(db,api,row,p)
            if any(plan['actions'][0]['tags'][k]!=uid for k,uid in ids.items()):
                raise Review('Zuordnung bei der Gegenprüfung geändert.')
            row['preview'] = p['revision'] = plan['revision']
            meta.store(db,row)
            check_window(ctx)
            meta.submit(db,api,ctx,row,p,automatic=True)
        else:
            _review52(db, api, ctx, row)
        return
    path = str(PurePosixPath(db.config['stage']) / meta.relative_entry(row))
    check_window(ctx)
    matches = [
        r
        for r in api.get(
            'manualimport', folder=path, filterExistingFiles='true', replaceExistingFiles='false'
        )
        if r['path'] == path + '/' + meta.path_of(row).name
        and (not r.get('rejections') or partial_allowed(db, row, r) or db.config.get('imports24',{}).get('loose_score'))
    ]
    if len(matches) != 1 or len(matches[0].get('tracks') or []) != 1:
        return _review52(db, api, ctx, row)
    item = matches[0]
    p = dict(
        artist=positive(item['artist']['id']),
        album=positive(item['album']['id']),
        track=positive(item['tracks'][0]['id']),
    )
    plan = meta.propose(db, api, row, p)
    if (
        plan['mbid'] != tags['musicbrainz_albumid']
        or plan['actions'][0]['tags']['musicbrainz_releasetrackid'] != tags['musicbrainz_releasetrackid']
    ):
        return _review52(db, api, ctx, row)
    row['preview'] = p['revision'] = plan['revision']
    meta.store(db, row)
    meta.submit(db, api, ctx, row, p, automatic=True)


def tick(db, api, ctx, now):
    if db.pending():
        return
    tasks = db.get('batch', [])
    for task in tasks:
        if task['state'] != 'waiting':
            continue
        task['state'] = 'working'
        db.put('batch', tasks)
        try:
            if task['id'] not in db.get('staged', {}):
                if task['source'] == 'correction':
                    apply(db, api, ctx, task['proposal'])
                elif task['source']=='assign25':
                    from imports25_assignment import run
                    run(db,api,ctx,task['proposal'])
                elif task['source'] == 'submit':
                    proposal = task['proposal']
                    row = db.get('audio-entry:' + proposal['id'])
                    if not row or row.get('status') != 'inspected':
                        raise Review('Keine unveränderte Arbeitskopie')
                    meta.submit(db, api, ctx, row, proposal)
                else:
                    work(db, api, ctx, dict(task))
            tasks.remove(task)
        except Exception as exc:
            task['state'] = 'review'
            task['reason'] = (
                str(exc)[:240]
                if isinstance(exc, Review)
                else 'Prüfung unterbrochen. Arbeitskopien kontrollieren.'
            )
        db.put('batch', tasks)
        from imports25_results import emit
        issue=task['state']=='review'
        emit(db,ctx,kind='Arbeitskopie',outcome='Prüfung' if issue else 'Auftrag bearbeitet',
             title=task.get('channel'),selection=task['id'],error=issue,at=now)
        return
    if staged_before_trial(db, api, ctx):
        return
    profiles = db.get('inputs', {})
    for name, entry in profiles.items():
        if entry['kind'] == 'tidarr' and not any(e['name'] == name for e in db.get('tidarr_events', [])):
            continue
        if not entry['enabled'] or now - entry['at'] < entry['interval']:
            continue
        entry['at'] = now
        try:
            stats = inspect_folder(db, api, ctx, name)
            entry.update(error='', count=stats['total'])
        except Exception as exc:
            entry['error'] = (
                str(exc)[:240] if isinstance(exc, Review) else 'Eingang konnte nicht geprüft werden'
            )
        db.put('inputs', profiles)
        break


def verify_row(db, api, ctx, row, *, groups=None):
    if row.get('batch'):
        validate(db, api, ctx, row['batch'], groups=groups)
    path = meta.path_of(row)
    if (
        row['status'] != 'inspected'
        or path.is_symlink()
        or path.stat().st_nlink != 1
        or sha256_file(path) != row['hash']
    ):
        raise Review('Unveränderte geprüfte Kopie erforderlich')
    if row.get('source') == 'library' and not row.get('batch'):
        raise Review('Für Bibliotheksdateien den Eingang „Ohne Zuordnung“ verwenden')
    return path


def desired(db, api, row, p, *, edition_change=False):
    if not p.get('album'):
        desired = p['tags']
        if not isinstance(desired, dict) or not desired.keys() <= set(EDITABLE):
            raise Review('Ungültige Tag-Auswahl')
    else:
        actor = positive(p['artist'])
        info = api.get('artist/' + str(actor))
        if info['id'] != actor or set(info.get('tags', [])) & set(db.config['protected_tags']):
            raise Review('Geschützter Künstler')
        album, release, tracks, _ = api.album(dict(artistId=actor, albumId=positive(p['album'])))
        if 'edition' in p and (
            positive(p['edition']) != release['id'] or p.get('release_mbid') != release.get('foreignReleaseId')
        ):
            raise Review('Die empfohlene Ausgabe wurde inzwischen geändert.')
        tags = row['proof']['tags']
        candidates = [
            t
            for t in tracks
            if t.get('foreignTrackId')
            and (
                p.get('track') == t['id']
                if p.get('track')
                else t['foreignTrackId'] == tags.get('musicbrainz_releasetrackid')
                and release['foreignReleaseId'] == tags.get('musicbrainz_albumid')
            )
        ]
        if len(candidates) != 1:
            raise Review('Keine eindeutige Position innerhalb dieser Ausgabe')
        chosen = candidates[0]
        if 'edition' in p and (
            chosen.get('hasFile') is not False
            or chosen.get('trackFileId')
            or chosen.get('albumReleaseId', release['id']) != release['id']
        ):
            raise Review('Titelposition inzwischen belegt oder geändert.')
        if (
            abs(row['proof']['samples'] / row['proof']['rate'] * 1000 - chosen['duration'])
            > db.config['tolerance_ms']
        ):
            raise Review('Abweichende Laufzeit')
        desired = dict(
            title=chosen['title'],
            album=album['title'],
            artist=info['artistName'],
            albumartist=info['artistName'],
            tracknumber=chosen['trackNumber'],
            discnumber=str(chosen['mediumNumber']),
            musicbrainz_albumid=release['foreignReleaseId'],
            musicbrainz_trackid=chosen['foreignRecordingId'],
            musicbrainz_releasetrackid=chosen['foreignTrackId'],
        )
        if edition_change:
            if (not p.get('edition') or not tags.get('musicbrainz_trackid')
                    or tags['musicbrainz_trackid']!=desired['musicbrainz_trackid']
                    or not tags.get('musicbrainz_albumid') or not tags.get('musicbrainz_releasetrackid')
                    or tags['musicbrainz_albumid']==desired['musicbrainz_albumid']):
                raise Review('Ausgabewechsel ohne identische Aufnahme gesperrt')
        elif any(tags.get(k) and tags[k] != v for k, v in desired.items() if k.startswith('musicbrainz_')):
            raise Review('MusicBrainz-Zuordnung widerspricht der gewählten Ausgabe')
    if any(
        not isinstance(v, str) or not v.strip() or len(v) > 400 or not v.isprintable()
        for v in desired.values()
    ):
        raise Review('Ungültige Tagwerte')
    return {k: v for k, v in desired.items() if v != row['proof']['tags'].get(k)}


def proposal(db, api, ctx, p, *, groups=None,edition_change=False):
    ids = p.get('ids')
    if (
        not isinstance(ids, list)
        or not 1 <= len(ids) <= 20
        or any(not isinstance(i, str) for i in ids)
        or len(set(ids)) != len(ids)
    ):
        raise Review('Eine bis zwanzig unterschiedliche Arbeitskopien auswählen')
    changes = []
    for ident in ids:
        row = db.get('audio-entry:' + ident)
        if not row or row.get('derived') or row.get('parent'):
            raise Review('Ursprüngliche Kopie auswählen oder vorherige Bearbeitung zurücknehmen')
        verify_row(db, api, ctx, row, groups=groups)
        updates = desired(db, api, row, p,edition_change=edition_change)
        if updates:
            changes.append(
                dict(
                    id=ident,
                    name=row['name'],
                    before={k: row['proof']['tags'].get(k, '') for k in updates},
                    after=updates,
                    hash=row['hash'],
                )
            )
    if not changes:
        raise Review('Keine abweichenden Metadaten')
    return {'changes': changes, 'revision': digest([db.config, changes])}


def approve(db, api, ctx, p, *, groups=None):
    current = proposal(db, api, ctx, p, groups=groups)
    if current['revision'] != p.get('revision'):
        raise Review('Vorschau nicht mehr aktuell')
    tasks = db.get('batch', [])
    start = len(tasks)
    existing = {t['proposal']['ids'][0] for t in tasks if t['source'] == 'correction'}
    for change in current['changes']:
        if change['id'] in existing:
            raise Review('Korrektur für eine der Kopien bereits vorgemerkt')
        revision = digest([db.config, [change]])
        tasks.append(
            dict(
                id=revision,
                source='correction',
                channel='Korrektur',
                file=dict(path=change['name']),
                state='waiting',
                proposal=dict(p, ids=[change['id']], revision=revision),
            )
        )
    if len(tasks) > 250:
        raise Review('Höchstens 250 offene Aufträge')
    db.put('batch', tasks)
    return dict(added=len(tasks) - start)


def apply(db, api, ctx, p, *, edition_change=False):
    preview = proposal(db, api, ctx, p,edition_change=edition_change)
    if not p.get('revision') or p['revision'] != preview['revision']:
        raise Review('Auswahl geändert, Vorschau neu erstellen')
    results = []
    for change in preview['changes']:
        row = db.get('audio-entry:' + change['id'])
        old = verify_row(db, api, ctx, row)
        copy = meta.create(db, row['name'], row['size'])
        path = meta.path_of(copy)
        try:
            if copy_checked(meta.stage(), meta.relative_entry(row) / old.name, path) != row['hash']:
                raise Review('Ursprüngliche Arbeitskopie geändert')
            tags = change['after']
            options = dict(db.config, tags=True, cover=False, gain=False, lyrics=False, convert=False)
            writer = None
            if p.get('album'):
                import discovery25_beets

                release = tags.get('musicbrainz_albumid') or row['proof']['tags'].get('musicbrainz_albumid')
                writer = discovery25_beets.select(db, release, row['hash'], edition_change=edition_change)
            edits = edit_copy(
                path,
                dict(file=path.name, tags=tags),
                options,
                row['proof'],
                path.parent,
                Path(),
                {},
                overwrite=True,
                writer=writer,
            )
            after = verify_copy(path)
            if after['pcm'] != row['proof']['pcm'] or any(after['tags'].get(k) != v for k, v in tags.items()):
                raise Review('Korrektur oder Toninhalt nicht bestätigt')
            copy.update(
                source=row.get('source', 'upload'),
                parent=row['id'],
                status='inspected',
                proof=after,
                hash=sha256_file(path),
                bytes=path.stat().st_size,
                size=path.stat().st_size,
                beets=meta.beet(path),
            )
            if row.get('batch'):
                copy['batch'] = row['batch']
            if edits.get('writer'):
                copy['writer'] = edits['writer']
            verify_row(db, api, ctx, row)
        except Exception:
            if path.is_file() and not path.is_symlink() and path.stat().st_nlink == 1:
                path.unlink()
            path.parent.rmdir()
            raise
        row.update(derived=copy['id'])
        meta.store(db, copy)
        meta.store(db, row)
        results.append(copy['id'])
    return {'derived': results}


def revert(db, api, ctx, row):
    parent = db.get('audio-entry:' + row.get('parent', ''))
    if not parent or parent.get('derived') != row['id'] or row['status'] != 'inspected':
        raise Review('Keine rücknehmbare Korrektur')
    path = verify_row(db, api, ctx, row)
    verify_row(db, api, ctx, parent)
    if set(path.parent.iterdir()) != {path}:
        raise Review('Zusätzliche Dateien im Arbeitsordner')
    path.unlink()
    path.parent.rmdir()
    db.db.execute('DELETE FROM meta WHERE k=?', ('audio-entry:' + row['id'],))
    parent.pop('derived')
    meta.store(db, parent)


def handle(db, api, ctx, action, p):
    if action == 'profile':
        configure(db, p)
    elif action == 'scan':
        return inspect_folder(db, api, ctx, p['name'],preview=p.get('preview') is True)
    elif action == 'report':
        from imports24_matching import report

        return report(db,p.get('name'))
    elif action == 'unmapped':
        return unmapped(db, api, ctx, p)
    elif action == 'dismiss':
        pending = db.get('tidarr_events', [])
        if p.get('confirm') is not True or not any(x['id'] == p.get('id') for x in pending):
            raise Review('Aktuelle Tidarr-Meldung angeben und bestätigen')
        db.put('tidarr_events', [x for x in pending if x['id'] != p['id']])
    elif action == 'cancel':
        db.put('batch', [task for task in db.get('batch', []) if task['id'] != p['id']])
    elif action == 'preview':
        check_window(ctx)
        return proposal(db, api, ctx, p)
    elif action == 'apply':
        check_window(ctx)
        return approve(db, api, ctx, p)
    elif action == 'revert':
        revert(db, api, ctx, db.get('audio-entry:' + p['id'], {}))
    elif action != 'list':
        raise Review('Unbekannte Eingangsaktion')
    return dict(
        inputs=db.get('inputs', {}),
        manifests=[
            dict(id=x['id'], name=x['name'], count=len(x['files']), first=Path(x['files'][0]).name[:160])
            for x in db.get('tidarr_events', [])
        ],
        batch=[
            dict(
                id=t['id'],
                state=t['state'],
                name=t['channel'],
                path=t['file']['path'],
                reason=t.get('reason', ''),
            )
            for t in db.get('batch', [])
        ],
    )
