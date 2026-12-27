"""Checked filename step for owned, quiescent watch folders.

Adapted from Lidarr Cleaner stage.stage (rename conflict checks) and
beets_step._snapshot (compare the whole album). Renames only, no re-encoding
or change to the original tags. No downloaded script or Beets templates run.
"""

import os
import re
import unicodedata
from pathlib import PurePosixPath
from uuid import UUID

import mutagen

import imports25_files as fs
from music_audio import Review, opened, stamp
from music_batch import check_window


def field(tags, key):
    vals = tags.get(key) or []
    if len(vals) != 1:
        raise Review("Fehlendes oder mehrdeutiges Feld für Dateinamen.")
    return str(vals[0]).strip()


def number(tags, key):
    raw = field(tags, key)
    match = re.fullmatch(r"(\d{1,3})(?:/(\d{1,3}))?", raw, re.ASCII)
    if not match or not 1 <= int(match[1]) <= int(match[2] or 999):
        raise Review("Titelnummer oder Disc nicht eindeutig.")
    return int(match[1])


def basename(tags, ext):
    title = unicodedata.normalize("NFC", field(tags, "title"))
    if not title.isprintable() or not title or any(ch in title for ch in '<>:"/\\|?*') or title[-1] in ". ":
        raise Review("Titel ungeeignet für Dateinamen.")
    name = f"{number(tags, 'discnumber'):02d}-{number(tags, 'tracknumber'):02d} - {title}{ext}"
    if len(os.fsencode(name)) > 220:
        raise Review("Titel zu lang.")
    return name


def plan(db, ctx, folder, rel, rows):
    """Title IDs and positions must each be unique in one edition."""
    editions = set()
    ids = set()
    positions = set()
    names = set()
    proposed = []
    tracks = [(name, s) for name, isdir, s in rows if not isdir and name.lower().endswith(fs.AUDIO)]
    if (
        not tracks
        or len(tracks) > min(250, db.config["max_tracks"])
        or sum(stamp[2] for _, stamp in tracks) > db.config["max_mb"] * 1048576
    ):
        raise Review("Anzahl oder Größe außerhalb des Importprofils.")
    # Do not break playlists, subtitles, sidecars or cue sheets which can reference a path.
    if any(
        (isdir and name != ".")
        or (
            not isdir
            and not name.lower().endswith((".mp3", ".flac"))
            and name.lower() not in ("cover.jpg", "cover.png", "folder.jpg", "folder.png")
        )
        for name, isdir, _ in rows
    ):
        raise Review("Nur einzelne, flache Alben ohne verknüpfte Begleitdateien zulässig.")
    root = fs.root()
    for name, expected in tracks:
        check_window(ctx)
        if name.startswith(".") or PurePosixPath(name).name != name:
            raise Review("Keine verdeckten Quelldateien umbenennen.")
        with opened(root, rel / name) as fd, os.fdopen(os.dup(fd), "rb") as stream:
            if stamp(os.fstat(fd)) != expected:
                raise Review("Quelle geändert.")
            try:
                tags = mutagen.File(stream, easy=True)
                release, track, recording = (
                    UUID(field(tags, k))
                    for k in ("musicbrainz_albumid", "musicbrainz_releasetrackid", "musicbrainz_trackid")
                )
                pos = (number(tags, "discnumber"), number(tags, "tracknumber"))
                after = basename(tags, PurePosixPath(name).suffix.lower())
            except Exception:
                raise Review("Titel und MusicBrainz-IDs für Dateinamen unvollständig.") from None
            if stamp(os.fstat(fd)) != expected or not all(v.int for v in (release, track, recording)):
                raise Review("Aufnahme nicht eindeutig.")
        key = unicodedata.normalize("NFD", after).casefold()
        editions.add(release)
        if len(editions) > 1 or track in ids or pos in positions or key in names:
            raise Review("Mehrfache Position oder Ausgabenwechsel.")
        ids.add(track)
        positions.add(pos)
        names.add(key)
        if after != name:
            fs.safe_path(db, str(PurePosixPath(folder) / after))
            if fs.exists(root, rel / after):
                raise Review("Zielname bereits vergeben.")
            proposed.append(dict(old=name, new=after))
    return proposed


def execute(db, ctx, cfg, entry, protected):
    from music_audio import digest

    folder = entry["path"]
    if not cfg.get("rename_tracks") or str(PurePosixPath(folder).parent) not in cfg["watch"]:
        raise Review("Benennung nur bei vollständig verwalteten Eingängen.")
    rel = fs.safe_path(db, folder, protected)
    root = fs.root(write=True)
    rows = fs.manifest(root, rel, cfg=db.config, ctx=ctx)
    changes = plan(db, ctx, folder, rel, rows)
    if not changes or changes != entry["changes"] or digest(rows) != entry["revision"]:
        raise Review("Tags oder Quelldatei geändert.")
    stamps = {name: s for name, isdir, s in rows if not isdir}
    history = db.get("imports25.names", [])
    info = dict(folder=folder, changes=changes, scope=digest(db.config), state="running", processed=0)
    history = [info, *history[:49]]
    db.put("imports25.names", history)
    with fs.directory(root, rel) as fd:
        if stamp(os.fstat(fd)) != next(s for name, d, s in rows if name == "." and d):
            raise Review("Ordner seit der Freigabe geändert.")
        for pair in changes:
            check_window(ctx)
            old, new = pair["old"], pair["new"]
            expected = stamps[old]
            if stamp(os.stat(old, dir_fd=fd, follow_symlinks=False)) != expected:
                raise Review("Datei während der Umbenennung geändert.")
            fs.exclusive(fd, old, fd, new)
            after = stamp(os.stat(new, dir_fd=fd, follow_symlinks=False))
            if after[:4] + after[5:] != expected[:4] + expected[5:]:
                raise Review("Dateiumbenennung nicht bestätigt.")
            info["processed"] += 1
            db.put("imports25.names", history)
        os.fsync(fd)
    info["state"] = "done"
    db.put("imports25.names", history)
