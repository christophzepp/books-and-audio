"""Read-only, fail-closed local audio validation. Never alters a file or its tags."""
import os
import re
import shutil
import stat
import subprocess
from typing import NamedTuple


FORMATS = {
    '.flac':'flac', '.mp3':'mp3', '.mp2':'mp3',
    '.m4a':'mov', '.m4b':'mov', '.m4p':'mov', '.alac':'mov',
    '.ogg':'ogg', '.oga':'ogg', '.opus':'ogg', '.wma':'asf',
    '.wav':'wav', '.wv':'wv', '.ape':'ape',
    '.aif':'aiff', '.aiff':'aiff', '.aifc':'aiff',
    '.aac':'aac', '.mka':'matroska',
}


class Window(NamedTuple):
    end: int
    verdict: str
    bits: int = 0
    channels: int = 0
    samples: int = 0
    md5: str = ''
    ape: dict = None


class _Unknown(Exception):
    pass


class _Damaged(Exception):
    pass


def _read(f, offset, n):
    if offset < 0:
        raise _Unknown
    f.seek(offset)
    b = f.read(n)
    if len(b) != n:
        raise _Unknown
    return b


def _prefix(f, size):
    h = _read(f, 0, 10)
    if h[:3] != b'ID3':
        return 0
    if h[3] not in (2, 3, 4) or any(x >= 128 for x in h[6:10]):
        raise _Unknown
    end = 10 + sum(x << (7 * i) for i, x in enumerate(reversed(h[6:10])))
    if h[3] == 4 and h[5] & 16:
        if _read(f, end, 10) != b'3DI' + h[3:]:
            raise _Unknown
        end += 10
    if end >= size:
        raise _Unknown
    return end


def _flac(f, first, end, tagged):
    h = _read(f, first, 42)
    if h[:4] != b'fLaC' or h[4] & 127 or h[5:8] != b'\x00\x00\x22':
        raise _Unknown
    info = int.from_bytes(h[18:26], 'big')
    samples = info & ((1 << 36) - 1)
    bits = 1 + ((info >> 36) & 31)
    channels = 1 + ((info >> 41) & 7)
    if not (info >> 44) or bits not in (16, 24, 32):
        raise _Unknown
    md5 = h[26:42].hex()
    if not samples or (tagged and md5 == '0' * 32):
        # Without a reference hash the tag exception cannot certify the audio.
        raise _Unknown
    return Window(end, 'ok_id3v1' if tagged else 'ok', bits, channels, samples, md5 if md5 != '0' * 32 else '')


def _lyrics(f, end):
    if end < 26 or _read(f, end-9, 9) != b'LYRICS200':
        return end
    raw = _read(f, end-15, 6)
    if not raw.isdigit():
        raise _Unknown
    n = int(raw)
    if n < 11 or n > end-15:
        raise _Unknown
    payload = _read(f, end-15-n, n)
    if not payload.startswith(b'LYRICSBEGIN'):
        raise _Unknown
    pos = 11
    while pos < n:
        field = payload[pos:pos+8]
        if not re.fullmatch(rb'[A-Z]{3}[0-9]{5}', field):
            raise _Unknown
        pos += 8 + int(field[3:])
    if pos != n:
        raise _Unknown
    return end - 15 - n


def _mgix_pcm(f, end):
    """Confirm an exact MP3 trailer exception without changing the file."""
    exe = shutil.which('ffmpeg')
    if not exe:
        raise _Unknown
    fd = f.fileno()
    root = '/proc/self/fd' if os.path.isdir('/proc/self/fd') else '/dev/fd'
    url = root + '/' + str(fd)
    audio_url = 'subfile,,start,0,end,' + str(end) + ',,:' + url

    def digest(source):
        # /dev/fd on macOS can share the descriptor's seek position.
        os.lseek(fd, 0, os.SEEK_SET)
        cmd = [exe, '-nostdin', '-v', 'error', '-xerror', '-err_detect', 'crccheck+explode',
               '-threads', '1', '-protocol_whitelist', 'file,subfile', '-f', 'mp3', '-i', source,
               '-map', '0:a:0', '-c:a', 'pcm_s32le', '-threads', '1',
               '-f', 'hash', '-hash', 'sha256', 'pipe:1']
        run = subprocess.run(cmd, pass_fds=(fd,), stdin=subprocess.DEVNULL, capture_output=True,
                             timeout=300, env={k:v for k,v in os.environ.items() if k != 'FFREPORT'})
        sha = run.stdout.strip()
        if not re.fullmatch(rb'SHA256=[a-f0-9]{64}', sha) or sha == (
                b'SHA256=e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855'):
            raise _Unknown
        if run.returncode or run.stderr:
            # Only the untrimmed comparison can encounter the known header error.
            # 183 is FFmpeg's exit status for AVERROR_INVALIDDATA on this system.
            lines = run.stderr.splitlines()
            if source != url or run.returncode != 183 or not lines or not re.fullmatch(
                    rb'\[mp3(?:float)? @ 0x[a-fA-F0-9]+\] Header missing', lines[0]):
                raise _Unknown
            if any(not line.endswith((b'Invalid data found when processing input',
                                      b'-1094995529 (Invalid data found when processing input)'))
                   for line in lines[1:]):
                raise _Unknown
        return sha

    if digest(audio_url) != digest(url):
        raise _Unknown


def apev2(f, end):
    """Recognize only a complete APEv2 trailer, immediately before optional ID3v1.
    The returned boundary is a candidate until every preceding MP3 frame validates.
    Binary fields are skipped by length and external references are never followed.
    """
    import struct
    if end < 32 or _read(f, end - 32, 8) != b'APETAGEX':
        return end, {}
    footer = _read(f, end - 32, 32)
    magic, version, size, count, flags, reserved = struct.unpack('<8s4I8s', footer)
    if (version != 2000 or reserved != bytes(8) or flags not in (0, 0x80000000)
            or not 32 < size <= min(end, 32 * 1024 * 1024)
            or not 1 <= count <= min(4096, (size - 32) // 11)):
        raise _Unknown
    pos = end - size
    boundary = pos
    if flags:
        boundary -= 32
        want = footer[:20] + struct.pack('<I', flags | 0x20000000) + footer[24:]
        if _read(f, boundary, 32) != want:
            raise _Unknown
    stop = end - 32
    seen = set()
    fields = {}
    keep = {'title','artist','album','album artist','track','disc','musicbrainz_trackid',
            'musicbrainz_albumid','musicbrainz_albumartistid','musicbrainz_releasetrackid',
            'musicbrainz_releasegroupid','musicbrainz_artistid','isrc'}
    for _ in range(count):
        if stop - pos < 11:
            raise _Unknown
        length, attr = struct.unpack('<II', _read(f, pos, 8))
        pos += 8
        name, sep, _value = _read(f, pos, min(stop - pos, 256)).partition(b'\0')
        if not sep or not re.fullmatch(rb'[ -~]{2,255}', name) or attr > 5:
            raise _Unknown
        key = name.decode('ascii').lower()
        if key in seen or key in ('id3','tag','oggs','mp+'):
            raise _Unknown
        seen.add(key)
        pos += len(name) + 1
        if length > stop - pos:
            raise _Unknown
        if attr & 6 != 2:
            try:
                value = _read(f, pos, length).decode('utf-8')
            except UnicodeError:
                raise _Unknown from None
            if attr & 6 == 0 and key in keep:
                fields[key] = value
        pos += length
    if pos != stop:
        raise _Unknown
    return boundary, fields



def _mp3(f, first, end, tagged):
    # Walk every Layer III frame. No resync across gaps, no arbitrary trimming.
    audio_end, _fields = apev2(f, end)
    ape = audio_end != end
    if not ape:
        audio_end = _lyrics(f, end)
    mgix = False
    frame_count = 0
    declared = None
    declared_bytes = None
    fmt = None
    pos = first
    while pos < audio_end:
        # Accept MGIX only at an exact frame boundary before the final ID3v1.
        # Neither stacked tag formats nor padding or an open-ended tail are allowed.
        if (tagged and end == audio_end and end - pos in (128, 256)
                and all(_read(f, p, 4) == b'MGIX' for p in range(pos, end, 128))):
            mgix = True
            audio_end = pos
            break
        h = int.from_bytes(_read(f, pos, 4), 'big')
        version = (h >> 19) & 3
        rate_index = (h >> 10) & 3
        quality = (h >> 12) & 15
        if h >> 21 != 2047 or (h >> 17) & 3 != 1 or version == 1 or rate_index == 3 or quality in (0, 15):
            raise _Unknown
        mono = ((h >> 6) & 3) == 3
        if fmt and fmt != (version, rate_index, mono):
            raise _Unknown
        fmt = version, rate_index, mono
        rate = (44100, 48000, 32000)[rate_index] // {3:1, 2:2, 0:4}[version]
        table = ((0,32,40,48,56,64,80,96,112,128,160,192,224,256,320)
                 if version == 3 else (0,8,16,24,32,40,48,56,64,80,96,112,128,144,160))
        length = (144000 if version == 3 else 72000) * table[quality] // rate + ((h >> 9) & 1)
        if pos + length > audio_end:
            raise _Damaged
        if not frame_count:
            side = (17 if mono else 32) if version == 3 else (9 if mono else 17)
            off = 4 + side + (0 if (h >> 16) & 1 else 2)
            if off + 12 <= length:
                marker = _read(f, pos + off, 12)
                if marker[:4] in (b'Xing', b'Info') and int.from_bytes(marker[4:8], 'big') & 1:
                    declared = int.from_bytes(marker[8:12], 'big')
                if ape and marker[:4] in (b'Xing', b'Info'):
                    flags = int.from_bytes(marker[4:8], 'big')
                    if flags & 2:
                        ptr = off + 8 + (4 if flags & 1 else 0)
                        if ptr + 4 > length:
                            raise _Unknown
                        declared_bytes = int.from_bytes(_read(f, pos + ptr, 4), 'big')
        pos += length
        frame_count += 1
    if pos != audio_end or frame_count < 2:
        raise _Unknown
    if declared is not None and declared + 1 != frame_count:
        raise _Unknown
    if ape:
        if declared_bytes is not None and declared_bytes != audio_end - first:
            raise _Unknown
        # Both callers decode only this verified range, leaving all tags intact.
        return Window(audio_end, 'ok_id3v1' if tagged else 'ok', ape=_fields)
    if mgix:
        # Both the gate and the night worker use window(), but the worker
        # bypasses _verify() for MP3. Enforce the PCM comparison here for both.
        _mgix_pcm(f, audio_end)
        return Window(audio_end, 'ok_id3v1')
    result = 'ok_lyrics' if end != audio_end else ('ok_id3v1' if tagged else 'ok')
    return Window(audio_end, result)


def window(f, size, extension):
    """Check boundaries and any MGIX exception. Always verify the resulting stream before use."""
    if extension in FORMATS and extension not in ('.flac', '.mp3'):
        return Window(size, 'ok')
    first = _prefix(f, size)
    tagged = size >= 128 and _read(f, size-128, 3) == b'TAG'
    if extension == '.mp3' and size >= 32 and _read(f, size - 32, 8) == b'APETAGEX':
        tagged = False
    end = size - 128 if tagged else size
    if extension == '.flac':
        return _flac(f, first, end, tagged)
    if extension == '.mp3':
        return _mp3(f, first, end, tagged)
    raise _Unknown


def _verify(exe, f, size, ext, span):
    # Use an inherited descriptor. No user-controlled filename enters a URL.
    root = '/proc/self/fd' if os.path.isdir('/proc/self/fd') else '/dev/fd'
    url = root + '/' + str(f.fileno())
    if span.end < size:
        url = 'subfile,,start,0,end,' + str(span.end) + ',,:' + url
    cmd = [exe, '-nostdin', '-v', 'error', '-xerror', '-err_detect', 'crccheck+explode',
           '-threads', '1', '-protocol_whitelist', 'file,subfile', '-f', FORMATS[ext], '-i', url]
    output = ['-map', '0:a:0', '-c:a', 'pcm_s%dle' % (span.bits or 16), '-threads', '1']
    cmd += output + ['-f', 'hash', '-hash', 'md5', 'pipe:1']
    if span.samples:
        cmd += output + ['-f', 'framecrc', 'pipe:1']
    f.seek(0)
    run = subprocess.run(cmd, pass_fds=(f.fileno(),), stdin=subprocess.DEVNULL,
                         capture_output=True, timeout=300, env={k:v for k,v in os.environ.items() if k != 'FFREPORT'})
    if run.returncode:
        # Tool, format, timeout and I/O failures must not mark media as corrupt.
        if run.returncode > 0 and re.search(rb'crc error|invalid residual|invalid frame header|'
                                            rb'invalid sync code|error while decoding|'
                                            rb'decoding error:|header missing|decode_frame\(\) failed',
                                            run.stderr.lower()):
            return 'defekt'
        return 'unklar'
    hashes = re.findall(rb'(?m)^MD5=([0-9a-f]{32})\r?$', run.stdout)
    if len(hashes) != 1 or hashes[0] == b'd41d8cd98f00b204e9800998ecf8427e':
        return 'unklar'
    if span.samples:
        samples = 0
        for line in run.stdout.splitlines():
            if line.startswith((b'#', b'MD5=')):
                continue
            fields = line.split(b',')
            if len(fields) < 6 or int(fields[0]) != 0:
                return 'unklar'
            count = int(fields[3])
            if count <= 0 or int(fields[4]) != count * span.channels * (span.bits//8):
                return 'unklar'
            samples += count
        if samples != span.samples or (span.md5 and hashes[0].decode('ascii') != span.md5):
            return 'defekt'
    return span.verdict


def _stamp(s):
    if not stat.S_ISREG(s.st_mode) or s.st_size <= 0:
        raise _Unknown
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def decode(path: str) -> str:
    """Return ok, ok_id3v1, ok_lyrics, defekt or unklar. Only ok* authorizes use."""
    try:
        exe = shutil.which('ffmpeg')
        ext = os.path.splitext(path)[1].lower()
        if not exe or ext not in FORMATS:
            return 'unklar'
        before = _stamp(os.lstat(path))
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb', buffering=65536) as f:
            if _stamp(os.fstat(fd)) != before:
                return 'unklar'
            try:
                span = window(f, before[2], ext)
                result = _verify(exe, f, before[2], ext, span)
            except _Damaged:
                result = 'defekt'
            if _stamp(os.fstat(fd)) != before or _stamp(os.lstat(path)) != before:
                return 'unklar'
            return result
    except (OSError, ValueError, TypeError, AttributeError, subprocess.SubprocessError, _Unknown):
        return 'unklar'
