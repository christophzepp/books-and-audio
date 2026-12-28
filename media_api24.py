"""Books & Audio adaptation of arr-mcp/src/api/{reads,writes,resources}.ts.
The HTTP process does not load credentials for connected services. Work is queued to the
same workers as GUI actions. Administration and read-only statistics use separate grants.
"""

import hashlib
import hmac
import os
import re
import secrets
import time
from urllib.parse import parse_qsl
from operations22 import digest

ACCESS = "media.api24"
ROLES = ("stats", "read", "manage")


def access(ops, role, change):
    if role not in ROLES or change not in ("rotate", "remove"):
        raise ValueError("Schlüsseltyp prüfen.")
    with ops.transaction() as con:
        cfg = ops.get(ACCESS, {}, con)
        if change == "remove":
            cfg.pop(role, None)
            token = None
        else:
            token = secrets.token_urlsafe(32)
            cfg[role] = hashlib.sha256(token.encode()).hexdigest()
        ops.put(ACCESS, cfg, con)
    return dict(key=token, active=list(cfg))


def authorize(handler, ops):
    from admin_web import WebError

    headers = handler.headers.get_all("X-Api-Key", [])
    if (
        len(headers) != 1
        or not re.fullmatch("[A-Za-z0-9._~-]{32,120}", headers[0])
        or "Origin" in handler.headers
        or "Cookie" in handler.headers
        or "Transfer-Encoding" in handler.headers
    ):
        raise WebError(401, "API-Schlüssel erforderlich.")
    hashed = hashlib.sha256(headers[0].encode()).hexdigest()
    import management31
    named = management31.identify(ops,hashed)
    if named:
        return named
    for role, stored in ops.get(ACCESS, {}).items():
        if role in ROLES and hmac.compare_digest(hashed, stored):
            return role
    for role, variable in [
        ("stats", "BA_STATS_API_KEY"),
        ("read", "BA_MEDIA_READ_API_KEY"),
        ("manage", "BA_MANAGEMENT_API_KEY"),
    ]:
        env = os.getenv(variable, "")
        if env and hmac.compare_digest(env.encode(), headers[0].encode()):
            return role
    raise WebError(401, "API-Zugang abgelehnt.")


def handle(handler, parsed):
    from admin_web import WebError

    ops = getattr(handler.server, "operations", None)
    if not ops:
        raise WebError(404, "Modulbetrieb deaktiviert.")
    role = authorize(handler, ops)
    method = "GET" if handler.command=="HEAD" else handler.command
    path = parsed.path
    stats = path in ("/api/v2/stats", "/api/v2/stats/timeline")
    if not stats and role == "stats" or method != "GET" and role != "manage":
        raise WebError(403, "Diese Freigabe reicht nicht aus.")
    try:
        pairs = parse_qsl(parsed.query, strict_parsing=True, max_num_fields=6)
        args = dict(pairs)
        if len(pairs) != len(args):
            raise ValueError
        if stats and method == "GET":
            import care24_stats

            if set(args) - {"hours", "includeDryRun", "metric", "bucket"}:
                raise ValueError
            return handler.respond(200, care24_stats.summarize(ops, args, path.endswith("/timeline")))
        if args and path != "/api/v1/log":
            raise ValueError
        if not path.startswith("/api/v1/") or method not in ("GET", "POST", "PUT", "DELETE"):
            raise WebError(404, "Unbekannte Route.")
        data = handler.body() if method in ("PUT", "POST") else {}
        if path == "/api/v1/key" or path.startswith("/api/v1/key/"):
            import management31
            if role != "manage":
                raise WebError(403, "Verwaltungsrecht erforderlich.")
            if path == "/api/v1/key" and method == "GET":
                payload = {"change":"list"}
            elif path == "/api/v1/key" and method == "POST" and set(data)=={"name","days","role"}:
                payload = dict(data,change="add")
            elif path.startswith("/api/v1/key/") and method == "DELETE":
                payload = dict(change="remove",name=path[12:])
            else:
                raise ValueError
            result,tag=management31.modify(ops,payload,handler.headers.get("If-Match"),True)
            return handler.respond(201 if method=="POST" else 200,result,etag=tag)
        code, result, etag = dispatch(ops, method, path[7:], args, data, handler.headers.get("If-Match"))
        return handler.respond(code, result, etag=etag)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        raise WebError(400, "Parameter oder Profil prüfen.") from None


def resource(profile):
    import arr23

    fields = arr23.SURFACE["services"][profile["kind"]]["fields"]
    key = "apiKey" if "api_key" in fields else "password"
    result = dict(
        type=profile["kind"],
        id=profile["id"],
        name=profile.get("name"),
        url=profile["url"],
        safeWrite=profile["permissions"]["safe_write"],
        destructive=profile["permissions"]["destructive"],
        timeoutMs=profile["timeout_ms"],
    )
    result[key + "Set"] = profile["credential"]
    if profile.get("source24"):
        result[key + "From"] = "file" if profile["source24"].startswith("file:") else "environment"
    for k, out in [
        ("username", "username"),
        ("default_user", "defaultUser"),
        ("allow_other_users", "allowOtherUsers"),
        ("allow_metadata_repair", "allowMetadataRepair"),
    ]:
        if k in profile:
            result[out] = profile[k]
    return result


def update_profile(p, old=None):
    old = old or {}
    fields = {
        "timeoutMs": "timeout_ms",
        "allowOtherUsers": "allow_other_users",
        "defaultUser": "default_user",
        "allowMetadataRepair": "allow_metadata_repair",
        "username": "username",
        "url": "url",
    }
    if (
        set(p)
        - set(fields)
        - {
            "apiKey",
            "password",
            "type",
            "name",
            "id",
            "safeWrite",
            "destructive",
            "apiKeySet",
            "apiKeyFrom",
            "passwordSet",
            "passwordFrom",
        }
    ):
        raise ValueError
    if old and any(k in p and old.get(k) != p[k] for k in ("type", "name", "id")):
        raise ValueError
    merged = {**old, **p}
    params = {out: merged[key] for key, out in fields.items() if key in merged and merged[key] is not None}
    for key in ("safeWrite", "destructive", "allowOtherUsers", "allowMetadataRepair"):
        if key in merged and type(merged[key]) is not bool:
            raise ValueError
    # Rights and source references may only be granted in the GUI.
    if any(merged.get(k) and not old.get(k) for k in ("safeWrite", "destructive")):
        raise ValueError
    return dict(
        kind=merged["type"],
        name=merged.get("name") or "",
        credential=p.get("apiKey", p.get("password", "")),
        level="destructive" if merged.get("destructive") else "write" if merged.get("safeWrite") else "read",
        grant=True,
        **params,
    )


def dispatch(ops, method, path, q, p, expected=None):
    from admin_web import WebError

    def call(action, **data):
        job = ops.submit("ai22", action, data)
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            value = ops.poll(job)
            status = value["state"]
            if status == "done":
                return value["result"]
            if status not in ("queued", "running"):
                raise WebError(409, "Auftrag abgelehnt oder Ausgang offen. Im Programm prüfen.")
            time.sleep(0.15)
        raise WebError(504, "Auftrag noch offen. Ergebnis vor Wiederholung prüfen.")

    if path == "system/status" and method == "GET":
        from pathlib import Path

        return (
            200,
            dict(
                appName="Books & Audio",
                version=Path(__file__).with_name("VERSION").read_text().strip(),
                mcpUrl=None,
            ),
            None,
        )
    if path == "log" and method == "GET":
        import arr_journal24

        return 200, arr_journal24.recent(ops, q), None
    if path.startswith("token") or path == "settings/mcp":
        cfg = call("mcp.summary")
        version = cfg["revision"]
        etag = '"' + digest(["mcp", version]) + '"'
        if method == "GET" and path == "token":
            return 200, cfg["accounts"], etag
        if path == "settings/mcp" and method == "GET":
            return 200, cfg["transport"], etag
        if expected != etag:
            raise WebError(412, "Aktuelle Revision als If-Match senden.")
        if path=="settings/mcp" and method=="PUT":
            net=cfg["transport"]
            if (not set(p)<=set(net) or any(k in p and net[k]!=p[k] for k in ("allowedHosts","trustedProxies"))
                    or type(p.get("allowTokenInUrl"))!=bool):
                raise ValueError
            call("mcp.urlAccess",revision=version,url_token=p["allowTokenInUrl"],confirmed=True)
            return dispatch(ops,"GET",path,{}, {})
        if method == "DELETE" and re.fullmatch(r"token/[\w.-]{1,64}", path):
            matches=[a["name"] for a in cfg["accounts"] if a["name"].casefold()==path[6:].casefold()]
            if len(matches)!=1:raise WebError(404,"Kein eindeutiger Zugang.")
            call("mcp.remove", revision=version, name=matches[0])
            return 200, {}, None
        if method == "POST" and path == "token" and p.get("tier") in ("read","write","destructive"):
            import mcp_actions24
            if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}",p["name"]) or any(a["name"].casefold()==p["name"].casefold() for a in cfg["accounts"]):
                raise ValueError
            allowed = p.get("allowed",cfg["readable"])
            if not isinstance(allowed, list) or not set(allowed) <= set(cfg["readable"]):
                raise ValueError
            days = {"30": 30, "90": 90, "never": 0}[p["expiry"]]
            grants={}
            if p["tier"]!="read":
                actions=p.get("actions",[])
                if not days or not actions or p.get("allow_once") is not True: raise ValueError
                grants=dict(actions=actions,allow_once=True,deletion=p["tier"]=="destructive",
                            confirm_delete=p.get("confirm_delete",""))
                if (bool(set(actions)&mcp_actions24.DELETIONS)!=grants["deletion"] or
                    grants["deletion"] and grants["confirm_delete"]!="LÖSCHEN"): raise ValueError
            key=call("mcp.add",revision=version,name=p["name"],days=days,allowed=allowed,**grants)["token"]
            return 201,dict(token=key,name=p["name"],tier=p["tier"],expired=False,
                fingerprint=hashlib.sha256(key.encode()).hexdigest()[:8],plaintextOnDisk=False,
                expires=time.strftime("%Y-%m-%d",time.gmtime(time.time()+days*86400)) if days else None),'"'+digest(["mcp",version+1])+'"'
        raise WebError(403, "MCP-Schreibrechte und Netzwerkregeln über die Oberfläche ändern.")
    cfg = call("arr.state")
    rev = cfg["revision"]

    def tag(v):
        return '"' + digest(["arr", v]) + '"'

    apps = {x["id"]: resource(x) for x in cfg["profiles"]}
    if method == "GET":
        if path == "health":
            return 200, call("arr.dashboard", revision=rev)["value"], None
        if path == "app":
            return 200, [apps[k] for k in sorted(apps)], tag(rev)
        if path.startswith("app/") and path[4:] in apps:
            return 200, apps[path[4:]], tag(rev)
        if path == "settings/media-servers":
            servers=[v["type"] for v in apps.values() if v["type"] in ("plex","emby","jellyfin")]
            return (
                200,
                dict(
                    primary=cfg["primary"] or (servers[0] if len(servers)==1 else None),
                    configured=servers,
                ),
                tag(rev),
            )
        if path == "settings/imdb":
            state = (
                call("arr.archive", revision=rev)["value"].get("ratings", {})
                if cfg["enabled"] and cfg["prefs"]["ratings"]
                else {}
            )
            return 200, dict({"titles":0,"ratings":0,"ingestedAt":None,**state}, enabled=cfg["prefs"]["ratings"]), tag(rev)
    if method == "POST" and path == "app/test":
        if "id" in p and p["id"] not in apps: raise WebError(404,"Unbekanntes Profil.")
        result=call("arr.connection", revision=rev, **update_profile(p, apps.get(p.get("id"))))["value"][0]
        return (200 if result.get("ok") else 400),result,None
    if expected != tag(rev):
        raise WebError(412, "Aktuelle Revision als If-Match senden.")

    def change(action, **data):
        return call("arr." + action, revision=rev, **data)

    if method == "PUT" and path == "settings/media-servers":
        updated = change("primary", primary=p["primary"])
    elif method == "PUT" and path == "settings/imdb" and type(p.get("enabled")) is bool:
        updated = change("prefs", **dict(cfg["prefs"], ratings=p["enabled"]))
    elif method == "POST" and path == "app":
        ident = p["type"] + ("/" + p["name"] if p.get("name") else "")
        if ident in apps:
            raise WebError(409, "Profil existiert.")
        request = dict(p)
        rename = request.pop("renameExistingTo",None)
        updated = change("save", **update_profile(request),renameExistingTo=rename)
    elif path.startswith("app/") and path[4:] in apps and method in ("PUT", "DELETE"):
        ident = path[4:]
        updated = (
            change("remove", id=ident)
            if method == "DELETE"
            else change("save", **update_profile(p, apps[ident]))
        )
    else:
        raise WebError(404, "Unbekannte Route.")
    if path.startswith("settings/"):
        return dispatch(ops,"GET",path,{}, {})
    if path.startswith("app") and method != "DELETE":
        result = next(resource(x) for x in updated["profiles"] if x["id"] == ident)
    else:
        result = {}
    return (201 if method == "POST" else 200), result, tag(updated["revision"])
