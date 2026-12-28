"""Optional DecisionStore mirror, scoped to a file within the worker's NVMe root.

Port of lidarr-ai-import/storage.py. The main database remains authoritative
across a path change, process crash or unavailable mirror.
"""

import contextlib
import os
import re
import sqlite3
from pathlib import Path

from music_audio import Review

MARKER = 0x42413235


def validate(name):
    if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,62}\.sqlite", name):
        raise Review("Für die KI-Datenbank einen Dateinamen mit Endung .sqlite verwenden.")
    return name


def destination(db, name):
    base = getattr(db.db, "path", None) or db.db.execute("PRAGMA database_list").fetchone()[2]
    if not base:
        raise Review("Dauerhafte Musikdatenbank erforderlich.")
    root = Path(base).parent / "decisions25"
    root.mkdir(exist_ok=True, mode=0o700)
    if root.is_symlink() or root.stat().st_mode & 0o077:
        raise Review("Geschütztes Entscheidungsverzeichnis erforderlich.")
    file = root / validate(name)
    if any((root / (file.name + suffix)).is_symlink() for suffix in ("", "-journal", "-wal", "-shm")):
        raise Review("Keine Verknüpfungen im Entscheidungsverzeichnis.")
    if not file.exists():
        fd = os.open(file, os.O_EXCL | os.O_NOFOLLOW | os.O_CREAT | os.O_WRONLY, 0o600)
        os.close(fd)
    if not file.is_file() or file.stat().st_nlink != 1 or file.stat().st_mode & 0o077:
        raise Review("Ungültige Entscheidungsdatenbank.")
    return file


def mirror(db, name=None):
    if name is None:
        from imports25 import settings

        name = settings(db)["journal"]
    if not name:
        return
    from imports24 import key
    from imports24_journal import _SCHEMA, ensure

    ensure(db)
    path = destination(db, name)
    first = not path.stat().st_size
    with contextlib.closing(sqlite3.connect(path, timeout=1)) as target:
        target.execute("PRAGMA trusted_schema=OFF")
        if first:
            target.execute("PRAGMA application_id=" + str(MARKER))
        if target.execute("PRAGMA application_id").fetchone()[0] != MARKER:
            raise Review("Fremde Datenbank wird nicht verändert.")
        target.execute(_SCHEMA)
        scope = key(db)
        with target:
            # Retry a missing or unconfirmed record on the next verified event.
            last = target.execute(
                "SELECT COALESCE(MAX(id),0) FROM imports24_decisions WHERE scope=?", (scope,)
            ).fetchone()[0]
            target.executemany(
                "INSERT OR IGNORE INTO imports24_decisions VALUES (?,?,?,?,?,?,?,?,?,?)",
                db.db.execute(
                    "SELECT * FROM imports24_decisions WHERE scope=? AND id>? ORDER BY id", (scope, last)
                ),
            )
            pending = target.execute(
                "SELECT id FROM imports24_decisions WHERE scope=? AND job IS NOT NULL AND applied=0",
                (scope,),
            )
            for (ident,) in pending:
                if db.db.execute(
                    "SELECT 1 FROM imports24_decisions WHERE id=? AND scope=? AND applied=1", (ident, scope)
                ).fetchone():
                    target.execute(
                        "UPDATE imports24_decisions SET applied=1 WHERE id=? AND scope=?", (ident, scope)
                    )


def refresh(db):
    try:
        mirror(db)
        if db.get("imports25.journal_error"):
            db.put("imports25.journal_error", False)
    except (OSError, ValueError, sqlite3.Error):
        # A failed export must never roll back an accepted Lidarr command.
        db.put("imports25.journal_error", True)
