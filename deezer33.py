"""Deezer OAuth for user-authorized catalogue metadata only.

Separate from the browser login protocol used by the upstream stream extractor.
Client secrets and returned credentials never form part of a public result.
"""

import hmac
import re
import secrets
import time
from urllib.parse import parse_qs, urlencode, urlsplit

import providers31 as api
from music_audio import Review, digest
from music_lidarr import origin

KEY = "deezer33.pending"
AUTH = "https://connect.deezer.com/oauth/auth.php"
EXCHANGE = "https://connect.deezer.com/oauth/access_token.php"


def public(db):
    pending = db.get(KEY, {})
    if pending.get("until", 0) <= time.time():
        return {}
    return {"until": pending["until"], "authorize": AUTH + "?" + urlencode(pending["query"])}


def start(db, ctx, p, cfg):
    client = api.token(p.get("client"), 32)
    secret = api.token(p.get("secret"), 512)
    redirect = origin(p.get("redirect", ""))
    parts = urlsplit(redirect)
    api.ensure(
        re.fullmatch("[0-9]+", client)
        and parts.path == "/deezer33/callback"
        and (parts.scheme == "https" or parts.hostname in ("localhost", "127.0.0.1")),
        "Numerische App-ID und registrierte Rücksprungadresse prüfen.",
    )
    query = dict(app_id=client, redirect_uri=redirect, perms="basic_access", state=secrets.token_urlsafe(32))
    db.put(
        KEY,
        dict(
            until=int(time.time()) + 600,
            secret=ctx["seal"](secret),
            scope=digest(api.scope_profile(cfg)),
            query=query,
        ),
    )


def exchange(db, ctx, p, cfg):
    pending = db.get(KEY, {})
    url = p.get("callback")
    query = pending.get("query", {})
    api.ensure(
        pending.get("until", 0) > time.time()
        and pending["scope"] == digest(api.scope_profile(cfg))
        and type(url) is str
        and len(url) <= 4096
        and "#" not in url
        and url.startswith(query["redirect_uri"] + "?"),
        "Anmeldung neu starten.",
    )
    args = parse_qs(urlsplit(url).query, max_num_fields=12, keep_blank_values=True)
    api.ensure(
        not args.get("error")
        and not args.get("error_reason")
        and len(args.get("state", [])) == len(args.get("code", [])) == 1
        and hmac.compare_digest(api.token(args["state"][0]), query["state"]),
        "Deezer-Rücksprung prüfen.",
    )
    code = api.token(args["code"][0], 1024)
    db.put(KEY, {})
    try:
        # Keep the application secret out of URLs and server access logs.
        response = api.read_json(
            "POST",
            EXCHANGE,
            data=dict(
                app_id=query["app_id"], secret=ctx["unseal"](pending["secret"]), code=code, output="json"
            ),
        )
    except api.Temporary:
        raise Review("Deezer momentan nicht erreichbar. Erneut verbinden.") from None
    ttl = response.get("expires")
    if type(ttl) is str and re.fullmatch("[0-9]{1,9}", ttl):
        ttl = int(ttl)
    api.ensure(
        not response.get("error") and type(ttl) is int and 0 <= ttl <= 366 * 86400,
        "Deezer hat keine gültige Sitzung gemeldet.",
    )
    return api.token(response.get("access_token"), 4096), int(time.time()) + ttl if ttl else 0
