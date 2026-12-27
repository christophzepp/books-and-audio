"""Dry scan, durable resume and checked Beets proposals on isolated copies."""

import contextlib
import math
import os
import re
from pathlib import Path, PurePosixPath
import shutil
import stat
import subprocess
import tempfile
import time

import yaml
from imports23 import OPTIONS
import music_batch
import music_metadata
from music_audio import Review, copy_checked, digest, mounted, opened, relative, verify_copy, stamp
from music_catalog import unassigned
from music_lidarr import positive

UPSTREAM = Path(__file__).parent / 'third_party' / 'imports' / 'beets-config.yaml'
CACHE = 'mapper23_cache'
PLAN = 'mapper23_plan'


def known(db, api, refresh=False):
    cfg = db.config
    data = db.get(CACHE, {})
    if refresh or data.get('scope') != digest(cfg):
        albums = api.get('album')
        if not isinstance(albums, list):
            raise Review('Lidarr liefert keine vollständige Albenliste')
        paths = set()
        for row in albums:
            path = row.get('path')
            if not isinstance(path, str) or not path.startswith(cfg['library'].rstrip('/') + '/'):
                continue
            relative(path, cfg['library'])
            paths.add(path)
        data = dict(paths=sorted(paths), scope=digest(cfg), at=int(time.time()))
        db.put(CACHE, data)
    return data


def folders(ctx, cfg, paths):
    from music22 import LIBRARY

    root = mounted(LIBRARY)
    ignored = set(paths)
    todo = [PurePosixPath()]
    seen = 0
    findings = {}
    # Avoid following links or retaining DirEntry objects after closing their directory.
    while todo:
        music_batch.check_window(ctx)
        rel = todo.pop()
        if len(rel.parts) > 16:
            raise Review('Musikverzeichnis zu tief verschachtelt')
        library = PurePosixPath(cfg['library']) / rel
        excluded = str(library) in ignored
        with opened(root, rel, directory=True) if rel.parts else _root(root) as fd:
            audio = []
            with os.scandir(fd) as children:
                for entry in children:
                    seen += 1
                    if seen > 100000 or len(findings) > 5000:
                        raise Review('Zu viele Einträge für eine sichere Bestandsprüfung')
                    if entry.is_symlink() or entry.name.startswith('.'):
                        continue
                    item = rel / entry.name
                    relative('/' + str(item), '/')
                    if entry.is_dir(follow_symlinks=False):
                        todo.append(item)
                    elif (
                        not excluded
                        and rel.parts
                        and item.suffix.lower()[1:] in cfg['formats']
                        and entry.is_file(follow_symlinks=False)
                    ):
                        audio.append((entry.name, stamp(entry.stat(follow_symlinks=False))))
            if audio:
                findings[str(library)] = (len(audio), digest([str(library), sorted(audio)]))
    return findings


@contextlib.contextmanager
def _root(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        yield fd
    finally:
        os.close(fd)


def disk_files(cfg, ctx, folder, expected):
    from music22 import LIBRARY

    music_batch.check_window(ctx)
    rel = relative(folder, cfg['library'])
    files = []
    with opened(LIBRARY, rel, directory=True) as fd:
        with os.scandir(fd) as children:
            for entry in children:
                if (
                    entry.name.startswith('.')
                    or entry.is_symlink()
                    or not entry.is_file(follow_symlinks=False)
                ):
                    continue
                if PurePosixPath(entry.name).suffix[1:].lower() not in cfg['formats']:
                    continue
                relative(folder + '/' + entry.name, cfg['library'])
                st = entry.stat(follow_symlinks=False)
                if not st.st_size or st.st_mtime > time.time() - cfg['quiet']:
                    raise Review('Datei ist leer oder noch in der Ruhezeit')
                files.append((entry.name, stamp(st)))
                if len(files) > min(250, cfg['max_tracks']):
                    raise Review('Zu viele Titel in diesem Ordner')
    if not files or digest([folder, sorted(files)]) != expected:
        raise Review('Inhalt des Musikordners seit der Vorschau geändert')
    return [
        dict(path=folder + '/' + name, folder=folder, file_id=i + 1, stamp=proof, group=expected)
        for i, (name, proof) in enumerate(sorted(files))
    ]


def scan(db, api, ctx, p):
    music_batch.check_window(ctx)
    cfg = db.config
    groups = unassigned(cfg, api)
    by_folder = {g['folder']: (key, len(g['files'])) for key, g in groups.items()}
    loose = {}
    if p.get('disk') is True:
        paths = known(db, api, p.get('refresh') is True)['paths']
        loose = folders(ctx, cfg, paths)
    previous = db.get(PLAN, {})
    staged = db.get('staged', {})
    complete = {
        r['group']: r
        for r in previous.get('rows', [])
        if r.get('group')
        and (
            r.get('state') == 'queued'
            or (r.get('state') == 'done' and all(k in staged for k in r.get('jobs', [])))
        )
    }
    rows = []
    for folder in sorted(set(by_folder) | set(loose)):
        if folder in by_folder:
            group, count = by_folder[folder]
        else:
            count, group = loose[folder]
        item = dict(
            folder=folder,
            group=group,
            count=count,
            local=folder not in by_folder,
            state='pending' if folder in by_folder else 'outside',
        )
        if previous.get('scope') == digest(cfg) and group in complete:
            item = complete[group]
        rows.append(item)
    doc = dict(scope=digest(cfg), at=int(time.time()), rows=rows)
    save(db, doc)


def state(db, p):
    from collections import Counter

    data = db.get(PLAN, {})
    rows = data.get('rows', []) if data.get('scope') == digest(db.config) else []
    page = positive(p.get('page', 1))
    cache = db.get(CACHE, {})
    visible = [{k: v for k, v in row.items() if k != 'jobs'} for row in rows[(page - 1) * 50 : page * 50]]
    return dict(
        rows=visible,
        page=page,
        total=len(rows),
        at=data.get('at'),
        cache=cache.get('at') if cache.get('scope') == digest(db.config) else None,
        counts=dict(Counter(r['state'] for r in rows)),
        revision=data.get('revision'),
    )


def save(db, plan):
    plan['revision'] = digest([plan['scope'], plan['at'], plan['rows']])
    db.put(PLAN, plan)
    db.put('mapper23_active', any(item.get('beets', {}).get('state') == 'waiting' for item in plan['rows']))


def advance(db, api, ctx, p, action):
    import care24_mapper
    plan = db.get(PLAN, {})
    if (
        plan.get('scope') != digest(db.config)
        or plan.get('revision') != p.get('revision')
        or p.get('confirm') is not True
    ):
        raise Review('Aktuelle Vorschau bestätigen')
    if action == 'cancel':
        for item in plan['rows']:
            if item.get('beets', {}).get('state') == 'waiting':
                item['beets']['state'] = 'cancelled'
        save(db, plan)
        return
    if action == 'retry':
        for item in plan['rows']:
            if item['state'] == 'failed':
                item.update(state='outside' if item.get('local') else 'pending', reason='')
                item.pop('beets', None)
        save(db, plan)
        return
    if action == 'rescan':
        music_batch.check_window(ctx)
        from music22 import LIBRARY

        row = next((x for x in plan['rows'] if x['folder'] == p.get('folder')), None)
        if not row or row.get('scan') or db.pending():
            raise Review('Ordner fehlt, ist bereits vorgemerkt oder ein Import läuft')
        if row.get('local'):
            disk_files(db.config, ctx, row['folder'], row['group'])
        elif row['group'] not in unassigned(db.config, api):
            raise Review('Zuordnung geändert. Neue Vorschau erstellen.')
        with opened(LIBRARY, relative(row['folder'], db.config['library']), directory=True):
            pass
        key = 'mapper23_rescan:' + digest([plan['scope'], row['folder'], row['group'], row['count']])
        if db.get(key):
            raise Review('Erneute Übergabe gesperrt. Den bisherigen Auftrag bei Lidarr kontrollieren.')
        api.check_idle()
        music_batch.check_window(ctx)
        db.put(key, {'state': 'sending'})
        row['scan'] = 'sending'
        save(db, plan)
        row['scan'] = send_scan(api, row['folder'])
        db.put(key, {'state': 'sent', 'id': row['scan']})
        save(db, plan)
        return
    if action == 'sync':
        pending = db.get('batch', [])
        staged = db.get('staged', {})
        for item in plan['rows']:
            if item['state'] != 'queued':
                continue
            tasks = [t for t in pending if t.get('file', {}).get('group') == item['group']]
            if tasks:
                if any(t.get('state') == 'review' for t in tasks):
                    item['reason'] = 'Stapel enthält offene Fehler'
                continue
            ids = item.get('jobs', [])
            if ids and all(
                db.get('audio-entry:' + staged.get(key, ''), {}).get('status') in ('inspected', 'sent')
                for key in ids
            ):
                item.update(state='done', reason='Kopien technisch geprüft')
            else:
                item.update(state='failed', reason='Kopien fehlen oder sind noch ungeprüft')
        save(db, plan)
        return
    music_batch.check_window(ctx)
    states = ['pending', 'outside'] if p.get('disk') is True else ['pending']
    subset = [item for item in plan['rows'] if item['state'] in states]
    if not subset:
        raise Review('Keine offenen Ordner vorhanden')
    subset = subset[: positive_limit(p.get('limit', 1))]
    groups = unassigned(db.config, api)
    if any(item.get('local') for item in subset):
        mapped = set(known(db, api, True)['paths']) | {g['folder'] for g in groups.values()}
    if p.get('beets') is True and p.get('external') is not True:
        raise Review('MusicBrainz-Abfrage ausdrücklich bestätigen')
    if p.get('beets') is True and p.get('genres') is True and p.get('lastfm') is not True:
        raise Review('Last.fm-Abfrage ausdrücklich bestätigen')
    for item in subset:
        music_batch.check_window(ctx)
        try:
            if item.get('local'):
                if item['folder'] in mapped:
                    raise Review('Lidarr-Zuordnung geändert. Neue Vorschau erstellen.')
                files = disk_files(db.config, ctx, item['folder'], item['group'])
                result = music_batch.queue(db, files, 'Ordnerprüfung', plan['scope'], 'unindexed')
            else:
                result = music_batch.unmapped(db, api, ctx, {'ids': [item['group']]}, groups=groups)
            jobs = [t['id'] for t in db.get('batch', []) if t.get('file', {}).get('group') == item['group']]
            if not jobs and result['added'] == 0:
                item.update(state='existing', reason='Bereits erfasst. Arbeitskopien kontrollieren.')
            else:
                item.update(state='queued', jobs=jobs, reason='Prüfung vorgemerkt')
                if p.get('beets') is True:
                    item['beets'] = dict(
                        state='waiting',
                        genres=p.get('genres') is True,
                        featuring=p.get('featuring') is True,
                        automatic=p.get('automatic') is True,
                        options=digest(db.get('imports23_options', OPTIONS)),
                        mapper=digest(care24_mapper.settings(db)),
                    )
        except Exception as exc:
            item.update(
                state='failed',
                reason=str(exc)[:180] if isinstance(exc, Review) else 'Ordner nicht erreichbar',
            )
        save(db, plan)


def positive_limit(n):
    if positive(n) > 20:
        raise Review('Höchstens 20 Ordner je Durchlauf')
    return n


def beet_settings(options):
    from third_party.imports import beets_step

    raw = yaml.safe_load(UPSTREAM.read_text(encoding='utf-8'))
    match = raw['match']
    overrides = beets_step.overlay_settings(
        dict(
            BEETS_MATCH_PERCENT=options['match_percent'],
            BEETS_PREFER_MEDIA=options['media'],
            BEETS_PREFER_COUNTRIES=options['countries'],
            BEETS_IGNORED_MEDIA=options.get('ignored_media', []),
            BEETS_DUPLICATE_ACTION=options.get('duplicate_action', 'skip'),
        )
    )
    prefer = overrides['match'].get('preferred', {})
    match['preferred'].update(
        countries=[re.escape(x) for x in prefer.get('countries', [])],
        media=[re.escape(x) for x in prefer.get('media', [])],
    )
    # Beets requires distance < threshold. At 100% accept only exact distance zero.
    match['strong_rec_thresh'] = overrides['match']['strong_rec_thresh'] or math.nextafter(0.0, 1.0)
    # Unlike preferred media patterns, the MusicBrainz adapter compares literal format names.
    match['ignored_media'] = list(overrides['match'].get('ignored_media', []))
    # Only independently approved plugins run, never evaluate user-supplied paths.
    config = {
        'plugins': [],
        'threaded': False,
        'per_disc_numbering': raw['per_disc_numbering'],
        'match': match,
        'import': dict(
            write=True,
            copy=False,
            move=False,
            link=False,
            resume=False,
            incremental=False,
            quiet_fallback='skip',
            duplicate_action=overrides['import']['duplicate_action'],
            timid=False,
        ),
    }
    if options.get('genres'):
        config['plugins'].append('lastgenre')
        config['lastgenre'] = dict(raw['lastgenre'], whitelist=True, force=False)
    if options.get('featuring'):
        config['plugins'].append('ftintitle')
    import care24_mapper
    return care24_mapper.overlay(config,options.get('custom'))


def run_beets(home, folder, options):
    from imports25_mapper import effective as mapper_settings
    exe = shutil.which('beet')
    if not exe:
        raise Review('Beets ist nicht installiert')
    config = home / 'config.yaml'
    import care24_mapper
    effective=mapper_settings(care24_mapper.overlay(beet_settings(options),options.get('custom'),home),options)
    config.write_text(yaml.safe_dump(effective), encoding='utf-8')
    args = [exe, '-c', str(config), '-l', str(home / 'db'), '-d', str(home), 'import', '-qC', str(folder)]
    try:
        proc = subprocess.run(
            args,
            cwd=home,
            env={
                'HOME': str(home),
                'BEETSDIR': str(home),
                'LANG': 'C.UTF-8',
                'PATH': os.environ.get('PATH', '/usr/bin:/bin'),
                'OMP_NUM_THREADS': '1',
                'OPENBLAS_NUM_THREADS': '1',
            },
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=options.get('timeout',90),
        )
    except subprocess.TimeoutExpired:
        raise Review('Beets-Zeitlimit überschritten') from None
    if proc.returncode:
        raise Review('Beets-Abgleich fehlgeschlagen')


def propose(db, api, ctx, p):
    import care24_mapper
    if p.get('external') is not True:
        raise Review('Übermittlung von Metadaten an MusicBrainz ausdrücklich bestätigen')
    if p.get('genres') is True and p.get('lastfm') is not True:
        raise Review('Übermittlung von Metadaten an Last.fm ausdrücklich bestätigen')
    selected = db.get('audio-entry:' + str(p.get('id')))
    if not selected or selected.get('parent') or selected.get('derived'):
        raise Review('Eine unveränderte Arbeitskopie auswählen')
    group = selected.get('batch', {}).get('file', {}).get('group')
    rows = [selected]
    groups = None
    if group:
        rows = [
            db.get(k) for (k,) in db.db.execute("SELECT k FROM meta WHERE k LIKE 'audio-entry:%' LIMIT 250")
        ]
        rows = [
            r
            for r in rows
            if r.get('batch', {}).get('file', {}).get('group') == group and not r.get('parent')
        ]
        if selected['batch']['source'] == 'unindexed':
            expected = disk_files(db.config, ctx, selected['batch']['file']['folder'], group)
        else:
            groups = unassigned(db.config, api)
            expected = groups.get(group, {}).get('files', [])
        if (
            len(rows) != len(expected)
            or any(r.get('derived') for r in rows)
            or len({r['batch']['file']['file_id'] for r in rows}) != len(rows)
        ):
            raise Review('Alle Titel des Ordners zuerst als unveränderte Kopien bereitstellen')
    if not 1 <= len(rows) <= min(40, db.config['max_tracks']):
        raise Review('Für die Beets-Vorschau höchstens 40 Titel auswählen')
    stage = music_metadata.stage()
    if shutil.disk_usage(stage).free < sum(r['size'] for r in rows) + 128 * 1048576:
        raise Review('Zu wenig Platz für die Beets-Vorschau')
    result = []
    with tempfile.TemporaryDirectory(prefix='mapper-', dir=stage) as tmp:
        home = Path(tmp)
        folder = home / 'album'
        folder.mkdir()
        for row in rows:
            path = music_batch.verify_row(db, api, ctx, row, groups=groups)
            if (
                copy_checked(stage, music_metadata.relative_entry(row) / path.name, folder / (row['id'] + row['ext']))
                != row['hash']
            ):
                raise Review('Arbeitskopie verändert')
        music_batch.check_window(ctx)
        options = dict(
            db.get('imports23_options', OPTIONS),
            custom=care24_mapper.settings(db),
            genres=p.get('genres') is True,
            featuring=p.get('featuring') is True,
        )
        run_beets(home, folder, options)
        if groups is not None:
            groups = unassigned(db.config, api)
            if group not in groups:
                raise Review('Lidarr-Zuordnung während des Vergleichs geändert')
        for row in rows:
            music_batch.check_window(ctx)
            path = folder / (row['id'] + row['ext'])
            statinfo = path.lstat()
            if statinfo.st_nlink != 1 or not stat.S_ISREG(statinfo.st_mode):
                raise Review('Ausgabe der Metadatenprüfung ungültig')
            after = verify_copy(path)
            before = row['proof']
            if before['pcm'] != after['pcm']:
                raise Review('Toninhalt verändert')
            ids = ['musicbrainz_albumid', 'musicbrainz_releasetrackid', 'musicbrainz_trackid']
            if any(before['tags'].get(k) and before['tags'][k] != after['tags'].get(k) for k in ids):
                raise Review('Beets schlägt eine andere Aufnahme oder Ausgabe vor')
            updates = {
                k: v
                for k, v in after['tags'].items()
                if v and before['tags'].get(k) != v and k in music_batch.EDITABLE
            }
            if updates:
                proposal = {'ids': [row['id']], 'tags': updates}
                preview = music_batch.proposal(db, api, ctx, proposal, groups=groups)
                result.append(
                    dict(
                        proposal=proposal,
                        verified=all(
                            before['tags'].get(k) and before['tags'][k] == after['tags'].get(k) for k in ids
                        ),
                        **preview,
                    )
                )
    return dict(count=len(rows), items=result)


def schedule(db, api, ctx):
    """Run at most one explicitly approved album. No write to a media directory."""
    import care24_mapper
    if db.get('mapper23_outstanding') and post_import_scan(db, api, ctx, int(time.time())):
        return True
    if not db.get('mapper23_active') or db.pending() or not ctx['media_allowed']():
        return False
    plan = db.get(PLAN, {})
    if plan.get('scope') != digest(db.config):
        db.put('mapper23_active', False)
        return False
    pending = db.get('batch', [])
    staged = db.get('staged', {})
    for row in plan['rows']:
        task = row.get('beets', {})
        if task.get('state') != 'waiting':
            continue
        if any(t.get('file', {}).get('group') == row['group'] for t in pending):
            continue
        task.update(state='asking', at=int(time.time()))
        # If interrupted, the preview must be requested again explicitly.
        save(db, plan)
        try:
            if (task.get('options') != digest(db.get('imports23_options', OPTIONS))
                    or task.get('mapper', digest(care24_mapper.OVERRIDES)) != digest(care24_mapper.settings(db))):
                raise Review('Regeln geändert. Vorschau erneut prüfen.')
            ids = [staged.get(k) for k in row.get('jobs', [])]
            if not ids or not all(ids):
                raise Review('Prüfung der Kopien unvollständig')
            report = propose(
                db,
                api,
                ctx,
                dict(
                    id=ids[0],
                    external=True,
                    genres=task['genres'],
                    lastfm=task['genres'],
                    featuring=task['featuring'],
                ),
            )
            task.update(state='preview', count=len(report['items']))
            row.update(state='done', reason='Kopien technisch geprüft')
            db.put('mapper23_candidates:' + row['group'], report)
            if task['automatic'] and report['items'] and all(i['verified'] for i in report['items']):
                music_batch.check_window(ctx)
                groups = None if row.get('local') else unassigned(db.config, api)
                # All or none of the album's changes are queued. Execution checks each source again.
                db.db.execute('SAVEPOINT mapper_approval')
                try:
                    for item in report['items']:
                        music_batch.approve(
                            db, api, ctx, dict(item['proposal'], revision=item['revision']), groups=groups
                        )
                except Exception:
                    db.db.execute('ROLLBACK TO mapper_approval')
                    raise
                finally:
                    db.db.execute('RELEASE mapper_approval')
                task['state'] = 'corrections'
        except Exception as exc:
            task.update(
                state='failed',
                reason=str(exc)[:180] if isinstance(exc, Review) else 'Prüfung nicht abgeschlossen',
            )
        save(db, plan)
        return True
    return False


def handle(db, api, ctx, action, p):
    if action in ('rescans', 'scan_status', 'scan_cancel'):
        return scan_history(db, api, action, p)
    if action == 'scan':
        scan(db, api, ctx, p)
        p = {}
    elif action in ('resume', 'rescan', 'retry', 'sync', 'cancel'):
        advance(db, api, ctx, p, action)
    elif action == 'suggestions':
        plan = db.get(PLAN, {})
        if plan.get('scope') != digest(db.config) or plan.get('revision') != p.get('revision'):
            raise Review('Aktuellen Ordnerstand laden')
        row = next((x for x in plan['rows'] if x['group'] == p.get('group')), None)
        if not row or row.get('beets', {}).get('state') not in ('preview', 'corrections'):
            raise Review('Kein Ergebnis für diesen Ordner')
        return db.get('mapper23_candidates:' + row['group'])
    elif action == 'preview':
        music_batch.check_window(ctx)
        return propose(db, api, ctx, p)
    elif action != 'state':
        raise Review('Unbekannte Mapper-Aktion')
    return state(db, p)


def send_scan(api, folder):
    cmd = api.call(
        'command',
        data=dict(name='RescanFolders', folders=[folder], filter='none', addNewArtists=False, artistIds=[]),
    )
    return positive(cmd['id'])


def reimport_verified(db, job, now):
    """Debounce only imports which the user explicitly linked to a follow-up scan."""
    target = job.get('plan', {}).get('reimport')
    if (
        not target
        or job.get('rescan23') is not True
        or job['status'] != 'verified'
        or job['config'] != digest(db.config)
        or len(job.get('receipt', {})) != 1
        or not job.get('receipt_check', {}).get('stamp')
    ):
        return
    receipt = next(iter(job['receipt'].values()))
    relative(receipt['path'], target['directory'])
    folder = str(PurePosixPath(receipt['path']).parent)
    relative(folder, db.config['library'])
    key = 'mapper23_post:' + digest([job['config'], folder])
    prior = db.get(key, {})
    if prior.get('job') == job['id'] or prior.get('state') in ('sending', 'unknown'):
        return
    state = dict(
        state='waiting',
        job=job['id'],
        scope=job['config'],
        folder=folder,
        after=now + db.config['quiet'],
        at=now,
        count=prior['count'] + 1 if prior.get('state') == 'waiting' else 1,
    )
    db.put(key, state)
    db.put('mapper23_outstanding', True)


def post_import_scan(db, api, ctx, now):
    from music22 import LIBRARY

    if (
        db.pending()
        or not ctx['media_allowed']()
        or any(item.get('state') in ('waiting', 'working') for item in db.get('batch', []))
    ):
        return False
    record = db.db.execute(
        """SELECT k FROM meta WHERE k GLOB 'mapper23_post:*' AND json_extract(v,'$.state')='waiting'
        ORDER BY json_extract(v,'$.after') LIMIT 1"""
    ).fetchone()
    if not record:
        db.put('mapper23_outstanding', False)
        return False
    key = record[0]
    state = db.get(key)
    if state['after'] > now:
        return False
    job = db.job(state['job'])
    if (
        not job
        or job['status'] != 'verified'
        or job.get('rescan23') is not True
        or state['scope'] != digest(db.config)
        or job['config'] != state['scope']
        or not job.get('plan', {}).get('reimport')
        or len(job.get('receipt', {})) != 1
    ):
        db.put(key, dict(state, state='cancelled'))
        return False
    state['after'] = now + max(300, db.config['quiet'])
    db.put(key, state)
    api.check_idle()
    music_batch.check_window(ctx)
    file = next(iter(job['receipt'].values()))
    target = job['plan']['reimport']
    folder = str(PurePosixPath(file['path']).parent)
    try:
        # Keep the original folder intact. Restrict the scan to the actual imported file's directory.
        if folder != state['folder']:
            raise Review('Anderer Zielordner')
        relative(file['path'], target['directory'])
        with opened(LIBRARY, relative(target['directory'], db.config['library']), directory=True) as fd:
            st = os.fstat(fd)
            if [st.st_dev, st.st_ino] != list(target['identity']):
                raise Review('Anderes Künstlerverzeichnis')
        with opened(LIBRARY, relative(file['path'], db.config['library'])) as fd:
            if stamp(os.fstat(fd)) != job['receipt_check']['stamp']:
                raise Review('Importierte Datei verändert')
    except (Review, OSError):
        db.put(key, dict(state, state='changed'))
        return False
    music_batch.check_window(ctx)
    db.put(key, dict(state, state='sending'))
    try:
        cmd = send_scan(api, folder)
    except Exception:
        db.put(key, dict(state, state='unknown'))
        raise
    db.put(key, dict(state, state='sent', command=cmd))
    return True


def scan_history(db, api, action, p):
    cfg = digest(db.config)
    if action != 'rescans':
        key = 'mapper23_post:' + digest([cfg, p.get('folder')])
        state = db.get(key)
        if not state or state['scope'] != cfg or digest(state) != p.get('revision'):
            raise Review('Aktuellen Auftrag laden')
        if action == 'scan_cancel':
            if state['state'] != 'waiting' or p.get('confirm') is not True:
                raise Review('Nur ausstehende Aufträge können abgebrochen werden')
            db.put(key, dict(state, state='cancelled'))
        else:
            if state['state'] != 'sent':
                raise Review('Kein offener Auftrag')
            cmd = api.get('command/' + str(positive(state['command'])))
            if (
                cmd.get('id') != state['command']
                or cmd.get('name') != 'RescanFolders'
                or ((cmd.get('body') or {}).get('folders') != [state['folder']])
            ):
                raise Review('Ordnerprüfung nicht eindeutig')
            status = cmd.get('status')
            if status in ('completed', 'failed', 'aborted', 'cancelled'):
                db.put(
                    key,
                    dict(
                        state,
                        state='completed'
                        if status == 'completed' and cmd.get('result') != 'unsuccessful'
                        else 'failed',
                    ),
                )
    rows = []
    for (key,) in db.db.execute(
        """SELECT k FROM meta WHERE k GLOB 'mapper23_post:*' AND json_extract(v,'$.scope')=?
        ORDER BY rowid DESC LIMIT 100""",
        (cfg,),
    ):
        state = db.get(key)
        rows.append(
            dict(
                folder=state['folder'],
                state=state['state'],
                count=state['count'],
                at=state['at'],
                after=state['after'],
                command=state.get('command'),
                revision=digest(state),
            )
        )
    return dict(rows=rows)
