"""Port of Cleanuparr LoggingConfig.cs and LoggingConfigManager.cs, storing bounded JSONL segments in SQLite."""

import json
import time
from music_audio import Review, digest

DEFAULT = dict(level="info", size=10, files=5, hours=24, archive=False, retained=60, age=720)
BOUNDS = dict(size=100, files=50, hours=1440, retained=100, age=1440)
KEY = "care24.logging"
LEVELS = ("info", "warn", "error")


def init(db):
    db.db.execute("""CREATE TABLE IF NOT EXISTS queue_segments24 (
        id INTEGER PRIMARY KEY AUTOINCREMENT, opened INTEGER NOT NULL, bytes INTEGER NOT NULL DEFAULT 0,
        archived INTEGER)""")
    db.db.execute("""CREATE TABLE IF NOT EXISTS queue_lines24 (
        id INTEGER PRIMARY KEY AUTOINCREMENT, segment INTEGER NOT NULL, profile TEXT NOT NULL, dry INTEGER NOT NULL,
        body TEXT NOT NULL)""")
    db.db.execute("CREATE INDEX IF NOT EXISTS queue_by_segment24 ON queue_lines24(segment,id)")


def prune(db, cfg, now):
    live = old = 0
    con = db.db
    for ident, opened, archived in con.execute(
        "SELECT id,opened,archived FROM queue_segments24 ORDER BY id DESC"
    ).fetchall():
        if archived is None:
            live += 1
            if live <= cfg["files"] and opened > now - cfg["hours"] * 3600:
                continue
            if cfg["archive"]:
                archived = now
                con.execute("UPDATE queue_segments24 SET archived=? WHERE id=?", (now, ident))
        if archived is not None:
            old += 1
            if old <= cfg["retained"] and archived > now - cfg["age"] * 3600:
                continue
        con.execute("DELETE FROM queue_lines24 WHERE segment=?", (ident,))
        con.execute("DELETE FROM queue_segments24 WHERE id=?", (ident,))


def append(db, row):
    cfg = db.get(KEY)
    if not cfg or not cfg.get("active", True) or LEVELS.index(row["level"]) < LEVELS.index(cfg["level"]):
        return
    init(db)
    body = json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"
    size = len(body.encode())
    if size > 65536:
        raise Review("Einzelne Protokollzeile zu lang.")
    now = row["at"]
    con = db.db
    last = con.execute(
        "SELECT id,bytes,opened FROM queue_segments24 WHERE archived IS NULL ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if not last or last[1] + size > cfg["size"] * 1024**2 or now - last[2] >= cfg["hours"] * 3600:
        ident = con.execute("INSERT INTO queue_segments24(opened) VALUES (?)", (now,)).lastrowid
    else:
        ident = last[0]
    con.execute(
        "INSERT INTO queue_lines24(segment,profile,dry,body) VALUES (?,?,?,?)",
        (ident, row["profile"], row["dry"], body),
    )
    con.execute("UPDATE queue_segments24 SET bytes=bytes+? WHERE id=?", (size, ident))
    prune(db, cfg, now)


def forget(db, profile, dry=None):
    if not db.get(KEY):
        return
    init(db)
    db.db.execute("DELETE FROM queue_lines24 WHERE profile=? AND (? IS NULL OR dry=?)", (profile, dry, dry))
    db.db.execute(
        "DELETE FROM queue_segments24 WHERE NOT EXISTS (SELECT 1 FROM queue_lines24 WHERE segment=queue_segments24.id)"
    )


def handle(db, action, p):
    cfg = db.get(KEY)
    init(db)
    now = int(time.time())
    if action == "logging_save":
        if p.get("confirm") is not True or p.get("revision") != digest(cfg):
            raise Review("Veraltete oder unbestätigte Änderung.")
        if p.get("level") not in LEVELS or type(p.get("archive")) != bool:
            raise Review("Protokollstufe und Archivierung prüfen.")
        for name, limit in BOUNDS.items():
            if type(p.get(name)) != int or not 1 <= p[name] <= limit:
                raise Review("Größe und Aufbewahrung prüfen.")
        cfg = dict({k: p[k] for k in DEFAULT}, active=p.get("active") is True)
        db.put(KEY, cfg)
    elif action not in ("logging", "logging_read"):
        raise Review("Unbekannter Protokollauftrag.")
    if cfg:
        prune(db, cfg, now)
    if action == "logging_read":
        if type(p.get("segment")) != int or type(p.get("after", 0)) != int:
            raise Review("Ungültiger Protokollabschnitt.")
        out = []
        last = p.get("after", 0)
        for ident, body in db.db.execute(
            "SELECT id,body FROM queue_lines24 WHERE segment=? AND id>? ORDER BY id LIMIT 101",
            (p["segment"], p.get("after", 0)),
        ):
            if len(out) == 100 or (out and sum(len(s) for s in out) + len(body) > 50000):
                return dict(text="".join(out), next=last)
            last = ident
            out.append(body)
        return dict(text="".join(out), next=None)
    rows = [
        dict(id=k, opened=t, bytes=b, archived=a)
        for k, t, b, a in db.db.execute(
            "SELECT id,opened,bytes,archived FROM queue_segments24 ORDER BY id DESC"
        )
    ]
    return dict(
        settings=cfg or DEFAULT, active=bool(cfg and cfg.get("active", True)), revision=digest(cfg), rows=rows
    )
