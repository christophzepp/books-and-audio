"""Read-only OAuth clients and transport constraints shared by Books & Audio."""

import json
import ipaddress
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlsplit
from ai22 import AIError, database, load
from ai22_providers import validate_root


def settings(payload, tools, accounts):
    if payload.get("enabled") is not True:
        return {}
    policy = {}
    for key in ("issuer", "jwks_uri", "audience", "subject", "client", "scope"):
        value = payload.get(key)
        if not isinstance(value, str) or not re.fullmatch(r"[!-~]{1,512}", value):
            raise AIError("field")
        if key in ("issuer", "jwks_uri"):
            validate_root(value, False)
        policy[key] = value
    if urlsplit(policy["issuer"]).netloc != urlsplit(policy["jwks_uri"]).netloc:
        raise AIError("url")
    name = payload.get("name")
    allowed = payload.get("allowed")
    if (
        not isinstance(name, str)
        or not re.fullmatch(r"[\w .-]{1,64}", name)
        or any(a["name"] == name for a in accounts)
        or not isinstance(allowed, list)
        or not allowed
        or not all(k in tools and callable(tools[k][1]) for k in allowed)
    ):
        raise AIError("tool")
    return dict(name=name, allowed=sorted(set(allowed)), **policy)


def verify(ctx, token):
    import arr23

    if not re.fullmatch(r"[\w-]{2,4000}\.[\w-]{2,8000}\.[\w-]{2,2000}", token, re.ASCII):
        return None
    with database(ctx) as conn:
        cfg = load(conn, "mcp", {})
    policy = cfg.get("oauth")
    if not cfg.get("external") or not policy:
        return None
    folder = Path(ctx.get("arr_test_engine", arr23.HOME))
    try:
        result = subprocess.run(
            [shutil.which("node") or "node", "--max-old-space-size=96", str(folder / "booksOAuth.mjs")],
            input=json.dumps(dict(token=token, policy=policy)).encode(),
            capture_output=True,
            timeout=10,
            check=True,
            env={"NODE_ENV": "production", "LOG_LEVEL": "silent"},
        )
        auth = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        raise ConnectionError from None
    if auth.get("offline"):
        raise ConnectionError
    with database(ctx) as conn:
        fresh = load(conn, "mcp", {})
    if auth.get("ok") and cfg == fresh:
        return dict(name=policy["name"], allowed=policy["allowed"], expires=auth["expires"], actions=[])


def transport(p):
    cfg = {}
    for key in ("hosts", "proxies"):
        raw = p.get(key, "")
        if not isinstance(raw, str) or len(raw) > 1024:
            raise AIError("field")
        values = [x.strip().lower() for x in raw.split(",") if x.strip()]
        for x in values:
            if key == "proxies":
                try:
                    if ipaddress.ip_network(x).prefixlen == 0:
                        raise ValueError
                except ValueError:
                    raise AIError("field") from None
            elif not re.fullmatch(r"(?:[a-z0-9._-]+|\[[0-9a-f:]+\])(?::\d{1,5})?", x):
                raise AIError("field")
        cfg[key] = values
    if p.get("url_token") is True:
        if not cfg["hosts"] or not cfg["proxies"] or p.get("confirmed") is not True:
            raise AIError("field")
        cfg["url_token"]=True
    return cfg


def url_access(headers,peer,cfg):
    # arr-mcp config/edits.ts. URL credentials must travel behind a pinned TLS proxy.
    return (cfg.get("url_token") is True and bool(cfg.get("hosts")) and
            headers.get_all("X-Forwarded-Proto",[])==["https"] and
            any(ipaddress.ip_address(peer) in ipaddress.ip_network(n) for n in cfg.get("proxies",[]))
            and allowed(headers,peer,cfg))


def allowed(headers, peer, cfg):
    hosts = cfg.get("hosts", [])
    net = cfg.get("proxies", [])
    forwarded = headers.get_all("X-Forwarded-Host", [])
    if not hosts and not net:
        return True
    trusted = any(ipaddress.ip_address(peer) in ipaddress.ip_network(n) for n in net)
    if forwarded and not trusted:
        return False
    actual = forwarded or headers.get_all("Host", [])
    return len(actual) == 1 and (not hosts or actual[0].lower() in hosts)
