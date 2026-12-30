"""Read-only recursive inventory of one local filesystem.

Always enumerate directories afresh. Reuse metadata and optional audio hashes
only for the very same file stamp. Neither a filename nor this report is a
grant to modify, import or retire media. Interrupted runs reuse the private
SQLite sidecar. A completed enumeration atomically replaces its own JSONL.
"""

import argparse
import contextlib
import fcntl
import hashlib
import json
import math
import os
import sqlite3
import stat
import tempfile
from collections import Counter
from pathlib import Path

import mutagen
import music_wave53

from music_audio import Review, digest, mounted, stamp
from music_orphans40 import TAGS, need, path_root

AUDIO = frozenset(
    '.aac .ac3 .aif .aifc .aiff .alac .amr .ape .au .caf .dff .dsf .dts .dtshd .eac3 .flac '  # noqa: SIM905
    '.m4a .m4b .m4p .m4r .mka .mp1 .mp2 .mp3 .mp4a .mpa .mpc .mpp .mp+ .oga .ogg .opus '
    '.ofr .ofs .ra .spx .tak .tta .wav .wave .weba .wma .wv'.split()
)
FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
DB_ID = 0x42415044
VERSION = 1

# Native ID3 in WAV/AIFF, APEv2, Vorbis Comments and ASF use different names.
ALIASES = {
    'artist': ('tpe1', 'author'),
    'albumartist': ('tpe2', 'album artist', 'wm/albumartist'),
    'album': ('talb', 'wm/albumtitle'),
    'title': ('tit2',),
    'discnumber': ('tpos', 'disc', 'wm/partofset'),
    'tracknumber': ('trck', 'track', 'wm/tracknumber'),
    'musicbrainz_albumid': ('txxx:musicbrainz album id', 'musicbrainz album id', 'musicbrainz/album id'),
    'musicbrainz_trackid': (
        'ufid:http://musicbrainz.org',
        'txxx:musicbrainz track id',
        'musicbrainz track id',
        'musicbrainz/track id',
    ),
    'musicbrainz_releasetrackid': (
        'txxx:musicbrainz release track id',
        'musicbrainz release track id',
        'musicbrainz/release track id',
    ),
}


class _Reader:
    """Bound metadata reads, including artwork in malformed containers."""

    def __init__(self, src, ext):
        self.src = src
        self.name = 'input' + ext
        self.left = 32 * 1024**2
        self.seek = src.seek
        self.tell = src.tell

    def read(self, n=-1):
        need(n <= self.left, 'Metadaten zu groß')
        data = self.src.read(self.left + 1 if n < 0 else n)
        self.left -= len(data)
        need(self.left >= 0, 'Metadaten zu groß')
        return data


def _metadata(src, ext):
    src.seek(0)
    legacy = music_wave53.probe(src) if ext.lower() in ('.wav', '.wave') else None
    if legacy is not None:
        audio, ms = legacy.tags, legacy.duration_ms
    else:
        audio = mutagen.File(_Reader(src, ext), easy=True)
        need(audio is not None and audio.info and math.isfinite(audio.info.length), 'Audio nicht lesbar')
        ms = round(audio.info.length * 1000)
    need(0 < ms < 86400000, 'Laufzeit unklar')
    tags = {}
    ambiguous = []
    keys = {str(k).casefold(): k for k in audio}
    for key in TAGS:
        values = set()
        for alias in (key, *ALIASES[key]):
            if alias not in keys:
                continue
            field = audio[keys[alias]]
            field = getattr(field, 'text', getattr(field, 'data', field))
            for val in field if isinstance(field, (list, tuple)) else [field]:
                text = val.decode('ascii') if isinstance(val, bytes) else str(val)
                values.update(s.strip() for s in text.split('\0') if s.strip())
        if len(values) > 1 or any(len(s) > 512 or not s.isprintable() for s in values):
            ambiguous.append(key)
            values.clear()
        tags[key] = next(iter(values), '')
    return {
        'status': 'audio',
        'tags': tags,
        'ms': ms,
        'ambiguous': ambiguous,
        'codec': 'WAVE' if legacy else type(audio).__name__,
        **({'legacy_wave53': True} if legacy else {}),
    }


def _sniff(fd):
    b = os.pread(fd, 64, 0)
    for header, ext in (
        (b'fLaC', '.flac'),
        (b'ID3', '.mp3'),
        (b'MAC ', '.ape'),
        (b'wvpk', '.wv'),
        (b'DSD ', '.dsf'),
        (b'TTA1', '.tta'),
        (b'OggS', '.ogg'),
    ):
        if b.startswith(header):
            return '.opus' if header == b'OggS' and b'OpusHead' in b else ext
    if b[:4] in (b'RIFF', b'RF64') and b[8:12] == b'WAVE':
        return '.wav'
    if b[:4] == b'FORM' and b[8:12] in (b'AIFF', b'AIFC'):
        return '.aiff'
    if b[4:8] == b'ftyp' and b[8:11] in (b'M4A', b'M4B'):
        return '.m4a'
    if len(b) >= 4 and b[0] == 255 and b[1] & 224 == 224:
        return '.aac' if b[1] & 6 == 0 else '.mp3'
    return ''


def _row(path, sig, status, **extras):
    return {
        'path': path,
        'stamp': sig,
        'size': sig[2] if sig else 0,
        'ext': Path(path).suffix.lower(),
        'tags': {},
        'ambiguous': [],
        'ms': None,
        'sha256': None,
        'status': status,
        **extras,
    }


def _inspect(parent, name, path, sig, sha256):
    ext = Path(name).suffix.lower()
    with os.fdopen(os.open(name, FLAGS, dir_fd=parent), 'rb') as src:
        observed = os.fstat(src.fileno())
        need(stat.S_ISREG(observed.st_mode) and stamp(observed) == sig, 'changed')
        if not ext:
            ext = _sniff(src.fileno())
        elif ext == '.wvp':
            # Require WavPack magic before interpreting this alternate suffix.
            ext = '.wv' if os.pread(src.fileno(), 4, 0) == b'wvpk' else ''
        elif ext == '.iso' and os.pread(src.fileno(), 8, 510 * 2048) == b'SACDMTOC':
            # A disc image is not an individual track and cannot enter automatic import.
            ext = '.sacd'
        row = _row(path, sig, 'other')
        if ext == '.sacd' and Path(name).suffix.lower() == '.iso':
            row.update(status='audio_disc', codec='SACD', sniffed=True)
        elif ext in AUDIO:
            row.update(ext=ext, sniffed=ext != Path(name).suffix.lower())
            try:
                row.update(_metadata(src, ext))
            except OSError:
                # A temporary I/O error is never a cached media defect.
                raise
            except Exception as exc:  # noqa: BLE001 - malformed tags raise codec-specific exceptions.
                row.update(status='unreadable', error=type(exc).__name__)
        if sha256 and row['status'] != 'other':
            src.seek(0)
            row['sha256'] = hashlib.file_digest(src, 'sha256').hexdigest()
        need(
            stamp(os.fstat(src.fileno())) == sig
            and stamp(os.stat(name, dir_fd=parent, follow_symlinks=False)) == sig,
            'changed',
        )
        return row


def _walk(fd, root_dev, seen, base='', depth=0):
    before = stamp(os.fstat(fd))
    try:
        with os.scandir(fd) as children:
            names = sorted(x.name for x in children)
    except OSError:
        yield _row(base, None, 'unsafe', error='directory_unreadable')
        return
    for name in names:
        path = base + '/' + name if base else name
        sig = None
        try:
            st = os.stat(name, dir_fd=fd, follow_symlinks=False)
            sig = stamp(st)
            if stat.S_ISLNK(st.st_mode):
                yield _row(path, sig, 'unsafe', error='symlink')
            elif st.st_dev != root_dev:
                yield _row(path, sig, 'unsafe', error='filesystem')
            elif not path.replace('\u00a0', ' ').isprintable():
                yield _row(path, sig, 'unsafe', error='name')
            elif stat.S_ISDIR(st.st_mode):
                if st.st_ino in seen or depth >= 96:
                    yield _row(path, sig, 'unsafe', error='cycle_or_depth')
                    continue
                child = os.open(name, FLAGS | os.O_DIRECTORY, dir_fd=fd)
                try:
                    need(stamp(os.fstat(child)) == sig, 'changed')
                    seen.add(st.st_ino)
                    yield from _walk(child, root_dev, seen, path, depth + 1)
                finally:
                    os.close(child)
            elif stat.S_ISREG(st.st_mode):
                yield fd, name, path, sig
            else:
                yield _row(path, sig, 'unsafe', error='special')
        except (OSError, Review):
            yield _row(path, sig, 'unsafe', error='unavailable_or_changed')
    if stamp(os.fstat(fd)) != before:
        yield _row(base, before, 'unsafe', error='directory_changed')


def _ownership(path):
    if not os.path.lexists(path):
        return ''
    s = path.lstat()
    need(
        stat.S_ISREG(s.st_mode)
        and s.st_nlink == 1
        and s.st_uid == os.geteuid()
        and not s.st_mode & 0o077,
        'Privates Inventarziel erforderlich',
    )
    return digest(stamp(s)[:4])


@contextlib.contextmanager
def _cache(out, scope):
    cache = out.with_name(out.name + '.cache.sqlite')
    if not _ownership(cache):
        os.close(os.open(cache, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600))
    with os.fdopen(
        os.open(str(cache) + '.lock', os.O_RDONLY | os.O_NOFOLLOW | os.O_CREAT | os.O_NONBLOCK, 0o600),
        'rb',
    ) as lock:
        need(stat.S_ISREG(os.fstat(lock.fileno()).st_mode), 'Inventarsperre ungültig')
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with contextlib.closing(sqlite3.connect(cache)) as db:
            db.execute('PRAGMA trusted_schema=OFF')
            if db.execute('PRAGMA application_id').fetchone()[0] != DB_ID:
                need(cache.stat().st_size == 0, 'Fremder Inventarspeicher')
                db.execute(f'PRAGMA application_id={DB_ID}')
            db.executescript("""PRAGMA cache_size=-8192;
                CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
                CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, signature TEXT, data TEXT);""")
            meta = dict(db.execute('SELECT k,v FROM meta'))
            need(meta.get('scope', scope) == scope, 'Anderer Datenträger oder Ordner')
            old = _ownership(out)
            need(not old or old in (meta.get('last'), meta.get('pending')), 'Fremdes Berichtsziel')
            db.execute("INSERT OR REPLACE INTO meta VALUES('scope',?)", (scope,))
            db.commit()
            yield db, old


def scan(root, out, *, sha256=False, all_files=False, limit=None, hardlinks=False, sniff=False):
    """limit counts newly examined audio candidates. A repeat reuses stable rows."""
    root = mounted(path_root(root))
    out = Path(out).absolute()
    need(
        out.resolve() == out and not out.is_relative_to(root), 'Inventar außerhalb der Medien speichern'
    )
    need(limit is None or type(limit) is int and limit > 0, 'Ungültige Blockgröße')
    stats = Counter()
    proof = hashlib.sha256()
    size = 0
    complete = True
    with contextlib.ExitStack() as stack:
        fd = os.open(root, FLAGS | os.O_DIRECTORY)
        stack.callback(os.close, fd)
        s = os.fstat(fd)
        scope = digest([str(root), s.st_dev, s.st_ino])
        db, old = stack.enter_context(_cache(out, scope))
        temp = stack.enter_context(
            tempfile.NamedTemporaryFile(
                mode='w', encoding='utf-8', dir=out.parent, delete=False, prefix='.inventory44-'
            )
        )
        tmp = Path(temp.name)
        stack.callback(tmp.unlink, missing_ok=True)
        walk = stack.enter_context(contextlib.closing(_walk(fd, s.st_dev, {s.st_ino})))
        for item in walk:
            if isinstance(item, dict):
                row = item
            else:
                parent, name, path, sig = item
                ext = Path(name).suffix.lower()
                if sig[-1] != 1 and not hardlinks:
                    row = _row(path, sig, 'unsafe', error='hardlink')
                elif ext not in AUDIO and not (sniff and ext in ('', '.wvp', '.iso')):
                    row = _row(path, sig, 'other')
                else:
                    # Previously cached WAVs may lack a recording ID hidden by
                    # a non-standard trailer. Keep other formats warm.
                    version = 2 if ext in ('.wav', '.wave', '') else VERSION
                    signature = digest([version, sig])
                    result = db.execute(
                        'SELECT data FROM files WHERE path=? AND signature=?', (path, signature)
                    ).fetchone()
                    row = json.loads(result[0]) if result else None
                    if row and (not sha256 or row['sha256'] or row['status'] == 'other'):
                        stats['cached'] += 1
                    else:
                        if limit and stats['examined'] >= limit:
                            complete = False
                            break
                        stats['examined'] += 1
                        try:
                            row = _inspect(parent, name, path, sig, sha256)
                        except (OSError, Review):
                            row = _row(path, sig, 'unsafe', error='unavailable_or_changed')
                        if row['status'] != 'unsafe':
                            db.execute(
                                'INSERT OR REPLACE INTO files VALUES (?,?,?)',
                                (path, signature, json.dumps(row, ensure_ascii=True)),
                            )
                        if stats['examined'] % 50 == 0:
                            db.commit()
            stats[row['status']] += 1
            if row['status'] in ('audio', 'unreadable', 'audio_disc'):
                size += row['size']
            if row.get('error') in (
                'directory_changed',
                'directory_unreadable',
                'unavailable_or_changed',
            ):
                complete = False
            if row['status'] != 'other' or all_files:
                line = json.dumps(row, ensure_ascii=True, separators=(',', ':')) + '\n'
                proof.update(line.encode('ascii'))
                temp.write(line)
        temp.flush()
        os.fsync(temp.fileno())
        need(
            _ownership(out) == old and stamp(root.stat())[:2] == [s.st_dev, s.st_ino],
            'Quelle oder Bericht geändert',
        )
        db.execute("DELETE FROM meta WHERE k='complete'")
        db.execute("INSERT OR REPLACE INTO meta VALUES('pending',?)", (_ownership(tmp),))
        db.commit()
        os.replace(tmp, out)
        if complete:
            db.execute("INSERT OR REPLACE INTO meta VALUES('complete',?)", (proof.hexdigest(),))
        db.execute("INSERT OR REPLACE INTO meta VALUES('last',?)", (_ownership(out),))
        db.commit()
    return {
        'observed_only': True,
        'complete': complete,
        'counts': dict(stats),
        'audio_bytes': size,
        'proof': proof.hexdigest(),
    }


def main():
    parser = argparse.ArgumentParser(description='Books & Audio · lokales Musikinventar')
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--limit', type=int)
    for flag in ('sha256', 'all-files', 'hardlinks', 'sniff'):
        parser.add_argument('--' + flag, action='store_true')
    os.umask(0o077)
    print(json.dumps(scan(**vars(parser.parse_args()))))


if __name__ == '__main__':
    main()
