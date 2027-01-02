"""Read-only archive matching and optional isolated NVMe copies.

Scan and stage never submit to Lidarr. The separate operator apply action
requires fresh catalogue resolution and a live gate before each import.
No clean mode and no writes to the original archive.
"""

import argparse
import contextlib
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import time
from collections import Counter
from pathlib import Path

import music_batch43 as batch
import music_orphans40 as ba
import music_tags45 as canonical
from music_audio import Review, norm, sha256_file, stamp
from music_match43 import Catalog
from music_orphans40 import check_folder, need, path_root, snapshot, write_line

SCHEMA = 'books-audio-archive44-v1'
MAX_LINE = 16 * 1024**2
HASH = re.compile('[0-9a-f]{64}')


def _paths(args, manifest):
    root = path_root(args.root)
    for path in (manifest, args.catalog, args.guard):
        need(
            path.is_absolute()
            and path.resolve(strict=True) == path
            and path.is_file()
            and not path.is_relative_to(root),
            'Bestände und Prüfdateien getrennt bereitstellen',
        )
    parent = path_root(args.out.parent)
    need(
        not parent.is_relative_to(root) and not parent.samefile(root) and not os.path.lexists(args.out),
        'Neuen privaten Prüfpfad wählen',
    )
    return root


def _lines(path, proof, limit=MAX_LINE):
    """Pin one descriptor for both the proof and iteration."""
    with path.open('rb') as src:
        before = stamp(os.fstat(src.fileno()))
        need(hashlib.file_digest(src, 'sha256').hexdigest() == proof, 'Prüfliste geändert')
        src.seek(0)
        while line := src.readline(limit + 1):
            need(
                len(line) <= limit and stamp(os.fstat(src.fileno())) == before,
                'Prüfliste geändert oder Zeile zu groß',
            )
            row = json.loads(line)
            need(type(row) is dict, 'Ungültige Prüfzeile')
            yield row
        need(stamp(path.lstat()) == before, 'Prüfliste ausgetauscht')


def _source_name(name):
    # Keep the ordinary importer's 18-level path limit intact. The read-only
    # archive inventory allows 96 levels followed by one file component.
    need(
        type(name) is str
        and name.replace('\u00a0', ' ').isprintable()
        and len(os.fsencode(name)) <= 4096
        and name.count('/') <= 96,
        'Ungültiger Archivpfad',
    )
    for part in name.split('/'):
        check_folder(part)
    return Path(name)


def _complete(root, args):
    """Unfinished or copied inventories may be reported, never staged."""
    cache = args.inventory.with_name(args.inventory.name + '.cache.sqlite')
    if not cache.is_file() or cache.is_symlink():
        return False
    with contextlib.closing(sqlite3.connect(cache.as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        metadata = dict(db.execute("SELECT k,v FROM meta WHERE k IN ('scope','complete')"))
    return (
        metadata.get('scope') == ba.digest([str(root), *stamp(root.stat())[:2]])
        and metadata.get('complete') == args.proof
    )


def _inactive(rel, guard):
    return rel.parts[0] in guard['scope'] and not any(norm(p) in guard['active'] for p in rel.parts)


def _eligible(row, device, quiet):
    sig = row.get('stamp')
    tags = row.get('tags')
    return (
        row.get('status') == 'audio'
        and not row.get('error')
        and not row.get('ambiguous')
        and type(sig) is list
        and len(sig) == 6
        and all(type(v) is int for v in sig)
        and sig[0] == device
        and sig[1] > 0
        and 0 < sig[2] <= 2**31
        and sig[2] == row.get('size')
        and sig[-1] == 1
        and sig[3] / 1e9 <= time.time() - quiet
        and type(row.get('ms')) is int
        and 0 < row['ms'] < 86400000
        and type(tags) is dict
        and all(type(tags.get(k)) is str and len(tags[k]) <= 512 for k in ba.TAGS)
        and (row.get('sha256') is None or HASH.fullmatch(str(row['sha256'])))
    )


def _collect(args, index, counts):
    """Use disk-backed grouping so a large archive never has to fit in RAM."""
    index.executescript("""
        CREATE TABLE files(parent TEXT, name TEXT PRIMARY KEY, entry TEXT);
        CREATE INDEX by_parent ON files(parent);
        CREATE TABLE reports(body TEXT);
        CREATE TABLE used_recordings(id TEXT PRIMARY KEY, n INTEGER);
    """)
    for row in _lines(args.inventory, args.proof, 128 * 1024):
        counts['seen'] += 1
        try:
            rel = _source_name(row.get('path'))
        except Review:
            counts['unsafe_path'] += 1
            continue
        if rel.suffix.lower() not in ba.IMPORT_AUDIO:
            counts['other'] += 1
            continue
        if len(rel.parts) == 1 and not args.top_level:
            counts['top_level'] += 1
            continue
        # Group only sibling discs. A folder name is never track evidence.
        parent = rel.parent
        if len(parent.parts) > 1 and re.fullmatch(
            r'(?:CD|Disc|Disk)[ ._-]*[0-9]{1,3}', parent.name, re.IGNORECASE
        ):
            parent = parent.parent
        try:
            index.execute(
                'INSERT INTO files VALUES (?,?,?)',
                (str(parent), str(rel), json.dumps(row, ensure_ascii=False)),
            )
        except sqlite3.IntegrityError:
            raise Review('Doppelter Archivpfad') from None
    index.commit()


def _project(item, size, index, albums, guard):
    """Model the proposed copy in memory. All regular album checks still apply."""
    tags = item['tags']
    if (
        item['action'] not in ('unmatched', 'size_hint')
        or size > canonical.mp3.MAX_BYTES
        or not (' feat. ' in tags['artist'] or "'" in tags['artist'] or tags['album'].endswith(')'))
    ):
        return
    target = canonical.resolve(albums.db, tags, item['ms'], guard, present=albums.present)
    if not target:
        return
    title = target['release_title']
    edits = canonical.plan(tags, item['ms'], target, title)
    projected = canonical.project(tags, edits)
    resolved = ba.match(index, projected, item['ms'], size, guard)
    if resolved['action'] == 'candidate' and dict(resolved['target'], release_title=title) == target:
        item.update(
            original_action=item['action'],
            original_tags45=tags,
            tags=projected,
            canonical_release45=title,
            **resolved,
        )


def _group(parent, index, albums, guard, root_dev):
    files, entries = [], {}
    for name, encoded in index.execute(
        'SELECT name,entry FROM files WHERE parent=? ORDER BY name', (parent,)
    ):
        row = json.loads(encoded)
        rel = _source_name(name)
        if not _inactive(rel, guard):
            item = {'action': 'active_folder'}
        elif not _eligible(row, root_dev, ba.LIMITS['quiet']):
            item = {'action': 'unsafe'}
        else:
            tags = {k: row['tags'][k] for k in ba.TAGS}
            item = dict(
                tags=tags,
                ms=row['ms'],
                sha256=row.get('sha256'),
                **ba.match(index, tags, row['ms'], row['size'], guard),
            )
            if rel.suffix.lower() == '.mp3':
                _project(item, row['size'], index, albums, guard)
            entries[name] = row['stamp']
        files.append(dict(path=name, **item))
    # For files directly at the root, each exact filename needs its own
    # positive scope entry. Paths were checked individually above.
    local = {'albums': guard['albums']}
    joined = albums.improve({'folder': parent, 'status': 'scanned', 'files': files}, local)
    for item in joined['files']:
        if item['action'] != 'candidate':
            continue
        target = item['target']
        # A partial group must carry all three matching IDs in the source.
        if (
            target['recording'].lower() in albums.present
            or not target.get('match43')
            and not all(item['tags'].get(k) for k in ba.TAGS[-3:])
        ):
            item.pop('target')
            item['action'] = 'held'
            continue
        index.execute(
            'INSERT INTO used_recordings VALUES (?,1) ON CONFLICT(id) DO UPDATE SET n=n+1',
            (target['recording'].lower(),),
        )
    return {
        'parent': parent,
        'entries': entries,
        'files': joined['files'],
        'groups': joined.get('album_groups43', []),
    }


def _header(root, args):
    return {
        'schema': SCHEMA,
        'root': str(root),
        'identity': stamp(root.stat())[:2],
        'catalog': ba.manifest_hash(args.catalog),
        'library': args.library_prefix,
    }


def scan(args):
    """Read the inventory, never re-open any archive audio here."""
    root = _paths(args, args.inventory)
    guard = snapshot(args.guard, 600)
    header = _header(root, args)
    counts = Counter()
    with (
        tempfile.TemporaryDirectory(dir=args.out.parent) as tmp,
        contextlib.closing(sqlite3.connect(Path(tmp) / 'index.sqlite')) as index,
        Catalog(args.catalog) as albums,
    ):
        need(albums.ready, 'Vollständiger Lidarr-Katalog erforderlich')
        ba.build(index, args.catalog, args.library_prefix)
        _collect(args, index, counts)
        refresh = 0
        for parent, n, size in index.execute(
            'SELECT parent,count(*),sum(length(entry)) FROM files GROUP BY parent'
        ):
            if n > 500 or size > 4 * 1024**2:
                counts['oversize'] += n
                continue
            if time.monotonic() >= refresh:
                guard = snapshot(args.guard, 600)
                refresh = time.monotonic() + 30
            group = _group(parent, index, albums, guard, header['identity'][0])
            data = json.dumps(group, separators=(',', ':'), sort_keys=True)
            need(len(data) + 1 <= MAX_LINE, 'Archivgruppe zu groß')
            index.execute('INSERT INTO reports VALUES (?)', (data,))
        need(_header(root, args) == header, 'Archiv oder Katalog ausgetauscht')
        snapshot(args.guard, 600)
        complete = _complete(root, args)
        # A terminated process must never leave a partial report under the
        # requested name, even if its first line says the input was complete.
        publication = Path(tmp) / 'report'
        with publication.open('x') as out:
            os.fchmod(out.fileno(), 0o600)
            write_line(out, dict(header, inventory=args.proof, complete=complete))
            for (data,) in index.execute('SELECT body FROM reports'):
                group = json.loads(data)
                for item in group['files']:
                    if item['action'] == 'candidate':
                        key = item['target']['recording'].lower()
                        if (
                            index.execute('SELECT n FROM used_recordings WHERE id=?', (key,)).fetchone()[0]
                            != 1
                        ):
                            item.pop('target')
                            item['action'] = 'recording_collision'
                    counts[item['action']] += 1
                write_line(out, group)
            os.fsync(out.fileno())
        os.link(publication, args.out)
    return {
        'observed_only': True,
        'complete': complete,
        'counts': dict(counts),
        'proof': ba.manifest_hash(args.out),
    }


def _destination(root, dest, cfg):
    import music22

    parent = path_root(dest.parent)
    check_folder(dest.name)
    need(
        not os.path.lexists(dest) and not parent.samefile(root) and not parent.stat().st_mode & 0o022,
        'Neues Ziel in einem geschützten Arbeitsordner erforderlich',
    )
    for path in (
        root,
        music22.STAGE,
        music22.DOWNLOADS,
        music22.LIBRARY,
        *(Path(cfg[k]) for k in ('stage', 'library', 'inbox')),
    ):
        need(
            not dest.is_relative_to(path) and not path.is_relative_to(dest),
            'Archivkopien außerhalb von Downloads, Medien und Importablage erstellen',
        )


def _policy(group, items, guard, cfg, options, db):
    from imports23 import filter_reason
    from imports24 import guard as protected

    target = items[0]['target']
    row = db.execute(
        """SELECT a.Monitored,a.Tags,b.Monitored,r.Status,r.Id,r.TrackCount
        FROM Artists a JOIN Albums b ON a.ArtistMetadataId=b.ArtistMetadataId
        JOIN AlbumReleases r ON b.Id=r.AlbumId
        WHERE a.Id=? AND b.Id=? AND r.Monitored=1""",
        (target['artistId'], target['albumId']),
    ).fetchall()
    if len(row) != 1:
        return 'edition'
    artist_on, tags, album_on, status, release, count = row[0]
    try:
        tags = json.loads(tags or '[]')
    except (TypeError, ValueError):
        return 'protected'
    if (
        artist_on != 1
        or album_on != 1
        or norm(status) != 'official'
        or release != target['release']
        or type(tags) is not list
        or any(type(tag) is not int for tag in tags)
        or set(tags).intersection(cfg['protected_tags'])
    ):
        return 'protected'
    album = {'title': target['album'], 'albumType': target['kind']}
    names = [item['path'] for item in items]
    original = []
    for item in items:
        if 'original_tags45' not in item:
            continue
        if not (cfg.get('tags') and options['repairs'] and options['variations']):
            return 'corrections_off'
        source = item['original_tags45']
        record = canonical.resolve(db, source, item['ms'], guard)
        t = item['target']
        if (
            not record
            or any(record[k] != t.get(k) for k in ('artistId', 'albumId', 'release', 'track'))
            or item['canonical_release45'] != record['release_title']
            or item['tags']
            != canonical.project(source, canonical.plan(source, item['ms'], record, record['release_title']))
        ):
            return 'conflict'
        original.extend((source['artist'], source['albumartist'], source['album']))
    if (
        not all(_inactive(_source_name(name), guard) for name in names)
        or any(protected(cfg, prefix + '/' + name) for name in names for prefix in ('', cfg['inbox']))
        or any(norm(term) in norm(value) for term in cfg['exclude'] for value in original)
        or filter_reason(
            cfg, {'tags': tags}, album, [*names, *original, *(x['target']['title'] for x in items)], count
        )
    ):
        return 'protected'
    doc = {
        'folder': _source_name(names[0]).parts[0],
        'entries': group['entries'],
        'album_groups43': group['groups'],
    }
    return batch.reason(doc, items, cfg, options, guard, db)


@contextlib.contextmanager
def _source(root, rel, sig):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with contextlib.ExitStack() as stack:
        fd = os.open(root, flags | os.O_DIRECTORY)
        stack.callback(os.close, fd)
        device = os.fstat(fd).st_dev
        for component in rel.parts[:-1]:
            fd = os.open(component, flags | os.O_DIRECTORY, dir_fd=fd)
            stack.callback(os.close, fd)
            need(os.fstat(fd).st_dev == device, 'Anderer Datenträger im Archiv')
        file = os.open(rel.name, flags, dir_fd=fd)
        stack.callback(os.close, file)
        st = os.fstat(file)
        need(
            stat.S_ISREG(st.st_mode)
            and stamp(st) == sig
            and sig[-1] == 1
            and sig[0] == device
            and os.fstatvfs(file).f_flag & os.ST_RDONLY,
            'Archivquelle geändert, verknüpft oder beschreibbar',
        )
        yield file
        need(stamp(os.fstat(file)) == sig, 'Archivquelle bei Prüfung geändert')


class _UnconfirmedCopy(Review):
    """Keep the original and continue only with an unrelated album."""


def _canonical_copy(root, rel, item, sig, dest, tolerance):
    """Read from a pinned, read-only descriptor and exclusively create a new copy."""
    need(rel.suffix.lower() == '.mp3' and sig[2] <= canonical.mp3.MAX_BYTES, 'Unzulässige MP3-Quelle')
    with _source(root, rel, sig) as fd, os.fdopen(os.dup(fd), 'rb') as src:
        data = src.read(sig[2] + 1)
        need(
            len(data) == sig[2]
            and (not item.get('sha256') or hashlib.sha256(data).hexdigest() == item['sha256']),
            'MP3-Quelle nicht bestätigt',
        )
    target = dict(item['target'])
    target.pop('match43', None)
    try:
        prepared, changes = canonical.prepare_bytes(
            data, item['original_tags45'], item['ms'], target, item['canonical_release45']
        )
        need(changes.get('canonical45'), 'Tag-Korrektur nicht bestätigt')
    except Review as exc:
        raise _UnconfirmedCopy('Quelle nicht für die Tag-Korrektur geeignet') from exc
    with dest.open('xb') as copy:
        os.fchmod(copy.fileno(), 0o600)
        copy.write(prepared)
        copy.flush()
        os.fsync(copy.fileno())
        before = stamp(os.fstat(copy.fileno()))
    del data, prepared
    try:
        info = canonical.verify_prepared(dest, changes)
        ms = round(1000 * info['samples'] / info['rate'])
        need(
            all(info['tags'].get(k) == item['tags'][k] for k in ba.TAGS)
            and ba.compatible(info['tags'], ms, item['target'], tolerance),
            'Tag-Korrektur nicht bestätigt',
        )
    except Review as exc:
        raise _UnconfirmedCopy('Arbeitskopie nicht bestätigt') from exc
    need(stamp(dest.lstat()) == before and before[:2] != sig[:2], 'Arbeitskopie geändert')
    with _source(root, rel, sig):
        pass
    return changes


def _copy(root, item, sig, dest, quiet, tolerance=2000):
    rel = _source_name(item['path'])
    need(
        rel.suffix.lower() in ba.IMPORT_AUDIO
        and 0 < sig[2] <= 2**31
        and sig[3] / 1e9 <= time.time() - quiet
        and shutil.disk_usage(dest.parent).free >= sig[2] + 128 * 1024**2,
        'Datei noch aktiv, nicht unterstützt oder zu wenig freier Speicher',
    )
    if 'original_tags45' in item:
        return _canonical_copy(root, rel, item, sig, dest, min(2000, tolerance))
    sha = hashlib.sha256()
    size = 0
    with _source(root, rel, sig) as fd, dest.open('xb') as copy:
        os.fchmod(copy.fileno(), 0o600)
        while chunk := os.read(fd, 512 * 1024):
            size += len(chunk)
            need(size <= sig[2], 'Archivdatei wächst')
            sha.update(chunk)
            copy.write(chunk)
        copy.flush()
        os.fsync(copy.fileno())
        need(size == sig[2], 'Archivdatei verkürzt')
    with _source(root, rel, sig):
        pass
    checksum = sha.hexdigest()
    need(
        (not item.get('sha256') or checksum == item['sha256'])
        and checksum == sha256_file(dest)
        and stamp(dest.stat())[:2] != sig[:2],
        'Arbeitskopie nicht bestätigt',
    )
    tags, ms = ba.metadata(dest.parent, dest.name, stamp(dest.stat()))
    need(tags == item['tags'] and ms == item['ms'], 'Metadaten passen nicht zur Inventur')
    return checksum


def stage(args, cfg, options, window):
    """Publish only complete packages. A failed copy stays isolated and unpublished."""
    root = _paths(args, args.manifest)
    need(
        args.confirm
        and os.statvfs(root).f_flag & os.ST_RDONLY
        and cfg['enabled']
        and cfg['gate_confirmed']
        and cfg.get('secret')
        and cfg['library'] == args.library_prefix,
        'Schreibgeschützte Quelle und aktive Musikfreigabe erforderlich',
    )
    _destination(root, args.destination, cfg)
    batch.validate(options)

    def approved(items):
        window()
        guard = snapshot(args.guard, manual_proof=args.proof)
        need(
            all(
                _inactive(_source_name(x['path']), guard) and x['target']['albumId'] not in guard['albums']
                for x in items
            ),
            'Archivpfad oder Album inzwischen belegt',
        )
        return guard

    approved([])
    counts = Counter()
    with (
        contextlib.closing(_lines(args.manifest, args.proof)) as records,
        contextlib.closing(sqlite3.connect(args.catalog.as_uri() + '?mode=ro&immutable=1', uri=True)) as db,
        contextlib.ExitStack() as stack,
    ):
        db.execute('PRAGMA trusted_schema=OFF')
        header = next(records, {})
        need(
            header == dict(_header(root, args), inventory=header.get('inventory'), complete=True)
            and header.get('complete') is True
            and HASH.fullmatch(str(header.get('inventory'))),
            'Archivbericht passt nicht zum Bestand',
        )
        approved([])
        out = stack.enter_context(args.out.open('x'))
        os.fchmod(out.fileno(), 0o600)
        args.destination.mkdir(mode=0o700)
        for group in records:
            for aid, items in batch.groups(group).items():
                if args.album and aid != args.album or args.limit and counts['packages'] >= args.limit:
                    continue
                need(type(aid) is int and aid > 0, 'Unbekannte Album-ID')
                reason = _policy(group, items, approved(items), cfg, options, db)
                if reason:
                    counts['held'] += 1
                    write_line(out, {'album': aid, 'status': 'held', 'reason': reason})
                    continue
                package = 'BA44-' + str(aid) + '-' + ba.digest([args.proof, group['parent']])[:16]
                private = args.destination / ('.partial-' + package)
                private.mkdir(mode=0o700)
                copied = []
                for item in items:
                    approved([item])
                    name = item['path']
                    local = _source_name(name).relative_to(group['parent'])
                    need(1 <= len(local.parts) <= 2, 'Albumstruktur nicht bestätigt')
                    file = private / local
                    file.parent.mkdir(mode=0o700, exist_ok=True)
                    try:
                        value = _copy(
                            root,
                            item,
                            group['entries'][name],
                            file,
                            max(120, cfg['quiet']),
                            cfg['tolerance_ms'],
                        )
                    except _UnconfirmedCopy:
                        counts['held'] += 1
                        write_line(out, {'album': aid, 'status': 'held', 'reason': 'unconfirmed_copy'})
                        break
                    if 'original_tags45' in item:
                        copied.append(
                            {
                                'source': name,
                                'name': str(local),
                                'sha256': value['canonical45']['sha256'],
                                'changes': value,
                            }
                        )
                    else:
                        copied.append({'source': name, 'name': str(local), 'sha256': value})
                if len(copied) != len(items):
                    continue
                approved(items)
                final = args.destination / package
                need(not os.path.lexists(final), 'Paketname bereits belegt')
                private.rename(final)
                write_line(out, {'album': aid, 'package': package, 'status': 'staged', 'files': copied})
                os.fsync(out.fileno())
                counts['packages'] += 1
                counts['tracks'] += len(copied)
    return {'counts': dict(counts), 'imported': 0, 'proof': ba.manifest_hash(args.out)}


def main():
    parser = argparse.ArgumentParser(
        description='Archiv-Metadaten prüfen, geprüfte Kopien separat vorbereiten'
    )
    actions = parser.add_subparsers(dest='action', required=True)
    recognize = actions.add_parser('recognize', help='Archivdateien über Tonprobe und freigegebene KI neu zuordnen')
    for key in ('root','inventory','guard','out'):
        recognize.add_argument('--' + key, type=Path, required=True)
    recognize.add_argument('--proof', required=True)
    for flag in ('names','refresh','openai-only','manual-window'):
        recognize.add_argument('--' + flag, action='store_true')
    resolve = actions.add_parser('resolve', help='KI-Vorschläge im aktuellen Lidarr-Katalog nachprüfen')
    for key in ('inventory','hints','catalog','guard','out'):
        resolve.add_argument('--' + key, type=Path, required=True)
    resolve.add_argument('--proof', required=True)
    resolve.add_argument('--hint-proof', required=True)
    apply_cmd = actions.add_parser('apply', help='Archivimporte prüfen, mit --confirm als Kopie übernehmen')
    for key in ('inventory', 'hints', 'catalog', 'guard', 'out'):
        apply_cmd.add_argument('--' + key, type=Path, required=True)
    for key in ('proof', 'hint-proof'):
        apply_cmd.add_argument('--' + key, required=True)
    for flag in ('confirm', 'manual-window', 'accept-lower'):
        apply_cmd.add_argument('--' + flag, action='store_true')
    apply_cmd.add_argument('--limit', type=int)
    apply_cmd.add_argument('--track', type=int, action='append', help='Nur diese Lidarr-Titel-ID, mehrfach möglich')
    apply_cmd.add_argument('--resume-proof', help='Wiederaufnahme eines fehlenden Titels mit Nachweis aus der Vorschau, --track und --confirm')
    for action in ('scan', 'stage'):
        cmd = actions.add_parser(action)
        for key in ('root', 'guard', 'out', 'catalog', 'inventory' if action == 'scan' else 'manifest'):
            cmd.add_argument('--' + key, type=Path, required=True)
        cmd.add_argument('--proof', required=True)
        cmd.add_argument('--library-prefix', default='/data/music')
        if action == 'scan':
            cmd.add_argument(
                '--top-level', action='store_true', help='Wurzeldateien einzeln im Umfang freigeben'
            )
        else:
            cmd.add_argument('--destination', type=Path, required=True)
            cmd.add_argument('--confirm', action='store_true')
            cmd.add_argument('--album', type=int)
            cmd.add_argument('--limit', type=int, help='Anzahl der Pakete')
    args = parser.parse_args()
    os.umask(0o077)
    if args.action == 'apply':
        import music_import52
        from operations22 import Operations
        from runtime22 import context
        print(json.dumps(music_import52.apply(args, context(Operations()))))
        return
    if args.action in ('recognize','resolve'):
        import music_archive52
        from operations22 import Operations
        from runtime22 import context
        ctx = context(Operations())
        action = music_archive52.scan if args.action == 'recognize' else music_archive52.compare
        print(json.dumps(action(args, ctx)))
        return
    if args.action == 'scan':
        print(json.dumps(scan(args)))
        return
    if not args.confirm or any(v is not None and v < 1 for v in (args.limit, args.album)):
        parser.error('Staging erfordert --confirm und positive Grenzen')
    import music22
    from music_orphan_apply40 import operator_context
    from operations22 import Operations
    from runtime22 import context

    args.manual_window = True
    ctx = operator_context(args, context(Operations()))
    with ctx['import_lock']() as acquired, music22.database(ctx) as db:
        need(acquired and not db.pending() and not db.get('imports25.run'), 'Importprozess belegt')
        print(json.dumps(stage(args, db.config, batch.policy(db), lambda: music22.require_window(ctx))))


if __name__ == '__main__':
    main()
