"""Opt-in catalog sessions. Never a media transport.

Port of Tubifarry's StreamripIndexerSettings, streamrip_handler._config and
_tidal_expiring, FlareSolverrSettingsValidator and the per-origin session
lifetime. No third-party browser profiles, challenge solvers or stream URLs.
"""

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from urllib.parse import parse_qs, urlencode, urlsplit

import requests

from music_audio import Review, digest
from music_lidarr import origin

PENDING = "tidal31.pending"
TOKEN = "https://auth.tidal.com/v1/oauth2/token"
AUTH = "https://login.tidal.com/authorize"
DEFAULT = dict(timeout_ms=60000, cache_minutes=30, attempts=3, verify=False)
LIMITS = dict(timeout_ms=300000, cache_minutes=1440, attempts=10)
SOURCES = ("tidal", "qobuz", "deezer")
_CACHE = {}


def ensure(ok, text="Katalogzugang prüfen."):
    if not ok:
        raise Review(text)


def token(value, size=8192):
    ensure(type(value) is str and 0 < len(value) <= size and re.fullmatch(r"[\x21-\x7e]+", value))
    return value


def scope_profile(profile):
    """Treat rotating OAuth tokens as one authorization, not a new account.

    Keep all other profile fields in the proof. A manual login changes the
    generation. Manual tokens and pre-generation profiles retain their old proof.
    """
    info = (profile or {}).get("oauth31") or {}
    generation = info.get("generation")
    if not generation or not profile.get("tokens", {}).get("tidal"):
        return profile
    return dict(
        profile,
        tokens=dict(profile["tokens"], tidal=generation),
        oauth31=dict(client=info["client"], generation=generation),
    )


def scope_profiles(profiles):
    if "streamrip" not in profiles:
        return profiles
    return dict(profiles, streamrip=scope_profile(profiles["streamrip"]))


BLOCK = "provider32.catalogue.denied"


class AccessDenied(Review):
    pass


def pause(ctx, cfg, reason=None):
    """Persist refusals even if the music worker rolls back the current job."""
    ops = (ctx or {}).get("ops")
    if ops is None or not cfg:
        return {}
    scope = digest(origin(cfg["url"]))
    if reason is not None:
        ops.put(BLOCK, dict(scope=scope, time=int(time.time()), reason=reason))
    denial = ops.get(BLOCK, {})
    return denial if denial.get("scope") == scope else {}


def public(db, ctx=None):
    data = db.get("discovery", {})
    remote = data.get("web", {}).get("session31", {})
    pending = db.get(PENDING, {})
    import deezer33
    import pgmodules31
    import youtube32

    block = pause(ctx, data.get("web"))
    auth = {}
    if pending.get("until", 0) > time.time() and pending.get("challenge") and not pending.get("pair_hash"):
        auth = sign_in_link(pending)
    return dict(
        **auth,
        postgres=isinstance(getattr(db, "db", None), pgmodules31.Database),
        revision=digest(
            [scope_profiles(data), pending, block, db.get(youtube32.KEY, {}), db.get(deezer33.KEY, {})]
        ),
        deezer=deezer33.public(db),
        youtube=youtube32.state(db, data),
        blocked=block.get("reason", ""),
        blocked_since=block.get("time", 0),
        pairing=bool(pending.get("pair_hash")) and pending.get("until", 0) > time.time(),
        deezer_until=data.get("streamrip", {}).get("deezer32", {}).get("until", 0),
        linked=sorted(data.get("streamrip", {}).get("tokens", {})),
        pending_until=pending.get("until", 0) if pending.get("until", 0) > time.time() else 0,
        flow=digest(pending["state"]) if pending.get("state") else "",
        completed_flow=data.get("streamrip", {}).get("oauth31", {}).get("completed_flow", ""),
        endpoint=data.get("web", {}).get("url", ""),
        preferences={k: remote.get(k, v) for k, v in DEFAULT.items()},
        cookie_until=remote.get("expiry", 0),
        cookie=bool(remote.get("cookie")),
        active=bool(remote),
        configured="streamrip" in data,
    )


class Temporary(Exception):
    pass


def read_json(method, url, *, timeout=10, **kwargs):
    """Fixed JSON endpoints only. Do not retain response cookies across requests."""
    try:
        until = time.monotonic() + timeout
        with requests.Session() as s:
            s.trust_env = False
            with s.request(
                method, url, allow_redirects=False, timeout=(min(4, timeout), timeout), stream=True, **kwargs
            ) as reply:
                if reply.status_code in (401, 403, 407, 429, 451):
                    raise AccessDenied(f"Zugriff abgelehnt (HTTP {reply.status_code}).")
                if "text/html" in str(getattr(reply, "headers", {}).get("Content-Type", "")).lower():
                    raise AccessDenied("Anbieter verlangt eine Bestätigung im Browser.")
                if reply.status_code in (502, 503, 504):
                    raise Temporary
                ensure(reply.status_code == 200, "Anbieter hat den Zugriff nicht bestätigt.")
                data = bytearray()
                for chunk in reply.iter_content(16384):
                    if time.monotonic() >= until:
                        raise Temporary
                    data.extend(chunk)
                    ensure(len(data) <= 1024**2, "Katalogantwort zu groß.")
                result = json.loads(data)
                ensure(isinstance(result, dict))
                return result
    except (requests.Timeout, requests.ConnectionError) as err:
        if isinstance(err, requests.exceptions.SSLError):
            raise Review("TLS-Prüfung fehlgeschlagen.") from None
        raise Temporary from None
    except Review:
        raise
    except (requests.RequestException, ValueError, TypeError):
        raise Review("Katalogantwort nicht lesbar.") from None


def login(url, form, **kwargs):
    try:
        return read_json("POST", url, data=form, **kwargs)
    except Temporary:
        raise Review("Anmeldung momentan nicht erreichbar. Erneut verbinden.") from None


def start(db, ctx, p):
    client = token(p.get("client"), 128)
    redirect = origin(p.get("redirect", ""))
    parts = urlsplit(redirect)
    ensure(
        re.fullmatch(r"[a-zA-Z0-9_-]+", client)
        and parts.path == "/tidal31/callback"
        and (parts.scheme == "https" or parts.hostname in ("localhost", "127.0.0.1")),
        "Registrierte HTTPS-Rücksprungadresse oder localhost verwenden.",
    )
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    code = (
        "".join(secrets.choice("23456789ABCDEFGHJKLMNPQRSTUVWXYZ") for _ in range(10))
        if p.get("pair") is True
        else ""
    )
    db.put(
        PENDING,
        dict(
            until=int(time.time()) + 600,
            state=state,
            client=client,
            redirect=redirect,
            challenge=challenge,
            verifier=ctx["seal"](verifier),
            pair_hash=digest([state, code]) if code else "",
        ),
    )
    if code:
        return {"device_code": code[:5] + "-" + code[5:]}
    return sign_in_link(db.get(PENDING))


def join_device(db, p):
    pending = db.get(PENDING, {})
    ensure(pending.get("pair_hash") and pending["until"] > time.time(), "Geräteanmeldung neu starten.")
    code = token(p.get("code"), 16).upper().replace("-", "")
    if not hmac.compare_digest(digest([pending["state"], code]), pending["pair_hash"]):
        pending["failures"] = pending.get("failures", 0) + 1
        db.put(PENDING, pending if pending["failures"] < 5 else {})
        return {"pair_error": "Code ungültig. Nach fünf Fehlversuchen die Geräteanmeldung neu starten."}
    pending.pop("pair_hash")
    db.put(PENDING, pending)
    return sign_in_link(pending)


def sign_in_link(pending):
    return {
        "authorize": AUTH
        + "?"
        + urlencode(
            dict(
                client_id=pending["client"],
                redirect_uri=pending["redirect"],
                response_type="code",
                code_challenge=pending["challenge"],
                code_challenge_method="S256",
                state=pending["state"],
            )
        )
    }


def store_tidal(cfg, ctx, client, response, old=None, generation=None):
    expires = response.get("expires_in")
    ensure(type(expires) is int and 60 <= expires <= 365 * 86400)
    value = token(response.get("access_token"))
    refresh = response.get("refresh_token")
    cfg["oauth31"] = dict(
        client=client,
        until=int(time.time()) + expires,
        generation=generation or secrets.token_hex(16),
        refresh=ctx["seal"](token(refresh)) if refresh else old,
    )
    cfg.setdefault("tokens", {})["tidal"] = ctx["seal"](value)


def exchange(db, ctx, cfg, p):
    item = db.get(PENDING, {})
    url = p.get("callback", "")
    ensure(
        type(url) is str
        and len(url) <= 8192
        and not item.get("pair_hash")
        and item.get("until", 0) > time.time()
        and url.startswith(item["redirect"] + "?")
        and "#" not in url,
        "Anmeldung erneut starten.",
    )
    args = parse_qs(urlsplit(url).query, max_num_fields=12, keep_blank_values=True)
    ensure(
        not args.get("error")
        and not args.get("error_reason")
        and len(args.get("state", [])) == len(args.get("code", [])) == 1
        and hmac.compare_digest(token(args["state"][0]), item["state"]),
        "Zuordnung des Rücksprungs fehlt.",
    )
    db.put(PENDING, {})
    response = login(
        TOKEN,
        dict(
            client_id=item["client"],
            code=token(args["code"][0], 4096),
            redirect_uri=item["redirect"],
            grant_type="authorization_code",
            code_verifier=ctx["unseal"](item["verifier"]),
        ),
    )
    store_tidal(cfg, ctx, item["client"], response)
    # A previous login is not evidence that the current pairing succeeded.
    cfg["oauth31"]["completed_flow"] = digest(item["state"])


def refresh(db, ctx):
    """Refresh before a TIDAL query, never on a background idle timer."""
    all_cfg = db.get("discovery", {})
    cfg = all_cfg.get("streamrip", {})
    info = cfg.get("oauth31")
    if info and info["until"] <= time.time() + 45:
        ensure(info["refresh"], "TIDAL neu verbinden.")
        response = login(
            TOKEN,
            dict(
                client_id=info["client"],
                grant_type="refresh_token",
                refresh_token=ctx["unseal"](info["refresh"]),
            ),
        )
        store_tidal(cfg, ctx, info["client"], response, info["refresh"], info.get("generation"))
        if info.get("completed_flow"):
            cfg["oauth31"]["completed_flow"] = info["completed_flow"]
        db.put("discovery", all_cfg)


def cookie_from_text(raw, endpoint):
    """One user-provided, host-only session for the owner's own HTTPS catalogue."""
    host = urlsplit(endpoint).hostname
    ensure(isinstance(raw, str) and 0 < len(raw) < 16384)
    pairs = []
    for line in raw.splitlines():
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_") :]
        elif line.startswith("#") or not line.strip():
            continue
        parts = line.split("\t")
        ensure(len(parts) == 7, "Netscape-Cookie für den eigenen Katalog erforderlich.")
        domain, sub, path, secure, until, key, value = parts
        ensure(
            domain.lower() == host
            and sub == "FALSE"
            and path == "/"
            and secure == "TRUE"
            and key in ("ba_session", "__Host-ba_session")
            and re.fullmatch(r"[A-Za-z0-9._~+/=-]{1,2048}", value)
            and re.fullmatch("[0-9]{1,12}", until)
            and time.time() < int(until),
            "Nur gültige, sichere Sitzungen des eigenen Katalogs zulässig.",
        )
        pairs.append((int(until), key + "=" + value))
    ensure(len(pairs) == 1, "Genau eine eigene Sitzung angeben.")
    return pairs[0]


def set_session(cfg, p, ctx, *, cache=None):
    ensure(cfg and cfg.get("url") == p.get("endpoint"), "Zuerst den eigenen Musik-Webdienst einrichten.")
    url = origin(cfg["url"])
    ensure(url.startswith("https://") and not urlsplit(url).path, "HTTPS-Ursprung ohne Pfad angeben.")
    opts = {k: p.get(k, v) for k, v in DEFAULT.items()}
    for key, maximum in LIMITS.items():
        ensure(type(opts[key]) is int and 1 <= opts[key] <= maximum, "Sitzungseinstellungen prüfen.")
    ensure(type(opts["verify"]) is bool)
    old = cfg.get("session31", {})
    if p.get("cookie"):
        expiry, cookie = cookie_from_text(p["cookie"], url)
        opts.update(cookie=ctx["seal"](cookie), expiry=expiry)
    elif old.get("cookie") and p.get("clear") is not True:
        opts.update(cookie=old["cookie"], expiry=old["expiry"])
    ensure(not opts.get("cookie") or not cfg.get("secret"), "Nur eine Zugangsmethode pro Katalog zulassen.")
    ensure(not opts["verify"] or opts.get("cookie") or cfg.get("secret"), "Sitzung oder API-Schlüssel fehlt.")
    cfg["session31"] = opts
    (_CACHE if cache is None else cache).clear()


def catalogue(cfg, ctx, params, headers, *, probe=False, clock=time, reader=None, cache=None):
    """Plain authenticated metadata GET. Never follow redirects, replay 401/403 or solve challenges."""
    if reader is None:
        reader = read_json
    if cache is None:
        cache = _CACHE
    if not probe and pause(ctx, cfg):
        raise Review("Katalog pausiert. Zugang unter Musik erneut prüfen.")
    opts = cfg.get("session31") or DEFAULT
    base = origin(cfg["url"])
    ensure(base.startswith("https://") and not urlsplit(base).path)
    headers = dict(headers)
    if opts.get("cookie"):
        if opts["expiry"] <= clock.time():
            pause(ctx, cfg, "Katalogsitzung abgelaufen.")
            raise Review("Katalogsitzung abgelaufen.")
        headers["Cookie"] = ctx["unseal"](opts["cookie"])
    stop = clock.monotonic() + opts["timeout_ms"] / 1000
    cache_key = digest([base, opts, cfg.get("secret")])
    for key in list(cache):
        if cache.get(key, 0) <= clock.time():
            cache.pop(key, None)

    def get(route, options):
        for i in range(opts["attempts"]):
            ensure(ctx["media_allowed"](), "Medienfenster abgelaufen.")
            left = stop - clock.monotonic()
            if left <= 0:
                break
            try:
                if opts.get("cookie"):
                    ensure(clock.time() < opts["expiry"], "Katalogsitzung abgelaufen.")
                result = reader("GET", base + route, timeout=left, headers=headers, params=options)
                ensure(clock.monotonic() < stop, "Zeitlimit für Katalogabfrage erreicht.")
                return result
            except AccessDenied as exc:
                cache.pop(cache_key, None)
                pause(ctx, cfg, str(exc))
                raise
            except Temporary:
                if i + 1 < opts["attempts"]:
                    clock.sleep(max(0, min(0.1 * 2**i, 2, stop - clock.monotonic())))
            except Review:
                cache.pop(cache_key, None)
                raise
        raise Review("Zeitlimit oder Anzahl der Versuche erreicht.")

    if probe or opts["verify"] and cache_key not in cache:
        check = get("/.well-known/books-audio-session", {})
        until = check.get("expires")
        if not (
            check.get("active") is True
            and type(until) is int
            and until > clock.time()
            and check.get("audience") == base
        ):
            pause(ctx, cfg, "Katalogsitzung nicht bestätigt.")
            cache.pop(cache_key, None)
            raise Review("Katalogsitzung nicht bestätigt.")
        if len(cache) >= 32:
            cache.pop(min(cache, key=cache.get), None)
        cache[cache_key] = min(until, opts.get("expiry", until), clock.time() + opts["cache_minutes"] * 60)
    if probe:
        if pause(ctx, cfg):
            ctx["ops"].put(BLOCK, {})
        return
    return get("/search", params)


def handle(db, ctx, action, p):
    if action == "state":
        return public(db, ctx)
    ensure(
        p.get("confirm") is True and p.get("revision") == public(db, ctx)["revision"],
        "Einstellungen neu laden und Änderung bestätigen.",
    )
    if action == "trial":
        import catalogue33

        return dict(public(db, ctx), trial=catalogue33.run(p))
    import deezer33

    config = db.get("discovery", {})
    original = {key: digest(scope_profile(config.get(key))) for key in ("web", "streamrip")}
    if action.startswith("google_"):
        import youtube32

        youtube32.change(db, ctx, action, p)
        return public(db, ctx)
    if action == "verify_session":
        cfg = config.get("web")
        ensure(cfg and cfg.get("url") == p.get("endpoint"), "Katalog neu laden.")
        headers = {"Accept": "application/json"}
        if cfg.get("secret"):
            headers["Authorization"] = "Bearer " + ctx["unseal"](cfg["secret"])
        catalogue(cfg, ctx, {}, headers, probe=True)
        return public(db, ctx)
    if action in ("session", "clear_session"):
        if action == "session":
            set_session(config.get("web"), p, ctx)
        else:
            config.get("web", {}).pop("session31", None)
            _CACHE.clear()
    else:
        cfg = config.get("streamrip")
        ensure(cfg, "In den weiteren Quellen zuerst die Streamrip-Auswahl speichern.")
        tokens = cfg.setdefault("tokens", {})
        if action == "deezer_start":
            deezer33.start(db, ctx, p, cfg)
            return public(db, ctx)
        if action == "deezer_cancel":
            db.put(deezer33.KEY, {})
            return public(db, ctx)
        if action == "start":
            return {**start(db, ctx, p), **public(db, ctx)}
        if action == "join":
            return {**join_device(db, p), **public(db, ctx)}
        if action == "finish":
            exchange(db, ctx, cfg, p)
        elif action == "cancel":
            db.put(PENDING, {})
        elif action == "forget":
            service = p.get("service")
            ensure(service in SOURCES)
            tokens.pop(service, None)
            if service == "deezer":
                cfg.pop("deezer32", None)
                db.put(deezer33.KEY, {})
            if service == "tidal":
                db.put(PENDING, {})
                cfg.pop("oauth31", None)
        elif action == "qobuz":
            app_id = token(cfg.get("app_id"), 128)
            email = token(p.get("email"), 254)
            password = p.get("password")
            ensure("@" in email and isinstance(password, str) and 0 < len(password) <= 512)
            # Qobuz client protocol in Tubifarry/_config. Only retain the resulting token.
            response = login(
                "https://www.qobuz.com/api.json/0.2/user/login",
                dict(
                    email=email,
                    password=hashlib.md5(password.encode("utf-8"), usedforsecurity=False).hexdigest(),
                ),
                headers={"X-App-Id": app_id},
            )
            tokens["qobuz"] = ctx["seal"](token(response.get("user_auth_token")))
        elif action in ("deezer", "deezer_check", "deezer_finish"):
            old = cfg.get("deezer32", {})
            oauth = action == "deezer_finish" or action == "deezer_check" and old.get("oauth")
            if action == "deezer_finish":
                access, until = deezer33.exchange(db, ctx, p, cfg)
            elif action == "deezer_check":
                ensure(tokens.get("deezer"), "Zuerst Deezer verbinden.")
                access = ctx["unseal"](tokens["deezer"])
                until = old.get("until", 0)
            else:
                access = token(p.get("access"), 4096)
                until = p.get("expires", 0)
            ensure(
                type(until) is int and (until == 0 or time.time() < until < 253402300800),
                "Gültigkeit des Deezer-Zugangs prüfen.",
            )
            try:
                info = read_json(
                    "GET",
                    "https://api.deezer.com/user/me",
                    **(
                        {"params": {"access_token": access}}
                        if oauth
                        else {"headers": {"Authorization": "Bearer " + access}}
                    ),
                )
            except Temporary:
                raise Review("Deezer vorübergehend nicht erreichbar.") from None
            ensure(
                type(info.get("id")) is int and info["id"] > 0 and not info.get("error"),
                "Deezer-Zugang nicht bestätigt.",
            )
            pin = digest(["deezer", info["id"]])
            ensure(
                not old.get("account") or old["account"] == pin,
                "Anderes Konto. Erst die bisherige Deezer-Verbindung trennen.",
            )
            if action != "deezer_check":
                db.put(deezer33.KEY, {})
                tokens["deezer"] = ctx["seal"](access)
            cfg["deezer32"] = {"account": pin, "until": until}
            if oauth:
                cfg["deezer32"]["oauth"] = True
        else:
            raise Review("Unbekannte Katalogaktion.")
    # A cancelled pairing or a successful account check must not clear
    # a search from another catalogue, nor write unchanged access data.
    changed = {key for key, stamp in original.items() if digest(scope_profile(config.get(key))) != stamp}
    if changed:
        db.put("discovery", config)
        if db.get("suggestions", {}).get("source") in changed:
            db.put("suggestions", {})
    return public(db, ctx)
