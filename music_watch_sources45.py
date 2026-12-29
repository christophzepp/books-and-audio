"""Fresh, read-only client evidence for the NVMe watcher.

These are package identities, not import permission. The watcher repeats the
lookup before sending, compares the inventory and checks Lidarr separately.
"""

import contextlib
import errno
import os
import re
import sqlite3
from pathlib import PurePosixPath

import booksab30
import lidarr29
import music22
import music_blocks32
import music_clients
import music_lidarr
from music_audio import Retry, Review, digest, mounted, norm, opened, relative

_LIMIT = 200
_MAX = 20000


def _pages(fetch, kind):
    """Reject partial/shifted results, including duplicates at page boundaries."""
    offset, expected, seen = 0, None, set()
    native = kind == 'tidarr'
    while True:
        response = fetch(offset)
        page = response if native else response.get(kind)
        slots = page.get('queue' if native else 'slots')
        total = page.get('total' if native else 'noofslots')
        if not native and isinstance(total, str) and re.fullmatch('[0-9]{1,6}', total):
            total = int(total)
        start = page.get('offset', None if native else offset)
        if (
            response.get('error')
            or response.get('status') is False
            or page.get('error')
            or page.get('status') is False
            or type(start) is not int
            or start != offset
            or type(total) is not int
            or not 0 <= total <= _MAX
            or expected not in (None, total)
            or not isinstance(slots, list)
            or len(slots) > _LIMIT
            or offset + len(slots) > total
            or not slots
            and offset != total
        ):
            raise Retry('Unvollständige oder geänderte Downloadliste')
        expected = total
        for row in slots:
            ident = row.get('id' if native else 'nzo_id')
            if native and type(ident) is int:
                ident = str(ident)
            if (
                not isinstance(ident, str)
                or not music_clients._SAB_ID.fullmatch(ident)
                or ident.casefold() in seen
                or not isinstance(row.get('status'), str)
            ):
                raise Review('Mehrdeutige oder unvollständige Downloadkennung')
            seen.add(ident.casefold())
            yield ident, row
        offset += len(slots)
        if offset == total:
            return


def _book_state(ctx):
    state = booksab30.shared_state()
    if ctx.get('ops') and state != ctx['ops'].root / 'book30':
        raise Review('Gemeinsame Buchreservierungen nicht verfügbar')
    path = state / booksab30.DATABASE
    if state.is_symlink() or path.is_symlink():
        raise Review('Buchreservierungen nicht eindeutig')
    if not path.exists() and (os.getenv('BA_BOOK30') == '1' or (state / 'jobs.sqlite3').exists()):
        raise Review('Buchreservierungen nicht verfügbar')
    return state


def _book_sab(state):
    """Also exclude inherited and hidden book downloads on the shared SAB."""
    path = state / booksab30.DATABASE
    if not path.exists():
        return set()
    with contextlib.closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=5)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        return {
            r[0].casefold() for r in db.execute("SELECT job FROM jobs WHERE service='sab' AND job IS NOT NULL")
        }


def _sab(db, ctx, profile):
    cfg = db.config
    source = cfg.get('source_profile')
    category = cfg['category']
    if (
        not source
        or not cfg['source']
        or cfg['source'] != cfg['client']
        or source != db.get('clients', {}).get(cfg['source'])
        or source.get('kind') != 'sabnzbd'
        or not category.strip()
        or category.strip() == '*'
        or source.get('category') != category
        or profile.get('folder', cfg['inbox']) != cfg['inbox']
    ):
        raise Review('Bestätigtes SABnzbd-Musikprofil mit eindeutiger Kategorie erforderlich')
    relative(source['prefix'], '/')
    session = music_clients.Session(source, ctx)

    def rows(mode):
        def fetch(start):
            params = {'apikey': session.key, 'output': 'json', 'mode': mode, 'start': start, 'limit': _LIMIT}
            if mode == 'history':
                params['category'] = category
            return session.fetch('/api', params=params)

        return _pages(fetch, mode)

    # A later foreign/failed slot sharing a path must not confer ownership
    # on the matching entry. Check parent/child collisions in O(n * depth).
    paths, blocked, usable = set(), set(), []
    try:
        active = {ident.casefold() for ident, _ in rows('queue')}
        for ident, row in rows('history'):
            try:
                rel = relative(row.get('storage'), source['prefix'])
            except Review:
                continue  # no storage, file outside the confirmed prefix, or unsafe spelling
            if rel in paths:
                blocked.add(rel)
            paths.add(rel)
            if (
                row['status'] == 'Completed'
                and not row.get('fail_message')
                and row.get('category') == category
                and row.get('cat', category) == category
                and row.get('downloadClient', cfg['client']) == cfg['client']
                and ident.casefold() not in active
                and not ident.casefold().startswith(('tidarr_nzo_', 'listenarr_tidarr_'))
                and all(norm(part) != 'tidarr' for part in rel.parts)
                and not any(norm(term) in norm(row.get('name')) for term in cfg['exclude'])
            ):
                usable.append((rel, ident))
    finally:
        session.http.close()
    for path in paths:
        for parent in path.parents:
            if parent in paths:
                blocked.update((path, parent))
    owned = _book_sab(_book_state(ctx))
    return [(path, ident) for path, ident in usable if path not in blocked and ident.casefold() not in owned]


def _tidarr(db, ctx, profile):
    base = relative(profile['folder'], db.config['inbox'])
    ops = ctx['ops']
    record = ops.get(lidarr29.PROFILE, lidarr29.IDLE)
    if lidarr29.mode(record) != 'live':
        raise Review('Aktivierte und freigegebene Lidarr-Quellen für Tidarr erforderlich')
    config = lidarr29.effective(record, ops.get(lidarr29.ACTIVE, None))
    key = lidarr29.keys(record).get('tidarr_key')
    if not key:
        raise Review('Tidarr-Zugang fehlt bei den Lidarr-Quellen')

    def fetch(offset):
        return music_lidarr.request(
            config['tidarr_url'] + '/api/queue/list', {'offset': offset, 'limit': _LIMIT}, {'X-Api-Key': key}
        )

    # The native metadata endpoint avoids walking the entire Tidarr tree.
    # Spoken requests also carry source=lidarr. Consult the shared ledger
    # AFTER reading the queue: book submissions reserve their ID before POST.
    items = [
        (base / ident, 'tidarr_nzo_' + ident)
        for ident, row in _pages(fetch, 'tidarr')
        if re.fullmatch('[1-9][0-9]{0,17}', ident)
        and row.get('source') == 'lidarr'
        and row.get('type') == 'album'
        and row['status'] == 'finished'
        and not row.get('error')
        and not row.get('fail_message')
        and not any(norm(term) in norm(row.get('title')) for term in db.config['exclude'])
    ]
    owned = booksab30.owned_ids(_book_state(ctx))
    return [(path, ident) for path, ident in items if ident not in owned]


def _directories(db, items):
    from imports24 import guard

    cfg = db.config
    blocked = music_blocks32.active(db).values()
    downloads = {r['download'] for r in blocked}
    native = {'tidarr_nzo_' + r['native'] for r in blocked if r['native']}
    mounted(music22.DOWNLOADS)
    result = []
    for rel, ident in items:
        path = PurePosixPath(cfg['inbox']) / rel
        if (
            ident in native
            or digest(ident.casefold()) in downloads
            or guard(cfg, str(path))
            or any(norm(term) in norm(rel) for term in cfg['exclude'])
            or any(
                path.is_relative_to(p) or PurePosixPath(p).is_relative_to(path)
                for p in (cfg['stage'], cfg['library'])
            )
            or any(part.startswith('.') for part in rel.parts)
        ):
            continue
        try:
            with opened(music22.DOWNLOADS, rel, directory=True):
                result.append((rel, ident))
        except Review:
            mounted(music22.DOWNLOADS)
        except OSError as exc:
            if exc.errno not in (errno.ENOENT, errno.ENOTDIR, errno.ELOOP):
                raise
    return result


def candidates(db, ctx, profile):
    """Yield (PurePosixPath below /music-downloads, original download ID)."""
    try:
        if profile['kind'] == 'sab':
            items = _sab(db, ctx, profile)
        elif profile['kind'] == 'tidarr':
            items = _tidarr(db, ctx, profile)
        else:
            raise Review('Unbekannter Downloadclient für die Musiküberwachung')
        # Never publish a partial page or a partial result on network/storage errors.
        result = _directories(db, items)
    except Review:
        raise
    except (OSError, sqlite3.Error, ValueError, TypeError, RuntimeError, KeyError, AttributeError):
        # Transport and access exceptions may include the URL or an API key.
        raise Retry('Downloadnachweise nicht vollständig verfügbar') from None
    yield from result
