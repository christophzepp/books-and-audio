"""Official Hibiscus Server application releases, independent of container builds."""
import http.client
import re
import time
from html.parser import HTMLParser

from releases35 import ReleaseError, _event, _hash, retry_seconds


HOST = "www.willuhn.de"
IMAGE = "ghcr.io/volschin/hibiscus-server"
_BASE = "/products/hibiscus-server/"
_PAGE = _BASE + "download.php"
_VERSION = r"(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}"
REFERENCE = re.compile(_VERSION + r"@sha256:[a-f0-9]{64}")
_ARCHIVE = re.compile(r"releases/hibiscus-server-(" + _VERSION + r")\.zip")
_INVALID = "Hibiscus Server · Keine eindeutige stabile Version mit passender Prüfsummenangabe."


def _rank(value):
    if type(value) is not str or not re.fullmatch(_VERSION, value):
        raise ReleaseError("Hibiscus Server · Stabile Versionsnummer prüfen.")
    return tuple(map(int, value.split(".")))


class _ReleasePage(HTMLParser):
    """Only pair the stable archive with a checksum link from its own table row."""

    def __init__(self):
        super().__init__()
        self.links = None
        self.version = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.links = []
        if tag == "a" and self.links is not None:
            self.links.extend(value for key, value in attrs if key == "href" and value)

    def handle_endtag(self, tag):
        if tag != "tr" or self.links is None:
            return
        for href in self.links:
            match = _ARCHIVE.fullmatch(href)
            if match:
                if self.version or self.links.count(href + ".SHA-256") != 1:
                    raise ReleaseError(_INVALID)
                self.version = match[1]
        self.links = None


def _read(deadline, version=None):
    # Never follow links, accept caller URLs or reuse any authenticated clients.
    path, limit = _PAGE, 128 * 1024
    if version is not None:
        _rank(version)
        path, limit = _BASE + "releases/hibiscus-server-" + version + ".zip.SHA-256", 512
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ReleaseError("Hibiscus Server · Zeitlimit der Versionsprüfung erreicht.", 60)
    conn = None
    try:
        conn = http.client.HTTPSConnection(HOST, timeout=min(remaining, 7))
        conn.request("GET", path, headers={"User-Agent": "Books-and-Audio/ReleaseMonitor",
                                           "Accept-Encoding": "identity", "Connection": "close"})
        with conn.getresponse() as reply:
            headers = {k.lower(): v.strip() for k, v in reply.getheaders()}
            retry = retry_seconds(headers)
            if reply.status != 200 or retry:
                raise ReleaseError(f"Hibiscus Server · Herstellerabfrage zurückgestellt (HTTP {reply.status}).",
                                   retry or (3600 if reply.status == 429 else 60))
            length = headers.get("content-length")
            if (headers.get("content-encoding", "identity").lower() != "identity" or
                    length is not None and (not re.fullmatch("[0-9]{1,9}", length) or int(length) > limit)):
                raise ReleaseError(_INVALID)
            data = bytearray()
            while True:
                part = reply.read1(min(16384, limit + 1 - len(data)))
                if time.monotonic() > deadline:
                    raise TimeoutError
                if not part:
                    break
                data.extend(part)
                if len(data) > limit:
                    raise ReleaseError(_INVALID)
            if not data or length is not None and int(length) != len(data):
                raise ReleaseError(_INVALID)
            return bytes(data)
    except ReleaseError:
        raise
    except (OSError, ValueError, http.client.HTTPException) as exc:
        raise ReleaseError("Hibiscus Server · Herstellerseite derzeit nicht erreichbar.", 60) from exc
    finally:
        if conn is not None:
            conn.close()


def stable(tag, previous):
    """Match releases35.stable's contract. The checksum describes only the vendor ZIP."""
    installed = _rank(tag)
    if previous is not None and type(previous) is not dict:
        raise ReleaseError("Hibiscus Server · Gespeicherten Prüfstand prüfen.")
    source = _hash("hibiscus-server", HOST, _PAGE, tag)
    old = previous if previous and previous.get("source") == source else {}
    high = old.get("highest") if old else tag
    if _rank(high) < installed:
        raise ReleaseError(_INVALID)
    deadline = time.monotonic() + 16
    page = _ReleasePage()
    try:
        page.feed(_read(deadline).decode("utf-8"))
        page.close()
    except ReleaseError:
        raise
    except (ValueError, AssertionError, OverflowError):
        raise ReleaseError(_INVALID) from None
    name = page.version
    if not name or _rank(name) < _rank(high):
        raise ReleaseError(_INVALID)
    checksum = _read(deadline, name)
    filename = ("hibiscus-server-" + name + ".zip").encode("ascii")
    match = re.fullmatch(rb"([0-9a-fA-F]{64}) [* ]" + re.escape(filename) + rb"(?:\r?\n)?", checksum)
    if not match:
        raise ReleaseError(_INVALID)
    newer = _rank(name) > installed
    events = []
    if old and _rank(name) > _rank(high):
        events.append(_event(_hash(source, name), "Hibiscus Server · Neue Anwendungsversion",
                             f"Der Hersteller meldet Version {name}.\nhttps://{HOST}{_PAGE}"))
    summary = f"Hibiscus Server · Stabile Anwendungsversion {name} beim Hersteller"
    if not old:
        summary += " · Ausgangsstand gespeichert"
    return dict(source=source, highest=name), events, dict(
        summary=summary, latest=name, newer=newer, changed=len(events), initial=not old,
        count=1, archive_sha256=match[1].decode("ascii").lower())
