"""Local account settings. TOTP enrolment adapted from Cleanuparr.Api/Features/Auth/
TwoFactorSecretRotation.cs (GPL-3.0). Credentials and recovery state change atomically.
"""

import base64
import hashlib
import hmac
import re
import secrets
from cryptography.hazmat.primitives.hashes import SHA1
from cryptography.hazmat.primitives.twofactor.totp import TOTP
from cryptography.hazmat.primitives.twofactor import InvalidToken


def valid(record):
    factor = record.get("factor")
    return set(record) == {"version", "username", "salt", "hash"} or (
        set(record) == {"version", "username", "salt", "hash", "factor"}
        and isinstance(factor, dict)
        and re.fullmatch("[A-Z2-7]{32}", str(factor.get("secret", "")))
        and type(factor.get("step")) is int
        and isinstance(factor.get("backups"), list)
        and all(re.fullmatch("[a-f0-9]{64}", s) for s in factor["backups"])
    )


def persist(auth, record):
    from admin_web import atomic_private, json_bytes

    atomic_private(auth.credentials, json_bytes(record) + b"\n")
    auth.record = record


def verify(secret, code, now, previous=-1):
    if not isinstance(code, str) or not re.fullmatch("[0-9]{6}", code):
        return None
    otp = TOTP(base64.b32decode(secret), 6, SHA1(), 30)
    for step in (int(now // 30), int(now // 30) - 1, int(now // 30) + 1):
        if step <= previous:
            continue
        try:
            otp.verify(code.encode(), step * 30)
            return step
        except InvalidToken:
            pass


def check(auth, code):
    current = auth.record.get("factor")
    if not current:
        return True
    if not isinstance(code, str):
        return False
    factor = dict(current)
    step = verify(factor["secret"], code, auth.clock(), factor["step"])
    if step is not None:
        factor["step"] = step
    else:
        key = hashlib.sha256(code.encode()).hexdigest()
        if not any(hmac.compare_digest(x, key) for x in factor["backups"]):
            return False
        factor["backups"] = [x for x in factor["backups"] if x != key]
    persist(auth, dict(auth.record, factor=factor))
    return True


def manage(auth, session, client, p, ops=None, *, loopback_available=False):
    from admin_web import WebError

    with auth.lock:
        auth.prune()
        if not any(s is session for s in auth.sessions.values()):
            raise WebError(403, "Sitzung abgelaufen.")
        record = dict(auth.record)
        action = p.get("action")
        if action == "state":
            import identity25, management31
            identity = identity25.read(ops) if ops else {}
            return dict(
                keys31=management31.public(ops.get(management31.KEY, management31.EMPTY)) if ops else None,
                isolated32=loopback_available,
                active32=loopback_available and bool(identity.get("loopback32")) and
                         identity.get("loopback_owner") == identity25.loopback_owner(record),
                identity=identity25.describe(identity) if ops else None,
                username=record["username"],
                enabled="factor" in record,
                services=list(ops.get("media.api24", {})) if ops is not None else None,
                remaining=len(record.get("factor", {}).get("backups", [])),
            )
        auth.limit(client)
        password = p.get("password")
        if (
            not isinstance(password, str)
            or len(password) > 1024
            or not hmac.compare_digest(
                auth.password_hash(password, base64.b64decode(record["salt"])), record["hash"]
            )
        ):
            raise WebError(403, "Aktuelles Passwort prüfen.")
        if action == "enrol" and "factor" not in record:
            secret = base64.b32encode(secrets.token_bytes(20)).decode()
            session["enrol"] = (secret, auth.clock() + 300)
            auth.attempts.pop(client, None)
            return {"secret": secret}
        if not check(auth, p.get("code")):
            raise WebError(403, "Aktuellen zweiten Faktor oder Wiederherstellungscode eingeben.")
        record = dict(auth.record)
        response = {"ok": True}
        if action in ("reauth25","identity25") and ops is not None:
            import identity25
            auth.attempts.pop(client,None)
            if action=="reauth25": return response
            owner = identity25.loopback_owner(record) if loopback_available else ""
            result=identity25.configure(ops,p,client,local_owner=owner)
            auth.sessions.clear()
            return result
        if action == "keys31" and ops is not None:
            import management31
            try:
                result, _ = management31.modify(ops,p)
            except (TypeError,KeyError,ValueError):
                raise WebError(400,"Name, Rolle, Bestätigung und Gültigkeit prüfen.") from None
            auth.attempts.pop(client,None)
            return result
        if action == "access" and ops is not None and p.get("confirm") is True:
            import media_api24

            try:
                result = media_api24.access(ops, p.get("role"), p.get("change"))
            except ValueError:
                raise WebError(400, "Schlüsseltyp prüfen.") from None
            auth.attempts.pop(client, None)
            return result
        if action == "credentials":
            name = p.get("username", record["username"])
            new = p.get("new", "")
            if (
                not isinstance(name, str)
                or not 3 <= len(name.strip()) <= 80
                or any(ord(c) < 32 for c in name)
            ):
                raise WebError(400, "Benutzernamen prüfen.")
            record["username"] = name.strip().casefold()
            if new:
                if not isinstance(new, str) or not 12 <= len(new) <= 1024 or new != p.get("confirmation"):
                    raise WebError(
                        400,
                        "Das neue Passwort muss mindestens 12 Zeichen lang sein und mit der Bestätigung übereinstimmen.",
                    )
                salt = secrets.token_bytes(16)
                record.update(salt=base64.b64encode(salt).decode(), hash=auth.password_hash(new, salt))
        elif action == "confirm" and "factor" not in record or action == "rotate" and "factor" in record:
            if action == "confirm":
                key, until = session.get("enrol", (None, 0))
                step = verify(key, p.get("code"), auth.clock()) if key and until > auth.clock() else None
                if step is None:
                    raise WebError(403, "Zeitfenster oder Code prüfen.")
                record["factor"] = {"secret": key, "step": step}
            codes = [secrets.token_hex(10) for _ in range(10)]
            record["factor"] = dict(
                record["factor"], backups=[hashlib.sha256(c.encode()).hexdigest() for c in codes]
            )
            response["codes"] = codes
        elif action == "disable" and "factor" in record and p.get("confirm") is True:
            record.pop("factor")
        else:
            raise WebError(400, "Ungültige Kontoeinstellung.")
        persist(auth, record)
        auth.attempts.pop(client, None)
        session.pop("enrol", None)
        auth.sessions = {k: s for k, s in auth.sessions.items() if s is session}
        return response
