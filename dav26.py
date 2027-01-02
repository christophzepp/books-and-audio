"""Standard CardAndCalSyncer module for the authenticated Books & Audio shell.

All DAV I/O belongs to the supervised worker. Only bounded encrypted intents
and previews cross the web boundary. No vCards, iCalendar payloads or credentials
are written to plaintext config or activity logs.
"""

import asyncio
import base64
import fcntl
import hashlib
import logging
import os
import re
import secrets
import signal
import threading
import time
from urllib.parse import urlencode, urlsplit

from dav26_engine import Refused, require, validate_url
from dav26_engine.original import (
    GOOGLE_AUTH_URL,
    GOOGLE_SCOPES,
    _parse_oauth_response,
    vpair_name,
)
from operations22 import Operations

CFG = "dav26.config"
JOB = "dav26.job"
HEART = "heartbeat.dav26"
STOP = threading.Event()
SERVICES = ("calendar", "contacts")
OAUTH_REDIRECT = "http://127.0.0.1:53699/"
SETTINGS = {
    "account",
    "pair",
    "remove",
    "schedule",
    "discover",
    "create",
    "count",
    "preview",
    "apply",
    "cancel",
    "oauth",
    "exchange",
}
MANUAL = {"discover", "create", "count", "preview", "apply", "exchange"}


def enabled():
    return os.getenv("BA_DAV26") == "1"


def _id():
    return secrets.token_hex(10)


def _cfg(ops, con):
    return ops.get(CFG, {"accounts": {}, "pairs": {}, "history": [], "last": None}, con)


def _text(value, length=120):
    require(
        isinstance(value, str)
        and 0 < len(value) <= length
        and value.strip() == value
        and not re.search(r"[\x00-\x1f\x7f]", value)
    )
    return value


def _entry(cfg, key, ident):
    require(isinstance(ident, str) and ident in cfg[key], "Eintrag nicht mehr verfügbar.")
    return cfg[key][ident]


def _result(ops, cfg, job, con):
    accounts = []
    for a in cfg["accounts"].values():
        found = {svc: {key: row["label"] for key, row in index.items()} for svc, index in a["found"].items()}
        accounts.append(
            {
                "id": a["id"],
                "name": a["name"],
                "kind": a["kind"],
                "found": found,
                "services": [
                    s
                    for s in SERVICES
                    if a["kind"] != "caldav" or a["cal_url" if s == "calendar" else "card_url"]
                ],
                "connected": a["kind"] != "google" or bool(a.get("refresh_token")),
            }
        )
    beat = ops.get(HEART, {}, con)
    last = cfg["last"]
    if last and last.get("expires", 0) < ops.clock():
        last = {k: v for k, v in last.items() if k not in ("examples", "token")}
    return {
        "available": enabled(),
        "running": enabled() and 0 <= ops.clock() - beat.get("at", 0) < 65,
        "accounts": sorted(accounts, key=lambda x: x["name"].casefold()),
        "pairs": sorted(cfg["pairs"].values(), key=lambda x: x["name"].casefold()),
        "last": last,
        "history": cfg["history"][:20],
        "job": {k: job[k] for k in ("action", "state", "created", "id") if k in job} or None,
    }


def _account(cfg, p):
    require(len(cfg["accounts"]) < 24, "Höchstens 24 Konten.")
    acc = {"id": _id(), "kind": p["kind"], "name": _text(p["name"]), "found": {}}
    require(
        acc["kind"] in ("caldav", "icloud", "google")
        and not any(a["name"] == acc["name"] for a in cfg["accounts"].values()),
        "Kontoart oder doppelten Namen prüfen.",
    )
    if acc["kind"] == "google":
        require(set(p) <= {"kind", "name", "client_id", "client_secret", "refresh_token"})
        for key in ("client_id", "client_secret", "refresh_token"):
            acc[key] = _text(p[key], 4096) if key != "refresh_token" or p.get(key) else ""
    else:
        require(set(p) <= {"name", "kind", "username", "password", "cal_url", "card_url"})
        acc["username"] = _text(p["username"], 256)
        require(":" not in acc["username"])
        acc["password"] = _text(p["password"], 4096)
        if acc["kind"] == "caldav":
            for key in ("cal_url", "card_url"):
                acc[key] = validate_url(p[key], "caldav") if p.get(key) else ""
            require(acc["cal_url"] or acc["card_url"], "Mindestens eine DAV-Adresse angeben.")
        else:
            validate_url("https://caldav.icloud.com/", "icloud")
            validate_url("https://contacts.icloud.com/", "icloud")
    cfg["accounts"][acc["id"]] = acc


def _pair(cfg, p):
    require(set(p) <= {"name", "id", "a", "b", "ca", "cb", "service", "direction", "conflict"})
    key = p.get("id")
    old = _entry(cfg, "pairs", key) if key else {}
    require(old or len(cfg["pairs"]) < 40)
    a, b, svc = p["a"], p["b"], p["service"]
    require(a != b and svc in SERVICES)
    urls = []
    labels = []
    for side in ("a", "b"):
        account = _entry(cfg, "accounts", p[side])
        row = account["found"][svc][p["c" + side]]
        urls.append(row["url"])
        labels.append(row["label"])
    require(urls[0] != urls[1], "Zwei unterschiedliche Sammlungen wählen.")
    require(p["direction"] in ("both", "a_to_b", "b_to_a") and p["conflict"] in ("ask", "a wins", "b wins"))
    require(
        (p["direction"], p["conflict"]) not in (("a_to_b", "b wins"), ("b_to_a", "a wins")),
        "Konfliktregel widerspricht der Richtung.",
    )
    for candidate in cfg["pairs"].values():
        if candidate["id"] == key:
            require(
                (candidate["a"], candidate["b"], candidate["service"], *candidate["collections"][0][1:3])
                == (a, b, svc, p["ca"], p["cb"]),
                "Für ein anderes Ziel ein neues Paar anlegen.",
            )
        elif candidate["service"] == svc:
            require(
                not set(candidate["collections"][0][1:3]) & {p["ca"], p["cb"]},
                "Eine Sammlung ist bereits einem anderen Paar zugeordnet.",
            )
    ident = key or _id()
    cfg["pairs"][ident] = {
        "id": ident,
        "name": _text(p["name"]),
        "a": a,
        "b": b,
        "service": svc,
        "labels": labels,
        "collections": [["main", p["ca"], p["cb"], p["direction"], p["conflict"]]],
        "schedule": "off",
        "interval": old.get("interval", 300),
        "next": 0,
        "reviewed": False,
    }


def _base(pair):
    return "dav26.base." + vpair_name(pair["id"], "main")


def _oauth(cfg, acc, now):
    require(acc["kind"] == "google")
    state = _id()
    verifier = secrets.token_urlsafe(56)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    cfg["oauth"] = {"id": acc["id"], "state": state, "verifier": verifier, "expires": now + 600}
    return (
        GOOGLE_AUTH_URL
        + "?"
        + urlencode(
            {
                "client_id": acc["client_id"],
                "redirect_uri": OAUTH_REDIRECT,
                "response_type": "code",
                "scope": GOOGLE_SCOPES,
                "access_type": "offline",
                "prompt": "consent",
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        )
    )


def _queue(cfg, action, p, now):
    job = {"id": _id(), "action": action, "created": now, "state": "queued", "ref": p["id"]}
    if action in ("discover", "create", "exchange"):
        account = _entry(cfg, "accounts", p["id"])
        if action == "exchange":
            require(
                set(p) == {"id", "redirect"}
                and account["kind"] == "google"
                and not account.get("refresh_token")
            )
            pending = cfg.pop("oauth", {})
            redirect = _text(p["redirect"], 8192)
            require(
                redirect.startswith(OAUTH_REDIRECT + "?")
                and not urlsplit(redirect).fragment
                and pending.get("id") == p["id"]
                and pending["expires"] >= now
            )
            code, state = _parse_oauth_response(redirect)
            require(
                code and state and secrets.compare_digest(pending["state"], state),
                "Google-Antwort abgelaufen oder unpassend.",
            )
            job.update(code=code, verifier=pending["verifier"])
        else:
            require(p["service"] in SERVICES)
            job["service"] = p["service"]
            if action == "create":
                require(set(p) == {"id", "service", "name", "confirm"} and p["confirm"] is True)
                name = _text(p["name"], 80)
                require(not re.search(r"[/%\\?#]", name) and name not in (".", ".."))
                job["name"] = name
            else:
                require(set(p) == {"id", "service"})
    else:
        pair = _entry(cfg, "pairs", p["id"])
        if action == "apply":
            require(set(p) == {"id", "token", "confirm"} and p["confirm"] is True)
            last = cfg["last"] or {}
            require(
                last.get("pair") == pair["id"]
                and last.get("token")
                and now < last["expires"]
                and secrets.compare_digest(p["token"], last["token"]),
                "Vorschau fehlt oder ist abgelaufen.",
            )
            job["proof"] = cfg.pop("proof")
            job["expires"] = last["expires"]
        else:
            require(set(p) == {"id"})
    cfg.pop("proof", None)
    cfg["last"] = None
    return job


def _handle(action, payload, ops):
    require(
        isinstance(payload, dict)
        and (action == "status" and not payload or enabled() and action in SETTINGS),
        "DAV-Modul im Stack freischalten oder Aktion prüfen.",
    )
    now = int(ops.clock())
    with ops.transaction(action != "status") as con:
        cfg = _cfg(ops, con)
        job = ops.get(JOB, {}, con)
        if action == "status":
            return _result(ops, cfg, job, con)
        p = payload
        extra = {}
        require(not job or action == "cancel", "Ein Auftrag läuft bereits.")
        if action != "apply":
            cfg.pop("proof", None)
            if cfg["last"]:
                cfg["last"].pop("token", None)
        if action == "account":
            _account(cfg, p)
        elif action == "pair":
            _pair(cfg, p)
        elif action == "oauth":
            require(set(p) == {"id"})
            account = _entry(cfg, "accounts", p["id"])
            require(not account.get("refresh_token"))
            extra["authorize"] = _oauth(cfg, account, now)
            extra["authorizeFor"] = account["id"]
        elif action == "schedule":
            pair = _entry(cfg, "pairs", p["id"])
            require(set(p) == {"id", "schedule", "interval", "confirm"} and p["confirm"] is True)
            mode = p["schedule"]
            require(
                mode in ("off", "check", "append", "sync")
                and type(p["interval"]) is int
                and 300 <= p["interval"] <= 604800
            )
            require(mode in ("check", "off") or pair["reviewed"], "Ersten Abgleich manuell freigeben.")
            pair.update(
                schedule=mode, interval=p["interval"], next=now + p["interval"] if mode != "off" else 0
            )
        elif action == "remove":
            require(
                set(p) == {"type", "id", "confirm"}
                and p["confirm"] is True
                and p["type"] in ("accounts", "pairs")
            )
            entity = _entry(cfg, p["type"], p["id"])
            if p["type"] == "accounts":
                require(
                    not any(entity["id"] in (x["a"], x["b"]) for x in cfg["pairs"].values()),
                    "Zuerst die lokalen Paare entfernen.",
                )
                cfg.pop("oauth", None)
            else:
                ops.put(_base(entity), {}, con)
            for suffix in ("", ".drift", ".count"):
                ops.retire(con, "dav26." + entity["id"] + suffix, "DAV-Verbindung entfernt.")
            del cfg[p["type"]][p["id"]]
            cfg["last"] = None
        elif action == "cancel":
            require(set(p) == {"id"} and job and job["id"] == p["id"])
            job = {} if job["state"] == "queued" else dict(job, cancelled=True)
        elif action in MANUAL:
            job = _queue(cfg, action, p, now)
        else:
            raise Refused("Unbekannte Aktion.")
        ops.put(JOB, job, con)
        ops.put(CFG, cfg, con)
        ops.log(con, "dav26", _id(), action, "done")
        return {**_result(ops, cfg, job, con), **extra}


def handle(action, payload, ops):
    try:
        return _handle(action, payload, ops)
    except Refused as exc:
        raise ValueError(str(exc)) from None
    except (ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError, OSError):
        raise ValueError("DAV-Eingaben und Verbindungsprofil prüfen.") from None


def _claim(ops):
    with ops.transaction() as con:
        cfg = _cfg(ops, con)
        job = ops.get(JOB, {}, con)
        if not job:
            now = int(ops.clock())
            eligible = [p for p in cfg["pairs"].values() if p["schedule"] != "off" and p["next"] <= now]
            if not eligible or (cfg["last"] or {}).get("token") and cfg["last"]["expires"] > now:
                return None
            pair = min(eligible, key=lambda p: p["next"])
            job = {"id": _id(), "action": "scheduled", "ref": pair["id"], "state": "queued", "created": now}
        if job["state"] != "queued":
            return None
        job.update(state="running", started=int(ops.clock()))
        ops.put(JOB, job, con)
        return cfg, job


def _finish(ops, job, result, *, base=None, error=None):
    now = int(ops.clock())
    with ops.transaction() as con:
        current = ops.get(JOB, {}, con)
        if current.get("id") != job["id"]:
            return
        cfg = _cfg(ops, con)
        op = job["action"]
        pair = cfg["pairs"].get(job["ref"])
        account = cfg["accounts"].get(job["ref"])
        event = {"at": now, "action": op, "ok": not error, "name": (pair or account)["name"]}
        if error:
            event["message"] = error
            if pair and op in ("scheduled", "apply"):
                pair.update(schedule="off", reviewed=False, next=0)
        elif op in ("discover", "create"):
            account["found"][job["service"]] = result
            event["discovered"] = len(result)
            for candidate in cfg["pairs"].values():
                if candidate["service"] != job["service"]:
                    continue
                for pos, side in enumerate(("a", "b"), 1):
                    if candidate[side] == account["id"] and candidate["collections"][0][pos] not in result:
                        candidate.update(schedule="off", reviewed=False, next=0)
        elif op == "exchange":
            account["refresh_token"] = result
        else:
            proof, summary = result
            event.update(summary)
            event.update(pair=pair["id"], expires=now + 300)
            if op == "preview":
                cfg["proof"] = proof
                event["token"] = secrets.token_hex(24)
            if base is not None:
                ops.put(_base(pair), base, con)
                if op == "apply":
                    pair["reviewed"] = summary["planned"] == summary["applied"]
            if pair["schedule"] != "off":
                pair["next"] = now + pair["interval"]
        cfg["last"] = event
        cfg["history"] = [
            {k: v for k, v in event.items() if k not in ("examples", "token", "expires")},
            *cfg["history"][:39],
        ]
        ops.put(CFG, cfg, con)
        ops.put(JOB, {}, con)
        ops.log(con, "dav26", job["id"], op, "error" if error else "done")
        channel = "dav26." + job["ref"]
        ops.notice_in(con,
            channel,
            "Kalender und Kontakte · " + ("Auftrag prüfen" if error else "Auftrag erfolgreich"),
            "critical" if error else "recovered",
        )
        # Equal totals say nothing about conflicting contents. Keep the two
        # observations independent until a full comparison supersedes the count.
        if "counts" in event:
            count_only = event.get("count_only") is True
            if count_only:
                ops.notice_in(con, channel + ".count",
                    "Kalender und Kontakte · Anzahl prüfen" if event["counts"].get("drift")
                    else "Kalender und Kontakte · Anzahl stimmt überein",
                    "critical" if event["counts"].get("drift") else "recovered")
                return
            ops.retire(con, channel + ".count", "Durch vollständigen Vergleich abgelöst.")
            attention = any(
                event["counts"].get(k, 0) for k in ("missing", "conflict", "etag", "invitation", "manual", "drift")
            )
            ops.notice_in(con,
                channel + ".drift",
                "Kalender und Kontakte · "
                + ("Offene Unterschiede prüfen" if attention else "Keine offenen Konflikte"),
                "critical" if attention else "recovered",
            )


def _beat(ops):
    ops.put(HEART, {"at": ops.clock(), "pid": os.getpid()})


def healthy(ops, pid):
    beat = ops.get(HEART, {})
    return bool(pid and beat.get("pid") == pid and 0 <= ops.clock() - beat["at"] < 90)


async def _execute(ops, cfg, job):
    from dav26_engine import sync, transport

    def check():
        require(
            not STOP.is_set() and not ops.get(JOB, {}).get("cancelled"),
            "Auftrag abgebrochen. Bereits bestätigte Änderungen können bestehen bleiben.",
        )
        require(
            ops.clock() < job.get("expires", job["created"] + 1200),
            "Auftrag abgelaufen. Stand erneut prüfen.",
        )

    check()
    op = job["action"]
    async with transport.session() as http:
        if op in ("discover", "create", "exchange"):
            account = cfg["accounts"][job["ref"]]
            if op == "exchange":
                token = await transport.google_token(
                    http,
                    account,
                    {
                        "code": job["code"],
                        "code_verifier": job["verifier"],
                        "grant_type": "authorization_code",
                        "redirect_uri": OAUTH_REDIRECT,
                    },
                )
                return _text(token["refresh_token"], 4096), None
            side = await transport.Side.connect(http, account, job["service"], write=op == "create")
            if op == "create":
                check()
                await side.create(job["name"])
            return await side.discover(), None
        pair = cfg["pairs"][job["ref"]]
        base = ops.get(_base(pair), {})
        proof, new, summary = await sync.run(http, cfg, pair, base, job, check)
        return (proof, summary), new


async def _process(ops, claim):
    cfg, job = claim
    try:
        result, base = await asyncio.wait_for(_execute(ops, cfg, job), timeout=600)
    except Refused as exc:
        _finish(ops, job, None, error=str(exc))
    except Exception:  # noqa: BLE001 -- never propagate remote error text, personal data or tokens
        _finish(
            ops,
            job,
            None,
            error="Abgleich unterbrochen. Zugriff und beide Bestände vor erneutem Start prüfen.",
        )
    else:
        _finish(ops, job, result, base=base)


def _recover(ops):
    with ops.transaction() as con:
        cfg = ops.get(CFG, {}, con)
        if "pairs" in cfg:
            known = set(cfg["pairs"]) | set(cfg.get("accounts", {}))
            keys = con.execute("SELECT k FROM incidents WHERE active=1 AND k LIKE ?", ("dav26.%",)).fetchall()
            for (key,) in keys:
                uid = key[6:].removesuffix(".drift").removesuffix(".count")
                if len(uid)==20 and uid not in known:
                    ops.retire(con, key, "DAV-Verbindung entfernt.")
    previous = ops.get(JOB, {})
    if previous:
        _finish(
            ops, previous, None, error="Neustart erkannt. Auftrag nicht wiederholt. Beide Bestände prüfen."
        )


async def worker(ops):
    _recover(ops)
    _beat(ops)
    heartbeat = time.monotonic() + 15
    while not STOP.is_set():
        claim = _claim(ops)
        if claim:
            task = asyncio.create_task(_process(ops, claim))
            while not task.done():
                await asyncio.wait({task}, timeout=10)
                _beat(ops)
            await task
        else:
            await asyncio.sleep(2)
        if time.monotonic() >= heartbeat:
            _beat(ops)
            heartbeat = time.monotonic() + 15


if __name__ == "__main__" and enabled():
    os.umask(0o077)
    signal.signal(signal.SIGTERM, lambda *_: STOP.set())
    signal.signal(signal.SIGINT, lambda *_: STOP.set())
    # vdirsyncer diagnostics can contain provider URLs and raw object identifiers.
    logging.disable(logging.CRITICAL)
    ops = Operations()
    with (ops.root / "dav26.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        asyncio.run(worker(ops))
