"""Importarr agent._execute('remove_release') and flow.remove_release,
ported to a single, scoped execution site. The original decision marker
does not perform a mutation. See third_party/importarr for provenance.
"""

import secrets
import time

import imports24
import imports25
import music22
import music_defects
from music_audio import Review, digest, inventory

KEY = "imports25.release:"


def allowed(db, job):
    cfg = imports25.settings(db)
    return bool(
        cfg["agent_remove"]
        and imports24.options(db)["tools"]
        and db.config["block_defects"]
        and db.config["sole_owner"]
        and db.config["gate_confirmed"]
        and db.get("auto")
        and db.get("tested") == digest(db.config)
        and not db.pending()
        and not db.get("imports25.run")
        and job["status"] == "review"
        and job.get("input_snapshot")
        and not job.get("sent_at")
        and not job.get("body")
        and not job.get("work")
        and not job.get("pause23", {}).get("paused")
        and not db.get("imports25.keep:" + job["id"])
        and job["row"].get("indexer")
        and job["row"].get("title")
        and (not cfg["indexers"] or job["row"]["indexer"] in cfg["indexers"])
        and not (job.get("plan") or {}).get("policy_block")
    )


def marker(job, reason):
    return {"tool": "remove_release", "args": {"reason": str(reason or "")[:320]}, "job": job["id"]}


def snapshot(db, ctx, job, api):
    if not allowed(db, job):
        raise Review("Keine aktive Freigabe für eine konkrete KI-Sperrempfehlung.")
    music22.require_window(ctx)
    settings = imports25.settings(db)
    row = job["row"]
    from imports25_files import safe_path
    from imports25_held import protect_paths
    from imports25_queue import evidence

    folder = safe_path(db, row["outputPath"], protect_paths(db))
    proof = evidence(api, row, settings)
    source = inventory(music22.DOWNLOADS, folder, db.config)
    if digest(source) != job["input_snapshot"]:
        raise Review("Download seit der Prüfung verändert.")
    offer = music_defects.release_offer(db, api, ctx, job)
    return offer, digest([job, offer, proof, settings, imports25.scope(db), imports24.options(db)])


def propose(db, ctx, job, api, decision):
    if decision.get("tool") != "remove_release" or decision.get("job") != job["id"]:
        raise Review("Kein gültiger Vorschlag für diese Veröffentlichung.")
    offer, revision = snapshot(db, ctx, job, api)
    pending = dict(ticket=secrets.token_urlsafe(24), at=int(time.time()), revision=revision)
    db.put(KEY + job["id"], pending)
    return dict(
        ticket=pending["ticket"],
        artist=offer["artist"],
        album=offer["album"],
        indexer=offer["indexer"],
        title=job["row"]["title"],
        until=pending["at"] + 300,
    )


def confirm(db, ctx, job, api, p):
    key = KEY + job["id"]
    pending = db.get(key)
    now = int(time.time())
    if not (
        p.get("confirm") is True
        and pending
        and pending["ticket"] == p.get("ticket")
        and 0 <= now - pending["at"] <= 300
    ):
        raise Review("Aktuellen Sperrvorschlag einzeln bestätigen.")
    offer, revision = snapshot(db, ctx, job, api)
    if revision != pending["revision"]:
        raise Review("Sperrvorschlag nicht mehr aktuell.")
    db.put(key, None)
    music_defects.manual_block(db, api, ctx, job, offer, now)
    from imports25_results import emit

    if any(row.get("id") == job["row"]["id"] for row in api.queue()):
        raise Review("Sperre bestätigt, Warteschlangeneintrag noch vorhanden. Keine Wiederholung.")
    emit(
        db,
        ctx,
        kind="Importarr",
        outcome="Veröffentlichung gesperrt",
        tools=["remove_release"],
        title=job["row"]["title"],
        job=job["id"],
        at=now,
    )
    return dict(blocked=job["block_id"], kept=True)
