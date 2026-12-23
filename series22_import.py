"""Receive scoped, completed imports. Never scan inbound roots for possible jobs."""
from contextlib import contextmanager, ExitStack
import hashlib
import json
import os
from pathlib import PurePosixPath
import re
import stat
import time

from series_files import components, open_dir
import series_imports as intake
import series_listenarr as n
from series22 import DEFAULTS, database, get, log, records, save
from series22_rules import binding, check_chapters, digest, render
from series22_worker import exception


def from_webhook(ctx, source, event):
    with database(ctx) as db:
        cfg = get(db, 'config', DEFAULTS)
    spec = cfg['sources'][source]
    if spec['mode'] == 'off':
        return None
    if not isinstance(event, dict):
        raise ValueError('Abschlussmeldung fehlt')
    prefix = spec['prefix'] + '/'
    canonical = '/audio-dramas/.series-import/' + source + '/'

    def translate(path):
        if not isinstance(path, str):
            raise ValueError('Dateipfad fehlt')
        if path.startswith(prefix):
            return canonical + path[len(prefix):]
        if spec['prefix'] == canonical[:-1] and path.startswith('/data' + canonical):
            return path
        # Preserve the type so intake rejects mixed roots even without the native API.
        return '/unregistered/outside' + PurePosixPath(path).suffix

    if source in ('local', 'tidarr'):
        # Tidarr is shared with the music pipeline. Never guess its category.
        if event.get('target') != 'audio-dramas' or event.get('state') != 'completed':
            return None
        files = event.get('files')
        if not isinstance(files, list) or not 1 <= len(files) <= 4000 or not event.get('requestId'):
            raise ValueError('Vollständige Dateiliste und Auftrag fehlen')
        entries = [components(f[len(prefix):]) for f in files if isinstance(f, str) and f.startswith(prefix)]
        if (len(entries) != len(files) or any(len(e) < 4 for e in entries)
                or len({tuple(e[:3]) for e in entries}) != 1):
            raise ValueError('Auftrag ist nicht auf eine Folge begrenzt')
        expected = ['/'.join(e[3:]) for e in entries if PurePosixPath(e[-1]).suffix.lower() in intake.AUDIO]
        if not expected:
            raise ValueError('Auftrag enthält keine Kapitel')
        return dict(source=source, folder='/'.join(entries[0][:3]), files=sorted(expected),
                    revision=str(event['requestId'])[:250], intake=spec['intake'])
    if source in intake.ARR and event.get('eventType') == 'Download':
        event = dict(event, bookFiles=[dict(f, path=translate(f['path'])) for f in event['bookFiles']])
    if source == 'shelfmark' and event.get('phase') == 'post_transfer':
        event = dict(event, paths={'final_paths': [translate(p) for p in event['paths']['final_paths']]})
    job = intake.from_event(source, event)
    if job and spec['prefix'] != canonical[:-1]:
        job['sender_prefix'] = spec['prefix']
    if job and spec['intake'] == 'external':
        job['intake'] = 'external'
    return job


def metadata(key, label):
    series, _, episode = label.partition('/')
    match = re.fullmatch(r'(?:Folge\s+)?([0-9]{1,6}(?:[.,+–-][0-9]{1,6})?)\s+-\s+(.+)', episode, re.I)
    return dict(id=key, series=series, title=match[2] if match else episode,
                seriesNumber=match[1] if match else None)


def checksum(fd, expected):
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_size != expected:
        raise n.Defer('Dateityp oder Länge geändert')
    hasher = hashlib.sha256()
    while block := os.read(fd, 1024*1024):
        hasher.update(block)
    return hasher.digest()


@contextmanager
def file_fd(parent, name, flags=os.O_RDONLY):
    fd = os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o644, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def verified_copy(original, stage, files):
    """Make independent, recoverable copies on the target filesystem, never overwrite."""
    for name, facts in files.items():
        parts = components(name)
        with open_dir(original, parts[:-1]) as src, open_dir(stage, parts[:-1], create=True) as dst:
            with file_fd(src, parts[-1]) as reader:
                expected = checksum(reader, facts[2])
                os.lseek(reader, 0, os.SEEK_SET)
                try:
                    with file_fd(dst, parts[-1], os.O_WRONLY | os.O_CREAT | os.O_EXCL) as writer:
                        while block := os.read(reader, 1024*1024):
                            view = memoryview(block)
                            while view:
                                view = view[os.write(writer, view):]
                        os.fsync(writer)
                        os.fsync(dst)
                except FileExistsError:
                    pass
                with file_fd(dst, parts[-1]) as copied:
                    if checksum(copied, facts[2]) != expected:
                        raise n.Defer('Prüfsumme der Arbeitskopie stimmt nicht')
    copied = intake.manifest(stage)
    if copied.keys() != files.keys():
        raise n.Defer('Unbekannte Dateien in Arbeitskopie')
    return copied


def publish(root, original, key, job, sizes, archive, row, cfg, ctx, db):
    whole = sizes is None
    def current():
        return intake.manifest(original) if whole else intake.selected_manifest(original, sizes)
    files = current()
    row['files'] = sorted(files)
    audio = {name for name in files if PurePosixPath(name).suffix.lower() in intake.AUDIO}
    row['fileCount'] = len(audio)
    if not audio or (job.get('files') is not None and audio != set(job['files'])):
        raise n.Defer('Kapitel und Abschlussmeldung stimmen nicht überein')
    if sizes and any(files[name][2] != size for name,size in sizes.items()):
        raise n.Defer('Dateigröße entspricht nicht dem Katalog')
    row['package']=digest([key, row['version'], files])
    ready = max(f[3] for f in files.values()) / 1e9 + cfg['quiet']
    if ready > time.time():
        row.update(readyAt=ready, reason='Ruhezeit vor der Veröffentlichung')
        return False
    row.pop('readyAt', None)
    if row.get('split'):
        from series22_split import publish as publish_split
        return publish_split(root,original,files,row,archive,db,ctx)
    check_chapters({name: False for name in files}, files)
    target = components(str(n.exact_path(row['target']).relative_to(n.ROOT)))
    proof = digest([target, files, row['version']])
    if row['state'] == 'approved' and proof != row.get('proof'):
        raise n.Defer('Dateien seit der Freigabe geändert')
    row['proof'] = proof
    if row['state'] != 'approved' and (row.get('decision') or
            cfg['sources'][job['source']]['mode'] == 'review'):
        row.update(state='preview', reason='Vorschau zur Sammelfreigabe')
        return False
    if get(db, 'version', 0) != row['version'] or not ctx['media_allowed']():
        raise n.Defer('Freigabe oder Wartungsfenster geändert')
    intake.exclude_from_libraries(root)
    if os.fstat(original).st_dev != os.fstat(root).st_dev or job.get('intake') == 'external':
        from series_publication import clear_stage
        with open_dir(root, ['.series-work']) as work:
            folder = 'copy-' + key
            with open_dir(work, [folder], create=True) as stage:
                copied = verified_copy(original, stage, files)
                if current() != files:
                    raise n.Defer('Quelle während der Übertragung geändert')
                if (get(db, 'version', 0) != row['version'] or
                        not (ctx['maintenance']() if row['state'] == 'approved' else ctx['media_allowed']())):
                    raise n.Defer('Freigabe oder Wartungsfenster vor Veröffentlichung geändert')
                moved = intake.publish_files(root, key, stage, target, copied, whole_folder=True, archive=archive)
                with open_dir(root, target) as final:
                    if intake.manifest(final) != copied:
                        raise n.Defer('Endprüfung der unabhängigen Kopie fehlgeschlagen')
            dirs = {str(p) for name in copied for p in PurePosixPath(name).parents if str(p) != '.'}
            clear_stage(work, folder, copied, dirs)
    else:
        moved = intake.publish_files(root, key, original, target, files, whole_folder=whole, archive=archive)
        with open_dir(root, target) as final:
            if intake.manifest(final) != files:
                raise n.Defer('Endprüfung der Hardlinks fehlgeschlagen')
    archive.mark(key, 'done')
    log(db, 'Import bestätigt', job['source'] + ' → ' + row['target'])
    row.update(state='aligned', reason='Import bestätigt')
    return moved


def dispatch(archive, db, ctx, result):
    cfg = get(db, 'config', DEFAULTS)
    version = get(db, 'version', 0)
    if os.environ.get('SERIES_RMAB_ORIGIN') and cfg['sources']['readmeabook']['mode'] != 'off':
        from series_readmeabook import completed_imports
        for job in completed_imports(archive.known):
            archive.enqueue(job)
    existing = records(db)
    with archive.connect() as conn:
        pending = list(conn.execute("""SELECT id,receipt,state,reason FROM imports WHERE state IN ('queued','conflict')
            OR (state='done' AND id IN (SELECT id FROM publications WHERE ready=2)) ORDER BY rowid"""))
    for key, raw, state, reason in pending:
        job = json.loads(raw)
        source = job['source']
        spec = cfg['sources'][source]
        if spec['mode'] == 'off':
            continue
        row = existing.get(key)
        now = int(time.time())
        if row and (row['state'] in ('conflict', 'preview', 'aligned') or
                     row['version'] == version and now < row.get('readyAt', 0)):
            continue
        if not row:
            label = job.get('target') or '/'.join(job.get('folder', '/').split('/')[1:])
            book = metadata(key, label)
            row = dict(id=key, book=book, source=source + '/' + job.get('folder', str(job.get('book_id', ''))),
                       state='pending', first=now, last=now, version=version, series=book['series'],
                       signature=key, title=book['title'] or source, target='', reason='Wartet auf Medienfenster')
            if state == 'conflict':
                exception(row, reason or 'Bestehender Importkonflikt', now)
                save(db, row)
                continue
        if not ctx['media_allowed']() or (row['state'] == 'approved' and not ctx['maintenance']()):
            save(db, row)
            continue
        if result.get('checked', 0) >= cfg['limit']:
            result['more'] = True
            break
        result['checked'] = result.get('checked', 0) + 1
        try:
            if row.get('split') and row['version']!=version:
                raise n.Defer('Aufteilungsregel geändert. Bitte Vorschau neu laden.')
            if job.get('intake', 'library') != spec['intake']:
                raise n.Defer('Eingangsordner seit Auftrag geändert')
            if source in intake.ARR | {'shelfmark'} and job.get(
                    'sender_prefix', DEFAULTS['sources'][source]['prefix']) != spec['prefix']:
                raise n.Defer('Pfad des Absenders seit Auftrag geändert')
            if row.get('decision', {}).get('mode') == 'keep':
                archive.mark(key, 'done')
                row.update(state='aligned', reason='Pfad behalten', target=row['source'])
                save(db, row)
                continue
            sizes = None
            receipt = archive.publication(key)
            cleanup = receipt and receipt[1] == 2
            if job.get('kind') == 'arr-event' and not cleanup:
                from series_arr import lookup
                folder, label, sizes = lookup(job)
                book = metadata(key, label)
                row.update(book=book, series=book['series'], title=book['title'])
            else:
                folder = job.get('folder', '')
            if not cleanup and not row.get('split'):
                if row.get('decision') and row['decision']['identity'] != binding(row['book']):
                    raise n.Defer('Katalogeintrag seit der Entscheidung geändert')
                target = str(render(row['book'], cfg, row.get('decision')))
                if any(r['id'] != key and n.identity(target) in (n.identity(r.get('source')), n.identity(r.get('target')))
                       for r in existing.values()):
                    raise n.Defer('Ziel durch einen anderen Katalogeintrag reserviert')
                row.update(version=version, target=target)
            if not (ctx['maintenance']() if row['state'] == 'approved' else ctx['media_allowed']()):
                save(db, row)
                continue
            with n.maintenance_guard(), ExitStack() as stack:
                from media_activity import record
                record('series', row['title'], 'series_import')
                flags = os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW
                root = os.open(os.environ.get('SERIES_DRAMA_MOUNT', '/audio-dramas'), flags)
                stack.callback(os.close, root)
                if cleanup:
                    from series_publication import finish_committed
                    finish_committed(root, archive, key, receipt[0])
                    row.update(state='aligned', reason='Veröffentlichung abgeschlossen')
                else:
                    parts = components(folder) if folder else []
                    if spec['intake'] == 'external':
                        base = os.open(os.environ['SERIES_INTAKE_ROOT'], flags)
                        stack.callback(os.close, base)
                    else:
                        base = stack.enter_context(open_dir(root, ['.series-import']))
                    incoming = stack.enter_context(open_dir(base, [source, *parts]))
                    if publish(root, incoming, key, job, sizes, archive, row, cfg, ctx, db):
                        result['moved'] += 1
        except (n.Defer, ValueError, OSError, KeyError, RuntimeError) as error:
            message = str(error) if isinstance(error, (n.Defer, ValueError)) else type(error).__name__
            exception(row, message[:250], now)
            archive.mark(key, 'conflict', message[:250])
        save(db, row)
    result['conflicts'] += archive.conflicts()
