"""Importarr, Lidarr Cleaner and Lidarr AI Import adaptations. See IMPORTS24.md.

The tag matcher only considers a completed, isolated source verified by
music_batch. All imports still pass the ordinary second preview before submit.
"""

import re
from pathlib import PurePosixPath

from imports24 import guard
from music_audio import Review, norm
from music_batch import check_window
from music_lidarr import positive
from third_party.importarr.importarr.triage import classify_candidates
from third_party.imports.lidarr_api import artist_key, split_candidates


def folder_album_hint(folder_title: str, artist_name: str) -> str:
    """Lidarr Cleaner loose_tracks.py."""
    akey = artist_key(artist_name)
    if akey:
        for cand_artist, cand_album in split_candidates(folder_title):
            if artist_key(cand_artist) == akey:
                return cand_album
    return ""


REJECTIONS = (
    ("has missing tracks", "Album enthält Lücken"),
    ("track not recognized", "Titel nicht erkannt"),
    ("track match", "Unsichere Titelzuordnung"),
    ("album match", "Unsichere Albumzuordnung"),
    ("unable to parse", "Name nicht lesbar"),
    ("unknown artist", "Unbekannter Künstler"),
    ("unknown album", "Unbekanntes Album"),
    ("unable to identify", "Zuordnung fehlt"),
    ("already exists", "Ziel bereits vorhanden"),
    ("existing file", "Vorhandene Datei"),
    ("quality", "Qualitätskonflikt"),
    ("empty file", "Leere Datei"),
    ("different artist", "Abweichender Künstler"),
    ("multiple", "Mehrdeutige Zuordnung"),
    ("track count", "Abweichende Titelanzahl"),
    ("unmapped", "Fehlende Titelzuordnung"),
    ("release", "Abweichende Ausgabe"),
)


def reasons(item):
    """AI Import resolver._handle_item. Replace arbitrary server text with local labels."""
    lidarr_rejections = [
        r.get("reason") for r in item.get("rejections") or [] if isinstance(r, dict) and r.get("reason")
    ]
    return list(
        dict.fromkeys(
            next((label for term, label in REJECTIONS if term in norm(reason)), "Sonstiger Lidarr-Einwand")
            for reason in lidarr_rejections
        )
    )[:6]


def same_position(t, tags):
    def number(x):
        match = re.fullmatch(r"0*([1-9]\d*)(?:/\d+)?", str(x))
        return match.group(1) if match else None

    return all(
        number(tags.get(key)) and number(tags[key]) == number(t.get(field))
        for key, field in [("discnumber", "mediumNumber"), ("tracknumber", "trackNumber")]
    )


def unique(records, why):
    if len(records) != 1:
        raise Review(why)
    return records[0]


def strict_target(db, api, ctx, row):
    """Find a vacant track using exact tags. No title-only matches or cross-edition upgrades."""
    from library47_services import artist_rows
    if db.config.get("imports24",{}).get("expanded"):
        from imports25_resolution import resolve
        return resolve(db,api,ctx,row)
    tags = row["proof"]["tags"]
    if not all(norm(tags.get(k)) for k in ("artist", "album", "title", "discnumber", "tracknumber")):
        raise Review("Für die Tag-Automatik fehlen Künstler, Album, Titel, Disc oder Titelnr.")
    source = (row.get("batch") or {}).get("file", {})
    if any(guard(db.config, source.get(k)) for k in ("path", "folder")):
        raise Review("Eingangsordner ist geschützt.")
    check_window(ctx)
    artist = unique(
        [a for a in artist_rows(api) if norm(a.get("artistName")) == norm(tags["artist"])],
        "Künstler fehlt oder ist nicht eindeutig.",
    )
    if set(db.config["protected_tags"]) & set(artist.get("tags") or []):
        raise Review("Geschützter Künstler.")
    aid = positive(artist["id"])
    check_window(ctx)
    albums = api.get("album", artistId=aid)
    album = unique(
        [a for a in albums if a.get("artistId") == aid and norm(a.get("title")) == norm(tags["album"])],
        "Kein eindeutiges Album für diesen Künstler.",
    )
    album_id = positive(album["id"])
    check_window(ctx)
    album, release, tracks, _ = api.album(dict(artistId=aid, albumId=album_id))
    if (
        norm(album.get("title")) != norm(tags["album"])
        or not release.get("foreignReleaseId")
        or not album.get("foreignAlbumId")
    ):
        raise Review("Album geändert oder Ausgabe unbekannt.")
    track = unique([t for t in tracks if same_position(t, tags)], "Keine eindeutige Titelposition.")
    if (
        norm(track.get("title")) != norm(tags["title"])
        or track.get("hasFile") is not False
        or track.get("trackFileId")
        or track.get("artistId", aid) != aid
        or track.get("albumReleaseId", release["id"]) != release["id"]
    ):
        raise Review("Titel belegt oder abweichende Zuordnung.")
    duration = row["proof"]["samples"] / row["proof"]["rate"] * 1000
    if not track.get("duration") or abs(track["duration"] - duration) > db.config["tolerance_ms"]:
        raise Review("Laufzeit weicht ab.")
    ids = {
        "musicbrainz_albumid": release.get("foreignReleaseId"),
        "musicbrainz_trackid": track.get("foreignRecordingId"),
        "musicbrainz_releasetrackid": track.get("foreignTrackId"),
    }
    if any(not uid or tags.get(k) and tags[k] != uid for k, uid in ids.items()):
        raise Review("Widersprüchliche oder unvollständige Aufnahme-IDs.")
    if any(
        t.get("id") != track["id"]
        and (
            t.get("foreignTrackId") == track["foreignTrackId"]
            or t.get("foreignRecordingId") == track["foreignRecordingId"]
        )
        for t in tracks
    ):
        raise Review("Mehrere Positionen für dieselbe Aufnahme.")
    return dict(artist=aid, album=album_id, track=positive(track["id"])), ids


def remap(api, f, artist_id, album_id, release_id):
    """Lidarr Cleaner lidarr_api.remap_files and Importarr update_manual_import.

    Restrict the original query to one confirmed independent work copy. The
    response must match the same identity and path and passes propose() again.
    """
    if (
        type(f.get("id")) is not int
        or f.get("additionalFile")
        or f.get("downloadId")
        or classify_candidates([f]).cls == "env"
    ):
        raise Review("Keine sichere Neuberechnung dieser Arbeitskopie möglich.")
    body = [
        {
            "id": f.get("id"),
            "path": f.get("path"),
            "name": PurePosixPath(f["path"]).name,
            "artistId": artist_id,
            "albumId": album_id,
            "albumReleaseId": release_id,
            "quality": f.get("quality"),
            "releaseGroup": f.get("releaseGroup"),
            "indexerFlags": f.get("indexerFlags", 0),
            "downloadId": None,
            "additionalFile": False,
            "replaceExistingFiles": False,
            "disableReleaseSwitching": True,
        }
    ]
    data = api.call("manualimport", data=body)
    if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], dict):
        raise Review("Keine eindeutige Antwort zur Neuberechnung.")
    item = data[0]
    if (
        item.get("path") != f["path"]
        or item.get("size") != f["size"]
        or item.get("additionalFile")
        or item.get("downloadId")
        or item.get("id") != f["id"]
        or item.get("quality") != f.get("quality")
    ):
        raise Review("Datei oder Qualität bei Neuberechnung geändert.")
    return item


def same_library_file(api, file, candidate):
    """Importarr takeout._skip_reason, matching exact IDs and absolute POSIX paths only."""
    track_ids = [t.get("id") for t in candidate.get("tracks") or []]
    track_ids = [tid for tid in track_ids if type(tid) is int and tid > 0]
    if len(track_ids) != 1:
        return False
    existing = api.get(f"track/{track_ids[0]}")
    if not isinstance(existing, dict) or existing.get("id") != track_ids[0] or not existing.get("hasFile"):
        return False
    trackfile_id = existing.get("trackFileId")
    if type(trackfile_id) is not int or trackfile_id <= 0:
        return False
    trackfile = api.get(f"trackfile/{trackfile_id}")
    path = trackfile.get("path") if isinstance(trackfile, dict) else None
    return bool(path and path == file and trackfile.get("id") == trackfile_id)


def report(db, name):
    """Importarr takeout._format_report adapted to asynchronous per-input snapshots."""
    from music_audio import digest
    from music_batch import profile_revision

    profile = db.get("inputs", {}).get(name)
    if not profile:
        raise Review("Eingang unbekannt.")
    scope = digest(db.config)
    revision = profile_revision(profile)

    def eligible(task):
        return (
            task.get("source") == "download"
            and task.get("channel") == name
            and task.get("revision") == revision
            and task.get("config") == scope
        )

    rows = {}
    for task in db.get("batch", []):
        if eligible(task):
            rows[task["id"]] = dict(
                name=task["file"]["path"],
                state=task["state"],
                reason=task.get("reason", ""),
                size=task["file"]["stamp"][2],
            )
    for (key,) in db.db.execute("SELECT k FROM meta WHERE k LIKE 'audio-entry:%' LIMIT 250"):
        row = db.get(key)
        task = row.get("batch") or {}
        if eligible(task) and not row.get("derived"):
            job = db.job(row["job"]) if row.get("job") else None
            rows[task["id"]] = dict(
                name=task["file"]["path"],
                size=row["size"],
                state=job["status"] if job else row["status"],
                reason=job.get("reason", "") if job else row.get("auto_reason", ""),
            )
    return dict(name=name, bytes=sum(r["size"] for r in rows.values()), rows=list(rows.values()))
