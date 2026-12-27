"""Read-only overlap diagnostics. No client mutation and no general-purpose file access."""
from collections import defaultdict
import os
import re
import stat
import time

from ai22 import _clean
from music_audio import Review, mounted, relative
import music_clients


def _gate(ctx):
    if not ctx["media_allowed"]():
        raise Review("Cross-Seed-Prüfung wartet auf das Medienfenster")


def _physical(ctx, by_path, evidence=None):
    """Bounded, opt-in metadata walk. Never read file contents or follow symlinks."""
    import music22
    owners = defaultdict(dict)
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
    remaining, partial = 2048, False
    deadline = time.monotonic() + 6

    def visit(parent, name, indices, depth, path):
        nonlocal partial, remaining
        if not remaining or time.monotonic() >= deadline:
            partial = True
            return
        remaining -= 1
        if remaining % 32 == 0:
            _gate(ctx)
        st = os.stat(name, dir_fd=parent, follow_symlinks=False)
        if stat.S_ISREG(st.st_mode):
            if evidence is not None and st.st_size>0:
                evidence.append((str(path),st.st_dev,st.st_ino,st.st_ctime_ns,st.st_size,st.st_nlink))
            # Empty files and links to the very same path provide no new evidence.
            if st.st_nlink > 1 and st.st_size > 0 and st.st_ino:
                owners[(st.st_dev, st.st_ino, st.st_size, st.st_ctime_ns)].setdefault(path, set()).update(indices)
        elif stat.S_ISDIR(st.st_mode) and depth < 8:
            child = os.open(name, flags, dir_fd=parent)
            try:
                with os.scandir(child) as entries:
                    for entry in entries:
                        if not remaining or time.monotonic() >= deadline:
                            partial = True
                            break
                        visit(child, entry.name, indices, depth + 1, path / entry.name)
            finally:
                os.close(child)
        else:
            partial = True

    _gate(ctx)
    root = os.open(mounted(music22.DOWNLOADS), flags)
    try:
        for path, indices in by_path.items():
            if not remaining or time.monotonic() >= deadline:
                partial = True
                break
            handles = [root]
            try:
                for component in path.parts[:-1]:
                    handles.append(os.open(component, flags, dir_fd=handles[-1]))
                visit(handles[-1], path.name, indices, 0, path)
            except OSError:
                partial = True
            finally:
                for handle in reversed(handles[1:]):
                    os.close(handle)
    finally:
        os.close(root)
    return owners, partial, 2048 - remaining


def compare(db, ctx, p):
    names = p.get("profiles")
    profiles = db.get("clients", {})
    if (not isinstance(names, list) or not 1 <= len(names) <= 8
            or not all(isinstance(n, str) and profiles.get(n, {}).get("kind") in music_clients.PEER_CLIENTS
                       for n in names) or len(names) != len(set(names))):
        raise Review("Ein bis acht verschiedene Lese- oder Torrent-Profile auswählen")
    records, hashes, paths = [], defaultdict(set), defaultdict(set)
    partial = False
    for name in names:
        _gate(ctx)
        cfg = profiles[name]
        try:
            rows = music_clients.inspect(cfg, ctx)
        except Exception:
            raise Review("Abgleich abgebrochen. Clientprofil „" + name + "“ prüfen.") from None
        if cfg["kind"] == "qbittorrent" and len(rows) >= 500:
            partial = True
        for row in rows:
            key = row["id"].lower()
            valid = r"[0-9a-f]{32}" if cfg["kind"] == "amule" else r"(?:[0-9a-f]{40}|[0-9a-f]{64})"
            idx = len(records)
            records.append(dict(profile=name, name=_clean(row["name"])[:180]))
            if re.fullmatch(valid, key):
                hashes[key].add(idx)
            else:
                partial = True
            try:
                path = relative(row["path"], cfg["prefix"])
                paths[path].add(idx)
            except Review:
                partial = True

    groups = {}
    def add(indices, reason):
        if len(indices) > 1:
            groups.setdefault(tuple(sorted(indices)), set()).add(reason)

    for indices in hashes.values():
        add(indices, "Gleiche Download-Kennung")
    overlaps = defaultdict(set)
    for path, indices in paths.items():
        add(indices, "Gleicher Zielpfad")
        for parent in path.parents:
            if parent in paths:
                overlaps[parent].update(indices)
                break
    for path, indices in overlaps.items():
        add(indices | paths[path], "Überlappende Zielordner")
    scanned = 0
    if p.get("physical") is True and paths:
        try:
            owners, incomplete, scanned = _physical(ctx, paths)
        except OSError:
            raise Review("Dateisystem für die Hardlink-Prüfung nicht verfügbar") from None
        partial |= incomplete
        for locations in owners.values():
            if len(locations) > 1:
                add(set().union(*locations.values()), "Gemeinsame Datei per Hardlink")

    results = [dict(reason=" · ".join(sorted(reasons)), count=len(ids),
                    entries=[records[i] for i in ids[:10]])
               for ids, reasons in list(groups.items())[:100]]
    return dict(rows=results, hits=len(groups), total=len(records), partial=partial, scanned=scanned)
