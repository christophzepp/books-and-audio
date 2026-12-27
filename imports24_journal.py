"""Lidarr AI Import storage.py DecisionStore, adapted for the shared music.sqlite.

Persist review outcomes across restarts without file paths or raw tag lists.
A submission is backed by the local job ID. Only its later confirmation
through the regular reconciler can establish an applied import.
"""

import json

from imports24 import key
from music_audio import Review

_SCHEMA = """
CREATE TABLE IF NOT EXISTS imports24_decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at INTEGER NOT NULL,
    kind TEXT NOT NULL,
    scope TEXT NOT NULL,
    action TEXT NOT NULL,
    candidate_summary TEXT,
    confidence REAL,
    reasoning TEXT,
    job TEXT,
    applied INTEGER NOT NULL DEFAULT 0
)
"""


def ensure(db):
    db.db.execute(_SCHEMA)
    db.db.execute("CREATE INDEX IF NOT EXISTS idx_imports24_scope ON imports24_decisions(scope,id)")
    db.db.execute(
        "CREATE INDEX IF NOT EXISTS idx_imports24_job ON imports24_decisions(job) WHERE job IS NOT NULL"
    )


def record_decision(db, entry, job):
    ensure(db)
    summary = {k: entry[k] for k in ("title", "artist", "choice", "tools", "state")}
    db.db.execute(
        """INSERT INTO imports24_decisions
           (created_at,kind,scope,action,candidate_summary,confidence,reasoning,job)
           VALUES (?,?,?,?,?,?,?,?)""",
        (
            entry["at"],
            entry["kind"],
            key(db),
            entry["decision"] or "needs_review",
            json.dumps(summary, ensure_ascii=False),
            entry["confidence"],
            entry["reason"],
            job,
        ),
    )


    from imports25_journal import refresh
    refresh(db)


def mark_applied(db,job_id):
    if db.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='imports24_decisions'").fetchone():
        db.db.execute('UPDATE imports24_decisions SET applied=1 WHERE job=?',(job_id,))
        from imports25_journal import refresh
        refresh(db)


def page(db, p):
    ensure(db)
    scope = key(db)
    page = p.get("page", 1)
    if type(page) is not int or not 1 <= page <= 1000000:
        raise Review("Ungültige Seite")
    high = db.db.execute(
        "SELECT COALESCE(MAX(id),0) FROM imports24_decisions WHERE scope=?", (scope,)
    ).fetchone()[0]
    top = p.get("top", high)
    if type(top) is not int or not 0 <= top <= high:
        raise Review("Die Liste wurde geändert.")
    total = db.db.execute(
        "SELECT COUNT(*) FROM imports24_decisions WHERE scope=? AND id<=?", (scope, top)
    ).fetchone()[0]
    rows = []
    for stamp, kind, action, text, confidence, reason, job, applied in db.db.execute(
        "SELECT created_at,kind,action,candidate_summary,confidence,reasoning,job,applied "
        "FROM imports24_decisions WHERE scope=? AND id<=? ORDER BY id DESC LIMIT 50 OFFSET ?",
        (scope, top, (page - 1) * 50),
    ):
        entry = json.loads(text)
        if applied:
            entry["state"] = "Durch Lidarr bestätigt"
        elif job:
            entry["state"] = "Übermittelt, Bestätigung ausstehend"
        elif action == "apply":
            entry["state"] = "Vorschlag zur Prüfung"
        rows.append(dict(entry, at=stamp, kind=kind, decision=action, confidence=confidence, reason=reason))
    return dict(rows=rows, page=page, total=total, top=top)
