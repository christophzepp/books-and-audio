"""Read-only Layer III bitrate evidence for staging and catalogue previews.

Measure all audio frames, excluding ID3 and the encoder seek frame. This is
independent of the mandatory full decode, identity and copy comparisons.
"""
from dataclasses import dataclass
import os
from pathlib import Path
import stat

from music_audio import Review, stamp
from music_orphans40 import need


@dataclass(frozen=True)
class Measurement:
    kbps: int
    frames: int
    rate: int
    channels: int
    variable: bool
    audio_bytes: int
    samples: int


_RATES = (44100, 48000, 32000)
_MPEG1 = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
_LOW = (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)
_ERROR = 'MP3-Framefolge nicht eindeutig'


def _header(data):
    h = int.from_bytes(data, 'big')
    version, layer = (h >> 19) & 3, (h >> 17) & 3
    slot, freq = (h >> 12) & 15, (h >> 10) & 3
    need(len(data) == 4 and h >> 21 == 2047 and version != 1 and layer == 1
         and slot not in (0, 15) and freq != 3 and h & 3 != 2, _ERROR)
    rate = _RATES[freq] // {3: 1, 2: 2, 0: 4}[version]
    channels = 1 if h >> 6 & 3 == 3 else 2
    samples = 1152 if version == 3 else 576
    kbps = (_MPEG1 if version == 3 else _LOW)[slot]
    width = samples * kbps * 125 // rate + ((h >> 9) & 1)
    return rate, channels, samples, kbps, width


def _bounds(fd, size):
    start = 0
    for _ in range(4):
        tag = os.pread(fd, 10, start)
        if not tag.startswith(b'ID3'):
            break
        need(len(tag) == 10 and tag[3] in (2, 3, 4) and tag[4] != 255
             and not tag[5] & {2: 63, 3: 31, 4: 15}[tag[3]] and max(tag[6:]) < 128, _ERROR)
        start += 10 + sum(n << shift for n, shift in zip(tag[6:], (21, 14, 7, 0)))
        need(start <= min(size, 32 * 1024**2), _ERROR)
        if tag[3] == 4 and tag[5] & 16:
            need(os.pread(fd, 10, start) == b'3DI' + tag[3:], _ERROR)
            start += 10
    end = size - 128 if os.pread(fd, 3, size - 128) == b'TAG' else size
    need(start + 4 < end, _ERROR)
    return start, end


def _index(frame, info):
    _, channels, samples, _, _ = info
    pos = (21 if channels == 1 else 36) if samples == 1152 else (13 if channels == 1 else 21)
    if frame[pos:pos + 4] in (b'Info', b'Xing'):
        need(len(frame) >= pos + 8, _ERROR)
        flags = int.from_bytes(frame[pos + 4:pos + 8], 'big')
        need(flags <= 15, _ERROR)
        return True
    return frame[36:40] == b'VBRI' and frame[40:42] == b'\x00\x01'


def _read(fd):
    st = os.fstat(fd)
    need(stat.S_ISREG(st.st_mode) and 128 < st.st_size <= 2**31, _ERROR)
    start, end = _bounds(fd, st.st_size)
    # No sync search. The encoder's metadata header must itself be a
    # correctly framed packet, beginning exactly after the ID3 block(s).
    first_header = _header(os.pread(fd, 4, start))
    width = first_header[-1]
    need(start + width <= end, _ERROR)
    if _index(os.pread(fd, width, start), first_header):
        start += width
    pos = first = start
    rate, channels, samples = first_header[:3]
    count = 0
    variable = False
    block = b''
    offset = pos
    first_rate = None
    while pos < end:
        if pos + 44 > offset + len(block):
            offset = pos
            block = os.pread(fd, min(end - pos, 128 * 1024), pos)
        i = pos - offset
        header = _header(block[i:i + 4])
        kbps, width = header[-2:]
        need(header[:3] == first_header[:3] and pos + width <= end, _ERROR)
        # Another seek header would mean that two streams may have been joined.
        need(not _index(block[i:i + min(44, width)], header), _ERROR)
        if count == 0:
            first_rate = kbps
        variable |= kbps != first_rate
        count += 1
        pos += width
    need(count >= 3 and pos == end and stamp(st) == stamp(os.fstat(fd)), _ERROR)
    audio_bytes = end - first
    total = samples * count
    measured = audio_bytes * 8 * rate / total / 1000
    # Use the exact nominal bitrate when every header agrees. For variable
    # streams use physical audio bytes over the actual encoded sample count.
    return Measurement(round(measured) if variable else first_rate, count, rate, channels,
                       variable, audio_bytes, total)


def measure(source):
    """Measure an open binary stream or local path without consuming or changing it."""
    try:
        if hasattr(source, 'fileno'):
            return _read(source.fileno())
        path = Path(source)
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        try:
            result = _read(fd)
            need(stamp(path.lstat()) == stamp(os.fstat(fd)), _ERROR)
            return result
        finally:
            os.close(fd)
    except Review:
        raise
    except (OSError, ValueError, TypeError, KeyError):
        raise Review(_ERROR) from None


def quality_name(source):
    """Profile name for one MP3, subject to Lidarr profile and import checks."""
    result = measure(source)
    # A VBR average below the minimum must not pass through rounding.
    bps = (result.audio_bytes * 8 * result.rate / result.samples
           if result.variable else result.kbps * 1000)
    need(result.rate >= 32000 and 95000 <= bps <= 325000, 'MP3-Qualität prüfen')
    if result.variable and 175 <= result.kbps < 310:
        return 'MP3-VBR-V0' if result.kbps >= 225 else 'MP3-VBR-V2'
    return 'MP3-' + str(min(_MPEG1[7:], key=lambda rate: abs(rate - result.kbps)))
