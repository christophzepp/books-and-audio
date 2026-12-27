"""Artist library reconciliation and related artist playlists, based on
Powarr's qdrant_sync and template playlists. No point is ever deleted.
"""

import uuid

from music22 import require_window
from music_audio import Review, digest
from music_lidarr import origin, request
from third_party.discovery import powarr as engine


def point(mbid):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "books-and-audio:artist:" + mbid))


def namespace(profile):
    return "artist-vectors25:" + digest([origin(profile["url"]), profile["scope"]])


def remember(db, profile, tasks):
    key = namespace(profile)
    ids = set(db.get(key, []))
    db.put(key, sorted(ids | set(tasks)))


def retire(db, ctx, profile, base, headers, rows):
    key = namespace(profile)
    ids = set(db.get(key, []))
    keep = {x.lower() for x in rows}
    old = {point(k): k for k in sorted(k for k in ids if k.lower() not in keep)[:64]}
    if not old:
        return {"retired": 0, "left": 0}
    require_window(ctx)
    current = request(
        base + "/points", {}, headers, data={"ids": list(old), "with_payload": True, "with_vector": False}
    )["result"]
    if not isinstance(current, list):
        raise Review("Ungültige Antwort von Qdrant")
    verified = []
    for item in current:
        rec = item["payload"]
        ident = str(item["id"])
        if (
            ident not in old
            or rec.get("musicbrainz_id") != old[ident]
            or rec.get("managed_by") != "books-and-audio"
        ):
            raise Review("Fremder Datenpunkt in Qdrant. Keine Änderung.")
        if rec.get("is_monitored_lidarr") is not False:
            verified.append(ident)
    if verified:
        require_window(ctx)
        result = request(
            base + "/points/payload",
            {"wait": "true"},
            headers,
            data={
                "payload": {"is_monitored_lidarr": False},
                "filter": {"should": [owner_filter(old[ident]) for ident in verified]},
            },
        )
        if result.get("result", {}).get("status") != "completed":
            raise Review("Status der Künstler in Qdrant prüfen")
    ids -= set(old.values())
    db.put(key, sorted(ids))
    return {"retired": len(verified), "left": sum(k.lower() not in keep for k in ids)}


def neighbours(ctx, profile, rows, name):
    seeds = [
        mbid for artist, _, mbid in rows if engine._norm_artist(artist or "") == engine._norm_artist(name)
    ]
    if len(seeds) != 1 or not seeds[0]:
        raise Review("Ausgangskünstler in Qdrant nicht eindeutig")
    base = origin(profile["url"]) + "/collections/" + profile["scope"] + "/points/query"
    headers = {"Accept": "application/json"}
    if profile.get("secret"):
        headers["api-key"] = ctx["unseal"](profile["secret"])
    require_window(ctx)
    result = request(
        base,
        {},
        headers,
        data={
            "query": point(seeds[0]),
            "limit": 40,
            "with_payload": True,
            "filter": {
                "must": [
                    {"key": "is_monitored_lidarr", "match": {"value": True}},
                    {"key": "managed_by", "match": {"value": "books-and-audio"}},
                ]
            },
        },
    )
    choices = []
    for item in result["result"]["points"][:40]:
        row = item["payload"]
        if (
            row.get("is_monitored_lidarr") is True
            and row.get("managed_by") == "books-and-audio"
            and row.get("musicbrainz_id")
            and str(item["id"]) == point(row["musicbrainz_id"])
        ):
            choices.append({"name": row["artist_name"]})
    return choices


def export(db, ctx, item):
    """Adapted from Powarr backend/app/api/v1/playlists.py export_playlist_m3u."""
    import re

    from music_care import safe

    profile = db.get("discovery", {})["plex"]
    rows = item["rows"]
    refs = ",".join(x["ref"] for x in rows)
    if not re.fullmatch(r"[0-9]+(?:,[0-9]+){0,49}", refs):
        raise Review("Titelauswahl prüfen")
    require_window(ctx)
    headers = {"Accept": "application/json", "X-Plex-Token": ctx["unseal"](profile["secret"])}
    actual = request(origin(profile["url"]) + "/library/metadata/" + refs, {}, headers)["MediaContainer"][
        "Metadata"
    ]
    facts = {str(r["ratingKey"]): r for r in actual if r.get("type") == "track"}
    name = item["config"]["name"]
    out = ["#EXTM3U", "#PLAYLIST:" + " ".join(name.splitlines())]
    missing = 0
    for row in rows:
        rec = facts.get(row["ref"])
        if rec is not None and (
            str(rec.get("librarySectionID")) != profile["scope"]
            or safe(rec["title"]) != row["title"]
            or safe(rec.get("grandparentTitle")) != row["artist"]
            or safe(rec.get("parentTitle")) != row["album"]
        ):
            raise Review("Plex-Zuordnung geändert")
        label = " - ".join(x for x in (row["artist"], row["title"]) if x)
        out.append(f"#EXTINF:-1,{label}".replace("\n", " ").replace("\r", " "))
        paths = {
            p.get("file") for m in (rec or {}).get("Media", []) for p in m.get("Part", []) if p.get("file")
        }
        path = next(iter(paths)) if len(paths) == 1 else ""
        if (
            path.startswith("/")
            and not path.startswith("//")
            and ".." not in path.split("/")
            and not re.search(r"[\x00-\x1f]", path)
        ):
            out.append(path)
        else:
            missing += 1
    safe_name = "".join(c if c.isalnum() else "-" for c in name).strip("-") or "playlist"
    return {"name": safe_name + ".m3u", "content": "\n".join(out) + "\n", "missing": missing}


OWNER = "books-and-audio"


def connection(ctx, profile):
    from music_discovery import SAFE

    if not SAFE.fullmatch(profile.get("scope", "")):
        raise Review("Qdrant-Sammlung für Künstler einrichten")
    headers = {"Accept": "application/json"}
    if profile.get("secret"):
        headers["api-key"] = ctx["unseal"](profile["secret"])
    return origin(profile["url"]) + "/collections/" + profile["scope"], headers


def owns(item, legacy=False):
    """Match only this application's deterministic point namespace."""
    from music_discovery import MBID

    record = item.get("payload") or {}
    if not isinstance(record, dict):
        return False
    mbid = record.get("musicbrainz_id")
    if not isinstance(mbid, str) or not MBID.fullmatch(mbid) or item.get("id") != point(mbid):
        return False
    if "managed_by" in record:
        return record["managed_by"] == OWNER
    return (
        legacy
        and type(record.get("is_monitored_lidarr")) is bool
        and isinstance(record.get("artist_name"), str)
        and bool(record["artist_name"].strip())
        and isinstance(record.get("genres"), list)
    )


def owner_filter(mbid, legacy=False):
    return {
        "must": [
            {"has_id": [point(mbid)]},
            {"key": "musicbrainz_id", "match": {"value": mbid}},
            {"is_empty": {"key": "managed_by"}}
            if legacy
            else {"key": "managed_by", "match": {"value": OWNER}},
        ]
    }


def retrieve(ctx, base, headers, ids, read=request):
    require_window(ctx)
    reply = read(
        base + "/points", {}, headers, data={"ids": list(ids), "with_payload": True, "with_vector": False}
    )["result"]
    if not isinstance(reply, list) or len(reply) > len(ids):
        raise Review("Ergebnisumfang in Qdrant prüfen")
    out = {}
    for item in reply:
        ident = item["id"]
        if ident not in ids or ident in out or not isinstance(item.get("payload"), dict):
            raise Review("Unerwartete Punkte in Qdrant")
        out[ident] = item
    return out


def guarded_upsert(ctx, base, headers, points, read, before=None):
    """Preserve unrelated payload fields and protect concurrent writers (Qdrant 1.16+)."""
    import re

    from music_discovery import SAFE

    prefix, collection = base.rsplit("/collections/", 1)
    if not SAFE.fullmatch(collection):
        raise Review("Sammlung prüfen")
    require_window(ctx)
    version = read(prefix + "/", {}, headers).get("version", "")
    found = re.match(r"^(\d+)\.(\d+)\.", version)
    if not found or tuple(map(int, found.groups())) < (1, 16):
        raise Review("Für bedingte Vektoränderungen wird Qdrant ab 1.16 benötigt.")
    ids = {r["id"] for r in points}
    if before is None:
        before = retrieve(ctx, base, headers, ids, read)
    if not all(owns(item) for item in before.values()):
        raise Review("Fremde oder alte Punktkennung. An dieser Stelle wird nichts überschrieben.")
    new = []
    changes = []
    for item in points:
        previous = before.get(item["id"])
        if previous is None:
            new.append(item)
        else:
            source = previous["payload"]
            item["payload"] = source | item["payload"]
            if "books_audio_genres" in source:
                item["payload"]["genres"] = source.get("genres", item["payload"]["genres"])
            changes.append(item)
    jobs = [{"points": new, "update_mode": "insert_only"}] if new else []
    jobs += [
        {
            "points": [item],
            "update_mode": "update_only",
            "update_filter": owner_filter(item["payload"]["musicbrainz_id"]),
        }
        for item in changes
    ]
    for data in jobs:
        require_window(ctx)
        reply = read(base + "/points", {"wait": "true"}, headers, data=data, method="PUT")
        if reply.get("result", {}).get("status") != "completed":
            raise Review("Ergebnis in Qdrant prüfen")
    actual = retrieve(ctx, base, headers, ids, read)
    if any(actual.get(item["id"], {}).get("payload") != item["payload"] for item in points):
        raise Review("Vektoren wurden nicht eindeutig bestätigt. Qdrant prüfen.")
