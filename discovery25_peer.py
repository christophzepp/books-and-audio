"""Bounded slskd searches. User confirms the complete query list once.
Track count bounds and grouping ported from Tubifarry's Soulseek
SlskdRequestGenerator.cs and SlskdIndexerParser.cs. Never send a download here.
"""

import math
import re
import time
from pathlib import PurePosixPath

import discovery23_sources as old
from music22 import require_window
from music_audio import Review, digest, norm

PLAN = "slskd25"
ALARM = PLAN + "Due"


def options(p):
    from music_transfer25 import date_gate

    cfg = {}
    for k, default, lo, hi in [("slots", 1, 1, 4), ("retry", 2, 0, 10), ("before", 0, 0, 365)]:
        n = p.get(k, default)
        if type(n) != int or not lo <= n <= hi:
            raise Review("slskd-Vorgabe prüfen · " + k)
        cfg[k] = n
    cfg["count_mode"] = p.get("count_mode", "exact")
    cfg["editions"] = p.get("editions", "")
    cfg["published"] = p.get("published", "")
    cfg["priority"] = p.get("priority") is True
    cfg["fallback"] = p.get("fallback") is True
    if cfg["count_mode"] not in ("lower", "exact", "unfitting", "off") or not isinstance(
        cfg["editions"], str
    ):
        raise Review("Filter für Ausgaben prüfen")
    if cfg["editions"] and not re.fullmatch(r"[1-9]\d{0,2}(?:\s*,\s*[1-9]\d{0,2}){0,15}", cfg["editions"]):
        raise Review("Titelzahlen verschiedener Ausgaben mit Komma trennen")
    if cfg["published"] and (
        not isinstance(cfg["published"], str) or not re.fullmatch(r"\d{4}-\d\d-\d\d", cfg["published"])
    ):
        raise Review("Veröffentlichung als JJJJ-MM-TT eingeben")
    cfg["not_before"] = date_gate(cfg["published"], cfg["before"])
    return cfg


def match_count(active, n):
    if n < active["tracks"]:
        return False
    mode = active.get("count_mode", "exact")
    counts = {int(x) for x in active.get("editions", "").split(",") if x}
    if active.get("exact"):
        counts.add(active["exact"])
    if mode == "off" or not counts:
        return True
    if n < min(counts):
        return False
    if mode == "exact":
        return n in counts
    most = max(counts)
    return mode == "lower" or n <= most + max(2, math.ceil(math.log(most) * 1.67))


def directory(path):
    return PurePosixPath(path.replace("\\", "/")).parent


def state(db):
    job = db.get(PLAN, {})
    if not job or job["scope"] != digest(db.get("discovery", {}).get("slskd")):
        return {}
    return {
        "revision": digest(job),
        "note": job["note"],
        "due": db.get(ALARM),
        "requests": [
            {"id": i["id"], "term": i["term"], "count": i.get("count"), "status": i["status"]}
            for i in job["requests"]
        ],
        "remaining": len(job["queries"]),
    }


def persist(db, job, due):
    with db.db:
        db.db.execute("BEGIN IMMEDIATE")
        db.put(PLAN, job)
        db.put(ALARM, due)


def handle(db, ctx, action, p):
    if action.startswith("templates_"):
        return templates(db, action[10:], p)
    current = state(db)
    if action == "get":
        return current
    if current.get("revision") != p.get("revision"):
        raise Review("Suchgruppe neu laden")
    if action == "stop" and p.get("confirm") is True and current:
        job = db.get(PLAN)
        job.update(queries=[], note="Weitere Suchanfragen angehalten")
        persist(db, job, None)
        return state(db)
    if action == "results" and current:
        record = next((x for x in db.get(PLAN)["requests"] if x["id"] == p.get("id")), None)
        if not record:
            raise Review("Unbekannte Suchkennung")
        return old.results(db, ctx, p, record)
    if action != "start" or p.get("consent") is not True:
        raise Review("Suchgruppe freigeben")
    if current.get("due") is not None:
        raise Review("Bereits eine Suchgruppe offen")
    require_window(ctx)
    if not db.config["enabled"]:
        raise Review("Musik-Worker aktivieren")
    cfg = old.profile(db)
    terms = old.terms(p)
    rules = options(p)
    if terms != p.get("terms"):
        raise Review("Begriffe erneut bestätigen")
    if not rules["fallback"]:
        terms = terms[: rules["slots"]]
    data = {k: p[k] for k in (*old.LIMITS, "exact", "minimum") if k in p}
    for key, (a, b) in dict(old.LIMITS, exact=(0, 500), minimum=(1, 50)).items():
        n = data.get(key, 0 if key == "exact" else 1)
        if type(n) is not int or not a <= n <= b:
            raise Review("Grenzen der Suchgruppe prüfen")
        data[key] = n
    job = {
        "scope": digest(cfg),
        "queries": terms,
        "requests": [],
        "params": data | rules,
        "at": int(time.time()),
        "note": "Freigegeben",
    }
    persist(db, job, 0)
    tick(db, ctx)
    return state(db)


def tick(db, ctx):
    due = db.get(ALARM)
    now = int(time.time())
    if due is None or now < due or not ctx["media_allowed"]() or db.pending():
        return False
    job = db.get(PLAN, {})
    if (
        not job
        or job["scope"] != digest(db.get("discovery", {}).get("slskd"))
        or not db.config["enabled"]
        or not db.config["recommendations"]
    ):
        db.put(ALARM, None)
        return False
    if now - job["at"] >= 86400:
        job["note"] = "Freigabe abgelaufen"
        persist(db, job, None)
        return True
    active = 0
    done = False
    cfg = job["params"]
    for entry in job["requests"]:
        if entry["status"] == "Abgeschlossen":
            done |= entry.get("count", 0) >= cfg["minimum"]
            continue
        if entry["status"] == "Prüfung nötig":
            continue
        if now >= entry["at"] + entry["seconds"]:
            try:
                reply = old.results(db, ctx, entry, entry, publish=False)
                entry.update(status="Abgeschlossen", count=len(reply["rows"]))
                done |= entry["count"] >= cfg["minimum"]
                continue
            except (KeyError, AttributeError, TypeError, RuntimeError, ValueError, OSError):
                # Poll again by the SAME ID. Never submit blind duplicates.
                entry["errors"] = entry.get("errors", 0) + 1
                if entry["errors"] > cfg["retry"]:
                    entry["status"] = "Prüfung nötig"
                    continue
        active += 1
    if done:
        job["queries"] = []
    if not active and not job["queries"]:
        job["note"] = "Suche beendet. Ergebnisse einzeln zur Übernahme prüfen."
        persist(db, job, None)
        return True
    if active == 0 or len(job["requests"]) < cfg["slots"]:
        for _ in range(cfg["slots"] - active):
            if not job["queries"]:
                break
            term = job["queries"][0]
            quota = db.get("discovery-limits", {"count": 3, "seconds": 3600})
            recent = [x for x in db.get("discovery-searches", []) if now - x["stamp"] < quota["seconds"]]
            if len(recent) >= quota["count"] or any(
                x["id"] == digest(["peerSearch", norm(term)]) for x in recent
            ):
                job["note"] = "Gemeinsame Suchgrenze erreicht"
                persist(
                    db, job, now + 60 if active else min(x["stamp"] for x in recent) + quota["seconds"] + 1
                )
                return True
            try:
                old.start(db, ctx, dict(cfg, term=term, consent=True), job=job)
            except (KeyError, AttributeError, TypeError, RuntimeError, ValueError, OSError):
                job["note"] = "Suchfreigabe prüfen. Kein automatischer Neuversand."
                persist(db, job, None)
                return True
    job["note"] = "Ergebnisse werden geprüft"
    persist(db, job, now + cfg["seconds"])
    return True


def templates(db, action, p):
    """Reusable TemplateEngine expressions. Store neither searches nor permission."""
    profile = old.profile(db)
    store = "peerTemplates25"
    entry = db.get(store, {})
    scope = digest(profile)
    rules = entry.get("values", {}) if scope == entry.get("scope") else {}
    revision = digest([scope, rules])
    if action == "list":
        return {"rows": rules, "revision": revision}
    if p.get("revision") != revision or p.get("confirm") is not True:
        raise Review("Aktuelle Vorlagen laden und Änderung bestätigen")
    name = old.text(p.get("name"), 64)
    if not name or not name[0].isalpha() or name in {"prototype", "constructor"}:
        raise Review("Vorlagenname muss mit einem Buchstaben beginnen")
    if action == "save":
        template = old.text(p.get("template"), 500)
        old.terms({"template": template, "singer": "Interpret", "year": "2025", "term": "Album"})
        if len(rules) >= 25 and name not in rules:
            raise Review("Maximal 25 Vorlagen speichern")
        rules[name] = template
    elif action == "remove" and name in rules:
        del rules[name]
    else:
        raise Review("Unbekannte Suchvorlage")
    db.put(store, {"values": rules, "scope": scope})
    return templates(db, "list", {})


def group(db, ctx, p, confirm):
    """Build the whole selected group from a single response, then reserve all or none."""
    import music_transfer22 as client
    from music_discovery import MBID, selection

    source, rows = selection(db, p)
    if source != "slskd" or not 1 <= len(rows) <= 25:
        raise Review("Bis zu 25 slskd-Titel auswählen")
    cfg, remote, scope = client.profile(db, source)
    search = db.get("suggestions").get("search", "")
    if not MBID.fullmatch(search):
        raise Review("Suchkennung prüfen")
    require_window(ctx)
    base, _, headers = client.client(remote, ctx, source)
    responses = client.request(base + "/api/v0/searches/" + search + "/responses", {}, headers)
    if not isinstance(responses, list):
        raise Review("Suchantwort prüfen")
    args = [{"batch": p["batch"], "ids": [row["id"]]} for row in rows]
    checks = [client.preview(db, ctx, item, False, True, responses) for item in args]
    key = digest([args, scope, checks])
    if not confirm:
        db.put("peerGroup25", {"key": key, "at": time.time()})
        return {
            "rows": checks,
            "key": key,
            "folder": str(
                PurePosixPath(db.config["inbox"]) / cfg["folder"] / cfg.get("subfolder", "books-audio")
            ),
        }
    checked = db.get("peerGroup25", {})
    if (
        p.get("authorized") is not True
        or p.get("key") != key
        or checked.get("key") != key
        or not 0 <= time.time() - checked["at"] < 600
    ):
        raise Review("Berechtigung für alle vorgeschlagenen Titel bestätigen")
    with db.db:
        db.db.execute("BEGIN IMMEDIATE")
        records = [client.preview(db, ctx, item, True, True, responses) for item in args]
        require_window(ctx)
        db.put("peerGroup25", {})
    return {"jobs": records}


def empty(db, api, ctx, p, confirm, *, scheduled=False):
    """Remove only an empty, evidenced UUID directory after a completed copy."""
    import os
    import stat

    import imports25_files as fs
    import music_transfer22 as client
    from music_batch import check_overlap
    from music_discovery import MBID

    key = p.get("id", "")
    if not MBID.fullmatch(key):
        raise Review("Auftragskennung prüfen")
    job = db.get("transfer:" + key, {})
    cfg, _, scope = client.profile(db, "slskd")
    if (
        job.get("source") != "slskd"
        or job.get("scope") != scope
        or job.get("state") != "ready"
        or not job.get("folder_proof")
        or not job.get("entry")
        or db.pending()
        or key in db.get("transfer-open", [])
        or job.get("removed_dir")
    ):
        raise Review("Nur abgeschlossene, gesicherte Aufträge mit Ordnernachweis")
    folder, dev, ino = job["folder_proof"]
    path = PurePosixPath(folder)
    if path.name != key or not path.is_relative_to(PurePosixPath(cfg["folder"]) / cfg["subfolder"]):
        raise Review("Unerwarteter Auftragsordner")
    absolute = PurePosixPath(db.config["inbox"]) / path
    require_window(ctx)
    jobs = api.queue()
    for entry in jobs:
        location = entry.get("outputPath")
        if not isinstance(location, str) or not location.startswith("/") or ".." in location.split("/"):
            raise Review("Kein verlässlicher Pfad für einen aktiven Download")
    check_overlap(absolute, jobs, None, None)
    with fs.directory(fs.root(write=True), path.parent) as fd:
        st = os.stat(path.name, dir_fd=fd, follow_symlinks=False)
        if (
            not stat.S_ISDIR(st.st_mode)
            or st.st_dev != dev
            or st.st_ino != ino
            or time.time() - st.st_mtime < 86400
        ):
            raise Review("Ordner geändert oder noch keine 24 Stunden alt")
        with fs.directory(fs.root(write=True), path) as d:
            if os.listdir(d):
                raise Review("Restdateien gefunden. Ordner bleibt bestehen.")
        now = time.time()
        proof = digest([job, st.st_mtime_ns, scope])
        if not confirm:
            db.put("empty25", {"key": proof, "at": now})
            return {"folder": str(absolute), "key": proof}
        old = db.get("empty25", {})
        if scheduled and cfg.get("auto_empty") is not True:
            raise Review("Automatische Bereinigung deaktiviert")
        if not scheduled and not (
            p.get("confirm") is True
            and p.get("key") == proof == old.get("key")
            and 0 <= now - old["at"] < 300
        ):
            raise Review("Leeren Ordner erneut bestätigen")
        require_window(ctx)
        current = os.stat(path.name, dir_fd=fd, follow_symlinks=False)
        if (current.st_dev, current.st_ino, current.st_mtime_ns) != (dev, ino, st.st_mtime_ns):
            raise Review("Ordner seit der Prüfung verändert")
        os.rmdir(path.name, dir_fd=fd)
    job["removed_dir"] = True
    client.save(db, job)
    return {"removed": True}


def sweep(db, api, ctx):
    """At most one pass a day over tracked jobs. Never walk the media tree."""
    now = int(time.time())
    due = db.get("slskd25Cleanup")
    cfg = db.get("transfer-settings", {})
    if (
        due is None
        or now < due
        or not ctx["media_allowed"]()
        or db.pending()
        or not db.config["enabled"]
        or not db.config["recommendations"]
    ):
        return False
    if not cfg.get("auto_empty") or "slskd" not in cfg.get("enabled", []):
        db.put("slskd25Cleanup", None)
        return False
    db.put("slskd25Cleanup", now + 86400)
    for key in db.get("transfer-recent", [])[:50]:
        job = db.get("transfer:" + key, {})
        if not job.get("folder_proof") or job.get("removed_dir") or now - job.get("created", now) < 86400:
            continue
        try:
            empty(db, api, ctx, {"id": key}, True, scheduled=True)
        except (OSError, ValueError):
            continue
    return True


def retry(db, ctx, job, cfg, remote, folder, item):
    """Restricted SlskdRetryHandler (TypNull, MIT). Never resend after an
    ambiguous response, partial transfer, rejection or deliberate stop.
    """
    import uuid

    import music_transfer22 as client
    import music_transfer24 as extra

    now = time.time()
    diagnosis = digest([job["transfer"], item["state"], item["bytesTransferred"]])
    history = job.get("failed_transfers", [])
    if now - job["created"] >= cfg.get("peer_hours_limit", 24) * 3600:
        raise Review("Zeitlimit für erneute Übertragung überschritten")
    if job.get("failure") != diagnosis:
        delay = 60 * (1 + len(history))
        job.update(
            failure=diagnosis,
            retry_after=now + delay,
            next=now + delay,
            reason="Leere Übertragung fehlgeschlagen. Status vor Wiederholung erneut prüfen.",
        )
        return
    if now < job["retry_after"]:
        job["next"] = job["retry_after"]
        return
    desc = job["desc"]
    require_window(ctx)
    if client.descriptor(job["row"], "slskd", desc["search"], remote, ctx) != desc:
        raise Review("Original hat sich vor Wiederholung verändert")
    empty_for_retry(cfg, folder)
    recent = [t for t in db.get("transfer-quota", []) if now - t < 86400]
    if sum(now - t < cfg["seconds"] for t in recent) >= cfg["count"]:
        raise Review("Übertragungslimit vor Wiederholung erreicht")
    peers = extra.quota(db, desc, cfg, now, replacing=job["id"])
    require_window(ctx)
    repeated = dict(
        job,
        remote_id=str(uuid.uuid4()),
        failed_transfers=history + [job["transfer"]],
        state="queued",
        next=now,
        reason=f"Wiederholung {len(history) + 1} nach bestätigtem Fehler vorgemerkt",
    )
    for key in ("failure", "transfer", "retry_after"):
        repeated.pop(key)
    with db.db:
        db.db.execute("BEGIN IMMEDIATE")
        db.put("peer24", peers)
        db.put("transfer-quota", recent + [now])
        client.save(db, repeated)
    job.clear()
    job.update(repeated)


def empty_for_retry(cfg, folder):
    import os

    import imports25_files as fs
    import music22

    with fs.directory(music22.DOWNLOADS, PurePosixPath(cfg["folder"])):
        pass
    try:
        with fs.directory(music22.DOWNLOADS, folder) as fd:
            if os.listdir(fd):
                raise Review("Auftragsordner enthält bereits Daten")
    except FileNotFoundError:
        pass
