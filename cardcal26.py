"""Opt-in adoption and scheduling of the existing private three-way VTODO sync."""

import fcntl
import hashlib
import ipaddress
import json
import os
import re
import secrets
import shutil
import signal
import sqlite3
import stat
import threading
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from operations22 import Operations, digest

POLICY = "cardcal26.policy"
DETAILS = "cardcal26.private-review"
PREVIEW_TTL = 900
HEART = "cardcal26.heartbeat"
SECRETS = Path("/secrets")
STOP = threading.Event()
DAY = 86400
DELETE_PHRASE = "LÖSCHUNGEN ABGLEICHEN"
PEERS = ("nextcloud", "opentodo", "vikunja")
FIELDS = (
    "title",
    "description",
    "completed",
    "due",
    "priority",
    "_completion_state",
    "projection",
    "deletion",
    "missing-task",
    "metadata",
)
SCHEMA = {
    "maps": "source_list peer remote_list source_name",
    "pairs": "source_list peer src_uid dst_uid stage hub_base peer_base",
    "receipts": "source_list peer src_uid side expect before_etag original_ics mismatch",
    "delete_seen": "source_list src_uid side uid href etag metadata_hash",
    "delete_log": "id source_list src_uid stage missing revisions observed finished",
}


class Problem(ValueError):
    """Fixed local messages only. Raw errors are never published."""


def need(value, message="Private Aufgaben-Konfiguration und Zugriffsrechte prüfen."):
    if not value:
        raise Problem(message)


def available():
    return os.environ.get("BA_CARDCAL26") == "1"


def _interval():
    try:
        seconds = int(os.environ.get("TASK_SYNC_INTERVAL", "300"))
        return seconds if 30 <= seconds <= DAY else 300
    except ValueError:
        return 300


def _mounts():
    mounts = {}
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        bits = line.split()
        name = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), bits[4])
        mounts[Path(name)] = set(bits[5].split(","))
    return mounts


def _regular(path, *, writable=False):
    st = path.lstat()
    need(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and path.resolve(strict=True) == path)
    need(st.st_uid in ({os.geteuid()} if writable else {0, os.geteuid()}))
    need(not st.st_mode & (0o077 if writable else 0o037))
    need(os.access(path, os.R_OK | (os.W_OK if writable else 0)))
    return st


def _private(path):
    st = _regular(path)
    need(0 < st.st_size <= 65536)
    return path.read_bytes()


def _unique(items):
    obj = dict(items)
    need(len(items) == len(obj))
    return obj


def _origin(url):
    need(isinstance(url, str) and url == url.strip() and not re.search(r"[\s\\\x00-\x1f#?@]", url))
    parts = urlsplit(url)
    need(parts.scheme in ("http", "https") and parts.hostname and not parts.username and not parts.password)
    need(not parts.port or parts.port > 0)
    if parts.scheme == "http":
        # The private deployment uses plain HTTP only on local networks.
        try:
            ip = ipaddress.ip_address(parts.hostname)
        except ValueError:
            need(re.fullmatch(r"[a-z0-9][a-z0-9_-]*", parts.hostname) and not parts.hostname.isnumeric())
        else:
            need(ip.is_private and not ip.is_link_local and not ip.is_unspecified)
    return parts.netloc


@dataclass(frozen=True, repr=False)
class Profile:
    cfg: dict
    directory: Path
    topology: str
    signature: str


def _profile():
    need(available(), "Private Aufgaben sind für diesen Stack nicht aktiviert.")
    file = Path(os.environ.get("SYNC_CONFIG", "/cardcal26/sync.json"))
    directory = Path(os.environ.get("SYNC_STATE_DIR", "/data/private-task-sync"))
    need(file.is_absolute() and directory.is_absolute() and directory.resolve(strict=True) == directory)
    mounts = _mounts()
    need(
        "ro" in mounts.get(file, mounts.get(file.parent, ()))
        and "ro" in mounts.get(SECRETS, ())
        and "rw" in mounts.get(directory, ()),
        "Separate Mounts für Profil und Schlüssel (nur lesbar) sowie Aufgabenstatus (beschreibbar) prüfen.",
    )
    need(
        directory.is_dir()
        and directory.stat().st_uid == os.geteuid()
        and stat.S_IMODE(directory.stat().st_mode) == 0o700
        and os.access(directory, os.R_OK | os.W_OK | os.X_OK)
    )
    need(
        SECRETS.resolve(strict=True) == SECRETS and SECRETS.is_dir() and not SECRETS.stat().st_mode & 0o027
    )
    cfg = json.loads(_private(file), object_pairs_hook=_unique)
    need(isinstance(cfg, dict) and set(cfg) == set(PEERS))
    credentials = {}
    origins = set()
    for name in PEERS:
        account = cfg[name]
        extra = {
            "opentodo": {"api_token_file", "workspace_id"},
            "vikunja": {"api_token_file", "parent_id"},
        }.get(name, set())
        need(isinstance(account, dict) and set(account) == {"url", "username", "password_file"} | extra)
        user = account["username"]
        need(
            isinstance(user, str)
            and user.strip()
            and user == user.strip()
            and not re.search(r"[\x00-\x1f/\\]", user)
        )
        origins.add(_origin(account["url"]))
        for key in ("api_token_file", "password_file"):
            if key not in account:
                continue
            path = Path(account[key])
            need(path.parent == SECRETS and str(path) == account[key] and path.name not in credentials)
            raw = _private(path).rstrip(b"\r\n")
            need(raw and not re.search(rb"[\r\n\x00]", raw))
            credentials[path.name] = hashlib.sha256(raw).hexdigest()
    need(len(origins) == 3 and len(credentials) == 5)
    need(
        {p.name for p in SECRETS.iterdir()} == set(credentials),
        "Für den Aufgabenabgleich nur die fünf benötigten Schlüsseldateien einbinden.",
    )
    workspace = cfg["opentodo"]["workspace_id"]
    need(type(workspace) in (str, int) and str(workspace).strip())
    need(str(cfg["vikunja"]["parent_id"]).isdigit() and int(cfg["vikunja"]["parent_id"]) > 0)
    timezone = os.environ.get("VIKUNJA_SERVICE_TIMEZONE", "GMT")
    ZoneInfo(timezone)
    db = directory / "state.sqlite"
    st = _regular(db, writable=True)
    need(st.st_size > 0, "Aufgaben-Datenbank fehlt oder ist leer. Geprüfte Sicherung verwenden.")
    for suffix in ("-wal", "-shm", "-journal"):
        item = directory / ("state.sqlite" + suffix)
        if item.exists() or item.is_symlink():
            _regular(item, writable=True)
    # Secret rotations invalidate approvals but never erase the identity binding.
    topology = digest({k: {a: b for a, b in v.items() if not a.endswith("_file")} for k, v in cfg.items()})
    return Profile(
        cfg, directory, topology, digest([cfg, credentials, timezone, str(directory), st.st_dev, st.st_ino])
    )


def _inspect(profile):
    db = profile.directory / "state.sqlite"
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=2)) as con:
        con.execute("PRAGMA trusted_schema=OFF")
        con.execute("PRAGMA query_only=ON")
        tables = {name for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        need(tables >= SCHEMA.keys(), "Unvollständige Aufgaben-Datenbank. Geprüfte Sicherung verwenden.")
        for name, cols in SCHEMA.items():
            need(
                [r[1] for r in con.execute("PRAGMA table_info(" + name + ")")] == cols.split(),
                "Unerwartete Version der Aufgaben-Datenbank.",
            )
        need(not con.execute("SELECT 1 FROM sqlite_master WHERE type='trigger'").fetchone())
        need(
            con.execute(
                "SELECT 1 FROM sqlite_master WHERE name='active_deletion' AND type='index'"
            ).fetchone()
        )
        mappings = con.execute("SELECT count(*) FROM maps").fetchone()[0]
        need(
            mappings > 0, "Keine bestehenden Listenzuordnungen. Eine leere Datenbank wird nicht übernommen."
        )
        need(
            not con.execute("""SELECT 1 FROM pairs p LEFT JOIN maps m USING(source_list,peer)
            WHERE m.source_list IS NULL OR p.stage NOT IN ('linked','creating-target','creating-hub') LIMIT 1""").fetchone()
        )
        need(not con.execute("SELECT 1 FROM maps WHERE peer NOT IN ('opentodo','vikunja')").fetchone())
        links = con.execute("SELECT count(*) FROM pairs WHERE stage='linked'").fetchone()[0]
        pending = con.execute("""SELECT (SELECT count(*) FROM pairs WHERE stage!='linked')
            +(SELECT count(*) FROM receipts)+(SELECT count(*) FROM delete_log WHERE stage IN ('pending','applying'))""").fetchone()[
            0
        ]
    marker = profile.directory / "schedule-enabled"
    return dict(
        mappings=mappings,
        links=links,
        pending=pending,
        legacyAutomatic=marker.is_file() and not marker.is_symlink(),
    )


def _probe(policy):
    try:
        profile = _profile()
        need(
            not policy.get("topology") or profile.topology == policy["topology"],
            "Dienstkonto oder Projekt geändert. Die bestehenden Zuordnungen bleiben gesperrt.",
        )
        need(
            not policy.get("enabled") or profile.signature == policy.get("signature"),
            "Profil, Schlüssel oder Datenbank gewechselt. Erst deaktivieren und erneut prüfen.",
        )
        need(shutil.which("vdirsyncer"), "vdirsyncer fehlt im Image.")
        from cardcal26_engine import worker as engine

        need(engine.Run is not None)
        summary = _inspect(profile)
        need(
            summary["mappings"] >= policy.get("minimumMaps", 0)
            and summary["links"] >= policy.get("minimumLinks", 0),
            "Zuordnungen wurden zurückgesetzt. Geprüfte Sicherung verwenden.",
        )
        return profile, summary, ""
    except Problem as exc:
        return None, {}, str(exc)
    except Exception:
        return None, {}, "Privatkopie, Mounts, Dateirechte und Aufgaben-Datenbank prüfen."


def _fresh(policy, now):
    stamp = policy.get("checkedAt", 0)
    return bool(stamp and 0 <= now - stamp < DAY)


def _revision(policy, profile):
    return digest([policy.get("version", ""), profile.signature if profile else "offline"])


def _preview(policy, now):
    remaining = policy.get("detailsUntil", 0) - now
    return bool(
        policy.get("enabled")
        and not policy.get("busy")
        and not policy.get("queued")
        and 0 < remaining <= PREVIEW_TTL
    )


def _forget(ops, con, policy):
    if policy.pop("detailsUntil", 0):
        ops.put(DETAILS, [], con)
    policy.pop("detailsViewed", None)


def _view(policy, now):
    profile, summary, reason = _probe(policy)
    enabled = bool(policy.get("enabled"))
    checked = bool(profile and enabled and _fresh(policy, now))
    preview = bool(profile and _preview(policy, now))
    automatic = bool(policy.get("automatic") and checked)
    runs = policy.get("runs", [])
    return dict(
        ready=bool(profile),
        reason=reason,
        revision=_revision(policy, profile),
        enabled=enabled,
        automatic=automatic,
        autoStopped71=bool(policy.get("autoStopped71")),
        interval=policy.get("interval", _interval()),
        busy=bool(policy.get("busy")),
        queued=policy.get("queued", ""),
        next=policy.get("next", 0) if automatic else 0,
        checked=checked,
        checkedAt=policy.get("checkedAt", 0) if checked else 0,
        deletions=bool(policy.get("approval") and checked),
        deleteLimit=policy.get("deleteLimit", 1),
        detailsAvailable=preview,
        detailsUntil=policy.get("detailsUntil", 0) if preview else 0,
        detailsViewed=bool(preview and policy.get("detailsViewed")),
        deleteReady=bool(checked and policy.get("review") and preview),
        deleteCount=policy.get("deleteCount", 0) if checked else 0,
        last=runs[0] if runs else {},
        runs=runs,
        conflicts=runs[0].get("conflicts", 0) if runs else 0,
        legacyAutomatic=summary.get("legacyAutomatic", False),
        mappings=summary.get("mappings", 0),
        links=summary.get("links", 0),
        pending=summary.get("pending", 0),
    )


def _clear(policy):
    policy.update(automatic=False, checkedAt=0, next=0, review="", approval="", deleteCount=0, queued="")


def _settings(policy, payload, profile, now):
    need(type(payload.get("enabled")) is bool, "Aktivierung ausdrücklich auswählen.")
    if not payload["enabled"]:
        _clear(policy)
        policy["enabled"] = False
        return
    need(
        payload.get("backup") is True and payload.get("exclusive") is True,
        "Geprüfte Sicherung und Stilllegung des bisherigen Synchronisationsdienstes bestätigen.",
    )
    interval = payload.get("interval", policy.get("interval", _interval()))
    automatic = payload.get("automatic", False)
    deletions = payload.get("deletions", False)
    limit = payload.get("deleteLimit", 1)
    need(
        type(interval) is int and 30 <= interval <= DAY, "Intervall zwischen 30 und 86400 Sekunden wählen."
    )
    need(
        type(automatic) is bool and type(deletions) is bool and type(limit) is int and 1 <= limit <= 3,
        "Freigabe und Löschgrenze prüfen.",
    )
    need(not policy.get("queued"), "Ein Auftrag wartet auf Ausführung.")
    if not policy.get("enabled") or not _fresh(policy, now):
        _clear(policy)
    need(not automatic or _fresh(policy, now), "Vor der Automatik eine frische Prüfung ausführen.")
    if deletions:
        need(
            payload.get("deletePhrase") == DELETE_PHRASE
            and _fresh(policy, now)
            and policy.get("review")
            and _preview(policy, now)
            and policy.get("detailsViewed")
            and 1 <= policy["deleteCount"] <= limit,
            "Aktuelle Löschvorschau öffnen und nur den geprüften Satz innerhalb des Limits bestätigen.",
        )
    policy.update(
        enabled=True,
        signature=profile.signature,
        topology=profile.topology,
        interval=interval,
        automatic=automatic,
        next=now + interval if automatic else 0,
        deleteLimit=limit,
        approval=policy.get("review") if deletions else "",
        observed=0,
    )


def handle(action, payload, ops):
    try:
        if action == "state":
            return _view(ops.get(POLICY, {}), int(ops.clock()))
        need(
            action in ("settings", "check", "once", "details")
            and isinstance(payload, dict)
            and payload.get("confirm") is True,
            "Aktion ausdrücklich bestätigen.",
        )
        policy = ops.get(POLICY, {})
        profile, summary, reason = _probe(policy)
        need(payload.get("revision") == _revision(policy, profile), "Ansicht veraltet. Neu laden.")
        disable = action == "settings" and payload.get("enabled") is False
        need(profile or disable, reason)
        need(disable or not policy.get("busy"), "Aufgabenabgleich läuft bereits.")
        now = int(ops.clock())
        with ops.transaction() as con:
            need(ops.get(POLICY, {}, con) == policy, "Ansicht veraltet. Neu laden.")
            if action == "details":
                need(_preview(policy, now), "Keine aktuelle Vorschau. Bitte erneut prüfen.")
                items = ops.get(DETAILS, [], con)
                need(
                    items
                    and (
                        not policy.get("review")
                        or sum(item["kind"] == "deletion" for item in items) == policy["deleteCount"]
                    ),
                    "Vorschau unvollständig. Bitte erneut prüfen.",
                )
                policy["detailsViewed"] = True
                ops.put(POLICY, policy, con)
                return {"revision": payload["revision"], "items": items}
            if action == "settings":
                _settings(policy, payload, profile, now)
                if policy.get("automatic"):
                    policy.pop("autoStopped71", None)
                if not disable:
                    policy.update(minimumMaps=summary["mappings"], minimumLinks=summary["links"])
            else:
                need(
                    policy.get("enabled") and not policy.get("queued"),
                    "Aufgaben deaktiviert oder bereits vorgemerkt.",
                )
                need(
                    action == "check" or _fresh(policy, now),
                    "Zunächst eine erfolgreiche Prüfung ausführen.",
                )
                if action == "check":
                    policy.update(approval="", review="", deleteCount=0)
                policy.update(queued=action, submitted=now)
            if action in ("once", "check") or disable:
                _forget(ops, con, policy)
            policy["version"] = secrets.token_hex(16)
            ops.put(POLICY, policy, con)
        if action == "settings" and policy.get("automatic"):
            from services71 import tasks
            tasks(ops, policy)
        return _view(policy, now)
    except Problem:
        raise
    except Exception:
        raise Problem("Aufgabenverwaltung nicht verfügbar. Lokalen Zustand prüfen.") from None


@contextmanager
def _lock(path):
    fd = os.open(path, os.O_NOFOLLOW | os.O_CREAT | os.O_RDWR, 0o600)
    try:
        info = os.fstat(fd)
        need(
            stat.S_ISREG(info.st_mode)
            and info.st_nlink == 1
            and info.st_uid == os.geteuid()
            and not info.st_mode & 0o077
        )
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def _mirror_paths(directory):
    root = directory / "mirrors"
    if not root.exists() and not root.is_symlink():
        return
    need(root.is_dir() and not root.is_symlink())

    def fail(_):
        raise Problem("Private Arbeitskopie prüfen.")

    for folder, dirs, files in os.walk(root, onerror=fail):
        for name in dirs + files:
            st = (Path(folder) / name).lstat()
            need(
                (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode) and st.st_nlink == 1)
                and st.st_uid == os.geteuid()
                and not st.st_mode & 0o022
            )


def _problem(row):
    # The fork only emits fixed operational codes. Unknown errors and private
    # references (collection, href, UID, title) never reach the controller.
    code = row.get("error", "")
    if not re.fullmatch(
        r"(?:dav|linked|conflicting|simultaneous|unmanaged|delete|deletion|mirror|creation|revision|hub|duplicate|unexpected|ambiguous|vdirsyncer|nextcloud|opentodo|vikunja)-[a-z0-9-]{1,95}",
        code,
    ):
        code = "task-validation"
    return dict(
        code=code,
        peer=row["peer"] if row.get("peer") in PEERS else "all",
        fields=[f for f in row.get("fields", ()) if f in FIELDS],
    )


def _failure(action, code):
    return dict(
        action=action,
        status="error",
        counts={},
        conflicts=0,
        issues=[dict(code=code, peer="all", fields=[])],
    )


def _run(ops, policy, action):
    profile, _, _ = _probe(policy)
    if not profile:
        return _failure(action, "profile-invalid"), "", []
    from cardcal26_engine.worker import Run, Store

    check = action == "check"

    def permit(method):
        current = ops.get(POLICY, {})
        return (
            not STOP.is_set()
            and current == policy
            and current.get("enabled")
            and current.get("busy")
            and _fresh(current, int(ops.clock()))
            and (method != "DELETE" or bool(current.get("approval")))
            and _profile().signature == policy["signature"]
        )

    with _lock(profile.directory / "run.lock"):
        if not check:
            _mirror_paths(profile.directory)
            need(permit("RUN"))
        need(_profile().signature == policy["signature"] and ops.get(POLICY, {}) == policy)
        store = Store.existing(profile.directory / "state.sqlite", check=check)
        with closing(store.db):
            if check:
                need(store.db.execute("PRAGMA quick_check(1)").fetchone()[0] == "ok")
            job = Run(
                store,
                profile.directory,
                check,
                config=profile.cfg,
                permit=permit,
                delete_limit=policy.get("deleteLimit", 1) if policy.get("approval") else 0,
                approved_set=policy.get("approval", ""),
                observed=policy.get("observed", 0),
            )
            job.execute()
            need(_profile().signature == profile.signature)
            problems = [_problem(v) for v in job.issues[:24]]
            counts = dict(job.counts)
            counts["issues"] = len(job.issues)
            return (
                dict(
                    action=action,
                    status="review" if problems else "ok",
                    counts=counts,
                    conflicts=len(job.conflicts),
                    issues=problems,
                ),
                job.review_set,
                job.deletion_details + job.conflicts[:200],
            )


def _record(ops, previous, row, proof, items=()):
    now = int(ops.clock())
    row = dict(row, at=now)
    with ops.transaction() as con:
        policy = ops.get(POLICY, {}, con)
        changed = previous != policy
        if changed:
            row = _failure(row["action"], "approval-withdrawn") | {"at": now}
        _forget(ops, con, policy)
        if items and not changed:
            ops.put(DETAILS, items, con)
            policy["detailsUntil"] = now + PREVIEW_TTL
        policy.update(
            busy=False, queued="", runs=[row, *policy.get("runs", [])[:19]], version=secrets.token_hex(16)
        )
        if row["status"] == "ok":
            policy["checkedAt"] = now
            policy["next"] = (
                (now if previous.get("autoCheck") else now + policy["interval"])
                if policy["automatic"]
                else 0
            )
            if row["action"] == "check":
                policy.update(
                    approval="", review=proof, deleteCount=row["counts"].get("would_delete_tasks", 0)
                )
            elif (
                not proof
                or proof != policy.get("approval")
                or not row["counts"].get("pending_deletions")
                or row["counts"].get("deleted_tasks")
            ):
                policy.update(approval="", review="", deleteCount=0)
            elif not policy.get("observed"):
                policy["observed"] = now
        else:
            if policy.get("automatic"):
                policy["autoStopped71"] = True
            _clear(policy)
        if row["action"] == "once":
            policy["minimumLinks"] = max(
                0, policy.get("minimumLinks", 0) - 2 * row["counts"].get("deleted_tasks", 0)
            )
        ops.put(POLICY, policy, con)
    from services71 import tasks
    tasks(ops, policy)
    return row


def tick(ops):
    policy = ops.get(POLICY, {})
    now = int(ops.clock())
    if policy.get("detailsUntil") and not _preview(policy, now):
        with ops.transaction() as con:
            if ops.get(POLICY, {}, con) != policy:
                return
            _forget(ops, con, policy)
            ops.put(POLICY, policy, con)
    if not policy.get("enabled") or policy.get("busy"):
        return
    requested = policy.get("queued")
    auto = policy.get("automatic") and policy.get("next", 0) <= now
    if not requested and not auto:
        return
    action = requested or "once"
    # A fully scheduled day can be a few seconds longer than the 24h proof.
    # Refresh the dry run in that case, never silently renew long-expired jobs.
    renew = bool(
        not requested
        and auto
        and policy.get("checkedAt")
        and 0 <= now - policy["next"] <= 60
        and DAY <= now - policy["checkedAt"] < 2 * DAY + 60
    )
    if renew:
        action = "check"
    with ops.transaction() as con:
        if ops.get(POLICY, {}, con) != policy:
            return
        _forget(ops, con, policy)
        policy.update(
            busy=True, queued="", started=now, action=action, version=secrets.token_hex(16), autoCheck=renew
        )
        ops.put(POLICY, policy, con)
    proof = ""
    items = []
    if (requested and not 0 <= now - policy["submitted"] <= 600) or (
        action != "check" and not _fresh(policy, now)
    ):
        result = _failure(action, "approval-expired")
    else:
        try:
            result, proof, items = _run(ops, policy, action)
        except BlockingIOError:
            result = _failure(action, "already-running")
        except Exception:
            result = _failure(action, "task-run-failed")
    return _record(ops, policy, result, proof, items)


def healthy(ops, pid):
    beat = ops.get(HEART, {})
    return bool(pid and beat.get("pid") == pid and 0 <= ops.clock() - beat.get("at", 0) < 65)


def _heartbeat(ops):
    while not STOP.is_set():
        ops.put(HEART, dict(pid=os.getpid(), at=ops.clock()))
        STOP.wait(20)


def worker(ops):
    with _lock(ops.root / "cardcal26.worker.lock"):
        # A terminated process may have committed the last remote write.
        # Its receipts are reconciled on the next explicit dry run.
        policy = ops.get(POLICY, {})
        if policy.get("busy"):
            _record(ops, policy, _failure(policy.get("action", "once"), "worker-interrupted"), "")
        elif policy.get("enabled") and policy.get("runs"):
            # Replay a durable result if the worker stopped after its commit.
            from services71 import tasks
            tasks(ops, policy)
        thread = threading.Thread(target=_heartbeat, args=(ops,), daemon=True)
        thread.start()
        while not STOP.is_set():
            if not thread.is_alive():
                raise Problem("Aufgabenüberwachung nicht verfügbar.")
            tick(ops)
            STOP.wait(2)
        thread.join(timeout=3)
        ops.put(HEART, {})


if __name__ == "__main__":
    os.umask(0o077)
    signal.signal(signal.SIGTERM, lambda *_: STOP.set())
    signal.signal(signal.SIGINT, lambda *_: STOP.set())
    if available():
        try:
            worker(Operations())
        except Exception:
            raise SystemExit("Aufgabenprozess angehalten. Sperre und Zustand prüfen.") from None
