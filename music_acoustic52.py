"""Private cross-source acoustic identification for Books & Audio.

All matches are search hints. Even a strong acoustic match cannot authorize
a database write, edition change, replacement or deletion. Only the current
file is opened. Existing library and download references stay on the NVMe.
The optional AcoustID client never receives filenames, tags or audio.
"""

import base64
import contextlib
import ctypes as C
import http.client
import json
import os
import re
import sqlite3
import stat
import time
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlencode

import music_fingerprint43 as fp
from music_audio import Review, digest, mounted, stamp
from music_orphans40 import check_folder, need, path_root

GUID = re.compile(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}', re.I)
SCHEMA = """
CREATE INDEX IF NOT EXISTS fp52_ms ON fp43(ms);
CREATE INDEX IF NOT EXISTS fp52_pcm ON fp43(pcm);
CREATE TABLE IF NOT EXISTS labels52(
 scope TEXT, rel TEXT, source TEXT, label TEXT, rec TEXT, location TEXT,
 PRIMARY KEY(scope,rel));
CREATE TABLE IF NOT EXISTS lookup52(id TEXT PRIMARY KEY, expires INTEGER, data TEXT);
"""
MAX_REPLY = 256 * 1024
MAX_SUGGESTIONS = 8


def _text(value):
    if isinstance(value, (tuple, list)):
        value = value[0] if len(value) == 1 else ''
    if not isinstance(value, str) or not value.isprintable():
        return ''
    if re.search(r'[/\\@]|(?:token|secret|key|password)\s*[:=]|sk-[a-zA-Z0-9_-]{10}', value, re.I):
        return ''
    return ' '.join(value.split())[:128]


def _recording(value):
    text = _text(value).lower()
    return text if GUID.fullmatch(text) and text.strip('0-') else ''


def _label(tags, basename):
    artist = _text(tags.get('artist')) or _text(tags.get('albumartist'))
    title = _text(tags.get('title')) or _text(Path(basename).stem)
    return ' – '.join(x for x in (artist, title) if x), _recording(tags.get('musicbrainz_trackid'))


@contextlib.contextmanager
def _opened(root, rel, signature):
    # The archive permits 96 levels. Do not loosen the write path's 18-level limit.
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with contextlib.ExitStack() as stack:
        parent = os.open(root, flags | os.O_DIRECTORY)
        stack.callback(os.close, parent)
        device = os.fstat(parent).st_dev
        for part in rel.parts[:-1]:
            parent = os.open(part, flags | os.O_DIRECTORY, dir_fd=parent)
            stack.callback(os.close, parent)
            need(os.fstat(parent).st_dev == device, 'Anderer Datenträger im Musikpfad')
        fd = os.open(rel.name, flags, dir_fd=parent)
        stack.callback(os.close, fd)
        st = os.fstat(fd)
        need(stat.S_ISREG(st.st_mode) and stamp(st) == signature and st.st_dev == device
             and st.st_nlink == 1, 'Musikquelle geändert oder verknüpft')
        yield fd
        need(stamp(os.fstat(fd)) == signature, 'Musikquelle während der Prüfung geändert')


def _valid(words):
    return type(words) is bytes and 400 <= len(words) <= 1600 and len(words) % 4 == 0


def _intake(db, scope, rel, signature, key, ms):
    # Include existing beta 46 samples, which have a basename but no label.
    query = """SELECT f.rel, f.words, l.label, l.rec, l.location FROM fp43 f
        LEFT JOIN labels52 l ON l.scope=f.scope AND l.rel=f.rel AND l.source=f.source
        WHERE NOT (f.scope=? AND f.rel=?) AND f.source<>? AND """
    params = (scope, str(rel), digest(signature))
    for suffix, values in (
        ('f.pcm=? AND abs(f.ms-?)<=2000 LIMIT 32', (key, ms)),
        ('f.ms BETWEEN ? AND ? ORDER BY abs(f.ms-?) LIMIT 192', (ms-2000, ms+2000, ms)),
    ):
        for name, previous, label, rec, location in db.execute(query + suffix, (*params, *values)):
            if _valid(previous) and location != digest(signature[:2]):
                yield previous, label or _text(Path(name).stem), _recording(rec)


def _library(state, path, signature, key, ms):
    # Read only persisted references. Never probe a second media file, mount
    # or unverified artist directory merely to obtain a suggestion.
    index = state / 'media48' / 'media.sqlite'
    if not index.is_file() or index.resolve() != index:
        return
    s = index.lstat()
    if not stat.S_ISREG(s.st_mode) or s.st_nlink != 1 or s.st_mode & 0o077:
        return
    with contextlib.closing(sqlite3.connect(index.as_uri() + '?mode=ro', uri=True, timeout=1)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='music47'").fetchone():
            return
        for sql, params in (
            ('SELECT id FROM music47 WHERE sample=? AND abs(duration-?)<=2000 LIMIT 32', (key, ms)),
            ('SELECT id FROM music47 WHERE duration BETWEEN ? AND ? ORDER BY abs(duration-?) LIMIT 192',
             (ms-2000, ms+2000, ms)),
        ):
            # Start at the bounded shortlist: looking up all media of kind
            # music for each track would scan the entire library repeatedly.
            for (record,) in db.execute(
                'SELECT m.data FROM (' + sql + """) r CROSS JOIN media m ON m.id=r.id
                   WHERE m.kind='music' AND m.present=1 AND m.source IN
                   ('music-library','music-archive') AND m.path<>?""",
                (*params, str(path)),
            ):
                try:
                    row = json.loads(record)
                    if not row.get('confirmed') or (row.get('stamp') or [])[:2] == signature[:2]:
                        continue
                    words = base64.b64decode(row['checks']['chromaprint'], validate=True)
                    if _valid(words):
                        yield words, *_label(row['metadata'], Path(row['path']).name)
                except (KeyError, AttributeError, ValueError, TypeError):
                    continue


def _local(index, state, root, scope, rel, signature, key, words, ms):
    hits = set()
    for refs in (_intake(index, scope, rel, signature, key, ms),
                 _library(state, root / rel, signature, key, ms)):
        try:
            for other, label, rec in refs:
                aligned = fp.compare(words, other)
                if aligned and (label or rec):
                    hits.add((aligned[0], label, rec))
        except (sqlite3.Error, OSError, Review):
            # One damaged cache must not invalidate another independent result.
            continue
    return sorted(hits, reverse=True)[:MAX_SUGGESTIONS]


def _encode(words):
    """Compress raw TEST2 words via the same libchromaprint used for decoding."""
    need(_valid(words), 'Ungültiger Fingerabdruck')
    lib = fp._library()
    encode = lib.chromaprint_encode_fingerprint
    encode.argtypes = [C.POINTER(C.c_uint32), C.c_int, C.c_int, C.POINTER(C.c_void_p),
                       C.POINTER(C.c_int), C.c_int]
    encode.restype = C.c_int
    n = len(words) // 4
    raw = (C.c_uint32 * n).from_buffer_copy(words)
    encoded, size = C.c_void_p(), C.c_int()
    try:
        need(encode(raw, n, fp.ALGORITHM, C.byref(encoded), C.byref(size), 1)
             and encoded and 0 < size.value <= 8192, 'Chromaprint-Kodierung fehlgeschlagen')
        return C.string_at(encoded, size.value).decode('ascii')
    finally:
        if encoded:
            lib.chromaprint_dealloc(encoded)


class _Limited(Review):
    def __init__(self, value=None):
        delay = 0
        if isinstance(value, str) and len(value) < 80:
            if value.isdigit() and value.isascii():
                delay = int(value)
            else:
                try:
                    delay = parsedate_to_datetime(value).timestamp() - time.time()
                except (TypeError, ValueError, OverflowError, OSError):
                    pass
        self.delay = min(max(delay, 0), 86400)
        super().__init__('AcoustID vorübergehend ausgelastet')


def _lookup(words, seconds, key):
    # No redirect following, URL parameters, proxy inheritance or retries.
    # https://acoustid.org/webservice (app and optional per-user keys)
    keys = key if isinstance(key, dict) else {'app': key}
    headers = {'Content-Type': 'application/x-www-form-urlencoded', 'User-Agent': 'BooksAndAudio/52'}
    for name in ('app', 'user'):
        if name == 'user' and not keys.get(name):
            continue
        token = keys.get(name)
        need(isinstance(token, str) and re.fullmatch(r'[A-Za-z0-9_.-]{4,128}', token), 'AcoustID-Zugang prüfen')
        headers['Acoustid-' + name.title() + '-Key'] = token
    data = urlencode(dict(meta='recordings', duration=seconds, fingerprint=_encode(words)))
    with contextlib.closing(http.client.HTTPSConnection('api.acoustid.org', timeout=12)) as conn:
        conn.request('POST', '/v2/lookup', data, headers)
        response = conn.getresponse()
        if response.status == 429:
            raise _Limited(response.getheader('Retry-After'))
        need(response.status == 200, 'AcoustID nicht verfügbar')
        raw = response.read(MAX_REPLY + 1)
        need(len(raw) <= MAX_REPLY, 'AcoustID-Antwort zu groß')
        result = json.loads(raw)
    if str((result.get('error') or {}).get('code')) == '14':
        raise _Limited()
    need(result.get('status') == 'ok' and isinstance(result.get('results'), list),
         'Keine bestätigte AcoustID-Antwort')
    hits = set()
    for item in result['results'][:32]:
        score = item.get('score')
        if type(score) not in (int, float) or not 0.9 <= score <= 1:
            continue
        for row in (item.get('recordings') or [])[:16]:
            rec = _recording(row.get('id'))
            duration = row.get('duration')
            if not rec or (duration and abs(duration - seconds) > 4):
                continue
            artist = ', '.join(_text(x.get('name')) for x in (row.get('artists') or [])[:4])
            label, _ = _label(dict(artist=artist, title=row.get('title')), '')
            hits.add((score, label, rec))
    return sorted(hits, reverse=True)[:MAX_SUGGESTIONS]


def _reserve(db):
    # One shared clock on the NVMe. Workers recheck after waiting in case
    # another process received a 429 while this one was sleeping.
    stop = time.monotonic() + 10
    while True:
        with db:
            db.execute('BEGIN IMMEDIATE')
            now = time.time()
            cooldown = db.execute("SELECT expires FROM lookup52 WHERE id='cooldown'").fetchone()
            if cooldown and cooldown[0] > now:
                return False
            row = db.execute("SELECT expires FROM lookup52 WHERE id='next'").fetchone()
            wait = row[0] - now if row else 0
            if wait <= 0:
                db.execute("REPLACE INTO lookup52 VALUES('next',?,'')", (now + .5,))
                return True
        if time.monotonic() + wait > stop:
            return False
        time.sleep(wait)


def _external(db, key, words, ms):
    if not key:
        return 'off', []
    seconds = round(ms / 1000)
    ident = digest([fp.SAMPLE_VERSION, seconds, words.hex()])
    try:
        cached = db.execute('SELECT data FROM lookup52 WHERE id=? AND expires>?', (ident, time.time())).fetchone()
        if cached:
            return 'cached', json.loads(cached[0])
        if not _reserve(db):
            return 'backoff', []
        try:
            results = _lookup(words, seconds, key)
        except _Limited as exc:
            with db:
                db.execute('BEGIN IMMEDIATE')
                row = db.execute("SELECT expires,data FROM lookup52 WHERE id='cooldown'").fetchone()
                count = min(int(row[1])+1, 10) if row else 1
                until = max(row[0] if row else 0, time.time() + max(2**count, exc.delay))
                db.execute("REPLACE INTO lookup52 VALUES('cooldown',?,?)", (until, str(count)))
            return 'backoff', []
        with db:
            db.execute("DELETE FROM lookup52 WHERE id='cooldown' AND expires<=?", (time.time(),))
            db.execute('REPLACE INTO lookup52 VALUES(?,?,?)',
                       (ident, int(time.time()) + (2592000 if results else 86400), json.dumps(results)))
        return 'ok', results
    except (OSError, sqlite3.Error, ValueError, TypeError, AttributeError, http.client.HTTPException, RecursionError):
        return 'error', []


def observe(ctx, root, rel, signature, ms, *, metadata=None, acoustid_key=None):
    """Recognize one approved input. Callers own the media window and consent.

    A key opts into AcoustID for this call only. Never return credentials,
    absolute paths, raw audio or the acoustic sample to an AI client.
    """
    try:
        root = path_root(root)
        state = path_root(ctx['root'])
        need(not state.is_relative_to(root), 'Cache im Medienordner')
        mounted(root)
        name = str(rel)
        need(name.count('/') <= 96 and len(os.fsencode(name)) <= 4096, 'Musikpfad zu lang')
        for component in name.split('/'):
            check_folder(component)
        rel = Path(name)
        need(type(ms) is int and fp.MIN_SECONDS * 1000 <= ms < 86400000, 'Laufzeit nicht geeignet')
        scope, source = digest([str(root), fp.SAMPLE_VERSION]), digest(signature)
        with fp.Fingerprints(state / 'intake46.sqlite') as index:
            db = index.db
            db.executescript(SCHEMA)
            with _opened(root, rel, signature) as fd:
                cached = db.execute('SELECT pcm,words FROM fp43 WHERE scope=? AND rel=? AND source=? AND ms=?',
                                    (scope, name, source, ms)).fetchone()
                if not cached or not _valid(cached[1]):
                    extension = rel.suffix.lower()
                    if extension in ('', '.wvp'):
                        from music_pool44 import _sniff

                        extension = _sniff(fd)
                    key, words = fp._sample(fd, extension)
                else:
                    key, words = cached
                with _opened(root, rel, signature):
                    pass
            hits = _local(db, state, root, scope, rel, signature, key, words, ms)
            label, rec = _label(metadata or {}, rel.name)
            with db:
                if not cached or not _valid(cached[1]):
                    db.execute('REPLACE INTO fp43 VALUES(?,?,?,?,?,?)', (scope, name, source, ms, key, words))
                db.execute('''INSERT INTO labels52 VALUES(?,?,?,?,?,?) ON CONFLICT(scope,rel) DO UPDATE
                    SET source=excluded.source,label=excluded.label,rec=excluded.rec,location=excluded.location
                    WHERE source<>excluded.source OR label<>excluded.label OR rec<>excluded.rec''',
                           (scope, name, source, label, rec, digest(signature[:2])))
            external, remote = _external(db, acoustid_key, words, ms)
            with _opened(root, rel, signature):
                pass
            combined = [*remote, *hits]
            return dict(status='cached' if cached else 'indexed', key=key, external=external, reason='',
                        matches=list(dict.fromkeys(x[1] for x in combined if x[1]))[:MAX_SUGGESTIONS],
                        recordings=list(dict.fromkeys(x[2] for x in combined if x[2]))[:MAX_SUGGESTIONS])
    except (OSError, RuntimeError, sqlite3.Error, ValueError, TypeError, AttributeError, KeyError) as exc:
        return dict(status='held', key='', matches=[], recordings=[], external='off',
                    reason=str(exc) if type(exc) is Review else 'Audioprobe nicht verfügbar')
