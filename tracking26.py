"""Opt-in local PinePods → GPodder relay. The web process never starts a listener.

The existing relay owns its SQLite ledger. The supervisor stores a separate
encrypted consent and heartbeat. GUI previews make no requests to PinePods,
feeds or Floppy and never run Relay's schema initialization.
"""

import contextlib
import hashlib
import ipaddress
import json
import os
import secrets
import signal
import socket
import sqlite3
import stat
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

from admin_delivery import relay_context
from gpodder_relay import Relay, encoded, handler, owner
from operations22 import Operations, digest
from tracking_projection import _INITIALIZED

ROOT = Path("/tracking")
PORT = 8791
ALIAS = "books-audio-tracking"
ENDPOINT = f"http://{ALIAS}:{PORT}"
import service_checks72 as checks

POLICY = "tracking26.policy"
PREVIEW = "tracking26.preview"
HEART = "heartbeat.tracking26"
STOP = threading.Event()
LOCAL_ERRORS = (
    ValueError,
    TypeError,
    AttributeError,
    KeyError,
    OSError,
    sqlite3.Error,
    OverflowError,
    RecursionError,
)


class Problem(ValueError):
    """Only these local, constant messages are suitable for the GUI."""


def _check(ok, message):
    if not ok:
        raise Problem(message)


def available():
    return os.environ.get("BA_TRACKING") == "1"


def _bind(resolve=False):
    # A multi-network container must never broadcast this Basic-auth listener
    # to every interface. Only the Floppy-side alias or a pinned private IP.
    name = os.getenv("BA_TRACKING_BIND", ALIAS)
    if name == ALIAS:
        if not resolve:
            return name
        addresses = {rec[4][0] for rec in socket.getaddrinfo(name, PORT, socket.AF_INET, socket.SOCK_STREAM)}
        _check(len(addresses) == 1, "Floppy-Netz und eindeutigen Tracking-Alias prüfen.")
        name = addresses.pop()
    try:
        addr = ipaddress.IPv4Address(name)
    except ValueError:
        raise Problem("Private IPv4-Adresse des Floppy-Netzes oder Tracking-Alias erforderlich.") from None
    _check(
        any(
            addr in ipaddress.ip_network(net)
            for net in ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
        ),
        "Das Relay darf nur an eine private Adresse gebunden werden.",
    )
    return name


def _private(path, limit):
    with os.fdopen(os.open(path, os.O_NOFOLLOW | os.O_RDONLY | os.O_NONBLOCK), "rb") as f:
        info = os.fstat(f.fileno())
        _check(
            stat.S_ISREG(info.st_mode) and not info.st_mode & 0o077 and info.st_uid in (0, os.geteuid()),
            "Zugriffsrechte der Tracking-Konfiguration und des API-Schlüssels prüfen (0600).",
        )
        data = f.read(limit + 1)
        _check(0 < len(data) <= limit, "Größe der Tracking-Konfiguration oder Schlüsseldatei prüfen.")
        return data


def _published(store):
    if store is not None:
        return store.list_connections()
    path = Path(os.getenv("ADMIN_STATE_DIR", "/admin-state")) / "control" / "connections-public.json"
    with path.open("rb") as f:
        return json.loads(f.read(2 * 1024 * 1024 + 1))


def _settings(store):
    root = ROOT / "state"
    info = root.lstat()
    _check(
        stat.S_ISDIR(info.st_mode)
        and not info.st_mode & 0o077
        and info.st_uid == os.geteuid()
        and os.access(root, os.W_OK | os.R_OK | os.X_OK),
        "Privaten Tracking-Zustand für das Dienstkonto schreibbar einbinden (0700).",
    )
    cfg = json.loads(_private(ROOT / "config.json", 256 * 1024))
    upstream = cfg["upstream"].rstrip("/")
    username = cfg["username"]
    baseline = cfg["baseline"]
    _check(type(baseline) is int and 0 < baseline <= time.time(), "Bestehende positive Startposition prüfen.")
    aliases = cfg.get("aliases", [])
    devices = cfg.get("exclude_devices", [])
    _check(
        isinstance(devices, list)
        and all(isinstance(d, str) for d in devices)
        and isinstance(aliases, list)
        and all(
            isinstance(a, dict) and all(isinstance(a.get(k), str) and a[k] for k in ("feed", "old", "new"))
            for a in aliases
        ),
        "Geräteausnahmen oder bestätigte Adresswechsel prüfen.",
    )
    context = relay_context(store, view=_published(store))
    _check(
        context and context[1]["upstream"] == upstream and context[1]["username"] == username,
        "Das aktive PinePods-Profil stimmt nicht mit der Tracking-Konfiguration überein.",
    )
    native = cfg.get("native_source")
    key = None
    if native is None:
        from pinepods_client import PinepodsClient

        PinepodsClient(upstream, username, "validation-only").close()
    else:
        from tracking_source import NativeTrackingSource

        keyfile = Path(native["api_key_file"])
        _check(
            keyfile.parent in (ROOT, Path("/run/secrets")),
            "Persönlichen PinePods-Schlüssel separat einbinden.",
        )
        pinned = context[1].get("user_id")
        _check(
            not pinned or pinned == native.get("user_id"),
            "Die numerische PinePods-Kontokennung stimmt nicht überein.",
        )
        with contextlib.closing(
            NativeTrackingSource(dict(native, upstream=upstream, username=username, baseline=baseline))
        ) as source:
            _private(keyfile, 4096)
            key = hashlib.sha256(source._key().encode()).hexdigest()
    signature = digest([cfg, key, info.st_dev, info.st_ino, _bind()])
    return cfg, signature


def _ledger():
    root = ROOT / "state"
    signature = None
    for suffix in ("", "-wal", "-shm", "-journal"):
        try:
            st = (root / ("relay.sqlite" + suffix)).lstat()
        except FileNotFoundError:
            continue
        _check(
            stat.S_ISREG(st.st_mode)
            and st.st_uid == os.geteuid()
            and st.st_nlink == 1
            and not st.st_mode & 0o022,
            "Unsichere Tracking-Datenbank oder Begleitdatei.",
        )
        if not suffix:
            signature = [st.st_dev, st.st_ino]
        _check(signature is not None, "Unvollständige Tracking-Datenbank. Sicherung kontrollieren.")
    return signature


def _inspect(cfg):
    """A read-only, scope-checked summary. Never decode the entire pending batch."""
    native = cfg.get("native_source")
    mode = "native-state" if native is not None else "legacy-actions"
    identity = _ledger()
    result = {
        "mode": mode,
        "baseline": cfg["baseline"],
        "acknowledged": cfg["baseline"],
        "pending_actions": 0,
        "last_poll": None,
        "blocked": 0,
        "outstanding_events": 0,
        "initial": True,
    }
    if identity is None:
        _check(
            native is not None,
            "Der Aktionsmodus benötigt die bisherige Datenbank mit bestätigter Importposition.",
        )
        _check(
            not any((ROOT / "state").iterdir()),
            "Für eine neue Basis muss das Tracking-Zustandsverzeichnis leer sein.",
        )
    else:
        dbpath = ROOT / "state" / "relay.sqlite"
        with contextlib.closing(sqlite3.connect(dbpath.as_uri() + "?mode=ro", uri=True, timeout=0.5)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("BEGIN")
            scope = [cfg["upstream"].rstrip("/"), cfg["username"]]
            _check(
                Relay.get(db, "scope") == encoded(scope + [cfg["baseline"], cfg.get("exclude_devices", [])])
                and Relay.get(db, "delivery_mode") == mode,
                "Quelle, Konto, Startposition, Geräteausnahmen oder Betriebsart weichen vom gespeicherten Stand ab.",
            )
            ack = Relay.get(db, "ack")
            last = Relay.get(db, "last_poll")
            _check(
                type(ack) is int
                and ack >= cfg["baseline"]
                and (last is None or type(last) is int and last > 0),
                "Die gespeicherte Importposition ist ungültig.",
            )
            row = db.execute("""SELECT json_type(value),json_array_length(value,'$.actions'),
                         json_array_length(value,'$.fingerprints'),json_extract(value,'$.timestamp')
                         FROM state WHERE id='pending'""").fetchone()
            _check(
                row
                and (
                    row[0] == "null"
                    or row[0] == "object"
                    and type(row[1]) is int
                    and row[1] == row[2]
                    and type(row[3]) is int
                    and row[3] >= ack
                ),
                "Die gespeicherte Antwort ist unvollständig.",
            )
            result.update(acknowledged=ack, last_poll=last, pending_actions=row[1] or 0)
            if native is None:
                _check(
                    last is not None and not Relay.get(db, "native_scope"),
                    "Nur einen bereits genutzten GPodder-Aktionsmodus übernehmen.",
                )
                result.update(initial=False)
            else:
                _check(
                    Relay.get(db, "native_scope")
                    == encoded(scope + [native.get("user_id"), native.get("server_version", "0.9.0")]),
                    "Das native Konto oder die bestätigte PinePods-Version hat sich geändert.",
                )
                initialized = db.execute(
                    "SELECT 1 FROM native_tracking_events WHERE event_id=? AND kind='baseline'",
                    (_INITIALIZED,),
                ).fetchone()
                if not initialized:
                    _check(
                        last is None
                        and not row[1]
                        and not db.execute("SELECT 1 FROM native_tracking_episodes LIMIT 1").fetchone(),
                        "Die native Vergleichsbasis ist unvollständig.",
                    )
                result["initial"] = not initialized
                if db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='native_outbox'"
                ).fetchone():
                    total, blocked = db.execute("SELECT COUNT(*),COUNT(reason) FROM native_outbox").fetchone()
                    result.update(blocked=blocked, outstanding_events=total)
    if result["initial"]:
        _check(
            native.get("recovery_ids", []) == [],
            "Für eine neue Basis müssen die Wiederherstellungs-IDs leer sein.",
        )
        _check(
            type(native.get("user_id")) is int,
            "Für eine neue Basis die persönliche PinePods-Nutzer-ID festlegen.",
        )
    return identity, result


@contextlib.contextmanager
def _ownership(root):
    with contextlib.ExitStack() as stack:
        try:
            stack.enter_context(owner(root))
        except ValueError:
            raise Problem(
                "Das Tracking-Verzeichnis wird bereits verwendet. Bisherigen Dienst stoppen."
            ) from None
        yield


def _fresh(ops, beat):
    return 0 <= ops.clock() - beat.get("at", 0) < 65


def healthy(ops, pid):
    """Supervisor health checks local process liveness, never a remote playlist."""
    beat = ops.get(HEART, {})
    policy = ops.get(POLICY, {})
    return bool(
        pid
        and beat.get("pid") == pid
        and _fresh(ops, beat)
        and (
            not policy.get("enabled")
            and beat.get("phase") == "idle"
            or policy.get("enabled")
            and beat.get("phase") == "running"
            and beat.get("rev") == policy.get("rev")
        )
    )


def _same(policy, signature, identity):
    _check(
        policy.get("signature") == signature and policy.get("identity") == identity,
        "Konfiguration, Schlüssel oder Datenbank gewechselt. Deaktivieren und erneut prüfen.",
    )


def _revision():
    return secrets.token_hex(16)


def _handle(action, payload, ops, store):
    _check(
        isinstance(payload, dict) and action in ("status", "preview", "enable", "disable"),
        "Ungültige Tracking-Anfrage.",
    )
    required = {"enable": {"confirm", "token"}, "disable": {"confirm"}}.get(action, set())
    _check(
        set(payload) == required and (not required or payload["confirm"] is True),
        "Ausdrückliche Bestätigung erforderlich.",
    )
    if action == "disable":
        with ops.transaction() as con:
            checks.retire(ops, con, checks.TRACK)
            ops.put(POLICY, {"enabled": False, "rev": _revision()}, con)
            ops.put(PREVIEW, {}, con)
            ops.log(con, "tracking26", _revision(), "disable", "done")
    policy = ops.get(POLICY, {})
    beat = ops.get(HEART, {})
    enabled = bool(policy.get("enabled"))
    running = _fresh(ops, beat) and beat.get("phase") in ("running", "draining")
    out = {
        "available": available(),
        "enabled": enabled,
        "running": running,
        "fetch72": checks.status(ops, checks.TRACK) if enabled else {},
        "ready": False,
        "mode": None,
        "initial": False,
        "baseline": None,
        "acknowledged": None,
        "last_poll": None,
        "blocked": 0,
        "outstanding_events": 0,
        "pending_actions": 0,
        "reason": "",
        "endpoint": ENDPOINT,
    }
    if not available():
        _check(action in ("status", "disable"), "Interner Tracking-Dienst ist im Stack nicht freigeschaltet.")
        out["reason"] = (
            "Interner Dienst im Stack ausgeschaltet. Ein separater Tracking-Stack bleibt unabhängig."
        )
        out["running"] = False
        return out
    if action == "disable":
        out["reason"] = (
            "Dienst wird angehalten. Laufende Anfragen abschließen lassen."
            if running
            else "Dienst deaktiviert."
        )
        return out
    try:
        if action != "status":
            _check(
                not enabled and not running,
                "Dienst zuerst deaktivieren und das Ende laufender Anfragen abwarten.",
            )
        cfg, signature = _settings(store)
        with contextlib.nullcontext() if enabled else _ownership(ROOT / "state"):
            identity, summary = _inspect(cfg)
            out.update(summary)
            if enabled:
                _same(policy, signature, identity)
                out["ready"] = True
                if _fresh(ops, beat) and beat.get("rev") == policy["rev"] and beat.get("phase") == "error":
                    out["ready"] = False
                    out["reason"] = beat["reason"]
                elif not running:
                    out["reason"] = "Warte auf den Tracking-Prozess."
                return out
            out["ready"] = True
            if action == "status":
                return out
            preview = digest([signature, identity, summary, policy.get("rev")])
            with ops.transaction() as con:
                _check(ops.get(POLICY, {}, con) == policy, "Freigabe wurde zwischenzeitlich geändert.")
                if action == "preview":
                    token = secrets.token_hex(32)
                    ops.put(PREVIEW, {"token": token, "at": ops.clock(), "preview": preview}, con)
                    out.update(
                        token=token, reason="Vorschau fünf Minuten gültig. Bisherigen Dienst gestoppt lassen."
                    )
                else:
                    previous = ops.get(PREVIEW, {}, con)
                    _check(
                        previous.get("preview") == preview
                        and 0 <= ops.clock() - previous["at"] < 300
                        and isinstance(payload["token"], str)
                        and payload["token"].isascii()
                        and secrets.compare_digest(payload["token"], previous["token"]),
                        "Vorschau ist abgelaufen oder der Zustand hat sich geändert. Erneut prüfen.",
                    )
                    ops.put(
                        POLICY,
                        {
                            "enabled": True,
                            "rev": _revision(),
                            "signature": signature,
                            "identity": identity,
                            "minimum": summary["acknowledged"],
                        },
                        con,
                    )
                    ops.put(PREVIEW, {}, con)
                    ops.log(con, "tracking26", _revision(), "enable", "done")
                    out.update(enabled=True, reason="Freigegeben. Warte auf den Tracking-Prozess.")
    except LOCAL_ERRORS as exc:
        if action == "enable":
            raise
        # Always permit disconnect, including malformed/missing mounts or credentials.
        out.update(ready=False, reason=_reason(exc))
    return out


def _reason(exc):
    if isinstance(exc, Problem):
        return str(exc)
    if isinstance(exc, sqlite3.Error):
        return "Tracking-Datenbank unvollständig oder gesperrt. Zustand und Sicherung prüfen."
    return "Private Einbindungen, Konfiguration, PinePods-Profil und Rechte prüfen."


def handle(action, payload, ops, store=None):
    try:
        return _handle(action, payload, ops, store)
    except LOCAL_ERRORS as exc:
        raise ValueError(_reason(exc)) from None


def _heartbeat(ops, policy, phase, reason=""):
    ops.put(
        HEART,
        {"phase": phase, "pid": os.getpid(), "at": ops.clock(), "rev": policy.get("rev"), "reason": reason},
    )


class Listener(ThreadingHTTPServer):
    """Bound the number of authentication requests and drain on hand-off."""

    daemon_threads = False
    block_on_close = True
    request_queue_size = 8
    timeout = 1

    def __init__(self, *args):
        self.slots = threading.BoundedSemaphore(6)
        super().__init__(*args)

    def process_request(self, request, address):
        if not self.slots.acquire(False):
            self.shutdown_request(request)
            return
        try:
            request.settimeout(15)
            super().process_request(request, address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        # Do not log request data, upstream exceptions or credentials.
        pass


@contextlib.contextmanager
def _activate(ops, policy):
    """Only the worker may initialize the existing relay and its SQLite schema."""
    _check(available() and policy.get("enabled"), "Tracking ist deaktiviert.")
    cfg, signature = _settings(None)
    with _ownership(ROOT / "state"):
        identity, summary = _inspect(cfg)
        _same(policy, signature, identity)
        _check(
            summary["acknowledged"] >= policy["minimum"],
            "Importposition wurde zurückgesetzt. Sicherung prüfen.",
        )
        _check(ops.get(POLICY) == policy, "Freigabe wurde geändert.")
        relay = Relay(cfg, ROOT / "state", expected_ledger=tuple(identity) if identity else None)
        with contextlib.ExitStack() as stack:
            if relay.native_source is not None:
                stack.callback(relay.native_source.close)
            current = _ledger()
            _check(
                current and (identity is None or identity == current),
                "Datenbank wurde während der Aktivierung ersetzt.",
            )
            relay._ledger = tuple(current)
            if identity is None:
                # A successful bootstrap is never repeated after database loss.
                # If the process died before this commit, a fresh preview is required.
                with ops.transaction() as con:
                    _check(ops.get(POLICY, {}, con) == policy, "Freigabe wurde geändert.")
                    policy = dict(policy, identity=current)
                    ops.put(POLICY, policy, con)
            yield relay, policy


def _serve(ops, policy):
    with _activate(ops, policy) as (relay, active):
        try:
            def observe(started, code):
                checks.record(ops, checks.TRACK, active["rev"], started, code)
            server = Listener((_bind(True), PORT), handler(relay, observe))
        except OSError:
            raise Problem("Floppy-Netz, privaten Tracking-Alias und freien Port 8791 prüfen.") from None
        with server:
            _heartbeat(ops, active, "running")
            ops.notify("tracking26.service", "Tracking · Dienst bereit", "recovered")
            check = time.monotonic() + 15
            try:
                while not STOP.is_set() and ops.get(POLICY) == active:
                    if time.monotonic() >= check:
                        _, signature = _settings(None)
                        _same(active, signature, _ledger())
                        _heartbeat(ops, active, "running")
                        check = time.monotonic() + 15
                    server.handle_request()
            finally:
                _heartbeat(ops, active, "draining")


def worker(ops):
    idle = 0
    while not STOP.is_set():
        policy = ops.get(POLICY, {})
        if not policy.get("enabled"):
            if time.monotonic() >= idle:
                _heartbeat(ops, policy, "idle")
                idle = time.monotonic() + 20
            STOP.wait(1)
            continue
        idle = 0
        try:
            _serve(ops, policy)
        except LOCAL_ERRORS as exc:
            reason = _reason(exc)
            _heartbeat(ops, policy, "error", reason)
            ops.notify("tracking26.service", "Tracking · " + reason, "critical")
            for _ in range(20):
                if STOP.wait(1) or ops.get(POLICY) != policy:
                    break
    _heartbeat(ops, {}, "stopped")


if __name__ == "__main__":
    os.umask(0o077)
    signal.signal(signal.SIGTERM, lambda *_: STOP.set())
    signal.signal(signal.SIGINT, lambda *_: STOP.set())
    if available():
        worker(Operations())
