"""Manual Qdrant full_sync, adapted from ConniptionFit/Powarr fd876703
backend/app/services/artist_discovery.py run_differential_sync and
backend/app/integrations/musicbrainz.py era_decade. No vector or media edits.
"""

import json
import math
import secrets
import time
from collections import Counter
from typing import Any

import discovery25_vectors as vec
from music22 import require_window
from music_audio import Review, digest
from music_care import safe
from music_discovery import MBID, SAFE, SOURCES
from music_lidarr import origin, request
from third_party.discovery import powarr as engine

STORE = "qdrantFull25"
OPTIONS = ("lastfm", "plex", "era", "legacy", "retire")
LIMIT = 64
WRITE = 12
TTL = 3600

# SP-15 — Last.fm's artist.gettoptags returns freeform user tags with no
# genre/mood distinction (a "genres" list already carries all of them). This
# is a curated keyword set of tags that describe a listening mood/vibe rather
# than a genre, matched case-insensitively against those same already-fetched
# tags — purely a classification of existing data, never a second API call.
# Left as a static list rather than a user-editable map (unlike genre_aliases)
# since these aren't a taxonomy judgment call the way genre equivalence is.
_MOOD_KEYWORDS = {
    "chill",
    "chillout",
    "mellow",
    "relaxing",
    "relax",
    "calm",
    "calming",
    "sad",
    "sadcore",
    "melancholy",
    "melancholic",
    "bittersweet",
    "moody",
    "happy",
    "feel good",
    "feelgood",
    "uplifting",
    "upbeat",
    "energetic",
    "aggressive",
    "angry",
    "dark",
    "dreamy",
    "ethereal",
    "atmospheric",
    "romantic",
    "sensual",
    "party",
    "fun",
    "introspective",
    "nostalgic",
    "hopeful",
    "ambient",
    "soothing",
    "peaceful",
    "intense",
    "epic",
    "dramatic",
    "groovy",
    "driving",
    "motivational",
    "late night",
}


def classify_mood_tags(tags: list[str] | None) -> list[str]:
    """Subset of an artist's Last.fm tags that read as a mood/vibe rather than
    a genre. Pure and cheap — no I/O, safe to recompute every sync cycle."""
    out: list[str] = []
    for t in tags or []:
        s = (t or "").strip()
        if s and s.lower() in _MOOD_KEYWORDS and s not in out:
            out.append(s)
    return out


def era_decade(data: dict[str, Any]) -> str | None:
    """SP-15 — bucket life-span.begin into a decade label ("1990s") for era
    tagging. Distinct from life_span_text() (a display string like "1990-2005")
    — this is a coarse, groupable key an artist's Qdrant point can carry."""
    begin = ((data.get("life-span") or {}).get("begin") or "")[:4]
    if not begin.isdigit():
        return None
    decade = (int(begin) // 10) * 10
    return f"{decade}s"


def schema(db):
    db.db.executescript("""
      CREATE TABLE IF NOT EXISTS qdfacts25(source TEXT,id TEXT,secret TEXT,PRIMARY KEY(source,id)) WITHOUT ROWID;
      CREATE TABLE IF NOT EXISTS qdchanges25(seq INTEGER PRIMARY KEY,secret TEXT);
    """)


def reset(db):
    db.db.execute("DELETE FROM qdfacts25")
    db.db.execute("DELETE FROM qdchanges25")
    db.put(STORE, {})


def artists(db, api, ctx, cfg):
    """Match by MBID only. A protected or ambiguous match is never treated as missing."""
    require_window(ctx)
    source = api.get("artist")
    if not isinstance(source, list) or len(source) > 50000:
        raise Review("Umfang der Lidarr-Antwort prüfen")
    protected = {str(x) for x in db.config["protected_tags"]} | set(cfg["blocked_tags"].split(","))
    result = {}
    for row in source:
        ident = row.get("foreignArtistId")
        if not isinstance(ident, str) or not MBID.fullmatch(ident):
            raise Review("Unvollständige Künstlerkennung in Lidarr")
        ident = ident.lower()
        if ident in result:
            raise Review("Doppelte Künstlerkennung in Lidarr")
        if {str(t) for t in (row.get("tags") or [])} & protected:
            result[ident] = None
            continue
        if type(row.get("monitored")) is not bool:
            raise Review("Überwachungsstatus fehlt in Lidarr")
        artist_name = safe(row.get("artistName"))
        if not artist_name or artist_name == "Ausgeblendet":
            result[ident] = None
            continue
        artist = {
            "monitored": row["monitored"],
            "name": artist_name,
            "genres": genres(row.get("genres") or []),
        }
        stats = row.get("statistics") or {}
        pct = stats.get("percentOfTracks")
        if pct is not None:
            if type(pct) not in (int, float) or not math.isfinite(pct) or pct < 0:
                raise Review("Erfüllungsgrad in Lidarr prüfen")
            artist["fulfillment"] = "complete" if pct >= 100 else ("partial" if pct > 0 else "none")
        result[ident] = artist
    counts = Counter(engine._norm_artist(a["name"]) for a in result.values() if a)
    for a in result.values():
        if a:
            a["unique"] = counts[engine._norm_artist(a["name"])] == 1
    return result


def genres(values):
    if (
        not isinstance(values, list)
        or len(values) > 256
        or any(not isinstance(v, str) or len(v) > 160 or safe(v) == "Ausgeblendet" for v in values)
    ):
        raise Review("Ungültige Genreangaben")
    return list(dict.fromkeys(v.strip() for v in values if v.strip()))


def lastfm(ctx, profile, user):
    if not user or not SAFE.fullmatch(user) or not profile.get("secret"):
        raise Review("Last.fm-Konto und Verbindung zuerst einrichten")
    require_window(ctx)
    top = request(
        SOURCES["lastfm"][1] + "/2.0/",
        {
            "user": user,
            "api_key": ctx["unseal"](profile["secret"]),
            "method": "user.gettopartists",
            "limit": 500,
            "format": "json",
        },
        {"Accept": "application/json"},
    )["topartists"]
    if str(top.get("@attr", {}).get("user", user)).casefold() != user.casefold():
        raise Review("Last.fm-Konto prüfen")
    data = {}
    for artist in top["artist"][:500]:
        name = engine._norm_artist(artist.get("name") or "")
        plays = int(artist.get("playcount") or 0)
        if name and 0 <= plays < 2**63:
            data[name] = None if name in data else (str(artist.get("mbid") or "").lower(), plays)
    return data


def plex(ctx, profile):
    section = profile.get("scope", "")
    if not section.isdigit() or not profile.get("secret"):
        raise Review("Plex-Musikbibliothek zuerst einrichten")
    base = origin(profile["url"]) + "/library/sections/" + section + "/all"
    values = {}
    for start in range(0, 50000, 200):
        require_window(ctx)
        page = request(
            base,
            {"type": 8, "X-Plex-Container-Start": start, "X-Plex-Container-Size": 200},
            {"Accept": "application/json", "X-Plex-Token": ctx["unseal"](profile["secret"])},
        )["MediaContainer"]
        rows = page.get("Metadata", [])
        total = page.get("totalSize")
        if (
            type(total) is not int
            or page.get("offset", start) != start
            or len(rows) != min(200, total - start)
        ):
            raise Review("Plex-Katalog unvollständig")
        for artist in rows:
            if str(artist.get("librarySectionID", section)) != section or artist.get("type") != "artist":
                raise Review("Plex-Bibliothek geändert")
            name = engine._norm_artist(artist.get("title") or "")
            if name:
                values[name] = None if name in values else True
        if start + len(rows) == total:
            return values
    raise Review("Plex-Katalog über 50.000 Künstlern")


def fact(db, ctx, source, key, default=None):
    row = db.db.execute(
        "SELECT secret FROM qdfacts25 WHERE source=? AND id=?", (source, digest(key))
    ).fetchone()
    return json.loads(ctx["unseal"](row[0])) if row else default


def start(db, api, ctx, cfg, p):
    opts = {k: p.get(k, False) for k in OPTIONS}
    if p.get("consent") is not True or any(type(v) is not bool for v in opts.values()):
        raise Review("Datenquellen für diese Vorschau einzeln bestätigen")
    profile = db.get("discovery")
    index = artists(db, api, ctx, cfg)
    if not index and opts["retire"]:
        raise Review("Leerer Lidarr-Bestand. Keine Abgänge markieren.")
    facts = {"lidarr": index}
    if opts["lastfm"]:
        facts["lastfm"] = lastfm(ctx, profile.get("lastfm", {}), cfg["lastfm"])
    if opts["plex"]:
        facts["plex"] = plex(ctx, profile.get("plex", {}))
    state = {
        "revision": p["revision"],
        "phase": "scan",
        "nonce": secrets.token_hex(16),
        "opts": opts,
        "at": int(time.time()),
        "index": digest(index),
        "offset": None,
        "pages": 0,
        "seen": 0,
        "skipped": 0,
        "unchanged": 0,
        "changes": 0,
        "claimed": 0,
        "eras": 0,
        "written": 0,
    }
    with db.db:
        db.db.execute("BEGIN IMMEDIATE")
        reset(db)
        db.db.execute(
            "DELETE FROM meta WHERE k LIKE 'qdrantEra25:%' AND CAST(v AS INTEGER)<=?", (int(time.time()),)
        )
        for source, mapping in facts.items():
            db.db.executemany(
                "INSERT INTO qdfacts25 VALUES (?,?,?)",
                ((source, digest(k), ctx["seal"](json.dumps(v))) for k, v in mapping.items()),
            )
        db.put(STORE, state)
    return state


def lookup_era(ctx, state, mbid):
    from music_sources22 import MB, UA

    state["eras"] += 1
    time.sleep(1.05)
    require_window(ctx)
    try:
        response = request(
            MB + "/ws/2/artist/" + mbid, {"fmt": "json"}, {"Accept": "application/json", "User-Agent": UA}
        )
        if str(response.get("id", "")).lower() == mbid:
            return era_decade(response)
    except (RuntimeError, OSError, ValueError):
        state["era_errors"] = state.get("era_errors", 0) + 1
    return None


def changes(db, ctx, state, item):
    opts = state["opts"]
    if not vec.owns(item, opts["legacy"]):
        return None
    payload = item["payload"]
    mbid = payload["musicbrainz_id"].lower()
    artist = fact(db, ctx, "lidarr", mbid, False)
    if artist is None or not artist and not opts["retire"]:
        return None
    label = artist["name"] if artist else safe(payload.get("artist_name"))
    if not label or label == "Ausgeblendet":
        return None
    name = engine._norm_artist(label)
    legacy = "managed_by" not in payload
    if legacy and artist and engine._norm_artist(payload["artist_name"]) != name:
        return None
    updates = {
        "managed_by": vec.OWNER,
        "is_monitored_lidarr": bool(artist and artist["monitored"]),
        "in_lidarr": bool(artist),
    }
    if artist:
        updates["artist_name"] = label
        if "fulfillment" in artist:
            updates["plex_fulfillment"] = artist["fulfillment"]
    else:
        updates["plex_fulfillment"] = "none"
    # Preserve user-supplied tags and replace only those supplied by a previous Lidarr sync.
    known = genres(payload.get("genres") or [])
    previous = genres(payload.get("books_audio_genres") or [])
    if artist:
        current = artist["genres"]
        known = genres([v for v in known if v not in previous] + current)
        updates["genres"] = known
        updates["books_audio_genres"] = current
    updates["mood_tags"] = classify_mood_tags(known)
    if artist and artist["unique"]:
        if opts["plex"]:
            seen = fact(db, ctx, "plex", name, False)
            if seen is not None:
                updates["in_plex"] = seen
        if opts["lastfm"]:
            info = fact(db, ctx, "lastfm", name)
            if info and info[0] in ("", mbid):
                old = payload.get("total_plays_global") or 0
                if type(old) is int:
                    updates["total_plays_global"] = max(old, info[1])
    if artist and opts["era"] and not payload.get("era") and state["eras"] < 20:
        # Keep artists without a known start date from exhausting each request budget.
        # Only a local digest and the next retry date are retained.
        retry_key = "qdrantEra25:" + digest([state["revision"], mbid])
        if db.get(retry_key, 0) <= time.time():
            decade = lookup_era(ctx, state, mbid)
            if decade:
                updates["era"] = decade
            else:
                db.put(retry_key, int(time.time()) + 86400)

    updates = {k: v for k, v in updates.items() if payload.get(k) != v}
    if not updates:
        return {}
    return {
        "id": item["id"],
        "mbid": payload["musicbrainz_id"],
        "legacy": legacy,
        "proof": digest(payload),
        "updates": updates,
        "name": label,
        "retiring": not artist,
    }


def scan(db, ctx, state, base, headers):
    require_window(ctx)
    data = {"limit": LIMIT, "with_payload": True, "with_vector": False}
    if state["offset"] is not None:
        data["offset"] = state["offset"]
    answer = request(base + "/points/scroll", {}, headers, data=data)["result"]
    page = answer["points"]
    offset = answer.get("next_page_offset")
    if not isinstance(page, list) or len(page) > LIMIT or state["pages"] >= 5000:
        raise Review("Umfang der Qdrant-Sammlung prüfen")
    if offset is not None and (not page or type(offset) not in (str, int) or offset == state["offset"]):
        raise Review("Qdrant-Seitenfolge unklar")
    pending = []
    for item in page:
        change = changes(db, ctx, state, item)
        state["seen"] += 1
        if change is None:
            state["skipped"] += 1
        elif not change:
            state["unchanged"] += 1
        else:
            state["changes"] += 1
            state["claimed"] += int(change["legacy"])
            pending.append((state["changes"], ctx["seal"](json.dumps(change))))
    state.update(offset=offset, pages=state["pages"] + 1)
    if offset is None:
        state["phase"] = "ready"
    with db.db:
        db.db.execute("BEGIN IMMEDIATE")
        for item in page:
            if not db.db.execute(
                "INSERT OR IGNORE INTO qdfacts25 VALUES ('seen',?,'')", (digest(item["id"]),)
            ).rowcount:
                raise Review("Doppelte Punktkennung. Vorschau neu laden.")
        db.db.executemany("INSERT INTO qdchanges25 VALUES (?,?)", pending)
        if offset is None:
            db.db.execute("DELETE FROM qdfacts25")
        db.put(STORE, state)


def pending(db, ctx, start, length):
    return [
        json.loads(ctx["unseal"](secret))
        for (secret,) in db.db.execute(
            "SELECT secret FROM qdchanges25 WHERE seq>? ORDER BY seq LIMIT ?", (start, length)
        )
    ]


def apply(db, api, ctx, cfg, state, base, headers, p):
    if p.get("confirm") is not True or state["claimed"] and p.get("claim") is not True:
        raise Review("Änderungen und gegebenenfalls Übernahme alter Punkte bestätigen")
    if state["phase"] == "ready" or time.time() - state.get("verified_at", 0) >= 60:
        if digest(artists(db, api, ctx, cfg)) != state["index"]:
            raise Review("Lidarr-Bestand geändert. Vorschau neu laden.")
        state["verified_at"] = int(time.time())
    rows = pending(db, ctx, state["written"], WRITE)
    if not rows or len(rows) != min(WRITE, state["changes"] - state["written"]):
        raise Review("Unvollständige Vorschau. Neu laden.")
    current = vec.retrieve(ctx, base, headers, {r["id"] for r in rows}, request)
    for row in rows:
        item = current.get(row["id"], {})
        if not vec.owns(item, row["legacy"]) or digest(item["payload"]) != row["proof"]:
            raise Review("Qdrant wurde verändert. Vorschau erneut prüfen.")
    for row in rows:
        require_window(ctx)
        reply = request(
            base + "/points/payload",
            {"wait": "true"},
            headers,
            data={"filter": vec.owner_filter(row["mbid"], row["legacy"]), "payload": row["updates"]},
        )
        if reply.get("result", {}).get("status") != "completed":
            raise Review("Teilergebnis in Qdrant prüfen")
    after = vec.retrieve(ctx, base, headers, {r["id"] for r in rows}, request)
    for row in rows:
        item = after.get(row["id"], {})
        if not vec.owns(item) or any(item["payload"].get(k) != v for k, v in row["updates"].items()):
            raise Review("Teilergebnis in Qdrant prüfen. Neue Vorschau laden.")
    state["written"] += len(rows)
    state["phase"] = "done" if state["written"] == state["changes"] else "write"
    with db.db:
        db.db.execute("BEGIN IMMEDIATE")
        if state["phase"] == "done":
            db.db.execute("DELETE FROM qdchanges25")
        db.put(STORE, state)


def handle(db, api, ctx, cfg, p):
    profile = db.get("discovery", {}).get("qdrant", {})
    base, headers = vec.connection(ctx, profile)
    if not db.config["enabled"]:
        raise Review("Musik zuerst aktivieren")
    schema(db)
    mode = p.get("mode")
    state = db.get(STORE, {})
    if state and (not 0 <= time.time() - state["at"] <= TTL or state["revision"] != p["revision"]):
        reset(db)
        state = {}
    page = p.get("page", 1)
    if type(page) is not int or not 1 <= page <= 16000:
        raise Review("Ungültige Ergebnisseite")
    if mode == "preview":
        state = start(db, api, ctx, cfg, p)
        scan(db, ctx, state, base, headers)
    elif mode != "status":
        if not state or p.get("token") != digest(state):
            raise Review("Neue Vorschau laden")
        if mode == "cancel":
            reset(db)
            return {"phase": "idle"}
        if mode == "next" and state["phase"] == "scan":
            scan(db, ctx, state, base, headers)
        elif mode == "apply" and state["phase"] in ("ready", "write") and state["changes"]:
            apply(db, api, ctx, cfg, state, base, headers, p)
        else:
            raise Review("Ungültiger Prüfschritt")
    if not state:
        return {"phase": "idle"}
    rows = pending(db, ctx, (page - 1) * 20, 20)
    return dict(
        {k: v for k, v in state.items() if k not in ("nonce", "index", "offset", "revision")},
        token=digest(state),
        page=page,
        rows=[
            {
                "name": r["name"],
                "legacy": r["legacy"],
                "retiring": r["retiring"],
                "fields": [k for k in r["updates"] if k != "books_audio_genres"],
            }
            for r in rows
        ],
    )
