"""Managed watch-list exports adapted from TypNull/Tubifarry,
Notifications/PlaylistExport/{PlaylistExportSettings,PlaylistExportService}.cs.
See DISCOVERY24.md. The library is read only by default. Only app-owned, verified
M3U8 files can be updated or removed under an explicitly enabled root.
"""

import contextlib
import hashlib
import os
import posixpath
import re
import secrets
import stat
import time
from collections import defaultdict
from pathlib import PurePosixPath

import music22
from music22 import require_window
from music_audio import Review, digest, mounted, norm, relative
from music_lidarr import positive

MAX_BYTES = 2 * 1024 * 1024
MAX_SONGS = 500
ROOT = "playlist-exports"
DEFAULT = {"mode": "prefer", "relative": False, "directory": "", "cleanup": False, "auto_cleanup":False, "library":False}


def options(p):
    cfg = {k: p.get(k, default) for k, default in DEFAULT.items()}
    if (
        cfg["mode"] not in ("album", "prefer", "track")
        or type(cfg["relative"]) is not bool
        or type(cfg["cleanup"]) is not bool
        or type(cfg["library"]) is not bool
        or type(cfg["auto_cleanup"]) is not bool
        or cfg["auto_cleanup"] and not cfg["cleanup"]
        or not isinstance(cfg["directory"], str)
        or not re.fullmatch("(?:[a-zA-Z0-9_-]{1,48}(?:/[a-zA-Z0-9_-]{1,48}){0,3})?", cfg["directory"])
    ):
        raise Review("Unterordner, Listenmodus und Optionen prüfen")
    return cfg


def location(config, watch, identifier, opts):
    if not re.fullmatch("[a-f0-9]{64}", identifier):
        raise Review("Unbekannte Listenkennung")
    folder = opts["directory"] or watch["source"]
    if not re.fullmatch("[a-zA-Z0-9_-]{1,48}(?:/[a-zA-Z0-9_-]{1,48}){0,3}", folder):
        raise Review("Unsicheres Zielverzeichnis")
    leaf = identifier + ".m3u8"
    base=config["library" if opts.get("library") else "stage"]
    path = PurePosixPath(base, ROOT, folder, leaf)
    relative(str(path), base)
    return folder, leaf, path


@contextlib.contextmanager
def directory(folder, create, library=False):
    # Every component after the stage mount must be an owned private directory.
    with contextlib.ExitStack() as stack:

        def opened(path, base=None):
            fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=base)
            stack.callback(os.close, fd)
            return fd

        from imports25_files import root
        base = opened(root(library=True,write=True) if library else mounted(music22.STAGE))
        for sub in (ROOT,*folder.split("/")):
            if create:
                try:
                    os.mkdir(sub, 0o700, dir_fd=base)
                except FileExistsError:
                    pass
            base = opened(sub, base)
            status = os.fstat(base)
            if status.st_uid != os.geteuid() or status.st_mode & 0o077:
                raise Review("Exportordner gehört nicht ausschließlich Books & Audio")
        yield base


def fingerprint(fd, leaf):
    try:
        src = os.open(leaf, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    except FileNotFoundError:
        return None
    with os.fdopen(src, "rb") as current:
        entry = os.fstat(src)
        if (
            not stat.S_ISREG(entry.st_mode)
            or entry.st_nlink != 1
            or entry.st_uid != os.geteuid()
            or not 1 <= entry.st_size <= MAX_BYTES
        ):
            raise Review("Nur eine eigene M3U8-Datei ist zulässig")
        return [
            entry.st_dev,
            entry.st_ino,
            entry.st_mtime_ns,
            hashlib.sha256(current.read(MAX_BYTES + 1)).hexdigest(),
        ]


def matches(api, ctx, config, rows, opts, dest):
    """PreferTrackData uses exact artist/album fallback only on album records."""

    def read(route, **kw):
        require_window(ctx)
        return api.get(route, **kw)

    protected = set(config["protected_tags"])
    by_name = defaultdict(list)
    for artist in read("artist"):
        by_name[norm(artist["artistName"])].append(artist)
    catalogues = {}
    used = set()
    lines = ["#EXTM3U"]
    skipped = 0
    for row in rows:
        kind = row.get("kind")
        names = by_name.get(norm(row.get("artist")), [])
        if (
            len(names) != 1
            or not row.get("artist")
            or kind not in ("track", "album")
            or protected.intersection(names[0].get("tags") or [])
            or kind == "album"
            and opts["mode"] == "track"
        ):
            skipped += 1
            continue
        artist = names[0]
        identifier = positive(artist["id"])
        if identifier not in catalogues:
            if len(catalogues) >= 12:
                raise Review("Für eine lokale Exportliste höchstens zwölf Künstler wählen")
            records = read("trackfile", artistId=identifier)
            files = {
                r["id"]: r
                for r in records
                if r.get("artistId", identifier) == identifier
                and not protected.intersection(r.get("tags") or [])
            }
            albums = {
                a["id"]: a
                for a in read("album", artistId=identifier)
                if a.get("artistId", identifier) == identifier
                and not protected.intersection(a.get("tags") or [])
            }
            tracks = read("track", artistId=identifier)
            candidates = []
            for track in tracks:
                album = albums.get(track.get("albumId"))
                file = files.get(track.get("trackFileId"))
                if (
                    not album
                    or not file
                    or track.get("artistId", identifier) != identifier
                    or protected.intersection(track.get("tags") or [])
                    or file.get("albumId", album["id"]) != album["id"]
                ):
                    continue
                candidates.append((track, file, album))
            catalogues[identifier] = candidates
        album_only = opts["mode"] == "album" or kind == "album"
        album = row.get("album") or (row["title"] if kind == "album" else "")
        if album_only and not album:
            skipped += 1
            continue
        hits = [
            (t, f, a)
            for t, f, a in catalogues[identifier]
            if (not album or norm(a["title"]) == norm(album))
            and (album_only or norm(t["title"]) == norm(row["title"]))
        ]
        if not hits or len(hits) != 1 and not album_only or len({a["id"] for t, f, a in hits}) != 1:
            skipped += 1
            continue

        def position(match):
            t = match[0]
            number = str(t.get("trackNumber") or "")
            return (int(t.get("mediumNumber") or 1), int(number) if number.isdigit() else 0, number)

        for t, file, _ in sorted(hits, key=position):
            path = file["path"]
            if path in used:
                continue
            if len(used) >= MAX_SONGS:
                raise Review("Zu viele Titel für die lokale Liste")
            relative(path, config["library"])
            relative(path, artist["path"])
            if not path.isprintable():
                raise Review("Ungültiger Musikpfad")
            used.add(path)
            label = " ".join((artist["artistName"] + " - " + t["title"]).split())[:320]
            url = posixpath.relpath(path, str(dest.parent)) if opts["relative"] else path
            if url.startswith("#"):
                url = "./" + url
            lines.extend([f"#EXTINF:{int(t.get('duration') or 0) // 1000},{label}", url])
    stream = ("\n".join(lines) + "\n").encode()
    if not used or len(stream) > MAX_BYTES:
        raise Review("Keine eindeutigen lokalen Titel oder Ausgabe zu lang. Voriger Stand bleibt bestehen.")
    return stream, len(used), skipped


def prepare(db, api, ctx, key, watch, opts):
    if not (db.config["enabled"] and db.config["recommendations"] and db.config["playlist"] and api):
        raise Review("Lidarr, Empfehlungen und Wiedergabelisten aktivieren")
    if not watch["latest"]:
        raise Review("Auf den nächsten vollständigen Listenabruf warten")
    old = watch.get("m3u", {})
    if old and (old["config"]["directory"] != opts["directory"] or old["config"].get("library",False)!=opts.get("library",False)):
        raise Review("Für ein anderes Ziel bitte eine neue Abfrage anlegen.")
    if opts.get("library"):
        require_window(ctx)
        from imports25_files import root
        root(library=True,write=True)
    folder, leaf, path = location(db.config, watch, key, opts)
    stream, count, skipped = matches(api, ctx, db.config, watch["latest"], opts, path)
    proof = digest(
        [db.config, key, watch["scope"], watch["latest"], opts, hashlib.sha256(stream).hexdigest()]
    )
    return {"count": count, "skipped": skipped, "key": proof, "path": str(path)}, stream, folder, leaf


def commit(db, ctx, watch, opts, plan):
    result, stream, folder, leaf = plan
    old = watch.get("m3u", {}).get("file")
    expected = hashlib.sha256(stream).hexdigest()
    require_window(ctx)
    with directory(folder, True,opts.get("library",False)) as fd:
        if fingerprint(fd, leaf) != old:
            raise Review("M3U8 ist fremd, geändert oder fehlt. Export pausiert.")
        if old is None or old[-1] != expected:
            tmp = secrets.token_hex(16) + ".tmp"
            target = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=fd)
            try:
                with os.fdopen(target, "wb") as out:
                    out.write(stream)
                    out.flush()
                    os.fsync(out.fileno())
                require_window(ctx)
                if old is None:
                    os.link(tmp, leaf, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
                else:
                    if fingerprint(fd, leaf) != old:
                        raise Review("M3U8 wurde inzwischen geändert")
                    os.replace(tmp, leaf, src_dir_fd=fd, dst_dir_fd=fd)
                    tmp = None
            finally:
                if tmp:
                    os.unlink(tmp, dir_fd=fd)
        new = fingerprint(fd, leaf)
        if not new or new[-1] != expected:
            raise Review("M3U8 nach der Ausgabe prüfen")
        watch["m3u"] = {
            "config": opts,
            "file": new,
            "profile": digest(db.config),
            "enabled": True,
            "count": result["count"],
            "path": result["path"],
            "skipped": result["skipped"],
            "at": int(time.time()),
        }


def remove(db, ctx, key, watch, p):
    export = watch.get("m3u")
    if not export or not export["config"]["cleanup"] or p.get("keep") is True:
        return
    if export.get("profile") != digest(db.config):
        raise Review("Musikprofil geändert. M3U8 bleibt erhalten.")
    if p.get("confirm_export_cleanup") is not True and not (export["enabled"] and export["config"].get("auto_cleanup")):
        raise Review("Entfernung des eigenen Listenexports separat bestätigen")
    require_window(ctx)
    folder, leaf, _ = location(db.config, watch, key, export["config"])
    with directory(folder, False,export["config"].get("library",False)) as fd:
        if fingerprint(fd, leaf) != export["file"]:
            raise Review("Geänderte M3U8 wird nicht entfernt. Stattdessen Datei behalten.")
        os.unlink(leaf, dir_fd=fd)


def handle(db, api, ctx, action, key, watch, p):
    if action == "export_stop":
        watch["m3u"]["enabled"] = False
        watch["m3u"]["config"]["cleanup"] = False
        watch["m3u"]["config"]["auto_cleanup"] = False
        return
    opts = options(p)
    plan = prepare(db, api, ctx, key, watch, opts)
    if action == "export_preview":
        db.put("m3u24_preview", {"at": time.time(), "key": plan[0]["key"]})
        return plan[0]
    review = db.get("m3u24_preview", {})
    if (
        action != "export_enable"
        or p.get("confirm") is not True
        or (opts["library"] or opts["auto_cleanup"]) and p.get("confirm_location") is not True
        or p.get("key") != plan[0]["key"]
        or review.get("key") != p["key"]
        or not 0 <= time.time() - review["at"] < 600
    ):
        raise Review("Die Ausgabe der aktuellen Vorschau erneut bestätigen")
    db.put("m3u24_preview", {})
    commit(db, ctx, watch, opts, plan)


def tick(db, api, ctx, key, watch):
    current = watch.get("m3u")
    if not current or not current["enabled"]:
        return
    try:
        opts = current["config"]
        if current.get("profile") != digest(db.config):
            raise Review("Musikprofil geändert. Export erneut bestätigen.")
        commit(db, ctx, watch, opts, prepare(db, api, ctx, key, watch, opts))
    except (ValueError, TypeError, KeyError, OSError, RuntimeError, AttributeError) as exc:
        current["enabled"] = False
        watch["status"] = str(exc) if isinstance(exc, Review) else "Zugriff auf Listenexport prüfen"
