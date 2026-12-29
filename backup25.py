"""Module snapshots. Adapted from powarr/backend/app/services/backup.py
and its settings export, using sqlite backup instead of copying a live WAL."""

import pgmodules31
import datetime as dt
import fcntl
import hashlib
import json
import os
import re
import secrets
import sqlite3
import tempfile
import time
import zipfile
from contextlib import closing, contextmanager
from pathlib import Path

from operations22 import dump

KEY = "backup25"
DEFAULT = {"database": 0, "settings": 0, "retain": 7}
FILE = r"ba-(database|settings)-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{12}\.(zip|enc)"


def directory(ops):
    root = ops.root / "backups25"
    root.mkdir(exist_ok=True, mode=0o700)
    if root.is_symlink() or root.stat().st_mode & 0o077:
        raise ValueError("Sicherungsordner ist nicht privat.")
    return root


@contextmanager
def lock(ops):
    fd = os.open(directory(ops) / "running.lock", os.O_CREAT | os.O_NOFOLLOW | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Eine Sicherung läuft bereits.") from None
        yield
    finally:
        os.close(fd)


def files(ops, kind):
    root = directory(ops)
    return sorted(
        (
            p
            for p in root.glob("ba-" + kind + "-*")
            if re.fullmatch(FILE, p.name) and not p.is_symlink() and p.is_file()
        ),
        key=lambda p: p.stat().st_mtime_ns,
        reverse=True,
    )


def status(ops):
    cfg = ops.get(KEY, DEFAULT)
    result = {"config": cfg, "files": {}, "stale": {}}
    for kind in ("database", "settings"):
        rows = files(ops, kind)
        last = rows[0].stat().st_mtime if rows else 0
        result["files"][kind] = [
            dict(name=p.name, size=p.stat().st_size, modified=int(p.stat().st_mtime)) for p in rows[:200]
        ]
        result["stale"][kind] = bool(cfg[kind] and (not last or ops.clock() - last > cfg[kind] * 7200))
    return result


def paths(ops):
    for name in ("operations.sqlite", "ai22.sqlite", "music.sqlite", "series22.sqlite", "care22.sqlite"):
        yield name, ops.root / name
    state = Path(os.environ.get("BA22_STATE", ops.root.parent))
    yield "state.sqlite", state / "state.sqlite"
    index = ops.root / "media48"
    if index.is_symlink():
        raise ValueError("Medienindexpfad prüfen.")
    if (index / "media.sqlite").is_file():
        yield "media48/media.sqlite", index / "media.sqlite"
    books = ops.root / "book30"
    if books.is_symlink():
        raise ValueError("Buchquellenordner prüfen.")
    for name in ("jobs.sqlite3", "checks.sqlite", "booksab30.sqlite", "links.sqlite"):
        if (books / name).is_file():
            yield "book30/" + name, books / name
    sources = ops.root / "lidarr29"
    if sources.is_symlink():
        raise ValueError("Quellenordner prüfen.")
    for name in ("checks.sqlite", "grabs.sqlite3"):
        if (sources / name).is_file():
            yield "lidarr29/" + name, sources / name
    folder = state / "bookorbit-scopes"
    if folder.is_symlink():
        raise ValueError("Kontopfad prüfen.")
    if folder.is_dir():
        for path in folder.glob("*.sqlite"):
            if re.fullmatch("[a-f0-9]{64}.sqlite", path.name):
                yield "bookorbit-scopes/" + path.name, path
    for folder in ("beets25", "control"):
        base = (ops.root if folder == "beets25" else state) / folder
        if base.is_symlink():
            raise ValueError
        if folder == "beets25" and base.is_dir():
            import care25_library as lib

            for profile in base.iterdir():
                if profile.is_symlink():
                    raise ValueError("Profilordner prüfen.")
                if profile.is_dir() and re.fullmatch(lib.PART, profile.name):
                    for db in profile.iterdir():
                        if re.fullmatch(lib.PART, db.name) and db.suffix in (
                            ".sqlite",
                            ".db",
                            ".sqlite3",
                            ".blb",
                        ):
                            yield db.relative_to(ops.root).as_posix(), db
        for name in (
            ("library.db", "library.sqlite", "beets.db")
            if folder == "beets25"
            else ("media-activity.sqlite",)
        ):
            yield folder + "/" + name, base / name


def readonly(file):
    if file.is_symlink() or not pgmodules31.present(file):
        raise ValueError("Datenbankpfad prüfen.")
    return closing(pgmodules31.open_db(file, read=True, timeout=4))


def database(ops, dest):
    deadline = time.monotonic() + 240

    def progress(*args):
        if time.monotonic() > deadline:
            raise TimeoutError

    hashes = {}
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED, compresslevel=2) as z:
        with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
            path = Path(temp) / "buffer"
            for name, src in paths(ops):
                if name == "operations.sqlite" and getattr(ops, "pg_id", None):
                    import postgres25

                    src = Path(temp) / "operations.sqlite"
                    postgres25.export(ops, src)
                elif pgmodules31.active(src):
                    target = Path(temp) / name
                    pgmodules31.export(src, target)
                    src = target
                if not src.exists():
                    continue
                with readonly(src) as db, closing(sqlite3.connect(path)) as other:
                    db.backup(other, pages=512, progress=progress, sleep=0.1)
                    if other.execute("pragma quick_check").fetchone() != ("ok",):
                        raise ValueError("Datenbankprüfung fehlgeschlagen.")
                with path.open("rb") as raw:
                    hashes[name] = hashlib.file_digest(raw, "sha256").hexdigest()
                z.write(path, name)
                path.unlink()
        if "operations.sqlite" not in hashes:
            raise ValueError
        z.writestr("manifest.json", dump({"version": 1, "databases": hashes}))
    with zipfile.ZipFile(dest) as z:
        if z.testzip() is not None:
            raise ValueError("Fehler im Sicherungsarchiv.")


def export(ops):
    result = {}
    with ops.transaction(False) as con:
        for name, blob in con.execute(
            "SELECT k,v FROM kv WHERE k IN ('backup25','schedule','arr23.config','identity25','media.api24','lidarr29.config','lidarr29.tuning','book30.config')"
        ):
            result["system/" + name] = ops.decode(blob)
    for name, query in (
        ("ai22", "SELECT name,data FROM config"),
        (
            "music",
            "SELECT k,v FROM meta WHERE k='config' OR k LIKE '%.config' OR k LIKE '%.profiles' OR k LIKE '%.rules'",
        ),
        ("series22", "SELECT key,value FROM meta WHERE key='config'"),
    ):
        path = ops.root / (name + ".sqlite")
        if not pgmodules31.present(path):
            continue
        with readonly(path) as con:
            for k, v in con.execute(query):
                result[name + "/" + k] = json.loads(v)
    return result


def simulate(ops, name):
    if (
        not isinstance(name, str)
        or not re.fullmatch(FILE, name)
        or not name.startswith("ba-settings-")
        or not name.endswith(".enc")
    ):
        raise ValueError("Unbekannter Archivname.")
    path = directory(ops) / name
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 24 * 1024**2:
        raise ValueError
    doc = ops.decode(path.read_bytes())
    if doc.get("version") != 1 or not isinstance(doc.get("settings"), dict):
        raise ValueError
    old = export(ops)
    new = doc["settings"]

    def change(k):
        if k not in new:
            return "nur im laufenden System"
        if k not in old:
            return "neu"
        return "unverändert" if old[k] == new[k] else "geändert"

    return {"diff": [dict(name=k, state=change(k)) for k in sorted(old.keys() | new.keys())]}


def run(ops, kind, scheduled=False):
    if kind not in ("settings", "database"):
        raise ValueError
    root = directory(ops)
    with lock(ops):
        cfg = ops.get(KEY, DEFAULT)
        old = files(ops, kind)
        now = ops.clock()
        if scheduled and (not cfg[kind] or old and now - old[0].stat().st_mtime < cfg[kind] * 3600):
            return
        stamp = dt.datetime.fromtimestamp(now, dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        dest = root / (
            "ba-"
            + kind
            + "-"
            + stamp
            + "-"
            + secrets.token_hex(6)
            + (".zip" if kind == "database" else ".enc")
        )
        with tempfile.TemporaryDirectory(dir=root) as work:
            temp = Path(work) / "snapshot"
            temp.touch(mode=0o600)
            if kind == "database":
                database(ops, temp)
            else:
                data = {"version": 1, "settings": export(ops)}
                if len(dump(data)) > 16 * 1024**2:
                    raise ValueError
                temp.write_bytes(ops.encode(data))
                if ops.decode(temp.read_bytes()) != data:
                    raise ValueError
            with temp.open("rb") as raw:
                os.fsync(raw.fileno())
            os.utime(temp, (now, now))
            os.replace(temp, dest)
        if cfg["retain"] > 0:
            for path in old[cfg["retain"] - 1 :]:
                path.unlink(missing_ok=True)
        return dest.name


def tick(ops):
    cfg = ops.get(KEY, DEFAULT)
    if not (cfg["database"] or cfg["settings"]):
        return
    for kind in ("database", "settings"):
        if not cfg[kind]:
            continue
        key = "backup25." + kind
        try:
            if status(ops)["stale"][kind] and ops.get("backup25.started." + kind):
                ops.notify(key, "Sicherungsintervall überschritten · " + kind, "critical")
            run(ops, kind, True)
            if not ops.get("backup25.started." + kind):
                ops.put("backup25.started." + kind, True)
            ops.notify(key, "Sicherung wieder verfügbar · " + kind, "recovered")
        except Exception:
            ops.notify(key, "Sicherung fehlgeschlagen · " + kind, "critical")


def handle(ops, p):
    action = p.get("action")
    if action == "save":
        cfg = {k: p.get(k) for k in DEFAULT}
        if not all(type(v) == int and 0 <= v <= (200 if k == "retain" else 8760) for k, v in cfg.items()):
            raise ValueError("Intervall oder Aufbewahrung prüfen.")
        ops.put(KEY, cfg)
    elif action == "preview":
        return simulate(ops, p.get("file"))
    elif action == "run":
        run(ops, p.get("kind"))
    elif action != "state":
        raise ValueError("Unbekannte Aktion.")
    return status(ops)
