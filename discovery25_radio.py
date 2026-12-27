"""Powarr discovery_engine.py PRESETS, auto-add decision tree, artist_preview.py
and discovery_views.py (fd876703). See third_party/discovery/NOTICE.md.
Only pre-approved proposals may be submitted. No destructive operation.
"""

import time
from typing import Any

from music22 import require_window
from music_audio import Review, digest, norm
from music_care import safe
from music_discovery import MBID
from third_party.discovery import powarr as engine

PRESETS: dict[str, dict[str, Any]] = {
    "conservative": {
        "seed_period": "1month",
        "min_seed_plays": 5,
        "max_seeds": 25,
        "similar_per_seed": 10,
        "min_match": 0.5,
        "suggest_score": 0.9,
        "auto_add_score": 1.8,
        "auto_add_min_connections": 3,
        "max_adds_per_run": 1,
        "max_adds_per_day": 2,
        "max_queue_per_run": 10,
    },
    "balanced": {
        "seed_period": "3month",
        "min_seed_plays": 3,
        "max_seeds": 40,
        "similar_per_seed": 15,
        "min_match": 0.4,
        "suggest_score": 0.6,
        "auto_add_score": 1.2,
        "auto_add_min_connections": 2,
        "max_adds_per_run": 3,
        "max_adds_per_day": 5,
        "max_queue_per_run": 20,
    },
    "aggressive": {
        "seed_period": "3month",
        "min_seed_plays": 2,
        "max_seeds": 80,
        "similar_per_seed": 25,
        "min_match": 0.3,
        "suggest_score": 0.35,
        "auto_add_score": 0.8,
        "auto_add_min_connections": 1,
        "max_adds_per_run": 8,
        "max_adds_per_day": 15,
        "max_queue_per_run": 40,
    },
}

PLAN = "studio25plan"
ALARM = PLAN + "Due"
DEFAULT = {
    "auto_links": 1,
    "auto_sources": 1,
    "auto_genres": "",
    "auto_exclude": "",
    "auto_buckets": "close,branching",
    "blocked_channels": "",
    "moods": "",
    "wild_share": 100,
    "verified_seconds": False,
    "auto_score": 0,
    "preset": "custom",
    "image_days": 7,
}
BOUNDS = {
    "auto_links": (1, 3),
    "auto_sources": (1, 4),
    "auto_score": (0, 1000),
    "wild_share": (0, 100),
    "image_days": (1, 30),
}


def parts(raw):
    return [x.strip() for x in raw.split(",") if x.strip()]


def mood_map(raw):
    result = {}
    for entry in raw.split(";"):
        if not entry.strip():
            continue
        mood, sep, tags = entry.partition("=")
        mood = mood.strip()
        if not sep or not mood or mood in result or not parts(tags) or len(mood) > 60 or len(result) > 30:
            raise Review("Stimmungen als Name=Genre, Genre eingeben. Kategorien mit Semikolon trennen.")
        result[mood] = parts(tags)
    return result


def validate(cfg):
    if cfg["preset"] not in (*PRESETS, "custom"):
        raise Review("Aufnahmeprofil prüfen")
    if not parts(cfg["auto_buckets"]) or set(parts(cfg["auto_buckets"])) - {"close", "branching", "wildcard"}:
        raise Review("Automatische Ähnlichkeitsgruppen prüfen")
    mood_map(cfg["moods"])


def moods(row, cfg):
    tags = {norm(t) for t in row["tags"]}
    return [
        label
        for label, genres in mood_map(cfg.get("moods", "")).items()
        if tags.intersection(map(norm, genres))
    ]


def wildcard_cap(rows, cfg):
    # The upper bound applies to the actual mix, even if the discovery run was sparse.
    pct = cfg.get("wild_share", 100)
    if pct == 100:
        return rows
    normal = sum(r["bucket"] != "wildcard" for r in rows)
    max_wild = normal * pct // (100 - pct)
    kept = []
    for r in rows:
        if r["bucket"] == "wildcard":
            if not max_wild:
                continue
            max_wild -= 1
        kept.append(r)
    return kept


def channels(cfg):
    return [*engine.DEFAULT_BLOCKED_CHANNELS, *parts(cfg.get("blocked_channels", ""))]


def qualified(row, cfg):
    tags = [t.casefold() for t in row["tags"]]
    preset = PRESETS.get(cfg["preset"], {})
    score = preset.get("auto_add_score", cfg["auto_score"] / 100)
    links = preset.get("auto_add_min_connections", cfg["auto_links"])
    include = parts(cfg["auto_genres"])
    if row["bucket"] not in parts(cfg["auto_buckets"]):
        return "Ähnlichkeitsgruppe"
    if row["score"] < score:
        return "Bewertung"
    if len(set(row["seeds"])) < links:
        return "Zu wenige Ursprünge"
    if len(set(row["sources"])) < cfg["auto_sources"]:
        return "Zu wenige Quellen"
    if not MBID.fullmatch(row.get("mbid") or ""):
        return "MusicBrainz-ID fehlt"
    if include and not any(g.casefold() in t for t in tags for g in include):
        return "Genre nicht gewählt"
    if any(g.casefold() in t for t in tags for g in parts(cfg["auto_exclude"])):
        return "Genre gesperrt"
    if engine.is_non_music_channel(row["artist"], tags=row["tags"], blocked_channels=channels(cfg))[0]:
        return "Kanal gesperrt"
    return ""


def shortlist(batch, cfg, now, previous):
    profile = PRESETS.get(cfg["preset"], {})
    cap = min(cfg["batch"], profile.get("max_adds_per_run", 10))
    day = min(cfg["daily"], profile.get("max_adds_per_day", 100))
    budget = max(
        0,
        min(
            cap,
            day - sum(now - x["at"] < 86400 for x in previous),
            cfg["weekly"] - sum(now - x["at"] < 604800 for x in previous),
        ),
    )
    rows = []
    for row in sorted(batch["rows"], key=lambda x: -x["score"]):
        reason = qualified(row, cfg)
        if not reason:
            if budget == 0:
                reason = "Aufnahmelimit"
            else:
                budget -= 1
        rows.append({"id": row["id"], "artist": row["artist"], "reason": reason})
    return rows


def visible(db):
    import discovery24 as studio

    job = db.get(PLAN, {})
    return (
        {k: v for k, v in job.items() if k in ("names", "note", "at", "status")}
        if job.get("scope") == studio.context(db)
        else {}
    )


def actions(db, api, ctx, config, p, action):
    import discovery24 as studio

    state = studio.state(db)
    if action == "cancel":
        if p.get("confirm") is not True:
            raise Review("Aufhebung bestätigen")
        db.put(PLAN, {})
        db.put(ALARM, None)
        return studio.state(db)
    batch = next((x for x in state["archive"] if x["batch"] == p["batch"]), None)
    if not batch:
        raise Review("Empfehlungen erneut laden")
    if action == "simulate_auto":
        cfg = studio.validate(p["config"])
        return {"rows": shortlist(batch, cfg, time.time(), db.get("artist24", []))}
    if action == "update_metadata":
        return refresh(db, api, ctx, config, batch, p)
    rows = shortlist(batch, config, time.time(), db.get("artist24", []))
    chosen = {"ids": [r["id"] for r in rows if not r["reason"]], "batch": batch["batch"]}
    if not chosen["ids"]:
        raise Review("Kein eindeutiger Kandidat erfüllt alle aktuellen Vorgaben")
    selected = studio.selection(db, config, state, chosen)
    if action == "suggest":
        proposal = studio.add(db, api, ctx, config, selected, p, False)
        return dict(proposal, rows=rows)
    if action != "schedule" or p.get("confirm") is not True or db.get(ALARM) is not None:
        raise Review("Vorschau freigeben oder vorgemerkte Auswahl aufheben")
    old = db.get("preview24", {})
    if not old.get("key") or p.get("key") != old.get("key") or not 0 <= time.time() - old["at"] <= 900:
        raise Review("Aktuelle Aufnahmevorschau fehlt")
    names = [r["artist"] for r in selected]
    # Re-evaluate the exact input and output before binding the one-shot job.
    proposal = studio.add(db, api, ctx, config, selected, p, False)
    if proposal["key"] != p["key"]:
        raise Review("Auswahl oder Ziel geändert")
    with db.db:
        db.db.execute("BEGIN IMMEDIATE")
        db.put(
            PLAN,
            {
                "scope": studio.context(db),
                "config": digest(config),
                "chosen": chosen,
                "key": proposal["key"],
                "at": time.time(),
                "names": names,
                "note": "Im nächsten freien Medienfenster, längstens 24 Stunden",
                "status": "waiting",
            },
        )
        db.put(ALARM, 0)
        db.put("preview24", {})
    return studio.state(db)


def tick(db, api, ctx):
    import discovery24 as studio

    if db.get(ALARM) is None or db.pending() or not ctx["media_allowed"]():
        return False
    job = db.get(PLAN, {})
    if (
        job.get("status") != "waiting"
        or job.get("scope") != studio.context(db)
        or not db.config["recommendations"]
    ):
        db.put(ALARM, None)
        return False
    active = studio.state(db)
    cfg = active["config"]
    job.update(note="Übertragung kontrollieren", status="review")
    with db.db:
        db.db.execute("BEGIN IMMEDIATE")
        db.put(ALARM, None)
        db.put(PLAN, job)
    try:
        if job["config"] != digest(cfg) or not 0 <= time.time() - job["at"] < 86400:
            raise Review("Auftrag abgelaufen oder geändert")
        rows = studio.selection(db, cfg, active, job["chosen"])
        if any(qualified(r, cfg) for r in rows):
            raise Review("Auswahl erfüllt Vorgaben nicht mehr")
        preview = studio.add(db, api, ctx, cfg, rows, {}, False)
        if preview["key"] != job["key"]:
            raise Review("Lidarr-Ziel hat sich geändert")
        result = studio.add(db, api, ctx, cfg, rows, {"confirm": True, "key": job["key"]}, True)
        job.update(status="added", note=f"{result['added']} freigegebene Künstler aufgenommen")
    except (ValueError, TypeError, RuntimeError, OSError, KeyError, AttributeError) as exc:
        job["note"] = str(exc) if isinstance(exc, Review) else "Aufnahme in Lidarr prüfen"
    db.put(PLAN, job)
    db.put("preview24", {})
    return True


def refresh(db, api, ctx, cfg, batch, p):
    import discovery24
    from discovery23_powarr import request
    from music_discovery import SOURCES

    if p.get("confirm") is not True or p.get("consent") is not True:
        raise Review("Neue Katalogabfrage bestätigen")
    token = ctx["unseal"](db.get("discovery")["lastfm"]["secret"])
    updated = []
    excluded = set()
    if db.config["enabled"]:
        excluded = {x["foreignId"].lower() for x in api.get("importlistexclusion")}
    for r in batch["rows"]:
        require_window(ctx)
        artist = request(
            SOURCES["lastfm"][1] + "/2.0/",
            {"method": "artist.getInfo", "artist": r["artist"], "api_key": token, "format": "json"},
            {"Accept": "application/json"},
        )["artist"]
        if norm(artist.get("name", "")) != norm(r["artist"]):
            raise Review("Abweichender Künstlername")
        current = dict(
            r,
            tags=[safe(x["name"]) for x in artist.get("tags", {}).get("tag", [])[:6]],
            listeners=int(artist.get("stats", {}).get("listeners") or 0),
        )
        data = {
            "tags": current["tags"],
            "listeners": current["listeners"],
            "mbid": artist.get("mbid") or r.get("mbid"),
        }
        if not discovery24.eligible(current, data, cfg, excluded):
            raise Review("Künstlerkennung geändert oder für die Auswahl gesperrt")
        current["moods"] = moods(current, cfg)
        current["updated"] = int(time.time())
        if cfg["fresh_days"] and current.get("mbid"):
            current["latest"] = discovery24.latest_release(ctx, current["mbid"])
        updated.append(current)
    archive = db.get("radio24", [])
    info = dict(batch, rows=updated, batch=digest([time.time_ns(), updated]))
    db.put("radio24", [info if x["batch"] == batch["batch"] else x for x in archive])
    return info
