"""Optional Redis priority queue for Beets preview jobs.
Beets-Flask redis.py caps waiting for a worker. Our task bodies and approvals remain
local. Only opaque IDs and the order travel to Redis. No remote code/pickles.
"""

from urllib.parse import urlsplit
from contextlib import contextmanager
import ssl, socket, re, secrets
from music_audio import Review, digest

STORE = "care25.redis"


def parse(url):
    val = urlsplit(url)
    if (
        len(url) > 256
        or val.scheme != "rediss"
        or not val.hostname
        or not val.port
        or val.path not in ("", "/")
        or val.query
        or val.fragment
        or val.username is not None
        or val.password is not None
        or not re.fullmatch("[a-zA-Z0-9._:-]+", val.hostname)
    ):
        raise Review("Redis mit TLS und explizitem Port angeben")
    return val.hostname, val.port


def command(f, *args):
    values = [str(s).encode() for s in args]
    frame = b"*%d\r\n" % len(values) + b"".join(
        b"$%d\r\n" % len(b) + b + b"\r\n" for b in values
    )
    f.write(frame)
    f.flush()

    def response(depth=0):
        line = f.readline(1024)
        if not line.endswith(b"\r\n") or depth > 1:
            raise Review("Ungültige Redis-Antwort")
        kind, body = line[:1], line[1:-2]
        if kind == b"+":
            return body.decode()
        if kind == b":":
            return int(body)
        if kind == b"*" and 0 <= int(body) <= 250:
            return [response(depth + 1) for _ in range(int(body))]
        if kind == b"$" and 0 <= int(body) <= 128:
            raw = f.read(int(body) + 2)
            if raw.endswith(b"\r\n"):
                return raw[:-2].decode()
        raise Review("Redis-Befehl nicht bestätigt")

    return response()


@contextmanager
def connection(ctx, config):
    addr = parse(config["url"])
    with socket.create_connection(addr, timeout=4) as raw:
        with ssl.create_default_context().wrap_socket(
            raw, server_hostname=addr[0]
        ) as sock:
            with sock.makefile("rwb") as f:
                if config.get("password"):
                    auth = [ctx["unseal"](config["password"])]
                    if config["user"]:
                        auth.insert(0, config["user"])
                    if command(f, "AUTH", *auth) != "OK":
                        raise Review("Redis-Anmeldung fehlgeschlagen")
                if command(f, "PING") != "PONG":
                    raise Review("Redis-Verbindung fehlgeschlagen")
                yield f


def handle(db, ctx, p):
    cfg = db.get(STORE, dict(enabled=False, url="", user=""))
    if p.get("op") == "save":
        if p.get("revision") != digest(cfg) or type(p["enabled"]) is not bool:
            raise Review("Zugang neu laden")
        new = dict(
            enabled=p["enabled"],
            user=p["user"],
            url=p["url"],
            namespace=secrets.token_hex(16),
        )
        if new["enabled"]:
            if not isinstance(new["user"], str) or not re.fullmatch(
                "[a-zA-Z0-9.@_-]{0,80}", new["user"]
            ):
                raise Review("Redis-Benutzer prüfen")
            parse(new["url"])
            if p.get("password"):
                if not isinstance(p["password"], str) or len(p["password"]) > 500:
                    raise Review("Redis-Kennwort prüfen")
                new["password"] = ctx["seal"](p["password"])
            elif (
                new["user"] == cfg["user"]
                and new["url"] == cfg["url"]
                and cfg.get("password")
            ):
                new["password"] = cfg["password"]
            with connection(ctx, new):
                pass
        else:
            new = dict(enabled=False, user="", url="")
        db.put(STORE, new)
        cfg = new
    return dict(
        enabled=cfg["enabled"], user=cfg["user"], url=cfg["url"], revision=digest(cfg)
    )


def ordered(db, ctx, tasks, scope):
    local = [t for t in reversed(tasks) if t["status"] == "waiting"]
    cfg = db.get(STORE, {})
    if not local or not cfg.get("enabled"):
        return local
    key = "ba25:" + cfg["namespace"] + ":" + scope
    known = {t["key"]: t for t in local}
    with connection(ctx, cfg) as f:
        sequence = tuple(
            v
            for index, t in enumerate(local)
            for v in (int(t["at"]) * 1000 + index, t["key"])
        )
        command(f, "ZADD", key, "NX", *sequence)
        command(f, "EXPIRE", key, 86400)
        data = command(f, "ZRANGE", key, 0, 249)
        if not isinstance(data, list):
            raise Review("Redis-Warteschlange nicht lesbar")
        stale = [s for s in data if s not in known]
        if stale:
            command(f, "ZREM", key, *stale)
        return [known[k] for k in data if k in known]
