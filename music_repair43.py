"""Checked repairs on fresh, private NVMe copies in both music importers.

Never edit a download, a library file or a copy from an earlier job. The scan
and live Lidarr checks precede this step. The original tags remain the only
evidence for the subsequent preview, even when IDs were filled in here.
"""
import hashlib
import os
import re
import shutil
import stat
import subprocess
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path

from music_activation53 import intake_formats
from music_audio import (
    Review,
    copy_checked,
    digest,
    edit_copy,
    mounted,
    norm,
    opened,
    relative,
    sha256_file,
    stamp,
    tool,
)
from music_orphans40 import (
    TAGS,
    check_folder,
    compatible,
    metadata,
    need,
    path_root,
    position,
)
from music_recovery import remember

IDS = {'musicbrainz_albumid': 'mbrelease', 'musicbrainz_trackid': 'recording',
       'musicbrainz_releasetrackid': 'mbtrack'}


def _position(tags, target, current):
    """The live release must confirm a unique disc and track before any edit."""
    _, artist, album, release, tracks = current
    track = tracks.get(target['track'])
    if (not track or artist['id'] != target['artistId'] or album['id'] != target['albumId']
            or release['id'] != target['release'] or norm(release['status']) != 'official'
            or release['foreignReleaseId'] != target['mbrelease']
            or track['foreignRecordingId'] != target['recording']
            or track['foreignTrackId'] != target['mbtrack']):
        return False
    for field in IDS.values():
        value = target[field]
        try:
            ident = uuid.UUID(value)
            if not ident.int or str(ident) != value.lower():
                return False
        except (ValueError, TypeError, AttributeError):
            return False
    disc = position(target['disc'])
    discs = {position(t['mediumNumber']) for t in tracks.values()}
    numbers = [position(t['trackNumber']) for t in tracks.values() if position(t['mediumNumber']) == disc]
    if (not disc or '' in discs or '' in numbers or len(set(numbers)) != len(numbers)
            or position(track['mediumNumber']) != disc
            or position(track['trackNumber']) != position(target['number'])):
        return False
    if not tags.get('discnumber') and (discs != {'1'} or target.get('match43', {}).get('discs', 1) != 1):
        return False
    if 'match43' in target and (target['match43'].get('discs') != len(discs)
                                or target['match43'].get('count') != len(numbers)):
        return False
    for tag, expected, total in [('discnumber', disc, len(discs)),
                                 ('tracknumber', position(target['number']), len(numbers))]:
        value = tags.get(tag) or ('1' if tag == 'discnumber' else '')
        if position(value) != expected or ('/' in value and position(value.split('/')[1]) != str(total)):
            return False
    return True


def _stage(path, job, source, *, created=True):
    from music22 import STAGE

    stage = mounted(STAGE)
    real_stage = stage.resolve(strict=True)
    directory = path.parent
    need(not real_stage.is_relative_to(source) and not source.is_relative_to(real_stage)
         and directory.parent == stage and directory.name == job.get('work')
         and re.fullmatch(r'[0-9a-f]{32}', directory.name)
         and re.fullmatch(r'[0-9]{3,4}\.(?:mp3|flac|wav)', path.name)
         and not job.get('sent_at') and not job.get('command') and not job.get('body'),
         'Nur neue, getrennte Arbeitskopien zulässig')
    info = directory.lstat()
    need(stat.S_ISDIR(info.st_mode) and [info.st_dev, info.st_ino] == job['prep']['directory'],
         'Arbeitsordner ausgetauscht')
    if not created:
        need(path.name not in job['prep']['files'] and not os.path.lexists(path),
             'Arbeitskopie bereits vorhanden')
        return
    st = path.lstat()
    need(stat.S_ISREG(st.st_mode) and st.st_nlink == 1, 'Verknüpfte Arbeitskopie')
    return stamp(st)


@contextmanager
def _edit(path, job, source):
    """Pin directory, inode and contents. Update cleanup evidence only on success."""
    record = job['prep']['files'][path.name]
    before = record['stamp']
    need(_stage(path, job, source) == before, 'Arbeitskopie ausgetauscht')
    with opened(path.parent.parent, job['work'], directory=True) as directory:
        need(stamp(os.fstat(directory))[:2] == job['prep']['directory'], 'Arbeitsordner geändert')
        fd = os.open(path.name, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, 'r+b') as out:
            need(stamp(os.fstat(fd)) == before and hashlib.file_digest(out, 'sha256').hexdigest() == record['hash']
                 and stamp(os.fstat(fd)) == before, 'Arbeitskopie vor Änderung unklar')
            out.seek(0)
            yield out
            out.flush()
            os.fsync(fd)
            after = stamp(os.fstat(fd))
            out.seek(0)
            sha = hashlib.file_digest(out, 'sha256').hexdigest()
            need(after[:2] == before[:2] and after == _stage(path, job, source), 'Arbeitskopie geändert')
            remember(job, path, sha)


def _patch(path, job, source, offset, old, new, undo=None):
    """After replacing just this range, reconstruct the previous digest."""
    previous = job['prep']['files'][path.name]['hash']
    with _edit(path, job, source) as out:
        out.seek(offset)
        need(out.read(len(old)) == old and (len(new) == len(old) or not out.read(1)),
             'Unerwartete Blockgrenze')
        out.seek(offset)
        need(out.write(new) == len(new), 'Unvollständige Korrektur')
        if len(new) != len(old):
            out.truncate()
        out.seek(0)
        h = hashlib.sha256()
        remaining = offset
        while remaining:
            data = out.read(min(262144, remaining))
            need(data, 'Arbeitskopie verkürzt')
            h.update(data)
            remaining -= len(data)
        need(out.read(len(new)) == new, 'Korrektur nicht bestätigt')
        h.update(old)
        while chunk := out.read(262144):
            h.update(chunk)
        need(h.hexdigest() == previous, 'Zusätzliche Änderungen in der Arbeitskopie')
    if undo is not None:
        undo.append((offset, new, old))


def _run(command):
    try:
        with tempfile.TemporaryFile() as errors:
            p = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=errors, timeout=180, check=False,
                               env={k:v for k,v in os.environ.items() if k != 'FFREPORT'})
            need(not errors.tell(), 'Fehler bei der unabhängigen Audioprüfung')
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Review('Unabhängige Audioprüfung nicht verfügbar') from exc
    need(p.returncode == 0, 'Unabhängige Audioprüfung fehlgeschlagen')
    return p.stdout.strip()


def _decoder():
    return [tool('ffmpeg'), '-v', 'error', '-nostdin', '-xerror', '-err_detect',
            'crccheck+explode', '-threads', '1', '-protocol_whitelist', 'file']


def _padding(f):
    """Only an understated *final* PADDING length followed by zeros and frame sync."""
    f.seek(4)
    for _ in range(128):
        offset = f.tell()
        block = f.read(4)
        if len(block) != 4 or block[0] & 127 > 6:
            return
        size = int.from_bytes(block[1:], 'big')
        f.seek(size, os.SEEK_CUR)
        if f.tell() >= 1024**2:
            return
        if block[0] & 128:
            if block[0] == 129:
                peek = f.read(1026)
                extra = len(peek) - len(peek.lstrip(bytes(1)))
                if 4 <= extra <= 1024 and peek[extra:extra+2] in (b'\xff\xf8', b'\xff\xf9'):
                    return offset + 1, block[1:], (size + extra).to_bytes(3, 'big')
            return


def _restore_streaminfo(path, job, source, undo):
    """Move a misplaced leading PICTURE after STREAMINFO without rewriting either block."""
    with path.open('rb') as f:
        head = f.read(8)
        if head[:5] != b'fLaC\x06':
            return False
        length = int.from_bytes(head[5:], 'big')
        need(32 < length <= 5*1024**2, 'Unerwartete Größe des FLAC-Bildblocks')
        image = f.read(length)
        info = f.read(38)
        need(len(image) == length and len(info) == 38 and info[:4] == b'\x00\x00\x00\x22'
             and info[22:] != bytes(16), 'FLAC-Streamdaten hinter dem Cover nicht bestätigt')
        # Refuse further streaminfo blocks, reserved types or ambiguous metadata.
        for _ in range(128):
            h = f.read(4)
            need(len(h) == 4 and 1 <= (h[0] & 127) <= 6, 'Weitere FLAC-Metadaten unklar')
            f.seek(int.from_bytes(h[1:], 'big'), 1)
            need(f.tell() <= 16*1024**2, 'FLAC-Metadaten zu groß')
            if h[0] & 128:
                break
        else:
            raise Review('Zu viele FLAC-Metadatenblöcke')
        need(f.read(2) in (b'\xff\xf8', b'\xff\xf9'), 'FLAC-Audiobeginn nicht bestätigt')
    pic = head[4:] + image
    _patch(path, job, source, 4, pic + info, info + pic, undo)
    return True


def _flac(path, job, source, undo):
    reordered = _restore_streaminfo(path, job, source, undo)
    with path.open('rb') as f:
        header = f.read(42)
        if (len(header) != 42 or header[:4] != b'fLaC' or header[4] & 127
                or int.from_bytes(header[5:8], 'big') != 34):
            return {}
        padding = _padding(f)
    empty = header[26:42] == bytes(16)
    if not empty and not padding and not reordered:
        return {}
    # A generated MD5 describes this specific stream, not historical authenticity.
    # Require both a strict ffmpeg decode and independent libFLAC validation.
    flac = shutil.which('flac')
    need(flac, 'Unabhängige FLAC-Prüfung fehlt')
    changes = {'streaminfo_first': True} if reordered else {}
    if padding:
        _patch(path, job, source, *padding, undo)
        changes['padding_bytes'] = int.from_bytes(padding[2], 'big') - int.from_bytes(padding[1], 'big')
    if empty:
        packed = int.from_bytes(header[18:26], 'big')
        rate, channels, bits = packed >> 44, ((packed >> 41) & 7) + 1, ((packed >> 36) & 31) + 1
        samples = packed & ((1 << 36) - 1)
        need(rate in (44100, 48000, 96000) and channels == 2 and bits in (16, 24)
             and 0 < samples <= rate * 3600, 'Unbekanntes FLAC-Profil')
        output = _run(_decoder() + ['-f', 'flac', '-i', str(path), '-map', '0:a:0',
                                    '-c:a', f'pcm_s{bits}le', '-f', 'md5', '-'])
        need(re.fullmatch(rb'MD5=[0-9a-f]{32}', output), 'Keine FLAC-Prüfsumme berechnet')
        value = bytes.fromhex(output[4:].decode('ascii'))
        need(value != bytes(16), 'Ungültige FLAC-Prüfsumme')
        _patch(path, job, source, 26, bytes(16), value, undo)
        changes['streaminfo_md5'] = value.hex()
    _run([flac, '--silent', '--test', '--warnings-as-errors', str(path)])
    return changes


def _redundant_tag(tail, tags):
    """Match the entire serialized tag. Extra fields, lyrics and covers stay untouched."""
    if tail.endswith(b'LYRICS200') and all(tags[k] and tags[k].isascii() for k in ('album', 'title')):
        body = b'LYRICSBEGININD0000200'
        for name, key in ((b'EAL', 'album'), (b'ETT', 'title')):
            value = tags[key].encode('ascii')
            body += name + b'%05d' % len(value) + value
        exact = body + b'%06d' % len(body) + b'LYRICS200'
        if tail.endswith(exact):
            return 'duplicate_title_frames', len(exact)
    if tail[-32:-24] == b'APETAGEX' and re.fullmatch(r'[0-9]+(?:/[0-9]+)?', tags['tracknumber']):
        value = tags['tracknumber'].encode('ascii')
        item = len(value).to_bytes(4, 'little') + bytes(4) + b'Track\0' + value
        attr = b'APETAGEX' + (2000).to_bytes(4, 'little') + (len(item)+32).to_bytes(4, 'little')
        attr += (1).to_bytes(4, 'little')
        exact = attr + b'\0\0\0\xa0' + bytes(8) + item + attr + b'\0\0\0\x80' + bytes(8)
        if tail.endswith(exact):
            return 'duplicate_track_frames', len(exact)
    return '', 0


def _frames(f, start, end, cbr):
    """Demand complete MPEG-1 Layer III frames with no gaps or partial last frame."""
    bitrate = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
    rate = (44100, 48000, 32000)
    count = 0
    pos = start
    while pos < end:
        f.seek(pos)
        hdr = int.from_bytes(f.read(4), 'big')
        slot, freq = (hdr >> 12) & 15, (hdr >> 10) & 3
        need(hdr >> 17 == 0x7ffd and slot not in (0, 15) and freq != 3
             and (not cbr or hdr >> 10 == 0x3ffef8), 'Unklarer MP3-Frame')
        pos += 144000 * bitrate[slot] // rate[freq] + ((hdr >> 9) & 1)
        count += 1
    need(pos == end and count > (14000 if cbr else 100), 'MP3-Framefolge unvollständig')
    return count


def _mp3(path, job, source, undo):
    size = path.stat().st_size
    if not 1024 < size <= 64 * 1024**2:
        return {}
    with path.open('rb') as f:
        header = f.read(10)
        if header[:4] == b'ID3\x04':
            from music_repair45 import repair_v24
            return repair_v24(path, job, source, undo)
        f.seek(max(10, size - 2048))
        tail = f.read(2048)
        if (header[:4] != b'ID3\x03' or header[5] or max(header[6:]) >= 128
                or tail[-128:-125] != b'TAG'):
            return {}
        first = 10 + sum(x << i for x, i in zip(header[6:], (21, 14, 7, 0)))
        tags, _ = metadata(path.parent.parent, Path(job['work']) / path.name,
                           job['prep']['files'][path.name]['stamp'])
        kind, length = _redundant_tag(tail[:-128], tags)
        if not kind:
            # One observed encoder left a second copy of 128 bytes of frame
            # payload (not a frame header) immediately before the final ID3v1.
            extra = tail[-256:-128]
            if (first != 4096 or not 10 * 1024**2 < size < 30 * 1024**2
                    or (extra[0] == 255 and extra[:4] != bytes([255])*4)
                    or len(set(extra)) <= 25):
                return {}
            f.seek(0)
            data = f.read(size)
            if data.count(extra) != 2 or data.find(extra, first, size - 256) <= first:
                return {}
            kind, length = 'duplicate_after_last_frame', 128
        end = size - 128 - length
        frames = _frames(f, first, end, kind == 'duplicate_after_last_frame')
    _patch(path, job, source, end, tail[-128-length:], tail[-128:], undo)
    # A full floating-point and fixed-point decoder pass must agree on success.
    for decoder in ('mp3float', 'mp3'):
        _run(_decoder() + ['-f', 'mp3', '-c:a', decoder, '-i', str(path), '-map', '0:a:0', '-f', 'null', '-'])
    return {kind: frames}


def repair_legacy_wave(path, original, expected_recording, *, intake=False, enabled=True):
    """Normalize on a private copy only. Intake still requires a later catalog match."""
    from music_copy52 import repair_wave
    from music_wave53 import probe

    with opened(path.parent, path.name) as fd, os.fdopen(fd, 'rb', closefd=False) as src:
        legacy = probe(src)
    if not legacy:
        return None
    need(enabled, 'WAV-Reparatur ist nicht freigegeben')
    if intake:
        # Folder intake has no Lidarr proposal yet. Do not invent a target.
        # The watcher's _choose checks this exact ID against the live release.
        expected_recording = legacy.recording
    need(legacy.recording == expected_recording, 'WAV-Aufnahme passt nicht zur Zielposition')
    result = repair_wave(path, original, expected_recording)
    need(result is not None, 'WAV-Arbeitskopie vor Reparatur verändert')
    return result


def repair_copy(path, original, job, *, source=None, expected_recording=None, intake=False):
    """Only for a just-created job copy. The caller must fully verify it again.

    Unknown formats stay unchanged. Failed stream checks undo only our own
    byte ranges, using the same inode and digest checks as the forward edits.
    """
    from music22 import DOWNLOADS

    source = mounted(DOWNLOADS).resolve(strict=True) if source is None else path_root(source)
    snapshot = _stage(path, job, source)
    record = job['prep']['files'][path.name]
    need(record['hash'] == original and record['stamp'] == snapshot and sha256_file(path) == original,
         'Arbeitskopie weicht vom Download ab')
    if path.suffix == '.wav':
        # Unlike the in-place FLAC/MP3 patches, this verified replacement
        # changes inode. Record the new copy for post-checks and safe cleanup.
        repaired = repair_legacy_wave(path, original, expected_recording, intake=intake)
        if not repaired:
            return {}
        _, after = repaired
        need(sha256_file(path) == after['unchanged'] and not after.get('legacy_wave53'),
             'WAV-Kopie nach Reparatur verändert')
        remember(job, path, after['unchanged'])
        need(_stage(path, job, source) == job['prep']['files'][path.name]['stamp'],
             'WAV-Arbeitskopie während der Prüfung geändert')
        return {'wav_legacy53': 1}
    undo = []
    try:
        if path.suffix == '.flac':
            changes = _flac(path, job, source, undo)
        elif path.suffix == '.mp3':
            changes = _mp3(path, job, source, undo)
        else:
            return {}
    except Review:
        for patch in reversed(undo):
            _patch(path, job, source, *patch)
        need(sha256_file(path) == original, 'Rücknahme der Arbeitskopie unklar')
        raise
    need(_stage(path, job, source) == job['prep']['files'][path.name]['stamp'],
         'Arbeitskopie während der Prüfung geändert')
    return changes


def _tags(path, job, snapshot):
    """A descriptor has no extension. Treat native FLAC after ID3 as FLAC."""
    rel = Path(job['work']) / path.name
    if path.suffix != '.flac':
        return metadata(path.parent.parent, rel, snapshot)[0], b''
    from mutagen.flac import FLAC
    tags = {}
    with opened(path.parent.parent, rel) as fd, os.fdopen(os.dup(fd), 'rb') as src:
        need(stamp(os.fstat(fd)) == snapshot, 'Arbeitskopie ausgetauscht')
        header = src.read(10)
        prefix = b''
        if header[:3] == b'ID3':
            need(len(header) == 10 and max(header[6:]) < 128, 'Unbekannter ID3-Vorspann')
            size = sum(x << i for x, i in zip(header[6:], (21, 14, 7, 0)))
            need(0 < size <= 8 * 1024**2, 'ID3-Vorspann zu groß')
            prefix = hashlib.sha256(header + src.read(size)).digest()
            need(src.read(4) == b'fLaC', 'FLAC nach ID3 nicht bestätigt')
        src.seek(0)
        audio = FLAC(src)
        for key in TAGS:
            values = audio.get(key, [])
            need(len(values) <= 1 and all(len(str(v)) <= 512 for v in values), 'Mehrdeutige Metadaten')
            tags[key] = str(values[0]).strip() if values else ''
        need(stamp(os.fstat(fd)) == snapshot, 'Arbeitskopie während der Prüfung geändert')
    return tags, prefix


def _enrich(path, job, source, cfg, proof, additions, prefix):
    """Use the ordinary tag editor and PCM recheck with a pinned writable descriptor."""
    def write_ids(dest, before, updates):
        import mutagen
        from mutagen.flac import FLAC
        need(dest == path and updates == additions, 'Unerwartete Tag-Änderung')
        with _edit(path, job, source) as out:
            flac = dest.suffix == '.flac'
            head = out.read(4)
            legacy = b''
            if not flac:
                out.seek(-128, os.SEEK_END)
                legacy = out.read(128)
            out.seek(0)
            item = FLAC(out) if flac else mutagen.File(out, easy=True)
            need(item is not None, 'Unbekannte Metadaten')
            for tag, value in updates.items():
                need(not item.get(tag), 'Vorhandene MusicBrainz-Kennung')
                item[tag] = [value]
            out.seek(0)
            if not flac and head[:3] == b'ID3' and head[3] in (3, 4):
                item.save(out, v2_version=head[3])
            else:
                item.save(out)
            # Mutagen may rewrite legacy comments when adding ID3v2 fields.
            # Preserve the complete ID3v1 block including encoding and padding.
            if legacy.startswith(b'TAG'):
                out.seek(-128, os.SEEK_END)
                need(out.read(3) == b'TAG', 'ID3v1-Block verschoben')
                out.seek(-128, os.SEEK_END)
                need(out.write(legacy) == 128, 'ID3v1-Block unvollständig')

    options = dict(cfg, tags=True, gain=False, cover=False, lyrics=False, convert=False)
    edits = edit_copy(path, {'file': path.name, 'tags': additions}, options, proof,
                      path.parent, Path(), {}, writer=write_ids)
    tags, after_prefix = _tags(path, job, job['prep']['files'][path.name]['stamp'])
    expected = {key: proof['tags'].get(key, '').strip() for key in TAGS}
    need(edits == additions and tags == expected | additions and prefix == after_prefix,
         'Ergänzung der Arbeitskopie nicht bestätigt')
    return edits


def prepare(args, doc, item, path, job, cfg, current, verify):
    """Prepare an item after the independent live identify() check."""
    target = item['target']
    name = item['path']
    signature = doc['entries'][name]
    need(doc['status'] == 'scanned' and item['action'] == 'candidate' and signature[-1] == 1
         and not target.get('file') and not target.get('path') and norm(target['status']) == 'official'
         and all(type(target[k]) is int and target[k] > 0 for k in ('artistId', 'albumId', 'release', 'track', 'ms'))
         and all(job['row'][k] == target[k] for k in ('artistId', 'albumId'))
         and job['config'] == digest(cfg) and cfg['enabled'] and cfg['gate_confirmed']
         and path.suffix == Path(name).suffix.lower() and path.suffix[1:] in intake_formats(cfg),
         'Ziel oder Importfreigabe nicht bestätigt')
    tolerance = min(2000, cfg['tolerance_ms'])
    need(compatible(item['tags'], item['ms'], target, tolerance), 'Zuordnung des Manifests nicht bestätigt')
    source = path_root(args.root)
    path_root(path.parent.parent)
    _stage(path, job, source, created=False)
    src = Path(check_folder(doc['folder'])) / relative('/' + name, '/')
    original = copy_checked(source, src, path, signature)
    snapshot = _stage(path, job, source)
    need(snapshot[:2] != signature[:2] and sha256_file(path) == original, 'Arbeitskopie nicht unabhängig')
    remember(job, path, original)
    changes = {}
    if target.get('match43',{}).get('canonical45'):
        from music_tags45 import original_release
        need(original_release(path.parent, path.name, snapshot, item['tags'])
             == target['match43']['release_title'], 'Ursprünglicher Editionstitel fehlt')
    modify = doc.get('policy43', {}).get('repairs', True) is True and _position(item['tags'], target, current)
    if modify:
        before, prefix = _tags(path, job, snapshot)
        need(not prefix or item.get('recovered43') == 'id3_flac', 'ID3-Vorspann nicht geprüft')
        need(before == {k:item['tags'].get(k, '') for k in TAGS}, 'Tags weichen vom Manifest ab')
        # A decoder can skip over bad FLAC padding silently. Inspect the header
        # first. MP3 tail repairs, in contrast, are only for rejected streams.
        if path.suffix == '.flac':
            changes = repair_copy(path, original, job, source=source)
        elif path.suffix == '.wav':
            changes = repair_copy(path, original, job, source=source, expected_recording=target['recording'])
    try:
        proof = verify(path)
    except Review:
        if not modify or path.suffix != '.mp3':
            raise
        changes = repair_copy(path, original, job, source=source)
        if not changes:
            raise
        proof = verify(path)
    need(not proof.get('legacy_wave53'), 'WAV-Reparatur nicht bestätigt')
    ms = round(1000 * proof['samples'] / proof['rate'])
    old = proof['tags']
    need(all(old.get(k, '').strip() == item['tags'].get(k, '') for k in TAGS)
         and compatible(old, ms, target, tolerance), 'Tag oder dekodierte Laufzeit passt nicht')
    if modify and cfg['tags'] and path.suffix != '.wav':
        additions = {key:target[field] for key, field in IDS.items() if not old.get(key)}
        if additions:
            changes.update(_enrich(path, job, source, cfg, proof, additions, prefix))
    record = job['prep']['files'][path.name]
    copied = sha256_file(path)
    need(copied == record['hash'] and (changes or copied == original)
         and _stage(path, job, source) == record['stamp'], 'Arbeitskopie vor Abschluss verändert')
    return proof, original, copied, changes
