"""Import confirmed pauses from the Cleaner held_items.json format.

Lidarr Cleaner held_items.py:signature_and_size adapted for already verified,
descriptor-based inventories. No path supplied in a file is opened directly.
"""

import datetime
import hashlib
import secrets
import time
from pathlib import PurePosixPath
from zoneinfo import ZoneInfo

import helpers23
import imports24
import music22
from music_audio import Retry, Review, digest, inventory


def signature_and_size(entries):
    parts = [f"{name}|{st[2]}" for name, st in entries.items()]
    return hashlib.sha1("\n".join(sorted(parts)).encode("utf-8"), usedforsecurity=False).hexdigest(), sum(
        st[2] for st in entries.values()
    )


def stamp(value, zone):
    try:
        when = datetime.datetime.fromisoformat(value)
        if when.tzinfo is None:
            when = when.replace(tzinfo=ZoneInfo(zone))
        return int(when.timestamp())
    except (TypeError, ValueError, OverflowError, OSError):
        raise Review("Ungültiger Zeitstempel im Altbestand.") from None


def migrate(db, ctx, p, revision):
    if (
        not db.config["enabled"]
        or db.pending()
        or not db.config["sole_owner"]
        or not db.config["gate_confirmed"]
    ):
        raise Review("Zuständigkeit, Musikprofil und laufende Übertragungen prüfen.")
    entries = p.get("items")
    if not isinstance(entries, dict) or not 1 <= len(entries) <= 100:
        raise Review("Bis zu 100 Zurückstellungen aus held_items.json wählen.")
    music22.require_window(ctx)
    jobs = {}
    for job in db.jobs(
        "status='review' AND json_extract(data,'$.config')=?", (digest(db.config),), limit=-1
    ):
        path = job["row"].get("outputPath")
        if path in entries and helpers23._selectable(db, job):
            jobs[path] = None if path in jobs else job
    now = int(time.time())
    accepted = {}
    zone = imports24.options(db)["zone"]
    for path, entry in entries.items():
        job = jobs.get(path)
        if not job or job.get("pause23") or not job.get("input_snapshot"):
            continue
        if (
            not isinstance(entry, dict)
            or entry.get("folder") != path
            or type(entry.get("retries")) is not int
            or not 0 <= entry["retries"] <= 100000
        ):
            raise Review("Anzahl der Versuche oder Pfad ungültig.")
        first, last = (stamp(entry.get(k), zone) for k in ("first_held", "last_checked"))
        if not 0 < first <= last <= now + 60:
            raise Review("Zeitliche Reihenfolge der Altbestände prüfen.")
        music22.require_window(ctx)
        try:
            files = inventory(music22.DOWNLOADS, music22.folder_of(job["row"], db.config), db.config)
        except (Retry, Review, OSError):
            continue
        if (
            digest(files) != job["input_snapshot"]
            or any(imports24.guard(db.config, PurePosixPath(path) / name) for name in files)
            or signature_and_size(files) != (entry.get("signature"), entry.get("bytes"))
        ):
            continue
        accepted[job["id"]] = dict(
            signature=digest(job), first=first, last=last, count=entry["retries"], title=job["row"]["title"]
        )
    token = digest([revision, accepted, entries])
    if not p.get("confirm"):
        ticket = secrets.token_urlsafe(24)
        db.put("imports24.held", dict(ticket=ticket, signature=token, until=now + 180))
        return dict(
            ticket=ticket,
            titles=[s["title"] for s in accepted.values()],
            unmatched=len(entries) - len(accepted),
        )
    receipt = db.get("imports24.held", {})
    if (
        p["confirm"] is not True
        or not accepted
        or receipt.get("ticket") != p.get("ticket")
        or receipt.get("signature") != token
        or receipt.get("until", 0) <= now
    ):
        raise Review(helpers23.CHANGED)
    with db.db:
        db.db.execute("BEGIN IMMEDIATE")
        db.put("imports24.held", {})
        for key, data in accepted.items():
            job = db.job(key)
            if not job or data["signature"] != digest(job):
                raise Review(helpers23.CHANGED)
            job["pause23"] = dict(
                first=data["first"],
                last=data["last"],
                count=data["count"],
                paused=True,
                row=digest(job["row"]),
            )
            db.save(job, "review", job["reason"])
        helpers23._log(db, "held", len(accepted), now)
    return helpers23._state(db, {})
