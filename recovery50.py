"""Opt-in retirement of identical, positively identified music downloads.

Only regular confirmed SABnzbd imports and signed NVMe watcher jobs can
create a ticket. Never accept a file name or catalogue identity from a UI
request. The download bind remains read-only. A *single* dedicated intake
subtree has a separate write alias. Its private bin shares its filesystem.
"""

import contextlib
import hashlib
import os
import re
import secrets
import stat
import time
from pathlib import Path, PurePosixPath

import imports25
import imports25_files as fs
import music22
import music_blocks32
import music_watch45 as watch
import safety50
from music_audio import Review, digest, mounted, norm, opened, relative, stamp
from music_lidarr import Lidarr, positive
from music_orphans40 import need

KEY = 'recovery50'
WRITE = Path('/music-recovery50')
BIN = '.books-audio-trash50'
BUSY = {'moving', 'restoring', 'purging'}
DONE = {'restored', 'purged', 'dismissed'}
DEFAULT = {
    'enabled': False,
    'auto_purge': False,
    'retention_days': 30,
    'interval': 900,
    'max_files': 5,
    'max_mb': 512,
    'stop_after': 3,
}
LIMITS = {
    'retention_days': (1, 180),
    'interval': (60, 86400),
    'max_files': (1, 25),
    'max_mb': (1, 4096),
    'stop_after': (1, 5),
}
MAX_TICKETS = 1000
SHA = re.compile(r'[a-f0-9]{64}')


def _state(db):
    return db.get(
        KEY,
        {
            'settings': DEFAULT.copy(),
            'rows': {},
            'errors': 0,
            'paused': False,
            'reason': '',
            'next': 0,
            'skipped': 0,
        },
    )


def _put(db, s):
    # Never evict a live or interrupted ticket, even after its expiry.
    closed = sorted((r['updated'], k) for k, r in s['rows'].items() if r['state'] in DONE)
    for _, k in closed[:-100]:
        del s['rows'][k]
    db.put(KEY, s)


def _scope():
    raw = os.getenv('BA_RECOVERY50_SCOPE', '')
    root = relative('/' + raw, '/')
    need(
        str(root) == raw and all(not p.startswith('.') for p in root.parts),
        'Eigenen Download-Unterordner im Stack angeben',
    )
    return root


def _binding(db, *, return_only=False):
    profile = db.get(watch.KEY, {})
    if return_only:
        # A save in the watcher generates a new nonce, even if all the
        # settings (including the credentials and permissions) are identical.
        # Only a manual return, after re-authorisation, can ignore this nonce.
        profile = {k: v for k, v in profile.items() if k != 'generation'}
    return digest([db.config, db.get('clients', {}), profile, os.getenv('BA_RECOVERY50_SCOPE', '')])


def _rev(db, s):
    return digest([s.get('revision'), s['settings'], s['paused'], _binding(db)])


def _armed(db):
    watch._armed(db)
    need(
        not db.pending() and not db.get('imports25.run') and not db.get('error'),
        'Offene Importe, Warteschlange oder Wartung zuerst klären',
    )
    need(
        not db.db.execute(
            "SELECT 1 FROM jobs WHERE status IN ('preparing','trial','approved','new','retry') LIMIT 1"
        ).fetchone(),
        'Vorgemerkte Importe zuerst abschließen',
    )


def _exclusive(db):
    cfg = imports25.settings(db)
    scope = PurePosixPath(db.config['inbox']) / _scope()
    watch._safe(db, scope)
    other = [*cfg['watch'], cfg['trash'], cfg['handoff'], cfg['blackhole'], cfg['failed']]
    need(
        not cfg['move_verified'] and not any(fs.overlap(norm(scope), norm(p)) for p in other if p),
        'Keine doppelte Eingangspflege im freigegebenen Ordner zulässig',
    )


def _root():
    root = mounted(music22.DOWNLOADS)
    scope = _scope()
    need(
        WRITE.is_absolute() and not WRITE.is_symlink() and WRITE.resolve(strict=True) == WRITE,
        'Getrennter Schreibmount fehlt',
    )
    with fs.directory(root, scope) as ro, fs.directory(WRITE, Path()) as rw:
        a, b = os.fstat(ro), os.fstat(rw)
        need(
            os.path.samestat(a, b)
            and os.fstatvfs(ro).f_flag & os.ST_RDONLY
            and not os.fstatvfs(rw).f_flag & os.ST_RDONLY,
            'Lesemount und Schreibmount zeigen nicht auf denselben freigegebenen Unterordner',
        )
        return [b.st_dev, b.st_ino]


@contextlib.contextmanager
def _trash(root, *, create=False):
    with fs.directory(WRITE, Path()) as fd:
        need(stamp(os.fstat(fd))[:2] == root, 'Schreibmount geändert')
        if create:
            try:
                os.mkdir(BIN, 0o700, dir_fd=fd)
                os.fsync(fd)
            except FileExistsError:
                pass
        with fs.directory(WRITE, Path(BIN)) as trash:
            st = os.fstat(trash)
            need(
                st.st_uid == os.geteuid() and stat.S_IMODE(st.st_mode) == 0o700 and st.st_dev == root[0],
                'Privater Papierkorb mit Modus 0700 erforderlich',
            )
            yield trash


def _storage(create=False):
    root = _root()
    with _trash(root, create=create) as fd:
        return [root, stamp(os.fstat(fd))[:2]]


def _new_inbox(db, s):
    """Pre-authorize a fresh, empty scope. No import or ticket can be inherited."""
    watch._armed(db)
    need(
        not s.get('storage') and not s['rows'] and not s['paused'] and not s['settings']['enabled']
        and not db.pending() and not db.get('imports25.run') and not db.get('error')
        and not db.db.execute(
            "SELECT 1 FROM jobs WHERE status IN ('preparing','trial','approved','retry') LIMIT 1"
        ).fetchone(),
        'Erste Freigabe erfordert einen neuen Papierkorb ohne laufende Übertragung',
    )
    _exclusive(db)
    root = _root()
    with fs.directory(WRITE, Path()) as fd:
        with os.scandir(fd) as entries:
            need(stamp(os.fstat(fd))[:2] == root and next(entries, None) is None,
                 'Nur einen neuen, leeren Musikeingang vormerken')


def _settings(db, s, p):
    cfg = p.get('settings')
    need(
        p.get('revision') == _rev(db, s)
        and type(cfg) is dict
        and cfg.keys() == DEFAULT.keys()
        and all(type(cfg[k]) is type(v) for k, v in DEFAULT.items())
        and all(lo <= cfg[k] <= hi for k, (lo, hi) in LIMITS.items()),
        'Einstellungen erneut prüfen',
    )
    deferred = cfg['enabled'] and p.get('wait_for_idle') is True
    if cfg['enabled']:
        need(
            p.get('confirm') == ('ENDGÜLTIG LÖSCHEN' if cfg['auto_purge'] else 'PAPIERKORB'),
            'Eigene Freigabe für diese Aktion erforderlich',
        )
        if deferred:
            _new_inbox(db, s)
        else:
            _armed(db)
        need(
            not any(r['state'] in BUSY or r['state'] == 'absent' for r in s['rows'].values()),
            'Unterbrochene Verschiebung zuerst prüfen',
        )
        _exclusive(db)
        storage = _storage(create=True)
        if any(r['state'] not in DONE for r in s['rows'].values()):
            need(
                s.get('storage') == storage and s.get('scope') == str(_scope()),
                'Vor einem Mountwechsel alte Einträge zuerst bearbeiten',
            )
        if not s['settings']['enabled']:
            s['since'] = int(time.time())
        s.update(
            binding=_binding(db),
            scope=str(_scope()),
            storage=storage,
            errors=0,
            reason='',
            paused=False,
            next=0,
        )
        for r in s['rows'].values():
            if r['state'] == 'pending' and r['binding'] != s['binding']:
                r.update(
                    state='held', was='pending', reason='Eingangsprofil geändert. Vormerkung zurückziehen.'
                )
    else:
        need(not cfg['auto_purge'], 'Automatisches Leeren deaktivieren')
    s.update(wait_for_idle=deferred, settings=cfg.copy(), revision=secrets.token_hex(16))
    _put(db, s)


def _facts(db, job):
    """Derive each immutable ticket only from the verified job ledger."""
    cfg = db.config
    body = job['body']
    need(
        job['status'] == 'verified'
        and SHA.fullmatch(job['id'])
        and job['config'] == digest(cfg)
        and job.get('command')
        and not any(job.get(k) for k in ('undo_for', 'rollback', 'backups', 'manifest40'))
        and body['importMode'] == 'copy'
        and body['replaceExistingFiles'] is False
        and not job['plan'].get('issues'),
        'Kein unveränderter Lückenimport',
    )
    row = job['row']
    monitor = job.get('monitor45')
    if monitor:
        record = job['recovery_source50']
        folder = relative('/' + record['rel'], '/')
        need(
            job.get('verified40') and job.get('monitor_generation') and row['downloadId'] == job['id'],
            'Kein vollständiger Wächterbeleg',
        )
    else:
        need(
            music22.ready(cfg, row)
            and job['id'] == music22.identity(cfg, row)
            and row['protocol'] == 'usenet'
            and job.get('input_snapshot')
            and isinstance(row['downloadId'], str)
            and row['downloadId'].strip()
            and not row['downloadId'].casefold().startswith(('tidarr_nzo_', 'listenarr_tidarr_'))
            and cfg['category'].strip() not in ('', '*')
            and cfg.get('source_profile', {}).get('kind', 'sabnzbd') == 'sabnzbd',
            'Nur bestätigte SABnzbd-Downloads zulässig',
        )
        folder = music22.folder_of(row, cfg)
        need(all(norm(part) != 'tidarr' for part in folder.parts), 'Tidarr verlangt einen eigenen Musikbeleg')
    actions = job['plan']['actions']
    evidence = job['evidence']
    need(
        0 < len(evidence) == len(job['receipt']) == len(actions) == len(body['files']) <= 500,
        'Belege unvollständig',
    )
    by_track = {ev['track']: ev for ev in evidence}
    need(len(by_track) == len(evidence), 'Doppelte Trackkennung')
    found = set()
    tickets = []
    for action, sent in zip(actions, body['files'], strict=True):
        tid = positive(action['track'])
        ev = by_track.pop(tid)
        dest = job['receipt'][str(tid)]
        need(
            not action.get('old_id')
            and not action.get('old')
            and sent.get('trackIds') == [tid]
            and sent.get('albumId') == positive(row['albumId'])
            and sent.get('artistId') == positive(row['artistId'])
            and sent.get('albumReleaseId') == positive(job['plan']['release'])
            and sent.get('disableReleaseSwitching') is True
            and 'downloadId' not in sent
            and relative(sent['path'], cfg['stage']) == PurePosixPath(job['work']) / ev['path'],
            'Abweichender Importbeleg',
        )
        if monitor:
            rel = relative('/' + ev['source40'], '/')
            signature = record['files'][str(rel)]
            need(
                rel.is_relative_to(folder) and ev.get('target40') and ev.get('recording40'),
                'Unbestätigte Eingangskopie',
            )
        else:
            rel = folder / relative('/' + action['file'], '/')
            signature = ev['stamp50']
            need(action['file'] in job['input_files'], 'Eingang nicht bestätigt')
        target = relative(dest['path'], cfg['library'])
        need(str(rel) not in found, 'Mehrfach zugeordnete Quelle')
        found.add(str(rel))
        if (
            ev['copy'] != ev['original']
            or ev.get('target40', ev['copy']) != ev['original']
            or not SHA.fullmatch(ev['original'])
            or not SHA.fullmatch(ev['pcm'])
            or not rel.is_relative_to(_scope())
            or rel == _scope()
            or any(p.startswith('.') for p in rel.parts)
            or rel.suffix.lower() not in ('.flac', '.mp3')
            or rel.suffix.lower() != target.suffix.lower()
            or len(signature) != 6
            or any(type(v) is not int for v in signature)
            or signature[-1] != 1
            or not 0 < signature[2] <= 2**31
        ):
            continue
        tickets.append(
            {
                'job': job['id'],
                'track': tid,
                'album': row['albumId'],
                'folder': str(folder),
                'source': str(rel),
                'stamp': signature,
                'sha': ev['original'],
                'target': str(target),
                'file': positive(dest['id']),
                'release': job['plan']['release'],
                'recording': ev.get('recording40') or action['tags'].get('musicbrainz_trackid'),
            }
        )
    return tickets


def verified(db, job, now):
    """Queue only new receipts. No filesystem, network or audio work in this hook."""
    s = _state(db)
    if not s['settings']['enabled'] or s.get('wait_for_idle') or s['paused'] or job.get('sent_at', 0) < s.get('since', now):
        return
    if _binding(db) != s.get('binding'):
        s.update(paused=True, reason='Musikprofil geändert. Papierkorb neu bestätigen.')
        return _put(db, s)
    try:
        tickets = _facts(db, job)
    except (ValueError, TypeError, KeyError, AttributeError, IndexError):
        tickets = []
    s['skipped'] += max(0, len(job.get('evidence') or []) - len(tickets))
    return_scope = _binding(db, return_only=True)
    for fact in tickets:
        key = digest([job['id'], fact['track']])
        if key in s['rows']:
            continue
        if sum(r['state'] not in DONE for r in s['rows'].values()) >= MAX_TICKETS:
            s.update(paused=True, reason='Papierkorb voll. Einträge prüfen.')
            break
        s['rows'][key] = {
            'id': key,
            'state': 'pending',
            'fact': fact,
            'created': now,
            'updated': now,
            'binding': s['binding'],
            'return_scope': return_scope,
            'reason': '',
            'token': secrets.token_hex(16) + '.bin',
        }
    _put(db, s)


def _idle(db, api, ctx, r, job, *, moving, restoring):
    """Live ownership and activity checks before each mutation, including undo."""
    _armed(db)
    music22.require_window(ctx)
    cfg = db.config
    fact = r['fact']
    folder = relative('/' + fact['folder'], '/')
    base = PurePosixPath(cfg['inbox'])
    remote = base / folder
    path = base / fact['source']
    _exclusive(db)
    watch._safe(db, path)
    from imports24 import guard
    from music_recovery import album_open

    album_open(db, fact['album'])
    library_path = str(PurePosixPath(cfg['library']) / fact['target'])
    music_blocks32.guard_path(db, library_path)
    need(
        not guard(cfg, library_path) and fact['album'] not in music_blocks32.reserved(db),
        'Geschützte Zieldatei oder Albumsperre aktiv',
    )
    queue, protected, _, _ = imports25.protect(db, ctx, imports25.settings(db), api, int(time.time()))
    need(
        not any(
            fs.overlap(norm(path), norm(v))
            or fs.overlap(norm(remote), norm(v))
            or fs.overlap(norm(library_path), norm(v))
            for v in protected
        ),
        'Eingang belegt oder geschützt',
    )
    source = job.get('recovery_source50', {}).get('source') or job['row']['downloadId']
    for q in queue:
        need(
            q.get('outputPath')
            and relative(q['outputPath'], '/')
            and str(q.get('albumId')) != str(fact['album'])
            and norm(q.get('downloadId')) != norm(source),
            'Lidarr-Auftrag oder unklarer Pfad',
        )
    if job.get('monitor45'):
        profile = db.get(watch.KEY, {})
        profiles = [p for p in profile.get('profiles', []) if watch._state_key(p) == job['monitor45']]
        need(
            len(profiles) == 1
            and (
                profile['generation'] == job['monitor_generation']
                or restoring
                and r.get('return_scope') == _binding(db, return_only=True)
            )
            and profile['scope'] == watch._environment(db),
            'Eingangsprofil geändert',
        )
        p = profiles[0]
        need(p['enabled'] and p['auto'] and remote.is_relative_to(p['folder']), 'Eingang nicht aktiv')
        if p['kind'] != 'folder':
            from music_watch_sources45 import candidates

            need(
                p['kind'] in ('sab', 'tidarr')
                and [i for name, i in candidates(db, ctx, p) if name == folder] == [source],
                'Downloadabschluss nicht mehr eindeutig',
            )
        else:
            need(remote.parent == PurePosixPath(p['folder']), 'Kein exklusiver Eingang')
        if moving:
            _, files = watch._snapshot(db, p, folder)
            need(files.get(fact['source']) == fact['stamp'], 'Quelle geändert oder aktiv')
    else:
        from music_watch_sources45 import _book_sab, _book_state

        need(norm(source) not in _book_sab(_book_state(ctx)), 'Reservierter Buchauftrag')
        if cfg.get('source'):
            from music_clients import require_complete

            require_complete(cfg, ctx, cfg['source_profile'], job['row'])
        else:
            api.active_sab(job['row'])
        if moving:
            from music_audio import inventory

            items = inventory(music22.DOWNLOADS, folder, cfg)
            need(items.get(str(path.relative_to(remote))) == fact['stamp'], 'Eingang geändert')
    api.check_idle()
    music22.require_window(ctx)


def _target(api, job, fact):
    """A completed command alone is insufficient. Verify the live track-to-file relation."""
    album, release, tracks, files = api.album(job['row'])
    target = [t for t in tracks if t['id'] == fact['track']]
    row = [f for f in files if f['id'] == fact['file']]
    need(
        len(target) == len(row) == 1
        and album['id'] == fact['album']
        and album['artistId'] == job['row']['artistId']
        and release['id'] == fact['release']
        and release['monitored'] is True
        and target[0].get('hasFile') is True
        and target[0]['trackFileId'] == fact['file']
        and (not fact['recording'] or target[0]['foreignRecordingId'] == fact['recording'])
        and row[0]['path'] == job['receipt'][str(fact['track'])]['path']
        and row[0]['size'] == fact['stamp'][2]
        and sum(t.get('trackFileId') == fact['file'] for t in tracks) == 1,
        'Lidarr-Zielbelegung hat sich geändert',
    )


def _hash(fd, ctx):
    signature = stamp(os.fstat(fd))
    result = hashlib.sha256()
    remaining = signature[2]
    while remaining:
        music22.require_window(ctx)
        block = os.read(fd, min(remaining, 4 * 1024**2))
        need(block, 'Verkürzte Datei')
        remaining -= len(block)
        result.update(block)
    need(not os.read(fd, 1) and stamp(os.fstat(fd)) == signature, 'Datei während Prüfung geändert')
    return result.hexdigest()


def _stat(fd, name):
    return stamp(os.stat(name, dir_fd=fd, follow_symlinks=False))


def _open(stack, parent, name):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    stack.callback(os.close, fd)
    st = os.fstat(fd)
    need(
        stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_dev == os.fstat(parent).st_dev,
        'Datei verknüpft oder fremdes Dateisystem',
    )
    return fd, stamp(st)


def _absent(parent, name):
    try:
        _stat(parent, name)
    except FileNotFoundError:
        return True
    return False


def _same(before, after):
    # A same-device atomic rename changes ctime only.
    return before[:4] + before[5:] == after[:4] + after[5:]


def _parent(root, local, fd):
    need(
        fs.ensure(WRITE, local.parent)[:2] == stamp(os.fstat(fd))[:2]
        and fs.ensure(music22.DOWNLOADS, (_scope() / local).parent)[:2] == stamp(os.fstat(fd))[:2]
        and _root() == root,
        'Zielordner ausgetauscht',
    )


def _mutate(db, api, ctx, s, r, op):
    fact = r['fact']
    job = db.job(fact['job'])
    restoring = op == 'restoring'
    need(
        job
        and _binding(db) == s['binding']
        and (
            r['binding'] == s['binding']
            or restoring
            and r.get('return_scope') == _binding(db, return_only=True)
        )
        and fact in _facts(db, job),
        'Beleg oder Musikprofil geändert',
    )
    moving = op == 'moving'
    need(not (moving and job.get('purged')), 'Arbeitskopien bereits abgelaufen')
    need(r['state'] == ('pending' if moving else 'stored') and op in BUSY, 'Status der Datei erneut prüfen')
    now = int(time.time())
    if not moving and not restoring:
        need(
            now >= r['until'] and now - r['moved'] >= 86400 * s['settings']['retention_days'],
            'Aufbewahrungsfrist läuft noch',
        )
    need(_storage() == s['storage'], 'Falscher Schreibmount oder Papierkorb')
    root, bin_id = s['storage']
    rel = relative('/' + fact['source'], '/')
    local = rel.relative_to(_scope())
    token = r['token']
    need(re.fullmatch(r'[a-f0-9]{32}\.bin', token), 'Ungültige Papierkorbkennung')
    _idle(db, api, ctx, r, job, moving=moving, restoring=restoring)
    safety50.library(db, ctx)
    with contextlib.ExitStack() as stack:
        parent = stack.enter_context(fs.directory(WRITE, local.parent))
        trash = stack.enter_context(_trash(root))
        parent_id = stamp(os.fstat(parent))[:2]
        need(
            stamp(os.fstat(trash))[:2] == bin_id and (moving or parent_id == r['parent']),
            'Ursprungsordner oder Papierkorb verändert',
        )
        src, srcname = (parent, local.name) if moving else (trash, token)
        dest, destname = (trash, token) if moving else (parent, local.name)
        fd, before = _open(stack, src, srcname)
        need(
            before == (fact['stamp'] if moving else r['stored'])
            and _absent(dest, destname)
            and _hash(fd, ctx) == fact['sha'],
            'Quelle geändert oder Ziel belegt',
        )
        if not restoring:
            if moving:
                need(api.verify(job), 'Importhistorie nicht bestätigt')
            _target(api, job, fact)
            lib = stack.enter_context(opened(music22.LIBRARY, fact['target']))
            libst = stamp(os.fstat(lib))
            need(
                libst[:2] != before[:2]
                and libst[2] == before[2]
                and libst[-1] == 1
                and _hash(lib, ctx) == fact['sha'],
                'Bibliotheksdatei nicht unabhängig und bytegleich',
            )
        _idle(db, api, ctx, r, job, moving=moving, restoring=restoring)
        if not restoring:
            _target(api, job, fact)
            with opened(music22.LIBRARY, fact['target']) as live:
                need(libst == stamp(os.fstat(live)) == stamp(os.fstat(lib)), 'Zieldatei ausgetauscht')
        _parent(root, local, parent)
        music22.require_window(ctx)
        r.update(state=op, updated=now, parent=parent_id, reason='')
        if moving:
            r.update(moved=now, until=now + 86400 * s['settings']['retention_days'])
        if restoring:
            r['preserve'] = True
        _put(db, s)
        # The intent survives a power failure, never repeat a destructive
        # operation just because the final receipt is missing.
        music22.require_window(ctx)
        _parent(root, local, parent)
        if not restoring:
            with opened(music22.LIBRARY, fact['target']) as live:
                need(
                    libst == stamp(os.fstat(live)) == stamp(os.fstat(lib)),
                    'Zieldatei vor Änderung ausgetauscht',
                )
        need(
            _storage() == s['storage']
            and stamp(os.fstat(fd)) == _stat(src, srcname) == before
            and _absent(dest, destname),
            'Dateien unmittelbar vor Änderung ausgetauscht',
        )
        if op == 'purging':
            os.unlink(srcname, dir_fd=src)
            os.fsync(src)
            need(_absent(src, srcname) and os.fstat(fd).st_nlink == 0, 'Löschbeleg fehlt')
            state = 'purged'
        else:
            fs.exclusive(src, srcname, dest, destname)
            os.fsync(src)
            os.fsync(dest)
            after = stamp(os.fstat(fd))
            need(
                _absent(src, srcname) and after == _stat(dest, destname) and _same(before, after),
                'Verschiebung nicht bestätigt',
            )
            state = 'restored' if restoring else 'stored'
            if moving:
                r['stored'] = after
        r.update(state=state, updated=int(time.time()))
        s['errors'] = 0
        if not s['paused']:
            s['reason'] = ''
        try:
            _put(db, s)
        except Exception:
            r['state'] = op
            raise
    _record(ctx, r)


def _record(ctx, r):
    try:
        import media48

        fact = r['fact']
        media48.record(
            ctx,
            'music',
            'recovery50',
            r['id'],
            path=fact['source'],
            checksum=fact['sha'],
            repair={'operation': r['state'], 'at': r['updated']},
            confirmed=True,
        )
    except Exception:  # noqa: BLE001 - supplementary index must never cause a retry
        # The local receipt is authoritative even when the optional index is unavailable.
        return


def _notify(ctx, text):
    if ctx.get('notify'):
        with contextlib.suppress(Exception):
            ctx['notify']('recovery50', text, 'critical')


def _failure(db, ctx, s, r, op, exc):
    # Transport exceptions can contain authentication details.
    reason = (
        str(exc)[:180]
        if isinstance(exc, Review)
        else 'Prüfung nicht abgeschlossen (' + type(exc).__name__ + ')'
    )
    if r['state'] not in BUSY:
        r.update(state='held', was='pending' if op == 'moving' else 'stored')
    if op == 'restoring':
        r['preserve'] = True
    r.update(reason=reason, updated=int(time.time()))
    s['errors'] += 1
    s['reason'] = reason
    if r['state'] in BUSY or s['errors'] >= s['settings']['stop_after']:
        s['paused'] = True
    _put(db, s)
    if s['paused']:
        _notify(ctx, 'Musik-Papierkorb pausiert. Unter Wiederherstellung prüfen.')


def _until(s, r):
    return max(r.get('until', 0), r.get('moved', 0) + 86400 * s['settings']['retention_days'])


def tick(db, api, ctx, now):
    """Idle worker only. One bounded batch. No polling of idle media roots."""
    s = _state(db)
    cfg = s['settings']
    if not cfg['enabled'] or s['paused'] or now < s['next']:
        return False
    if not ctx['media_allowed']() or db.pending() or db.get('imports25.run') or db.get('error'):
        return False
    if _binding(db) != s['binding'] or any(
        r['state'] in BUSY or r['state'] == 'absent' for r in s['rows'].values()
    ):
        s.update(paused=True, reason='Profiländerung oder unterbrochene Aktion prüfen')
        _put(db, s)
        _notify(ctx, 'Musik-Papierkorb pausiert. Profil oder unterbrochene Aktion prüfen.')
        return False
    if s.get('wait_for_idle'):
        # The same guard as immediate activation runs before accepting
        # any evidence, followed by a fresh mount and binding check.
        if db.db.execute(
            "SELECT 1 FROM jobs WHERE status IN ('preparing','trial','approved','new','retry') LIMIT 1"
        ).fetchone():
            return False
        try:
            _armed(db)
            _exclusive(db)
            need(not s['rows'] and s['scope'] == str(_scope()) and s['storage'] == _storage(),
                 'Eingang vor dem ersten Leerlauf geändert')
        except (OSError, ValueError):
            s.update(paused=True, reason='Eingang oder Freigabe vor dem ersten Leerlauf prüfen')
            _put(db, s)
            _notify(ctx, 'Musik-Papierkorb pausiert. Eingangsprofil erneut prüfen.')
            return False
        s.update(wait_for_idle=False, since=now + 1, revision=secrets.token_hex(16))
        _put(db, s)
        return True
    todo = [
        r
        for r in s['rows'].values()
        if r['state'] == 'pending'
        or cfg['auto_purge']
        and not r.get('preserve')
        and r['binding'] == s['binding']
        and r['state'] == 'stored'
        and _until(s, r) <= now
    ]
    if not todo:
        return False
    # Moving eligible sources takes precedence over expired copies only by age.
    s['next'] = now + cfg['interval']
    _put(db, s)
    budget = cfg['max_mb'] * 1048576
    for r in sorted(todo, key=lambda e: e['updated'])[: cfg['max_files']]:
        size = r['fact']['stamp'][2]
        if s['paused'] or not ctx['media_allowed']() or size > budget and size <= cfg['max_mb'] * 1048576:
            break
        op = 'moving' if r['state'] == 'pending' else 'purging'
        try:
            need(size <= budget, 'Über dem eingestellten Größenlimit')
            budget -= size
            _mutate(db, api, ctx, s, r, op)
        except Exception as exc:  # noqa: BLE001 - record failures including transport and filesystem errors
            _failure(db, ctx, s, r, op, exc)
    return True


def _recheck(db, ctx, s, r):
    """A read-only filesystem reconciliation after a crash. Never replay a move or unlink."""
    music22.require_window(ctx)
    need(
        r['state'] in BUSY and s['scope'] == str(_scope()) and _storage() == s['storage'],
        'Nur unterbrochene Aktionen auf dem ursprünglichen Datenträger prüfen',
    )
    fact = r['fact']
    local = relative('/' + fact['source'], '/').relative_to(_scope())
    token = r['token']
    need(re.fullmatch(r'[a-f0-9]{32}\.bin', token), 'Ungültige Papierkorbkennung')
    with contextlib.ExitStack() as stack:
        src = stack.enter_context(fs.directory(WRITE, local.parent))
        trash = stack.enter_context(_trash(s['storage'][0]))
        need(
            stamp(os.fstat(src))[:2] == r['parent'] and stamp(os.fstat(trash))[:2] == s['storage'][1],
            'Ordner ausgetauscht',
        )
        at_source = not _absent(src, local.name)
        in_trash = not _absent(trash, token)
        if r['state'] == 'purging' and not at_source and not in_trash:
            # Absence is not a successful deletion receipt. Never claim one.
            r.update(state='absent', reason='Beide Pfade fehlen. Löschung nicht belegt.')
        else:
            need(at_source != in_trash, 'Dateistand nicht eindeutig. Manuell prüfen.')
            folder, name = (src, local.name) if at_source else (trash, token)
            fd, before = _open(stack, folder, name)
            need(
                _same(fact['stamp'], before)
                and _hash(fd, ctx) == fact['sha']
                and _stat(folder, name) == before,
                'Unbestätigte Datei. Manuell prüfen.',
            )
            if in_trash:
                r.update(state='stored', stored=before, reason='')
            elif r['state'] == 'restoring':
                r.update(state='restored', reason='')
            else:
                r.update(state='dismissed', reason='Quelle vorhanden. Keine Wiederholung.')
    r['updated'] = int(time.time())
    _put(db, s)
    if r['state'] in ('stored', 'restored'):
        _record(ctx, r)


def _summary(db, s, now):
    rows = list(s['rows'].values())
    busy = sum(r['state'] in BUSY or r['state'] == 'absent' for r in rows)
    stale = s['settings']['enabled'] and s.get('binding') != _binding(db)
    paused = s['paused'] or bool(busy) or stale
    return {
        'enabled': s['settings']['enabled'],
        'wait_for_idle': bool(s.get('wait_for_idle')),
        'paused': paused,
        'critical': busy or int(paused),
        'held': sum(
            r['state'] == 'held' or r['state'] == 'stored' and r['binding'] != s['binding'] for r in rows
        ),
        'pending': sum(r['state'] == 'pending' for r in rows),
        'trashed': sum(r['state'] == 'stored' or r['state'] == 'held' and r['was'] == 'stored' for r in rows),
        'due': sum(
            r['state'] == 'stored' and r['binding'] == s['binding'] and _until(s, r) <= now for r in rows
        ),
        'errors': s['errors'],
        'reason': 'Musikprofil geändert' if stale else s['reason'],
    }


def summary(db):
    """No disk probes or network calls for the central activity dashboard."""
    return _summary(db, _state(db), int(time.time()))


def _rollback_offers(db, now):
    for job in db.jobs("status='verified' AND json_extract(data,'$.backups') IS NOT NULL", limit=200):
        if (
            job.get('backups')
            and job.get('receipt')
            and not job.get('purged')
            and not job.get('undo_for')
            and not job.get('rollback')
            and job.get('expires', 0) > now
            and job['config'] == digest(db.config)
        ):
            yield {
                'id': job['id'],
                'signature': digest(job),
                'name': job['row']['title'][:140],
                'count': len(job['backups']),
                'until': job['expires'],
            }


def _status(db, offset=0):
    import imports25_mapper

    s = _state(db)
    now = int(time.time())
    public = []
    need(type(offset) is int and 0 <= offset <= MAX_TICKETS + 100, 'Ungültige Seite')
    rows = sorted(
        s['rows'].values(),
        key=lambda x: (
            x['state'] not in BUSY and x['state'] != 'absent',
            x['state'] in DONE,
            -x['updated'],
            x['id'],
        ),
    )
    for r in rows[offset : offset + 25]:
        fact = r['fact']
        stale = r['binding'] != s['binding'] and r['state'] == 'stored'
        public.append(
            {
                'id': r['id'],
                'signature': digest(r),
                'name': fact['source'],
                'track': fact['track'],
                'updated': r['updated'],
                'state': r['state'],
                'reason': 'Eingangsprofil geändert. Nur Rückgabe im ursprünglichen Profil möglich.'
                if stale
                else r['reason'],
                'size': fact['stamp'][2],
                'until': _until(s, r) if r.get('moved') else 0,
                'was': r.get('was'),
                'preserve': r.get('preserve', False),
                'due': not stale and r['state'] == 'stored' and _until(s, r) <= now,
            }
        )
    try:
        scope = str(_scope())
        ready = _storage() == s['storage'] if s.get('storage') else bool(_root())
    except (OSError, ValueError):
        scope = os.getenv('BA_RECOVERY50_SCOPE', '')
        ready = False
    return {
        'settings': s['settings'],
        'scope': scope,
        'can_defer': not s.get('storage') and not s['rows'] and not s['paused'],
        'mounted': ready,
        'revision': _rev(db, s),
        'summary': _summary(db, s, now),
        'next': s['next'],
        'skipped': s['skipped'],
        'rows': public,
        'offset': offset,
        'total': len(rows),
        'upgrades': list(_rollback_offers(db, now)),
        'metadata': [x for x in imports25_mapper.backups(db)['items'] if not x.get('restored')],
    }


def _undo(db, api, ctx, action, p):
    import imports25_mapper
    import music_recovery

    _armed(db)
    music22.require_window(ctx)
    safety50.library(db, ctx)
    if action == 'rollback':
        job = db.job(p['id'])
        need(
            job
            and digest(job) == p.get('signature')
            and not job.get('undo_for')
            and not job.get('rollback')
            and not any(q.get('albumId') == job['row']['albumId'] for q in api.queue()),
            'Keine aktuelle Rücknahmekopie oder Album belegt',
        )
        music_recovery.rollback(db, api, ctx, job, {'revision': job['plan']['revision']})
    else:
        imports25_mapper.restore(db, api, ctx, {'id': p['id'], 'proof': p.get('signature'), 'confirm': True})


def handle(action, p, ctx):
    """All writes go through the existing mutex, authenticated module and server-generated proofs."""
    with music22.database(ctx, write=action != 'status') as db:
        if action == 'status':
            return _status(db, p.get('offset', 0))
        s = _state(db)
        if action == 'configure':
            try:
                _settings(db, s, p)
            except OSError:
                raise Review('Schreibmount oder privater Papierkorb fehlt') from None
        else:
            need(
                (p.get('confirm') == 'ENDGÜLTIG LÖSCHEN' if action == 'purge' else p.get('confirm') is True)
                and isinstance(p.get('id'), str)
                and len(p['id']) <= 80,
                'Aktion ausdrücklich bestätigen',
            )
            api = Lidarr(db.config, ctx)
            if action in ('rollback', 'metadata'):
                _undo(db, api, ctx, action, p)
            else:
                r = s['rows'].get(p['id'])
                need(r and p.get('signature') == digest(r), 'Liste neu laden. Dateistand geändert.')
                if action == 'recheck':
                    _recheck(db, ctx, s, r)
                elif action == 'dismiss':
                    need(
                        r['state'] in ('pending', 'absent') or r['state'] == 'held' and r['was'] == 'pending',
                        'Nur offene Vormerkungen können zurückgezogen werden',
                    )
                    r.update(state='dismissed', updated=int(time.time()))
                    _put(db, s)
                elif action == 'retry':
                    need(r['state'] == 'held', 'Nur zurückgestellte Einträge erneut zulassen')
                    r.update(state=r.pop('was'), reason='', updated=int(time.time()))
                    _put(db, s)
                elif action in ('restore', 'purge'):
                    need(r['state'] == 'stored', 'Nur bestätigte Papierkorbeinträge sind zulässig')
                    if action == 'purge':
                        need(
                            s['settings']['enabled']
                            and r['binding'] == s['binding']
                            and not _summary(db, s, int(time.time()))['paused']
                            and int(time.time()) >= _until(s, r),
                            'Frist läuft oder Papierkorb pausiert',
                        )
                    op = 'restoring' if action == 'restore' else 'purging'
                    try:
                        _mutate(db, api, ctx, s, r, op)
                    except Exception as exc:  # noqa: BLE001 - persist the failure before returning to the UI
                        _failure(db, ctx, s, r, op, exc)
                        raise Review(r['reason']) from None
                else:
                    raise Review('Unbekannte Aktion für den Papierkorb')
        return _status(db)
