"""Ports of Tubifarry's LastFmRecommendParser, SpotifyPlaylistImport and
ListenBrainz CF recordings. Never automatically add unreviewed artists.
"""

import time

from discovery25_cache import content, directory
from music22 import require_window
from music_audio import Review, digest, norm


def setup(src, mode, p):
    settings = {
        "cache_dir": directory(p.get("cache_dir", "")),
        "skip": p.get("skip", False),
        "per_seed": p.get("per_seed", 0),
        "cache_days": p.get("cache_days", 7),
        "resolve": p.get("resolve", False),
    }
    for k, low, high in [("cache_days", 1, 365), ("per_seed", 0, 10)]:
        if type(settings[k]) is not int or not low <= settings[k] <= high:
            raise Review("Listenlimit oder Cachegültigkeit prüfen")
    if type(settings["skip"]) is not bool or type(settings["resolve"]) is not bool:
        raise Review("Optionen der Abfrage prüfen")
    if settings["per_seed"] and (src != "lastfm" or not mode.startswith("top_") or p["limit"] > 12):
        raise Review("Last.fm-Empfehlungen für bis zu 12 Ausgangstitel, Alben oder Künstler wählen")
    if settings["resolve"] and (src != "listenbrainz" or mode != "recommendations" or p["limit"] > 100):
        raise Review("Nur die ListenBrainz-Empfehlungen können aufgelöst werden")
    return settings


def lastfm(ctx, profile, values, cap):
    from music_discovery import SOURCES, request, text

    token = ctx["unseal"](profile["secret"])
    votes = {}
    initial = set()
    for item in values:
        track = item["kind"] == "track"
        seed = norm(item["artist"]), norm(item["title"]) if track else ""
        if not seed[0] or seed in initial:
            continue
        initial.add(seed)
        require_window(ctx)
        params = {
            "artist": item["artist"],
            "method": "track.getSimilar" if track else "artist.getSimilar",
            "api_key": token,
            "format": "json",
            "limit": cap,
        }
        if track:
            params["track"] = item["title"]
        data = request(
            SOURCES["lastfm"][1] + "/2.0/",
            params,
            {"User-Agent": profile.get("user_agent", "Books-and-Audio/0.1")},
            read_timeout=profile.get("read_timeout", 20),
        )
        entries = (
            (data.get("similartracks") or {}).get("track", [])
            if track
            else (data.get("similarartists") or {}).get("artist", [])
        )
        seen = set()
        for rank, rec in enumerate(entries[:cap]):
            name = text(rec["name"], 240)
            artist = text(rec["artist"]["name"], 160) if track else name
            candidate = norm(artist), norm(name) if track else ""
            if candidate in seen:
                continue
            seen.add(candidate)
            entry = votes.setdefault(
                candidate,
                {
                    "kind": "track" if track else "artist",
                    "title": name,
                    "artist": artist,
                    "ref": str(rec.get("mbid") or "")[:128],
                    "album": "",
                    "best_rank": rank + 1,
                    "votes": 0,
                },
            )
            entry["votes"] += 1
            entry["best_rank"] = min(entry["best_rank"], rank + 1)
    return sorted(
        (entry for key, entry in votes.items() if key not in initial),
        key=lambda v: (-v["votes"], v["best_rank"], norm(v["title"])),
    )


def recordings(db, ctx, values):
    from music_discovery import MBID, request, text
    from music_sources22 import MB, UA

    # One request per MusicBrainz slot, up to 100 matches by recording ID.
    ids = [x["ref"] for x in values if x["kind"] == "recording" and MBID.fullmatch(x["ref"])]
    if not ids:
        return []
    if time.time() - db.get("mbLast", 0) < 1.1:
        raise Review("MusicBrainz kurz warten lassen")
    require_window(ctx)
    db.put("mbLast", time.time())
    data = request(
        MB + "/ws/2/recording",
        {"query": " OR ".join("rid:" + i for i in ids), "fmt": "json", "limit": 100},
        {"User-Agent": UA, "Accept": "application/json"},
    )
    rows = {}
    for item in data["recordings"][:100]:
        if item["id"] not in ids or not item.get("artist-credit"):
            continue
        artist = "".join(x["name"] + (x.get("joinphrase") or "") for x in item["artist-credit"])
        albums = {r["title"] for r in item.get("releases", []) if r.get("title")}
        rows[item["id"]] = {
            "kind": "track",
            "title": text(item["title"], 240),
            "artist": text(artist, 160),
            "album": text(albums.pop(), 240) if len(albums) == 1 else "",
            "ref": item["id"],
        }
    return [rows.get(entry["ref"], entry) for entry in values]


def cached(db, ctx, row):
    if not row.get("skip"):
        return False
    folder = row.get("cache_dir")
    stamp = row.get("cache_at", 0)
    if folder:
        entry = content(ctx, folder, cache_id(row))
        if digest(entry) != row.get("cache_hash"):
            return False
        stamp = entry["at"]
        row["latest"] = entry["rows"]
    if stamp and 0 <= time.time() - stamp < row.get("cache_days", 7) * 86400:
        row["status"] = "Bekannte Liste übersprungen"
        return True
    return False


def cache_id(row):
    return "list-" + digest([row[k] for k in ("scope", "mode", "source", "query", "period")])[:32]


def store(ctx, row):
    row["cache_at"] = int(time.time())
    if row.get("cache_dir"):
        entry = {"at": row["cache_at"], "rows": row["latest"]}
        content(ctx, row["cache_dir"], cache_id(row), entry)
        row["cache_hash"] = digest(entry)
        row["latest_count"] = len(row["latest"])


def latest(ctx, row):
    if row.get("cache_dir") and row.get("cache_hash"):
        entry = content(ctx, row["cache_dir"], cache_id(row))
        if digest(entry) != row["cache_hash"]:
            raise Review("Listenstand fehlt oder wurde verändert. Erneut abrufen.")
        row["latest"] = entry["rows"]
    return row["latest"]


def freeze(row):
    if row.get("cache_dir") and row.get("cache_hash"):
        row["latest"] = []
