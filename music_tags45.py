"""Conservative canonical tags on isolated MP3 work copies.

A formal release credit may differ from the title of its Lidarr album group.
Allow only an exact edition title and a bounded guest suffix, or typography in
the primary credit, with all three original MusicBrainz IDs. Never invent IDs,
write to source files, or update Lidarr here.
"""

import hashlib
import io
import os
import re
import sqlite3
import stat
from pathlib import Path

import music_repair45 as mp3
from music_audio import Review, digest, norm, opened, sha256_file, stamp, verify_copy
from music_batch43 import id3_values
from music_match43 import _guid, _position, _positive
from music_orphans40 import CATALOG, TAGS, compatible, need

_FIELDS = {'TPE1': 'artist', 'TPE2': 'albumartist', 'TALB': 'album'}
_IDS = (
    ('musicbrainz_albumid', 'mbrelease'),
    ('musicbrainz_trackid', 'recording'),
    ('musicbrainz_releasetrackid', 'mbtrack'),
)


def _text(value):
    return isinstance(value, str) and 0 < len(value) <= 512 and value.strip() == value and value.isprintable()


def _ids(tags):
    values = [tags.get(k) for k, _ in _IDS]
    return all(map(_guid, values)) and len({v.lower() for v in values}) == 3


def project(tags, edits):
    """Project just the approved changes for the existing match and policy gates."""
    return dict(tags, **{_FIELDS[key]: value for key, value in edits.items()})


def plan(tags, ms, target, release_title):
    """Accept an exact release and exact position, never a fuzzy artist alias."""
    if (
        not _ids(tags)
        or not all(_text(tags.get(k)) for k in TAGS)
        or any(tags[k].lower() != str(target.get(f)).lower() for k, f in _IDS)
        or any(not _text(target.get(k)) for k in ('artist', 'album', 'title'))
        or not _positive(ms)
        or not _positive(target.get('ms'))
        or abs(ms - target['ms']) > 2000
        or tags['title'] != target['title']
        or tags['album'] != release_title
        or target.get('file')
        or target.get('path')
        or norm(target.get('status')) != 'official'
    ):
        return {}
    for key, field in (('tracknumber', 'number'), ('discnumber', 'disc')):
        position, count = _position(tags[key])
        if not position or position != _position(target.get(field))[0] or count and position > count:
            return {}
    artist = target['artist']
    album = target['album']
    changes = {}
    if tags['albumartist'] != artist:
        if not (tags['artist'] == tags['albumartist'] and tags['artist'].replace("'", '’') == artist):
            return {}
        changes.update(TPE1=artist, TPE2=artist)
    elif tags['artist'] != artist:
        if not re.fullmatch(re.escape(artist) + r' feat\. \S(?:.{0,191}\S)?', tags['artist']):
            return {}
        changes['TPE1'] = artist
    if release_title != album:
        if not re.fullmatch(re.escape(album) + r' \([^()]{1,128}\)', release_title):
            return {}
        changes['TALB'] = album
    if changes and compatible(project(tags, changes), ms, target, 2000):
        return changes
    return {}


def resolve(db, tags, ms, guard, *, present=None):
    """Require one official selected release, a vacant position and no prior recording."""
    if not _ids(tags) or not all(_text(tags.get(k)) for k in TAGS):
        return {}
    query = CATALOG.replace(
        'm.Name AS artist', 'm.Name AS artist, r.Title AS release_title, r.TrackCount AS tracks45'
    )
    cursor = db.execute(
        query
        + """
        WHERE t.ForeignTrackId=? AND t.ForeignRecordingId=? AND r.ForeignReleaseId=?
          AND r.Status='Official' AND a.Monitored=1 AND b.Monitored=1 AND b.SecondaryTypes='[]'
          AND (SELECT COUNT(*) FROM AlbumReleases WHERE AlbumId=b.Id AND Monitored=1)=1
        LIMIT 2""",
        tuple(
            tags[k].lower()
            for k in ('musicbrainz_releasetrackid', 'musicbrainz_trackid', 'musicbrainz_albumid')
        ),
    )
    cursor.row_factory = sqlite3.Row
    rows = cursor.fetchall()
    if len(rows) != 1:
        return {}
    target = dict(rows[0])
    count = target.pop('tracks45')
    if (
        not _positive(count)
        or count > 500
        or target['albumId'] in guard['albums']
        or not all(_positive(target.get(k)) for k in ('artistId', 'albumId', 'release', 'track'))
        or norm(target['kind']) not in ('album', 'single', 'ep')
        or not plan(tags, ms, target, target['release_title'])
    ):
        return {}
    if (
        target['recording'].lower() in present
        if present is not None
        else db.execute(
            'SELECT 1 FROM Tracks WHERE ForeignRecordingId=? COLLATE NOCASE AND TrackFileId<>0 LIMIT 1',
            (target['recording'],),
        ).fetchone()
    ):
        return {}
    positions = db.execute(
        'SELECT MediumNumber,TrackNumber FROM Tracks WHERE AlbumReleaseId=? LIMIT 501', (target['release'],)
    ).fetchall()
    slots = {(_position(d)[0], _position(t)[0]) for d, t in positions}
    discs = {d for d, _ in slots}
    disc, total = _position(tags['discnumber'])
    number, n = _position(tags['tracknumber'])
    if (
        not len(slots) == len(positions) == count
        or any(not d or not t for d, t in slots)
        or any((d, t) not in slots for d in discs for t in range(1, 1 + sum(cd == d for cd, _ in slots)))
        or discs != set(range(1, len(discs) + 1))
        or total not in (0, len(discs))
        or n not in (0, sum(d == disc for d, _ in slots))
        or (disc, number) not in slots
    ):
        return {}
    return target


def _length(size):
    return bytes((size >> shift) & 127 for shift in (21, 14, 7, 0))


def _text_frame(key, value):
    raw = b'\x03' + value.encode('utf-8') + b'\0'
    return key.encode('ascii') + _length(len(raw)) + b'\0\0' + raw


def _parse(header):
    from mutagen.id3 import ID3

    return ID3(io.BytesIO(header), load_v1=False, translate=False)


def original_release(root, rel, signature, tags):
    """Re-establish an explicitly retained release title during a fresh NVMe scan."""
    if not _ids(tags) or signature[2] > mp3.MAX_BYTES:
        return ''
    try:
        with opened(root, rel) as fd, os.fdopen(os.dup(fd), 'rb') as src:
            need(stamp(os.fstat(fd)) == signature and signature[-1] == 1, 'Arbeitskopie geändert')
            start, _ = mp3._id3(src)
            src.seek(0)
            old = _parse(src.read(start))
            need(stamp(os.fstat(fd)) == signature, 'Arbeitskopie geändert')
        frame = old.get('TXXX:Original TALB')
        if frame and len(frame.text) == 1 and _text(frame.text[0]) and id3_values(old) == tags:
            return frame.text[0]
    except (Review, KeyError, ValueError, TypeError):
        pass
    return ''


def canonical_title(tags, row, release_title):
    """No generic edition aliases. The release title must resolve back to this exact slot."""
    candidate = dict(row)
    candidate.pop('match43', None)
    return plan(dict(tags, album=release_title), row['ms'], candidate, release_title) == {
        'TALB': tags.get('album')
    }


def _rewrite(header, tags, edits):
    """Retain every untouched frame byte-for-byte, including opaque extensions."""
    before = _parse(header)
    need(id3_values(before) == {k: tags[k] for k in TAGS}, 'ID3-Daten weichen von der Quelle ab')
    need(
        not any(norm(f.desc) in {'original ' + k.lower() for k in _FIELDS} for f in before.getall('TXXX')),
        'Originalwerte sind bereits vorhanden',
    )
    offset = 10
    parts = []
    changed = set()
    while offset < len(header) and header[offset]:
        key = header[offset : offset + 4].decode('ascii')
        stop = offset + 10 + mp3._synchsafe(header[offset + 4 : offset + 8])
        if key in edits:
            need(
                key not in changed
                and header[offset + 8 : offset + 10] == b'\0\0'
                and list(before[key].text) == [tags[_FIELDS[key]]],
                'Mehrdeutige ID3-Felder',
            )
            changed.add(key)
            parts.append(_text_frame(key, edits[key]))
            parts.append(_text_frame('TXXX', 'Original ' + key + '\0' + tags[_FIELDS[key]]))
        else:
            parts.append(header[offset:stop])
        offset = stop
    need(changed == edits.keys(), 'Fehlende ID3-Felder')
    size = max(len(header) - 10, sum(map(len, parts)))
    need(size <= mp3.MAX_TAG, 'ID3-Tag zu groß')
    new = header[:6] + _length(size) + b''.join(parts).ljust(size, b'\0')
    after = _parse(new)
    need(
        id3_values(after) == project(id3_values(before), edits)
        and set(after) == set(before) | {'TXXX:Original ' + key for key in edits}
        and all(list(after['TXXX:Original ' + k].text) == [tags[_FIELDS[k]]] for k in edits),
        'Wiederherstellbare Metadaten fehlen',
    )
    return new


def _structure(data, start):
    """A read-only proof of the whole retained audio stream and trailing metadata."""
    from music_repair43 import _frames

    extra = data[-462:-128]
    if (
        extra.startswith(b'APETAGEX')
        and extra[-160:-152] == b'APETAGEX'
        and extra[-128:-124] == b'MGIX'
        and data[-128:-125] == b'TAG'
    ):
        # The secondary metadata is explicitly preserved, never truncated.
        end = len(data) - 462
        with io.BytesIO(data) as stream:
            frames = _frames(stream, start, end, False)
        need(5000 < frames <= 150001, 'Unerwartete MP3-Länge')
        return {'frames': frames, 'audio_sha256': hashlib.sha256(memoryview(data)[start:end]).hexdigest()}
    with io.BytesIO(data) as stream:
        return mp3._inspect(stream, len(data), cleaned=True)[3]


def prepare_bytes(data, tags, ms, target, release_title):
    """Pure transformation. The caller must stage and verify the resulting copy."""
    edits = plan(tags, ms, target, release_title)
    if not edits:
        return data, {}
    need(type(data) is bytes and 1024 < len(data) <= mp3.MAX_BYTES, 'MP3-Kopie außerhalb der geprüften Größe')
    clean, changes = mp3.clean_bytes(data)
    with io.BytesIO(clean) as stream:
        start, _ = mp3._id3(stream)
    proof = _structure(clean, start)
    try:
        prefix = _rewrite(clean[:start], tags, edits)
    except Review:
        raise
    except Exception as exc:
        raise Review('ID3-Werte nicht eindeutig lesbar') from exc
    payload = memoryview(clean)[start:]
    need(len(prefix) + len(payload) <= mp3.MAX_BYTES, 'MP3-Kopie nach Korrektur zu groß')
    result = b''.join((prefix, payload))
    with io.BytesIO(result) as stream:
        new_start, _ = mp3._id3(stream)
    need(memoryview(result)[new_start:] == payload, 'Tonframes oder Nachspann verändert')
    projected = project(tags, edits)
    changes['canonical45'] = {
        'fields': sorted(edits),
        'source_sha256': hashlib.sha256(data).hexdigest(),
        'sha256': hashlib.sha256(result).hexdigest(),
        'audio_sha256': proof['audio_sha256'],
        'frames': proof['frames'],
        'ms': target['ms'],
        'tags_sha256': digest({k: projected[k] for k in TAGS}),
    }
    return result, changes


def verify_prepared(path, changes):
    """Verify exact staged bytes, retained fields, strict decoders and PCM."""
    from music_repair43 import _decoder, _run

    path = Path(path)
    expected = changes.get('canonical45', {})
    st = path.lstat()
    need(
        path.suffix.lower() == '.mp3'
        and stat.S_ISREG(st.st_mode)
        and st.st_nlink == 1
        and 1024 < st.st_size <= mp3.MAX_BYTES
        and expected.get('sha256') == sha256_file(path),
        'Keine bestätigte MP3-Arbeitskopie',
    )
    if changes.get('mp3_tail45'):
        info = mp3.verify_repaired(path, changes, retagged=True)
    else:
        info = verify_copy(path)
        for decoder in ('mp3float', 'mp3'):
            _run(
                _decoder()
                + ['-f', 'mp3', '-c:a', decoder, '-i', str(path), '-map', '0:a:0', '-f', 'null', '-']
            )
    ms = round(info['samples'] * 1000 / info['rate'])
    need(
        abs(ms - expected['ms']) <= 2000
        and digest({k: info['tags'][k] for k in TAGS}) == expected['tags_sha256']
        and stamp(st) == stamp(path.lstat()),
        'Ton oder Metadaten nicht bestätigt',
    )
    return info
