"""Integrated arr-mcp history, credentials, offline metadata and connection diagnostics."""

import base64
import copy
import hashlib
import hmac
import json
import os
import re
import shutil
import stat
import threading
import time
from pathlib import Path
from operations22 import digest

OPTIONS = dict(
    history=False, ratings=False, music=False, days=30, sync_hours=0, imdb_days=7, show_all=False, cards=False
)
SYNC = "arr24.schedule"
LOCK = threading.Lock()
HOOKS = {"radarr", "sonarr", "lidarr", "jellyfin", "plex"}


def config(data, old):
    values = {k: data.get(k) is True for k in ("history", "ratings", "music", "show_all", "cards")}
    for key, lo, hi in [("days", 1, 3650), ("sync_hours", 0, 720), ("imdb_days", 1, 365)]:
        n = data.get(key, OPTIONS[key])
        if type(n) is not int or not lo <= n <= hi:
            raise ValueError("Ungültiger Wert für " + key)
        values[key] = n
    token = data.get("hook_key")
    if token:
        if not isinstance(token, str) or not re.fullmatch("[a-zA-Z0-9_-]{32,120}", token):
            raise ValueError("Webhook-Schlüssel mit mindestens 32 Zeichen verwenden.")
        values["hook_digest"] = hashlib.sha256(token.encode()).hexdigest()
    elif old.get("hook_digest") and not data.get("forget_key"):
        values["hook_digest"] = old["hook_digest"]
    return values


def public(ctx, cfg):
    prefs = cfg.get("prefs", {})
    return dict(
        **{k: prefs.get(k, v) for k, v in OPTIONS.items()},
        hook_ready=bool(prefs.get("hook_digest")),
        runs=ctx["ops"].get(SYNC, {}),
    )


def secret(source):
    if not isinstance(source, str) or not re.fullmatch(r"(env|file):[A-Z0-9_]{1,60}", source):
        raise ValueError("Als Quelle env:NAME oder file:NAME angeben.")
    mode, key = source.split(":")
    if mode == "env":
        value = os.getenv("BA_MEDIA_" + key)
    else:
        f = Path("/run/secrets") / ("BA_MEDIA_" + key)
        try:
            if not stat.S_ISREG(f.lstat().st_mode) or f.stat().st_size > 4097:
                raise ValueError
            value = f.read_text().rstrip("\r\n")
        except (OSError, ValueError):
            value = None
    if not value or len(value) > 4096 or value.startswith("$" + "{") or any(c in value for c in "\r\n\0"):
        raise ValueError("Die freigegebene Schlüsselquelle fehlt oder ist ungültig.")
    return value


def resolve(cfg):
    import arr23

    if not cfg.get("sources24"):
        return cfg
    cfg = copy.deepcopy(cfg)
    targets = dict(arr23._instances(cfg["services"]))
    for name, binding in cfg["sources24"].items():
        value = secret(binding["source"])
        if digest(value) != binding["identity"]:
            raise ValueError("Schlüsselquelle geändert. Zielprofil prüfen und neu speichern.")
        targets[name][binding["field"]] = value
    return cfg


def attachment(ctx, cfg):
    import arr23

    prefs = cfg.get("prefs", {})
    if not (prefs.get("history") or prefs.get("ratings")):
        return None
    root = Path(ctx["root"]) / "arr-data"
    root.mkdir(exist_ok=True, mode=0o700)
    identities = sorted(
        (
            name,
            p.get("url"),
            digest(
                [p.get(k) for k in ("username", "api_key", "password", "default_user", "allow_other_users")]
            ),
        )
        for name, p in arr23._instances(cfg["services"])
    )
    scope = digest(identities)
    if root.is_symlink() or (root / scope).is_symlink():
        raise ValueError("Ungültiges lokales Archivverzeichnis.")
    return dict(
        dir=str(root.resolve()),
        scope=scope,
        history=bool(prefs.get("history")),
        music=bool(prefs.get("music")),
        days=prefs.get("days", 30),
        ratings=bool(prefs.get("ratings")),
    )


def connection(ctx, cfg, p):
    import arr23

    tmp = copy.deepcopy(cfg)
    arr23._change(tmp, "save", dict(p, level="read"))
    ident = p["kind"] + ("/" + p["name"].strip() if p.get("name", "").strip() else "")
    entry = dict(arr23._instances(arr23._resolve(ctx, tmp)["services"]))[ident]
    services = {p["kind"]: [entry] if "/" in ident else entry}
    arr23._media(ctx, dict(enabled=True, services=services))
    return arr23._redact(arr23._run(ctx, action="dashboard", services=services), services)


def evaluate(ctx, cfg, action, **kw):
    import arr23

    if not cfg.get("enabled"):
        raise ValueError("Medienwerkzeuge sind ausgeschaltet.")
    cfg = arr23._resolve(ctx, cfg)
    local = attachment(ctx, cfg)
    if action in ("dashboard", "syncPlays") or kw.get("service") == "plex":
        arr23._media(ctx, cfg)
    if action == "hook":
        service = kw.get("service", "")
        if not local or not local["history"] or service.split("/")[0] not in HOOKS:
            raise ValueError("Ereignisarchiv deaktiviert.")
    if action == "refreshRatings" and (
        not local or not local["ratings"] or shutil.disk_usage(local["dir"]).free < 6 * 1024**3
    ):
        raise ValueError("Für IMDb mindestens 6 GiB freien Platz im Zustandsverzeichnis bereitstellen.")
    return arr23._redact(
        arr23._run(ctx, services=cfg["services"], primary=cfg["primary"], action=action, local=local, **kw),
        cfg["services"],
    )


def launch(ctx, cfg, action):
    import arr23

    key = "ratings" if action == "refreshRatings" else "history"
    if not cfg.get("enabled") or not cfg.get("prefs", {}).get(key):
        raise ValueError("Archivfunktion zuerst aktivieren.")
    if not ctx.get("maintenance", lambda: False)():
        raise ValueError("Die Verarbeitung ist nur im Wartungsfenster möglich.")
    ops = ctx["ops"]

    def mark(status):
        with ops.transaction() as con:
            state = ops.get(SYNC, {}, con)
            state[action] = dict(at=int(time.time()), status=status, revision=cfg["revision"])
            ops.put(SYNC, state, con)

    def run():
        try:
            with ctx["import_lock"]() as acquired:
                if not acquired or ops.get(arr23.CONFIG, {}).get("revision") != cfg["revision"]:
                    mark("Verschoben")
                    return
                result = evaluate(ctx, cfg, action)["value"]
                mark(
                    "Aktualisiert"
                    if action == "refreshRatings" or result.get("updated")
                    else "Keine neue Bestätigung"
                )
        except Exception:
            mark("Fehler")
        finally:
            LOCK.release()

    if not LOCK.acquire(blocking=False):
        raise ValueError("Archiv wird bereits aktualisiert.")
    try:
        mark("Läuft")
        threading.Thread(target=run, daemon=True, name="arr-archive").start()
    except Exception:
        LOCK.release()
        raise
    return {"ok": True}


def tick(ctx):
    import arr23

    ops = ctx["ops"]
    cfg = ops.get(arr23.CONFIG, {})
    prefs = cfg.get("prefs", {})
    if not cfg.get("enabled") or not (
        prefs.get("ratings") or prefs.get("history") and prefs.get("sync_hours")
    ):
        return
    if not ctx["maintenance"]():
        return
    runs = ops.get(SYNC, {})
    for key, secs in [
        ("refreshRatings", prefs["imdb_days"] * 86400 if prefs["ratings"] else 0),
        ("syncPlays", prefs["sync_hours"] * 3600 if prefs["history"] else 0),
    ]:
        prev = runs.get(key, {})
        if secs and prev.get("status") != "Aktualisiert":
            secs = min(secs, 3600)
        if secs and time.time() - prev.get("at", 0) >= secs and not LOCK.locked():
            launch(ctx, cfg, key)
            break


def receive(handler, path):
    from admin_web import WebError
    import arr23

    ops = getattr(handler.server, "operations", None)
    if not ops or handler.headers.get_all("Origin") or handler.headers.get_all("Transfer-Encoding"):
        raise WebError(403, "Kein Ereigniszugang.")
    cfg = ops.get(arr23.CONFIG, {})
    prefs = cfg.get("prefs", {})
    service = path.removeprefix("/api/media-events/")
    auth = handler.headers.get_all("Authorization", [])
    if service.startswith("plex/") and not auth:
        service, _, token = service.partition("/")
    else:
        token = auth[0][7:] if len(auth) == 1 and auth[0].startswith("Bearer ") else ""
        if (
            service.split("/")[0] in ("radarr", "sonarr", "lidarr")
            and len(auth) == 1
            and auth[0].lower().startswith("basic ")
        ):
            try:
                # The *arr webhook forms have a username/password pair and no bearer field.
                user, token = base64.b64decode(auth[0][6:], validate=True).decode("ascii").split(":", 1)
                if user != "books":
                    token = ""
            except ValueError:
                token = ""
    if (
        not cfg.get("enabled")
        or not prefs.get("history")
        or not token
        or not hmac.compare_digest(hashlib.sha256(token.encode()).hexdigest(), prefs.get("hook_digest", ""))
        or service.split("/")[0] not in HOOKS
        or service not in dict(arr23._instances(cfg["services"]))
    ):
        raise WebError(403, "Ereigniszugang nicht freigegeben.")
    if service == "plex" and handler.headers.get_content_type() == "multipart/form-data":
        from email import policy
        from email.parser import BytesParser

        lengths = handler.headers.get_all("Content-Length", [])
        if len(lengths) != 1 or not re.fullmatch("[0-9]{1,7}", lengths[0]) or int(lengths[0]) > 2097152:
            raise WebError(413, "Ereignis zu groß.")
        try:
            msg = BytesParser(policy=policy.default).parsebytes(
                b"Content-Type: "
                + handler.headers["Content-Type"].encode()
                + b"\r\n\r\n"
                + handler.rfile.read(int(lengths[0]))
            )
            payload = next(
                part
                for part in msg.iter_parts()
                if part.get_param("name", header="content-disposition") == "payload"
            )
            event = json.loads(payload.get_payload(decode=True))
        except (ValueError, TypeError, StopIteration):
            raise WebError(400, "Plex-Ereignis ungültig.") from None
    else:
        event = handler.body()
    if not isinstance(event, dict):
        raise WebError(400, "Ungültiges Ereignis.")
    if event.get("eventType") == "Test":
        return handler.respond(200, {"ok": True})
    data = dict(revision=cfg["revision"], service=service, event=event)
    try:
        job = ops.submit("ai22", "arr.hook", data, digest(["media-event", data, int(time.time() // 300)]))
    except ValueError:
        raise WebError(409, "Ereignis abgelehnt.") from None
    return handler.respond(202, {"id": job})
