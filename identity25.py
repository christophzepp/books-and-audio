"""Native login flows ported from Cleanuparr.Infrastructure/Features/Auth/
OidcAuthService.cs and PlexAuthService.cs, network policy from lidarr-cleaner/auth.py.
One local account, explicit account linking, no automatic provisioning.
"""

import base64
import hashlib
import hmac
import ipaddress
import json
import re
import secrets
import shutil
import subprocess
from urllib.parse import urlencode, urlsplit

import requests

KEY = "identity25"
DEFAULT = {
    "minutes": 480,
    "allow": [],
    "proxies": [],
    "local": [],
    "header": "",
    "banner": False,
    "only": False,
}
CALLBACK = "/auth/callback"


def read(ops):
    return {**DEFAULT, **(ops.get(KEY, {}) if ops else {})}


def networks(data):
    if not isinstance(data, str) or len(data) > 2048:
        raise ValueError
    return [str(ipaddress.ip_network(x)) for x in re.split(r"[\s,]+", data.strip()) if x]


def within(addr, nets):
    return any(ipaddress.ip_address(addr) in ipaddress.ip_network(net) for net in nets)


def peer(handler, cfg):
    from admin_web import WebError

    addr = str(ipaddress.ip_address(handler.client_address[0]))
    proxy = within(addr, cfg["proxies"])
    if proxy:
        values = handler.headers.get_all("X-Forwarded-For", [])
        if len(values) != 1 or len(values[0]) > 512:
            raise WebError(403, "Proxy-Kette fehlt oder ist ungültig.")
        for x in reversed(values[0].split(",")):
            if not within(addr, cfg["proxies"]):
                break
            try:
                addr = str(ipaddress.ip_address(x.strip()))
            except ValueError:
                raise WebError(403, "Proxy-Kette ungültig.") from None
    if cfg["allow"] and not within(addr, cfg["allow"]) and handler.path != "/health":
        raise WebError(403, "Dieser Netzbereich ist gesperrt.")
    return addr, proxy


def describe(cfg):
    info = {k: cfg[k] for k in DEFAULT}
    info["oidc"] = {k: v for k, v in cfg.get("oidc", {}).items() if k not in ("secret", "sub")}
    info.update(linked=bool(cfg.get("oidc")), plex=bool(cfg.get("plex")))
    return info


def offers(cfg, handler):
    methods = {}
    if cfg.get("oidc"):
        methods["oidc"] = cfg["oidc"]["label"]
    if not cfg["only"]:
        if cfg.get("plex"):
            methods["plex"] = "Plex"
        if handler.trusted25 and cfg["header"]:
            methods["proxy"] = "Proxy-Konto"
        if within(handler.addr25, cfg["local"]):
            methods["local"] = "Vertrauenswürdiges Netz"
    return methods


def configure(ops, p, client):
    from admin_web import WebError

    with ops.transaction() as con:
        cfg = {**DEFAULT, **ops.get(KEY, {}, con)}
        if p.get("remove") in ("oidc", "plex"):
            if p["remove"] == "oidc":
                cfg["only"] = False
            cfg.pop(p["remove"], None)
        else:
            try:
                minutes = p["minutes"]
                if type(minutes) != int or not 5 <= minutes <= 43200:
                    raise ValueError
                for field in ("allow", "local", "proxies"):
                    cfg[field] = networks(p.get(field, ""))
                if cfg["allow"] and not within(client, cfg["allow"]):
                    raise ValueError
                for net in cfg["local"] + cfg["proxies"]:
                    n = ipaddress.ip_network(net)
                    ranges = (
                        ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
                        if n.version == 4
                        else ("::1/128", "fc00::/7")
                    )
                    if not any(n.subnet_of(ipaddress.ip_network(r)) for r in ranges):
                        raise ValueError
                header = p.get("header", "")
                if header and (
                    not cfg["proxies"]
                    or header.lower()
                    not in ("x-auth-request-user", "remote-user", "x-forwarded-user", "x-authenticated-user")
                ):
                    raise ValueError
                if p.get("only") and not cfg.get("oidc"):
                    raise ValueError
                if (header or cfg["local"] or cfg["proxies"] or p.get("only")) and p.get(
                    "confirm"
                ) is not True:
                    raise ValueError
                cfg.update(
                    minutes=minutes, only=p.get("only") is True, banner=p.get("banner") is True, header=header
                )
            except (TypeError, AttributeError, KeyError, ValueError):
                raise WebError(
                    400, "Netze, Vertrauensstellung, Sitzungsdauer und eigene Erreichbarkeit prüfen."
                ) from None
        ops.put(KEY, cfg, con)
    return {"ok": True}


def https(url):
    u = urlsplit(url)
    if (
        u.scheme != "https"
        or not u.hostname
        or u.username is not None
        or u.password is not None
        or u.fragment
        or not url.isascii()
        or any(ord(x) <= 32 for x in url)
        or "\\" in url
        or len(url) > 1024
    ):
        raise ValueError
    return url


def remote(url, *, data=None, headers=None, auth=None):
    with requests.Session() as session:
        session.trust_env = False
        with session.request(
            "POST" if data is not None else "GET",
            https(url),
            headers={"Accept": "application/json", **(headers or {})},
            data=data,
            auth=auth,
            timeout=(4, 9),
            allow_redirects=False,
            stream=True,
        ) as resp:
            if not 200 <= resp.status_code < 300:
                raise ValueError
            body = bytearray()
            for chunk in resp.iter_content(16384):
                if len(body) + len(chunk) > 524288:
                    raise ValueError
                body.extend(chunk)
            obj = json.loads(body)
            if not isinstance(obj, dict):
                raise ValueError
            return obj


def field(data, key, limit=200):
    value = data.get(key)
    if not isinstance(value, str) or not 1 <= len(value) <= limit or not value.isprintable():
        raise ValueError
    return value


def b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def start_oidc(flow, config):
    issuer = https(config["issuer"])
    if urlsplit(issuer).query:
        raise ValueError
    doc = remote(issuer.rstrip("/") + "/.well-known/openid-configuration")
    if doc["issuer"] != issuer:
        raise ValueError
    endpoint = https(doc["authorization_endpoint"])
    flow.update(
        nonce=secrets.token_urlsafe(32),
        verifier=secrets.token_urlsafe(48),
        token=https(doc["token_endpoint"]),
        jwks=https(doc["jwks_uri"]),
        basic="client_secret_basic"
        in doc.get("token_endpoint_auth_methods_supported", ["client_secret_basic"]),
    )
    params = {
        "client_id": config["client"],
        "redirect_uri": flow["redirect"],
        "response_type": "code",
        "scope": config["scope"],
        "state": flow["state"],
        "nonce": flow["nonce"],
        "code_challenge_method": "S256",
        "code_challenge": b64(hashlib.sha256(flow["verifier"].encode()).digest()),
    }
    return endpoint + ("&" if "?" in endpoint else "?") + urlencode(params)


VERIFY = r"""
import {jwtVerify,createLocalJWKSet} from 'jose';
import {readFileSync} from 'node:fs';
const msg=JSON.parse(readFileSync(0,'utf-8'));
const {payload:p}=await jwtVerify(msg.token,createLocalJWKSet(msg.jwks),
  {issuer:msg.issuer,audience:msg.client,algorithms:['RS256','ES256','PS256','EdDSA'],clockTolerance:15,
  requiredClaims:['exp','iat','sub','nonce'],maxTokenAge:'10m'});
if(typeof p.sub!=='string'||!p.sub||p.nonce!==msg.nonce||
    ((p.azp!==undefined||(Array.isArray(p.aud)&&p.aud.length>1))&&p.azp!==msg.client))process.exit(2);
process.stdout.write(JSON.stringify(p.sub));
"""


def verify(token, keys, client, issuer, nonce, engine=None):
    from arr23 import HOME

    body = dict(token=token, jwks=keys, client=client, issuer=issuer, nonce=nonce)
    result = subprocess.run(
        [shutil.which("node") or "node", "--input-type=module", "-e", VERIFY],
        cwd=engine or HOME,
        input=json.dumps(body).encode(),
        capture_output=True,
        timeout=8,
        check=True,
        env={},
    )
    sub = json.loads(result.stdout)
    if not isinstance(sub, str) or not 1 <= len(sub) <= 255:
        raise ValueError
    return sub


def identity(flow, p):
    cfg = flow["config"]
    if flow["kind"] == "plex":
        h = flow["headers"]
        pin = remote("https://plex.tv/api/v2/pins/" + str(flow["pin"]), headers=h)
        token = field(pin, "authToken", 2048)
        return str(int(remote("https://plex.tv/api/v2/user", headers={**h, "X-Plex-Token": token})["id"]))
    if p.get("iss", cfg["issuer"]) != cfg["issuer"]:
        raise ValueError
    body = {
        "grant_type": "authorization_code",
        "code": field(p, "code", 4096),
        "redirect_uri": flow["redirect"],
        "code_verifier": flow["verifier"],
    }
    basic = None
    if cfg["secret"] and flow["basic"]:
        basic = (cfg["client"], cfg["secret"])
    else:
        body.update(client_id=cfg["client"])
        if cfg["secret"]:
            body["client_secret"] = cfg["secret"]
    result = remote(flow["token"], data=body, auth=basic)
    return verify(
        field(result, "id_token", 16384), remote(flow["jwks"]), cfg["client"], cfg["issuer"], flow["nonce"]
    )


def begin(handler, p, session, link):
    import admin_account24
    from admin_web import CSRF_COOKIE, WebError

    auth = handler.server.auth
    ops = handler.server.operations
    kind = p.get("kind")
    cfg = read(ops)
    with auth.lock:
        if not auth.initialized:
            raise WebError(403, "Konto zuerst lokal einrichten.")
        if link:
            if not session or kind not in ("oidc", "plex"):
                raise ValueError
            admin_account24.manage(auth, session, handler.addr25, {**p, "action": "reauth25"}, ops)
        else:
            if session or kind not in offers(cfg, handler):
                raise ValueError
            auth.limit(handler.addr25)
            if not admin_account24.check(auth, p.get("otp")):
                raise WebError(403, "Zweiten Faktor prüfen.")
            if kind in ("proxy", "local"):
                if kind == "proxy":
                    values = handler.headers.get_all(cfg["header"], [])
                    if len(values) != 1 or values[0].strip().casefold() != auth.record["username"]:
                        raise ValueError
                return logged(handler, handler.cookies()[CSRF_COOKIE])
    if not handler.server.cookie_secure:
        raise WebError(400, "Externe Anmeldung erfordert HTTPS und sichere Cookies.")
    callback = "https://" + handler.host() + CALLBACK
    flow = {
        "snapshot": cfg,
        "link": link,
        "session": session,
        "kind": kind,
        "redirect": callback,
        "state": secrets.token_urlsafe(32),
        "proof": secrets.token_urlsafe(32),
        "until": auth.clock() + 300,
        "nonce_cookie": handler.cookies()[CSRF_COOKIE],
        "account": auth.record["hash"],
    }
    if kind == "oidc":
        if link:
            if p.get("callback", callback) != callback:
                raise ValueError
            scope = field(p, "scope")
            if "openid" not in scope.split():
                raise ValueError
            conf = dict(
                issuer=field(p, "issuer", 1024),
                label=field(p, "label", 64),
                client=field(p, "client"),
                scope=scope,
                secret=field(p, "secret", 2048) if p.get("secret") else "",
                callback=callback,
            )
        else:
            conf = cfg["oidc"]
        if conf["callback"] != callback:
            raise ValueError
        url = start_oidc(flow, conf)
    else:
        conf = {"client": secrets.token_hex(16)} if link else cfg["plex"]
        h = {"X-Plex-Client-Identifier": conf["client"], "X-Plex-Product": "Books & Audio"}
        pin = remote("https://plex.tv/api/v2/pins", data={"strong": "true"}, headers=h)
        flow.update(pin=int(pin["id"]), headers=h)
        url = "https://app.plex.tv/auth#?" + urlencode(
            {
                "clientID": conf["client"],
                "code": field(pin, "code"),
                "context[device][product]": "Books & Audio",
                "forwardUrl": callback + "?state=" + flow["state"],
            }
        )
    flow["config"] = conf
    with auth.lock:
        auth.flows25 = {k: f for k, f in getattr(auth, "flows25", {}).items() if f["until"] > auth.clock()}
        if len(auth.flows25) >= 128:
            raise ValueError
        auth.flows25[flow["state"]] = flow
    return handler.respond(200, dict(url=url, proof=flow["proof"]))


def logged(handler, nonce):
    from admin_web import COOKIE, CSRF_COOKIE

    auth = handler.server.auth
    auth.attempts.pop(handler.addr25, None)
    token, csrf = auth.new_session(nonce)
    return handler.respond(
        200,
        {"ok": True},
        cookies=[
            handler.set_cookie(COOKIE, token, http_only=True, max_age=auth.seconds25),
            handler.set_cookie(CSRF_COOKIE, csrf, max_age=auth.seconds25),
        ],
    )


def finish(handler, p, session):
    from admin_web import CSRF_COOKIE

    auth = handler.server.auth
    ops = handler.server.operations
    with auth.lock:
        state = field(p, "state", 100)
        flow = getattr(auth, "flows25", {}).get(state)
        if (
            not flow
            or flow["until"] <= auth.clock()
            or not hmac.compare_digest(flow["proof"], field(p, "proof"))
            or flow["session"] is not session
            or flow["nonce_cookie"] != handler.cookies()[CSRF_COOKIE]
            or flow["redirect"] != "https://" + handler.host() + CALLBACK
        ):
            raise ValueError
        auth.flows25.pop(state)
    sub = identity(flow, p)
    with auth.lock, ops.transaction() as con:
        auth.prune()
        cfg = {**DEFAULT, **ops.get(KEY, {}, con)}
        if (
            cfg != flow["snapshot"]
            or flow["account"] != auth.record["hash"]
            or flow["until"] <= auth.clock()
            or session
            and not any(s is session for s in auth.sessions.values())
        ):
            raise ValueError
        if flow["link"]:
            cfg[flow["kind"]] = {**flow["config"], "sub": sub}
            ops.put(KEY, cfg, con)
        elif sub != flow["config"]["sub"]:
            raise ValueError
        else:
            return logged(handler, flow["nonce_cookie"])
    return handler.respond(200, {"linked": True})


def dispatch(handler, path, p, session):
    from admin_web import WebError

    try:
        if path == "/api/identity/finish":
            return finish(handler, p, session)
        return begin(handler, p, session, path == "/api/identity/link")
    except WebError:
        raise
    except Exception:
        raise WebError(
            403, "Anmeldung fehlgeschlagen. Konto, Rücksprungadresse und Identitätsdienst prüfen."
        ) from None
