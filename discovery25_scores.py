"""ArrSoundtrackImportParser and ArrSoundtrackImportSettings (Tubifarry).
Bind each scheduled import to a reviewed MusicBrainz release group and source.
"""

import time

from discovery23_sources import soundtracks
from discovery25_artist import apply, verify
from music22 import require_window
from music_audio import Review, digest
from music_discovery import lidarr_preview, selection

QUEUE = "score25"
ALARM = "score25Due"


def options(p):
    from discovery25_cache import directory

    hours = p.get("cache_hours", 24)
    if type(hours) is not int or not 0 <= hours <= 720:
        raise Review("Soundtrack-Speicherdauer prüfen")
    return {"cache_dir": directory(p.get("cache_dir", "")), "cache_hours": hours}


def profile(db, source):
    return digest([db.config, db.get("discovery", {}).get(source)])


def state(db):
    q = db.get(QUEUE, [])
    return {
        "rows": [{k: r[k] for k in ("id", "title", "artist", "status", "at", "source")} for r in q],
        "revision": digest(q),
    }


def persist(db, q):
    db.put(QUEUE, q[:100])
    if any(v["status"] == "Freigegeben" for v in q):
        db.put(ALARM, time.time())
    else:
        db.put(ALARM, None)


def check(db, ctx, api, r, *, fresh=False):
    if r["scope"] != profile(db, r["source"]) or not db.config["recommendations"] or not db.config["enabled"]:
        raise Review("Quellenprofil hat sich geändert")
    row = r["row"]
    if fresh:
        from music_discovery import request
        from music_discovery24 import soundtrack_allowed

        cfg = db.get("discovery", {})[r["source"]]
        rid = int(row["ref"])
        route = "/api/v3/" + ("movie" if r["source"] == "radarr" else "series") + "/" + str(rid)
        require_window(ctx)
        active = request(
            cfg["url"] + route, {}, {"X-Api-Key": ctx["unseal"](cfg["secret"]), "Accept": "application/json"}
        )
        if (
            active.get("id") != rid
            or active.get("title", "") + " Soundtrack" != row["title"]
            or not soundtrack_allowed(active, cfg)
        ):
            raise Review("Titel oder Auswahl wurde geändert")
    results = soundtracks(db, ctx, r["source"], row, r["strong"], fresh=fresh)["rows"]
    found = [x for x in results if x["id"] == r["id"]]
    if len(found) != 1:
        raise Review("MusicBrainz-Zuordnung nicht mehr eindeutig")
    score = found[0]
    term = "lidarr:" + score["id"]
    require_window(ctx)
    details = lidarr_preview(api, db.config, dict(r["params"], kind="album", term=term, id=r["id"]))
    return {"score": score, "preview": details}


def handle(db, ctx, api, action, p):
    if action == "list":
        return state(db)
    queue = db.get(QUEUE, [])
    if action == "cancel":
        if p.get("revision") != digest(queue):
            raise Review("Liste erneut öffnen")
        for r in queue:
            if r["id"] == p["id"] and r["status"] == "Freigegeben":
                r["status"] = "Widerrufen"
        persist(db, queue)
        return state(db)
    if p.get("consent") is not True:
        raise Review("Datenweitergabe bestätigen")
    require_window(ctx)
    if action == "options":
        if not db.config["enabled"]:
            raise Review("Lidarr aktivieren")
        return {
            k: [{"id": v["id"], "name": v["name"]} for v in api.get(k + "profile")]
            for k in ("quality", "metadata")
        }
    source, rows = selection(db, p)
    if source not in ("radarr", "sonarr") or len(rows) != 1:
        raise Review("Einzelnes Werk prüfen")
    if action not in ("preview", "schedule"):
        raise Review("Aktion prüfen")
    r = {
        "source": source,
        "row": rows[0],
        "strong": p.get("strong") is True,
        "id": p["id"],
        "scope": profile(db, source),
        "params": {k: p[k] for k in ("quality", "metadata")},
    }
    verified = check(db, ctx, api, r)
    key = digest([r, verified])
    if action == "preview":
        db.put(QUEUE + ".preview", {"key": key, "at": time.time()})
        return dict(verified["preview"], key=key)
    prior = db.get(QUEUE + ".preview", {})
    if (
        p.get("confirm") is not True
        or p.get("key") != key
        or prior.get("key") != key
        or not 0 <= time.time() - prior["at"] < 600
        or any(
            e["id"] == r["id"]
            and e["status"]
            in ("Freigegeben", "Antwort in Lidarr prüfen", "Unbeobachtet in Lidarr aufgenommen")
            for e in queue
        )
        or len(queue) >= 100
        and queue[-1]["status"] == "Freigegeben"
    ):
        raise Review("Neue Bestätigung erforderlich oder Soundtrack bereits vorgemerkt")
    db.put(QUEUE + ".preview", {})
    queue.insert(
        0,
        dict(
            r,
            at=int(time.time()),
            title=verified["score"]["title"],
            artist=verified["score"]["artist"],
            proof=key,
            status="Freigegeben",
        ),
    )
    persist(db, queue)
    return state(db)


def tick(db, api, ctx):
    if db.pending() or not ctx["media_allowed"]() or time.time() - db.get("mbLast", 0) < 1.1:
        return False
    q = db.get(QUEUE, [])
    for index in reversed(range(len(q))):
        entry = q[index]
        if entry["status"] != "Freigegeben":
            continue
        row = {k: entry[k] for k in ("source", "row", "strong", "id", "scope", "params")}
        try:
            if not 0 <= time.time() - entry["at"] < 86400:
                raise Review("Freigabe abgelaufen")
            verified = check(db, ctx, api, row, fresh=True)
            if digest([row, verified]) != entry["proof"]:
                raise Review("Nachweis hat sich geändert")
            api.check_idle()
            require_window(ctx)
            marker = "discovery-add:" + digest([db.config, verified["preview"]])
            if db.get(marker):
                raise Review("Bereits an Lidarr übergeben")
            entry["status"] = "Antwort in Lidarr prüfen"
            persist(db, q)
            db.put(marker, "sending")
            saved = apply(api, ctx, db.config, verified["preview"])
            verify(verified["preview"], saved)
            db.put(marker, "created")
            entry["status"] = "Unbeobachtet in Lidarr aufgenommen"
        except (ValueError, TypeError, KeyError, OSError, AttributeError, RuntimeError) as exc:
            entry["status"] = str(exc) if isinstance(exc, Review) else "Zugriff oder Auftrag in Lidarr prüfen"
        persist(db, q)
        return True
    persist(db, q)
    return False
