"""Importarr flow.py give_up, agent.py run_agent and notify.py, in-process.
The outcome comes from verified receipts. The model cannot mark an import
successful. Reports are scoped, bounded, and do not contain tool arguments.
"""

import logging
import time

from imports24 import key
from music_audio import digest

STORE = "imports25.results"
STATES = {
    "review": "Prüfung erforderlich",
    "sent": "Zielbeleg ausstehend",
    "sending": "Übermittlung vorgemerkt",
    "uncertain": "Bestätigung unklar",
    "verified": "Durch Lidarr bestätigt",
    "quarantine": "Defekt isoliert",
    "ready": "Bereit zur Freigabe",
}
TOOLS = {
    "manualimport_get",
    "artist_albums",
    "get_artist",
    "history",
    "tags",
    "find_library_artists",
    "finish",
    "remove_release",
    "get_album",
    "update_manual_import",
    "commit_import",
}


def emit(
    db,
    ctx,
    *,
    kind,
    outcome,
    title="",
    job=None,
    at=None,
    tools=(),
    classification=None,
    count=None,
    selection="",
    dry=False,
    error=False,
    notify=True,
):
    """Failures in an optional reporter must never replay a submitted action."""
    try:
        from imports25 import settings

        cfg = settings(db)
        row = dict(
            scope=key(db),
            at=at if at is not None else int(time.time()),
            kind=kind,
            outcome=outcome,
            title=str(title or "")[:180],
            selection=str(selection or "")[:180],
            job=job,
            tools=[t for t in tools if t in TOOLS][:16],
            classification=classification,
            count=count,
            dry=bool(dry),
            error=bool(error),
        )
        row["ref"] = digest(row)[:20]
        results = db.get(STORE, [])
        if any(r["ref"] == row["ref"] for r in results):
            return
        db.put(STORE, [row, *results[:199]])
        level = (
            logging.ERROR if error else logging.WARNING if outcome in ("Offen", "Prüfung") else logging.INFO
        )
        minimum = getattr(logging, cfg["log"])
        logger = logging.getLogger(__name__)
        if level >= minimum:
            logger.log(level, "Importprüfung · %s · %s · %s", kind, outcome, row["ref"])
        if minimum == logging.DEBUG:
            logger.debug("Werkzeuge %d · Ausführung simuliert %s", len(row["tools"]), row["dry"])
        if cfg["notify_all"] and notify:
            # Paths, model text, titles and external IDs stay in the local UI.
            msg = " · ".join([kind, outcome, "Bericht " + row["ref"]])
            ctx["notify"]("imports25-result-" + row["ref"], msg, "info")
    except Exception:
        logging.getLogger(__name__).warning("Importbericht oder Benachrichtigung nicht bestätigt.")


def report(db):
    rows = []
    scope = key(db)
    counts = {}
    for entry in db.get(STORE, []):
        if entry["scope"] != scope:
            continue
        row = {k: v for k, v in entry.items() if k not in ("scope", "job")}
        job = db.job(entry["job"]) if entry["job"] else None
        if job and job.get("config") == digest(db.config):
            status = job.get("status")
            row["proof"] = STATES.get(status, "Noch offen")
            row["verified"] = status == "verified"
            row["updated"] = job.get("updated")
        outcome = row.get("proof", row["outcome"])
        counts[outcome] = counts.get(outcome, 0) + 1
        rows.append(row)
    return dict(rows=rows, counts=counts, total=len(rows))


def analysis(db, ctx, job, result):
    selected = result.get("proposal", {})
    tools = ["manualimport_get"]
    if "albums" in result:
        tools.append("artist_albums")
    tools.extend(t["tool"] for t in result.get("rounds", []))
    if result.get("suggestion"):
        tools.append("get_album")
    if selected:
        tools.append("update_manual_import")
    outcome = (
        "Sperre zur Freigabe"
        if result.get("removal")
        else "Vorschlag zur Freigabe"
        if selected.get("ticket")
        else "Zuordnung offen"
        if result.get("classification") == "mapping"
        else "Analyse abgeschlossen"
    )
    emit(
        db,
        ctx,
        kind="Importarr",
        outcome=outcome,
        job=job["id"],
        title=job["row"].get("title"),
        selection=result.get("suggestion"),
        classification=result.get("classification"),
        count=result.get("count"),
        tools=tools,
        dry=True,
    )
