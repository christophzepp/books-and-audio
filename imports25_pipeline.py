"""Lidarr Cleaner run_pipeline / resolve_run_options, adapted for the BA worker.

Planning executes the local queue preparation inside a rolled-back savepoint.
A confirmed run rebuilds all evidence and commits the same jobs together.
External changes remain behind each worker's own preflight.
"""

import secrets
import time

import imports24
import imports25
import imports25_mapper
import music_batch
from music_audio import Review, digest

KEY = "imports25.pipeline"


def prepare(db, api, ctx, request, productive):
    music_batch.check_window(ctx)
    if db.get("imports25.run") or db.get("imports24.active") or db.pending() or db.get("error"):
        raise Review("Lauf oder offene Übermittlung zuerst abschließen.")
    cfg = imports25.settings(db)
    if productive and not imports25.permitted(db, cfg):
        raise Review("Testimport und Zuständigkeit aller Clients prüfen.")
    opts = request["options"]
    target = request["target"]
    now = int(time.time())
    snapshot = imports25.preview(db, ctx, api, dict(options=opts, target=target), now)
    choices = [r for r in snapshot["rows"] if r["action"] in cfg["auto"]][: cfg["limit"]]
    if productive and choices:
        imports25.start(
            db, ctx, api, dict(confirm=True, token=snapshot["token"], keys=[r["key"] for r in choices]), now
        )
    inputs = []
    prior = {task["id"] for task in db.get("batch", [])}
    if not target and opts.get("scope") in ("both", "folders", "blackhole"):
        for name, entry in db.get("inputs", {}).items():
            if not entry.get("enabled") or entry.get("kind") == "tidarr":
                continue
            if opts.get("scope") == "blackhole" and entry["folder"] != cfg["blackhole"]:
                continue
            music_batch.check_window(ctx)
            result = music_batch.inspect_folder(db, api, ctx, name)
            inputs.append(dict(name=name, kind=entry["kind"], added=result["added"], total=result["total"]))
    tasks = sorted(t["id"] for t in db.get("batch", []) if t["id"] not in prior)
    if request["mapper"] and (db.get("mapper23_active") or target or opts.get("scope") != "both"):
        raise Review("Beets-Prüfung nur beim vollständigen Lauf ohne Filter.")
    mapper = []
    if request["mapper"]:
        # Never replace another unfinished scan or a pending recovery.
        active = db.get(imports25_mapper.RUN, {})
        if active and (active.get("active") or not active.get("finished")):
            raise Review("Vorhandenen Beets-Stapel zuerst abschließen.")
        fresh = imports25_mapper.fresh(db, api, ctx, dict(refresh=True))
        mapper = [
            (r["folder"], r["group"])
            for r in db.get(imports25_mapper.RUN)["rows"]
            if r["state"] == "outside"
        ]
        if productive:
            imports25_mapper.resume(
                db, api, ctx, dict(revision=fresh["revision"], external=True, confirm=True, flags={})
            )
    tuning = imports24.options(db)
    if target:
        tuning = dict(tuning, term=target)
        imports24.validate(tuning, imports24.status(db)["filters"])
    run = imports24.start(db, tuning, now, not productive, "Gesamtlauf")
    body = dict(
        inputs=inputs,
        mapper=len(mapper),
        mapper_enabled=request["mapper"],
        planned=len(choices),
        rechecks=run["total"],
        tasks=len(tasks),
        changes=choices,
        findings=len(snapshot["rows"]),
    )
    fingerprint = digest(
        [
            imports25.scope(db),
            cfg,
            request,
            body,
            mapper,
            tasks,
            tuning,
            run["items"],
            imports25_mapper.signature(db),
        ]
    )
    return body, fingerprint


def handle(db, api, ctx, action, p):
    preview = action == "preview"
    if preview:
        options = p.get("options", {})
        if not isinstance(options, dict) or not set(options) <= {
            "scope",
            "filtered",
            "workers",
            "extra_filters",
        }:
            raise Review("Unbekannte Optionen.")
        request = dict(
            options={"scope": "both", **options}, target=p.get("target", ""), mapper=p.get("mapper") is True
        )
    elif action == "start":
        plan = db.get(KEY)
        if (
            not plan
            or p.get("token") != plan["token"]
            or p.get("confirm") is not True
            or plan["until"] <= time.time()
        ):
            raise Review("Aktuelle freigegebene Vorschau erforderlich.")
        request = plan["request"]
        if request["mapper"] and p.get("external") is not True:
            raise Review("Beets-Übermittlung an MusicBrainz gesondert bestätigen.")
    else:
        raise Review("Gesamtlauf unbekannt.")
    db.db.execute("SAVEPOINT complete25")
    try:
        summary, fingerprint = prepare(db, api, ctx, request, not preview)
        if preview:
            db.db.execute("ROLLBACK TO complete25")
            ticket = dict(
                request=request,
                token=secrets.token_urlsafe(24),
                until=int(time.time()) + 600,
                fingerprint=fingerprint,
            )
            db.put(KEY, ticket)
            return dict(summary, token=ticket["token"], until=ticket["until"], dry=True)
        if fingerprint != plan["fingerprint"] or plan["until"] <= time.time():
            raise Review("Aufträge seit Vorschau geändert. Erneut prüfen.")
        music_batch.check_window(ctx)
        db.put(KEY, {})
        return dict(summary, dry=False, started=True)
    except BaseException:
        db.db.execute("ROLLBACK TO complete25")
        raise
    finally:
        db.db.execute("RELEASE complete25")
