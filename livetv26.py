"""Books & Audio LiveTV-HD. Selector, cache and protocol adapted from the
operator's original livetv-hd/server.py. Only HLS masters, never segments.
No remote address is accepted from the administration interface.
"""

import hashlib
import http.client
import ipaddress
import math
import signal
import socket
import stat
import ssl

import json
import logging
import os
import re
import threading
import time
import urllib.parse

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import TCPServer

MAX_BYTES = 1024 * 1024
FETCH_TIMEOUT = 12
CACHE_SECONDS = 30
STALE_SECONDS = 300
SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,63}\Z")
ATTR = re.compile(r'([A-Z0-9-]+)=("[^"\r\n]*"|[^,\r\n]+)')
LOG = logging.getLogger("livetv-hd")


class InvalidMaster(ValueError):
    pass


def attributes(value):
    result = {}
    pos = 0
    for match in ATTR.finditer(value):
        if match.start() != pos or match.group(1) in result:
            raise InvalidMaster("invalid attribute list")
        result[match.group(1)] = match.group(2).strip('"')
        pos = match.end()
        if pos < len(value):
            if value[pos] != ",":
                raise InvalidMaster("invalid attribute separator")
            pos += 1
    if pos != len(value) or not result or value.endswith(","):
        raise InvalidMaster("invalid attribute list")
    return result


def absolute_uri(value, base_url):
    if not value or "{$" in value or any(c in value for c in '\r\n"'):
        raise InvalidMaster("unsupported URI")
    if any(c.isspace() or not c.isprintable() for c in value) or "\\" in value:
        raise InvalidMaster("invalid URI")
    resolved = urllib.parse.urljoin(base_url, value)
    checked_url(resolved)
    return resolved


def rewrite_uri_attributes(line, base_url):
    return re.sub(
        r'(?<=[:,])URI="([^"]*)"',
        lambda m: 'URI="' + absolute_uri(m.group(1), base_url) + '"',
        line,
    )


def select_master(text, base_url):
    """Retain one HD AVC variant and all of its related renditions."""
    if len(text.encode("utf-8")) > MAX_BYTES or text.count("\n") > 4096:
        raise InvalidMaster("master too large")
    lines = [
        line.strip() for line in text.lstrip("\ufeff").splitlines() if line.strip()
    ]
    if (
        not lines
        or lines[0] != "#EXTM3U"
        or len(lines) > 4096
        or any(len(line) > 8192 for line in lines)
    ):
        raise InvalidMaster("not an HLS playlist")
    if any("{$" in line or line.startswith("#EXT-X-DEFINE:") for line in lines):
        raise InvalidMaster("HLS variables unsupported")
    variants, renditions, headers = [], [], []
    pending = None
    for line in lines[1:]:
        if line.startswith("#EXT-X-STREAM-INF:"):
            if pending is not None:
                raise InvalidMaster("variant missing URI")
            pending = (line, attributes(line.split(":", 1)[1]))
        elif not line.startswith("#"):
            if pending is None:
                raise InvalidMaster("unexpected URI / media playlist")
            declaration, attrs = pending
            pending = None
            try:
                width, height = map(int, attrs.get("RESOLUTION", "0x0").split("x"))
                fps = float(attrs.get("FRAME-RATE", "0"))
                bandwidth = int(attrs.get("BANDWIDTH", "0"))
            except (ValueError, TypeError) as exc:
                raise InvalidMaster("invalid variant dimensions") from exc
            if not math.isfinite(fps) or fps < 0 or bandwidth < 0:
                raise InvalidMaster("invalid variant metrics")
            codecs = [
                codec.strip() for codec in attrs.get("CODECS", "").lower().split(",")
            ]
            if (
                720 <= height <= 1080
                and width > 0
                and any(c.startswith(("avc1.", "avc3.")) for c in codecs)
                and not any(
                    c.startswith(("hvc1", "hev1", "av01", "vp09")) for c in codecs
                )
            ):
                variants.append(
                    (
                        (height, width, fps, bandwidth),
                        declaration,
                        absolute_uri(line, base_url),
                        attrs,
                    )
                )
        elif line.startswith("#EXT-X-MEDIA:"):
            renditions.append((line, attributes(line.split(":", 1)[1])))
        elif line.startswith(
            (
                "#EXT-X-VERSION:",
                "#EXT-X-INDEPENDENT-SEGMENTS",
                "#EXT-X-START:",
                "#EXT-X-SESSION-DATA:",
                "#EXT-X-SESSION-KEY:",
            )
        ):
            headers.append(rewrite_uri_attributes(line, base_url))
    if pending is not None or not variants:
        raise InvalidMaster("no complete HD AVC variant")
    _, declaration, uri, chosen = max(variants, key=lambda item: item[0])
    output = ["#EXTM3U", *headers]
    for line, attrs in renditions:
        kind = attrs.get("TYPE")
        if (
            kind in ("AUDIO", "SUBTITLES", "VIDEO", "CLOSED-CAPTIONS")
            and chosen.get(kind) not in (None, "NONE")
            and attrs.get("GROUP-ID") == chosen[kind]
        ):
            output.append(rewrite_uri_attributes(line, base_url))
    for kind in ("AUDIO", "SUBTITLES", "VIDEO", "CLOSED-CAPTIONS"):
        group = chosen.get(kind)
        if (
            group
            and group != "NONE"
            and not any(
                a.get("TYPE") == kind and a.get("GROUP-ID") == group
                for _, a in renditions
            )
        ):
            raise InvalidMaster("referenced rendition group missing")
    output.extend((declaration, uri))
    body = ("\n".join(output) + "\n").encode("utf-8")
    if len(body) > MAX_BYTES:
        raise InvalidMaster("selected master too large")
    return body


KEY = "livetv26.approval"
BEAT = "livetv26.heartbeat"
DEFAULTS = dict(
    revision=0,
    enabled=False,
    source="",
    selected=[],
    cache=CACHE_SECONDS,
    stale=STALE_SECONDS,
    timeout=FETCH_TIMEOUT,
)
MAX_CHANNELS = 64
DNS = re.compile(
    r"(?=.{1,253}\Z)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}\Z"
)
PRIVATE = tuple(
    ipaddress.IPv4Network(x) for x in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)
CHECK_LOCK = threading.Lock()


def checked_url(value, allowed=None):
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= 4096
        or not value.isascii()
        or any(c.isspace() or not c.isprintable() or c in '"\\<>{}#' for c in value)
        or re.search(r"%(?:0[ad]|00|5c)", value, re.I)
    ):
        raise InvalidMaster("invalid URL")
    try:
        parts = urllib.parse.urlsplit(value)
        host = parts.hostname
        if (
            not host
            or parts.scheme != "https"
            or not DNS.fullmatch(host)
            or parts.netloc.lower() not in (host, host + ":443")
        ):
            raise InvalidMaster("invalid origin")
        if allowed is not None and host not in allowed:
            raise InvalidMaster("origin not approved")
    except ValueError:
        raise InvalidMaster("origin not approved") from None
    return parts


def addresses(host, private=False):
    answers = socket.getaddrinfo(
        host, 443, socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP
    )
    ips = {ipaddress.IPv4Address(record[4][0]) for record in answers}
    if not ips or len(ips) > 32:
        raise InvalidMaster("invalid DNS records")
    for ip in ips:
        if private:
            if len(ips) != 1 or not any(ip in net for net in PRIVATE):
                raise InvalidMaster("invalid private binding")
        elif not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            raise InvalidMaster("private DNS record")
    return [str(ip) for ip in sorted(ips)]


def request_once(parts, deadline):
    # Preserve TLS hostname/SNI and Host. Connect the socket directly to a
    # validated numeric address, without a second DNS lookup or proxy handling.
    host = parts.hostname
    address = addresses(host)[0]

    def remaining():
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            raise InvalidMaster("deadline")
        return seconds

    conn = http.client.HTTPSConnection(
        host, timeout=remaining(), context=ssl.create_default_context()
    )

    def pinned(*_, **kwargs):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP)
        try:
            sock.settimeout(remaining())
            sock.connect((address, 443))
            return sock
        except BaseException:
            sock.close()
            raise

    conn._create_connection = pinned
    try:
        conn.connect()
        sock = conn.sock
        target = urllib.parse.urlunsplit(("", "", parts.path or "/", parts.query, ""))
        conn.request(
            "GET",
            target,
            headers={
                "User-Agent": "Mozilla/5.0",
                "Accept-Encoding": "identity",
                "Connection": "close",
                "Accept": "application/vnd.apple.mpegurl,application/x-mpegURL,text/plain",
            },
        )
        sock.settimeout(remaining())
        with conn.getresponse() as response:
            if response.status in (301, 302, 303, 307, 308):
                location = response.getheader("Location")
                if not location or len(location) > 4096:
                    raise InvalidMaster("missing location")
                return location, None
            if (
                response.status != 200
                or response.getheader("Content-Encoding", "identity").lower()
                != "identity"
                or response.length is not None
                and response.length > MAX_BYTES
            ):
                raise InvalidMaster("invalid upstream response")
            body = bytearray()
            while len(body) <= MAX_BYTES:
                # HTTPResponse closes the socket on the final content-length read.
                if response.isclosed():
                    if response.length:
                        raise InvalidMaster("truncated master")
                    return None, bytes(body)
                sock.settimeout(remaining())
                chunk = response.read1(min(65536, MAX_BYTES + 1 - len(body)))
                if not chunk:
                    if response.length:
                        raise InvalidMaster("truncated master")
                    return None, bytes(body)
                body.extend(chunk)
            raise InvalidMaster("master too large")
    finally:
        conn.close()


def fetch_master(url, allowed=None, timeout=FETCH_TIMEOUT):
    if allowed is None:
        allowed = {checked_url(url).hostname}
    deadline = time.monotonic() + timeout
    for _ in range(4):
        parts = checked_url(url, allowed)
        location, raw = request_once(parts, deadline)
        if location is not None:
            url = absolute_uri(location, url)
            continue
        result = select_master(raw.decode("utf-8-sig"), url)
        # Prevent unexpected alternate endpoints being handed to the player.
        for line in result.decode().splitlines():
            if not line.startswith("#"):
                checked_url(line, allowed)
                continue
            if re.search(r"(?i)\bURI\s*=", line):
                uris = re.findall(r'(?<=[:,])URI="([^"]*)"', line)
                if len(uris) != len(re.findall(r"(?i)\bURI\s*=", line)):
                    raise InvalidMaster("invalid URI attribute")
                for uri in uris:
                    checked_url(uri, allowed)
        return result
    raise InvalidMaster("redirect limit")


def _number(value, lo, hi):
    if type(value) is not int or not lo <= value <= hi:
        raise ValueError
    return value


def _safe(value, size):
    if (
        not isinstance(value, str)
        or not 0 < len(value) <= size
        or value.strip() != value
        or not value.isprintable()
        or any(c in value for c in '"<>\\')
        or "://" in value
    ):
        raise ValueError
    return value


def _unique(items):
    values = dict(items)
    if len(items) != len(values):
        raise ValueError
    return values


def catalogue(path=None):
    path = Path(path or os.environ.get("BA_LIVETV_CHANNELS", "/livetv/channels.json"))
    if not path.is_absolute():
        raise ValueError
    with os.fdopen(
        os.open(path, os.O_NOFOLLOW | os.O_RDONLY | os.O_NONBLOCK), "rb"
    ) as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_BYTES:
            raise ValueError
        raw = source.read(MAX_BYTES + 1)
        if len(raw) != info.st_size:
            raise ValueError
    data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique)
    if not isinstance(data, list) or not 1 <= len(data) <= MAX_CHANNELS:
        raise ValueError
    rows = {}
    numbers = set()
    hosts = set()
    for item in data:
        if not isinstance(item, dict) or set(item) != {
            "slug",
            "name",
            "master_url",
            "epg_id",
            "channel_number",
            "logo",
            "expected_height",
        }:
            raise ValueError
        slug = item["slug"]
        if not isinstance(slug, str) or not SLUG.fullmatch(slug) or slug in rows:
            raise ValueError
        _safe(item["name"], 128)
        _safe(item["epg_id"], 160)
        number = _number(item["channel_number"], 1, 99999)
        if number in numbers:
            raise ValueError
        numbers.add(number)
        _number(item["expected_height"], 720, 1080)
        hosts.add(checked_url(item["master_url"]).hostname)
        if item["logo"]:
            checked_url(item["logo"])
        elif item["logo"] != "":
            raise ValueError
        rows[slug] = item
    extras = os.getenv("BA_LIVETV_EXTRA_HOSTS", "").strip()
    if extras:
        for host in extras.lower().split(","):
            if not DNS.fullmatch(host.strip()):
                raise ValueError
            hosts.add(host.strip())
    if len(hosts) > 128:
        raise ValueError
    token = hashlib.sha256(
        json.dumps([data, sorted(hosts)], sort_keys=True).encode()
    ).hexdigest()
    return rows, frozenset(hosts), token


def load_channels(path):
    rows, _, _ = catalogue(path)
    return {slug: row["master_url"] for slug, row in rows.items()}


def resolution(body):
    attrs = next(attributes(line.split(":", 1)[1]) for line in body.decode().splitlines()
                 if line.startswith("#EXT-X-STREAM-INF:"))
    width, height = map(int, attrs["RESOLUTION"].split("x"))
    return width, height


class MasterCache:
    def __init__(
        self,
        channels,
        fetcher=fetch_master,
        clock=time.monotonic,
        cache=CACHE_SECONDS,
        stale=STALE_SECONDS,
        observe=None,
    ):
        self.observe = observe
        self.ttl = cache
        self.stale = stale
        self.channels = channels
        self.fetcher = fetcher
        self.clock = clock
        self.entries = {}
        self.locks = {slug: threading.Lock() for slug in channels}

    def get(self, slug):
        if slug not in self.channels:
            raise KeyError(slug)
        with self.locks[slug]:
            cached = self.entries.get(slug)
            if cached and self.clock() - cached[0] < self.ttl:
                return cached[1]
            try:
                body = self.fetcher(self.channels[slug])
                # The injected fetcher must obey the same output contract.
                if not body.startswith(b"#EXTM3U") or len(body) > MAX_BYTES:
                    raise InvalidMaster("invalid selected master")
                self.entries[slug] = (self.clock(), body)
                if self.observe:
                    expected = getattr(self.observe, "expected", None)
                    if isinstance(expected, dict):
                        try:
                            matches = resolution(body)[1] == expected.get(slug)
                        except (KeyError, StopIteration, TypeError, ValueError):
                            matches = False
                        self.observe(slug, matches)
                    else:
                        self.observe(slug, True)
                return body
            except Exception as exc:
                if self.observe:
                    self.observe(slug, False)
                if cached and self.clock() - cached[0] <= self.stale:
                    LOG.warning(
                        "upstream unavailable for %s; using bounded stale master (%s)",
                        slug,
                        type(exc).__name__,
                    )
                    return cached[1]
                LOG.warning(
                    "upstream unavailable for %s (%s)", slug, type(exc).__name__
                )
                raise


def make_handler(cache, playlist=None, valid=lambda: True):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            # Log no requested URLs/query strings or upstream credentials.
            pass

        def do_GET(self):
            self.respond(False)

        def do_HEAD(self):
            self.respond(True)

        def respond(self, head):
            code, body, mime = 404, b"not found\n", "text/plain"
            if valid():
                if self.path == "/health":
                    code, body = 200, b"ok\n"
                elif self.path == "/channels.m3u" and playlist:
                    code, body, mime = 200, playlist, "audio/x-mpegurl"
                else:
                    match = re.fullmatch(r"/channels/([a-z0-9-]+)\.m3u8", self.path)
                    if match and match.group(1) in cache.channels:
                        try:
                            body = cache.get(match.group(1))
                            code, mime = 200, "application/vnd.apple.mpegurl"
                        except Exception:
                            code, body = 502, b"upstream playlist unavailable\n"
            if code == 200 and not valid():
                code, body, mime = 503, b"unavailable\n", "text/plain"
            self.send_response(code)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if not head:
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

    return Handler


def endpoint():
    host = os.environ.get("BA_LIVETV_BIND", "livetv-hd").lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,61}[a-z0-9]", host):
        ip = ipaddress.IPv4Address(host)
        if not any(ip in net for net in PRIVATE):
            raise ValueError
    return host, _number(int(os.environ.get("BA_LIVETV_PORT", "8080")), 1024, 65535)


def m3u(rows, selected):
    host, port = endpoint()
    lines = ["#EXTM3U"]
    for row in sorted(
        (rows[slug] for slug in selected), key=lambda r: r["channel_number"]
    ):
        number = row["channel_number"]
        logo = row["logo"]
        logo_attr = f' tvg-logo="{logo}"' if logo and "?" not in logo else ""
        lines.append(
            f'#EXTINF:-1 tvg-id="{row["epg_id"]}" tvg-name="{row["name"]}" tvg-chno="{number}"{logo_attr},{row["name"]}'
        )
        lines.append(f"http://{host}:{port}/channels/{row['slug']}.m3u8")
    return ("\n".join(lines) + "\n").encode()


def _cfg(ops):
    return ops.get(KEY, DEFAULTS)


def _host_enabled():
    return os.environ.get("BA_LIVETV") == "1"


def _overview(ops, preview=False):
    cfg = _cfg(ops)
    beat = ops.get(BEAT, {})
    result = {k: cfg[k] for k in ("enabled", "revision", "cache", "stale", "timeout")}
    result.update(
        hostEnabled=_host_enabled(),
        streamFailures71=ops.get("services71.livetv26.streams", {}).get("count", 0),
        ready=False,
        approved=False,
        rows=[],
        online=False,
        worker="off",
        count=0,
    )
    if result["hostEnabled"] and 0 <= time.time() - beat.get("at", 0) < 60:
        result["worker"] = beat.get("state", "off")
    try:
        rows, hosts, token = catalogue()
        host, port = endpoint()
    except Exception:
        if preview:
            raise ValueError
        return result
    result.update(
        ready=True,
        approved=token == cfg["source"],
        online=bool(
            cfg["enabled"]
            and token == cfg["source"]
            and result["worker"] == "online"
            and beat.get("revision") == cfg["revision"]
        ),
        count=len(hosts),
        playlist=f"http://{host}:{port}/channels.m3u",
    )
    if preview:
        result["ticket"] = token
    for slug, row in sorted(rows.items(), key=lambda entry: entry[1]["channel_number"]):
        display = {
            field: row[field]
            for field in ("name", "slug", "epg_id", "expected_height", "channel_number")
        }
        display["selected"] = slug in cfg["selected"] if cfg["source"] else True
        result["rows"].append(display)
    return result


def _change(ops, action, p):
    rev = _number(p["revision"], 0, 2**62)
    cfg = dict(_cfg(ops))
    if action == "disable":
        if set(p) != {"revision"}:
            raise ValueError
        cfg["enabled"] = False
    else:
        fields = {"revision", "enabled", "selected", "cache", "timeout", "stale"}
        if action == "apply":
            fields.add("ticket")
        if (
            set(p) != fields
            or type(p["enabled"]) is not bool
            or (p["enabled"] and not _host_enabled())
        ):
            raise ValueError
        rows, _, token = catalogue()
        if token != (p["ticket"] if action == "apply" else cfg["source"]):
            raise ValueError
        selected = p["selected"]
        if (
            not isinstance(selected, list)
            or not selected
            or len(selected) > len(rows)
            or len(set(selected)) != len(selected)
            or not all(k in rows for k in selected)
        ):
            raise ValueError
        cache = _number(p["cache"], 5, 300)
        stale = _number(p["stale"], 0, 900)
        if stale and stale < cache:
            raise ValueError
        cfg.update(
            source=token,
            selected=selected,
            enabled=p["enabled"],
            cache=cache,
            stale=stale,
            timeout=_number(p["timeout"], 2, 30),
        )
    with ops.transaction() as con:
        if cfg["revision"] != rev or ops.get(KEY, DEFAULTS, con)["revision"] != rev:
            raise ValueError
        from services71 import reconcile_streams
        reconcile_streams(ops, con, ops.get(KEY, DEFAULTS, con), cfg)
        cfg["revision"] = rev + 1
        ops.put(KEY, cfg, con)
        ops.log(con, "livetv26", str(rev + 1), action, "done")
    return _overview(ops)


def _check(ops, p):
    if (
        not _host_enabled()
        or set(p) != {"revision", "slug"}
        or not CHECK_LOCK.acquire(False)
    ):
        raise ValueError
    try:
        cfg = _cfg(ops)
        rows, allowed, token = catalogue()
        slug = p["slug"]
        if (
            not cfg["enabled"]
            or token != cfg["source"]
            or slug not in cfg["selected"]
            or _number(p["revision"], 1, 2**62) != cfg["revision"]
        ):
            raise ValueError
        row = rows[slug]
        from services71 import StreamChecks
        observe = StreamChecks(ops, revision=cfg["revision"], channels=rows)
        try:
            body = fetch_master(row["master_url"], allowed, cfg["timeout"])
            width, height = resolution(body)
        except Exception:
            observe(slug, False)
            raise
        observe(slug, height == row["expected_height"])
        return dict(
            width=width, height=height, matches=height == row["expected_height"]
        )
    finally:
        CHECK_LOCK.release()


def handle(action, payload, ops):
    """Only channel IDs, bounded preferences and an immutable catalogue ticket."""
    try:
        if isinstance(payload, dict):
            if action in ("status", "preview") and not payload:
                return _overview(ops, action == "preview")
            if action in ("apply", "configure", "disable"):
                return _change(ops, action, payload)
            if action == "check":
                return _check(ops, payload)
    except Exception:
        pass
    if action == "check":
        raise ValueError(
            "HD-Prüfung fehlgeschlagen. Freigabe, Erreichbarkeit und erlaubte CDN-Hosts prüfen."
        )
    raise ValueError(
        "LiveTV-Einstellungen oder Senderliste prüfen und die Vorschau neu laden."
    )


class PrivateServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 8
    timeout = 0.5

    def __init__(self, *args):
        self.slots = threading.BoundedSemaphore(8)
        super().__init__(*args)

    def server_bind(self):
        # No reverse DNS request for the private Docker address.
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def verify_request(self, request, client_address):
        return any(ipaddress.IPv4Address(client_address[0]) in net for net in PRIVATE)

    def process_request(self, request, client_address):
        if not self.slots.acquire(False):
            self.shutdown_request(request)
            return
        try:
            request.settimeout(8)
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, *args):
        try:
            super().process_request_thread(*args)
        finally:
            self.slots.release()

    def handle_error(self, *_):
        LOG.warning("LiveTV-Anfrage abgebrochen")


def listener(ops, cfg):
    if not _host_enabled() or not cfg["enabled"]:
        raise ValueError
    rows, allowed, token = catalogue()
    if token != cfg["source"]:
        raise ValueError
    host, port = endpoint()
    bind = addresses(host, private=True)[0]
    cache = MasterCache(
        {slug: rows[slug]["master_url"] for slug in cfg["selected"]},
        fetcher=lambda url: fetch_master(url, allowed, cfg["timeout"]),
        cache=cfg["cache"],
        stale=cfg["stale"],
    )
    active = threading.Event()
    active.set()

    def valid():
        return active.is_set() and _cfg(ops)["revision"] == cfg["revision"]

    from services71 import StreamChecks
    cache.observe = StreamChecks(ops, valid, cfg["revision"], channels=rows)
    server = PrivateServer(
        (bind, port), make_handler(cache, m3u(rows, cfg["selected"]), valid)
    )
    server.active = active
    return server


def healthy(ops, pid):
    beat = ops.get(BEAT, {})
    return bool(
        pid
        and beat.get("pid") == pid
        and 0 <= time.time() - beat.get("at", 0) < 60
        and beat.get("state") in ("online", "paused")
    )


def run(ops, stop):
    from services71 import reconcile_streams
    with ops.transaction() as con:
        cfg = ops.get(KEY, DEFAULTS, con)
        reconcile_streams(ops, con, cfg, cfg)
    server = None
    last = None
    next_scan = next_beat = next_retry = 0
    state = "paused"

    def close():
        nonlocal server
        if server:
            server.active.clear()
            server.server_close()
            server = None

    try:
        while not stop.is_set():
            now = time.monotonic()
            if now >= next_scan:
                next_scan = now + 2
                cfg = _cfg(ops)
                try:
                    enabled = cfg["enabled"] and _host_enabled()
                    if enabled:
                        info = os.stat(
                            os.environ.get(
                                "BA_LIVETV_CHANNELS", "/livetv/channels.json"
                            ),
                            follow_symlinks=False,
                        )
                        stamp = (
                            info.st_ino,
                            info.st_mtime_ns,
                            info.st_size,
                            info.st_ctime_ns,
                        )
                    else:
                        stamp = None
                    signature = cfg["revision"], stamp
                    if signature != last or state == "blocked" and now >= next_retry:
                        close()
                        last = signature
                        if enabled:
                            server = listener(ops, cfg)
                        state = "online" if server else "paused"
                        next_beat = 0
                        ops.notify(
                            "livetv26.bind",
                            "LiveTV · Quellen und Listener geprüft",
                            "recovered",
                        )
                except Exception:
                    close()
                    if state != "blocked":
                        next_beat = 0
                        ops.notify(
                            "livetv26.bind",
                            "LiveTV · Freigabe, Kanalliste und privates Netz prüfen",
                            "critical",
                        )
                    state = "blocked"
                    next_retry = now + 30
                if now >= next_beat:
                    ops.put(
                        BEAT,
                        dict(
                            pid=os.getpid(),
                            at=time.time(),
                            state=state,
                            revision=cfg["revision"],
                        ),
                    )
                    next_beat = now + 15
            if server:
                server.handle_request()
            else:
                stop.wait(0.5)
    finally:
        close()


if __name__ == "__main__":
    if not _host_enabled():
        raise SystemExit(0)
    from operations22 import Operations

    os.umask(0o077)
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    run(Operations(), stop)
