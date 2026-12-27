"""Powarr fd876703 services/library_health.py and arr_link.py, local inventory adaptation.

The original movie year tolerance and parent mappings are for counts only. No
display match ever grants access to a file or changes the cleanup linkage.
"""

import time

import music_care as care
from music22 import require_window
from music_audio import Review, digest
from third_party.discovery.powarr import _normalize

ARR = {"Movie": "radarr", "Audio": "lidarr", "Episode": "sonarr"}
TABLES = ("evidence25", "coverage25")


def schema(sql):
    sql.executescript("""
      CREATE TABLE IF NOT EXISTS evidence25(
        service TEXT, kind TEXT, generation TEXT, id TEXT, name TEXT, year INTEGER, artwork INTEGER,
        PRIMARY KEY(service,kind,generation,id));
      CREATE TABLE IF NOT EXISTS coverage25(
        service TEXT, kind TEXT, generation TEXT, revision TEXT, at INTEGER, linked INTEGER, ambiguous INTEGER,
        PRIMARY KEY(service,kind,generation));
    """)


def title(value):
    clean = _normalize(value) if isinstance(value, str) else ""
    return digest(clean) if clean else ""


def year(value):
    return value if type(value) is int and 1000 <= value <= 9999 else 0


def key_for(kind, raw):
    if kind == "Audio":
        artists = raw.get("AlbumArtist") or raw.get("grandparentTitle") or raw.get("originalTitle")
        if not artists and isinstance(raw.get("Artists"), list) and len(raw["Artists"]) == 1:
            artists = raw["Artists"][0]
        return title(artists), 0
    if kind == "Episode":
        return title(raw.get("SeriesName") or raw.get("grandparentTitle")), 0
    if kind == "Movie":
        return title(raw.get("Name") or raw.get("title")), year(raw.get("ProductionYear") or raw.get("year"))
    return "", 0


def record(sql, key, rows, proofs):
    if key[1] not in (*ARR, "MusicArtist"):
        return
    sql.executemany(
        "INSERT INTO evidence25 VALUES (?,?,?,?,?,?,?)",
        (
            key + (r["id"], *key_for(key[1], proofs[r["id"]][0]), int(r["artwork"]))
            for r in rows
            if r["id"] in proofs
        ),
    )


def discard(sql, key):
    for table in TABLES:
        sql.execute("DELETE FROM " + table + " WHERE service=? AND kind=? AND generation<>?", key)


def candidates(ctx, kind):
    target = ARR[kind]
    cfg, rev = care._profile(ctx, target)
    version, path, _ = care.ARR[target]
    require_window(ctx)
    rows = care.api(cfg, target, f"/api/{version}/{path}")
    if not isinstance(rows, list) or any(
        not isinstance(r, dict) or type(r.get("id")) is not int or r["id"] <= 0 for r in rows
    ):
        raise Review("Unvollständige Arr-Antwort")
    keys = {}
    for row in rows:
        if care.protected(row, cfg):
            continue
        name = title(row.get("artistName" if kind == "Audio" else "title"))
        y = year(row.get("year")) if kind == "Movie" else 0
        if name and (kind != "Movie" or y):
            keys.setdefault((name, y), set()).add(row["id"])
    return rev, keys


def match_sql(sql, key, revision, index):
    linked = ambiguous = 0
    for name, y, n in sql.execute(
        "SELECT name,year,COUNT(*) FROM evidence25 WHERE service=? AND kind=? AND generation=? GROUP BY name,year",
        key,
    ):
        if not name or (key[1] == "Movie" and not y):
            continue
        matches = index.get((name, y))
        if not matches and y:
            matches = index.get((name, y - 1), set()) | index.get((name, y + 1), set())
        if matches:
            if len(matches) == 1:
                linked += n
            else:
                ambiguous += n
    sql.execute(
        "INSERT OR REPLACE INTO coverage25 VALUES (?,?,?,?,?,?,?)",
        key + (revision, int(time.time()), linked, ambiguous),
    )


def measure(sql, key, total, refresh):
    _service, kind, generation = key
    if not generation or kind not in (*ARR, "MusicArtist"):
        return {}
    n, art = sql.execute(
        "SELECT COUNT(*),COALESCE(SUM(artwork),0) FROM evidence25 WHERE service=? AND kind=? AND generation=?",
        key,
    ).fetchone()
    if n != total:
        if refresh:
            raise Review("Für diese Auswertung den Bestand einmal neu aufnehmen")
        return {"incomplete": True}
    if kind == "MusicArtist":
        return {"artists": total, "images": art, "missing": total - art}
    provider = ARR[kind]
    sig = sql.execute("SELECT payload FROM profiles WHERE service=?", (provider,)).fetchone()
    result = {"provider": provider, "available": bool(sig)}
    if refresh:
        if not sig or refresh[0] != digest(sig[0]):
            raise Review("Arr-Profil hat sich geändert")
        match_sql(sql, key, *refresh)
    if sig:
        row = sql.execute(
            "SELECT at,linked,ambiguous FROM coverage25 WHERE service=? AND kind=? AND generation=? AND revision=?",
            key + (digest(sig[0]),),
        ).fetchone()
        if row:
            result.update(at=row[0], linked=row[1], ambiguous=row[2], missing=total - row[1] - row[2])
    return result
