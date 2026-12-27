"""Powarr fd876703 api/v1/imports.py _enqueue_accepts and _accept_worker.

Replace the original process-global queue with the existing NVMe store. Every
entry has a separately validated preview and a one-use, profile-bound proof.
The dispatcher persists manualSent23 *before* submitting to a provider.
"""

import secrets
import time

import discovery23_manual as manual
import discovery24_queue as queue
import discovery25_rules as rules
import music_care as care
from music22 import require_window
from music_audio import Review, digest

DRAFTS = "copyDrafts25:"
QUEUE = "copyQueue25"
DUE = "copyQueueDue25"
OPEN = ("Wartet", "Prüfe Ergebnis")
BOUND = 50


def scope(db, ctx, svc):
    manual.route(svc)
    rev = care.profile_scopes(ctx).get(svc)
    grant = db.get("manual23:" + svc, {})
    if not rev or grant.get("scope") != rev:
        raise Review("Für diesen Dienst sind keine Kopierimporte erlaubt")
    return rev, digest([rev, grant, db.config, rules.get(db, svc, rev)])


def checked(db, ctx, job):
    svc = job["service"]
    rev, current = scope(db, ctx, svc)
    if current != job["binding"] or rev != job["scope"]:
        raise Review("Freigabe oder Profil wurde geändert")
    candidate = db.get(queue.STORE + svc, {}).get(job["case"])
    if (
        not candidate
        or candidate["scope"] != rev
        or candidate.get("status") != "suggested"
        or candidate.get("entry") != job["entry"]
        or candidate.get("pair") != job["pair"]
    ):
        raise Review("Vorschlag abgelehnt, geändert oder nicht mehr aktuell")
    return candidate


def summary(db, ctx):
    jobs = db.get(QUEUE, [])
    ids = care.profile_scopes(ctx)
    return {
        "rows": [
            {k: v for k, v in j.items() if k in ("service", "title", "status", "at", "note", "id")}
            for j in jobs
            if j["scope"] == ids.get(j["service"])
        ],
        "revision": digest(jobs),
    }


def save(db, jobs, now):
    active = [j for j in jobs if j["status"] in OPEN]
    finished = [j for j in jobs if j["status"] not in OPEN]
    with db.db:
        db.db.execute("BEGIN IMMEDIATE")
        db.put(QUEUE, active + finished[-100:])
        db.put(DUE, now if active else None)


def handle(db, ctx, action, p):
    now = int(time.time())
    if action == "list":
        return summary(db, ctx)
    jobs = db.get(QUEUE, [])
    if action == "cancel":
        state = summary(db, ctx)
        if (
            p.get("confirm") is not True
            or state["revision"] != p.get("revision")
            or p.get("id") not in {j["id"] for j in state["rows"] if j["status"] == "Wartet"}
        ):
            raise Review("Stapel neu laden und Abbruch bestätigen")
        for job in jobs:
            if job["id"] == p["id"]:
                job.update(status="Abgebrochen")
        save(db, jobs, now)
        return summary(db, ctx)
    svc = p["service"]
    rev, binding = scope(db, ctx, svc)
    drafts = {
        k: v
        for k, v in db.get(DRAFTS + svc, {}).items()
        if 0 <= now - v["at"] <= 300 and v["binding"] == binding
    }
    if action == "preview":
        require_window(ctx)
        case = db.get(queue.STORE + svc, {}).get(p["case"])
        if not case or not case.get("entry") or not case.get("pair"):
            raise Review("Vorschläge neu prüfen")
        job = {
            "scope": rev,
            "binding": binding,
            "service": svc,
            "case": p["case"],
            "entry": case["entry"],
            "pair": case["pair"],
            "at": now,
        }
        checked(db, ctx, job)
        result = manual.dispatch(db, ctx, job, False)
        preview = db.get("manualPreview23")
        db.put("manualPreview23", None)
        ticket = secrets.token_hex(16)
        drafts[ticket] = dict(job, proof=preview["proof"], receipt=preview["receipt"], title=result["title"])
        db.put(DRAFTS + svc, dict(list(drafts.items())[-BOUND:]))
        return dict(result, key=ticket)
    if action != "enqueue" or p.get("confirm") is not True:
        raise Review("Auswahl bestätigen")
    tokens = p["tickets"]
    if (
        not isinstance(tokens, list)
        or not 1 <= len(tokens) <= BOUND
        or any(not isinstance(k, str) or k not in drafts for k in tokens)
    ):
        raise Review("Bis zu 50 aktuelle Vorschauen auswählen")
    pending_set = {j["receipt"] for j in jobs if j["status"] in OPEN}
    added = 0
    for ticket in tokens:
        item = drafts[ticket]
        checked(db, ctx, item)
        if item["receipt"] in pending_set:
            continue
        if db.get("manualSent23:" + item["receipt"]):
            raise Review("Bereits eingereicht")
        pending_set.add(item["receipt"])
        jobs.append(dict(item, id=secrets.token_hex(16), status="Wartet", at=now))
        added += 1
    if len(pending_set) > BOUND:
        raise Review("Laufenden Stapel zuerst abschließen")
    db.put(DRAFTS + svc, {k: v for k, v in drafts.items() if k not in tokens})
    save(db, jobs, now)
    return dict(summary(db, ctx), added=added, coalesced=len(tokens) - added)


def tick(db, ctx):
    now = int(time.time())
    if not db.config["enabled"] or db.pending() or not ctx["media_allowed"]():
        return False
    jobs = db.get(QUEUE, [])
    pending = {}
    for job in jobs:
        if job["status"] in OPEN:
            pending.setdefault(job["service"], job)
    if not pending:
        db.put(DUE, None)
        return False
    for svc, job in pending.items():
        key = job["receipt"]
        if job.get("retry", 0) > now:
            continue
        try:
            if care.profile_scopes(ctx).get(svc) != job["scope"]:
                raise Review("Profil geändert")
            if db.get("manualSent23:" + key):
                item = next((x for x in db.get("manualLog23", []) if x["key"] == key), None)
                if item and item["status"] == "Bestätigt":
                    job.update(status="Bestätigt")
                elif now - job["at"] >= 86400 or not item:
                    job.update(status="Prüfung nötig", note="Erfolgsbeleg fehlt. Kein erneuter Versand.")
                else:
                    job.update(status="Prüfe Ergebnis", retry=now + 60)
                    manual.verify(db, ctx, {"key": key})
                    job.update(status="Bestätigt")
            else:
                if job["status"] != "Wartet" or not 0 <= now - job["at"] < 86400:
                    raise Review("Freigabe abgelaufen. Einzelauftrag prüfen.")
                checked(db, ctx, job)
                opts = rules.get(db, svc, job["scope"])
                if not rules.in_window(opts):
                    continue
                if any(
                    x["service"] == svc and x["scope"] == job["scope"] and x["status"] != "Bestätigt"
                    for x in db.get("manualLog23", [])
                ):
                    raise Review("Offener Import im Verlauf. Zuerst prüfen.")
                preview = manual.dispatch(db, ctx, job, False)
                saved = db.get("manualPreview23")
                if saved["proof"] != job["proof"] or saved["receipt"] != key:
                    db.put("manualPreview23", None)
                    raise Review("Datei oder Ziel geändert. Neue Vorschau erforderlich.")
                checked(db, ctx, job)
                manual.dispatch(db, ctx, dict(job, key=preview["key"], confirm=True), True)
                job.update(status="Prüfe Ergebnis", retry=now + 30)
        except (ValueError, TypeError, KeyError, AttributeError, OSError, RuntimeError) as exc:
            if job["status"] != "Prüfe Ergebnis" or not job.get("retry", 0) > now:
                job.update(
                    status="Prüfung nötig",
                    note=str(exc) if isinstance(exc, Review) else "Prüfung fehlgeschlagen",
                )
        save(db, jobs, now + 15)
        return True
    db.put(DUE, now + 30)
    return False
