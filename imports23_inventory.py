"""Inspect a single approved queue directory without executing or opening any download."""

from collections import Counter
import os
from pathlib import PurePosixPath
import stat
import time

from music_activation53 import intake_formats
from music_audio import Review, digest, mounted, opened, relative, stamp
from music_batch import check_window
from imports24 import guard
from third_party.imports import cleanup, file_system, queue_check

PROGRAMS = cleanup.parse_patterns(cleanup.PROGRAM_TYPES)
EXTRAS = cleanup.parse_patterns(cleanup.KNOWN_EXTRAS)
LABELS = {
    'audio': 'Audio im freigegebenen Format',
    'unsupported': 'Anderes Audioformat',
    'archive': 'Archive',
    'video': 'Videos',
    'partial': 'Unvollständige Downloads',
    'program': 'Programme oder Skripte',
    'extra': 'Begleitdateien',
    'special': 'Verknüpfungen oder Sonderdateien',
    'unknown': 'Unbekannte Dateitypen',
    'custom': 'Eigene Muster für Begleitdateien',
    'protected': 'Ausgeschlossene Pfade',
}


def kind(entry, formats, mode):
    if not stat.S_ISREG(mode):
        return 'special'
    name = entry.lower()
    ext = PurePosixPath(name).suffix
    if ext in file_system.AUDIO_EXTENSIONS:
        return 'audio' if ext[1:] in formats else 'unsupported'
    if ext in queue_check.VIDEO_EXTENSIONS:
        return 'video'
    if queue_check.ARCHIVE_PATTERN.search(name):
        return 'archive'
    if cleanup._matches(name, PROGRAMS):
        return 'program'
    if ext in ('.part', '.partial', '.crdownload', '.!qb', '.tmp'):
        return 'partial'
    if cleanup._matches(name, EXTRAS):
        return 'extra'
    return 'unknown'


def inspect(db, api, ctx, p):
    import music22
    from music_clients import require_complete

    cfg = db.config
    job = db.job(p.get('job'))
    row = (job or {}).get('row') or {}
    if (
        not job
        or job['config'] != digest(cfg)
        or row.get('downloadClient') != cfg['client']
        or not row.get('downloadId')
        or row.get('status') != 'completed'
        or row.get('sizeleft') != 0
        or row.get('trackedDownloadState') in ('importing', 'imported', 'importPending')
        or not cfg['sole_owner']
        or not cfg['gate_confirmed']
        or db.pending()
    ):
        raise Review('Nur abgeschlossene, freigegebene Downloads in der aktuellen Warteschlange prüfen')
    check_window(ctx)
    source = music22.folder_of(row, cfg)
    reason = guard(cfg, row['outputPath'])
    if reason:
        raise Review(reason)
    custom = cleanup.parse_patterns(cfg.get('imports24', {}).get('junk', []))
    current = [r for r in api.queue() if r.get('downloadId') == row['downloadId']]
    if len(current) != 1 or music22.queue_record(current[0]) != row:
        raise Review('Download inzwischen verändert oder mehrfach vorhanden')
    if cfg.get('source'):
        require_complete(cfg, ctx, cfg['source_profile'], row)
    else:
        api.active_sab(row)
    check_window(ctx)
    root = mounted(music22.DOWNLOADS)
    pending = [source]
    counts = Counter()
    unknown = Counter()
    seen = recent = 0
    sizes = 0
    while pending:
        check_window(ctx)
        rel = pending.pop()
        if len(rel.parts) > len(source.parts) + 6:
            raise Review('Zu viele Unterordner für die Diagnose')
        try:
            with opened(root, rel, directory=True) as fd:
                start = stamp(os.fstat(fd))
                with os.scandir(fd) as entries:
                    for entry in entries:
                        seen += 1
                        if seen > 1024:
                            raise Review('Über 1024 Einträge. Download zur Prüfung aufteilen.')
                        path = rel / entry.name
                        relative('/' + str(path), '/')
                        if guard(cfg, PurePosixPath(cfg['inbox']) / path):
                            counts['protected'] += 1
                            continue
                        st = entry.stat(follow_symlinks=False)
                        if stat.S_ISDIR(st.st_mode):
                            pending.append(path)
                            continue
                        category = kind(entry.name, intake_formats(cfg), st.st_mode)
                        if category in ('extra', 'unknown') and cleanup._matches(entry.name.lower(), custom):
                            category = 'custom'
                        counts[category] += 1
                        if category == 'unknown':
                            unknown[path.suffix.lower()[:16] or 'ohne Endung'] += 1
                        if category == 'audio':
                            sizes += st.st_size
                        if st.st_mtime > time.time() - cfg['quiet']:
                            recent += 1
                if stamp(os.fstat(fd)) != start:
                    raise Review('Ordner wird noch geändert')
        except FileNotFoundError:
            if rel != source or seen:
                raise Review('Eintrag während der Diagnose verschwunden') from None
            return dict(
                summary='Downloadordner fehlt im eingebundenen Eingang. Pfad im Client prüfen.',
                items=[],
                warnings=[],
                missing=True,
            )
    warnings = []
    if counts['protected']:
        warnings.append('Geschützte Einträge wurden übersprungen. Die Bestandsangaben sind unvollständig.')
    if counts['program'] or counts['special']:
        warnings.append('Skripte, Programme und Verknüpfungen nicht öffnen.')
    if recent:
        warnings.append(f'{recent} Einträge innerhalb der Ruhezeit.')
    if counts['audio'] > cfg['max_tracks'] or sizes > cfg['max_mb'] * 1048576:
        warnings.append('Grenze für Titelzahl oder Größe überschritten.')
    if counts['unknown']:
        warnings.append('Unbekannte Endungen · ' + ', '.join(k for k, _ in unknown.most_common(5)))
    if counts['audio']:
        summary = (
            'Audiodateien vorhanden. Bei leerer Lidarr-Vorschau Zugriffsrechte und Pfade in Lidarr prüfen.'
        )
    elif counts['archive'] or counts['partial']:
        summary = 'Noch keine fertigen Audiodateien. Abschluss und Entpacken im Downloadclient prüfen.'
    elif counts['unsupported']:
        summary = 'Keine Musik in einem für dieses Profil zulässigen Format.'
    elif counts['video']:
        summary = 'Video vorhanden, keine Audiodatei.'
    elif counts:
        summary = 'Keine Audiodatei gefunden.'
    else:
        summary = 'Downloadordner ist leer.'
    return dict(
        summary=summary,
        items=[dict(kind=k, label=v, count=counts[k]) for k, v in LABELS.items() if counts[k]],
        warnings=warnings,
        missing=False,
    )
