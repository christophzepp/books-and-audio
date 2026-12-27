"""HTTP and connectivity settings from Cleanuparr General settings, scoped to cleanup.
Each task uses its own context. No retries for writes, authentication or RPC methods.
"""

import contextvars
from contextlib import contextmanager
import re
import time
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from music_audio import Review, digest
from music_lidarr import origin

STORE = "care25.connection"
DEFAULT = dict(
    retries=0, timeout=20, agent="", verify=True, probe="", history=30, updates=False
)
current = contextvars.ContextVar("care_transport", default=None)
store = contextvars.ContextVar("care_transport_db", default=None)


def basic(session, cfg, ctx):
    db = store.get()
    if not db:
        return
    for name, value in db.get("clients", {}).items():
        if cfg == value:
            data = db.get("care25.clients." + digest([name, value]), {})
            if data.get("paused"):
                session.close()
                raise Review("Client in der Bereinigung pausiert")
            if data.get("basic") and data.get("auth"):
                access = (data["basic"], ctx["unseal"](data["auth"]))
                if data.get("proxy_header"):
                    if not cfg["url"].startswith("https://"):
                        raise Review("Proxy-Anmeldung nur über HTTPS")
                    import base64

                    session.headers["X-Proxy-Authorization"] = (
                        "Basic "
                        + base64.b64encode(":".join(access).encode("ascii")).decode(
                            "ascii"
                        )
                    )
                else:
                    session.auth = access
            break


def retries(route, method, kw):
    """Only allow explicitly read-only endpoints. Some clients also mutate state via GET."""
    c = current.get()
    if not c or not c["retries"]:
        return 0
    params = kw.get("params") or {}
    if method == "GET":
        if (
            route == "/api"
            and params.get("mode") in ("history", "queue")
            and not params.get("name")
        ):
            return c["retries"]
        if route == "/gui/" and (
            params.get("list") == 1
            and not params.get("action")
            or params.get("action") in ("getprops", "getfiles")
        ):
            return c["retries"]
        if route in (
            "/api/v2/torrents/info",
            "/api/v2/torrents/files",
            "/api/v2/torrents/categories",
            "/api/v2/app/preferences",
            "/api/v2/torrents/trackers",
            "/api/v2/transfer/speedLimitsMode",
            "/api/v0/transfers/downloads",
            "/api/v1/downloads",
            "/api/v1/shared",
        ):
            return c["retries"]
        if re.fullmatch("/api/v1/shared/[0-9a-fA-F]{32}", route):
            return c["retries"]
    if method == "POST":
        method = (kw.get("json") or {}).get("method")
        allowed = {
            "/transmission/rpc": ("torrent-get", "session-get"),
            "/json": ("web.update_ui", "core.get_torrent_status"),
            "/jsonrpc": ("listgroups", "history"),
        }
        if method in allowed.get(route, ()):
            return c["retries"]
        data = kw.get("data")
        if (
            route == ""
            and isinstance(data, bytes)
            and re.search(
                rb"<methodName>(?:d\.multicall2|[ft]\.multicall)</methodName>", data
            )
            and b".set" not in data
        ):
            return c["retries"]
    return 0


@contextmanager
def request(session, method, url, route, kw):
    attempts = retries(route, method, kw)
    for n in range(attempts + 1):
        with session.request(
            method,
            url,
            timeout=(4, timeout(15)),
            stream=True,
            allow_redirects=False,
            **kw,
        ) as result:
            if result.status_code not in (429, 502, 503, 504) or n == attempts:
                yield result
                return
        time.sleep(0.25 * (2**n))


def status(db):
    c = DEFAULT | db.get(STORE, {})
    return dict(config=c, revision=digest(c))


def save(db, p):
    c = p["config"]
    if (
        p.get("revision") != status(db)["revision"]
        or set(c) != set(DEFAULT)
        or any(type(c[k]) is not type(v) for k, v in DEFAULT.items())
        or not 0 <= c["retries"] <= 4
        or not 1 <= c["timeout"] <= 120
        or not 1 <= c["history"] <= 365
        or not re.fullmatch("[ -~]{0,120}", c["agent"])
    ):
        raise Review("Zeitlimit, Kennung oder Revision prüfen")
    if not c["verify"] and p.get("insecure") is not True:
        raise Review("Zertifikatsprüfung bitte ausdrücklich bestätigen")
    if c["probe"]:
        c["probe"] = origin(c["probe"])
        if not c["probe"].startswith("https://"):
            raise Review("Prüfziel erfordert HTTPS")
    db.put(STORE, c)
    return status(db)


def configure(session, readonly=True, *, public=None):
    cfg = public if public is not None else current.get()
    if not cfg:
        return
    if cfg["agent"]:
        session.headers["User-Agent"] = cfg["agent"]
    session.verify = True if public is not None else cfg["verify"]
    if readonly and cfg["retries"]:
        retry = Retry(
            total=cfg["retries"],
            connect=0,
            read=0,
            allowed_methods=frozenset(("GET", "HEAD")),
            backoff_factor=0.25,
            status_forcelist=(429, 502, 503, 504),
            respect_retry_after_header=False,
            raise_on_status=False,
        )
        for scheme in ("https://", "http://"):
            session.mount(scheme, HTTPAdapter(max_retries=retry))


def timeout(default):
    cfg = current.get()
    return cfg["timeout"] if cfg else default


def probe(cfg):
    if not cfg.get("probe"):
        return
    try:
        with requests.Session() as session:
            session.trust_env = False
            configure(session, public=cfg)
            with session.get(
                cfg["probe"],
                stream=True,
                allow_redirects=False,
                timeout=(3, min(10, cfg["timeout"])),
            ) as r:
                if not 200 <= r.status_code < 300:
                    raise Review("Netzprüfung ohne gültige Antwort")
    except requests.RequestException:
        raise Review("Netzprüfung fehlgeschlagen") from None


@contextmanager
def scoped(db, check=False):
    cfg = db.get(STORE)
    if cfg and check:
        probe(cfg)
    token = current.set(cfg)
    mark = store.set(db)
    try:
        yield
    finally:
        current.reset(token)
        store.reset(mark)


def tick(db, ctx, now):
    import care24
    from pathlib import Path

    c = db.get(STORE, {})
    if not c.get("updates"):
        return
    old = db.get(STORE + ".version", {})
    version = Path(__file__).with_name("VERSION")
    if not version.is_file():
        return
    ver = version.read_text().strip()[:50]
    descriptor = dict(
        id="update-25",
        name="Books & Audio",
        retention=c["history"],
        dry=False,
        events=["version", "update"],
    )
    if old.get("version") and old["version"] != ver:
        care24.log(db, ctx, descriptor, now, "version", "Aktualisiert auf " + ver)
    if now - old.get("at", 0) < 86400 and ver == old.get("version"):
        return
    old.update(at=now, version=ver)
    db.put(STORE + ".version", old)
    with requests.Session() as session:
        session.trust_env = False
        configure(session, public=c)
        with session.get(
            "https://api.github.com/repos/christophzepp/books-and-audio/releases?per_page=5",
            stream=True,
            timeout=min(6,c["timeout"]),
            allow_redirects=False,
        ) as r:
            if r.status_code != 200:
                return
            import json

            data = json.loads(r.raw.read(500000, decode_content=True))

    def order(v):
        return tuple(map(int, re.findall("[0-9]+", v)))

    tags = [
        i["tag_name"]
        for i in data
        if not i.get("draft") and re.fullmatch("[a-zA-Z0-9._-]{1,60}", i["tag_name"])
    ]
    tag = max(tags, key=order, default="")
    if order(tag) > order(ver) and tag != old.get("tag"):
        care24.log(
            db, ctx, descriptor, now, "update", "Neue Version verfügbar · " + tag
        )
        old.update(tag=tag)
        db.put(STORE + ".version", old)
