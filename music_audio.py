"""Read-only source snapshots, bounded independent copies and decoded-audio proofs."""

import contextlib
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import threading
import time
import unicodedata

AUDIO = {'.mp3', '.flac'}
# WAV participates in intake and proof checks only. Generic tag editors
# and existing cleanup rules must not assume WAV supports MP3/FLAC edits.
IMPORT_AUDIO = AUDIO | {'.wav'}
RULE = 1


class Review(ValueError):
    """Incomplete or ambiguous evidence. Never interpreted as a defective file."""


def tool(name):
    """Preserve PATH resolution for standalone workers without the codec module."""
    if name not in ("ffmpeg", "ffprobe"):
        raise Review("Ungültiges Audioprogramm")
    if not (os.getenv("BA_FFMPEG_DIR") or os.getenv("BA_FFMPEG_AUTO_DOWNLOAD")):
        return name
    try:
        from codec25 import program
    except ModuleNotFoundError as exc:
        if exc.name != "codec25":
            raise
        return name
    return program(name)


class Retry(Review):
    """The package has not reached a stable state."""

    def __init__(self, message='', *, not_before=0):
        super().__init__(message)
        self.not_before = not_before


def mounted(path):
    if path in (Path('/music-stage'), Path('/music-library'), Path('/music-downloads')):
        try:
            with open('/proc/self/mountinfo', encoding='utf-8') as f:
                found = any(line.split()[4] == str(path) for line in f)
        except (OSError, IndexError):
            found = False
        if not found:
            raise Review('Erforderlicher Mount fehlt · ' + str(path))
    if not path.is_dir() or path.is_symlink():
        raise Review('Ordner nicht verfügbar · ' + str(path))
    return path


class Defect(Review):
    """Reproducible, positive defect in an independent copy."""


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def norm(text):
    return ' '.join(unicodedata.normalize('NFKC', str(text or '')).casefold().split())


def relative(path, base):
    if (
        not isinstance(path, str)
        or not path.startswith('/')
        or '\\' in path
        or any(ord(a) < 32 for a in path)
        or len(path) > 2048
        or any(p in ('', '.', '..') for p in path.split('/')[1:])
    ):
        raise Review('Ungültiger Medienpfad')
    try:
        rel = PurePosixPath(path).relative_to(base)
    except ValueError:
        raise Review('Pfad außerhalb des bestätigten Eingangs') from None
    if not rel.parts or len(rel.parts) > 18:
        raise Review('Kein eindeutiger Unterpfad')
    return rel


@contextlib.contextmanager
def opened(root, rel, directory=False):
    """openat each component without following symlinks, including final component."""
    mounted(root)
    relative('/' + str(rel), '/')
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with contextlib.ExitStack() as stack:
        fd = os.open(root, flags | os.O_DIRECTORY)
        stack.callback(os.close, fd)
        for part in Path(rel).parts:
            fd = os.open(part, flags, dir_fd=fd)
            stack.callback(os.close, fd)
        st = os.fstat(fd)
        if not (stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode)):
            raise Review('Unzulässiger Dateityp im Eingang')
        yield fd


def stamp(st):
    return [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_nlink]


def inventory(root, folder, cfg, *, allow_empty=False, collections=False):
    entries = {}
    count = 0

    def visit(fd, prefix, depth):
        nonlocal count
        if depth > 6:
            raise Review('Zu viele Unterordner für die automatische Prüfung')
        with os.scandir(fd) as files:
            for ent in files:
                count += 1
                name = (prefix / ent.name).as_posix()
                relative('/' + name, '/')
                if count > (8192 if collections else 1024):
                    raise Review('Paket für Einzelprüfung aufteilen')
                st = ent.stat(follow_symlinks=False)
                if collections and st.st_dev != device:
                    raise Review('Anderes Dateisystem im Sammelordner')
                if stat.S_ISDIR(st.st_mode):
                    sub = os.open(ent.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                    try:
                        visit(sub, prefix / ent.name, depth + 1)
                    finally:
                        os.close(sub)
                elif stat.S_ISREG(st.st_mode):
                    if name.lower().endswith(
                        ('.part', '.partial', '.crdownload', '.!qb', '.tmp', '.rar', '.zip')
                    ):
                        raise Retry('Nicht abgeschlossener oder noch verpackter Download')
                    now = time.time()
                    if st.st_mtime > now - cfg['quiet']:
                        # Do not let a future timestamp postpone work indefinitely.
                        ready_at = math.ceil(st.st_mtime + cfg['quiet']) if st.st_mtime <= now else 0
                        raise Retry('Ruhezeit noch nicht erreicht', not_before=ready_at)
                    entries[name] = stamp(st)
                else:
                    raise Review('Verknüpfung oder Sonderdatei im Download')

    with opened(root, folder, directory=True) as fd:
        device = os.fstat(fd).st_dev
        visit(fd, Path(), 0)
    audio = [v for k, v in entries.items() if Path(k).suffix.lower() in IMPORT_AUDIO]
    if (
        (not audio and not allow_empty)
        or len(audio) > cfg['max_tracks']
        or sum(v[2] for v in audio) > cfg['max_mb'] * 1048576
    ):
        raise Review('Kein unterstütztes Audio oder Paket über dem Größenlimit')
    return entries


def copy_checked(root, rel, target, expected=None, limit=2**31):
    with opened(root, rel) as fd:
        before = stamp(os.fstat(fd))
        if (expected is not None and before != expected) or not 0 < before[2] <= limit:
            raise Review('Datei geändert, leer oder über dem Größenlimit')
        if shutil.disk_usage(target.parent).free < before[2] + 128 * 1048576:
            raise Review('Zu wenig freier Speicher für eine unabhängige Arbeitskopie')
        sha = hashlib.sha256()
        with target.open('xb') as out:
            size = 0
            while chunk := os.read(fd, 512 * 1024):
                size += len(chunk)
                if size > before[2]:
                    raise Review('Datei wächst noch')
                sha.update(chunk)
                out.write(chunk)
            out.flush()
            os.fsync(out.fileno())
        if size != before[2] or before != stamp(os.fstat(fd)) or target.stat().st_nlink != 1:
            raise Review('Quelldatei oder Kopie wurde verändert')
        return sha.hexdigest()


def sha256_file(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def audio_proof(path, *, sampler=None):
    import imports25_audio
    if path.suffix.lower() in imports25_audio.DEMUX:
        return imports25_audio.proof(path)
    import mutagen

    item = mutagen.File(path, easy=True)
    if item is None or not item.info:
        raise Review('Audiometadaten fehlen')
    info = item.info
    rate, channels = info.sample_rate, info.channels
    fmt = path.suffix[1:].lower()
    bits = getattr(info, 'bits_per_sample', 16)
    if fmt not in ('flac', 'mp3') or bits not in (16, 24, 32) or not 1 <= channels <= 8 or rate <= 0:
        raise Review('Audioformat erfordert eine manuelle Prüfung')
    # Decode the entire stream. Restrict the demuxer and protocol to the local file.
    pcm = f's{bits}le'
    cmd = [
        tool('ffmpeg'),
        '-hide_banner',
        '-nostdin',
        '-loglevel',
        'error',
        '-xerror',
        '-err_detect',
        'explode',
        '-threads',
        '1',
        '-protocol_whitelist',
        'file',
        '-f',
        fmt,
        '-i',
        str(path),
        '-map',
        '0:a:0',
        '-f',
        pcm,
        '-',
    ]
    total = 0
    decoded = hashlib.sha256()
    md5 = hashlib.md5(usedforsecurity=False)  # FLAC STREAMINFO checksums
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        timer = threading.Timer(180, proc.kill)
        timer.start()
        try:
            while chunk := proc.stdout.read(262144):
                if sampler is not None:
                    sampler.feed(chunk, rate, channels, bits, info.length)
                decoded.update(chunk)
                md5.update(chunk)
                total += len(chunk)
            if proc.wait() or not total:
                raise Review('Volldekodierung fehlgeschlagen oder Zeitlimit erreicht')
        finally:
            timer.cancel()
    samples = total // (channels * bits // 8)
    if fmt == 'flac':
        if not info.total_samples or not info.md5_signature:
            raise Review('FLAC-Nachweis ohne Samplezahl oder Prüfsumme')
        if samples != info.total_samples or int(md5.hexdigest(), 16) != info.md5_signature:
            raise Defect('FLAC-Samplezahl oder PCM-Prüfsumme stimmt nicht')
    elif abs(samples / rate - info.length) > 1:
        raise Review('MP3-Framezahl oder Laufzeit unklar')
    tags = {k: str(v[0])[:512] for k, v in item.items() if v}
    return {
        'rate': rate,
        'channels': channels,
        'samples': samples,
        'pcm': decoded.hexdigest(),
        'tags': {
            k: tags.get(k, '')
            for k in (
                'title',
                'album',
                'artist',
                'albumartist',
                'genre',
                'discnumber',
                'tracknumber',
                'musicbrainz_albumid',
                'musicbrainz_trackid',
                'musicbrainz_releasetrackid',
            )
        },
        'bits': bits,
    }


def verify_copy(path, *, sampler=None):
    before = sha256_file(path)
    try:
        return audio_proof(path, sampler=sampler) if sampler is not None else audio_proof(path)
    except Defect as err:
        if sha256_file(path) != before:
            raise Review('Kopie hat sich verändert') from None
        try:
            audio_proof(path)
        except Defect as other:
            if str(err) == str(other) and before == sha256_file(path):
                raise
        raise Review('Abweichender Zweitbefund') from None


def sidecar(root, folder, entries, name, limit):
    if name not in entries or not 0 < entries[name][2] <= limit:
        return
    with opened(root, folder / name) as fd:
        if stamp(os.fstat(fd)) != entries[name]:
            raise Review('Begleitdatei geändert')
        return os.read(fd, limit)


def edit_copy(path, track, cfg, proof, root, folder, entries, *, external=None, overwrite=False, writer=None):
    if proof.get('unchanged'):
        if overwrite or track.get('old_id') or sha256_file(path)!=proof['unchanged']:
            raise Review('Weitere Audioformate können nur unverändert übernommen werden.')
        return {}
    import mutagen

    src = Path(track['file'])
    external = external or {}
    item = mutagen.File(path, easy=True)
    if item.tags is None:
        item.add_tags()
    edits = {}
    if cfg['tags']:
        for k, v in track['tags'].items():
            if v and (overwrite or not item.get(k)):
                if writer is None:
                    item[k] = [str(v)]
                edits[k] = str(v)
    album_changes = edits.copy() if writer is not None else {}
    version = writer(path, proof, album_changes) if album_changes else None
    if cfg['gain']:
        cmd = [
            tool('ffmpeg'),
            '-nostdin',
            '-hide_banner',
            '-nostats',
            '-threads',
            '1',
            '-protocol_whitelist',
            'file',
            '-f',
            path.suffix[1:].lower(),
            '-i',
            str(path),
            '-map',
            '0:a:0',
            '-af',
            'replaygain',
            '-f',
            'null',
            '-',
        ]
        msg = subprocess.run(
            cmd, check=True, timeout=180, stderr=subprocess.PIPE, stdout=subprocess.DEVNULL
        ).stderr.decode(errors='replace')
        for field in ('track_gain', 'track_peak'):
            val = re.search(field + r'\s*=\s*([+-]?\d+\.\d+(?: dB)?)', msg)
            if not val:
                raise Review('ReplayGain konnte nicht bestimmt werden')
            edits['replaygain_' + field] = val.group(1)
    if edits and writer is None:
        item.save()
    item = mutagen.File(path)
    if item.tags is None:
        item.add_tags()
    flac = path.suffix.lower() == '.flac'
    if cfg['gain']:
        for field in ('replaygain_track_gain', 'replaygain_track_peak'):
            if flac:
                item[field] = edits[field]
            else:
                from mutagen.id3 import TXXX

                item.tags.add(TXXX(encoding=3, desc=field, text=edits[field]))
    if cfg['lyrics']:
        lyrics = sidecar(root, folder, entries, str(src.with_suffix('.lrc')), 262144)
        remote = False
        if not lyrics and isinstance(external.get('lyrics'), str):
            value = external['lyrics'].encode()
            if 0 < len(value) <= 262144:
                lyrics = value
                remote = True
        if lyrics and not (item.get('lyrics') if flac else item.tags.getall('USLT')):
            lyrics = lyrics.decode('utf-8-sig')
            if flac:
                item['lyrics'] = lyrics
            else:
                from mutagen.id3 import USLT

                item.tags.add(USLT(encoding=3, text=lyrics))
            edits['lyrics'] = 'Webdienst' if remote else 'LRC'
    if cfg['cover'] and not (item.pictures if flac else item.tags.getall('APIC')):
        for name in ('cover.jpg', 'folder.jpg', 'cover.png', 'Webdienst'):
            if name == 'Webdienst':
                cover = external.get('cover')
                if not isinstance(cover, bytes) or len(cover) > 5 * 1048576:
                    continue
            else:
                cover = sidecar(root, folder, entries, str(src.parent / name), 5 * 1048576)
            if not cover or not cover.startswith((b'\xff\xd8\xff', b'\x89PNG\r\n\x1a\n')):
                continue
            mime = 'image/png' if cover[0] == 137 else 'image/jpeg'
            if flac:
                from mutagen.flac import Picture

                pic = Picture()
                pic.type, pic.mime, pic.data = 3, mime, cover
                item.add_picture(pic)
            else:
                from mutagen.id3 import APIC

                item.tags.add(APIC(encoding=3, mime=mime, type=3, data=cover))
            edits['cover'] = name
            break
    if edits and (writer is None or cfg['gain'] or 'lyrics' in edits or 'cover' in edits):
        item.save()
    if cfg['convert'] and flac:
        # Only lossless recompression. No MP3 → FLAC upconversion.
        out = path.with_suffix('.new.flac')
        subprocess.run(
            [
                tool('ffmpeg'),
                '-nostdin',
                '-v',
                'error',
                '-threads',
                '1',
                '-protocol_whitelist',
                'file',
                '-f',
                'flac',
                '-i',
                str(path),
                '-map',
                '0',
                '-c',
                'copy',
                '-c:a',
                'flac',
                '-compression_level',
                '8',
                str(out),
            ],
            check=True,
            timeout=180,
            stderr=subprocess.DEVNULL,
        )
        out.replace(path)
        edits['format'] = 'FLAC 8'
    if edits:
        after = audio_proof(path)
        if any(after[k] != proof[k] for k in ('samples', 'channels', 'rate', 'bits', 'pcm')):
            raise Review('Toninhalt der Arbeitskopie verändert')
        if version:
            if any(after['tags'].get(k) != v for k, v in (proof['tags'] | album_changes).items()):
                raise Review('Beets-Tags nach der Nachbearbeitung nicht bestätigt.')
            edits['writer'] = version
    return edits
