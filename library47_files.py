"""Incremental, descriptor-confined archive verification for scheduled maintenance."""

import base64
import hashlib
import os
import stat
import tempfile
import time
import zipfile
from pathlib import Path, PurePosixPath

import audio66_quality
import imports25_audio
import media48
from imports24 import guard
from imports25_files import directory
from music_audio import (
    AUDIO,
    Defect,
    Review,
    copy_checked,
    digest,
    mounted,
    norm,
    relative,
    stamp,
    verify_copy,
)

ROOTS = {
    'music-library': ('music', Path('/music-library')),
    'music-archive': ('music', Path('/music-archive')),
    'audiobooks': ('audiobook', Path('/audiobooks')),
    'audio-dramas': ('drama', Path('/audio-dramas')),
    'podcasts': ('podcast', Path('/podcasts')),
    'ebooks': ('ebook', Path('/ebooks')),
}
AUDIO_EXT = AUDIO | set(imports25_audio.DEMUX) | {'.m4b'}
BOOK_EXT = {'.epub', '.pdf', '.mobi', '.azw3', '.cbz', '.cbr', '.fb2', '.djvu'}
RULE = 1
SCHEMA = """
CREATE TABLE IF NOT EXISTS work47(
 id INTEGER PRIMARY KEY,phase INTEGER NOT NULL,source TEXT NOT NULL,task TEXT NOT NULL,body TEXT NOT NULL,
 UNIQUE(phase,source,task)
);
CREATE INDEX IF NOT EXISTS work_order47 ON work47(phase,id);
CREATE TABLE IF NOT EXISTS refs47(mid INTEGER, finding TEXT, PRIMARY KEY(mid,finding)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS by_finding47 ON refs47(finding);
CREATE TABLE IF NOT EXISTS visited47(source TEXT,item TEXT,PRIMARY KEY(source,item)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS findings47(
 id TEXT PRIMARY KEY,scope TEXT NOT NULL, code TEXT NOT NULL, title TEXT NOT NULL,
 details TEXT NOT NULL, receipt TEXT NOT NULL, at INTEGER NOT NULL, hidden INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS by_scope47 ON findings47(scope);
CREATE INDEX IF NOT EXISTS by_code47 ON findings47(hidden,code);
CREATE TABLE IF NOT EXISTS music47(
 id INTEGER PRIMARY KEY REFERENCES media(id), recording TEXT, name TEXT, duration INTEGER, sample TEXT);
CREATE INDEX IF NOT EXISTS by_recording47 ON music47(recording);
CREATE INDEX IF NOT EXISTS by_name47 ON music47(name);
CREATE INDEX IF NOT EXISTS by_sample47 ON music47(sample);
CREATE INDEX IF NOT EXISTS by_duration47 ON music47(duration);
CREATE TABLE IF NOT EXISTS services47(
 service TEXT, album INTEGER, stamp TEXT, at INTEGER, PRIMARY KEY(service,album)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS revisions47(
 token TEXT PRIMARY KEY, mid INTEGER, state TEXT NOT NULL, at INTEGER NOT NULL, data TEXT NOT NULL);
"""


def schema(sql):
    if not sql.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='revisions47'").fetchone():
        sql.executescript(SCHEMA)
    else:
        # Older library indexes already have all tables, so avoid a script
        # (and its implicit commit) when adding the acoustic shortlist index.
        sql.execute('CREATE INDEX IF NOT EXISTS by_duration47 ON music47(duration)')


def issue(sql, scope, code, title, **info):
    payload = media48.encode(media48._clean(info))
    proof = digest([scope, code, title, payload])
    sql.execute(
        """INSERT OR IGNORE INTO findings47(id,scope,code,title,details,receipt,at)
                   VALUES(?,?,?,?,?,?,?)""",
        (proof, scope, code, str(title)[:500], payload, proof, int(time.time())),
    )
    return proof


def enqueue(sql, phase, source, task, body=None):
    sql.execute(
        'INSERT OR IGNORE INTO work47(phase,source,task,body) VALUES(?,?,?,?)',
        (phase, source, str(task), media48.encode(body or {})),
    )


def require(ctx):
    if not ctx['maintenance']() or not ctx['media_allowed']():
        raise Review('Medienwartung pausiert')


def root_of(source):
    root = ROOTS[source][1]
    if root.parent == Path('/'):
        with open('/proc/self/mountinfo', encoding='utf-8') as f:
            if not any(row.split()[4] == str(root) for row in f):
                raise Review('Separater Medienmount fehlt')
    return mounted(root)


def media_key(source, rel):
    return digest([source, str(rel)])


def path_of(row):
    if row['source'] not in ROOTS:
        raise Review('Kein eingelesener Medienpfad')
    root = ROOTS[row['source']][1]
    rel = relative(row['path'], str(root))
    if media_key(row['source'], rel) != row['item']:
        raise Review('Pfadzuordnung nicht bestätigt')
    return rel


def safe(cfg, source, rel):
    path = PurePosixPath('/' + str(rel))
    return not any(x.startswith('.') or '\\' in x or not x.isprintable() for x in path.parts[1:]) and not (
        source in ('music-library', 'music-archive') and guard(cfg, PurePosixPath(cfg['library']) / rel)
    )


def walk(sql, cfg, source, folder, state, min_cover, ctx):
    """Folder tasks are committed in one unit. Never follow links, never open unchanged files."""
    root = root_of(source)
    kind = ROOTS[source][0]
    accepted = BOOK_EXT if kind == 'ebook' else AUDIO_EXT
    with directory(root, PurePosixPath(folder)) as fd, os.scandir(fd) as entries:
        home = os.fstat(fd)
        ident = [home.st_dev, home.st_ino]
        if not folder:
            state['origins'][source] = ident
        if [root.stat().st_dev, root.stat().st_ino] != state['origins'].get(source):
            raise Review('Medienmount geändert')
        before = stamp(home)
        for n, entry in enumerate(entries):
            if n % 128 == 0 and (not ctx['maintenance']() or not ctx['media_allowed']()):
                from music_audio import Retry

                raise Retry('Ende des Wartungsfensters')
            if n > 50000:
                raise Review('Ordner enthält mehr als 50.000 Einträge')
            rel = PurePosixPath(folder) / entry.name
            if not safe(cfg, source, rel):
                continue
            relative('/' + str(rel), '/')
            st = entry.stat(follow_symlinks=False)
            if st.st_dev != home.st_dev or stat.S_ISLNK(st.st_mode):
                state['skipped'] += 1
                continue
            if stat.S_ISDIR(st.st_mode):
                enqueue(sql, 0, source, rel)
            elif stat.S_ISREG(st.st_mode) and rel.suffix.lower() in accepted:
                item = media_key(source, rel)
                sql.execute('INSERT OR IGNORE INTO visited47 VALUES(?,?)', (source, item))
                prior = media48.unpack(
                    sql.execute(
                        media48.SELECT + 'WHERE kind=? AND source=? AND item=?', (kind, source, item)
                    ).fetchone()
                )
                sig = stamp(st)
                if (
                    prior
                    and prior['present']
                    and prior['stamp'] == sig
                    and prior['checks'].get('rule') == RULE
                    and not prior['checks'].get('retry')
                ):
                    if prior['metadata'].get('cover') and prior['checks'].get('cover_limit') != min_cover:
                        c = prior['metadata']['cover']
                        scope = 'file/' + str(prior['id'])
                        sql.execute("DELETE FROM findings47 WHERE scope=? AND code='cover'", (scope,))
                        if min(c['width'], c['height']) < min_cover:
                            issue(
                                sql,
                                scope,
                                'cover',
                                prior['metadata'].get('title') or rel.name,
                                mid=prior['id'],
                                cover=c,
                                path=prior['path'],
                            )
                        media48._write(
                            sql, kind, source, item, checks=dict(prior['checks'], cover_limit=min_cover)
                        )
                    state['cached'] += 1
                else:
                    if prior:
                        forget(sql, prior['id'])
                        media48._write(sql, kind, source, item, present=False)
                    body = {'stamp': sig}
                    if prior and prior['present'] and prior.get('checksum'):
                        body['previous'] = dict(checksum=prior['checksum'], fingerprint=prior.get('fingerprint'))
                    enqueue(sql, 1, source, rel, body)
        if stamp(os.fstat(fd)) != before:
            raise Review('Ordner während der Prüfung geändert')


def dimensions(data):
    """Read only fixed headers. The full image is decoded separately before installing a cover."""
    if data.startswith(b'\x89PNG\r\n\x1a\n') and data[12:16] == b'IHDR':
        return int.from_bytes(data[16:20], 'big'), int.from_bytes(data[20:24], 'big')
    if data[:2] == b'\xff\xd8':
        i = 2
        while i + 9 < len(data) and data[i] == 255:
            marker = data[i + 1]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3):
                return int.from_bytes(data[i + 7 : i + 9], 'big'), int.from_bytes(data[i + 5 : i + 7], 'big')
            size = int.from_bytes(data[i + 2 : i + 4], 'big')
            if size < 2 or marker == 0xDA:
                break
            i += 2 + size
    return 0, 0


def front(item):
    if hasattr(item, 'pictures'):
        return [p for p in item.pictures if p.type == 3]
    if hasattr(item.tags, 'getall'):
        return [p for p in item.tags.getall('APIC') if p.type == 3]
    return []


def extra(path, metadata):
    import mutagen

    item = mutagen.File(path, easy=True)
    metadata['date'] = str((item.get('date') or [''])[0])[:20]
    metadata['bitrate'] = int(getattr(item.info, 'bitrate', 0) or 0)
    covers = front(mutagen.File(path))
    metadata['cover'] = {'count': len(covers), 'width': 0, 'height': 0}
    if len(covers) == 1:
        data = covers[0].data
        width, height = dimensions(data)
        metadata['cover'].update(width=width, height=height, sha256=hashlib.sha256(data).hexdigest())


def stream(proof):
    return [proof[k] for k in ('pcm', 'rate', 'bits', 'channels', 'samples')]


def analyze(path, kind, ext):
    checks = {'rule': RULE, 'result': 'valid'}
    metadata = {'extension': ext}
    fp = ''
    if kind == 'ebook':
        if ext in ('.epub', '.cbz'):
            try:
                with zipfile.ZipFile(path) as z:
                    rows = z.infolist()
                    if (
                        len(rows) > 10000
                        or sum(x.file_size for x in rows) > 1024**3
                        or any(x.flag_bits & 1 for x in rows)
                        or ext == '.epub'
                        and 'META-INF/container.xml' not in z.namelist()
                    ):
                        raise Review('Buchcontainer manuell prüfen')
                    if z.testzip() is not None:
                        raise Review('Archivprüfsumme fehlerhaft')
                    checks.update(entries=len(rows), crc=True)
            except (zipfile.BadZipFile, RuntimeError, Review):
                checks.update(result='review', reason='Buchcontainer manuell prüfen')
        else:
            checks['result'] = 'hashed'
    else:
        try:
            sampler = audio66_quality.Sampler() if kind == 'music' and ext in AUDIO else None
            proof = verify_copy(path, sampler=sampler) if sampler else verify_copy(path)
            fp = proof['pcm']
            checks.update(stream40=stream(proof), decoded=True)
            metadata.update(proof['tags'], duration_ms=round(proof['samples'] * 1000 / proof['rate']))
            if ext in AUDIO:
                extra(path, metadata)
                if sampler:
                    checks['audio66'] = sampler.report(metadata)
            if kind == 'music' and metadata['duration_ms'] >= 18000:
                try:
                    import music_fingerprint43

                    with path.open('rb') as f:
                        mono, words = music_fingerprint43._sample(f.fileno(), ext)
                    checks.update(sample=mono, chromaprint=base64.b64encode(words).decode('ascii'))
                except (Review, OSError, RuntimeError, ImportError):
                    checks['acoustic'] = 'unavailable'
        except Defect:
            checks.update(result='defect', reason='Zwei übereinstimmende FLAC-Defektbefunde')
        except Exception as exc:  # noqa: BLE001 - codec-specific errors always require a human review
            checks.update(result='review', reason='Dekodierung oder Metadaten unklar · ' + type(exc).__name__)
    return {'checks': checks, 'metadata': metadata, 'fingerprint': fp}


def read(ctx, cfg, source, task, signature):
    root = root_of(source)
    kind = ROOTS[source][0]
    rel = relative('/' + task, '/')
    if not safe(cfg, source, rel):
        raise Review('Geschützter Eintrag')
    ext = rel.suffix.lower()
    with tempfile.TemporaryDirectory(dir=media48.directory(ctx)) as tmp:
        path = Path(tmp) / ('record' + ('.m4a' if ext == '.m4b' else ext))
        checksum = copy_checked(root, rel, path, signature, limit=min(cfg.get('max_mb', 2048), 8192) * 1048576)
        evidence = analyze(path, kind, ext)
        if not ctx['maintenance']() or not ctx['media_allowed']():
            from music_audio import Retry

            raise Retry('Ende des Wartungsfensters')

        with directory(root, rel.parent) as fd:
            if stamp(os.stat(rel.name, dir_fd=fd, follow_symlinks=False)) != signature:
                raise Review('Datei nach dem Einlesen geändert')
        return dict(
            evidence,
            checksum=checksum,
            stamp=signature,
            path=str(root / rel),
            present=True,
            confirmed=evidence['checks']['result'] in ('valid', 'hashed'),
        )


def score(m):
    ext = m['metadata'].get('extension')
    _, rate, bits, channels, _ = m['checks']['stream40']
    if ext == '.flac':
        return (2, bits, rate, channels)
    if ext in ('.mp3', '.aac', '.ogg', '.opus'):
        return (1, 0, m['metadata'].get('bitrate', 0), channels)
    return (0, 0, 0, 0)


def pairs(sql, m):
    """Only matching full PCM & stream counts prove identical decoded audio."""
    tags = m['metadata']
    c = m['checks']
    if not c.get('stream40') or not m.get('confirmed'):
        return
    rec = norm(tags.get('musicbrainz_trackid'))
    name = digest([norm(tags['artist']), norm(tags['title'])]) if tags.get('title') and tags.get('artist') else ''
    sql.execute(
        'INSERT OR REPLACE INTO music47 VALUES(?,?,?,?,?)',
        (m['id'], rec, name, tags['duration_ms'], c.get('sample', '')),
    )
    ids = {
        r[0]
        for r in sql.execute(
            """SELECT id FROM media WHERE kind='music' AND fingerprint<>'' AND fingerprint=? AND present=1
        AND source IN ('music-library','music-archive') AND id<>? LIMIT 100""",
            (m['fingerprint'], m['id']),
        )
    }
    if c.get('chromaprint') or rec:
        for field, value in (('recording', rec), ('name', name), ('sample', c.get('sample'))):
            if value and (field == 'recording' or c.get('chromaprint')):
                ids.update(
                    r[0]
                    for r in sql.execute(
                        'SELECT id FROM music47 WHERE '
                        + field
                        + '=? AND duration BETWEEN ? AND ? AND id<>? LIMIT 35',
                        (value, tags['duration_ms'] - 2000, tags['duration_ms'] + 2000, m['id']),
                    )
                )
    for mid in sorted(ids):
        other = media48.unpack(sql.execute(media48.SELECT + 'WHERE id=? AND present=1', (mid,)).fetchone())
        if not other or not other.get('confirmed') or not other['checks'].get('stream40'):
            continue
        if m['stamp'][:2] == other['stamp'][:2]:
            continue
        match = other['checks']['stream40'] == c['stream40']
        similarity = None
        if not match:
            a, b = c.get('chromaprint'), other['checks'].get('chromaprint')
            if a and b:
                from music_fingerprint43 import compare
                similarity = compare(base64.b64decode(a), base64.b64decode(b))
            if not similarity and not (rec and rec == norm(other['metadata'].get('musicbrainz_trackid'))):
                continue
        worse = None
        comparison = audio66_quality.compare(m, other, match)
        if comparison['comparable'] and (match or similarity) and score(m)[0] and score(other)[0] and score(m) != score(other):
            worse = min((m, other), key=score)['path']
        info = {
            'left': m['path'],
            'right': other['path'],
            'other': mid,
            'mid': m['id'],
            'lower_quality': worse,
            'similarity': similarity,
            'comparison': comparison,
        }
        proof = issue(
            sql,
            'pair/' + '/'.join(map(str, sorted((mid, m['id'])))),
            'identical' if match else 'similar',
            tags.get('title') or Path(m['path']).name,
            **info,
        )
        sql.executemany('INSERT OR IGNORE INTO refs47 VALUES(?,?)', [(mid, proof), (m['id'], proof)])


def forget(sql, mid):
    sql.execute('DELETE FROM music47 WHERE id=?', (mid,))
    sql.execute('DELETE FROM findings47 WHERE scope=?', ('file/' + str(mid),))
    for (proof,) in sql.execute('SELECT finding FROM refs47 WHERE mid=?', (mid,)).fetchall():
        sql.execute('DELETE FROM findings47 WHERE id=?', (proof,))
        sql.execute('DELETE FROM refs47 WHERE finding=?', (proof,))


def store(sql, source, task, evidence, min_cover):
    kind = ROOTS[source][0]
    evidence['checks']['cover_limit'] = min_cover
    mid = media48._write(sql, kind, source, media_key(source, task), **evidence)
    forget(sql, mid)
    row = media48.unpack(sql.execute(media48.SELECT + 'WHERE id=?', (mid,)).fetchone())
    checks = row['checks']
    tags = row['metadata']
    title = tags.get('title') or Path(task).name
    if checks['result'] in ('review', 'defect'):
        issue(sql, 'file/' + str(mid), checks['result'], title, reason=checks['reason'], path=row['path'], mid=mid)
    if kind == 'music':
        analysis = checks.get('audio66', {})
        if analysis.get('state') == 'suspect':
            issue(sql, 'file/' + str(mid), 'upconversion', title, path=row['path'], mid=mid, **analysis)
        cover = tags.get('cover')
        if cover is not None and min(cover['width'], cover['height']) < min_cover:
            issue(sql, 'file/' + str(mid), 'cover', title, cover=cover, path=row['path'], mid=mid)
        pairs(sql, row)
    return mid


def missing(sql, source):
    rows = sql.execute(
        """SELECT id,kind,item,path FROM media m WHERE source=? AND present=1
    AND NOT EXISTS(SELECT 1 FROM visited47 v WHERE v.source=m.source AND v.item=m.item) LIMIT 256""",
        (source,),
    ).fetchall()
    for mid, kind, item, path in rows:
        forget(sql, mid)
        media48._write(sql, kind, source, item, present=False)
        issue(sql, 'file/' + str(mid), 'missing_file', Path(path).name, mid=mid, path=path)
    return len(rows)
