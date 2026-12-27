"""Settings bridge. Portions ported from Lidarr Cleaner config_store.py (GPLv3,
0b93053a): aliases, precedence, suggestions and additive updates. The worker
accepts fixed read-only host paths. File management only exists in the CLI.
"""

import difflib
import json
import os
import re
import stat
import tempfile
import time
from pathlib import Path, PurePosixPath

import music22
import music_clients
from music_audio import Review, digest, relative
from music_lidarr import origin

CONFIG = Path("/scripts/config.json")
SECRETS = "secrets.json"
SECRET_KEYS = (
    "LIDARR_API_KEY",
    "WEBUI_PASSWORD_HASH",
    "NOTIFY_URLS",
    "SLSKD_API_KEY",
    "QBIT_PASSWORD",
    "TRANSMISSION_PASSWORD",
    "DELUGE_PASSWORD",
    "UTORRENT_PASSWORD",
    "SABNZBD_API_KEY",
    "NZBGET_PASSWORD",
    "BEETS_HELPER_KEY",
    "SMTP_PASSWORD",
    "DISCORD_WEBHOOK_URL",
    "NTFY_TOKEN",
)
CLIENTS = dict(
    QBIT="qbittorrent",
    TRANSMISSION="transmission",
    DELUGE="deluge",
    UTORRENT="utorrent",
    SLSKD="slskd",
    SABNZBD="sabnzbd",
    NZBGET="nzbget",
)
DEFAULTS = dict(
    MAX_CONCURRENT_WORKERS=1,
    CORE_PACE_BRAKE_SECONDS=30,
    RUN_SCOPE="both",
    WATCH_MIN_AGE_HOURS=24,
    USENET_FAILED_WAIT_HOURS=24,
    MAX_EMPTY_FOLDER_DEPTH=2,
    TRASH_DAYS=30,
    WATCH_FOLDERS=[],
    SLSKD_SETTLE_MINUTES=30,
    LEFTOVER_MIN_AGE_MINUTES=60,
    FIX_TRAILING_NAMES=False,
    QUEUE_KEEP_SEEDING=True,
    DEFAULT_FILTER_ACTION="stay",
)
FIELDS = dict(
    MAX_CONCURRENT_WORKERS=("workers", 1),
    CORE_PACE_BRAKE_SECONDS=("pause", 1),
    WATCH_MIN_AGE_HOURS=("age", 3600),
    USENET_FAILED_WAIT_HOURS=("nzb_age", 3600),
    MAX_EMPTY_FOLDER_DEPTH=("depth", 1),
    TRASH_DAYS=("retention", 1),
    RUN_SCOPE=("scope", None),
    SLSKD_SETTLE_MINUTES=("settle", 60),
    LEFTOVER_MIN_AGE_MINUTES=("leftover", 60),
    FIX_TRAILING_NAMES=("rename", None),
    QUEUE_KEEP_SEEDING=("seed", None),
)
PATHS = dict(
    BEETS_INBOX="handoff", BLACKHOLE_DIR="blackhole", TRASH_DIR="trash", FAILED_IMPORTS_DIR="failed"
)


def canonical(name):
    name = name.strip().upper()
    return "LIDARR_API_KEY" if name == "API_KEY" else name


def read(path, *, strict=True):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            st = os.fstat(stream.fileno())
            if (
                not stat.S_ISREG(st.st_mode)
                or st.st_size > 262144
                or st.st_nlink != 1
                or st.st_mode & (0o077 if strict else 0o022)
                or st.st_uid not in (0, os.geteuid())
            ):
                raise Review("Nur geschützte reguläre Konfigurationsdateien bis 256 KiB zulässig.")
            raw = stream.read(262145)
            if len(raw) != st.st_size:
                raise Review("Konfiguration wurde beim Lesen verändert.")
            return raw.decode("utf8")
    except (OSError, UnicodeError):
        raise Review("Konfigurationsdatei fehlt oder ist nicht lesbar.") from None


def obj(path, strict=True):
    try:
        value = json.loads(read(path, strict=strict))
    except (json.JSONDecodeError, RecursionError):
        raise Review("Ungültiges JSON in der Konfiguration.") from None
    if not isinstance(value, dict):
        raise Review("Konfigurationsobjekt erwartet.")
    return value


def envfile(path):
    out = {}
    for line in read(path).splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        name, eq, val = line.strip().partition("=")
        if not eq or not re.fullmatch(r"[a-zA-Z_]\w{0,79}", name) or name in out:
            raise Review("Nur eindeutige Variablen in der Form NAME=Wert verwenden.")
        if val[:1] in ("'", '"') and val[-1:] == val[:1]:
            val = val[1:-1]
        out[name] = val
    return out


def normalise(values):
    out = {}
    for key, value in values.items():
        name = canonical(key)
        if name not in out or key.strip().upper() == name:
            out[name] = value
    return out


def warnings(values):
    out = []
    for name in values:
        key = canonical(name)
        if name.startswith(("---", "_")) or key in SECRET_KEYS:
            continue
        guess = difflib.get_close_matches(key, SECRET_KEYS, n=1, cutoff=0.6)
        # Malformed key/value pairs should not echo arbitrary text in diagnostics.
        out.append(
            dict(
                name=name if re.fullmatch("[a-zA-Z_][a-zA-Z_0-9]{0,62}", name) else "unbekannt",
                suggested=guess[0] if guess else None,
            )
        )
    return out


def load(config=None, env=None):
    raw = obj(config, False) if config else {}
    side = config.with_name(SECRETS) if config else None
    private = obj(side) if side and side.exists() else {}
    errors = warnings(private)
    data = normalise(raw)
    env = env if env is not None else os.environ
    for name in ("LIDARR_URL", "LOG_LEVEL", "DRY_RUN"):
        if env.get(name):
            data[name] = env[name]
    values = normalise(private)
    for name in SECRET_KEYS:
        if values.get(name):
            data[name] = values[name]
        for alias in [name, "API_KEY"] if name == "LIDARR_API_KEY" else [name]:
            if env.get(alias + "_FILE"):
                data[name] = read(Path(env[alias + "_FILE"])).strip()
                break
            if env.get(alias):
                data[name] = env[alias]
                break
    keep = (
        set(FIELDS)
        | set(PATHS)
        | {
            "WATCH_FOLDERS",
            "HOST_STORAGE_ROOT",
            "LIDARR_URL",
            "LIDARR_API_KEY",
            "LIDARR_DOWNLOADS_ROOT",
            "LIDARR_LINK",
            "DASHBOARD_LINK_HOST",
            "DRY_RUN",
            "LOG_LEVEL",
        }
    )
    for kind in CLIENTS:
        keep.update(
            kind + "_" + k
            for k in (
                "USERNAME",
                "PASSWORD",
                "API_KEY",
                "URL",
                "CATEGORY",
                "IMPORTED_CATEGORY",
                "PATH_REMOTE",
                "DOWNLOAD_DIR",
                "PATH_LOCAL",
                "LINK",
            )
        )
    return dict(settings={k: v for k, v in data.items() if k in keep}, warnings=errors)


def write(path, value):
    fd, tmp = tempfile.mkstemp(prefix=".settings-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def update(path, move=False, fill=False):
    """CLI only, dedicated owner-controlled configuration directory."""
    if path.name == SECRETS or path.resolve() != path.absolute() or path.parent.stat().st_mode & 0o022:
        raise Review("Eigenes geschütztes Konfigurationsverzeichnis verwenden.")
    data = obj(path, False)
    side = path.with_name(SECRETS)
    existing = obj(side) if side.exists() else {}
    combined = dict(existing)
    changes = dict(data)
    if fill:
        changes = DEFAULTS | changes
    if move:
        for name, val in data.items():
            key = canonical(name)
            if key not in SECRET_KEYS:
                continue
            if val:
                if key in normalise(combined) and normalise(combined)[key] != val:
                    raise Review("Abweichende Geheimnisse gefunden. Zuerst manuell prüfen.")
                combined[key] = val
            changes.pop(name)
    if changes == data:
        return False
    # Back up before replacing either file. Never include a copy of secrets.json.
    backup = path.parent / "config_backups"
    backup.mkdir(mode=0o700, exist_ok=True)
    if backup.is_symlink() or backup.stat().st_mode & 0o077:
        raise Review("Geschütztes Sicherungsverzeichnis erforderlich.")
    write(backup / (path.name + "." + str(time.time_ns()) + ".json"), data)
    if move and existing != combined:
        write(side, combined)
    write(path, changes)
    return True


def convert(db, data):
    import imports25

    cfg = dict(imports25.settings(db), dry=True, auto=[], interval=0, prune=False, move_verified=False)
    for name, (field, scale) in FIELDS.items():
        if name not in data:
            continue
        if scale:
            if type(data[name]) not in (int, float):
                raise Review("Ungültiger Zahlenwert · " + name)
            cfg[field] = int(data[name] * scale)
        else:
            cfg[field] = data[name]
    cfg["scope"] = {"all": "both", "torrents": "queue"}.get(cfg["scope"], cfg["scope"])
    if data.get("LOG_LEVEL"):
        cfg["log"] = str(data["LOG_LEVEL"]).upper()
    base = db.config["inbox"]
    host = data.get("HOST_STORAGE_ROOT") or base

    def path(value):
        if PurePosixPath(value).is_relative_to(host):
            return str(PurePosixPath(base) / relative(value, host))
        relative(value, base)
        return value

    for name, field in PATHS.items():
        if data.get(name):
            cfg[field] = path(data[name])
    if data.get("WATCH_FOLDERS"):
        if not isinstance(data["WATCH_FOLDERS"], list):
            raise Review("WATCH_FOLDERS als Liste angeben")
        cfg["watch"] = [path(x) for x in data["WATCH_FOLDERS"]]
    if data.get("DASHBOARD_LINK_HOST"):
        value = data["DASHBOARD_LINK_HOST"]
        cfg["dashboard"] = origin(value if "://" in value else "http://" + value)
    cfg["clients"] = cfg["clients"].copy()
    cfg["links"] = cfg["links"].copy()
    credentials = {}
    if data.get("LIDARR_LINK"):
        cfg["links"]["Lidarr"] = origin(data["LIDARR_LINK"])
    if data.get("LIDARR_URL") and data.get("LIDARR_API_KEY") and not db.config.get("secret"):
        credentials["Lidarr"] = dict(url=origin(data["LIDARR_URL"]), key=data["LIDARR_API_KEY"])
    for kind, actual in CLIENTS.items():
        prefix = kind + "_"
        address = data.get(prefix + "URL")
        secret = data.get(prefix + "PASSWORD") or data.get(prefix + "API_KEY")
        if not address or not secret or kind in db.get("clients", {}):
            continue
        remote = data.get(prefix + "PATH_REMOTE") or data.get("LIDARR_DOWNLOADS_ROOT") or "/downloads"
        local = data.get(prefix + "PATH_LOCAL") or data.get(prefix + "DOWNLOAD_DIR")
        credentials[kind] = dict(
            name=kind,
            kind=actual,
            key=secret,
            user=data.get(prefix + "USERNAME", ""),
            prefix=remote,
            url=origin(address),
            category=data.get(prefix + "CATEGORY", ""),
        )
        if local:
            cfg["clients"][kind] = dict(
                enabled=False, folder=path(local), post=data.get(prefix + "IMPORTED_CATEGORY", "")
            )
        if data.get(prefix + "LINK"):
            cfg["links"][kind] = origin(data[prefix + "LINK"])
    return cfg, credentials


def handle(db, api, ctx, action, p):
    import imports25

    bundle = p.get("bundle") if p.get("bundle") is not None else load(CONFIG)
    if not isinstance(bundle, dict) or not isinstance(bundle.get("settings"), dict):
        raise Review("Ungültige Einstellungen.")
    cfg, clients = convert(db, bundle["settings"])
    revision = imports25.state(db)["revision"]
    proof = digest([cfg, clients, revision])
    info = dict(
        proof=proof,
        revision=revision,
        config=cfg,
        warnings=bundle.get("warnings", []),
        new_connections={name: profile["url"] for name, profile in clients.items()},
    )
    if action == "inspect":
        return info
    if (
        action != "apply"
        or p.get("confirm") is not True
        or proof != p.get("proof")
        or revision != p.get("revision")
        or clients
        and db.config["enabled"]
        or db.pending()
        or db.get("imports25.run")
    ):
        raise Review("Aktuelle Prüfung erforderlich. Für neue Zugänge das Musikprofil zuerst deaktivieren.")
    old = db.config
    original = imports25.settings(db)
    try:
        with db.db:
            db.db.execute("BEGIN IMMEDIATE")
            for name, profile in clients.items():
                if name == "Lidarr":
                    music22.configure(db, profile, ctx)
                else:
                    music_clients.configure(db, ctx, profile)
            result = imports25.validate(db, cfg)
            where = imports25.scope(db)
            db.put(
                "imports25.backups",
                [
                    dict(at=int(time.time()), config=original, scope=where),
                    *db.get("imports25.backups", [])[:29],
                ],
            )
            db.put("imports25.profile", dict(scope=where, values=result))
            db.put("imports25.next", None)
            db.put("imports25.preview", {})
    except BaseException:
        db.config = old
        raise
    return dict(applied=True, connections=list(clients))
