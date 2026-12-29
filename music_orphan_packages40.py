"""NVMe-only, operator-authorised proof of *whole* redundant packages."""
import hashlib
import os
from collections import Counter
from pathlib import Path
import stat
import time

from music_audio import Review, digest, norm, opened, stamp
from music_orphans40 import check_folder, need, snapshot, write_line


def tree(root, doc):
    """Include exact names of all directories, empty directories and all sidecars."""
    todo = [Path(doc['folder'])]
    folders = {}
    files = {}
    while todo:
        rel = todo.pop()
        with opened(root, rel, directory=True) as fd:
            start = stamp(os.fstat(fd))
            folders[str(rel.relative_to(doc['folder']))] = start
            need(start[3] / 1e9 <= time.time()-3600, 'Verzeichnis noch zu jung')
            for name in sorted(os.listdir(fd)):
                check_folder(name)
                entry = os.stat(name, dir_fd=fd, follow_symlinks=False)
                need(entry.st_dev == start[0], 'Mehrere Dateisysteme in einem Paket')
                child = rel / name
                if stat.S_ISDIR(entry.st_mode):
                    need(len(child.parts) <= 7, 'Verzeichnistiefe')
                    todo.append(child)
                else:
                    need(stat.S_ISREG(entry.st_mode) and entry.st_nlink == 1, 'Verknüpfung oder Sonderdatei')
                    files[str(child.relative_to(doc['folder']))] = stamp(entry)
                need(len(files)+len(todo)+len(folders) <= 1025, 'Paket zu groß')
            need(start == stamp(os.fstat(fd)), 'Verzeichnis verändert')
    need(folders['.'] == doc['directory'] and files == doc['entries'], 'Paket verändert')
    return folders


def hash_file(root, doc, name):
    rel = Path(doc['folder']) / name
    with opened(root, rel) as fd:
        before = stamp(os.fstat(fd))
        need(before == doc['entries'][name] and before[-1] == 1, 'Datei seit Erfassung geändert')
        with os.fdopen(os.dup(fd),'rb') as src:
            sha = hashlib.file_digest(src,'sha256').hexdigest()
        need(stamp(os.fstat(fd)) == before, 'Datei während Vergleich verändert')
        return sha


def approved(args, *docs):
    guard = snapshot(args.guard, 120, cleanup_proof=args.proof if args.action=='clean-packages' else None)
    for doc in docs:
        need(doc['folder'] in guard['scope'] and norm(doc['folder']) not in guard['active']
             and not set(doc['albums']).intersection(guard['albums']), 'Aktiver oder unklarer Auftrag')


def packages(args, rows, unlink_same, log):
    """One stable retained package per exact relative tree + SHA-256 vector."""
    groups = {}
    counts = Counter()
    for doc in rows(args):
        entries = doc['entries']
        if not doc['files'] or not entries or any(v[-1]!=1 or v[3]/1e9>time.time()-3600
                                                 for v in entries.values()):
            continue
        if not any(entries[item['path']][2] > 0 for item in doc['files']):
            continue
        shape = digest(sorted((n, st[2]) for n, st in entries.items()))
        albums = {i['target']['albumId'] for i in doc['files'] if i.get('target')}
        groups.setdefault(shape,[]).append(dict(folder=doc['folder'], directory=doc['directory'],
                                               entries=entries, albums=sorted(albums)))
    for group in groups.values():
        if len(group) < 2:
            continue
        retained = {}
        for doc in sorted(group, key=lambda x:(len(x['folder']), x['folder'])):
            if args.limit and counts['same'] >= args.limit:
                return dict(counts)
            try:
                approved(args,doc)
                dirs = tree(args.root,doc)
                names = sorted(doc['entries'])
                hashes = {name:hash_file(args.root,doc,name) for name in names}
                need(tree(args.root,doc)==dirs,'Paket während Hashprüfung geändert')
                key = digest([sorted(dirs), hashes])
                if key not in retained:
                    retained[key]=(doc,dirs)
                    counts['keepers'] += 1
                    continue
                keep, keep_dirs = retained[key]
                if args.folder and doc['folder'] != args.folder:
                    continue
                approved(args,doc,keep)
                need(keep['directory'][:2] != doc['directory'][:2] and all(
                    keep['entries'][name][:2] != doc['entries'][name][:2] for name in names),
                    'Paket oder Dateien nicht unabhängig')
                need(tree(args.root,keep)==keep_dirs and tree(args.root,doc)==dirs, 'Paket ausgetauscht')
                info = dict(folder=doc['folder'], keep=keep['folder'], files=len(names),
                            bytes=sum(doc['entries'][k][2] for k in names), proof=key)
                write_line(log,dict(state='same', hashes=hashes, **info))
                counts['same'] += 1
                counts['bytes'] += info['bytes']
                if args.action!='clean-packages':
                    continue
                os.fsync(log.fileno())
                for name in names:
                    approved(args,doc,keep)
                    unlink_same(args.root,Path(doc['folder'])/name,doc['entries'][name],
                                args.root,Path(keep['folder'])/name,keep['entries'][name])
                    counts['removed_files'] += 1
                    write_line(log,dict(state='removed_file', folder=doc['folder'], path=name,key=key))
                for directory in sorted(dirs,key=lambda d:len(Path(d).parts),reverse=True):
                    rel=Path(doc['folder'])/directory
                    if str(rel.parent)=='.':
                        fd=os.open(args.root,os.O_RDONLY|os.O_NOFOLLOW|os.O_DIRECTORY)
                    else:
                        with opened(args.root,rel.parent,directory=True) as parent:
                            fd=os.dup(parent)
                    try:
                        need(stamp(os.stat(rel.name,dir_fd=fd,follow_symlinks=False))[:2]==dirs[directory][:2],
                             'Verzeichnis vor Abschluss getauscht')
                        os.rmdir(rel.name,dir_fd=fd)
                        os.fsync(fd)
                    finally:
                        os.close(fd)
                counts['removed'] += 1
                counts['released'] += info['bytes']
                write_line(log,dict(state='removed', **info))
                os.fsync(log.fileno())
            except (Review,OSError) as exc:
                write_line(log,dict(state='held',folder=doc['folder'],error=str(exc)
                                    if type(exc) is Review else type(exc).__name__))
                counts['held']+=1
                if 'Warteschlangennachweis' in str(exc):
                    raise
    return dict(counts)
