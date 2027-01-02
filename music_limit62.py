"""Cross-process pacing for public MusicBrainz and the Jellyfin observer."""
import contextlib
import fcntl
import json
import math
import os
from email.utils import parsedate_to_datetime
from pathlib import Path
import tempfile
import threading
import time
from urllib.parse import urlsplit


class Pending(OSError):
    """Temporary backpressure, never a negative catalog match."""


_local = {}
_mutex = threading.Lock()


def applies(url):
    u = urlsplit(url)
    return u.hostname == "musicbrainz.org" and u.path.startswith("/ws/2/")


@contextlib.contextmanager
def _state():
    # Keep one lock across atomic replacements, release it before network access.
    root = os.getenv("BA22_ROOT")
    if not root:
        with _mutex:
            yield _local
        return
    path = Path(root) / "musicbrainz62.json"
    with os.fdopen(os.open(path.with_suffix(".lock"), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "rb+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            with path.open() as stream:
                info = json.loads(stream.read(2048))
            if type(info) is not dict or not all(type(v) in (float, int) and math.isfinite(v) for v in info.values()):
                raise ValueError
        except FileNotFoundError:
            info = {}
        except (ValueError, OverflowError) as err:
            raise Pending("MusicBrainz-Wartezeiten prüfen") from err
        old = info.copy()
        yield info
        if info != old:
            with tempfile.NamedTemporaryFile(dir=root, mode="w", delete=False) as tmp:
                try:
                    json.dump(info, tmp, allow_nan=False)
                    tmp.flush()
                    os.replace(tmp.name, path)
                finally:
                    Path(tmp.name).unlink(missing_ok=True)


def before(url):
    if not applies(url):
        return
    for attempt in range(2):
        with _state() as state:
            now = time.time()
            wait = max(state.get("pause", 0), state.get("next", 0)) - now
            if wait <= 0:
                state["next"] = now + 1.15
                return
        if wait > 1.2 or attempt:
            raise Pending("MusicBrainz vorübergehend ausgelastet, später erneut prüfen")
        time.sleep(wait + .002)


def response(url, code, headers):
    if not applies(url):
        return
    with _state() as state:
        now = time.time()
        if code in (429, 503):
            failures = min(7, state.get("failures", 0) + 1)
            retry = now + min(1800, 30 * 2 ** (failures-1))
            try:
                value = (headers or {}).get("Retry-After", "").strip()
                if value:
                    retry = max(retry, now + int(value) if value.isdecimal() and len(value)<12
                                else parsedate_to_datetime(value).timestamp())
            except (TypeError, ValueError, OverflowError, OSError):
                pass
            state.update(failures=failures, pause=max(state.get("pause", 0), retry), limited=now)
        elif code in (200, 404) and state.get("pause", 0) <= now:
            state["failures"] = 0


def status():
    with _state() as state:
        return int(math.ceil(state.get("pause", 0)))


def observe(ops, host):
    """The report never participates in execution approval."""
    now = int(ops.clock())
    previous = ops.get("media62", {})
    if 0 <= now-previous.get("at", 0) < 110:
        return
    data = host({"op": "media62"})
    if not data or not valid(data, now) or previous.get("at", 0) >= data["at"]:
        return
    if data["recent"] and 0 <= now-data["last"] < 300:
        with _state() as state:
            # Base the pause on the original event, not the current poll.
            delay = 300 if data["recent"] >= 3 else 90
            state["pause"] = max(state.get("pause", 0), data["last"]+delay)
    ops.put("media62", data)
    seen = {f["key"] for f in previous.get("files", [])}
    new = sum(f["key"] not in seen and f["at"] > previous.get("at", now)
              for f in data["files"])
    if new:
        ops.notify("media62."+str(data["at"]), f"Jellyfin meldet {new} neue Mediendatei(en) zur Prüfung im Nachtlauf.", "info")


def valid(d, now):
    if type(d) is not dict or set(d) != {"at","partial","limits","recent","last","total","files"}:
        return False
    if not all(type(d[k]) is int and 0 <= d[k] for k in ("at","limits","recent","last","total")):
        return False
    if not (now-360 <= d["at"] <= now+10 and d["last"] <= d["at"] and d["recent"] <= d["limits"] <= 8192
            and type(d["partial"]) is bool and type(d["files"]) is list and d["total"] <= 8192
            and len(d["files"]) == min(d["total"],100)):
        return False
    for row in d["files"]:
        if not (type(row) is dict and set(row) == {"key","name","reason","at","count"}
                and type(row["key"]) is str and len(row["key"]) == 24
                and all(c in "0123456789abcdef" for c in row["key"])
                and type(row["name"]) is str and 0 < len(row["name"]) <= 160
                and row["name"].isprintable() and "/" not in row["name"] and "\\" not in row["name"]
                and row["reason"] in ("probe","invalid","truncated")
                and type(row["at"]) is int and d["at"]-86400 < row["at"] <= d["at"]
                and type(row["count"]) is int and 1 <= row["count"] <= 8192):
            return False
    return True


def view(ops):
    try:
        until = status()
    except OSError:
        until = None
    d = ops.get("media62", {})
    return dict(d, pause=until, stale=not valid(d, int(ops.clock())))
