"""Reversible removal of NVMe working copies. Keep occupied space in the existing quota."""

import json
import re
import stat
import time
from music_audio import IMPORT_AUDIO, Review, digest, sha256_file

TRASH = 'trash23:'
ACTIVE = 'audio-entry:'


def listing(db):
    result = []
    for (raw,) in db.db.execute("SELECT v FROM meta WHERE k LIKE 'trash23:%' ORDER BY rowid DESC"):
        row = json.loads(raw)
        result.append(
            dict(
                id=row['id'],
                name=row['name'],
                bytes=row['bytes'],
                removed=row['removed23'],
                until=row['until23'],
                signature=digest(row),
            )
        )
    return result


def eligible(row):
    return bool(row.get('ext') in IMPORT_AUDIO and row.get('hash') and row.get('status') == 'inspected'
                and not any(row.get(k) for k in ('derived','batch','parent')))


def _check(row):
    from music_metadata import path_of

    if not eligible(row):
        raise Review('Nur geprüfte MP3-, FLAC- und WAV-Arbeitskopien sind zulässig.')
    try:
        path = path_of(row)
        info = path.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_size != row['bytes']
            or set(path.parent.iterdir()) != {path}
            or sha256_file(path) != row['hash']
        ):
            raise Review('Arbeitskopie verändert oder Verzeichnis nicht eindeutig.')
        return path
    except OSError:
        raise Review('Arbeitskopie ist nicht mehr verfügbar.') from None


def handle(db, action, p):
    key = p.get('id')
    if not isinstance(key, str) or not re.fullmatch('[a-f0-9]{32}', key) or p.get('confirm') is not True:
        raise Review('Bitte den Vorgang für diese Arbeitskopie bestätigen.')
    src, dest = (ACTIVE, TRASH) if action == 'trash' else (TRASH, ACTIVE)
    row = db.get(src + key)
    if (
        not row
        or row.get('id') != key
        or row.get('status') != 'inspected'
        or row.get('derived')
        or row.get('parent')
        or row.get('batch')
        or db.get(dest + key)
        or db.pending()
        or any(key in json.dumps(task) for task in db.get('batch', []))
    ):
        raise Review('Nur ungebundene, vollständig geprüfte Kopien ohne laufenden Auftrag auswählen.')
    if digest(row) != p.get('signature'):
        raise Review('Eintrag geändert. Liste aktualisieren.')
    now = int(time.time())
    path = _check(row)
    if action == 'trash':
        row.update(removed23=now, until23=now + 86400 * db.config['retention_days'])
    elif action == 'recover':
        row.pop('removed23')
        row.pop('until23')
    elif action == 'purge_trash':
        if row.get('until23', now + 1) > now:
            raise Review('Die Aufbewahrungsfrist läuft noch.')
        path.unlink()
        path.parent.rmdir()
    else:
        raise Review('Unbekannte Aktion.')
    with db.db:
        db.db.execute('BEGIN IMMEDIATE')
        if action != 'purge_trash':
            db.put(dest + key, row)
        db.db.execute('DELETE FROM meta WHERE k=?', (src + key,))
    return {'ok': True}
