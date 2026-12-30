"""Small read-only evidence snapshots for review. No access during dashboard refresh."""

import base64
import hashlib
import os
from pathlib import Path
import subprocess

from music_audio import IMPORT_AUDIO as AUDIO, Review, digest, inventory, opened, relative, stamp, tool


def metadata(stream, *, include_ids=False, wave=False):
    import mutagen

    try:
        if wave:
            from imports25_audio import wave_metadata

            data = wave_metadata(stream)
            names = {'artist': 'artist', 'albumartist': 'album_artist', 'title': 'title',
                     'album': 'album', 'discnumber': 'disc', 'tracknumber': 'number'}
            if include_ids:
                names.update({k: k for k in data['tags'] if k.startswith('musicbrainz_')})
            return dict({dest: data['tags'][k][:160] for k, dest in names.items() if data['tags'][k]},
                        duration=round(data['ms'] / 1000, 2))
        audio = mutagen.File(stream, easy=True)
        # Untagged Mutagen objects are falsey even when the stream is valid.
        if audio is None or audio.info is None:
            raise Review('Keine lesbaren Quelltags')
        tags = {}
        for src, target in [
            ('artist', 'artist'),
            ('albumartist', 'album_artist'),
            ('title', 'title'),
            ('album', 'album'),
            ('discnumber', 'disc'),
            ('tracknumber', 'number'),
        ]:
            values = audio.get(src)
            if values:
                tags[target] = str(values[0])[:160]
        tags['duration'] = round(audio.info.length, 2)
        if include_ids:
            bitrate = getattr(audio.info,'bitrate',None)
            if type(bitrate) in (float,int) and 0<bitrate<1e8:
                tags['bitrate'] = bitrate
            for name in ('musicbrainz_trackid', 'musicbrainz_releasetrackid', 'musicbrainz_albumid'):
                values = audio.get(name)
                if values and len(values) == 1:
                    tags[name] = str(values[0])[:160]
        return tags
    except (mutagen.MutagenError, OSError, TypeError, IndexError):
        raise Review('Quelltags nicht lesbar') from None


def evidence(db, api, ctx, job, index, *, include_ids=False, sources=None):
    from music22 import DOWNLOADS, folder_of, require_window

    cfg = db.config
    row = job['row']
    if (
        not cfg['enabled']
        or job.get('config') != digest(cfg)
        or not job.get('input_snapshot')
        or not row.get('downloadId')
    ):
        raise Review('Zuerst eine aktuelle Vorschau der Eingangsdateien erstellen')
    require_window(ctx)
    folder = folder_of(row, cfg)
    entries = inventory(DOWNLOADS, folder, cfg)
    if digest(entries) != job['input_snapshot']:
        raise Review('Eingang verändert. Vorschau erneut erstellen.')
    files = sorted(name for name in entries if Path(name).suffix.lower() in AUDIO)
    if index is not None:
        if type(index) is not int or not 0 <= index < len(files):
            raise Review('Ungültige Quellposition')
        files = [files[index]]
    elif len(files) > 20:
        raise Review('Für große Sammlungen eine einzelne Quellposition auswählen')
    tags = []
    for name in files:
        require_window(ctx)
        with opened(DOWNLOADS, folder / name) as fd:
            with os.fdopen(fd, 'rb', closefd=False) as stream:
                tags.append(metadata(stream, include_ids=include_ids, wave=Path(name).suffix.lower() == '.wav'))
            if stamp(os.fstat(fd)) != entries[name]:
                raise Review('Datei während der Prüfung verändert')
            if sources is not None:
                sources.append((folder / name, entries[name]))
    # One bounded paginated operation. Never forward a download ID, URL, path, client, or raw data.
    history = []
    for event in api.pages('history', downloadId=row['downloadId']):
        if (
            event.get('downloadId') == row['downloadId']
            and event.get('albumId') == row['albumId']
            and event.get('artistId') == row['artistId']
        ):
            history.append(
                dict(
                    status=str(event.get('eventType', ''))[:60],
                    year=str(event.get('date', ''))[:4],
                    quality=str(((event.get('quality') or {}).get('quality') or {}).get('name', ''))[:40],
                )
            )
    if not history:
        raise Review('Keine bestätigte Downloadhistorie. Keine KI-Abfrage gesendet.')
    return dict(
        tracks=tags, evidence=history[:12], count=len(history), matches=job['plan'].get('missing', [])[:20]
    )


def preview_image(data):
    """Decode only JPEG or PNG, cap decoder allocations and produce a small fixed-format preview."""
    codec = (
        'png'
        if data.startswith(b'\x89PNG\r\n\x1a\n')
        else 'mjpeg'
        if data.startswith(b'\xff\xd8\xff')
        else ''
    )
    if not codec or len(data) > 5242880:
        raise Review('Titelbild zu groß oder kein unterstütztes Bild')
    try:
        r = subprocess.run(
            [
                tool('ffmpeg'),
                '-nostdin',
                '-v',
                'error',
                '-max_alloc',
                '16777216',
                '-threads',
                '1',
                '-protocol_whitelist',
                'pipe',
                '-f',
                'image2pipe',
                '-c:v',
                codec,
                '-i',
                'pipe:0',
                '-vf',
                'scale=144:144:force_original_aspect_ratio=decrease',
                '-frames:v',
                '1',
                '-c:v',
                'mjpeg',
                '-q:v',
                '6',
                '-threads',
                '1',
                '-f',
                'image2pipe',
                'pipe:1',
            ],
            input=data,
            stderr=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            timeout=6,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise Review('Bildprüfung nicht verfügbar') from None
    if r.returncode or not r.stdout.startswith(b'\xff\xd8\xff') or len(r.stdout) > 24576:
        raise Review('Titelbild konnte nicht geprüft werden')
    return base64.b64encode(r.stdout).decode('ascii')


def artwork(db, ctx, row, plan):
    """The first eligible source wins. An existing picture is never replaced."""
    import mutagen
    from music22 import DOWNLOADS, require_window
    from music_metadata import path_of
    import music_sources22 as sources

    require_window(ctx)
    path = path_of(row)
    if path.is_symlink() or path.stat().st_nlink != 1 or path.stat().st_size != row['size']:
        raise Review('Arbeitskopie verändert')
    audio = mutagen.File(path)
    if not audio:
        raise Review('Arbeitskopie nicht lesbar')
    images = audio.pictures if path.suffix == '.flac' else audio.tags.getall('APIC') if audio.tags else []
    if images:
        return 'Eingebettet', images[0].data
    if not db.config['cover']:
        return 'Deaktiviert', None
    task = row.get('batch') or {}
    if task.get('source') == 'download':
        f = relative(task['file']['path'], db.config['inbox'])
        for name in ('cover.jpg', 'folder.jpg', 'cover.png'):
            try:
                with opened(DOWNLOADS, f.parent / name) as fd:
                    before = stamp(os.fstat(fd))
                    if not 0 < before[2] <= 5242880:
                        continue
                    data = os.read(fd, before[2])
                    if len(data) != before[2] or before != stamp(os.fstat(fd)):
                        raise Review('Titelbild verändert')
                    return name, data
            except FileNotFoundError:
                continue
    mbid = plan['mbid']
    if sources.settings(db)['config']['cover'] and sources.MBID.fullmatch(mbid):
        data = sources.download(sources.COVER + '/release/' + mbid + '/front-500')
        if data:
            return 'Cover Art Archive', data
    return 'Kein Titelbild', None


def artwork_preview(db, ctx, row, plan):
    source, data = artwork(db, ctx, row, plan)
    image = dict(
        source=source,
        add=bool(data and source != 'Eingebettet'),
        fingerprint=hashlib.sha256(data).hexdigest() if data else None,
    )
    if data:
        image['thumbnail'] = preview_image(data)
    return image


def confirm_artwork(db, ctx, row, plan, external):
    approved = row.get('artwork')
    if not approved:
        return
    remote = external.pop('cover', None)
    if approved['add']:
        if approved['source'] == 'Cover Art Archive':
            source, data = 'Cover Art Archive', remote
        else:
            source, data = artwork(db, ctx, row, plan)
        if (
            source != approved['source']
            or not data
            or hashlib.sha256(data).hexdigest() != approved['fingerprint']
        ):
            raise Review('Titelbild hat sich geändert. Neue Vorschau erforderlich.')
        external['cover'] = data
