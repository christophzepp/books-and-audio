"""One-use notification buttons for approved imports, adapted from Powarr
backend/app/services/{action_tokens,notifier}.py. GET is always inert.
"""

import os
import re
import secrets
import time
from urllib.parse import urlsplit

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

import decision25
from music_audio import Review, digest

STORE = "direct25.receipts"
TTL = 300
ROUTE = "/api/import-decision/"
SNOW = r"[1-9][0-9]{14,19}"
HOOK = rf"https://discord\.com/api/webhooks/({SNOW})/[A-Za-z0-9._-]+"


def configure(data, cfg):
    channels = data.get("direct_channels", [])
    if not channels:
        return cfg
    if (
        os.getenv("ADMIN_COOKIE_SECURE") != "1"
        or type(channels) is not list
        or any(type(c) is not str for c in channels)
        or len(channels) > 10
        or not set(channels) <= set(cfg["action_channels"])
        or data.get("direct_consent") is not True
    ):
        raise ValueError(
            "Private Meldekanäle wählen, Einwilligung prüfen und ADMIN_COOKIE_SECURE=1 verwenden."
        )
    for ch in cfg["channels"]:
        if ch["id"] not in channels:
            continue
        endpoint = ch["endpoint"]
        if ch["kind"] == "ntfy":
            if (
                not endpoint.startswith("https://")
                or urlsplit(endpoint).query
                or ch["options"]["auth"] not in ("basic", "token")
                or any(c in ch["options"]["topics"] for c in ",\r\n")
            ):
                raise ValueError(
                    "Für Direktentscheidungen ein privates ntfy-Thema mit HTTPS und Anmeldung wählen."
                )
        elif ch["kind"] == "discord":
            if not re.fullmatch(HOOK, endpoint):
                raise ValueError(
                    "Den Webhook einer eigenen Discord-Anwendung ohne Parameter wählen."
                )
            for key in (
                "discord_app",
                "discord_channel",
                "discord_user",
                "discord_public",
            ):
                value = data.get(key)
                if not isinstance(value, str) or not re.fullmatch(
                    r"[a-fA-F0-9]{64}" if key == "discord_public" else SNOW, value
                ):
                    raise ValueError(
                        "Discord-App, Kanal, Benutzer und öffentlichen Prüfschlüssel angeben."
                    )
                cfg[key] = value
        else:
            raise ValueError("Unbekannter Direktkanal.")
    cfg["direct_channels"] = sorted(set(channels))
    cfg["direct_revision"] = secrets.token_hex(16)
    return cfg


def _label(text):
    from music_care import safe

    title = safe(text)
    if (
        not title
        or title == "Ausgeblendet"
        or "/" in title
        or "\\" in title
        or len(title) >= 160
    ):
        raise Review("Titel nur in der angemeldeten Vorschau zeigen.")
    # Keep untrusted titles from creating links, mentions or markup in chat clients.
    return re.sub(r"[^\w ÄÖÜäöüß()\-+,]", " ", title)


def _grant(db, row):
    return digest(
        db.get("manual23:" + row["service"])
        if row["service"] != "lidarr"
        else db.config
    )


def _inspect(db, ctx, row):
    import discovery23_manual as manual
    from music22 import require_window

    require_window(ctx)
    if row["service"] == "lidarr":
        return decision25.lidarr(db, ctx, row)
    return manual.dispatch(
        db,
        ctx,
        dict(service=row["service"], entry=row["entry"]),
        False,
        inspect_only=True,
    )


def prepare(db, ctx, row, item):
    # At most once per proposal, irrespective of how many channels were selected.
    label = _label(item["title"]) + " → " + _label(item["candidate"])
    try:
        if not row.get("entry"):
            raise Review("Keine Datei.")
        preview = _inspect(db, ctx, row)
        targets = [_label(t) for f in preview["files"] for t in f["targets"]]
        text = (
            label
            + " · "
            + str(len(preview["files"]))
            + " Datei(en) · "
            + ", ".join(targets)
        )
        if not targets or len(text) > 650:
            raise Review("Zusammenfassung zu lang.")
        return text, preview["key"]
    except Exception:
        # A missing proof leaves only review or local rejection available.
        return label, None


def issue(ops, cfg, ch, ident, row, plan, grant):
    if os.getenv("ADMIN_COOKIE_SECURE") != "1":
        raise Review("HTTPS-Betrieb für Direktentscheidungen erforderlich.")
    now = ops.clock()
    tokens = {}
    with ops.transaction() as con:
        if digest(ops.get("schedule", {}, con).get("reports", {})) != row["config"]:
            raise Review("Meldekanäle geändert.")
        saved = {
            k: v for k, v in ops.get(STORE, {}, con).items() if 0 <= now - v["at"] < TTL
        }
        for action in ["accept", "reject"] if plan else ["reject"]:
            secret = secrets.token_urlsafe(32)
            tokens[action] = secret
            saved[digest(secret)] = dict(
                at=now,
                ident=ident,
                channel=ch["id"],
                kind=ch["kind"],
                config=row["config"],
                action=action,
                plan=plan,
                grant=grant,
            )
        # Encrypted KV serialization sorts keys, so evict by age rather than dict order.
        ops.put(
            STORE,
            dict(sorted(saved.items(), key=lambda pair: pair[1]["at"])[-500:]),
            con,
        )
    return {
        "tokens": tokens,
        "base": cfg["action_base"],
        "app": cfg.get("discord_app"),
        "channel": cfg.get("discord_channel"),
    }


def _lookup(ops, cfg, key, kind):
    record = ops.get(STORE, {}).get(key)
    if (
        not record
        or record["kind"] != kind
        or record["channel"] not in cfg.get("direct_channels", [])
        or record["config"] != digest(cfg)
        or not 0 <= ops.clock() - record["at"] < TTL
    ):
        raise Review("Direktentscheidung abgelaufen oder widerrufen.")
    return record


def execute(db, ctx, p):
    import discovery24_queue as queue

    ops = ctx["ops"]
    record = _lookup(ops, decision25.policy(ctx), p["key"], p["kind"])
    ident = record["ident"]
    if ctx.get("job_id") != digest([STORE, ident]):
        raise Review("Unbekannter Auftrag.")
    row = db.get(decision25.STORE, {}).get(ident)
    if not row or _grant(db, row) != record["grant"]:
        raise Review("Freigabe geändert oder Entscheidung bereits getroffen.")
    case = db.get(queue.STORE + row["service"], {}).get(row["case"])
    if (
        not case
        or case.get("suspicious")
        or case["status"] != "suggested"
        or case["pair"] != row["proof"]
        or (row["service"] != "lidarr" and case["entry"] != row["entry"])
    ):
        raise Review("Vorschlag zuerst in Books & Audio prüfen.")
    action = record["action"]
    plan = record["plan"]
    if action == "accept" and not plan:
        raise Review("Dateizuordnung fehlt.")
    token = decision25.make_action_token(db, ctx, ident, action, ttl=TTL)
    return decision25.handle(
        db,
        ctx,
        dict(token=token, confirm=True, key=plan),
        direct=lambda: _lookup(ops, decision25.policy(ctx), p["key"], p["kind"]),
    )


def _one(headers, key, fmt):
    values = headers.get_all(key, [])
    if len(values) != 1 or not re.fullmatch(fmt, values[0]):
        raise ValueError
    return values[0]


def _discord(handler, cfg):
    from admin_web import parse_json

    headers = handler.headers
    stamp = _one(headers, "X-Signature-Timestamp", r"[0-9]{10,11}")
    signature = _one(headers, "X-Signature-Ed25519", r"[a-fA-F0-9]{128}")
    if abs(time.time() - int(stamp)) > 180 or "discord_public" not in cfg:
        raise ValueError
    size = int(_one(headers, "Content-Length", r"[0-9]{1,6}"))
    if not 0 < size <= 65536:
        raise ValueError
    raw = handler.rfile.read(size)
    if len(raw) != size:
        raise ValueError
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(cfg["discord_public"])).verify(
        bytes.fromhex(signature), stamp.encode() + raw
    )
    obj = parse_json(raw)
    if obj.get("type") == 1:
        return None, None
    member = obj.get("member", {}).get("user") or obj.get("user", {})
    if (
        obj.get("type") != 3
        or obj.get("application_id") != cfg["discord_app"]
        or member.get("id") != cfg["discord_user"]
        or member.get("bot")
        or obj.get("channel_id") != cfg["discord_channel"]
        or obj["data"]["component_type"] != 2
    ):
        raise ValueError
    return obj["data"]["custom_id"], obj["message"]["webhook_id"]


def receive(handler, kind, host):
    from admin_web import WebError

    ops = handler.server.operations
    cfg = ops.get("schedule", {}).get("reports", {})
    if (
        not cfg.get("direct_channels")
        or handler.server.cookie_secure is not True
        or not handler.server.auth.initialized
        or cfg["action_base"].lower() != "https://" + host.lower()
        or any(
            k in handler.headers
            for k in ("Origin", "Transfer-Encoding", "Sec-Fetch-Site", "Cookie")
        )
    ):
        raise WebError(403, "Direktentscheidungen deaktiviert.")
    try:
        if kind == "ntfy":
            secret = _one(handler.headers, "X-BA-Decision", r"[A-Za-z0-9_-]{43}")
            if handler.headers.get_all("Content-Length", []) not in ([], ["0"]):
                raise ValueError
        elif kind == "discord":
            secret, webhook = _discord(handler, cfg)
            if secret is None:
                return handler.respond(200, {"type": 1})
        else:
            raise ValueError
        if not isinstance(secret, str) or not re.fullmatch("[A-Za-z0-9_-]{43}", secret):
            raise ValueError
        key = digest(secret)
        record = _lookup(ops, cfg, key, kind)
        if kind == "discord":
            ch = next(c for c in cfg["channels"] if c["id"] == record["channel"])
            if re.fullmatch(HOOK, ch["endpoint"])[1] != webhook:
                raise ValueError
    except (
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        StopIteration,
        Review,
        InvalidSignature,
    ):
        raise WebError(401, "Ungültige oder abgelaufene Direktentscheidung.") from None
    job = digest([STORE, record["ident"]])
    try:
        if ops.poll(job)["state"] != "expired":
            raise ValueError
        ops.submit("music22", "notification25.direct", dict(key=key, kind=kind), job)
    except ValueError:
        raise WebError(
            409, "Auftrag bereits vorhanden oder Warteschlange voll."
        ) from None
    if kind == "discord":
        return handler.respond(
            200,
            dict(
                type=4,
                data=dict(
                    flags=64,
                    content="Entscheidung vorgemerkt. Ergebnis in Books & Audio prüfen.",
                ),
            ),
        )
    return handler.respond(202, {"queued": True})
