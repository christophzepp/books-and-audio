"""Native Python port of Tubifarry's Mixed/AdaptiveThresholdManager,
ProxyDecisionHandler, CustomLidarrProxy and similar-artist providers.
Only configured endpoints are queried. No proxy service or Arr patch is used.
"""

import math
import time

from discovery25_cache import content, directory
from music22 import require_window
from music_audio import Review, digest, norm
from music_lidarr import origin, request

WEIGHTS = {
    "BaseThresholdLowCount": 5,
    "BaseThresholdMediumCount": 3,
    "BaseThresholdHighCount": 1,
    "MaxThresholdCount": 15,
    "InitialLearningRate": 0.2,
    "LearningRateDecay": 0.01,
    "MinCallsForReliableMetrics": 5,
    "DecayRatePerHour": 0.01,
}
BASE = {
    "source": "skyhook",
    "custom": "",
    "timeout": 12,
    "quantity": 10,
    "cache_hours": 24,
    "cache_dir": "",
    "auto": False,
    "adaptive": False,
    "weights": WEIGHTS,
}
SOURCES = ("skyhook", "custom", "spotify", "deezer", "lastfm", "related")


def validated_weights(data):
    if not isinstance(data, dict) or set(data) - WEIGHTS.keys() - {"ProxyMetrics"}:
        raise Review("Gewichtungsdatei im Tubifarry-Format prüfen")
    values = {}
    for name, value in WEIGHTS.items():
        val = data.get(name, value)
        if isinstance(value, int):
            if type(val) is not int or not 1 <= val <= (500 if name == "MinCallsForReliableMetrics" else 25):
                raise Review("Schwellwert in der Gewichtungsdatei prüfen")
        elif type(val) not in (int, float) or not 0 <= val <= 1:
            raise Review("Lerngewicht zwischen 0 und 1 wählen")
        values[name] = val
    if max(values[k] for k in WEIGHTS if k.startswith("Base")) > values["MaxThresholdCount"]:
        raise Review("Höchstschwelle zu klein")
    return values


def decay(m, c, now):
    if not m:
        return
    age = max(0, now - m["at"]) / 3600
    factor = math.exp(-age * c["DecayRatePerHour"])
    for k in ("calls", "failures", "elapsed", "total"):
        m[k] *= factor
    m["at"] = now


def threshold(c, m, n):
    base = c[
        "BaseThresholdLowCount"
        if n < 10
        else "BaseThresholdMediumCount"
        if n < 50
        else "BaseThresholdHighCount"
    ]
    if not m or m["calls"] < c["MinCallsForReliableMetrics"]:
        return base
    adjustment = 0.5 * (1 - m["quality"]) + 0.3 * (1 - m["performance"]) + 0.2 * m["failures"] / m["calls"]
    return max(1, base + round(adjustment * (c["MaxThresholdCount"] - base)))


def update(db, source, elapsed, added):
    now = time.time()
    cfg = get(db)["weights"]
    metrics = db.get("proxy25.metrics", {})
    m = metrics.setdefault(
        source,
        {"calls": 0, "failures": 0, "total": 0, "elapsed": 0, "quality": 1.0, "performance": 1.0, "at": now},
    )
    decay(m, cfg, now)
    m["calls"] += 1
    m["elapsed"] += elapsed
    m["total"] += added
    if not added:
        m["failures"] += 1
    rate = cfg["InitialLearningRate"] / (1 + cfg["LearningRateDecay"] * m["calls"])
    expected = m["total"] / m["calls"]
    quality = min(1.0, added / expected) if expected else 0
    perf = min(1.0, (added / elapsed) / (m["total"] / m["elapsed"])) if elapsed > 0 and m["total"] else 1
    m["quality"] += rate * (quality - m["quality"])
    m["performance"] += rate * (perf - m["performance"])
    db.put("proxy25.metrics", metrics)


def allow(db, key, count, priority_gap):
    config = get(db)
    if not config["adaptive"]:
        return True
    metric = db.get("proxy25.metrics", {}).get(key)
    decay(metric, config["weights"], time.time())
    return priority_gap <= threshold(config["weights"], metric, count)


def get(db):
    return BASE | db.get("proxy25", {})


def save(db, p):
    cfg = {**BASE, **{k: p[k] for k in BASE if k in p}}
    cfg["weights"] = validated_weights(cfg["weights"])
    cfg["cache_dir"] = directory(cfg["cache_dir"])
    for k, lo, hi in [("timeout", 1, 90), ("quantity", 1, 50), ("cache_hours", 0, 720)]:
        if type(cfg[k]) is not int or not lo <= cfg[k] <= hi:
            raise Review("Künstlerprofil und Grenzen prüfen")
    if cfg["custom"]:
        if not isinstance(cfg["custom"], str):
            raise Review("Eigene Metadatenadresse prüfen")
        cfg["custom"] = origin(cfg["custom"])
    if cfg["source"] not in SOURCES or cfg["source"] == "custom" and not cfg["custom"]:
        raise Review("Künstlerquelle prüfen")
    for k in ("auto", "adaptive"):
        if type(cfg[k]) is not bool:
            raise Review("Freigabe prüfen")
    if cfg["auto"] and p.get("consent") is not True:
        raise Review("Automatische Künstlersuche bestätigen")
    db.put("proxy25", cfg)
    db.put("proxy25.cache", {})
    if p.get("reset") is True:
        db.put("proxy25.metrics", {})
    return get(db)


def artist(db, api, ctx, p, auto=False):
    from music_discovery import feed, text

    cfg = get(db)
    if not db.config["recommendations"] or (not cfg["auto"] if auto else p.get("consent") is not True):
        raise Review("Künstlersuche und Datenweitergabe freigeben")
    source = cfg["source"]
    name = text(p.get("query"), 160)
    profiles = db.get("discovery", {})
    limit = cfg["quantity"]
    folder = cfg["cache_dir"]
    profile = profiles.get("deezer" if source == "related" else source)
    if source == "skyhook" and not db.config["enabled"]:
        raise Review("Lidarr für SkyHook aktivieren")
    if source not in ("custom", "skyhook") and not profile:
        raise Review("Zuerst die Künstlerquelle verbinden")
    key = digest([cfg, profile, db.config, name])
    now = time.time()
    cache = {}
    if cfg["cache_hours"]:
        cache = content(ctx, folder, "artists") if folder else db.get("proxy25.cache", {})
        entry = cache.get(key)
        if entry and 0 <= now - entry["at"] < cfg["cache_hours"] * 3600:
            return dict(entry, cached=True)
    require_window(ctx)
    started = time.monotonic()
    headers = {"Accept": "application/json", "User-Agent": "Books-and-Audio/0.1"}

    def read(url, params):
        require_window(ctx)
        return request(url, params, headers, read_timeout=cfg["timeout"])

    if source == "skyhook":
        data = api.get("artist/lookup", term=name)[:limit]
    elif source == "custom":
        data = read(cfg["custom"] + "/search", {"type": "artist", "query": name.lower()})[:limit]
    elif source == "related":
        root = "https://api.deezer.com"
        candidates = read(root + "/search/artist", {"limit": 10, "q": name})["data"]
        ids = {int(x["id"]) for x in candidates if norm(x["name"]) == norm(name)}
        if len(ids) != 1:
            raise Review("Die Ausgangskünstlerin oder der Ausgangskünstler ist mehrdeutig")
        data = read(root + "/artist/" + str(ids.pop()) + "/related", {"limit": limit})["data"][:limit]
    else:
        mode = "default" if source == "lastfm" else "artist"
        data = list(
            feed(
                source,
                dict(profile, read_timeout=cfg["timeout"], first_page=1, page_size=limit),
                ctx,
                name,
                limit,
                mode,
            )
        )[:limit]
    unique = {}
    from music_transfer24 import denied

    settings = db.get("transfer-settings", {})
    for entry in data:
        artist = text(entry.get("artist") or entry.get("name") or entry.get("artistName"), 160)
        code = str(
            entry.get("foreignArtistId") or entry.get("gid") or entry.get("ref") or entry.get("id") or ""
        )[:128]
        row = {"kind": "artist", "artist": artist, "title": artist, "album": "", "ref": code}
        if not denied(row, source, settings):
            unique[norm(artist), code] = row
    result = {"source": source, "at": now, "query": name, "rows": list(unique.values())}
    update(db, "artists." + source, time.monotonic() - started, len(unique))
    if cfg["cache_hours"]:
        cache[key] = result
        keep = dict(sorted(cache.items(), key=lambda x: -x[1]["at"])[:32])
        if folder:
            content(ctx, folder, "artists", keep)
        else:
            db.put("proxy25.cache", keep)
    return dict(result, cached=False)
