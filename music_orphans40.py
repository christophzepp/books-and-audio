"""Books & Audio · bounded, read-only catalogue join for detached music downloads.

One private JSON line per folder. A match never authorises deletion. Imports and
duplicate retirement use a fresh queue guard and live track evidence separately.
"""
import argparse
from collections import Counter
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import time

from music_audio import IMPORT_AUDIO, Review, digest, inventory, norm, opened, relative, stamp

LIMITS = dict(quiet=120, max_tracks=500, max_mb=32768)
TAGS = ('artist', 'albumartist', 'album', 'title', 'discnumber', 'tracknumber',
        'musicbrainz_albumid', 'musicbrainz_trackid', 'musicbrainz_releasetrackid')


def need(ok, reason):
    if not ok:
        raise Review(reason)


def path_root(directory):
    p = Path(directory)
    need(p.is_absolute() and p != Path('/') and p.resolve(strict=True) == p
         and p.is_dir(), 'Stammordner fehlt oder ist verlinkt')
    return p


def check_folder(name):
    need(type(name) is str and name and name not in ('.','..') and '/' not in name
         and '\\' not in name and not any(ord(c)<32 or ord(c)==127 for c in name), 'Ungültiger Paketname')
    return name


def snapshot(path, max_age=120, *, manual_proof=None, cleanup_proof=None):
    p = Path(path)
    with p.open('rb') as f:
        st = os.fstat(f.fileno())
        need(not p.is_symlink() and stat.S_ISREG(st.st_mode) and st.st_size <= 16 * 1024**2,
             'Unzulässiger Warteschlangennachweis')
        doc = json.load(f)
    need(doc.get('complete') is True and type(doc.get('checked')) in (int, float)
         and 0 <= time.time() - doc['checked'] <= max_age, 'Warteschlangennachweis abgelaufen')
    if cleanup_proof is not None:
        need(p.is_absolute() and p.resolve(strict=True)==p and not st.st_mode & 0o022
             and os.statvfs(p).f_flag & os.ST_RDONLY and doc.get('cleanup') is True
             and doc.get('manifest_sha256')==cleanup_proof,
             'Warteschlangennachweis für Bereinigung fehlt')
    if manual_proof is not None:
        now = time.time()
        need(p.is_absolute() and p.resolve(strict=True)==p and not st.st_mode & 0o022
             and os.statvfs(p).f_flag & os.ST_RDONLY and doc.get('safe') is True
             and doc.get('manifest_sha256') == manual_proof
             and type(doc.get('manual_window_until')) in (int,float)
             and now < doc['manual_window_until'] <= doc['checked'] + 120,
             'Manueller Warteschlangennachweis ungültig oder abgelaufen')
    for key in ('scope', 'folders', 'albums'):
        need(type(doc.get(key)) is list, 'Warteschlangennachweis unvollständig')
    folders = {norm(check_folder(v)) for v in doc['folders']}
    scope = {check_folder(v) for v in doc['scope']}
    need(len(scope) == len(doc['scope'])
         and all(type(v) is int and v > 0 for v in doc['albums']),
         'Warteschlangennachweis nicht eindeutig')
    return dict(scope=scope, active=folders, albums=set(doc['albums']), cleanup=doc.get('cleanup') is True)


def position(number):
    match = re.fullmatch(r'0*([1-9]\d*)(?:/\d+)?', str(number or ''))
    return match[1] if match else ''


def metadata(root, rel, expected):
    import mutagen
    with opened(root, rel) as fd:
        need(stamp(os.fstat(fd)) == expected and expected[-1] == 1, 'Geänderte oder verknüpfte Quelle')
        with os.fdopen(os.dup(fd), 'rb') as src:
            if Path(rel).suffix.lower() == '.wav':
                from imports25_audio import wave_metadata

                wave = wave_metadata(src)
                need(stamp(os.fstat(fd)) == expected, 'WAV während der Prüfung geändert')
                return wave['tags'], wave['ms']
            audio = mutagen.File(src, easy=True)
            need(audio is not None and audio.info and 0 < audio.info.length < 86400, 'Audio nicht lesbar')
            tags = {}
            for key in TAGS:
                values = audio.get(key, [])
                need(len(values) <= 1 and all(len(str(v)) <= 512 for v in values),
                     'Mehrdeutige Metadaten')
                tags[key] = str(values[0]).strip() if values else ''
            ms = round(audio.info.length * 1000)
        need(stamp(os.fstat(fd)) == expected, 'Audio während der Prüfung geändert')
        return tags, ms


def compatible(tags, duration, row, tolerance):
    if row.get('match43'):
        from music_match43 import compatible43
        return compatible43(tags, duration, row, tolerance)
    if not row['ms'] or abs(int(row['ms']) - duration) > tolerance:
        return False
    if not all(row.get(k) for k in ('recording', 'mbtrack', 'mbrelease')):
        return False
    if not all(tags.get(k) and norm(tags[k]) == norm(row[k]) for k in ('artist', 'album', 'title')):
        return False
    if tags.get('albumartist') and norm(tags['albumartist']) != norm(row['artist']):
        return False
    for tag, key in [('musicbrainz_albumid', 'mbrelease'), ('musicbrainz_trackid', 'recording'),
                     ('musicbrainz_releasetrackid', 'mbtrack')]:
        if tags.get(tag) and norm(tags[tag]) != norm(row[key]):
            return False
    if tags.get('discnumber'):
        if not position(tags['discnumber']) or position(tags['discnumber']) != position(row['disc']):
            return False
    if tags.get('tracknumber'):
        return bool(position(tags['tracknumber']) and position(tags['tracknumber']) == position(row['number']))
    return bool(tags.get('musicbrainz_releasetrackid'))


def match(index, tags, ms, source_size, guard):
    records = index.execute('SELECT entry FROM targets WHERE name=? LIMIT 51',
                            (digest([norm(tags[k]) for k in ('artist', 'album', 'title')]),))
    candidates = [json.loads(e) for e, in records]
    options = [item for item in candidates if compatible(tags, ms, item, 2000)]
    occupied = [item for item in candidates if item['file'] and item.get('path')]
    if len(candidates) <= 50 and len(options) == 1:
        target = options[0]
        if target['albumId'] in guard['albums']:
            return dict(action='active_album')
        if not target['file'] and not target.get('path'):
            if index.execute('SELECT 1 FROM targets WHERE recording=? AND present=1 LIMIT 1',
                             (target['recording'],)).fetchone():
                return dict(action='existing_recording')
            return dict(action='candidate', target=target)
        if target in occupied:
            return dict(action='occupied', target=target)
    # A size match only suggests where to compare all bytes, never a track identity.
    by_size = index.execute('SELECT entry FROM targets WHERE bytes=? AND present=1 LIMIT 3',
                            (source_size,)).fetchall()
    if len(by_size) == 1:
        target = json.loads(by_size[0][0])
        if target['albumId'] not in guard['albums']:
            return dict(action='size_hint', target=target)
    return dict(action='ambiguous' if len(options) > 1 else 'unmatched')


def write_line(f, row):
    f.write(json.dumps(row, separators=(',', ':'), sort_keys=True) + '\n')
    f.flush()


def scan_folder(root, folder, index, guard, *, expanded=False):
    result = dict(folder=folder)
    if norm(folder) in guard['active']:
        return dict(**result, status='active_folder')
    with opened(root, folder, directory=True) as fd:
        ds = stamp(os.fstat(fd))
    try:
        entries = inventory(root, folder, LIMITS, allow_empty=True)
    except Review:
        if not expanded:
            raise
        from music_batch43 import collection_inventory
        entries = collection_inventory(root, folder)
        result['collection43'] = True
    records = []
    for name, signature in sorted(entries.items()):
        if Path(name).suffix.lower() not in IMPORT_AUDIO:
            continue
        try:
            tags, ms = metadata(root, Path(folder) / name, signature)
            item = match(index, tags, ms, signature[2], guard)
            if expanded and Path(name).suffix.lower()=='.mp3' and item['action']=='candidate':
                from music_tags45 import original_release
                title = original_release(root, Path(folder) / name, signature, tags)
                if title:
                    item['canonical_release45'] = title
            records.append(dict(path=name, tags=tags, ms=ms, **item))
        except Exception as exc:
            if expanded and Path(name).suffix.lower()=='.flac':
                from music_batch43 import recovered
                try:
                    record = recovered(root, Path(folder)/name, signature, index, guard)
                except Exception:
                    pass
                else:
                    records.append(dict(path=name, **record))
                    continue
            records.append(dict(path=name, action='unreadable', error=type(exc).__name__))
    with opened(root, folder, directory=True) as fd:
        need(stamp(os.fstat(fd)) == ds, 'Ordner während Prüfung geändert')
    return dict(**result, status='scanned', directory=ds, entries=entries, files=records)


def scan(args):
    root = path_root(args.root)
    guard = snapshot(args.guard, 600)
    stats = Counter()
    with tempfile.TemporaryDirectory(dir=args.out.parent) as temp:
        with contextlib.closing(sqlite3.connect(str(Path(temp) / 'scope.sqlite'))) as index:
            total = build(index, args.catalog, args.library_prefix)
            enhanced = getattr(args, 'expanded', False)
            if enhanced:
                from music_match43 import Catalog
            with (Catalog(args.catalog) if enhanced else contextlib.nullcontext()) as albums, args.out.open('x') as out:
                scope = sorted(guard['scope'])
                refresh = 0
                for folder in scope:
                    if time.monotonic() >= refresh:
                        guard = snapshot(args.guard, 600)
                        refresh = time.monotonic() + 30
                    try:
                        need(folder in guard['scope'], 'Ordner nicht mehr freigegeben')
                        result = scan_folder(root, folder, index, guard, expanded=enhanced)
                        if enhanced and result['status']=='scanned':
                            result = albums.improve(result, guard)
                            result['expanded43'] = True
                    except (Review, OSError) as exc:
                        result = dict(folder=folder, status='held', error=type(exc).__name__)
                    write_line(out, result)
                    stats[result['status']] += 1
                    stats.update(i['action'] for i in result.get('files', []))
                os.fsync(out.fileno())
    return dict(total=len(scope), indexed=total, counts=dict(stats), proof=manifest_hash(args.out))


def manifest_hash(path):
    with path.open('rb') as src:
        return hashlib.file_digest(src, 'sha256').hexdigest()


CATALOG = """
SELECT t.Id AS track, t.ForeignTrackId AS mbtrack, t.ForeignRecordingId AS recording,
       t.Title AS title, t.MediumNumber AS disc, t.TrackNumber AS number, t.Duration AS ms,
       t.TrackFileId AS file, f.Path AS path, f.Size AS bytes,
       r.Id AS release, r.ForeignReleaseId AS mbrelease, r.Status AS status,
       b.Id AS albumId, b.Title AS album, b.AlbumType AS kind,
       a.Id AS artistId, m.Name AS artist
FROM Tracks t
JOIN AlbumReleases r ON r.Id=t.AlbumReleaseId AND r.Monitored=1
JOIN Albums b ON b.Id=r.AlbumId
JOIN Artists a ON a.ArtistMetadataId=b.ArtistMetadataId
JOIN ArtistMetadata m ON m.Id=a.ArtistMetadataId
LEFT JOIN TrackFiles f ON f.Id=t.TrackFileId AND f.AlbumId=b.Id
"""


def build(index, catalog, library_prefix):
    need(catalog.is_file() and not catalog.is_symlink(), 'Lidarr-Kopie fehlt')
    index.executescript('''PRAGMA cache_size=-4096;
        CREATE TABLE targets(name TEXT,recording TEXT,present INTEGER,bytes INTEGER,entry TEXT);''')
    count = 0
    with contextlib.closing(sqlite3.connect(catalog.resolve().as_uri()+'?mode=ro&immutable=1',
                                           uri=True)) as con:
        con.execute('PRAGMA trusted_schema=OFF')
        con.row_factory = sqlite3.Row
        for row in con.execute(CATALOG):
            record = dict(row)
            if record['path']:
                try:
                    relative(record['path'], library_prefix)
                except Review:
                    record['path'] = None
            name = digest([norm(row[k]) for k in ('artist', 'album', 'title')])
            index.execute('INSERT INTO targets VALUES (?,?,?,?,?)',
                          (name, row['recording'], bool(row['file']), row['bytes'],
                           json.dumps(record, separators=(',', ':'))))
            count += 1
    need(count, 'Kein vorhandener Lidarr-Katalog')
    index.executescript('''CREATE INDEX names ON targets(name);
        CREATE INDEX recordings ON targets(recording,present);
        CREATE INDEX sizes ON targets(bytes,present);''')
    return count



def header(root, rel, expected):
    """Classify bounded header evidence only. A detected signature is not a decoded song."""
    with opened(root, rel) as fd:
        need(stamp(os.fstat(fd)) == expected and expected[-1] == 1, 'Datei geändert')
        offset = 0
        for depth in range(4):
            chunk = os.pread(fd, 16384, offset)
            if not chunk.startswith(b'ID3'):
                break
            if len(chunk) < 10 or any(i & 128 for i in chunk[6:10]):
                return 'invalid_id3_header'
            size = 0
            for field in chunk[6:10]:
                size = (size << 7) + field
            offset += size + 10 + (10 if chunk[3]==4 and chunk[5]&16 else 0)
            if offset >= expected[2]:
                return 'id3_without_payload'
        need(stamp(os.fstat(fd)) == expected, 'Datei während Diagnose verändert')
        if not chunk:
            return 'empty'
        prefix = 'after_id3_' if offset else ''
        for signature, label in ((b'RIFF','riff'), (b'fLaC','flac'), (b'OggS','ogg'),
                                 (b'MAC ','ape'), (b'PK\x03\x04','zip'), (b'Rar!','rar'),
                                 (b'\x1aE\xdf\xa3','matroska'), (b'<!DOCTYPE','html'),
                                 (b'<html','html'), (b'<?xml','xml'), (b'ID3','stacked_id3')):
            if chunk.startswith(signature):
                return prefix + label
        if chunk[4:8] == b'ftyp':
            return prefix+'mp4'
        if not chunk.strip(b'\0'):
            return prefix+'zero_prefix'
        if re.search(rb'\xff[\xfb\xfa\xf3\xf2\xe3\xe2][\x10-\xef]', chunk):
            return prefix+'possible_mpeg_sync'
        return prefix+'unknown'


def bounded_tree(root, folder):
    """Separate report path. Never expose a large tree to the normal job parser."""
    pending = [Path(folder)]
    entries = {}
    total = 0
    base = None
    while pending:
        path = pending.pop()
        need(len(path.parts) <= 7, 'depth_limit')
        with opened(root, path, directory=True) as fd:
            start = stamp(os.fstat(fd))
            if base is None:
                base = start[0]
            with os.scandir(fd) as children:
                for ent in children:
                    total += 1
                    need(total <= 8192, 'report_limit')
                    name = path / check_folder(ent.name)
                    st = ent.stat(follow_symlinks=False)
                    need(st.st_dev == base, 'nested_mount')
                    if stat.S_ISDIR(st.st_mode):
                        pending.append(name)
                    else:
                        need(stat.S_ISREG(st.st_mode) and st.st_nlink == 1, 'link_or_special')
                        need(st.st_mtime <= time.time()-LIMITS['quiet'], 'active')
                        need(not ent.name.lower().endswith(('.part','.partial','.crdownload','.!qb',
                                                          '.tmp','.rar','.zip')), 'unfinished')
                        if name.suffix.lower() in IMPORT_AUDIO:
                            need(st.st_size <= 2**31, 'size_limit')
                            entries[str(name.relative_to(folder))] = stamp(st)
            need(start == stamp(os.fstat(fd)), 'changed')
    return entries


def diagnose(args):
    root = path_root(args.root)
    guard = snapshot(args.guard,600)
    stats, headers = Counter(), Counter()
    with tempfile.TemporaryDirectory(dir=args.out.parent) as temp, contextlib.closing(
            sqlite3.connect(str(Path(temp)/'status.sqlite'))) as index:
        build(index, args.catalog, args.library_prefix)
        with args.manifest.open('rb') as src, args.out.open('x') as out:
            need(hashlib.file_digest(src,'sha256').hexdigest() == args.proof, 'Bestandsliste geändert')
            src.seek(0)
            for raw in src:
                doc = json.loads(raw)
                folder = check_folder(doc['folder'])
                if folder not in guard['scope'] or norm(folder) in guard['active']:
                    continue
                try:
                    if doc['status'] == 'scanned':
                        for item in doc['files']:
                            if item.get('action')!='unreadable':
                                continue
                            name = item['path']
                            kind = header(root,Path(folder)/name,doc['entries'][name])
                            headers[kind] += 1
                            write_line(out, dict(status='header_only',folder=folder,path=name,
                                                 error=item.get('error'),signature=kind))
                    elif doc['status']=='held':
                        entries = bounded_tree(root,folder)
                        stats['examined_folders'] += 1
                        for name, signature in sorted(entries.items()):
                            try:
                                tags, ms = metadata(root,Path(folder)/name,signature)
                                item = match(index,tags,ms,signature[2],guard)
                            except Exception as exc:
                                kind = header(root,Path(folder)/name,signature)
                                headers[kind] += 1
                                item = dict(action='unreadable',error=type(exc).__name__,signature=kind)
                            stats[item['action']] += 1
                            write_line(out,dict(status='report_only',folder=folder,path=name,
                                                subalbum=str(Path(name).parent),**item))
                        need(entries==bounded_tree(root,folder),'changed')
                except (Review,OSError) as exc:
                    stats['held_folders'] += 1
                    write_line(out,dict(status='diagnosis_blocked',folder=folder,
                                        error=str(exc) if type(exc) is Review else type(exc).__name__))
            os.fsync(out.fileno())
    return dict(observed_only=True,counts=dict(stats),headers=dict(headers))



def main():
    parser = argparse.ArgumentParser(description='Books & Audio · NVMe-Musikbestand prüfen')
    parser.add_argument('action', choices=['scan','diagnose'])
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--catalog', type=Path, required=True)
    parser.add_argument('--guard', type=Path, required=True)
    parser.add_argument('--library-prefix', default='/data/music')
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--manifest',type=Path)
    parser.add_argument('--proof')
    parser.add_argument('--expanded', action='store_true', help='Sammelordner und Albumfassungen für die getrennte Auswahl prüfen')
    args = parser.parse_args()
    if args.action=='diagnose' and not (args.manifest and args.proof):
        parser.error('Diagnose benötigt --manifest und --proof')
    os.umask(0o077)
    print(json.dumps(scan(args) if args.action=='scan' else diagnose(args)))


if __name__ == '__main__':
    main()
