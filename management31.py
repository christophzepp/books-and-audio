"""Named API credentials. Extension of arr-mcp tokenResources/create/revoke semantics.
Only a reauthenticated GUI session can enable API provisioning or issue a manager.
"""
import hashlib
import hmac
import re
import secrets
import time
from operations22 import digest

KEY = "management31"
EMPTY = dict(revision=0, api=False, keys=[])
ROLES = ("read", "manage", "stats")


def public(state):
    return dict(api=state["api"], revision=state["revision"], keys=[
        dict(name=k["name"], role=k["role"], fingerprint=k["hash"][:8],
             expires=k["expires"], expired=k["expires"] <= time.time()) for k in state["keys"]])


def identify(ops, hashed):
    for k in ops.get(KEY, EMPTY)["keys"]:
        if hmac.compare_digest(hashed, k["hash"]) and k["expires"] > time.time():
            return k["role"]


def modify(ops, payload, etag=None, remote=False):
    from admin_web import WebError
    with ops.transaction() as con:
        state = ops.get(KEY, EMPTY, con)
        expected = '"' + digest(["key", state["revision"]]) + '"'
        if remote and not state["api"]:
            raise WebError(403, "Verwaltung der Schlüssel per API ist deaktiviert.")
        op = payload.get("change")
        if op == "list":
            return public(state), expected
        if remote and etag != expected or not remote and payload.get("revision") != state["revision"]:
            raise WebError(412, "Aktuellen Versionsbeleg verwenden.")
        if not remote and payload.get("confirm") is not True:
            raise ValueError
        response = {}
        if op == "switch" and not remote and type(payload.get("enabled")) is bool:
            state["api"] = payload["enabled"]
        else:
            name = payload["name"]
            if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", name):
                raise ValueError
            row = next((r for r in state["keys"] if name.casefold() == r["name"].casefold()), None)
            if remote and (row or payload).get("role") == "manage":
                raise WebError(403, "Verwaltungsschlüssel nur im Benutzerkonto ändern.")
            if op == "remove" and row:
                state["keys"].remove(row)
            elif op == "add" and not row and len(state["keys"]) < 48:
                days, role = payload.get("days"), payload.get("role")
                if type(days) is not int or not 1 <= days <= 365 or role not in ROLES:
                    raise ValueError
                token = secrets.token_urlsafe(36)
                entry = dict(name=name, role=role, expires=int(time.time())+86400*days,
                             hash=hashlib.sha256(token.encode()).hexdigest())
                state["keys"].append(entry)
                response = dict(key=token, name=name, role=role, expires=entry["expires"])
            else:
                raise ValueError
        state["revision"] += 1
        ops.put(KEY, state, con)
        ops.log(con, "management31", "api" if remote else "account", op, "done")
        return response, '"' + digest(["key", state["revision"]]) + '"'
