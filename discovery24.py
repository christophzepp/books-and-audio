"""Personal radio and artist selection using Powarr's ranking engine.
Adapted ListenBrainz Labs query, score normalization, temporal play weights and
quota gates from ConniptionFit/powarr fd876703. Source map in DISCOVERY24.md.
"""

import math
import re
import time
import uuid

import discovery24_listening as history
import discovery25_radio as radio
from music22 import require_window
from music_audio import Review, digest, norm
from music_care import safe
from music_discovery import MBID, SAFE, lidarr_preview, text
from music_lidarr import origin, positive, request
from third_party.discovery import powarr as engine

DEFAULT = {
    **radio.DEFAULT,
    "order": "plex,tautulli,lastfm,listenbrainz",
    "lastfm": "",
    "listenbrainz": "",
    "plex": "",
    "tautulli": "",
    "days": 180,
    "history_days": 30,
    "min_seconds": 30,
    "tolerance": 180,
    "half_life": 60,
    "min_plays": 2,
    "recent_days": 7,
    "recent_factor": 1,
    "exclude": "",
    "blocked_tags": "",
    "library_only": False,
    "seeds": "",
    "genres": "",
    "avoid": "",
    "deezer": False,
    "labs": False,
    "algorithm": "session_based_days_9000_session_300_contribution_5_threshold_15_limit_50_skip_30",
    "fresh_days": 0,
    "per_seed": 8,
    "limit": 8,
    "cache_hours": 24,
    "min_listeners": 0,
    "max_listeners": 0,
    "links": 1,
    "sources": 1,
    "require_mbid": False,
    "buckets": "close,branching,wildcard",
    "wildcards": 2,
    "scheduled": False,
    "hours": 24,
    "quality": 0,
    "metadata": 0,
    "tags": "",
    "batch": 3,
    "daily": 5,
    "weekly": 15,
    "ollama": "",
    "model": "nomic-embed-text",
}
RANGES = {
    **radio.BOUNDS,
    "days": (1, 730),
    "history_days": (1, 730),
    "min_seconds": (0, 3600),
    "tolerance": (0, 600),
    "half_life": (0, 730),
    "min_plays": (1, 10000),
    "recent_days": (1, 180),
    "recent_factor": (0, 20),
    "fresh_days": (0, 3650),
    "per_seed": (1, 30),
    "limit": (1, 16),
    "cache_hours": (1, 720),
    "min_listeners": (0, 1000000000),
    "max_listeners": (0, 1000000000),
    "links": (1, 3),
    "sources": (1, 3),
    "wildcards": (0, 16),
    "hours": (1, 8760),
    "quality": (0, 1000000),
    "metadata": (0, 1000000),
    "batch": (1, 10),
    "daily": (1, 100),
    "weekly": (1, 500),
}
STORE = "studio24"
ALARM = STORE + "Due"
LABS = "https://labs.api.listenbrainz.org/similar-artists/json"


def split(s):
    return [x.strip() for x in s.split(",") if x.strip()]


def ids(s):
    return [positive(int(v)) for v in split(s)]


def validate(opts):
    if not isinstance(opts, dict) or not set(opts) <= DEFAULT.keys():
        raise Review("Unbekannte Einstellung im Hörprofil")
    cfg = DEFAULT | opts
    for k, v in cfg.items():
        if type(v) is not type(DEFAULT[k]) or k in RANGES and not RANGES[k][0] <= v <= RANGES[k][1]:
            raise Review("Wert im Hörprofil prüfen – " + k)
        if isinstance(v, str):
            cfg[k] = text(v, 800, True)
    history.accounts(cfg)
    radio.validate(cfg)
    for k in (*history.HISTORY, "algorithm"):
        if (cfg[k] or k == "algorithm") and not SAFE.fullmatch(cfg[k]):
            raise Review("Kennung oder Algorithmus prüfen")
    for k in ("blocked_tags", "tags"):
        if any(not re.fullmatch("[1-9][0-9]{0,8}", v) for v in split(cfg[k])):
            raise Review("Für Lidarr-Tags nur IDs, durch Kommas getrennt, verwenden")
    buckets = split(cfg["buckets"])
    if not buckets or not set(buckets) <= {"close", "branching", "wildcard"}:
        raise Review("Ähnlichkeitsgruppen prüfen")
    cfg["buckets"] = ",".join(buckets)
    if len(split(cfg["seeds"])) > 3 or cfg["max_listeners"] and cfg["max_listeners"] < cfg["min_listeners"]:
        raise Review("Ausgangskünstler und Grenzen prüfen")
    if cfg["ollama"]:
        cfg["ollama"] = origin(cfg["ollama"])
        if not re.fullmatch(r"[A-Za-z0-9_.:/-]{1,120}", cfg["model"]):
            raise Review("Modellkennung für Ollama prüfen")
    return cfg


def similar(mbid, algorithm, limit):
    if not MBID.fullmatch(mbid):
        return []
    rows = request(LABS, {"artist_mbids": mbid, "algorithm": algorithm}, {"Accept": "application/json"})
    if isinstance(rows, dict):
        rows = rows.get("data") or []
    out = []
    for row in rows[:limit]:
        if not isinstance(row, dict) or not row.get("name"):
            continue
        try:
            score = float(row.get("score") or 0)
        except (TypeError, ValueError):
            score = 0.0
        if math.isfinite(score) and score > 0:
            out.append({"name": safe(row["name"]), "mbid": row.get("artist_mbid") or "", "match": score})
    if out:
        top = max(x["match"] for x in out)
        for row in out:
            row["match"] = 0.9 * row["match"] / top
    return out


def latest_release(ctx, mbid):
    from music_sources22 import MB, UA

    # Space out release pages even when the primary catalogue is already cached.
    dates=[]
    for start in range(0,10000,100):
        require_window(ctx)
        time.sleep(1.05)
        require_window(ctx)
        results = request(
            MB + "/ws/2/release-group",
            {"artist": mbid, "type": "album|ep|single", "limit": 100, "fmt": "json","offset":start},
            {"Accept": "application/json", "User-Agent": UA},
        )
        groups=results["release-groups"]
        if "release-group-offset" in results and results["release-group-offset"]!=start:
            raise Review("MusicBrainz-Seitenfolge unklar")
        dates.extend(r.get("first-release-date") or "" for r in groups)
        if start+len(groups)>=results.get('release-group-count',start+len(groups)):break
        if len(groups)!=100:raise Review("Unvollständige MusicBrainz-Antwort")
    else:raise Review("Künstlerkatalog für den Zeitraum zu groß")
    return max((d for d in dates if re.fullmatch(r"\d{4}(?:-\d{2}){0,2}", d)), default="")


def eligible(item, info, cfg, excluded):
    mbid = info.get("mbid") or item.get("mbid") or ""
    if mbid:
        if (
            not MBID.fullmatch(mbid)
            or mbid.lower() in excluded
            or (item.get("mbid") or mbid).lower() != mbid.lower()
        ):
            return False
        item["mbid"] = mbid
    listeners = info.get("listeners")
    item["listeners"] = listeners
    if (
        (cfg["min_listeners"] and (listeners or 0) < cfg["min_listeners"])
        or cfg["max_listeners"]
        and (listeners is None or listeners > cfg["max_listeners"])
    ):
        return False
    tags = set(map(norm, info.get("tags", [])))
    return (
        len(item["sources"]) >= cfg["sources"]
        and len(item["seeds"]) >= cfg["links"]
        and not (cfg["require_mbid"] and not mbid)
        and not tags.intersection(map(norm, split(cfg["avoid"])))
        and (not cfg["genres"] or bool(tags.intersection(map(norm, split(cfg["genres"])))))
    )


def context(db):
    import providers31
    return digest([db.config, providers31.scope_profiles(db.get("discovery", {}))])


def state(db):
    entry = db.get(STORE, {})
    scope = context(db)
    valid = entry.get("scope") == scope
    cfg = DEFAULT | entry["config"] if valid else DEFAULT
    import discovery25_samples as sampler

    revision = digest([scope, entry])
    archive = db.get("radio24", []) if valid else []
    # A worker note can change without altering the account or recommendation rules.
    queue_scope = digest([scope, cfg])
    saved = sampler.queues(db, archive, revision, queue_scope, cfg["cache_hours"]) if archive else {}
    return {
        "config": cfg,
        "revision": revision,
        "queue_scope": queue_scope,
        "sample_queues": {
            batch: {"count": len(item["ids"]), "stamp": sampler.queue_stamp(queue_scope, batch, item)}
            for batch, item in saved.items()
        },
        "changed": bool(entry and not valid),
        'approved_job':radio.visible(db),
        "due": db.get(ALARM) if valid else None,
        "note": entry.get("note", "") if valid else "",
        "archive": archive,
        "additions": [x for x in db.get("artist24", []) if x["scope"] == scope][:25],
    }


def discover(db, api, ctx, cfg):
    import discovery23_powarr as powarr

    names = split(cfg["seeds"])
    artists = []
    if history.accounts(cfg):
        report = history.build(db, api, ctx, cfg, "sync")
        if report["errors"]:
            raise Review("Hörquellen prüfen – " + ", ".join(report["errors"]))
        artists = report["artists"][:3]
        names = names or [x["name"] for x in artists]
    if not names:
        raise Review("Keine passenden Ausgangskünstler. Namen ergänzen oder Filter anpassen.")
    opts = dict(
        cfg,
        seed_mbids={x["name"]: x["mbid"] for x in artists},
        weights={n: next((x["weighted"] for x in artists if n == x["name"]), 1) for n in names},
    )
    reply = powarr.radio(
        db,
        api,
        ctx,
        {
            "seeds": names,
            "rank": db.get("powRank23", powarr.RANK),
            "music_only": True,
            "consent": True,
            "deezer": cfg["deezer"],
        },
        studio=opts,
    )
    result = dict(reply, at=int(time.time()), seeds=names, batch=digest([reply["batch"], time.time_ns()]))
    db.put("radio24", ([result] + db.get("radio24", []))[:12])
    import discovery25_scorecard
    discovery25_scorecard.capture(db)
    return result


def curate(db, api, ctx, cfg, p):
    from discovery23_powarr import session_key

    archive = db.get("radio24", [])
    active = next((x for x in archive if x["batch"] == p["batch"] and x["at"] == p["at"]), None)
    if not active:
        raise Review("Auswahlliste neu laden")
    mode = p["mode"]
    if mode == "simulate":
        override = validate(p["config"])
        rows = []
        for row in active["rows"]:
            if norm(row["artist"]) in map(norm, split(override["exclude"])):
                continue
            if (
                row["bucket"] in split(override["buckets"])
                and eligible(row, row, override, set())
                and (
                    row["bucket"] != "wildcard"
                    or sum(x["bucket"] == "wildcard" for x in rows) < override["wildcards"]
                )
            ):
                rows.append(row)
        rows=radio.wildcard_cap(rows[: override['limit']],override)
        names = [x["artist"] for x in rows[: override["limit"]]]
        return {
            "artists": names,
            "addable": [x["artist"] for x in rows[: override["limit"]] if x.get("mbid")][: override["batch"]],
        }
    if p.get("confirm") is not True:
        raise Review("Änderung der Empfehlungsliste bestätigen")
    if mode == "refresh":
        # Recompute the same discovery run with a cold metadata cache. The old run stays available.
        if p.get("consent") is not True:
            raise Review("Erneute Übermittlung freigeben")
        db.put("powCache23:" + session_key(db), {})
        return discover(db, api, ctx=ctx, cfg=dict(cfg, seeds=",".join(active["seeds"])))
    if mode not in ("mbid", "channels"):
        raise Review("Auswahl prüfen")
    active["rows"] = [
        r
        for r in active["rows"]
        if (
            r.get("mbid")
            if mode == "mbid"
            else not engine.is_non_music_channel(
                r["artist"], tags=r["tags"], blocked_channels=radio.channels(cfg)
            )[0]
        )
    ]
    active["batch"] = digest([active["rows"], active["at"], time.time_ns()])
    db.put("radio24", archive)
    db.put("preview24", {})
    return state(db)


def track_record(db):
    cfg = context(db)
    logs = db.get("radio24", [])
    results = [x for x in db.get("artist24", []) if x["scope"] == cfg and x["at"] >= time.time() - 7 * 86400]
    proposed = {norm(r["artist"]) for x in logs for r in x["rows"] if x["at"] >= time.time() - 7 * 86400}
    confirmed = {norm(x["artist"]) for x in results if x["status"] == "Aufgenommen"}
    return {
        "proposed": len(proposed),
        "added": len(confirmed & proposed),
        "pending": sum(x["status"] == "Unbestätigt" for x in results),
    }


def selection(db, cfg, entry, p):
    archive = entry["archive"] if "archive" in entry else db.get("radio24", [])
    batch = next((x for x in archive if x["batch"] == p.get("batch")), None)
    chosen = p.get("ids")
    if (
        not batch
        or not isinstance(chosen, list)
        or not chosen
        or not all(isinstance(item, str) for item in chosen)
        or len(set(chosen)) != len(chosen)
        or not 0 <= time.time() - batch["at"] < cfg["cache_hours"] * 3600
    ):
        raise Review("Empfehlungen oder Auswahl neu laden")
    rows = [r for r in batch["rows"] if r["id"] in chosen]
    if len(rows) != len(chosen):
        raise Review("Ungültige Künstlerauswahl")
    return rows


def add(db, api, ctx, cfg, rows, p, submit):
    if not db.config["enabled"] or not cfg["metadata"] or not cfg["quality"]:
        raise Review("Lidarr sowie Qualitäts- und Metadatenprofil einrichten")
    now = time.time()
    previous = [a for a in db.get("artist24", []) if now - a["at"] < 604800]
    if (
        len(rows) > cfg["batch"]
        or len(previous) + len(rows) > cfg["weekly"]
        or sum(now - a["at"] < 86400 for a in previous) + len(rows) > cfg["daily"]
    ):
        raise Review("Künstlerlimit für Lauf, Tag oder Woche erreicht")
    tags = ids(cfg["tags"])
    if (
        set(tags) & set(db.config["protected_tags"])
        or tags
        and not set(tags) <= {x["id"] for x in api.get("tag")}
    ):
        raise Review("Ungültige oder geschützte Tags")
    requests = []
    for row in rows:
        require_window(ctx)
        if not row.get("mbid"):
            raise Review("Für die gemeinsame Aufnahme ist eine MusicBrainz-ID erforderlich")
        proposal = lidarr_preview(
            api,
            db.config,
            {
                "kind": "artist",
                "term": row["artist"],
                "id": row["mbid"],
                "quality": cfg["quality"],
                "metadata": cfg["metadata"],
            },
        )
        if norm(proposal["record"]["artist"]) != norm(row["artist"]):
            raise Review("Künstlername stimmt mit der MusicBrainz-ID nicht überein")
        proposal["body"]["tags"] = tags
        requests.append(proposal["body"])
    key = digest([context(db), cfg, rows, requests])
    if not submit:
        db.put("preview24", {"key": key, "at": now})
        return {"key": key, "artists": requests}
    old = db.get("preview24", {})
    if (
        p.get("confirm") is not True
        or p.get("key") != key
        or old.get("key") != key
        or not 0 <= now - old["at"] <= 900
    ):
        raise Review("Aufnahmevorschau aktualisieren und bestätigen")
    api.check_idle()
    db.put("preview24", {})
    for i, body in enumerate(requests):
        require_window(ctx)
        marker = "add24:" + digest([db.config["url"], body["foreignArtistId"]])
        if db.get(marker):
            raise Review("Auftrag bereits erteilt. Status in Lidarr prüfen.")
        log = {
            "at": now,
            "scope": context(db),
            "artist": body["artistName"],
            "seeds": rows[i]["seeds"],
            "score": rows[i]["score"],
            "status": "Unbestätigt",
        }
        previous.insert(0, log)
        db.put(marker, "sending")
        db.put("artist24", previous)
        saved = api.call("artist", data=body)
        if saved.get("foreignArtistId") != body["foreignArtistId"] or saved.get("monitored") is not False:
            raise Review("Ergebnis in Lidarr prüfen. Auftrag nicht wiederholen.")
        log["status"] = "Aufgenommen"
        db.put(marker, "created")
        db.put("artist24", previous)
        import discovery25_scorecard
        discovery25_scorecard.capture(db)
    return {"added": len(rows)}


def tick(db, api, ctx):
    due = db.get(ALARM)
    if due is None or time.time() < due or not ctx["media_allowed"]() or db.pending():
        return False
    entry = db.get(STORE, {})
    if (
        entry.get("scope") != context(db)
        or not entry["config"]["scheduled"]
        or not db.config["enabled"]
        or not db.config["recommendations"]
    ):
        db.put(ALARM, None)
        return False
    cfg = DEFAULT|entry["config"]
    db.put(ALARM, time.time() + cfg["hours"] * 3600)
    try:
        result = discover(db, api, ctx, cfg)
        entry["note"] = str(len(result["rows"])) + " Empfehlungen vorgemerkt"
    except (ValueError, TypeError, KeyError, AttributeError, IndexError, RuntimeError, OSError) as exc:
        entry["note"] = str(exc) if isinstance(exc, Review) else "Hörprofil oder Verbindung prüfen"
    db.put(STORE, entry)
    return True


def vectors(db, api, ctx, cfg, p):
    import discovery25_vectors as vect
    from music_lidarr import MissingResource

    profile = db.get("discovery", {}).get("qdrant", {})
    coll = profile.get("scope", "")
    if not cfg["ollama"] or not db.config["enabled"] or not SAFE.fullmatch(coll):
        raise Review("Lidarr, Ollama und eine eigene Qdrant-Sammlung für Künstler einrichten")
    base = origin(profile["url"]) + "/collections/" + coll
    headers = {"Accept": "application/json"}
    if profile.get("secret"):
        headers["api-key"] = ctx["unseal"](profile["secret"])
    rows = {}
    protected = set()
    blocked = {str(x) for x in db.config["protected_tags"]} | set(cfg["blocked_tags"].split(","))
    require_window(ctx)
    seen = set()
    for artist in api.get("artist"):
        mbid = artist.get("foreignArtistId")
        if not MBID.fullmatch(mbid or ""):
            if p.get("retire") is True:
                raise Review("Lidarr-Bestand unvollständig")
            continue
        if mbid.lower() in seen:
            raise Review("Mehrdeutige MusicBrainz-ID in Lidarr")
        seen.add(mbid.lower())
        if blocked.intersection(str(t) for t in (artist.get("tags") or [])):
            protected.add(mbid)
            continue
        name, genres = artist.get("artistName"), artist.get("genres")
        if not name or type(artist.get("monitored")) is not bool:
            protected.add(mbid)
            continue
        if not artist["monitored"]:
            continue
        rows[mbid] = {
            "artist_name": text(name, 240),
            "genres": [text(g, 120) for g in (genres or [])[:25]],
            "musicbrainz_id": mbid,
            "is_monitored_lidarr": True,
            "managed_by": "books-and-audio",
        }
    scope = digest([context(db), cfg["ollama"], cfg["model"], rows])
    start = db.get("vector24", {})
    position = start.get("position", 0) if scope == start.get("scope") and p.get("restart") is not True else 0
    selected = sorted(rows)[position : position + 16]
    tasks = []
    if selected:
        before = vect.retrieve(ctx, base, headers, {vect.point(k) for k in selected}, request)
        for k in selected:
            payload = rows[k]
            payload["books_audio_vector"] = digest(
                [cfg["ollama"], cfg["model"], payload["artist_name"], payload["genres"]]
            )
            existing = before.get(vect.point(k))
            if existing and not vect.owns(existing):
                raise Review("Fremde oder alte Punktkennung. Zuerst Künstlerdaten in Qdrant prüfen.")
            if (
                not existing
                or existing["payload"].get("books_audio_vector") != payload["books_audio_vector"]
                or existing["payload"].get("is_monitored_lidarr") is not True
            ):
                tasks.append(k)
    if tasks:
        prompts = [rows[k]["artist_name"] + " | " + ", ".join(rows[k]["genres"]) for k in tasks]
        model = cfg["model"]
        require_window(ctx)
        try:
            batch = request(cfg["ollama"] + "/api/embed", {}, {}, data={"model": model, "input": prompts})[
                "embeddings"
            ]
        except MissingResource:
            batch = []
            for prompt in prompts:
                require_window(ctx)
                batch.append(
                    request(
                        cfg["ollama"] + "/api/embeddings", {}, {}, data={"model": model, "prompt": prompt}
                    )["embedding"]
                )
        require_window(ctx)
        size = request(base, {}, headers)["result"]["config"]["params"]["vectors"]["size"]
        if (
            not isinstance(batch, list)
            or len(batch) != len(tasks)
            or not 1 <= size <= 8192
            or any(
                not isinstance(v, list)
                or len(v) != size
                or not all(type(x) in (float, int) and math.isfinite(x) for x in v)
                for v in batch
            )
        ):
            raise Review("Embedding und Qdrant-Dimension stimmen nicht überein")
        points = [
            {
                "id": str(uuid.uuid5(uuid.NAMESPACE_URL, "books-and-audio:artist:" + k)),
                "payload": rows[k],
                "vector": v,
            }
            for k, v in zip(tasks, batch)
        ]
        require_window(ctx)
        vect.guarded_upsert(ctx, base, headers, points, request, before)
    if selected:
        vect.remember(db, profile, selected)
        position += len(selected)
        db.put("vector24", {"scope": scope, "position": position})
    answer = {"count": position, "total": len(rows)}
    if position==len(rows) and p.get("retire") is True:
        if not seen:raise Review("Leerer Lidarr-Bestand. Keine Abgänge markieren.")
        answer.update(vect.retire(db,ctx,profile,base,headers,set(rows)|protected))
    return answer


def handle(db, api, ctx, action, p):
    if action == "state":
        return state(db)
    active = state(db)
    if p.get("revision") != active["revision"]:
        raise Review("Einstellungen oder Verbindungen geändert. Neu laden.")
    if action == "save":
        cfg = validate(p["config"])
        if cfg["scheduled"] and (
            p.get("consent") is not True
            or not db.config["enabled"]
            or not db.config["recommendations"]
            or "lastfm" not in db.get("discovery", {})
            or not (history.accounts(cfg) or split(cfg["seeds"]))
        ):
            raise Review(
                "Musik und Last.fm einrichten, Ausgangskünstler wählen und automatische Abfragen bestätigen"
            )
        with db.db:
            db.db.execute("BEGIN IMMEDIATE")
            db.put(STORE, {"scope": context(db), "config": cfg})
            db.put(ALARM, 0 if cfg["scheduled"] else None)
            db.put("radio24", [])
            db.put("samples31.queue", {})
            db.put(radio.ALARM,None)
            db.put(radio.PLAN,{})
        return state(db)
    if active["changed"] or not db.get(STORE):
        raise Review("Hörprofil zuerst für die aktuellen Verbindungen speichern")
    cfg = active["config"]
    if not db.config["recommendations"]:
        raise Review("Empfehlungen zuerst aktivieren")
    if action in ('cancel','simulate_auto','schedule','suggest','update_metadata'):
        if action in ('schedule','suggest','update_metadata'):require_window(ctx)
        return radio.actions(db,api,ctx,cfg,p,action)
    if action=='insights':
        import discovery25_scorecard
        return discovery25_scorecard.scorecard(db,p)
    if action == "stats":
        return track_record(db)
    if action == "curate":
        if p.get("mode") == "refresh":
            require_window(ctx)
        return curate(db, api, ctx, cfg, p)
    if action in ("preview", "report", "sync", "backfill"):
        return history.build(db, api, ctx, cfg, action)
    if action=='samples':
        import discovery25_samples
        return discovery25_samples.queue(db,ctx,active,p)
    require_window(ctx)
    if action == "discover" and p.get("consent") is True:
        return discover(db, api, ctx, cfg)
    if action in ("preview_add", "add", "describe"):
        rows = selection(db, cfg, active, p)
        if action == "describe":
            row = rows[0]
            answer = ctx["ai"](
                "music.recommend",
                {
                    "title": "Charakterisiere den Künstler anhand der Genres. " + ", ".join(row["tags"]),
                    "candidates": [{"id": "artist", "title": row["artist"]}],
                },
            )
            return {"reason": safe(answer.get("reason")) if answer.get("ok") else "Keine KI-Antwort"}
        return add(db, api, ctx, cfg, rows, p, action == "add")
    if action == "full_sync":
        import discovery25_qdrant
        return discovery25_qdrant.handle(db, api, ctx, cfg, p)
    if action == "vectors" and p.get("confirm") is True:
        return vectors(db, api, ctx, cfg, p)
    raise Review("Funktion oder Bestätigung fehlt")
