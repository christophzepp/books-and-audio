"""Private acoustic hints for detached downloads, never evidence for a write.

Chromaprint compares the first 45 s of local audio. Even an identical sample
does not establish the identity, edition, quality or integrity of a whole song.
No external lookup, media-library mount, artist metadata or token is needed.
"""

import argparse
import ctypes as C
import hashlib
import json
import os
import sqlite3
import stat
import subprocess
import sys
import time
from collections import Counter
from functools import lru_cache
from pathlib import Path

from codec25 import program
from music_audio import AUDIO, IMPORT_AUDIO, Review, digest, norm, opened, relative, stamp
from music_orphans40 import check_folder, need, path_root, snapshot, write_line

RATE = 11025
SECONDS = 45
MIN_SECONDS = 18
ALGORITHM = 1  # Chromaprint TEST2
SAMPLE_VERSION = (1, RATE, SECONDS, ALGORITHM)
MAX_DIFFERENCE_MS = 2000
MAX_RESULTS = 8
CACHE_ID = 0x42414643


@lru_cache(maxsize=1)
def _library():
    names = (
        ('libchromaprint.so.1',)
        if sys.platform != 'darwin'
        else (
            '/opt/homebrew/opt/chromaprint/lib/libchromaprint.dylib',
            '/usr/local/opt/chromaprint/lib/libchromaprint.dylib',
        )
    )
    for name in names:
        try:
            lib = C.CDLL(name)
            ptr, integer, word = C.c_void_p, C.c_int, C.c_uint32
            for symbol, result, *args in (
                ('new', ptr, integer),
                ('start', integer, ptr, integer, integer),
                ('feed', integer, ptr, C.POINTER(C.c_int16), integer),
                ('finish', integer, ptr),
                ('get_raw_fingerprint', integer, ptr, C.POINTER(C.POINTER(word)), C.POINTER(integer)),
                ('free', None, ptr),
                ('dealloc', None, ptr),
            ):
                function = getattr(lib, 'chromaprint_' + symbol)
                function.restype = result
                function.argtypes = args
            return lib
        except (AttributeError, OSError):
            continue
    raise Review('Lokale Chromaprint-Bibliothek fehlt')


def _fingerprint(pcm):
    need(
        sys.byteorder == 'little'
        and len(pcm) % 2 == 0
        and MIN_SECONDS * RATE * 2 <= len(pcm) <= SECONDS * RATE * 2,
        'Audioprobe ist zu kurz oder nicht lesbar',
    )
    lib = _library()
    audio = (C.c_int16 * (len(pcm) // 2)).from_buffer_copy(pcm)
    raw, count = C.POINTER(C.c_uint32)(), C.c_int()
    ctx = lib.chromaprint_new(ALGORITHM)
    need(ctx, 'Chromaprint konnte nicht starten')
    try:
        need(
            lib.chromaprint_start(ctx, RATE, 1)
            and lib.chromaprint_feed(ctx, audio, len(audio))
            and lib.chromaprint_finish(ctx)
            and lib.chromaprint_get_raw_fingerprint(ctx, C.byref(raw), C.byref(count))
            and raw
            and 100 <= count.value <= 400,
            'Unvollständiger Fingerabdruck',
        )
        # Very quiet tracks and continuous tones can have near-identical hashes.
        need(len(set(raw[: count.value])) >= count.value // 4, 'Zu wenig Klangvariation')
        return C.string_at(raw, count.value * 4)
    finally:
        if raw:
            lib.chromaprint_dealloc(raw)
        lib.chromaprint_free(ctx)


def _sample(fd, extension):
    # The only input is the descriptor verified by opened(). Pin the demuxer,
    # disable protocol nesting and never provision a binary during this pass.
    # Containers with metadata at the end (e.g. M4A) need seekable stdin.
    if extension in AUDIO:
        protocol, source, demux = 'pipe', 'pipe:0', extension[1:]
    else:
        from imports25_audio import DEMUX

        protocol, source = 'fd', 'fd:'
        demux = DEMUX.get(extension) or {
            '.aifc': 'aiff', '.m4b': 'mov', '.m4p': 'mov', '.m4r': 'mov', '.alac': 'mov',
            '.mp4a': 'mov', '.mp1': 'mp3', '.mp2': 'mp3', '.mpa': 'mp3', '.mp+': 'mpc',
            '.mpp': 'mpc', '.oga': 'ogg', '.spx': 'ogg', '.weba': 'matroska',
            '.wave': 'wav', '.ra': 'rm', '.dtshd': 'dts', '.ofr': 'ofr', '.ofs': 'ofr',
            '.ac3': 'ac3', '.amr': 'amr', '.au': 'au', '.caf': 'caf', '.dff': 'iff',
            '.dsf': 'dsf', '.dts': 'dts', '.mpc': 'mpc', '.tak': 'tak', '.tta': 'tta',
        }.get(extension)
        need(demux, 'Kein freigegebenes Audioformat')
    cmd = [
        program('ffmpeg', provision=False),
        '-nostdin',
        '-hide_banner',
        '-v',
        'error',
        '-xerror',
        '-err_detect',
        'explode',
        '-threads',
        '1',
        '-filter_threads',
        '1',
        '-protocol_whitelist',
        protocol,
        '-f',
        demux,
        '-i',
        source,
        '-map',
        '0:a:0',
        '-t',
        str(SECONDS),
        '-ac',
        '1',
        '-ar',
        str(RATE),
        '-f',
        's16le',
        'pipe:1',
    ]
    try:
        result = subprocess.run(
            cmd, check=False, stdin=fd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=40
        )
    except (OSError, subprocess.SubprocessError):
        raise Review('Audioprobe konnte nicht dekodiert werden') from None
    need(result.returncode == 0, 'Audioprobe nicht vollständig dekodiert')
    return hashlib.sha256(result.stdout).hexdigest(), _fingerprint(result.stdout)


def compare(left, right):
    """Align ±12 words. Positive offset skips leading words in the right sample."""
    need(
        all(isinstance(x, bytes) and 400 <= len(x) <= 1600 and len(x) % 4 == 0 for x in (left, right)),
        'Beschädigter Fingerabdruck',
    )
    a, b = int.from_bytes(left, 'little'), int.from_bytes(right, 'little')
    best = None
    # Compare complete 32-bit Chromaprint subfingerprints at each alignment.
    # A single integer XOR and bit_count keep this independent of NumPy.
    for shift in range(-12, 13):
        i, j = max(-shift, 0), max(shift, 0)
        n = min(len(left) // 4 - i, len(right) // 4 - j)
        if n * 4 < 0.88 * max(len(left), len(right)):
            continue
        width = 32 * n
        delta = ((a >> (32 * i)) ^ (b >> (32 * j))) & ((1 << width) - 1)
        score = 1 - delta.bit_count() / width
        if score < 0.92:
            continue
        # Reject shared intros with different music towards the end.
        third = width // 3
        mask = (1 << third) - 1
        if any(((delta >> (third * k)) & mask).bit_count() > 0.12 * third for k in range(3)):
            continue
        best = max(best or (0, 0, 0), (score, -abs(shift), shift))
    if best:
        # TEST2 uses a 4096-sample frame with 2731 samples of overlap.
        return round(best[0], 5), round(best[2] * 1365 * 1000 / RATE)
    return None


def _allowed(rel, guard):
    return guard is None or (
        rel.parts[0] in guard['scope'] and norm(rel.parts[0]) not in guard['active']
    )


def _private_file(path):
    path = Path(path).absolute()
    need(path.resolve() == path, 'Verlinktes Fingerabdruckziel')
    if not path.exists():
        os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600))
    s = path.lstat()
    need(
        stat.S_ISREG(s.st_mode)
        and s.st_nlink == 1
        and s.st_uid == os.geteuid()
        and not s.st_mode & 0o077,
        'Fingerabdruckspeicher muss privat sein',
    )
    return path


class Fingerprints:
    """One private NVMe index per operator. No background traversal or cleanup."""

    def __init__(self, cache):
        self.cache = Path(cache).absolute()

    def __enter__(self):
        self.db = sqlite3.connect(_private_file(self.cache), timeout=3)
        try:
            self.db.execute('PRAGMA trusted_schema=OFF')
            # Never migrate an unrelated database if a wrong path was supplied.
            if self.db.execute('PRAGMA application_id').fetchone()[0] != CACHE_ID:
                need(self.cache.stat().st_size == 0, 'Kein leerer Fingerabdruckspeicher')
                self.db.execute(f'PRAGMA application_id={CACHE_ID}')
            self.db.executescript("""
                PRAGMA cache_size=-4096;
                CREATE TABLE IF NOT EXISTS fp43 (
                    scope TEXT NOT NULL, rel TEXT NOT NULL, source TEXT NOT NULL,
                    ms INTEGER NOT NULL, pcm TEXT NOT NULL, words BLOB NOT NULL,
                    PRIMARY KEY (scope, rel)
                );
                CREATE INDEX IF NOT EXISTS fp43_time ON fp43(scope,ms);
            """)
        except Exception:
            self.db.close()
            raise
        return self

    def __exit__(self, *exc):
        self.db.close()

    def _matches(self, root, scope, rel, ms, key, words, guard):
        # Bound work even with a huge folder of identically sized clips. Always
        # check exact PCM first, regardless of ties in the duration shortlist.
        candidates = self.db.execute(
            """
            SELECT rel,source,pcm,words FROM fp43
             WHERE scope=? AND rel<>? AND ms BETWEEN ? AND ?
             ORDER BY (pcm=?) DESC, abs(ms-?), rel LIMIT 128
        """,
            (scope, str(rel), ms - MAX_DIFFERENCE_MS, ms + MAX_DIFFERENCE_MS, key, ms),
        )
        result = []
        for other, source, pcm, previous in candidates:
            path = relative('/' + other, '/')
            if not _allowed(path, guard):
                continue
            aligned = compare(words, previous)
            if not aligned:
                continue
            try:
                with opened(root, path) as fd:
                    if digest(stamp(os.fstat(fd))) != source:
                        continue
            except (OSError, Review):
                continue
            score, offset = aligned
            result.append(
                {
                    'path': other,
                    'score': score,
                    'offset': offset,
                    'kind': 'identical_sample' if key == pcm else 'similar',
                }
            )
        result.sort(key=lambda x: (x['kind'] != 'identical_sample', -x['score'], x['path']))
        return result[:MAX_RESULTS]

    def observe(self, root, rel, signature, ms, *, guard=None):
        root = path_root(root)
        rel = relative('/' + str(rel), '/')
        need(
            not self.cache.is_relative_to(root) and _allowed(rel, guard),
            'Eingang geschützt oder Speicher im Downloadordner',
        )
        extension = rel.suffix.lower()
        need(
            extension in IMPORT_AUDIO and type(ms) is int and MIN_SECONDS * 1000 <= ms < 86400000,
            'Laufzeit oder Audioformat nicht geeignet',
        )
        scope = digest([str(root), SAMPLE_VERSION])
        source = digest(signature)
        with opened(root, rel) as fd:
            need(
                stamp(os.fstat(fd)) == signature and signature[-1] == 1, 'Quelle geändert oder verknüpft'
            )
            cached = self.db.execute(
                'SELECT pcm,words FROM fp43 WHERE scope=? AND rel=? AND source=? AND ms=?',
                (scope, str(rel), source, ms),
            ).fetchone()
            key, words = cached or _sample(fd, extension)
            matches = self._matches(root, scope, rel, ms, key, words, guard)
            # Also catch a directory swap: an open descriptor can keep pointing
            # to the old, unchanged source while its path names another file.
            with opened(root, rel) as current:
                need(
                    stamp(os.fstat(current)) == stamp(os.fstat(fd)) == signature,
                    'Quelle während der Analyse geändert',
                )
        if not cached:
            with self.db:
                self.db.execute(
                    'INSERT OR REPLACE INTO fp43 VALUES (?,?,?,?,?,?)',
                    (scope, str(rel), source, ms, key, words),
                )
        return {'status': 'cached' if cached else 'indexed', 'key': key, 'matches': matches}


def _manifest(src, start, candidates_only):
    while raw := src.readline(16 * 1024**2 + 1):
        need(
            len(raw) <= 16 * 1024**2 and stamp(os.fstat(src.fileno())) == start,
            'Bestandsliste geändert oder Zeile zu groß',
        )
        doc = json.loads(raw)
        if doc.get('status') != 'scanned':
            continue
        folder = check_folder(doc['folder'])
        if doc.get('prefix'):
            folder = str(relative('/' + doc['prefix'] + '/' + folder, '/'))
        for item in doc['files']:
            if candidates_only and item.get('action') != 'candidate':
                continue
            name = item['path']
            rel = relative('/' + folder + '/' + name, '/')
            yield rel, doc['entries'][name], item


def scan(args):
    root = path_root(args.root)
    for path in (args.out, args.cache):
        need(
            not path.resolve().is_relative_to(root) and path.absolute() == path.resolve(),
            'Berichte und Cache getrennt von den Downloads speichern',
        )
    need(
        len({p.resolve() for p in (args.manifest, args.guard, args.out, args.cache)}) == 4
        and args.manifest.is_file()
        and not args.manifest.is_symlink(),
        'Ungültige Berichtspfade',
    )
    guard = snapshot(args.guard, 600)
    refresh = time.monotonic() + 30
    with args.manifest.open('rb') as src:
        start = stamp(os.fstat(src.fileno()))
        need(hashlib.file_digest(src, 'sha256').hexdigest() == args.proof, 'Bestandsliste geändert')
        src.seek(0)
        return _scan_entries(args, root, guard, refresh, _manifest(src, start, args.candidates_only))


def _scan_entries(args, root, guard, refresh, entries):
    counts = Counter()
    with Fingerprints(args.cache) as index, args.out.open('x') as out:
        os.fchmod(out.fileno(), 0o600)
        for i, (rel, signature, item) in enumerate(entries):
            if i < args.offset:
                continue
            if args.limit and i >= args.offset + args.limit:
                break
            if time.monotonic() >= refresh:
                guard = snapshot(args.guard, 600)
                refresh = time.monotonic() + 30
            row = {
                'folder': rel.parts[0],
                'path': str(Path(*rel.parts[1:])),
                'ms': item.get('ms'),
                'action': item.get('action'),
            }
            try:
                target = item.get('target') or {}
                need(
                    item.get('action') != 'active_album'
                    and target.get('albumId') not in guard['albums'],
                    'Album in der Warteschlange',
                )
                ev = index.observe(root, rel, signature, row['ms'], guard=guard)
            except (Review, OSError) as exc:
                ev = {
                    'status': 'held',
                    'error': str(exc) if type(exc) is Review else type(exc).__name__,
                    'matches': [],
                }
            write_line(out, {**row, **ev})
            counts[ev['status']] += 1
            if ev['matches']:
                counts['with_matches'] += 1
        os.fsync(out.fileno())
    return {'observed_only': True, 'sample_seconds': SECONDS, 'counts': dict(counts)}


def main():
    parser = argparse.ArgumentParser(description='Books & Audio · lokale Klangähnlichkeit auf der NVMe')
    for flag in ('root', 'manifest', 'guard', 'cache', 'out'):
        parser.add_argument('--' + flag, type=Path, required=True)
    parser.add_argument('--proof', required=True)
    parser.add_argument('--candidates-only', action='store_true')
    parser.add_argument('--offset', type=int, default=0)
    parser.add_argument('--limit', type=int)
    args = parser.parse_args()
    if args.offset < 0 or args.limit is not None and args.limit < 1:
        parser.error('Ungültiger Start oder Umfang')
    os.umask(0o077)
    print(json.dumps(scan(args)))


if __name__ == '__main__':
    main()
