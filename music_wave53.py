"""Read the old, sometimes unpadded ID32/id3/dest WAV layout.

This parser never searches the sample data for tag signatures. Only the exact
legacy layout following the PCM chunk can qualify. Isolated staging, source
checks, full decoding and atomic replacement belong to music_copy52.
"""

from dataclasses import dataclass
import io
import re
import struct

from mutagen.id3 import ID3

from music_audio import Review
from music_orphans40 import need

_MAX_TAIL = 1_500_000
_UUID = re.compile(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}')


def _length(raw, synchsafe):
    if not synchsafe:
        return int.from_bytes(raw, 'big')
    need(max(raw) < 128, 'Ungültige ID3-Blocklänge')
    return sum(b << shift for b, shift in zip(raw, (21, 14, 7, 0), strict=True))


def _id3(raw):
    # Reject duplicate UFID owners before Mutagen can coalesce them. The old
    # writers only emit plain v2.3/v2.4 frames, never compressed or encrypted.
    need(len(raw) >= 10 and raw[:4] in (b'ID3\x03', b'ID3\x04') and raw[5] == 0,
         'Unbekannter ID3-Block im WAV-Nachspann')
    end = 10 + _length(raw[6:10], True)
    need(end <= len(raw) and not any(raw[end:]), 'Unvollständiger ID3-Block in WAV')
    pos = 10
    owners = set()
    count = 0
    while pos < end and raw[pos]:
        need(pos + 10 <= end and count < 1024 and raw[pos + 9] == 0, 'Unbekanntes ID3-Frameformat')
        size = _length(raw[pos + 4:pos + 8], raw[3] == 4)
        need(size > 0 and pos + 10 + size <= end, 'ID3-Frame außerhalb des WAV-Blocks')
        if raw[pos:pos + 4] == b'UFID':
            owner, sep, value = raw[pos + 10:pos + 10 + size].partition(b'\0')
            need(owner and sep and value and owner.lower() not in owners, 'Mehrdeutige WAV-Kennung')
            owners.add(owner.lower())
        pos += 10 + size
        count += 1
    need(not any(raw[pos:end]), 'Unbekannte Daten nach ID3-Frames')
    tag = ID3(io.BytesIO(raw), load_v1=False)
    codes = {}
    for frame in tag.values():
        if frame.FrameID == 'UFID' and frame.owner.lower() == 'http://musicbrainz.org':
            name, values = 'track', [frame.data.decode('ascii')]
        elif frame.FrameID == 'TXXX' and frame.desc.casefold() in (
                'musicbrainz album id', 'musicbrainz track id', 'musicbrainz release track id',
                'musicbrainz release group id'):
            name = frame.desc.casefold().removeprefix('musicbrainz ').removesuffix(' id')
            values = frame.text
        else:
            continue
        need(len(values) == 1 and _UUID.fullmatch(values[0]) and values[0].strip('0-')
             and codes.setdefault(name, values[0]) == values[0], 'Mehrdeutige MusicBrainz-Kennung in WAV')
    return tag, codes


@dataclass(frozen=True)
class Legacy:
    offset: int
    original: bytes
    active: bytes
    recording: str
    tags: ID3
    duration_ms: int


def _parse(stream):
    stream.seek(0)
    head = stream.read(44)
    if len(head) != 44 or head[:4] != b'RIFF' or head[8:16] != b'WAVEfmt ' or head[36:40] != b'data':
        return None
    samples_size = int.from_bytes(head[40:44], 'little')
    offset = 44 + samples_size
    stream.seek(offset)
    if stream.read(4) != b'ID32':
        return None
    stream.seek(0, 2)
    size = stream.tell()
    fmt_size, codec, channels, rate, byte_rate, align, bits = struct.unpack_from('<IHHIIHH', head, 16)
    need(size == int.from_bytes(head[4:8], 'little') + 8 and 0 < size - offset <= _MAX_TAIL
         and fmt_size == 16 and codec == 1 and 1 <= channels <= 8 and 8000 <= rate <= 384000
         and bits in (8, 16, 24, 32) and align == channels * (bits // 8) and rate * align == byte_rate
         and samples_size > 0 and samples_size % align == 0 and not offset % 2, 'WAV-PCM-Bereich unklar')
    stream.seek(offset)
    tail = stream.read(size - offset)
    need(len(tail) == size - offset, 'WAV-Nachspann unvollständig')
    pos = 0
    blocks = []
    ids = {}
    active = None
    while pos < len(tail):
        need(pos + 8 <= len(tail) and len(blocks) < 12, 'WAV-Blockfolge unvollständig')
        name, length = struct.unpack_from('<4sI', tail, pos)
        pos += 8
        need(0 < length <= len(tail) - pos and name in (b'ID32', b'id3 ', b'LIST', b'dest'),
             'Unbekannter WAV-Zusatzblock')
        value = tail[pos:pos + length]
        pos += length
        # Some writers omitted the mandatory zero after odd-sized chunks.
        if length % 2 and tail[pos:pos + 1] == b'\0':
            pos += 1
        blocks.append(name)
        if name == b'LIST':
            need(value.startswith(b'INFO'), 'Nicht unterstützte WAV-Liste')
        if name in (b'ID32', b'id3 '):
            if length == 128 and value.startswith(b'TAG') and len(blocks) == 2:
                continue
            tag, codes = _id3(value)
            for key, code in codes.items():
                need(ids.setdefault(key, code) == code, 'Widersprüchliche WAV-Kennungen')
            if name == b'id3 ':
                # Never borrow an older tag's recording for a newer title.
                active = (value, tag) if 'track' in codes else None
    need(blocks[:3] == [b'ID32', b'id3 ', b'dest'] and all(k in (b'id3 ', b'LIST') for k in blocks[3:])
         and active is not None, 'WAV-Aufnahme oder Blockfolge nicht eindeutig')
    return Legacy(offset, tail, active[0], ids['track'], active[1], round(samples_size * 1000 / byte_rate))


def probe(stream):
    """Read from an already authorized file, restoring its seek position."""
    previous = stream.tell()
    try:
        return _parse(stream)
    except (OSError, Review):
        raise
    except Exception as exc:
        raise Review('WAV-Zusatzdaten nicht eindeutig lesbar') from exc
    finally:
        stream.seek(previous)


def _part(kind, data):
    return struct.pack('<4sI', kind, len(data)) + data + (b'\0' if len(data) % 2 else b'')


def _normalize_temp(handle, legacy):
    """Only for the unique temporary file owned by music_copy52."""
    # Keep the entire old trailer opaque, including the old unpadded tags.
    payload = _part(b'JUNK', legacy.original) + _part(b'id3 ', legacy.active)
    handle.seek(legacy.offset)
    need(handle.write(payload) == len(payload), 'WAV-Arbeitskopie unvollständig')
    handle.truncate()
    handle.seek(4)
    handle.write(struct.pack('<I', legacy.offset + len(payload) - 8))
    handle.flush()
    handle.seek(0)


def _verify_temp(source, handle, legacy):
    """Require the PCM bytes themselves and all legacy metadata to survive."""
    handle.seek(0, 2)
    size = handle.tell()
    handle.seek(0)
    source.seek(0)
    head = handle.read(44)
    original = source.read(44)
    need(head[:4] == original[:4] and head[8:] == original[8:] and
         int.from_bytes(head[4:8], 'little') + 8 == size, 'WAV-Format verändert')
    remaining = legacy.offset - 44
    while remaining:
        n = min(remaining, 524288)
        data = handle.read(n)
        need(len(data) == n and data == source.read(n), 'WAV-Tondaten verändert')
        remaining -= n
    opaque = _part(b'JUNK', legacy.original)
    need(handle.read(len(opaque)) == opaque, 'Ursprüngliche WAV-Zusatzdaten verändert')
    header = handle.read(8)
    need(len(header) == 8, 'WAV-Schlussblock fehlt')
    kind, length = struct.unpack('<4sI', header)
    need(kind == b'id3 ' and length and handle.tell() + length + length % 2 == size,
         'WAV-Schlussblock unklar')
