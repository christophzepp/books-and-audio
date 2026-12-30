"""Write confirmed catalogue tags only to verified, independent staging copies.

Decode the entire input and edited copy. The staged input is replaced only
after native tag readback and matching PCM proofs. No codec conversion,
network I/O, source-file edits or catalogue updates take place here.
"""
import contextlib
import hashlib
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess

import mutagen
from mutagen.asf import ASF
from mutagen.flac import FLAC
from mutagen.id3 import TALB, TIT2, TPE1, TPE2, TPOS, TRCK, TXXX, UFID
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4, MP4FreeForm
from mutagen.wave import WAVE

import music22
import music_audio as au
from music_orphans40 import need, path_root
from music_pool44 import _metadata

_TYPES = {'.mp3': MP3, '.flac': FLAC, '.m4a': MP4, '.wma': ASF, '.wav': WAVE}
_MB = dict(musicbrainz_trackid='Track Id', musicbrainz_albumid='Album Id',
           musicbrainz_releasetrackid='Release Track Id', musicbrainz_albumartistid='Album Artist Id',
           musicbrainz_releasegroupid='Release Group Id')
_ID3 = dict(title=TIT2, artist=TPE1, album=TALB, albumartist=TPE2, tracknumber=TRCK, discnumber=TPOS)
_ASF = dict(title='Title', artist='Author', album='WM/AlbumTitle', albumartist='WM/AlbumArtist',
            tracknumber='WM/TrackNumber', discnumber='WM/PartOfSet')
_MP4 = dict(title='©nam', artist='©ART', album='©alb', albumartist='aART',
            tracknumber='trkn', discnumber='disk')
_REQUIRED = set(_ID3) | {'musicbrainz_trackid', 'musicbrainz_albumid', 'musicbrainz_releasetrackid'}
_UUID = re.compile(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}')


def _validate(target):
    need(isinstance(target, dict) and _REQUIRED <= set(target) <= set(_ID3) | set(_MB),
         'Vollständige Katalogdaten erforderlich')
    for k, v in target.items():
        need(isinstance(v, str) and 0 < len(v) <= 512 and v.isprintable() and v.strip() == v,
             'Ungültiges Metadatenfeld')
        if k in _MB:
            need(_UUID.fullmatch(v) and v.strip('0-'), 'Ungültige MusicBrainz-Kennung')
        if k in ('tracknumber', 'discnumber'):
            need(re.fullmatch('[1-9][0-9]{0,3}', v), 'Eindeutige numerische Position erforderlich')
    ids = [target[k] for k in _MB if k in target]
    need(len(ids) == len(set(ids)), 'Mehrfach verwendete MusicBrainz-Kennung')


def _tag(key, ext, value):
    """Return canonical native key and native value for both write and readback."""
    if ext == '.flac':
        return key, [value]
    if ext == '.wma':
        return ('MusicBrainz/' + _MB[key] if key in _MB else _ASF[key]), value
    if ext == '.m4a':
        if key in _MB:
            return '----:com.apple.iTunes:MusicBrainz ' + _MB[key], [MP4FreeForm(value.encode('ascii'))]
        return _MP4[key], [(int(value), 0)] if key in ('tracknumber', 'discnumber') else [value]
    if key == 'musicbrainz_trackid':
        frame = UFID(owner='http://musicbrainz.org', data=value.encode('ascii'))
    elif key in _MB:
        frame = TXXX(encoding=3, desc='MusicBrainz ' + _MB[key], text=[value])
    else:
        frame = _ID3[key](encoding=3, text=[value])
    return frame.HashKey, frame


def _write(handle, ext, target):
    handle.seek(0)
    audio = _TYPES[ext](handle)
    if audio.tags is None:
        audio.add_tags()
    for name, value in target.items():
        key, field = _tag(name, ext, value)
        audio.tags[key] = field
    handle.seek(0)
    audio.save(handle)
    handle.flush()
    os.fsync(handle.fileno())
    handle.seek(0)
    audio = _TYPES[ext](handle)
    for name, value in target.items():
        key, field = _tag(name, ext, value)
        actual = audio.tags[key]
        if ext == '.wma':
            need([str(x) for x in actual] == [value], 'ASF-Feld nicht bestätigt')
        elif isinstance(field, UFID):
            need(actual.data == field.data, 'Aufnahmekennung nicht bestätigt')
        elif ext in ('.wav', '.mp3'):
            need(actual.text == [value], 'ID3-Feld nicht bestätigt')
        else:
            need(actual == field, 'Metadatenfeld nicht bestätigt')
    # EasyMP4 does not expose the release-track atom. It was checked above.
    inventory = _metadata(handle, ext)
    need(not inventory['ambiguous'], 'Widersprüchliche Metadaten')
    for k, value in inventory['tags'].items():
        if ext == '.m4a' and k == 'musicbrainz_releasetrackid' and not value:
            continue
        need(value == target[k], 'Katalogwerte nicht eindeutig bestätigt')


def _check(path, handle):
    st = os.fstat(handle.fileno())
    need(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid == os.geteuid()
         and 0 < st.st_size <= 2**31 and au.stamp(st) == au.stamp(path.lstat()),
         'Arbeitskopie ist verlinkt, ungültig oder verändert')
    return au.stamp(st)


def _prepare(path, source_sha, target, verified_previous):
    _validate(target)
    root = path_root(music22.STAGE)
    rel = au.relative(str(path), str(root))
    ext = path.suffix.lower()
    need(ext in _TYPES and path.resolve(strict=True) == path and
         isinstance(source_sha, str) and re.fullmatch('[a-f0-9]{64}', source_sha),
         'Ungeeignete Arbeitskopie oder Prüfsumme')
    with contextlib.ExitStack() as stack:
        source_fd = stack.enter_context(au.opened(root, rel))
        source = stack.enter_context(os.fdopen(source_fd, 'rb', closefd=False))
        stamp = _check(path, source)
        need(stamp[0] == root.stat().st_dev and hashlib.file_digest(source, 'sha256').hexdigest() == source_sha,
             'Arbeitskopie stimmt nicht mit der freigegebenen Quelle überein')
        original = _metadata(source, ext)
        need(not original['ambiguous'], 'Widersprüchliche Angaben in der Arbeitskopie')
        previous = original['tags'].get('musicbrainz_trackid')
        if verified_previous is not None:
            need(previous and previous == verified_previous and _UUID.fullmatch(previous) and previous.strip('0-'),
                 'Bisherige Aufnahmekennung nicht bestätigt')
        elif previous and previous != target['musicbrainz_trackid']:
            raise au.Review('Aufnahmekennung widerspricht der Quelle')
        before = au.verify_copy(path)
        if rel.parent.parts:
            parent = stack.enter_context(au.opened(root, rel.parent, directory=True))
        else:
            parent = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            stack.callback(os.close, parent)
        temp = path.with_name('.metadata-' + secrets.token_hex(16) + ext)
        fd = os.open(temp.name, os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_NOFOLLOW, 0o600, dir_fd=parent)
        handle = stack.enter_context(os.fdopen(fd, 'w+b'))
        try:
            source.seek(0)
            sha = hashlib.sha256()
            while block := source.read(524288):
                sha.update(block)
                handle.write(block)
                need(handle.tell() <= stamp[2], 'Arbeitskopie wächst')
            need(sha.hexdigest() == source_sha and _check(path, source) == stamp,
                 'Arbeitskopie während der Prüfung geändert')
            _write(handle, ext, target)
            changed = _check(temp, handle)
            after = au.verify_copy(temp)
            need(all(before[k] == after[k] for k in ('pcm', 'rate', 'bits', 'channels', 'samples'))
                 and before.get('codec') == after.get('codec'), 'Tonspur nach Metadatenänderung abweichend')
            need(_check(temp, handle) == changed and _check(path, source) == stamp,
                 'Datei vor der Übernahme verändert')
            os.fchmod(fd, stat.S_IMODE(os.fstat(source_fd).st_mode) & 0o666)
            os.replace(temp.name, path.name, src_dir_fd=parent, dst_dir_fd=parent)
            os.fsync(parent)
            return before, after
        finally:
            with contextlib.suppress(FileNotFoundError):
                if os.path.samestat(os.fstat(fd), os.stat(temp.name, dir_fd=parent, follow_symlinks=False)):
                    os.unlink(temp.name, dir_fd=parent)


def prepare(path, source_sha, target, *, verified_previous=None):
    """Return (before, after) verify_copy proofs. Tags never establish identity."""
    try:
        return _prepare(Path(path), source_sha, target, verified_previous)
    except au.Review:
        raise
    except (OSError, ValueError, TypeError, mutagen.MutagenError, KeyError, AttributeError,
            RuntimeError, subprocess.SubprocessError) as exc:
        raise au.Review('Arbeitskopie konnte nicht eindeutig geprüft werden') from exc
