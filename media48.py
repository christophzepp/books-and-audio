"""Private, derived cross-worker evidence. Never grants access or authorizes a write.

Only data already observed by workers is stored here. Neither this module nor
its GUI queries stat/open media. A changed file invalidates its past technical
proof, not its repair history or the last confirmed state.
"""

import contextlib
import hashlib
import json
import os
import re
import sqlite3
import stat
import time
from pathlib import Path

KINDS = ('music', 'audiobook', 'drama', 'ebook', 'podcast')
SCHEMA = """
CREATE TABLE IF NOT EXISTS media(
 id INTEGER PRIMARY KEY, kind TEXT NOT NULL, source TEXT NOT NULL, item TEXT NOT NULL,
 checksum TEXT NOT NULL, fingerprint TEXT NOT NULL, path TEXT NOT NULL,
 present INTEGER NOT NULL, updated INTEGER NOT NULL, data TEXT NOT NULL,
 UNIQUE(kind,source,item)
);
CREATE INDEX IF NOT EXISTS media_updated ON media(updated DESC,id DESC);
CREATE INDEX IF NOT EXISTS media_checksum ON media(kind,checksum) WHERE checksum<>'';
CREATE INDEX IF NOT EXISTS media_fp ON media(kind,fingerprint) WHERE fingerprint<>'';
CREATE INDEX IF NOT EXISTS media_path ON media(path,source);
CREATE TABLE IF NOT EXISTS repairs(
 id INTEGER PRIMARY KEY, media_id INTEGER NOT NULL REFERENCES media(id), at INTEGER NOT NULL,
 data TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS by_media ON repairs(media_id,id DESC);
PRAGMA user_version=1;
"""
SECRET = re.compile(
    r'pass(word|wd)?|authorization|cookie|secret|token|key|credential|headers?|url|uri', re.IGNORECASE
)
FIELDS = ('path', 'stamp', 'checksum', 'fingerprint', 'metadata', 'mapping', 'checks', 'ai')
EMPTY = {
    'path': '',
    'stamp': None,
    'checksum': '',
    'fingerprint': '',
    'metadata': {},
    'mapping': {},
    'checks': {},
    'ai': {},
    'present': True,
}


def directory(ctx):
    parent = Path(ctx['root'])
    if not parent.is_absolute() or parent.is_symlink():
        raise ValueError('Ungültiger Zustandspfad')
    root = parent / 'media48'
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    s = root.lstat()
    if not stat.S_ISDIR(s.st_mode) or s.st_mode & 0o077:
        raise ValueError('Medienindex braucht ein privates Verzeichnis')
    return root


@contextlib.contextmanager
def connection(ctx):
    path = directory(ctx) / 'media.sqlite'
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        s = os.fstat(fd)
        if not stat.S_ISREG(s.st_mode) or s.st_nlink != 1 or s.st_mode & 0o077:
            raise ValueError('Unsichere Indexdatei')
    finally:
        os.close(fd)
    with contextlib.closing(sqlite3.connect(path, timeout=4)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA foreign_keys=ON')
        version = db.execute('PRAGMA user_version').fetchone()[0]
        if not version:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript(SCHEMA)
        elif version != 1:
            raise RuntimeError('Version des Medienindex prüfen')
        with db:
            yield db


def _clean(obj, depth=0):
    if depth > 9:
        raise ValueError('Zu tiefe Mediendaten')
    if isinstance(obj, dict):
        if len(obj) > 256:
            raise ValueError('Zu viele Mediendaten')
        return {str(k)[:100]: _clean(v, depth + 1) for k, v in obj.items() if not SECRET.search(str(k))}
    if isinstance(obj, (list, tuple)):
        if len(obj) > 512:
            raise ValueError('Zu viele Mediendaten')
        return [_clean(x, depth + 1) for x in obj]
    if isinstance(obj, str):
        if '://' in obj or re.search(r'(?i)bearer |(?:api[-_]?key|token|password)\s*[:=]', obj):
            return '[geschützt]'
        return obj[:4096]
    if obj is None or type(obj) in (bool, int, float):
        return obj
    raise ValueError('Mediendaten müssen JSON sein')


def encode(obj):
    s = json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    if len(s.encode()) > 131072:
        raise ValueError('Medienbeleg zu groß')
    return s


def _key(kind, source, item):
    item = str(item)
    if (
        kind not in KINDS
        or not re.fullmatch('[a-zA-Z0-9._-]{1,80}', source)
        or not item
        or len(item) > 1024
        or _clean(item) != item
    ):
        raise ValueError('Ungültige Medienkennung')
    return kind, source, item


def _write(
    db,
    kind,
    source,
    item,
    *,
    path='',
    stamp=None,
    checksum='',
    fingerprint='',
    metadata=None,
    mapping=None,
    checks=None,
    ai=None,
    repair=None,
    confirmed=None,
    present=None,
):
    key = _key(kind, source, item)
    for val in (metadata, mapping, checks, ai, repair):
        if val is not None and not isinstance(val, dict):
            raise ValueError('Mediennachweis muss ein Objekt sein')
    if checksum and not re.fullmatch(r'[a-fA-F0-9]{64}', checksum):
        raise ValueError('SHA-256 erwartet')
    if not isinstance(fingerprint, str) or len(fingerprint) > 4096:
        raise ValueError('Ungültiger Fingerabdruck')
    if present is not None and type(present) is not bool:
        raise ValueError('Ungültiger Dateistatus')
    now = int(time.time())
    row = db.execute('SELECT id,data FROM media WHERE kind=? AND source=? AND item=?', key).fetchone()
    data = json.loads(row[1]) if row else dict(EMPTY)
    new = _clean(
        {
            'path': str(path) if path else '',
            'stamp': stamp,
            'checksum': checksum.lower(),
            'fingerprint': fingerprint,
            'metadata': metadata,
            'mapping': mapping,
            'checks': checks,
            'ai': ai,
        }
    )
    if any(
        v not in ('', None) and v != data[k]
        for k, v in new.items()
        if k in ('path', 'stamp', 'checksum', 'fingerprint')
    ):
        for k in FIELDS:
            if k not in ('path', 'stamp'):
                data[k] = EMPTY[k]
        data['confirmed'] = False
    data.update({k: v for k, v in new.items() if v not in ('', None)})
    if present is not None:
        data['present'] = present
        if not present:
            data['confirmed'] = False
    if confirmed is not None:
        if not isinstance(confirmed, (dict, bool)):
            raise ValueError('Ungültige Bestätigung')
        data['confirmed'] = bool(confirmed) and data['present']
        if data['confirmed']:
            details = _clean(confirmed) if isinstance(confirmed, dict) else {}
            receipt = {
                'path': data['path'],
                'stamp': data['stamp'],
                'mapping': data['mapping'],
                'checksum': data['checksum'],
                'fingerprint': data['fingerprint'],
                'state': details,
                'metadata_hash': hashlib.sha256(encode(data['metadata']).encode()).hexdigest(),
            }
            if receipt != data.get('last_confirmed'):
                data.update(last_confirmed=receipt, confirmed_at=now)
    body = encode(data)
    if not row or body != row[1]:
        db.execute(
            """INSERT INTO media(kind,source,item,checksum,fingerprint,path,present,updated,data)
        VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(kind,source,item) DO UPDATE SET
        checksum=excluded.checksum, fingerprint=excluded.fingerprint,path=excluded.path,
        present=excluded.present,updated=excluded.updated,data=excluded.data""",
            (*key, data['checksum'], data['fingerprint'], data['path'], int(data['present']), now, body),
        )
    mid = row[0] if row else db.execute('SELECT last_insert_rowid()').fetchone()[0]
    if repair:
        last = db.execute('SELECT data FROM repairs WHERE media_id=? ORDER BY id DESC LIMIT 1', (mid,)).fetchone()
        payload = encode(_clean(repair))
        if not last or last[0] != payload:
            db.execute('INSERT INTO repairs(media_id,at,data) VALUES(?,?,?)', (mid, now, payload))
            db.execute('UPDATE media SET updated=? WHERE id=?', (now, mid))
    return mid


def record(ctx, kind, source, item, **data):
    with connection(ctx) as db:
        db.execute('BEGIN IMMEDIATE')
        return _write(db, kind, source, item, **data)


SELECT = 'SELECT id,kind,source,item,updated,data FROM media '


def unpack(row):
    if row:
        mid, kind, source, item, updated, data = row
        return dict(json.loads(data), id=mid, kind=kind, source=source, item=item, updated=updated)


def get(ctx, kind, source, item):
    with connection(ctx) as db:
        row = unpack(
            db.execute(SELECT + 'WHERE kind=? AND source=? AND item=?', _key(kind, source, item)).fetchone()
        )
        if row:
            row['repairs'] = [
                {'at': at, 'repair': json.loads(x)}
                for at, x in db.execute(
                    'SELECT at,data FROM repairs WHERE media_id=? ORDER BY id DESC LIMIT 50', (row['id'],)
                )
            ]
        return row


def find(ctx, kind, *, checksum='', fingerprint='', limit=20):
    if kind not in KINDS or not (checksum or fingerprint) or not 1 <= limit <= 100:
        raise ValueError('Ungültige Medienabfrage')
    fields = ['kind=?', 'present=1']
    args = [kind]
    if checksum:
        fields.append("checksum<>'' AND checksum=?")
        args.append(checksum.lower())
    if fingerprint:
        fields.append("fingerprint<>'' AND fingerprint=?")
        args.append(fingerprint)
    with connection(ctx) as db:
        return [
            unpack(r)
            for r in db.execute(SELECT + 'WHERE ' + ' AND '.join(fields) + ' ORDER BY id LIMIT ?', (*args, limit))
        ]


def catalog(ctx, p):
    kind = p.get('kind', '')
    query = str(p.get('q', '')).strip()[:150]
    offset = max(0, min(int(p.get('offset', 0)), 10000000))
    if kind and kind not in KINDS:
        raise ValueError('Unbekannter Medientyp')
    with connection(ctx) as db:
        counts = dict(db.execute('SELECT kind,count(*) FROM media WHERE present=1 GROUP BY kind'))
        entries = []
        for r in db.execute(
            SELECT
            + """WHERE (?='' OR kind=?) AND
        (?='' OR instr(lower(path || item || source || data),lower(?))>0)
        ORDER BY updated DESC,id DESC LIMIT 26 OFFSET ?""",
            (kind, kind, query, query, offset),
        ):
            item = unpack(r)
            entries.append(
                {
                    k: item.get(k)
                    for k in ('id', 'source', 'kind', 'item', 'updated', 'path', 'confirmed', 'present')
                }
                | {'title': str(item['metadata'].get('title', ''))[:180]}
            )
        return {'counts': counts, 'offset': offset, 'more': len(entries) > 25, 'rows': entries[:25]}


def detail(ctx, mid, offset=0):
    with connection(ctx) as db:
        row = unpack(db.execute(SELECT + 'WHERE id=?', (int(mid),)).fetchone())
        if not row:
            raise ValueError('Eintrag nicht mehr verfügbar')
        repairs = [
            {'at': at, 'repair': json.loads(data)}
            for at, data in db.execute(
                'SELECT at,data FROM repairs WHERE media_id=? ORDER BY id DESC LIMIT 11 OFFSET ?',
                (row['id'], max(0, int(offset))),
            )
        ]
        related = {}
        for field in ('path', 'checksum'):
            if not row[field]:
                continue
            for other, source in db.execute(
                f"SELECT id,source FROM media WHERE {field}<>'' AND {field}=? AND kind=? AND id<>? AND present=1 LIMIT 10",
                (row[field], row['kind'], row['id']),
            ):
                related[other] = {'id': other, 'source': source, 'match': field}
        row.update(repairs=repairs[:10], more=len(repairs) > 10, related=list(related.values()))
        return row


def _pick(mapping, names):
    return {k: mapping[k] for k in names.split() if mapping.get(k) is not None}


def _observe(db, kind, m, state):
    """Use whitelists. Feed URLs, auth headers and progress secrets stay out."""
    if kind == 'drama':
        if m.get('state') != 'aligned':
            return
        _write(
            db,
            kind,
            'series22',
            m['id'],
            path=m.get('target', ''),
            stamp=m.get('signature'),
            mapping=_pick(m, 'source target'),
            metadata=_pick(m, 'title series'),
            checks={'state': 'aligned'},
            confirmed=True,
        )
    elif kind == 'audiobook':
        mapping = _pick(m, 'abs_id bo_id bo_library_id')
        for f in m.get('files', []):
            _write(
                db,
                kind,
                'BookOrbit-ABS',
                str(m['abs_id']) + '/' + str(f['asset_id']),
                path=f['path'],
                stamp=_pick(f, 'size mtimeMs'),
                metadata=dict(_pick(m, 'title'), **_pick(f, 'duration start')),
                mapping=dict(mapping, asset_id=f['asset_id']),
                checks={'binding': m.get('fingerprint')},
                confirmed=True,
            )
    elif kind == 'ebook':
        _write(
            db,
            kind,
            'BookOrbit-Jellyfin',
            m['file_id'],
            path=m.get('local_path', ''),
            stamp=m.get('size'),
            checksum=m.get('sha256', ''),
            metadata=_pick(m, 'title'),
            mapping=_pick(m, 'bo_id file_id bo_library_id jf_id'),
            checks={'same_file': True},
            confirmed=True,
        )
    elif kind == 'podcast':
        status = state.get('progress_status')
        _write(
            db,
            kind,
            'Podcast-Sync',
            m['id'],
            path=m.get('worker_path', ''),
            stamp=_pick(m, 'size mtime'),
            metadata=_pick(m, 'title show duration'),
            mapping=dict(
                _pick(m, 'podcast_id episode_id abs_library'),
                jf=(m.get('jf') or {}).get('id'),
                participants=state.get('participants', []),
            ),
            checks=dict(_pick(state, 'progress_status pine_status'), binding=m.get('fingerprint')),
            confirmed=_pick(state, 'position status') or True if status in ('unchanged', 'synced') else False,
        )


def observe(kind, pairs, ctx=None):
    """One bounded transaction per group. Cache I/O can never fail a sync."""
    if ctx is None:
        root = os.getenv('BA22_ROOT')
        if not root:
            return
        ctx = {'root': root}
    if not ctx.get('root'):
        return
    try:
        from itertools import islice

        it = iter(pairs)
        with connection(ctx) as db:
            while group := list(islice(it, 128)):
                with db:
                    db.execute('BEGIN IMMEDIATE')
                    for m, state in group:
                        _observe(db, kind, m, state)
    except Exception as exc:  # noqa: BLE001 - an optional index must not block synchronization
        # Never include paths or payloads in the log.
        import logging

        logging.getLogger(__name__).warning('Medienindex · %s · %s', kind, type(exc).__name__)
