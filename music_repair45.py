"""Recognize two closed MP3 tail formats on previously isolated copies.

No metadata rewriting here. A tail is only outside the audio when both the
encoder's byte and frame counters agree with a full walk of MPEG frames. Input
and output still need the caller's independent source and catalogue gates.
"""

import hashlib
import io
import itertools
import os
import re
import stat
import struct
import zlib
from pathlib import Path

from music_audio import Review, stamp, verify_copy
from music_orphans40 import need

MAX_BYTES = 64 * 1024**2
MAX_TAG = 8 * 1024**2
# Only the three observed Info trailer lengths. Ranges or arbitrary multiples
# of eight would also accept partial, extended or otherwise unknown trailers.
_CYCLES = frozenset((1088, 1172, 1422))
_BITRATES = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
_RATES = (44100, 48000, 32000)


def _synchsafe(raw):
    need(len(raw) == 4 and max(raw) < 128, 'Unklare ID3-Blocklänge')
    return sum(x << shift for x, shift in zip(raw, (21, 14, 7, 0)))


def _id3(src):
    head = src.read(10)
    need(head[:6] == b'ID3\x04\0\0', 'ID3v2.4 ohne Zusatzflags erforderlich')
    n = _synchsafe(head[6:])
    need(10 < n <= MAX_TAG, 'Unerwartete Größe des ID3-Tags')
    body = src.read(n)
    need(len(body) == n, 'ID3-Tag verkürzt')
    offset = 0
    titles = set()
    # Do not let a forged tag size hide preceding frames. Frames must be
    # contiguous, followed only by ID3 zero padding. No compressed frames.
    for _ in range(4096):
        if offset == n or body[offset] == 0:
            need(not any(memoryview(body)[offset:]), 'Fremddaten im ID3-Tag')
            break
        frame = body[offset : offset + 10]
        need(
            len(frame) == 10
            and re.fullmatch(rb'[A-Z0-9]{4}', frame[:4])
            and not frame[8] & ~0x70
            and frame[9] == 0,
            'ID3-Frame unklar',
        )
        length = _synchsafe(frame[4:8])
        offset += 10
        need(0 < length <= n - offset, 'Unvollständiger ID3-Frame')
        if frame[:4] in (b'TIT2', b'TPE1', b'TALB'):
            need(
                frame[:4] not in titles
                and 1 < length <= 8192
                and body[offset] < 4
                and any(body[offset + 1 : offset + length]),
                'Mehrdeutige oder fehlende ID3-Basisdaten',
            )
            titles.add(frame[:4])
        offset += length
    else:
        raise Review('Zu viele ID3-Frames')
    need(len(titles) == 3, 'Titel, Interpret oder Album im ID3-Tag fehlen')
    tag = hashlib.sha256(head)
    tag.update(body)
    return 10 + n, tag.hexdigest()


def _frame(raw):
    header = int.from_bytes(raw, 'big')
    slot, freq = header >> 12 & 15, header >> 10 & 3
    need(
        header >> 17 == 0x7FFD
        and slot not in (0, 15)
        and freq != 3
        and (header >> 6 & 3) != 3
        and header & 3 != 2,
        'Kein vollständiger MPEG-1-Layer-III-Stereoframe',
    )
    rate = _RATES[freq]
    return 144000 * _BITRATES[slot] // rate + ((header >> 9) & 1), rate, slot


def _tail(kind, data, crc):
    if len(data) == 52:
        # The CRC covers the entire MPEG region, including the Xing/Info frame.
        expected = b'LYRICSBEGININD0000200CRC00008' + b'%08X' % crc + b'000037LYRICS200'
        need(data == expected, 'Kein leerer Lyrics3-Block mit passender Prüfsumme')
        return 'lyrics3_crc'
    cycle = data[8:16]
    need(
        kind == b'Info'
        and len(data) in _CYCLES
        and len(set(cycle)) == 8
        and data[8:-8] == data[16:]
        and not any(x == 255 and y >= 224 for x, y in itertools.pairwise(data))
        and not re.search(rb'ID3|TAG|APETAGEX|MGIX|LYRICS|Xing|Info|fLaC|OggS|RIFF|[ -~]{16}', data),
        'MP3-Nachspann enthält mögliche Audio- oder Metadaten',
    )
    return 'info_cycle8'


def _inspect(src, size, *, cleaned=False):
    """Bounded sequential frame walk. Never scan forward past a malformed header."""
    need(1024 < size <= MAX_BYTES, 'MP3-Kopie außerhalb der geprüften Größe')
    start, prefix = _id3(src)
    src.seek(size - 128)
    legacy = src.read(128)
    need(len(legacy) == 128 and legacy.startswith(b'TAG'), 'ID3v1-Nachweis fehlt')
    src.seek(start)
    first = src.read(156)
    first_len, rate, _ = _frame(first[:4])
    kind = first[36:40]
    need(
        len(first) == 156 and first_len >= 156 and first[1] & 1 and kind in (b'Info', b'Xing'),
        'Info- oder Xing-Nachweis fehlt',
    )
    flags, frames, length = struct.unpack_from('>3I', first, 40)
    end = start + length
    extra = size - 128 - end
    need(
        flags == 15
        and 5000 <= frames <= 150000
        and length >= first_len
        and (extra == 0 if cleaned else extra == 52 or extra in _CYCLES),
        'MP3-Index oder Dateilänge unplausibel',
    )
    src.seek(start)
    audio = hashlib.sha256()
    crc = 0
    bitrate = None
    for i in range(frames + 1):
        header = src.read(4)
        width, hz, slot = _frame(header)
        need(hz == rate and src.tell() + width - 4 <= end, 'MPEG-Frame über der Audiogrenze')
        if i and kind == b'Info':
            need(bitrate in (None, slot), 'Wechselnde Bitrate im Info-Datenstrom')
            bitrate = slot
        frame = header + src.read(width - 4)
        need(len(frame) == width, 'Verkürzter MPEG-Frame')
        audio.update(frame)
        crc = zlib.crc32(frame, crc)
    need(src.tell() == end, 'MP3-Framezahl oder Bytezahl widersprüchlich')
    evidence = {
        'frames': frames + 1,
        'bytes': length,
        'audio_sha256': audio.hexdigest(),
        'id3v1_sha256': hashlib.sha256(legacy).hexdigest(),
        'id3v2_sha256': prefix,
        'rate': rate,
        'index': kind.decode('ascii'),
    }
    tail = src.read(extra)
    need(len(tail) == extra and src.read(128) == legacy and not src.read(1), 'MP3-Ende geändert')
    if not cleaned:
        evidence.update(
            kind=_tail(kind, tail, crc), removed=extra, tail_sha256=hashlib.sha256(tail).hexdigest()
        )
    return end, tail, legacy, evidence


def clean_bytes(data):
    """Pure structural preparation only. Caller verifies the resulting *copy* on disk."""
    need(type(data) is bytes, 'Unveränderliche Eingabedaten erforderlich')
    with io.BytesIO(data) as src:
        try:
            end, _, legacy, proof = _inspect(src, len(data))
        except Review:
            return data, {}
    return b''.join((memoryview(data)[:end], legacy)), {'mp3_tail45': proof}


def _proof(path, *, cleaned=False):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as src:
        st = os.fstat(src.fileno())
        need(
            stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and path.suffix.lower() == '.mp3',
            'Keine unabhängige MP3-Arbeitskopie',
        )
        result = _inspect(src, st.st_size, cleaned=cleaned)
        need(stamp(st) == stamp(os.fstat(src.fileno())) == stamp(path.lstat()), 'Arbeitskopie ausgetauscht')
        return result, stamp(st)


def verify_repaired(path, changes, *, retagged=False):
    """Require the original MPEG frames, both decoders and the normal full PCM check.

    retagged=True is only for a separately validated rewrite of ID3v2.4. It
    never relaxes the audio, ID3v1 or decoder checks.
    """
    from music_repair43 import _decoder, _run

    path = Path(path)
    old = changes.get('mp3_tail45')
    need(
        isinstance(old, dict)
        and old.get('kind') in ('info_cycle8', 'lyrics3_crc')
        and (old['kind'] != 'info_cycle8' or old.get('index') == 'Info')
        and old.get('removed') in (_CYCLES if old['kind'] == 'info_cycle8' else (52,))
        and re.fullmatch('[a-f0-9]{64}', str(old.get('tail_sha256'))),
        'Vollständiger MP3-Nachweis erforderlich',
    )
    try:
        (_, _, _, current), before = _proof(path, cleaned=True)
        for key, value in current.items():
            if key == 'id3v2_sha256' and retagged is True:
                continue
            need(old.get(key) == value, 'Tonframes oder ID3-Tags verändert')
        info = verify_copy(path)
        discarded = (current['frames'] - 1) * 1152 - info['samples']
        need(
            info['rate'] == current['rate'] and info['channels'] == 2 and 0 <= discarded <= 8190,
            'Dekodierte MP3-Länge passt nicht zum Framezähler',
        )
        for decoder in ('mp3float', 'mp3'):
            _run(
                _decoder()
                + ['-f', 'mp3', '-c:a', decoder, '-i', str(path), '-map', '0:a:0', '-f', 'null', '-']
            )
        need(stamp(path.lstat()) == before, 'MP3-Arbeitskopie während der Prüfung verändert')
        return info
    except Review:
        raise
    except Exception as exc:
        raise Review('MP3-Nachprüfung fehlgeschlagen') from exc


def repair_v24(path, job, source, undo):
    """Only called inside repair_copy. Use its pinned writer and rollback ledger."""
    from music_repair43 import _patch

    try:
        (end, tail, legacy, proof), before = _proof(path)
    except Review:
        return {}
    need(before == job['prep']['files'][path.name]['stamp'], 'MP3-Arbeitskopie geändert')
    _patch(path, job, source, end, tail + legacy, legacy, undo)
    changes = {'mp3_tail45': proof}
    verify_repaired(path, changes)
    return changes
