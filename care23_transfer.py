"""Queue an existing local album without trusting paths or creating duplicate imports."""
from pathlib import PurePosixPath
import secrets
import time

from music_activation53 import intake_formats
from music_audio import inventory, relative, IMPORT_AUDIO, digest, norm, Review
from music_batch import check_overlap, queue


def stage(db, ctx, p, confirm):
    import music22
    import cleanup22
    import care23
    config = db.config
    if (not config['enabled'] or not config['sole_owner'] or not config['gate_confirmed']
            or not config.get('secret') or db.pending() or not ctx['media_allowed']()):
        raise Review('Musikprofil, Importzuständigkeit, Audioprüfung, Medienfenster und offene Importe prüfen')
    rel = relative(p.get('path'), config['inbox'])
    folder = PurePosixPath(p['path'])
    for base in [config['stage'], config['library'], *(item['folder'] for item in db.get('inputs', {}).values())]:
        if folder.is_relative_to(base) or PurePosixPath(base).is_relative_to(folder):
            raise Review('Vorhandener Eingang, Bibliothek oder Arbeitsbereich überschneidet sich')
    jobs = music22.Lidarr(config, ctx).queue()
    check_overlap(folder, jobs, None, None)
    if not ctx['media_allowed']():
        raise Review('Medienfenster geschlossen')
    entries = inventory(music22.DOWNLOADS, rel, config)
    options = db.get('cleanup.config', cleanup22.DEFAULT)
    rules = db.get('care.rules', care23.RULES)
    for name in entries:
        base = PurePosixPath(name).name
        if (any(norm(term) in norm(str(rel / name)) for term in config['exclude'])
                or cleanup22._matches(base,options['patterns']) or care23.caution(base,rules)):
            raise Review('Ein Ausschluss- oder Dateimuster trifft im gewählten Ordner zu')
    audio = sorted(n for n in entries if PurePosixPath(n).suffix.lower() in IMPORT_AUDIO)
    if not audio or any(PurePosixPath(n).suffix.lower()[1:] not in intake_formats(config) for n in audio):
        raise Review('Format nicht für den Musikimport freigegeben')
    files = [dict(path=str(folder / name), stamp=entries[name]) for name in audio]
    fingerprint = digest([config, entries, str(folder), options, rules])
    if not confirm:
        ticket = dict(at=time.time(), fingerprint=fingerprint, token=secrets.token_hex(18))
        db.put('beets.stage', ticket)
        return dict(token=ticket['token'], title=folder.name, files=audio, size=sum(f['stamp'][2] for f in files))
    ticket = db.get('beets.stage')
    if (not ticket or ticket['token'] != p.get('token') or ticket['fingerprint'] != fingerprint
            or not 0 <= time.time()-ticket['at'] <= 60 or not ctx['media_allowed']()):
        raise Review('Vorschau abgelaufen oder Quellen geändert')
    db.put('beets.stage', {})
    return queue(db, files, 'Einzeldatei', digest(config), 'manual')
