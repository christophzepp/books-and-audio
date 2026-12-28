"""Native Powarr notification decisions (action_tokens.py & notifier.py).
Only opaque links are sent out. Arrival by GET never performs an action.
"""

import base64
import hashlib
import hmac
import re
import secrets
import time
from urllib.parse import urlsplit

from music_audio import Review, digest

TOKEN_TTL = 7 * 86400
STORE = "alerts25"
FIELDS = {
    "imports": "Importe",
    "artists": "Aufgenommene Künstler",
    "playlists": "Erstellte Playlists",
    "cleanup": "Bereinigte Dateien",
}


def settings(data, cfg):
    day = data.get("day", 0)
    sections = data.get("sections", list(FIELDS))
    if (
        type(day) != int
        or not 0 <= day <= 6
        or not isinstance(sections, list)
        or not set(sections) <= set(FIELDS)
    ):
        raise ValueError("Berichtsbereiche und Wochentag prüfen.")
    url = data.get("action_base", "").rstrip("/")
    count = data.get("action_limit", 5)
    if type(count) != int or not 1 <= count <= 20:
        raise ValueError("Zwischen 1 und 20 Einzelfälle wählen.")
    channels = data.get("action_channels", [])
    if not isinstance(channels, list) or not set(channels) <= set(
        c["id"] for c in cfg["channels"] if c["kind"] in ("ntfy", "discord")
    ):
        raise ValueError("Aktionskanäle prüfen.")
    if url:
        u = urlsplit(url)
        if not (
            u.scheme == "https"
            and u.hostname
            and re.fullmatch(r"https://[a-zA-Z0-9.\-]+(?::\d+)?", url)
            and len(url) < 180
        ):
            raise ValueError("HTTPS-Basisadresse ohne Pfad angeben.")
        if u.port == 0:
            raise ValueError("Port prüfen.")
    if channels and not url:
        raise ValueError("Basisadresse für Importmeldungen angeben.")
    cfg.update(
        day=day,
        sections=sections,
        action_base=url,
        action_limit=count,
        action_channels=channels,
    )
    from direct25 import configure

    return configure(data, cfg)


def _get_secret(db, ctx):
    sealed = db.get("notify_action_secret")
    if not sealed:
        sealed = ctx["seal"](secrets.token_hex(32))
        db.put("notify_action_secret", sealed)
    return ctx["unseal"](sealed)


def make_action_token(db, ctx, import_id, action, ttl=TOKEN_TTL):
    secret = _get_secret(db, ctx)
    exp = int(time.time()) + ttl
    payload = f"{import_id}|{action}|{exp}"
    sig = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return base64.urlsafe_b64encode(f"{payload}|{sig}".encode()).decode().rstrip("=")


def verify_action_token(db, ctx, token):
    try:
        if not isinstance(token, str) or not re.fullmatch(
            "[a-zA-Z0-9_-]{80,210}", token
        ):
            return None
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)).decode()
        ident, action, exp, sig = raw.rsplit("|", 3)
        payload = f"{ident}|{action}|{exp}"
        expect = hmac.new(
            _get_secret(db, ctx).encode(), payload.encode(), hashlib.sha256
        ).hexdigest()
        if (
            not hmac.compare_digest(sig, expect)
            or int(exp) <= time.time()
            or action not in ("accept", "reject")
        ):
            return None
        return ident, action
    except (ValueError, TypeError):
        return None


def policy(ctx):
    if "ops" not in ctx:
        return {}
    return ctx["ops"].get("schedule", {}).get("reports", {})


def schedule(db, ctx, service, scope, rows):
    config = policy(ctx)
    if not rows or not config.get("action_channels"):
        return
    fresh = {}
    for key, item in rows:
        ident = secrets.token_hex(16)
        entry = item.get("entry")
        if service == "lidarr" and type(item.get("queue_id")) == int:
            entry = {"queue": item["queue_id"]}
        fresh[ident] = dict(
            at=int(time.time()),
            scope=scope,
            service=service,
            case=key,
            entry=entry,
            proof=digest([item["title"], item["candidate"]]),
            config=digest(config),
        )
    saved = {
        k: r for k, r in db.get(STORE, {}).items() if time.time() - r["at"] < TOKEN_TTL
    }
    saved.update(fresh)
    db.put(STORE, dict(list(saved.items())[-500:]))
    from notify24 import send
    import direct25

    proposals = dict(rows)
    plans = {}

    for channel in config["channels"]:
        if channel["id"] not in config["action_channels"] or not channel.get(
            "enabled", True
        ):
            continue
        try:
            if len(fresh) > config.get("action_limit", 5):
                if not send(
                    channel,
                    f"{service} · {len(fresh)} neue Zuordnungen in Books & Audio prüfen.",
                ):
                    raise ValueError
            else:
                for ident, row in fresh.items():
                    links = {}
                    for key, label in (("accept", "Annehmen"), ("reject", "Ablehnen")):
                        if key == "accept" and not row["entry"]:
                            continue
                        links[label] = (
                            config["action_base"]
                            + "/#decision25="
                            + make_action_token(db, ctx, ident, key)
                        )
                    detail = f"{service} · Neuer Importvorschlag {ident[:6]} in Books & Audio"
                    options = {}
                    if channel["id"] in config.get("direct_channels", []):
                        if ident not in plans:
                            try:
                                plans[ident] = direct25.prepare(
                                    db, ctx, row, proposals[row["case"]]
                                )
                            except Review:
                                plans[ident] = None
                        if plans[ident]:
                            label, proof = plans[ident]
                            detail = f"{service} · {label} · Direktwahl für 5 Minuten"
                            options["direct"] = direct25.issue(
                                ctx["ops"],
                                config,
                                channel,
                                ident,
                                row,
                                proof,
                                direct25._grant(db, row),
                            )
                    if not send(channel, detail, links, **options):
                        raise ValueError
        except Exception:
            ctx["ops"].notify(
                "action25." + channel["id"],
                "Importmeldung konnte nicht zugestellt werden.",
                "warning",
            )


def lidarr(db, ctx, ref, job=None, expected=None, confirmed=False, *, direct=None):
    """Verify a prepared import against the same source, live queue and immutable preview."""
    import discovery24_queue as queue
    import music22 as music
    import music_care as care

    cfg = db.config
    music.require_window(ctx)
    if job is None:
        profile, scope = care._profile(ctx, "lidarr")
        if (
            scope != ref["scope"]
            or profile.get("url") != cfg["url"]
            or not cfg["secret"]
            or not hmac.compare_digest(
                profile["key"].encode(), ctx["unseal"](cfg["secret"]).encode()
            )
        ):
            raise Review("Lidarr-Profile stimmen nicht überein.")
        rows = [
            r
            for r in music.Lidarr(cfg, ctx).queue()
            if r.get("id") == ref["entry"]["queue"]
        ]
        if (
            len(rows) != 1
            or queue.identify("lidarr", scope, rows[0]) != ref["case"]
            or rows[0].get("downloadClient") != cfg["client"]
        ):
            raise Review("Warteschlangeneintrag geändert.")
        job = db.job(music.identity(cfg, rows[0]))
        if not job or job["row"] != music.queue_record(rows[0]):
            raise Review("Zuerst den Eingang im Musikbereich prüfen.")
    if (
        job.get("status") != "ready"
        or job.get("config") != digest(cfg)
        or not cfg["enabled"]
        or not job.get("plan", {}).get("revision")
        or db.get("tested") != digest(cfg)
        or db.pending()
    ):
        raise Review("Geprüfter Testimport und aktuelle Vorschau erforderlich.")
    import music_blocks32
    music_blocks32.check(db, job["row"], ctx=ctx)
    plan = job["plan"]
    if not plan.get("actions"):
        raise Review("Keine eindeutigen Titel.")
    music.refresh(music.Lidarr(cfg, ctx), cfg, job["row"])
    proof = digest([job["id"], job["row"], job["config"], plan])
    if confirmed:
        if expected != proof:
            raise Review("Importplan geändert.")
        if direct is not None and direct()["plan"] != proof:
            raise Review("Freigabe erloschen.")
        music.approve_import(db, job, "approve", dict(revision=plan["revision"]))
    return dict(
        key=proof,
        job=job["id"],
        files=[
            dict(
                file=str(a["file"]).split("/")[-1],
                targets=[
                    f"{plan.get('artist', '')} · {plan.get('album', '')} · Titel {a['track']}"
                    + (" (Qualitätsverbesserung)" if a.get("old_id") else "")
                ],
            )
            for a in plan["actions"]
        ],
    )


def handle(db, ctx, p, *, direct=None):
    import discovery23_manual as manual
    import discovery24_queue as queue
    import music_care as care

    ident, decision = verify_action_token(db, ctx, p.get("token")) or (None, None)
    saved = db.get(STORE, {})
    row = saved.get(ident)
    if not row or digest(policy(ctx)) != row["config"]:
        raise Review("Link abgelaufen, bereits benutzt oder Kanäle geändert.")
    service = row["service"]
    if care.profile_scopes(ctx).get(service) != row["scope"]:
        raise Review("Profil geändert.")
    cases = queue.list_cases(db, ctx, service, row["scope"])
    item = next((x for x in cases["rows"] if x["id"] == row["case"]), None)
    if (
        not item
        or item["status"] != "suggested"
        or digest([item["title"], item["candidate"]]) != row["proof"]
    ):
        raise Review("Vorschlag bereits bearbeitet oder geändert.")
    args = dict(service=service, entry=row["entry"])
    if p.get("confirm") is not True:
        detail = {}
        if decision == "accept":
            detail = (
                lidarr(db, ctx, row)
                if service == "lidarr"
                else manual.dispatch(db, ctx, args, False)
            )
        return dict(
            decision=decision,
            service=service,
            title=item["title"],
            candidate=item["candidate"],
            preview=detail,
        )
    if direct is not None:
        direct()
    del saved[ident]
    db.put(STORE, saved)
    if decision == "reject":
        queue.handle(
            db,
            ctx,
            "mark",
            dict(
                service=service,
                target="rejected",
                ids=[item["id"]],
                confirm=True,
                revision=cases["revision"],
            ),
        )
    elif service == "lidarr":
        lidarr(db, ctx, row, expected=p.get("key"), confirmed=True, direct=direct)
        return {
            "outcome": "Einzelfreigabe in Musik vorgemerkt. Vor dem Import wird die Audiofassung erneut geprüft."
        }
    else:
        manual.dispatch(
            db, ctx, dict(args, confirm=True, key=p.get("key")), True, direct=direct
        )
    return {
        "outcome": "Abgelehnt"
        if decision == "reject"
        else "Auftrag übermittelt. Bestätigung im Importverlauf prüfen."
    }
