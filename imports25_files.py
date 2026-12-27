"""Confined maintenance for registered music intake folders.

Port of Lidarr Cleaner stage.clean_name, cleanup._matches and file_system
trash_items, trash_restore, trash_prune, move_to_failed (0b93053a, GPLv3).
See third_party/imports/lidarr-cleaner-LICENSE. Replacements use directory
descriptors and no-replace renames. No copy-then-unlink fallback across disks.
"""

import contextlib
import ctypes
import fnmatch
import os
import secrets
import stat
import time
from pathlib import Path, PurePosixPath

from imports24 import guard
from music_audio import Review, digest, mounted, relative, stamp

DOWNLOAD_WRITE = Path("/music-cleanup")
LIBRARY_WRITE = Path("/music-library-write")
DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
PARTIAL = (".part", ".partial", ".crdownload", ".!qb", ".tmp", ".rar", ".zip", ".aria2")
AUDIO = (
    ".mp3",
    ".flac",
    ".ogg",
    ".opus",
    ".m4a",
    ".mp4",
    ".wav",
    ".aif",
    ".aiff",
    ".wma",
    ".ape",
    ".wv",
    ".mka",
    ".aac",
)
JUNK = (
    ".txt",
    ".log",
    ".cue",
    ".sfv",
    ".md5",
    ".nfo",
    ".url",
    ".html",
    ".htm",
    ".m3u",
    ".m3u8",
    ".pls",
    ".jpg",
    ".png",
    ".jpeg",
    ".webp",
    ".gif",
    ".pdf",
    ".db",
    ".ini",
)


def root(library=False, write=False):
    import music22

    source = mounted(music22.LIBRARY if library else music22.DOWNLOADS)
    if not write:
        return source
    alias = LIBRARY_WRITE if library else DOWNLOAD_WRITE
    if not alias.is_dir() or alias.is_symlink() or not alias.samefile(source):
        raise Review("Schreibpfad fehlt oder gehört nicht zur freigegebenen Medienquelle.")
    return alias


def clean_name(name):
    cleaned = name.rstrip(" .")
    return cleaned or name


def overlap(a, b):
    a, b = PurePosixPath(a), PurePosixPath(b)
    return a.is_relative_to(b) or b.is_relative_to(a)


def local(cfg, path, library=False):
    return relative(str(path), cfg["library" if library else "inbox"])


@contextlib.contextmanager
def directory(root, rel, *, create=False):
    if rel.parts:
        relative("/" + str(rel), "/")
        if rel.is_absolute():
            raise Review("Kein relativer Pfad")
    with contextlib.ExitStack() as stack:
        fd = os.open(root, DIRECTORY)
        stack.callback(os.close, fd)
        device = os.fstat(fd).st_dev
        for part in rel.parts:
            if create:
                try:
                    os.mkdir(part, 0o750, dir_fd=fd)
                except FileExistsError:
                    pass
            fd = os.open(part, DIRECTORY, dir_fd=fd)
            stack.callback(os.close, fd)
            if os.fstat(fd).st_dev != device:
                raise Review("Unter-Mount im Wartungspfad")
        yield fd


def ensure(root, rel):
    with directory(root, rel) as fd:
        return stamp(os.fstat(fd))


def exists(root, rel):
    if not rel.parts:
        raise Review("Wurzel nicht zulässig.")
    try:
        with directory(root, rel.parent) as fd:
            os.stat(rel.name, dir_fd=fd, follow_symlinks=False)
        return True
    except FileNotFoundError:
        return False


def exclusive(src_fd, src, dst_fd, dst):
    if any(not name or name in (".", "..") or "/" in name for name in (src, dst)):
        raise Review("Einfacher Dateiname erforderlich")
    libc = ctypes.CDLL(None, use_errno=True)
    if hasattr(libc, "renameat2"):
        call, flags = libc.renameat2, 1
    elif hasattr(libc, "renameatx_np"):
        call, flags = libc.renameatx_np, 4
    else:
        raise Review("Atomare Umbenennung ohne Überschreiben nicht verfügbar")
    if call(src_fd, os.fsencode(src), dst_fd, os.fsencode(dst), flags) != 0:
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err))


def manifest(folder, rel, *, cfg=None, ctx=None):
    """Bounded, all-or-none observation without following symlinks."""
    rows = []

    def visit(fd, name, prefix, depth):
        if depth > 12 or len(rows) >= 4096:
            raise Review("Verzeichnis ist für eine Einzelaktion zu groß.")
        if ctx and not ctx["media_allowed"]():
            raise Review("Medienfenster geschlossen.")
        child = prefix / name
        relative("/" + str(child), "/")
        if cfg and guard(cfg, PurePosixPath(cfg["inbox"]) / child):
            raise Review("Geschützter Pfad im Download.")
        st = os.stat(name, dir_fd=fd, follow_symlinks=False)
        if st.st_dev != os.fstat(fd).st_dev:
            raise Review("Medienwechsel im Download")
        isdir = stat.S_ISDIR(st.st_mode)
        if not isdir and (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1):
            raise Review("Verknüpfung oder Sonderdatei im Download.")
        if name.lower().endswith(PARTIAL):
            raise Review("Download noch nicht abgeschlossen.")
        rows.append((str(child.relative_to(rel)), isdir, stamp(st)))
        if isdir:
            sub = os.open(name, DIRECTORY, dir_fd=fd)
            try:
                if not os.path.samestat(st, os.fstat(sub)):
                    raise Review("Ordner seit Prüfung geändert")
                with os.scandir(sub) as entries:
                    for e in entries:
                        visit(sub, e.name, child, depth + 1)
            finally:
                os.close(sub)

    if not rel.parts:
        raise Review("Keine Aktion auf der Wurzel.")
    with directory(folder, rel.parent) as fd:
        visit(fd, rel.name, rel.parent, 0)
    return sorted(rows)


def proof(rows):
    # Moving the top-level inode changes ctime. All child state remains immutable.
    return digest([(k, d, s[:4] + s[5:] if k == "." else s) for k, d, s in rows])


def measure(rows):
    return dict(
        bytes=sum(s[2] for _, d, s in rows if not d),
        revision=digest(rows),
        newest=max(s[3] for _, _, s in rows) / 1e9,
        files=sum(not d for _, d, _ in rows),
    )


def move(folder, src, dst, rows):
    if overlap(src, dst):
        raise Review("Quelle und Ziel überschneiden sich.")
    with directory(folder, src.parent) as left, directory(folder, dst.parent, create=True) as right:
        if manifest(folder, src) != rows:
            raise Review("Bestand seit der Prüfung geändert.")
        exclusive(left, src.name, right, dst.name)
    after = manifest(folder, dst)
    if proof(rows) != proof(after):
        raise Review("Verschiebung unklar. Ziel prüfen.")
    return after


def safe_path(db, path, protected=()):
    cfg = db.config
    rel = local(cfg, path)
    if guard(cfg, path) or any(overlap(path, p) for p in (cfg["stage"], cfg["library"], *protected)):
        raise Review("Geschützter, aktiver oder überlappender Ordner.")
    return rel


def trash_key(db):
    from imports24 import key

    return "imports25.trash:" + key(db)


def transfer(db, ctx, cfg, entry, protected):
    from music_batch import check_window

    check_window(ctx)
    source = entry["path"]
    action = entry["action"]
    src = safe_path(db, source, protected)
    folder = root(write=True)
    original = manifest(folder, src, cfg=db.config, ctx=ctx)
    if digest(original) != entry["revision"]:
        raise Review("Quelle geändert. Vorschau aktualisieren.")
    trash = db.get(trash_key(db), {})
    if action in ("trash", "junk", "empty", "low", "filtered", "held", "move_after"):
        if len(trash) >= 2000:
            raise Review("Papierkorb voll.")
        token = secrets.token_hex(16)
        target = str(PurePosixPath(cfg["trash"]) / token)
        dest = safe_path(db, target, protected)
        record = dict(
            id=token,
            original=source,
            path=target,
            when=int(time.time()),
            state="moving",
            proof=proof(original),
            bytes=entry["bytes"],
            is_dir=original[0][1],
        )
        trash[token] = record
        db.put(trash_key(db), trash)
        check_window(ctx)
        move(folder, src, dest, original)
        record["state"] = "stored"
        db.put(trash_key(db), trash)
        return token
    elif action in ("stage", "blackhole", "failed", "rename"):
        dest = safe_path(db, entry["target"], protected)
        check_window(ctx)
        move(folder, src, dest, original)
    else:
        raise Review("Ordneraktion nicht zugelassen")


def trash_op(db, ctx, cfg, token, op, protected, now, *, just_filtered=None):
    from music_batch import check_window

    check_window(ctx)
    records = db.get(trash_key(db), {})
    rec = records.get(token)
    if not rec or rec["state"] not in ("moving", "stored") or PurePosixPath(rec["path"]).name != token:
        raise Review("Kein wiederherstellbarer Papierkorbeintrag.")
    folder = root(write=True)
    src = safe_path(db, rec["path"], protected)
    rows = manifest(folder, src, ctx=ctx)
    if proof(rows) != rec["proof"]:
        raise Review("Geänderter Papierkorbeintrag.")
    dest = safe_path(db, rec["original"], protected)
    if op == "restore":
        move(folder, src, dest, rows)
    elif op == "purge":
        immediate = (
            just_filtered is not None
            and cfg.get("purge_filtered")
            and cfg["filtered"] == "filtered"
            and just_filtered["action"] == "filtered"
            and just_filtered["path"] == rec["original"]
            and rec["state"] == "stored"
            and just_filtered["bytes"] == rec["bytes"]
            and not exists(folder, dest)
            and abs(time.time() - rec["when"]) <= 120
        )
        if not immediate and now - rec["when"] < cfg["retention"] * 86400:
            raise Review("Aufbewahrungsfrist läuft.")
        if any(guard(db.config, PurePosixPath(rec["original"]) / name) for name, _, _ in rows):
            raise Review("Inzwischen geschützter Inhalt.")
        rec["state"] = "purging"
        db.put(trash_key(db), records)
        # Only exact original inodes inside this opaque, managed slot.
        for name, isdir, signature in reversed(rows):
            check_window(ctx)
            path = src if name == "." else src / name
            with directory(folder, path.parent) as fd:
                st = stamp(os.stat(path.name, dir_fd=fd, follow_symlinks=False))
                if st[:2] != signature[:2] if isdir else (st[:4] + st[5:] != signature[:4] + signature[5:]):
                    raise Review("Datei im Papierkorb geändert.")
                (os.rmdir if isdir else os.unlink)(path.name, dir_fd=fd)
    else:
        raise Review("Papierkorbaktion ungültig.")
    records.pop(token)
    db.put(trash_key(db), records)


def folders(db, ctx, cfg, protected, hints, *, target="", scope="both"):
    """Read each eligible watch folder once. No on-disk indexing between runs."""
    from concurrent.futures import ThreadPoolExecutor

    from imports23 import POLICY, filter_reason
    from music_batch import check_window

    base = root()
    now = time.time()
    music = db.config
    if cfg["extra_filters"]:
        policy = music.get("imports23", POLICY)
        music = dict(
            music,
            imports23=dict(
                policy, ACTIVE_FILTERS=sorted(set(policy["ACTIVE_FILTERS"] + cfg["extra_filters"]))
            ),
        )

    def visit(pair):
        path, kind = pair
        try:
            check_window(ctx)
            rel = safe_path(db, path, protected)
            rows = manifest(base, rel, cfg=music, ctx=ctx)
            info = measure(rows)
            out = []

            def item(action, name, reason, **extra):
                out.append(
                    dict(
                        path=name,
                        title=str(PurePosixPath(name).name),
                        action=action,
                        reason=reason,
                        **extra,
                    )
                )

            if info["newest"] > now - max(cfg["age"], music["quiet"]):
                hint = hints.get(path)
                if (
                    not hint
                    or not hint["ready"]
                    or hint["ended"] > now - cfg["settle"]
                    or info["newest"] > now - music["quiet"]
                ):
                    return []
            name = rel.name
            audio = [k for k, d, _ in rows if not d and k.lower().endswith(AUDIO)]
            if cfg["rename"] and clean_name(name) != name:
                item(
                    "rename",
                    path,
                    "Nachgestellte Punkte oder Leerzeichen",
                    target=str(PurePosixPath(path).with_name(clean_name(name))),
                    **info,
                )
            elif audio and (
                reason := filter_reason(music, {}, {"title": name}, [name, *audio], len(audio))
            ):
                method = cfg["filtered"]
                if method == "failed":
                    item("failed", path, reason, target=str(PurePosixPath(cfg["failed"]) / name), **info)
                elif method == "filtered" and cfg.get("purge_filtered"):
                    item(method, path, "Endgültig löschen · " + str(reason), purge_filtered=True, **info)
                else:
                    item(method, path, reason, **info)
            elif (
                audio
                and kind == "watch"
                and cfg.get("rename_tracks")
                and (changes := track_names(db, ctx, path, rel, rows))
            ):
                item(
                    "rename_tracks",
                    path,
                    "Belegte Disc, Titelnummer und Titelname",
                    changes=changes,
                    **info,
                )
            elif audio and kind == "watch" and cfg["handoff"]:
                item(
                    "stage",
                    path,
                    "Freier, abgeschlossener Musikordner",
                    target=str(PurePosixPath(cfg["handoff"]) / name),
                    **info,
                )
            elif (
                audio and kind == "handoff" and cfg["blackhole"] and now - info["newest"] >= cfg["leftover"]
            ):
                item(
                    "blackhole",
                    path,
                    "Nach Wartezeit in den Importordner",
                    target=str(PurePosixPath(cfg["blackhole"]) / name),
                    **info,
                )
            else:
                if not info["files"] and cfg["empty"]:
                    item("empty", path, "Leerer Downloadordner", **info)
                    return out
                for file, folder, signature in rows:
                    if file == ".":
                        continue
                    loc = PurePosixPath(path) / file
                    if (
                        folder
                        and cfg["empty"]
                        and len(PurePosixPath(file).parts) <= cfg["depth"]
                        and not any(k.startswith(file + "/") for k, d, s in rows)
                    ):
                        item("empty", str(loc), "Leerer Unterordner", **measure([(".", True, signature)]))
                    if (
                        not folder
                        and cfg["junk"]
                        and loc.suffix.casefold() in JUNK
                        and any(fnmatch.fnmatchcase(loc.name.casefold(), m.casefold()) for m in cfg["junk"])
                    ):
                        item("junk", str(loc), "Begleitdatei", **measure([(".", False, signature)]))
            return out
        except (OSError, ValueError):
            return [
                dict(
                    action="hold",
                    path=path,
                    title=PurePosixPath(path).name,
                    reason="Gesperrt, geschützt oder unvollständig",
                )
            ]

    checks = []
    for parent, kind in [
        *((p, "watch") for p in cfg["watch"]),
        (cfg["handoff"], "handoff"),
        (cfg["blackhole"], "blackhole"),
    ]:
        if not parent or (scope == "blackhole" and kind != "blackhole"):
            continue
        rel = local(music, parent)
        with directory(base, rel) as fd, os.scandir(fd) as entries:
            for e in entries:
                if e.name.startswith(".") or not e.is_dir(follow_symlinks=False):
                    continue
                path = str(PurePosixPath(parent) / e.name)
                if target and target.casefold() not in path.casefold():
                    continue
                checks.append((path, kind))
                if len(checks) > 1000:
                    raise Review("Mehr als 1000 Ordner. Wurzel eingrenzen.")
    with ThreadPoolExecutor(max_workers=cfg["workers"]) as pool:
        return [result for rows in pool.map(visit, checks) for result in rows]


def track_names(db, ctx, path, rel, rows):
    from imports25_names import plan

    return plan(db, ctx, path, rel, rows)
