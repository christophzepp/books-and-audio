"""Opt-in read-only YouTube Data API playlist session. No player, cookies or media access."""

import base64
import hashlib
import hmac
import re
import secrets
import time
from urllib.parse import parse_qs, urlencode, urlsplit

from music_audio import Review, digest
from music_lidarr import origin
from providers31 import Temporary, ensure, login, read_json, token

KEY = "youtube32.pending"
AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
SCOPE = "https://www.googleapis.com/auth/youtube.readonly"
CHANNELS = "https://www.googleapis.com/youtube/v3/channels"


def state(db, data):
    if "youtube" not in data:
        return {}
    info = data["youtube"].get("google32", {})
    pending = db.get(KEY, {})
    result = dict(
        enabled=True, linked=bool(info), until=info.get("until", 0), renew=bool(info.get("refresh"))
    )
    if pending.get("until", 0) > time.time():
        result.update(authorize=AUTH + "?" + urlencode(pending["query"]), pending=pending["until"])
    return result


def initiate(db, ctx, p, profile):
    client = token(p.get("client"), 256)
    secret = token(p.get("secret"), 512)
    redirect = origin(p.get("redirect", ""))
    parts = urlsplit(redirect)
    ensure(
        re.fullmatch(r"[a-zA-Z0-9._-]+\.apps\.googleusercontent\.com", client)
        and parts.path == "/youtube32/callback"
        and (parts.scheme == "https" or parts.hostname in ("localhost", "127.0.0.1")),
        "Google-Client-ID und registrierte Rücksprungadresse prüfen.",
    )
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    renew = p.get("renew") is True
    query = dict(
        client_id=client,
        redirect_uri=redirect,
        scope=SCOPE,
        response_type="code",
        code_challenge_method="S256",
        code_challenge=challenge,
        state=secrets.token_urlsafe(32),
        access_type="offline" if renew else "online",
        prompt="consent",
    )
    db.put(
        KEY,
        dict(
            query=query,
            until=int(time.time()) + 600,
            verifier=ctx["seal"](verifier),
            secret=ctx["seal"](secret),
            scope=digest(profile),
        ),
    )


def verify(response):
    ensure(
        response.get("token_type", "").lower() == "bearer" and response.get("scope", "").split() == [SCOPE],
        "Ausschließlich Lesezugriff für YouTube freigeben.",
    )
    access = token(response.get("access_token"))
    seconds = response.get("expires_in")
    ensure(type(seconds) is int and 60 <= seconds <= 86400)
    until = int(time.time()) + seconds
    try:
        answer = read_json(
            "GET",
            CHANNELS,
            headers={"Authorization": "Bearer " + access},
            params={"part": "id", "mine": "true", "maxResults": 2},
        )
    except Temporary:
        raise Review("YouTube-Konto derzeit nicht erreichbar.") from None
    ids = answer.get("items")
    ensure(
        isinstance(ids, list) and len(ids) == 1 and not answer.get("nextPageToken"),
        "Genau einen YouTube-Kanal auswählen.",
    )
    channel = token(ids[0].get("id"), 96)
    return access, until, digest(["youtube", channel])


def finish(db, ctx, p, profile):
    pending = db.get(KEY, {})
    url = p.get("callback", "")
    query = pending.get("query", {})
    ensure(
        pending.get("until", 0) > time.time()
        and pending["scope"] == digest(profile)
        and type(url) is str
        and len(url) <= 8192
        and "#" not in url
        and url.startswith(query["redirect_uri"] + "?"),
        "Anmeldung neu starten.",
    )
    args = parse_qs(urlsplit(url).query, max_num_fields=16, keep_blank_values=True)
    ensure(
        len(args.get("state", [])) == len(args.get("code", [])) == 1
        and not args.get("error")
        and not args.get("error_reason")
        and hmac.compare_digest(token(args["state"][0]), query["state"]),
        "Rücksprung prüfen.",
    )
    db.put(KEY, {})
    response = login(
        TOKEN,
        dict(
            client_id=query["client_id"],
            client_secret=ctx["unseal"](pending["secret"]),
            code=token(args["code"][0]),
            redirect_uri=query["redirect_uri"],
            code_verifier=ctx["unseal"](pending["verifier"]),
            grant_type="authorization_code",
        ),
    )
    access, until, channel = verify(response)
    old = profile.get("google32", {})
    ensure(
        not old or old["channel"] == channel,
        "Vor einem Kontowechsel zuerst die bestehende Verbindung trennen.",
    )
    info = dict(channel=channel, access=ctx["seal"](access), until=until, generation=secrets.token_hex(16))
    if query["access_type"] == "offline":
        ensure(response.get("refresh_token"), "Dauerhafter Zugriff nicht bestätigt.")
        info.update(
            refresh=ctx["seal"](token(response["refresh_token"])),
            client=query["client_id"],
            secret=pending["secret"],
        )
    profile["google32"] = info


def authorization(cfg, ctx):
    """Pin each renewal to the authorized channel and client, never to a candidate URL."""
    info = cfg["google32"]
    if info["until"] > time.time() + 30:
        return ctx["unseal"](info["access"])
    ensure(info.get("refresh"), "YouTube-Sitzung abgelaufen. Bitte erneut anmelden.")
    ops = ctx.get("ops")
    cached = ops.get("youtube32.cache", {}) if ops else {}
    if cached.get("generation") == info["generation"] and cached.get("until", 0) > time.time() + 30:
        return ctx["unseal"](cached["access"])
    response = login(
        TOKEN,
        dict(
            client_id=info["client"],
            client_secret=ctx["unseal"](info["secret"]),
            refresh_token=ctx["unseal"](info["refresh"]),
            grant_type="refresh_token",
        ),
    )
    access, until, channel = verify(response)
    ensure(info["channel"] == channel, "YouTube-Kanal geändert. Erneut verbinden.")
    if ops:
        ops.put(
            "youtube32.cache", dict(generation=info["generation"], until=until, access=ctx["seal"](access))
        )
    return access


def change(db, ctx, action, p):
    data = db.get("discovery")
    profile = data.get("youtube")
    ensure(profile, "YouTube als Quelle einrichten.")
    if action == "google_start":
        return initiate(db, ctx, p, profile)
    if action == "google_cancel":
        return db.put(KEY, {})
    if action == "google_finish":
        finish(db, ctx, p, profile)
    elif action == "google_forget":
        db.put(KEY, {})
        profile.pop("google32", None)
    else:
        raise Review("Unbekannte Anmeldeaktion.")
    if ctx.get("ops"):
        ctx["ops"].put("youtube32.cache", {})
    db.put("discovery", data)
    if db.get("suggestions", {}).get("source") == "youtube":
        db.put("suggestions", {})
