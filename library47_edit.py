"""Approved, reversible library changes. Reuse the confined Mapper write alias."""

import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import tempfile
import time
from pathlib import Path

import imports25_files as fs
import library47_files as files
import library47_services as services
import media48
import safety50
from imports25 import permitted, settings
from imports25_mapper import exchange
from music_audio import (
    Review,
    copy_checked,
    digest,
    norm,
    opened,
    sha256_file,
    stamp,
)
from music_lidarr import Lidarr

FIELDS = ('title', 'album', 'artist', 'albumartist', 'genre', 'date')
LOCAL = ('cover.jpg', 'folder.jpg', 'cover.png', 'folder.png')
IDENTITY = (
    ('musicbrainz_albumid', 'edition'),
    ('musicbrainz_trackid', 'recording'),
    ('musicbrainz_releasetrackid', 'trackId'),
)


def row(sql, mid):
    m = media48.unpack(sql.execute(media48.SELECT + 'WHERE id=? AND present=1', (int(mid),)).fetchone())
    if not m or m['kind'] != 'music':
        raise Review('Musikdatei nicht mehr vorhanden')
    return m


def access(db, ctx, opts, sql, m, previous_size=None):
    from music_pipeline46 import allowed

    if not (
        opts['enabled']
        and opts['edit']
        and opts['lidarr']
        and allowed(db, 'repair')
        and permitted(db, settings(db))
        and m['source'] == 'music-library'
        and m['mapping'].get('file')
        and m['stamp'][-1] == 1
        and m['metadata'].get('extension') in ('.flac', '.mp3')
    ):
        raise Review('Geprüftes Musikprofil, Freigabe und eindeutige unverknüpfte Bibliotheksdatei erforderlich')
    if sql.execute("SELECT 1 FROM revisions47 WHERE mid=? AND state='pending'", (m['id'],)).fetchone():
        raise Review('Offene Austauschquittung vor weiteren Änderungen prüfen')
    files.require(ctx)
    safety50.library(db, ctx)
    api = Lidarr(db.config, ctx)
    api.check_idle()
    services.current(api, db.config, m, previous_size)
    fs.root(True, True)
    with opened(fs.root(True), files.path_of(m)) as fd:
        if stamp(os.fstat(fd)) != m['stamp']:
            raise Review('Datei geändert')
    return api


def donor(sql, db, ctx, m, mid, *, replacement=False):
    import mutagen

    d = row(sql, mid)
    if not d.get('confirmed') or d['id'] == m['id']:
        raise Review('Unbestätigte Quelle')
    if replacement:
        if (
            d['source'] != 'music-archive'
            or d['metadata']['extension'] != m['metadata']['extension']
            or m['checks'].get('result') != 'defect'
            or not db.config.get('block_defects')
            or any(
                not m['mapping'].get(k) or norm(m['mapping'][k]) != norm(d['metadata'].get(tag))
                for tag, k in IDENTITY
            )
            or not m['mapping'].get('duration')
            or abs(m['mapping']['duration'] - d['metadata'].get('duration_ms', 0)) > db.config['tolerance_ms']
        ):
            raise Review('Kein eindeutiger, vollständiger Ersatz derselben Ausgabe')
    elif (
        d['source'] != 'music-library'
        or d['mapping'].get('release') != m['mapping']['release']
        or not d['mapping'].get('edition')
        or d['mapping'].get('edition') != m['mapping'].get('edition')
    ):
        raise Review('Titelbild gehört nicht zur bestätigten Ausgabe')
    elif not replacement:
        services.current(Lidarr(db.config, ctx), db.config, d)
    rel = files.path_of(d)
    if not files.safe(db.config, d['source'], rel):
        raise Review('Geschützte Quelle')
    files.require(ctx)
    if replacement:
        return d
    with opened(files.root_of(d['source']), rel) as fd, os.fdopen(os.dup(fd), 'rb') as f:
        if stamp(os.fstat(fd)) != d['stamp']:
            raise Review('Quelle hat sich geändert')
        pictures = files.front(mutagen.File(f))
        if len(pictures) != 1 or hashlib.sha256(pictures[0].data).hexdigest() != d['metadata']['cover']['sha256']:
            raise Review('Titelbild nicht eindeutig')
        return pictures[0].data


def cover(sql, db, ctx, opts, m, p):
    from music_evidence22 import preview_image

    choice = p.get('cover', '')
    if not choice:
        return {}, None
    old = m['metadata'].get('cover', {})
    if (
        not db.config['cover']
        or old.get('count', 0) > 1
        or min(old.get('width', 0), old.get('height', 0)) >= opts['min_cover']
    ):
        raise Review('Kein fehlendes oder zu kleines Einzelbild')
    if choice == 'donor':
        data = donor(sql, db, ctx, m, p['donor'])
    elif choice in LOCAL:
        rel = files.path_of(m).parent / choice
        if not files.safe(db.config, 'music-library', rel):
            raise Review('Geschütztes Titelbild')
        with opened(fs.root(True), rel) as fd, os.fdopen(os.dup(fd), 'rb') as f:
            data = f.read(5242881)
    else:
        raise Review('Unbekannte Bildquelle')
    w, h = files.dimensions(data)
    if min(w, h) < opts['min_cover'] or max(w, h) > 6000 or w * h > 16000000 or max(w, h) > 2 * min(w, h):
        raise Review('Bildgröße oder Seitenverhältnis ungeeignet')
    preview_image(data)
    return {'width': w, 'height': h, 'sha256': hashlib.sha256(data).hexdigest()}, data


def plan(sql, db, ctx, opts, p):
    m = row(sql, p['mid'])
    access(db, ctx, opts, sql, m)
    values = p.get('tags', {})
    if not isinstance(values, dict) or not set(values) <= set(FIELDS) or values and not db.config['tags']:
        raise Review('Unzulässige Metadaten')
    for key, v in values.items():
        if (
            not isinstance(v, str)
            or not v.strip()
            or not v.isprintable()
            or len(v) > 300
            or '://' in v
            or (key == 'date' and not re.fullmatch('[12][0-9]{3}', v))
        ):
            raise Review('Metadaten oder Jahr prüfen')
    tags = {k: v.strip() for k, v in values.items() if m['metadata'].get(k) != v.strip()}
    pic, data = cover(sql, db, ctx, opts, m, p)
    replacement = None
    if p.get('replace') is True:
        replacement = donor(sql, db, ctx, m, p['donor'], replacement=True)
        if tags or pic:
            raise Review('Ersatz getrennt bestätigen')
    elif not m.get('confirmed') or not (tags or pic):
        raise Review('Keine bestätigte Änderung')
    before = {k: m['metadata'].get(k) for k in tags}
    plan = {
        'mid': m['id'],
        'path': m['path'],
        'checksum': m['checksum'],
        'before': before,
        'tags': tags,
        'cover': pic,
        'donor': replacement['path'] if replacement else '',
        'newsha': replacement['checksum'] if replacement else '',
    }
    plan['revision'] = digest([db.config, opts, m['mapping'], m['stamp'], p.get('donor'), p.get('cover'), plan])
    return m, plan, data, replacement


def mutate(path, plan, data):
    import mutagen

    item = mutagen.File(path, easy=True)
    for k, v in plan['tags'].items():
        if len(item.get(k, [])) > 1:
            raise Review('Mehrfachwerte getrennt prüfen')
        item[k] = [v]
    if plan['tags']:
        item.save()
    if data:
        raw = mutagen.File(path)
        mime = 'image/png' if data.startswith(b'\x89PNG') else 'image/jpeg'
        if path.suffix == '.flac':
            from mutagen.flac import Picture

            keep = [p for p in raw.pictures if p.type != 3]
            raw.clear_pictures()
            for old in keep:
                raw.add_picture(old)
            pic = Picture()
            pic.type, pic.mime, pic.data = 3, mime, data
            pic.width, pic.height = files.dimensions(data)
            raw.add_picture(pic)
        else:
            from mutagen.id3 import APIC

            if raw.tags is None:
                raw.add_tags()
            others = [p for p in raw.tags.getall('APIC') if p.type != 3]
            desc = 'Cover'
            while any(p.desc == desc for p in others):
                desc += '_'
            raw.tags.setall('APIC', others + [APIC(encoding=3, mime=mime, type=3, desc=desc, data=data)])
        raw.save()


def home(ctx, token):
    if not re.fullmatch('[0-9a-f]{32}', token):
        raise Review('Unbekannte Sicherung')
    return media48.directory(ctx) / token


def publish(sql, db, ctx, opts, m, proposed, evidence, token, receipt, direction):
    access(db, ctx, opts, sql, m, receipt.get('size'))
    rel = files.path_of(m)
    with fs.directory(fs.root(True, True), rel.parent) as fd:
        current = os.stat(rel.name, dir_fd=fd, follow_symlinks=False)
        if not stat.S_ISREG(current.st_mode) or stamp(current) != m['stamp'] or current.st_nlink != 1:
            raise Review('Quelle inzwischen geändert')
        if direction == 'restored':
            receipt['previous'] = receipt.copy()
        receipt.update(direction=direction, before=m['checksum'], after=evidence['checksum'])
        sql.execute(
            'INSERT OR REPLACE INTO revisions47 VALUES(?,?,?,?,?)',
            (token, m['id'], 'pending', int(time.time()), media48.encode(receipt)),
        )
        sql.commit()
        files.require(ctx)
        changed = exchange(fd, rel.name, proposed, m['stamp'], evidence['checksum'])
        with opened(fs.root(True), rel) as readfd, os.fdopen(os.dup(readfd), 'rb') as f:
            if (
                stamp(os.fstat(readfd)) != changed
                or hashlib.file_digest(f, 'sha256').hexdigest() != evidence['checksum']
                or stamp(os.fstat(readfd)) != changed
            ):
                raise Review('Quittung für den Austausch fehlt')
    evidence.update(
        path=m['path'],
        stamp=changed,
        present=True,
        mapping=m['mapping'],
        confirmed=evidence['checks']['result'] == 'valid',
        repair={'action': direction, 'backup': token, 'before': m['checksum'], 'after': evidence['checksum']},
    )
    receipt['installed'] = changed
    sql.execute(
        "DELETE FROM findings47 WHERE scope=? AND json_extract(details,'$.mid')=?",
        ('album/' + str(m['mapping']['albumId']), m['id']),
    )
    files.store(sql, m['source'], str(rel), evidence, opts['min_cover'])
    sql.execute('UPDATE revisions47 SET state=?,data=? WHERE token=?', (direction, media48.encode(receipt), token))
    sql.execute('DELETE FROM services47 WHERE album=?', (m['mapping']['albumId'],))
    return {'ok': True, 'backup': token, 'state': direction}


def apply(sql, db, ctx, opts, p):
    m, preview, data, replace = plan(sql, db, ctx, opts, p)
    if p.get('confirm') is not True or p.get('revision') != preview['revision']:
        raise Review('Aktuelle Vorschau bestätigen')
    token = secrets.token_hex(16)
    root = home(ctx, token)
    root.mkdir(mode=0o700)
    suffix = m['metadata']['extension']
    original = root / ('original' + suffix)
    limit = min(db.config['max_mb'], 8192) * 1048576
    try:
        if (
            copy_checked(fs.root(True), files.path_of(m), original, m['stamp'], limit) != m['checksum']
            or sha256_file(original) != m['checksum']
        ):
            raise Review('Original oder Sicherung geändert')
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            work = Path(tmp) / ('new' + suffix)
            if replace:
                if (
                    copy_checked(
                        files.root_of(replace['source']), files.path_of(replace), work, replace['stamp'], limit
                    )
                    != preview['newsha']
                ):
                    raise Review('Ersatz inzwischen geändert')
            else:
                if shutil.disk_usage(root).free < m['stamp'][2] + 128 * 1048576:
                    raise Review('Arbeitsbereich zu klein')
                shutil.copyfile(original, work)
                mutate(work, preview, data)
            proof = files.analyze(work, 'music', suffix)
            proof['checksum'] = sha256_file(work)
            if (
                proof['checks']['result'] != 'valid'
                or proof['checks']['stream40'] != (replace or m)['checks']['stream40']
                or any(proof['metadata'].get(k) != v for k, v in preview['tags'].items())
                or data
                and proof['metadata']['cover'].get('sha256') != preview['cover']['sha256']
            ):
                raise Review('Ton- oder Metadatenprüfung fehlgeschlagen')
            with original.open('rb') as backup:
                os.fsync(backup.fileno())
            with fs.directory(root, Path()) as fd:
                os.fsync(fd)
            rec = {
                'config': digest(db.config),
                'size': m['stamp'][2],
                'original': m['checksum'],
                'mapping': m['mapping'],
                'path': m['path'],
            }
            return publish(sql, db, ctx, opts, m, work, proof, token, rec, 'replaced' if replace else 'edited')
    finally:
        if not sql.execute('SELECT 1 FROM revisions47 WHERE token=?', (token,)).fetchone():
            original.unlink(missing_ok=True)
            root.rmdir()


def restore(sql, db, ctx, opts, p):
    rec = sql.execute('SELECT mid,state,data FROM revisions47 WHERE token=?', (p['token'],)).fetchone()
    if (
        not rec
        or rec[1] not in ('edited', 'replaced')
        or p.get('confirm') is not True
        or p.get('proof') != digest(list(rec))
    ):
        raise Review('Aktuelle Sicherung auswählen')
    m = row(sql, rec[0])
    info = json.loads(rec[2])
    if (
        info['config'] != digest(db.config)
        or info['mapping'] != m['mapping']
        or m['checksum'] != info['after']
        or m['stamp'] != info['installed']
        or info['path'] != m['path']
    ):
        raise Review('Profil oder Bibliotheksdatei geändert')
    access(db, ctx, opts, sql, m, info.get('size'))
    folder = home(ctx, p['token'])
    if folder.is_symlink() or not folder.is_dir():
        raise Review('Sicherungsverzeichnis geändert')
    ext = m['metadata']['extension']
    original = folder / ('original' + ext)
    if (
        original.is_symlink()
        or not original.is_file()
        or original.stat().st_nlink != 1
        or sha256_file(original) != info['original']
    ):
        raise Review('Sicherung verändert')
    proof = files.analyze(original, 'music', ext)
    proof['checksum'] = info['original']
    return publish(sql, db, ctx, opts, m, original, proof, p['token'], info, 'restored')


def backups(sql, offset=0):
    return [
        {
            'token': token,
            'mid': mid,
            'state': state,
            'at': at,
            'path': json.loads(body)['path'],
            'proof': digest([mid, state, body]),
        }
        for token, mid, state, at, body in sql.execute(
            "SELECT * FROM revisions47 ORDER BY state='pending' DESC,at DESC,token LIMIT 20 OFFSET ?", (offset,)
        )
    ]


def reconcile(sql, db, ctx, opts, p):
    """An interrupted operation can only be observed, never submitted again."""
    token = p['token']
    rec = sql.execute('SELECT mid,state,data FROM revisions47 WHERE token=?', (token,)).fetchone()
    if not rec or rec[1] != 'pending' or p.get('proof') != digest(list(rec)) or p.get('confirm') is not True:
        raise Review('Offenen Beleg auswählen')
    info = json.loads(rec[2])
    if info['config'] != digest(db.config) or not opts['edit']:
        raise Review('Pflegeprofil geändert')
    files.require(ctx)
    safety50.library(db, ctx)
    m = media48.unpack(
        sql.execute(media48.SELECT + 'WHERE id=? AND source=?', (rec[0], 'music-library')).fetchone()
    )
    if not m or m['path'] != info['path'] or m['mapping'] and m['mapping'] != info['mapping']:
        raise Review('Zuordnung geändert')
    rel = files.path_of(m)
    original = home(ctx, token) / ('original' + rel.suffix.lower())
    if (
        original.parent.is_symlink()
        or original.is_symlink()
        or not original.is_file()
        or original.stat().st_nlink != 1
        or sha256_file(original) != info['original']
    ):
        raise Review('Original nicht mehr belegt')
    root = files.root_of('music-library')
    with opened(root, rel) as fd:
        signature = stamp(os.fstat(fd))
    if signature[-1] != 1:
        raise Review('Verknüpfungen geändert')
    ev = files.read(ctx, db.config, 'music-library', str(rel), signature)
    if ev['checksum'] == info['after']:
        state = info['direction']
    elif ev['checksum'] == info['before']:
        info = info.get('previous', info)
        state = info['direction'] if 'after' in info and ev['checksum'] == info['after'] else 'unchanged'
    else:
        raise Review('Datei passt zu keinem der beiden Nachweise')
    info['installed'] = signature
    ev.update(mapping=info['mapping'], repair={'action': 'receipt_checked', 'state': state, 'backup': token})
    files.store(sql, 'music-library', str(rel), ev, opts['min_cover'])
    sql.execute('UPDATE revisions47 SET state=?,data=? WHERE token=?', (state, media48.encode(info), token))
    return {'ok': True, 'state': state}
