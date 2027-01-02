"""Module snapshots. Adapted from powarr/backend/app/services/backup.py
and its settings export, using sqlite backup instead of copying a live WAL."""

import pgmodules31
import settings70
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


EXTERNAL71 = (
    "Installation und Dockge · Compose, Umgebungsdateien, Konfiguration und Zugangsdaten",
    "Schlüssel und Secrets · Webschlüssel, Datenbankzugang, Dienst- und Webhook-Schlüssel",
    "Verwaltung · Webzustand, Benutzer und Anmeldung außerhalb der aufgeführten Datenbanken",
    "Fortschritt · maintenance-schedule.json, Serienregeln, Anbieter- und Kontoidentitäten",
    "Steuerung · control/folders.json, control/connections.enc und weitere Steuerdateien",
    "Tracking · Konfiguration, state/relay.sqlite, Freigaben, Adresszuordnungen und Nachweise",
    "Private Aufgaben · sync.json, Secrets und Datenordner mit state.sqlite",
    "LiveTV · Senderliste und externe Quellen",
    "Hostbrücke und Wartung · Dienstdateien, Zeitsteuerung, Hostdatenbanken und Freigaben",
    "Kopia und SnapRAID · Repository, Schlüssel, Zeitpläne, Konfiguration und Paritätsdaten",
    "Musik und Hörspiele · Eingangsordner, Arbeitskopien, Beets-Profile und Quarantäne",
    "Medien, externe Bibliotheken, Dienstedaten und Sicherungen auf separatem Datenträger",
    "PostgreSQL bei Nutzung · Rollen, Serverkonfiguration und vollständiger Cluster",
)


def status(ops, *, details=True):
    cfg = ops.get(KEY, DEFAULT)
    result = {"config": cfg, "files": {}, "stale": {}, "coverage": list(settings70.COVERAGE), "guide": settings70.GUIDE}
    for kind in ("database", "settings"):
        rows = files(ops, kind)
        last = rows[0].stat().st_mtime if rows else 0
        result["files"][kind] = [
            dict(name=p.name, size=p.stat().st_size, modified=int(p.stat().st_mtime)) for p in rows[:200]
        ]
        result["stale"][kind] = bool(cfg[kind] and (not last or ops.clock() - last > cfg[kind] * 7200))
        if details and kind=="database":
            result["database71"] = coverage71(ops,rows[0] if rows else None)
    return result


def paths(ops):
    for name in ("operations.sqlite", "ai22.sqlite", "music.sqlite", "series22.sqlite", "care22.sqlite"):
        yield name, ops.root / name
    state = settings70.state71(ops)
    yield "intake46.sqlite", ops.root / "intake46.sqlite"
    for prefix,base in settings70.controls71(ops):
        for name in ("admin.sqlite","media-activity.sqlite","media-kernel-activity.sqlite"):
            yield prefix+"/"+name,base/name
    series = Path(os.getenv("SERIES_STATE") or state/"series-status")
    if series.is_symlink():
        raise ValueError("Hörspielzustand prüfen.")
    yield "series-status/imports.sqlite",series/"imports.sqlite"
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
    folder = "beets25"
    base = ops.root / folder
    if base.is_symlink():
        raise ValueError
    if base.is_dir():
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
    for name in ("library.db", "library.sqlite", "beets.db"):
        yield folder + "/" + name, base / name


def readonly(file):
    if file.is_symlink() or not pgmodules31.present(file):
        raise ValueError("Datenbankpfad prüfen.")
    return closing(pgmodules31.open_db(file, read=True, timeout=4))


def _manifest71(archive):
    if archive.getinfo("manifest.json").file_size > 8*1024**2:
        raise ValueError("Sicherungsverzeichnis zu groß.")
    doc = json.loads(archive.read("manifest.json"))
    names = archive.namelist()
    hashes = doc.get("databases") if isinstance(doc,dict) else None
    if (not isinstance(hashes,dict) or doc.get("version")!=1 or "operations.sqlite" not in hashes
            or len(names)!=len(hashes)+1 or set(names)!=set(hashes)|{"manifest.json"}
            or any(not isinstance(v,str) or not re.fullmatch("[0-9a-f]{64}",v)
                   or k.startswith("/") or "\\" in k or any(p in ("",".","..") for p in k.split("/"))
                   for k,v in hashes.items())):
        raise ValueError("Sicherungsverzeichnis prüfen.")
    return doc


def coverage71(ops,latest):
    report = dict(archive=latest.name if latest else "",verified=False,external=list(EXTERNAL71),
                  databases=[],error="")
    included = set()
    if latest:
        try:
            with zipfile.ZipFile(latest) as archive:
                manifest = _manifest71(archive)
            included.update(manifest["databases"])
            report["verified"] = manifest.get("restore_check")=="sqlite-isolated-71"
        except (OSError,ValueError,TypeError,KeyError,zipfile.BadZipFile,RuntimeError,NotImplementedError):
            report["error"]="Das Verzeichnis des letzten Archivs lässt sich nicht prüfen."
    live = set()
    try:
        for name,src in paths(ops):
            if src.is_symlink():
                raise ValueError
            if (name=="operations.sqlite" and getattr(ops,"pg_id",None)) or pgmodules31.present(src):
                live.add(name)
    except (OSError,ValueError,TypeError):
        report["error"]="Die aktuelle Datenbankliste ist unvollständig. Speicherpfade und Zugänge prüfen."
    # Only logical names are displayed. Profile names and scope hashes stay private.
    labels = {}
    for name in sorted(included|live):
        label = name
        for prefix,group in (("beets25/","Beets"),("bookorbit-scopes/","BookOrbit-Konto")):
            if name.startswith(prefix):
                labels[group] = labels.get(group,0)+1
                label = group+" · "+str(labels[group])
        report["databases"].append(dict(name=label,included=name in included,current=name in live))
    return report


def verify71(dest, expected):
    """Reconstruct every ZIP member in a fresh private directory; never load it in the application."""
    with zipfile.ZipFile(dest) as archive, tempfile.TemporaryDirectory(dir=dest.parent) as temp:
        doc = _manifest71(archive)
        if doc!=expected:
            raise ValueError("Abweichendes Sicherungsverzeichnis.")
        path = Path(temp)/"restored.sqlite"
        for name,expected_hash in doc["databases"].items():
            digest = hashlib.sha256()
            with archive.open(name) as packed, path.open("xb") as restored:
                while block := packed.read(1024*1024):
                    restored.write(block)
                    digest.update(block)
            if digest.hexdigest()!=expected_hash or path.stat().st_size<100:
                raise ValueError("Prüfsumme der wiederhergestellten Datenbank stimmt nicht.")
            url = path.resolve().as_uri()+"?mode=ro&immutable=1"
            with closing(sqlite3.connect(url,uri=True)) as db:
                db.execute("PRAGMA trusted_schema=OFF")
                db.execute("PRAGMA query_only=ON")
                if db.execute("PRAGMA quick_check").fetchall()!=[("ok",)]:
                    raise ValueError("Lokale Wiederherstellungsprüfung fehlgeschlagen.")
            path.unlink()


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
                if src.is_symlink():
                    raise ValueError("Datenbankpfad prüfen.")
                if not src.exists():
                    continue
                if name in hashes:
                    raise ValueError("Doppelter Datenbankname.")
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
        manifest = dict(version=1, databases=hashes, external=list(EXTERNAL71),
                        restore_check="sqlite-isolated-71")
        z.writestr("manifest.json", dump(manifest))
    verify71(dest,manifest)


def export(ops):
    return settings70.snapshot(ops, readonly)["settings"]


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
    return settings70.compare(ops, readonly, doc)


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
                data = settings70.snapshot(ops, readonly)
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
            if status(ops, details=False)["stale"][kind] and ops.get("backup25.started." + kind):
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
