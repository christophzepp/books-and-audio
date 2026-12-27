"""Guarded in-process implementation of Importarr update_manual_import and
commit_import plus Lidarr AI Import's resolver. Original releases, recordings
and source files are never replaced when a work copy is re-assigned.
"""

import secrets
import time

import music_batch
import music_metadata as meta
from imports25_resolution import ids
from music_audio import Review, digest
from music_batch import check_window
from music_lidarr import positive

PREVIEW = "imports25.assignment"
LOG = "imports25.assignment_log"


def artist_info(db, api, ctx, key):
    check_window(ctx)
    artist = api.get("artist/" + str(positive(key)))
    if (
        artist.get("id") != key
        or not artist.get("artistName")
        or set(artist.get("tags", [])) & set(db.config["protected_tags"])
    ):
        raise Review("Geschützter oder unbekannter Künstler.")
    return artist


def albums(db, api, ctx, key):
    artist = artist_info(db, api, ctx, key)
    out = []
    for album in api.get("album", artistId=key):
        if album.get("artistId") != key:
            raise Review("Künstlerzuordnung hat sich geändert.")
        label = str(album.get("title", ""))[:200]
        active = [r for r in album.get("releases") or [] if r.get("monitored") is True]
        out.append(
            dict(
                id=positive(album["id"]),
                title=label,
                year=str(album.get("releaseDate") or "")[:4],
                edition=active[0].get("id") if len(active) == 1 else None,
            )
        )
    if len(out) > 2000:
        raise Review("Diskografie für diese Auswahl zu groß.")
    return dict(
        artist=artist["artistName"], albums=sorted(out, key=lambda a: (a["title"], a["year"], a["id"]))
    )


def confirm_source(db, api, ctx, key):
    row = db.get("audio-entry:" + key)
    if (
        not row
        or row.get("parent")
        or row.get("derived")
        or row.get("source") == "library"
        or row.get("ext") not in (".mp3", ".flac")
    ):
        raise Review("Unbearbeitete MP3- oder FLAC-Kopie aus dem Eingang erforderlich.")
    check_window(ctx)
    music_batch.verify_row(db, api, ctx, row)
    return row


def target(db, api, ctx, ref):
    row = confirm_source(db, api, ctx, ref["id"])
    artist = artist_info(db, api, ctx, ref["artist"])
    album, release, tracks, files = api.album(dict(artistId=ref["artist"], albumId=positive(ref["album"])))
    if (
        album.get("artistId") != artist["id"]
        or album.get("id") != ref["album"]
        or not release.get("foreignReleaseId")
        or len({t.get("id") for t in tracks}) != len(tracks)
    ):
        raise Review("Keine eindeutige Ausgabe.")
    return row, artist, album, release, tracks


def choices(db, api, ctx, p):
    row, artist, album, release, tracks = target(db, api, ctx, p)
    src = row["proof"]["tags"]
    length = 1000 * row["proof"]["samples"] / row["proof"]["rate"]
    results = []
    for track in tracks:
        delta = round(track["duration"] - length) if track.get("duration") else None
        same = bool(
            src.get("musicbrainz_trackid") and src["musicbrainz_trackid"] == track.get("foreignRecordingId")
        )
        conflict = bool(src.get("musicbrainz_trackid") and not same)
        restrictions = []
        if track.get("hasFile") is not False or track.get("trackFileId"):
            restrictions.append("belegt")
        if conflict:
            restrictions.append("andere Aufnahme")
        if delta is None or abs(track["duration"] - length) > db.config["tolerance_ms"]:
            restrictions.append("Laufzeit")
        if not all(ids(release, track).values()):
            restrictions.append("IDs unvollständig")
        results.append(
            dict(
                id=positive(track["id"]),
                disc=track["mediumNumber"],
                number=track["trackNumber"],
                title=track["title"],
                same=same,
                reasons=restrictions,
                delta=delta,
            )
        )
    return dict(
        artist=artist["artistName"],
        album=album["title"],
        edition=release["id"],
        mbid=release["foreignReleaseId"],
        tracks=results,
        source=src,
        source_name=row["name"],
    )


def assignment(db, api, ctx, p):
    row, artist, album, release, tracks = target(db, api, ctx, p)
    track = next((t for t in tracks if t["id"] == positive(p["track"])), None)
    if (
        not track
        or p.get("edition") != release["id"]
        or p.get("mbid") != release["foreignReleaseId"]
        or track.get("albumReleaseId", release["id"]) != release["id"]
        or track.get("trackFileId")
        or track.get("hasFile") is not False
        or not all(ids(release, track).values())
        or not track.get("duration")
    ):
        raise Review("Ziel geändert, belegt oder nicht vollständig bestätigt.")
    source = row["proof"]["tags"]
    destination = ids(release, track)
    if (
        source.get("musicbrainz_trackid")
        and source["musicbrainz_trackid"] != destination["musicbrainz_trackid"]
    ):
        raise Review("Abweichende Aufnahme. Keine Änderung.")
    switch = any(source.get(k) and source.get(k) != v for k, v in destination.items())
    if switch and (
        not source.get("musicbrainz_trackid")
        or not source.get("musicbrainz_albumid")
        or not source.get("musicbrainz_releasetrackid")
        or source["musicbrainz_albumid"] == destination["musicbrainz_albumid"]
    ):
        raise Review("Nur dieselbe belegte Aufnahme einer anderen Ausgabe zulässig.")
    from imports23 import filter_reason

    problem = filter_reason(db.config, artist, album, [track["title"], row["name"]], len(tracks))
    if problem:
        raise Review(problem)
    # Constructed here; arbitrary API parameters can never authorize a mismatched recording.
    body = dict(
        ids=[row["id"]],
        artist=artist["id"],
        album=album["id"],
        track=track["id"],
        edition=release["id"],
        release_mbid=release["foreignReleaseId"],
    )
    corrected = music_batch.desired(db, api, row, body, edition_change=switch)
    info = dict(
        scope=digest(db.config),
        source=row["hash"],
        request=body,
        artist=artist["artistName"],
        title=track["title"],
        album=album["title"],
        recording=destination["musicbrainz_trackid"],
        before={k: source.get(k) for k in corrected},
        after=corrected,
        switch=switch,
        name=row["name"],
    )
    return dict(**info, revision=digest(info))


def log(db, info):
    db.put(LOG, [info, *db.get(LOG, [])[:199]])


def queue(db, api, ctx, p):
    item = db.get(PREVIEW, {})
    if (
        not item
        or p.get("ticket") != item.get("ticket")
        or item["expires"] <= time.time()
        or p.get("confirm") is not True
        or not db.config["enabled"]
        or db.pending()
        or not db.config["sole_owner"]
        or not db.config["gate_confirmed"]
        or db.get("tested") != digest(db.config)
    ):
        raise Review("Testimport, Zuständigkeit und Vorschau prüfen.")
    proposal = assignment(db, api, ctx, item["ref"])
    if proposal["revision"] != item["revision"] or proposal["switch"] and p.get("change") is not True:
        raise Review("Neue Vorschau oder gesonderte Zustimmung zum Ausgabewechsel erforderlich.")
    tasks = db.get("batch", [])
    source = item["ref"]["id"]
    if len(tasks) >= 250 or any(
        t.get("proposal", {}).get("id") == source or source in t.get("proposal", {}).get("ids", [])
        for t in tasks
    ):
        raise Review("Arbeitskopie bereits vorgemerkt oder Warteschlange voll.")
    tasks.append(
        dict(
            id=item["revision"],
            source="assign25",
            channel="Titelkorrektur",
            file=dict(path=proposal["name"]),
            state="waiting",
            proposal=dict(item, id=source),
        )
    )
    db.put(PREVIEW, {})
    db.put("batch", tasks)
    return dict(status="waiting")


def run(db, api, ctx, p):
    check_window(ctx)
    item = assignment(db, api, ctx, p["ref"])
    if (
        item["revision"] != p["revision"]
        or db.get("tested") != digest(db.config)
        or db.pending()
        or not db.config["enabled"]
        or not db.config["gate_confirmed"]
        or not db.config["sole_owner"]
    ):
        raise Review("Geänderte Freigabe. Arbeitskopie bleibt unverändert.")
    ref = p["ref"]
    row = confirm_source(db, api, ctx, ref["id"])
    evidence = dict(
        at=int(time.time()), scope=digest(db.config), item=item, original=ref["id"], status="working"
    )
    log(db, evidence)
    try:
        if item["after"]:
            review = music_batch.proposal(db, api, ctx, item["request"], edition_change=item["switch"])
            if review["changes"][0]["after"] != item["after"]:
                raise Review("Vorgesehene Korrektur stimmt nicht mehr überein.")
            changes = music_batch.apply(
                db,
                api,
                ctx,
                dict(item["request"], revision=review["revision"]),
                edition_change=item["switch"],
            )
            evidence["copy"] = changes["derived"][0]
            row = db.get("audio-entry:" + evidence["copy"])
            if row["parent"] != ref["id"] or any(
                row["proof"]["tags"].get(k) != v for k, v in item["after"].items()
            ):
                raise Review("Korrigierte Kopie nicht bestätigt.")
        check_window(ctx)
        proposal = dict(id=row["id"], artist=ref["artist"], album=ref["album"], track=ref["track"])
        preview = meta.propose(db, api, row, proposal)
        if preview["release"] != ref["edition"] or preview["mbid"] != ref["mbid"]:
            raise Review("Ausgabe vor der Übernahme geändert.")
        row["preview"] = proposal["revision"] = preview["revision"]
        meta.store(db, row)
        check_window(ctx)
        sent = meta.submit(db, api, ctx, row, proposal)
        evidence.update(status="sent", job=sent["id"])
    except Exception as exc:
        evidence.update(
            status="review", reason=str(exc)[:240] if isinstance(exc, Review) else "Übergabe prüfen."
        )
        raise
    finally:
        history = db.get(LOG, [])
        history[0] = evidence
        db.put(LOG, history)
        from imports25_results import emit

        emit(
            db,
            ctx,
            kind="Titelkorrektur",
            outcome="Übermittelt" if evidence.get("job") else "Prüfung",
            job=evidence.get("job"),
            title=item["title"],
            selection=item["album"],
            at=evidence["at"],
        )


def handle(db, api, ctx, action, p):
    if action == "sources":
        items = []
        for (key,) in db.db.execute(
            "SELECT k FROM meta WHERE k GLOB 'audio-entry:*' ORDER BY rowid DESC LIMIT 250"
        ):
            item = db.get(key)
            if (
                item.get("status") == "inspected"
                and not item.get("parent")
                and not item.get("derived")
                and item.get("source") != "library"
                and item.get("ext") in (".mp3", ".flac")
            ):
                tags = item["proof"]["tags"]
                items.append(
                    dict(
                        id=item["id"],
                        name=item["name"],
                        artist=tags.get("artist"),
                        album=tags.get("album"),
                        title=tags.get("title"),
                    )
                )
        return dict(items=items)
    if action == "albums":
        return albums(db, api, ctx, p.get("artist"))
    if action == "tracks":
        return choices(db, api, ctx, p)
    if action == "preview":
        ref = {k: p[k] for k in ("id", "artist", "album", "edition", "mbid", "track")}
        result = assignment(db, api, ctx, ref)
        ticket = secrets.token_urlsafe(24)
        db.put(
            PREVIEW,
            dict(ref=ref, revision=result["revision"], ticket=ticket, expires=int(time.time()) + 600),
        )
        return dict(**result, ticket=ticket)
    if action == "apply":
        return queue(db, api, ctx, p)
    if action == "report":
        rows = []
        for row in db.get(LOG, []):
            if row["scope"] != digest(db.config):
                continue
            if row.get("job"):
                job = db.job(row["job"])
                if job:
                    row.update(status=job["status"], reason=job.get("reason", ""))
            rows.append(row)
        return dict(rows=rows)
    raise Review("Unbekannte Aktion für Titelzuordnung.")
