"""Takeout same-edition FLAC upgrades. Adapted from depau/importarr f78ad402
importarr/agent.py _folder_commit_file, _folder_existing_track and commit_import.
GPL-3.0, see third_party/importarr/LICENSE. The local worker additionally verifies
two independent audio copies, every release ID, the quality policy and receipt.
"""

import os
import secrets
import time
from pathlib import Path, PurePosixPath

from imports24 import guard
from music_audio import (
    Review,
    copy_checked,
    digest,
    edit_copy,
    norm,
    opened,
    relative,
    sha256_file,
    stamp,
    verify_copy,
)
from music_batch import automatic_allowed, check_window, profile_revision, validate
from music_lidarr import command, compare_audio, positive, upgrade
from music_recovery import album_open, begin_work, cleanup_failed, remember


def enabled(db, row):
    cfg = db.config
    task = row.get("batch") or {}
    entry = db.get("inputs", {}).get(task.get("channel"), {})
    return bool(
        cfg.get("imports24", {}).get("takeout_flac")
        and cfg["upgrades"]
        and row.get("ext") == ".flac"
        and "flac" in cfg["formats"]
        and entry.get("kind") == "takeout"
        and entry.get("enabled")
        and entry.get("auto")
        and entry.get("owner")
        and task.get("source") == "download"
        and task.get("revision") == profile_revision(entry)
        and row.get("source") == "download"
        and not row.get("parent")
        and not row.get("derived")
        and row.get("status") == "inspected"
        and not row.get("job")
        and not row.get("preview")
        and cfg["enabled"]
        and cfg["sole_owner"]
        and cfg["gate_confirmed"]
        and db.get("auto")
        and automatic_allowed(db)
        and db.get("tested") == digest(cfg)
        and not db.pending()
    )


def _folder_commit_file(candidate: dict):
    artist = candidate.get("artist") or {}
    album = candidate.get("album") or {}
    tracks = [track.get("id") for track in candidate.get("tracks") or []]
    ids = (artist.get("id"), album.get("id"), candidate.get("albumReleaseId"))
    if (
        any(type(value) is not int or value <= 0 for value in ids)
        or len(tracks) != 1
        or any(type(value) is not int or value <= 0 for value in tracks)
        or candidate.get("additionalFile")
        or candidate.get("downloadId")
    ):
        raise Review("Lidarr-Zuordnung für die Verbesserung unvollständig.")
    if any(
        not isinstance(rejection, dict)
        or not isinstance(rejection.get("reason"), str)
        or not (
            rejection["reason"].strip().casefold() == "has missing tracks"
            or rejection["reason"]
            .strip()
            .casefold()
            .startswith("not an upgrade for existing track file(s)")
        )
        for rejection in candidate.get("rejections") or []
    ):
        raise Review("Lidarr meldet weitere Einwände.")
    if norm((candidate.get("quality") or {}).get("quality", {}).get("name")) not in ("flac", "flac 24bit"):
        raise Review("Lidarr bestätigt kein FLAC-Format.")
    return {
        "path": candidate["path"],
        "artistId": artist["id"],
        "albumId": album["id"],
        "albumReleaseId": candidate["albumReleaseId"],
        "trackIds": tracks,
        "quality": candidate["quality"],
    }


def _folder_existing_track(api, file, track, tracks, files):
    """Album tracks and the active edition must both point at precisely one existing MP3."""
    if track.get("albumId") != file["albumId"] or type(track.get("hasFile")) is not bool:
        raise Review("Belegung der Titelposition unklar.")
    album_tracks = api.get("track", albumId=file["albumId"])
    if not isinstance(album_tracks, list) or any(type(t.get("hasFile")) is not bool for t in album_tracks):
        raise Review("Belegung des Albums nicht verifizierbar.")
    matching = [t for t in album_tracks if t.get("id") == track["id"]]
    if (
        len(matching) != 1
        or matching[0].get("foreignTrackId") != track.get("foreignTrackId")
        or matching[0].get("foreignRecordingId") != track.get("foreignRecordingId")
        or matching[0]["hasFile"] != track["hasFile"]
        or matching[0].get("trackFileId") != track.get("trackFileId")
    ):
        raise Review("Titel und Album melden unterschiedliche Belegungen.")
    trackfile_id = positive(track["trackFileId"])
    for group in (tracks, album_tracks):
        if (
            sum(t.get("trackFileId") == trackfile_id for t in group) != 1
            or sum(t.get("foreignRecordingId") == track.get("foreignRecordingId") for t in group) != 1
        ):
            raise Review("Mehrfachzuordnung im Album. Quelle und Ziel bleiben erhalten.")
    existing = [f for f in files if f.get("id") == trackfile_id]
    if len(existing) != 1:
        raise Review("Bisherige Datei nicht eindeutig.")
    old = existing[0]
    path = old.get("path")
    if (
        not isinstance(path, str)
        or old.get("albumId") != file["albumId"]
        or not path.lower().endswith(".mp3")
        or old.get("artistId", file["artistId"]) != file["artistId"]
        or not norm((old.get("quality") or {}).get("quality", {}).get("name")).startswith("mp3")
        or old.get("albumReleaseId", file["albumReleaseId"]) != file["albumReleaseId"]
        or path == file["path"]
        or sum(f.get("path") == path for f in files) != 1
    ):
        raise Review("Nur eine bestätigte MP3 derselben Ausgabe ist für den FLAC-Wechsel geeignet.")
    return old


def plan(db, api, ctx, row):
    from imports23 import filter_reason

    cfg = db.config
    if not enabled(db, row):
        raise Review("Für eine Verbesserung fehlen Freigaben.")
    check_window(ctx)
    from music_metadata import relative_entry
    folder = PurePosixPath(cfg["stage"]) / relative_entry(row)
    path = str(folder / "source.flac")
    candidates = [
        f
        for f in api.get(
            "manualimport", folder=str(folder), filterExistingFiles="false", replaceExistingFiles="false"
        )
        if f.get("path") == path
    ]
    if len(candidates) != 1 or candidates[0].get("size") != row["size"]:
        raise Review("Keine eindeutige FLAC-Kopie in Lidarr.")
    candidate = candidates[0]
    file = _folder_commit_file(candidate)
    album_open(db, file["albumId"])
    check_window(ctx)
    album, release, tracks, files = api.album(file)
    if release["id"] != file["albumReleaseId"] or not album.get("foreignAlbumId"):
        raise Review("Andere oder unklare Albumfassung.")
    track = next((i for i in tracks if i["id"] == file["trackIds"][0]), None)
    if (
        not track
        or track.get("artistId", file["artistId"]) != file["artistId"]
        or track.get("albumReleaseId", release["id"]) != release["id"]
    ):
        raise Review("Trackposition weicht von der freigegebenen Ausgabe ab.")
    if track.get("hasFile") is False and not track.get("trackFileId"):
        return None
    if album.get("monitored", True) is not True:
        raise Review("Album ist nicht überwacht.")
    if norm(file["quality"]["quality"]["name"]) == "flac 24bit" and row["proof"]["bits"] < 24:
        raise Review("Die angekündigte Auflösung ist in der FLAC-Kopie nicht belegt.")
    if cfg["imports24"].get("whole_upgrades") and len(tracks) != 1:
        raise Review("Einzelverbesserungen für Alben sind deaktiviert.")
    old = _folder_existing_track(api, file, track, tracks, files)
    rel = relative(old["path"], cfg["library"])
    if guard(cfg, old["path"]) or any(
        norm(t) in norm(str(rel) + " " + row["name"] + " " + track["title"]) for t in cfg["exclude"]
    ):
        raise Review("Geschützte Zieldatei oder ausgeschlossener Titel.")
    check_window(ctx)
    artist = api.get("artist/" + str(file["artistId"]))
    if artist.get("monitored", True) is not True:
        raise Review("Künstler ist nicht überwacht.")
    if artist.get("path"):
        relative(artist["path"], cfg["library"])
        relative(old["path"], artist["path"])
    if artist["id"] != file["artistId"] or set(artist.get("tags") or []) & set(cfg["protected_tags"]):
        raise Review("Künstler geschützt oder geändert.")
    profile = api.get("qualityprofile/" + str(positive(artist["qualityProfileId"])))
    if profile.get("id") != artist["qualityProfileId"] or not upgrade(
        profile, old["quality"], file["quality"]
    ):
        raise Review("Das Profil erlaubt keine eindeutige Qualitätsverbesserung.")
    reason = filter_reason(cfg, artist, album, [row["name"], track["title"]], len(tracks))
    if reason:
        raise Review(reason)
    tags = dict(
        title=track["title"],
        artist=artist["artistName"],
        albumartist=artist["artistName"],
        album=album["title"],
        discnumber=str(track["mediumNumber"]),
        tracknumber=track["trackNumber"],
        musicbrainz_albumid=release.get("foreignReleaseId"),
        musicbrainz_trackid=track.get("foreignRecordingId"),
        musicbrainz_releasetrackid=track.get("foreignTrackId"),
    )
    if not all(tags.values()) or not track.get("duration"):
        raise Review("Titel ohne vollständigen Ausgabenachweis.")
    action = dict(
        file="source.flac",
        track=track["id"],
        duration=track["duration"],
        tags=tags,
        quality=file["quality"],
        releaseGroup=candidate.get("releaseGroup") or "",
        indexerFlags=candidate.get("indexerFlags") or 0,
        old_id=old["id"],
        old=old["path"],
        old_size=positive(old["size"]),
        old_quality=old["quality"],
    )
    confirm(action, row["proof"], cfg)
    result = dict(
        artist=artist["artistName"],
        album=album["title"],
        group=album["foreignAlbumId"],
        release=release["id"],
        mbid=release["foreignReleaseId"],
        incoming=[row["name"]],
        actions=[action],
        issues=[],
        missing=[],
        tracks=[],
        takeout_upgrade=True,
        artist_path=artist.get("path"),
        artist_id=artist["id"],
        album_id=album["id"],
    )
    result["revision"] = digest([cfg, result, row["hash"], profile])
    return result


def confirm(action, proof, cfg):
    if any(proof["tags"].get(k) != v for k, v in action["tags"].items() if k.startswith("musicbrainz_")):
        raise Review("Alte und neue Aufnahme müssen alle drei MusicBrainz-IDs eindeutig belegen.")
    compare_audio(action, proof, cfg)


def attempt(db, api, ctx, row):
    """Keep the original MP3 and exact FLAC in separate recoverable work copies."""
    import music_metadata as meta
    from music22 import LIBRARY

    if not enabled(db, row):
        return False
    cfg = db.config
    validate(db, api, ctx, row["batch"])
    proposal = plan(db, api, ctx, row)
    if not proposal:
        return False
    ident = digest(["beets", row["id"]])
    if db.job(ident):
        raise Review("Einzelimport bereits vorgemerkt.")
    check_window(ctx)
    api.check_idle()
    action = proposal["actions"][0]
    src = meta.path_of(row)
    token = secrets.token_hex(16)
    directory = meta.stage() / token
    directory.mkdir(mode=0o750)
    ref = dict(
        albumId=proposal["album_id"],
        artistId=proposal["artist_id"],
        title=row["name"],
        downloadClient="Beets",
        downloadId=row["id"],
    )
    job = dict(
        id=ident,
        work=token,
        config=digest(cfg),
        row=ref,
        plan=proposal,
        trial=False,
        takeout23=dict(channel=row["batch"]["channel"], revision=row["batch"]["revision"]),
    )
    begin_work(job, directory)
    db.save(job, "preparing", "FLAC-Kopie und unabhängige Rücknahmekopie prüfen")
    try:
        path = directory / "source.flac"
        raw = copy_checked(meta.stage(), meta.relative_entry(row) / src.name, path)
        remember(job, path, raw)
        db.save(job, "preparing", job["reason"])
        if raw != row["hash"]:
            raise Review("Arbeitskopie verändert.")
        proof = verify_copy(path)
        confirm(action, proof, cfg)
        check_window(ctx)
        rel = relative(action["old"], cfg["library"])
        with opened(LIBRARY, rel) as fd:
            prior = stamp(os.fstat(fd))
        if prior[2] != action["old_size"] or prior[-1] != 1:
            raise Review("Bestehende MP3 ist verknüpft oder verändert.")
        backup = directory / ("old-" + str(action["old_id"]) + ".mp3")
        sha = copy_checked(LIBRARY, rel, backup, prior, limit=cfg["max_mb"] * 1048576)
        remember(job, backup, sha)
        db.save(job, "preparing", job["reason"])
        before = verify_copy(backup)
        confirm(action, before, cfg)
        if any(before[k] > proof[k] for k in ("rate", "bits", "channels")):
            raise Review("Technische Qualität würde sinken.")
        import discovery25_beets

        changes = edit_copy(
            path, action, cfg, proof, directory, Path(), {},
            writer=discovery25_beets.select(db, proposal['mbid'], raw),
        )
        current = sha256_file(path)
        remember(job, path, current)
        job["backups"] = [dict(old=action["old"], copy=backup.name, hash=sha, stamp=prior)]
        job["evidence"] = [
            dict(
                track=action["track"],
                old=proof["tags"],
                changes=changes,
                original=raw,
                pcm=proof["pcm"],
                copy=current,
                path=path.name,
            )
        ]
        db.save(job, "preparing", job["reason"])
        validate(db, api, ctx, row["batch"])
        api.check_idle()
        refreshed = plan(db, api, ctx, row)
        if not refreshed or refreshed["revision"] != proposal["revision"]:
            raise Review("Ausgabe oder Belegung vor Übergabe verändert.")
        check_window(ctx)
        from music_recovery import files

        files(job)
        with opened(LIBRARY, rel) as fd:
            if stamp(os.fstat(fd)) != prior:
                raise Review("MP3 vor Übergabe verändert.")
        body = command(ref, proposal, [str(PurePosixPath(cfg["stage"]) / token / path.name)])
        import safety50
        safety50.library(db, ctx)
        check_window(ctx)
        if not db.get("auto") or not automatic_allowed(db):
            raise Review("Automatische Übernahme nicht freigegeben")
    except Exception:
        cleanup_failed(job)
        db.save(job, "review", "Qualitätswechsel vor Übermittlung gestoppt. Belege prüfen.")
        raise
    job.update(body=body, sent_at=int(time.time()))
    db.save(job, "sending", "FLAC-Verbesserung mit Rücknahmekopie vorgemerkt")
    row.update(status="sent", job=ident)
    meta.store(db, row)
    response = api.call("command", data=body)
    job["command"] = positive(response["id"])
    db.save(job, "sent", "FLAC übermittelt. Zielbeleg ausstehend.")
    return True


def receipt(cfg, job, release, tracks, files):
    """The new path and exact file bytes must agree with the confirmed transfer."""
    import hashlib

    from music22 import LIBRARY

    plan = job["plan"]
    action = plan["actions"][0]
    track = next((t for t in tracks if t["id"] == action["track"]), None)
    evidence = job["receipt"][str(action["track"])]
    target = next((f for f in files if f["id"] == evidence["id"]), None)
    if (
        not track
        or not target
        or release.get("foreignReleaseId") != plan["mbid"]
        or track.get("foreignRecordingId") != action["tags"]["musicbrainz_trackid"]
        or track.get("foreignTrackId") != action["tags"]["musicbrainz_releasetrackid"]
        or track.get("hasFile") is not True
        or track.get("trackFileId") != evidence["id"]
        or type(evidence["id"]) is not int
        or evidence["id"] <= 0
        or sum(f.get("id") == evidence["id"] for f in files) != 1
        or sum(f.get("path") == evidence["path"] for f in files) != 1
        or target.get("path") != evidence["path"]
        or guard(cfg, evidence["path"])
        or target.get("artistId", plan["artist_id"]) != plan["artist_id"]
        or target.get("albumReleaseId", plan["release"]) != plan["release"]
        or positive(target["quality"]["quality"]["id"]) != positive(action["quality"]["quality"]["id"])
        or target.get("albumId") != plan["album_id"]
        or not target["path"].lower().endswith(".mp3" if job.get("undo_for") else ".flac")
        or sum(t.get("trackFileId") == target["id"] for t in tracks) != 1
    ):
        raise Review("Ausgabe oder Zielbelegung nach FLAC-Wechsel nicht bestätigt.")
    if plan.get("artist_path"):
        relative(target["path"], plan["artist_path"])
    with opened(LIBRARY, relative(target["path"], cfg["library"])) as fd:
        before = stamp(os.fstat(fd))
        with os.fdopen(fd, "rb", closefd=False) as stream:
            checksum = hashlib.file_digest(stream, "sha256").hexdigest()
        if (
            before != stamp(os.fstat(fd))
            or before[-1] != 1
            or before[2] != target.get("size")
            or checksum != job["evidence"][0]["copy"]
        ):
            raise Review("Zieldatei stimmt nicht mit der freigegebenen FLAC-Kopie überein.")
