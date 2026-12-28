"""Scoped OAuth clients and transport constraints shared by Books & Audio."""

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
    import mcp_actions24
    actions = payload.get("actions", [])
    if actions:
        for field in ("write_scope","delete_scope"):
            value = payload.get(field)
            if not isinstance(value,str) or not re.fullmatch(r"[!-~]{1,128}",value):
                raise AIError("field")
            policy[field] = value
        if len({policy["scope"], policy["write_scope"], policy["delete_scope"]}) != 3:
            raise AIError("field")
        policy.update(mcp_actions24.privileges(payload))
    return dict(name=name, allowed=sorted(set(allowed)), **policy)


def probe(ctx, payload):
    """Run the original capped JWKS check, without saving a provider."""
    import arr23
    url = payload["jwks_uri"]
    validate_root(url, False)
    issuer = payload["issuer"]
    validate_root(issuer, False)
    host = urlsplit(url).hostname
    if (urlsplit(url).netloc != urlsplit(issuer).netloc or host == "localhost" or host.endswith(".localhost")):
        raise AIError("url")
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        if addr.is_loopback or addr.is_unspecified or addr.is_link_local:
            raise AIError("url")
    try:
        runner = Path(ctx.get("arr_test_engine", arr23.HOME)) / "booksOAuth.mjs"
        answer = subprocess.run(
            [shutil.which("node") or "node", "--max-old-space-size=96", str(runner)],
            input=json.dumps(dict(test=True, policy={"jwks_uri":url})).encode(),
            capture_output=True, timeout=9, check=True,
            env={"NODE_ENV": "production", "LOG_LEVEL": "silent"})
        data=json.loads(answer.stdout)
        if "outcome" not in data:
            raise ValueError
        return data
    except (OSError,ValueError,subprocess.SubprocessError):
        raise AIError("field") from None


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
    if auth.get("insufficient") and cfg == fresh:
        raise PermissionError
    if auth.get("ok") and cfg == fresh:
        import mcp31
        return mcp31.oauth_account(cfg, auth)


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


def metadata(cfg, headers, peer):
    """arr-mcp resourceMetadata.ts, restricted to operator-pinned TLS origins."""
    net, provider = cfg.get("transport", {}), cfg.get("oauth")
    if (not cfg.get("external") or not provider or not net.get("hosts") or
            not allowed(headers, peer, net)):
        return None
    hosts = headers.get_all("X-Forwarded-Host", []) or headers.get_all("Host", [])
    if len(hosts) != 1 or hosts[0].lower() not in net["hosts"]:
        return None
    scopes = [provider["scope"]]
    if provider.get("actions"):
        scopes.append(provider["write_scope"])
        if provider.get("deletion"):
            scopes.append(provider["delete_scope"])
    return dict(resource="https://" + hosts[0].lower() + "/mcp", resource_name="Books & Audio",
                authorization_servers=[provider["issuer"]], scopes_supported=scopes,
                bearer_methods_supported=["header"])
