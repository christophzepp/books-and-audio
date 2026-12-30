"""Album and recording resolution from Lidarr Cleaner (artist_index, album_by_mbid,
loose_tracks.one_track_album and verify), Importarr takeout._skip_reason and
agent.update_manual_import/commit_import. Native execution retains the original
until a new target file and history have both been positively identified.
"""

import re
from pathlib import PurePosixPath

from imports24 import guard
from music_audio import Review, digest, norm
from music_batch import check_window
from music_lidarr import positive
from third_party.imports import loose_tracks
from third_party.imports.rules import SCORE_PATTERN

KEYS = {
    "musicbrainz_albumid": "foreignReleaseId",
    "musicbrainz_trackid": "foreignRecordingId",
    "musicbrainz_releasetrackid": "foreignTrackId",
}


def ids(release, track):
    return {k: (release if name == "foreignReleaseId" else track).get(name) for k, name in KEYS.items()}


def same_ids(tags, release, track):
    return all(v and tags.get(k) == v for k, v in ids(release, track).items())


def single_track(row, album, release, tracks):
    """Allow a missing title only for a named, one-track edition with matching time."""
    from imports24_matching import folder_album_hint

    source = (row.get("batch") or {}).get("file") or {}
    folder = (
        PurePosixPath(source.get("path") or "").parent.name
        or PurePosixPath(source.get("folder") or "").name
    )
    tags = row["proof"]["tags"]
    hint = folder_album_hint(folder, tags["artist"]) or folder
    if not (
        hint
        and len(tracks) == 1
        and release.get("trackCount") == 1
        and loose_tracks.same_name(hint, album["title"])
    ):
        return False
    return True


def resolve(db, api, ctx, row):
    """A same-name artist is a set. Narrow by exact release or unambiguous discography."""
    from library47_services import artist_rows
    from imports24_matching import folder_album_hint, same_position, unique

    tags = row["proof"]["tags"]
    source = (row.get("batch") or {}).get("file") or {}
    folder = (
        PurePosixPath(source.get("path") or "").parent.name
        or PurePosixPath(source.get("folder") or "").name
    )
    artist_name = tags.get("artist") or tags.get("albumartist")
    if not artist_name or any(guard(db.config, source.get(k)) for k in ("path", "folder")):
        raise Review("Künstler fehlt oder Eingang ist geschützt.")
    hint = folder_album_hint(folder, artist_name) or folder
    album_name = tags.get("album") or hint
    if not album_name and not tags.get("musicbrainz_albumid"):
        raise Review("Keine belegte Ausgabe, kein Albumtag oder Albumordner.")
    check_window(ctx)
    pool = [a for a in artist_rows(api) if norm(a.get("artistName")) == norm(artist_name)]
    if not 1 <= len(pool) <= 8:
        raise Review("Künstler nicht vorhanden oder zu viele gleichnamige Einträge.")
    pairs = []
    for artist in pool:
        aid = positive(artist["id"])
        check_window(ctx)
        for album in api.get("album", artistId=aid):
            if album.get("artistId") != aid:
                raise Review("Unvollständige Diskografie oder Künstler geändert.")
            if tags.get("album"):
                if norm(album.get("title")) != norm(tags["album"]):
                    continue
            elif not tags.get("musicbrainz_albumid") and not loose_tracks.same_name(
                hint, album.get("title", "")
            ):
                continue
            candidates = album.get("releases") or []
            if (
                tags.get("musicbrainz_albumid")
                and candidates
                and not any(r.get("foreignReleaseId") == tags["musicbrainz_albumid"] for r in candidates)
            ):
                continue
            pairs.append((artist, album))
    if not pairs or len(pairs) > 12:
        raise Review("Kein Album oder zu viele nicht unterscheidbare Ausgaben.")
    matches = []
    for artist, record in pairs:
        aid, album_id = positive(artist["id"]), positive(record["id"])
        check_window(ctx)
        album, release, tracks, _ = api.album(dict(artistId=aid, albumId=album_id))
        if (
            album.get("artistId") != aid
            or album.get("id") != album_id
            or not album.get("foreignAlbumId")
            or norm(record.get("title")) != norm(album.get("title"))
        ):
            raise Review("Geänderte Albumausgabe.")
        if (
            tags.get("musicbrainz_albumid")
            and release.get("foreignReleaseId") != tags["musicbrainz_albumid"]
        ):
            continue
        lone = single_track(row, album, release, tracks)
        for track in tracks:
            target = ids(release, track)
            if not all(target.values()) or any(tags.get(k) and tags[k] != v for k, v in target.items()):
                continue
            recorded = bool(tags.get("musicbrainz_releasetrackid") or tags.get("musicbrainz_trackid"))
            if not (same_position(track, tags) or recorded or lone):
                continue
            if norm(tags.get("title")) != norm(track.get("title")) if tags.get("title") else not lone:
                continue
            if (
                not track.get("duration")
                or abs(row["proof"]["samples"] * 1000 / row["proof"]["rate"] - track["duration"])
                > db.config["tolerance_ms"]
            ):
                continue
            if (
                track.get("albumReleaseId", release["id"]) != release["id"]
                or track.get("artistId", aid) != aid
            ):
                raise Review("Künstler oder Ausgabe des Titels widerspricht der Zuordnung.")
            if any(
                other.get("id") != track["id"]
                and any(other.get(f) == track.get(f) for f in ("foreignTrackId", "foreignRecordingId"))
                for other in tracks
            ):
                raise Review("Mehrfache Aufnahme innerhalb der Ausgabe.")
            matches.append((artist, album_id, track, target))
    artist, album_id, track, target = unique(
        matches, "Zuordnung über Ausgaben und Künstler nicht eindeutig."
    )
    if (
        set(db.config["protected_tags"]) & set(artist.get("tags") or [])
        or track.get("hasFile") is not False
        or track.get("trackFileId")
    ):
        raise Review("Geschützter Künstler oder bereits belegte Aufnahme.")
    return dict(artist=artist["id"], album=album_id, track=positive(track["id"])), target


def soft_match(db, row, choice, track, release):
    """Only numeric track-score objections may be reconsidered. All IDs must match."""
    threshold = db.config.get("imports24", {}).get("loose_score", 0)
    if not threshold or not same_ids(row["proof"]["tags"], release, track):
        return False
    scores = []
    for entry in choice.get("rejections") or []:
        reason = str(entry.get("reason", "")) if isinstance(entry, dict) else ""
        pattern = SCORE_PATTERN.search(reason)
        if not pattern or not re.fullmatch(
            r"(?:[a-z ]{0,30})track match (?:is )?not close enough:?\s*\d+(?:\.\d+)?\s*%\s*vs\.?\s*\d+(?:\.\d+)?\s*%\.?",
            reason,
            re.I,
        ):
            return False
        scores.append(float(pattern.group(1)))
    return bool(scores and all(threshold <= n <= 100 for n in scores))


def existing(api, file, tracks):
    """Require the very same absolute path and an actual track file record."""
    if not file or not PurePosixPath(file).is_absolute():
        return False
    for tid in {t.get("trackFileId") for t in tracks if t.get("hasFile") and t.get("trackFileId")}:
        remote = api.get("trackfile/" + str(positive(tid)))
        if remote.get("id") == tid and remote.get("path") == file:
            return True
    return False


def prevent_duplicate(db, api, row, track, artist):
    """Per artist across all catalog editions, plus cross-artist Books & Audio receipts."""
    if not db.config.get("imports24", {}).get("recordings"):
        return
    batch = row.get("batch") or {}
    profile = db.get("inputs", {}).get(batch.get("channel"), {})
    if profile.get("kind") != "takeout" or batch.get("source") != "download":
        return
    rid, tid = track.get("foreignRecordingId"), track.get("foreignTrackId")
    if not rid or not tid:
        raise Review("Aufnahme- oder Titel-ID fehlt.")
    catalog = api.get("track", artistId=artist["id"])
    if not isinstance(catalog, list) or not any(t.get("id") == track["id"] for t in catalog):
        raise Review("Künstlerkatalog für Dublettenprüfung unvollständig.")
    if any(
        (t.get("foreignTrackId") == tid or t.get("foreignRecordingId") == rid)
        and (t.get("hasFile") or t.get("trackFileId"))
        for t in catalog
    ):
        raise Review("Die Aufnahme ist in einer anderen Ausgabe vorhanden.")
    if db.db.execute(
        """SELECT 1 FROM jobs AS j, json_each(j.data, '$.plan.actions') AS a
        WHERE j.status IN ('sending','sent','verified','uncertain')
        AND json_extract(j.data,'$.config')=?
        AND (json_extract(a.value,'$.tags.musicbrainz_trackid')=?
        OR json_extract(a.value,'$.tags.musicbrainz_releasetrackid')=?) LIMIT 1""",
        (digest(db.config), rid, tid),
    ).fetchone():
        raise Review("Ein vorheriger Auftrag belegt dieselbe Aufnahme. Verlauf prüfen.")


def correct(db, api, ctx, copy, params):
    """Correct numbers only on a second working copy. Never replace IDs on an AI guess."""
    import music_batch

    if not db.config.get("imports24", {}).get("agent_fix"):
        return copy
    check_window(ctx)
    artist = api.get("artist/" + str(positive(params["artist"])))
    if artist.get("id") != params["artist"] or set(artist.get("tags") or []) & set(
        db.config["protected_tags"]
    ):
        raise Review("Geschützter oder geänderter Künstler.")
    album, release, tracks, _ = api.album(dict(artistId=params["artist"], albumId=params["album"]))
    track = next((x for x in tracks if x["id"] == params["track"]), None)
    tags = copy["proof"]["tags"]
    if (
        not track
        or track.get("hasFile") is not False
        or track.get("trackFileId")
        or not same_ids(tags, release, track)
        or norm(tags.get("title")) != norm(track["title"])
        or norm(tags.get("artist")) != norm(artist["artistName"])
        or tags.get("album")
        and norm(tags["album"]) != norm(album["title"])
    ):
        return copy
    changes = dict(
        ids=[copy["id"]],
        artist=params["artist"],
        album=params["album"],
        track=track["id"],
        edition=release["id"],
        release_mbid=release["foreignReleaseId"],
    )
    desired = music_batch.desired(db, api, copy, changes)
    if not desired:
        return copy
    if any(
        k not in {"tracknumber", "discnumber"} and tags.get(k) and norm(v) != norm(tags.get(k))
        for k, v in desired.items()
    ):
        raise Review("Nur unstrittige Titelnummern und fehlende Tags sind automatisch korrigierbar.")
    p = music_batch.proposal(db, api, ctx, changes)
    check_window(ctx)
    changed = music_batch.apply(db, api, ctx, dict(changes, revision=p["revision"]))
    result = db.get("audio-entry:" + changed["derived"][0])
    if not result or result.get("parent") != copy["id"] or result["proof"]["pcm"] != copy["proof"]["pcm"]:
        raise Review("Nachweis der Korrektur unvollständig.")
    return result
