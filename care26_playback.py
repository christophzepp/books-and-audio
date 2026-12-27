"""Read approved Lidarr-backed Beets tracks through one inspected short-lived NVMe copy.
Adapted from Beets-Flask library.ts (MIT, third_party/care) with extra scope, mount,
ownership, and media-window validation. Never open a path provided by the caller.
"""

import re
import secrets
import shutil
import subprocess
import time
import music_audio
from music_audio import Review

SLOT = "care26.listen"
SOURCES = SLOT + ".source."


def authorized(db, c, album, track, key, stamp):
    import care25_library as lib

    scope = lib.scope(c)
    db.put(
        SOURCES + scope + "." + key,
        dict(
            album=album,
            track=track,
            stamp=stamp,
            service=music_audio.digest([db.config["url"], db.config["library"]]),
        ),
    )


def source(db, c, key):
    import care25_library as lib

    data = db.get(SOURCES + lib.scope(c) + "." + key)
    if data and data.get("service") == music_audio.digest(
        [db.config["url"], db.config["library"]]
    ):
        return data


def purge(db, ctx, *, now=None):
    """Remove only our unmodified, single-file scratch copy on expiry or replacement."""
    import care25_library as lib

    rec = db.get(SLOT)
    if not rec or now is not None and rec["expires"] > now:
        return
    path = lib.managed_file(ctx, rec)
    if path.name not in ("listen.mp3", "listen.flac"):
        raise Review("Unerwartete Hörkopie")
    if path.exists() or path.is_symlink():
        if path.is_symlink() or music_audio.stamp(path.stat()) != rec["copy"]:
            raise Review("Geänderte Hörkopie manuell prüfen")
        path.unlink()
    if path.parent.exists():
        path.parent.rmdir()
    db.put(SLOT, None)


def check(db, ctx, c, key):
    import care25_library as lib
    import music22

    item = source(db, c, key)
    if (
        not item
        or not db.config["enabled"]
        or not ctx["media_allowed"]()
        or db.pending()
    ):
        raise Review("Bibliothek, Medienfenster und Freigabe prüfen")
    api = music22.Lidarr(db.config, ctx)
    album = api.get("album/" + str(item["album"]))
    if album.get("id") != item["album"] or type(album.get("artistId")) is not int:
        raise Review("Albumidentität prüfen")
    artist = api.get("artist/" + str(album["artistId"]))
    if artist.get("id") != album["artistId"] or set(artist.get("tags", [])) & set(
        db.config["protected_tags"]
    ):
        raise Review("Geschützter Interpret")
    files = api.get("trackfile", albumId=item["album"])
    candidates = [
        f
        for f in files
        if f.get("id") == item["track"] and f.get("albumId") == item["album"]
    ]
    if len(candidates) != 1:
        raise Review("Dateizuordnung nicht aktuell")
    f = candidates[0]
    rel = music_audio.relative(f["path"], db.config["library"])
    if lib.keyfile(music22.LIBRARY / rel) != key or f["size"] != item["stamp"][2]:
        raise Review("Datei geändert, Bibliothek neu prüfen")
    return rel, item["stamp"]


def convert(path, proof, cap):
    from imports25_audio import DEMUX

    fmt = DEMUX[path.suffix]
    out = path.with_suffix(".flac")
    # Restrict demuxing, local files only. Reject output that lacks a verified timeline.
    if (
        proof["channels"] * proof["samples"] * 4 > cap
        or shutil.disk_usage(path.parent).free < cap + 128 * 1024**2
    ):
        raise Review("Hörkopie würde die Platzgrenze überschreiten")
    subprocess.run(
        [
            music_audio.tool("ffmpeg"),
            "-v",
            "error",
            "-nostdin",
            "-n",
            "-threads",
            "1",
            "-protocol_whitelist",
            "file",
            "-f",
            fmt,
            "-i",
            str(path),
            "-map",
            "0:a:0",
            "-map_metadata",
            "-1",
            "-c:a",
            "flac",
            "-fs",
            str(cap),
            str(out),
        ],
        check=True,
        timeout=180,
        stderr=subprocess.DEVNULL,
    )
    current = music_audio.verify_copy(out)
    if (
        any(proof[k] != current[k] for k in ("rate", "channels", "samples"))
        or out.stat().st_size > cap
    ):
        raise Review("Konvertierung nicht bestätigt")
    path.unlink()
    return out, current


def listen(db, ctx, c, p):
    import care25_library as lib
    import music22
    from imports25_audio import allowed

    key = p.get("track")
    if (
        not isinstance(key, str)
        or not re.fullmatch("[a-f0-9]{64}", key)
        or p.get("confirm") is not True
    ):
        raise Review("Hörkopie bestätigen")
    rel, stamp = check(db, ctx, c, key)
    ext = rel.suffix.lower()
    if ext not in music_audio.AUDIO and ext not in allowed(db):
        raise Review("Zusätzliche Formate bitte in der Importprüfung freigeben")
    purge(db, ctx)
    ident = secrets.token_hex(16)
    refs = {k: c[k] for k in ("profile", "directory", "tmp", "database")}
    refs["directory"] = c["tmp"] + "/Player"
    folder = lib.paths(ctx, refs)[1] / ident
    cap = min(2**30, db.config["max_mb"] * 1048576)
    folder.mkdir(mode=0o700)
    try:
        if not ctx["media_allowed"]():
            raise Review("Medienfenster geschlossen")
        path = folder / ("listen" + ext)
        digest = music_audio.copy_checked(music22.LIBRARY, rel, path, stamp, cap)
        proof = music_audio.verify_copy(path)
        if music_audio.sha256_file(path) != digest:
            raise Review("Prüfkopie verändert")
        if ext not in music_audio.AUDIO:
            path, proof = convert(path, proof, cap)
            digest = music_audio.sha256_file(path)
        row = dict(
            profile=refs,
            scope=lib.scope(c),
            id=ident,
            folder=ident,
            ext=path.suffix,
            name=path.name,
            size=path.stat().st_size,
            proof=proof,
            hash=digest,
            status="inspected",
            copy=music_audio.stamp(path.stat()),
            expires=int(time.time()) + 8 * 3600,
        )
        db.put(SLOT, row)
        return dict(id=ident, expires=row["expires"])
    except BaseException:
        # Only the private scratch directory freshly created by this invocation.
        shutil.rmtree(folder)
        raise
