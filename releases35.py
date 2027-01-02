"""Read-only ntfy sources. Provider URLs, credentials and response sizes stay local to this module."""
from datetime import timezone
from email.utils import parsedate_to_datetime
from fnmatch import fnmatchcase
import hashlib
import http.client
import json
import math
import re
import time
from urllib.parse import parse_qs, quote, urlencode, urlsplit

_HUB = "registry-1.docker.io"
_GHCR = "ghcr.io"
_GITHUB = "api.github.com"
_REGISTRIES = {"docker.io": (_HUB, "auth.docker.io", "registry.docker.io"),
               _GHCR: (_GHCR, _GHCR, _GHCR)}
_ACCEPT = ", ".join(("application/vnd.oci.image.index.v1+json",
                     "application/vnd.docker.distribution.manifest.list.v2+json",
                     "application/vnd.oci.image.manifest.v1+json",
                     "application/vnd.docker.distribution.manifest.v2+json"))
_PAGES = 2
_PER_PAGE = 100
_KEEP = 400
_TAG_PAGE = 500
_TAG_PAGES = 40
_TAG_LIMIT = 10000
_TAG_NAME = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}")
# These two repositories share a published stable release train. Their GHCR
# lists also contain tens of thousands of unrelated per-commit build tags.
_STABLE_PROJECTS = {
    "ghcr.io/immich-app/immich-server": "immich-app/immich",
    "ghcr.io/immich-app/immich-machine-learning": "immich-app/immich",
}
_RELEASE_NUMBER = re.compile(r"v(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}")
_BAD = "Ungültige oder unvollständige Metadaten vom Anbieter."


class ReleaseError(ValueError):
    def __init__(self, message, retry_after=0, *, provider=""):
        self.retry_after = retry_after
        self.provider = provider
        self.github_retry_after = 0
        super().__init__(message)


class GitHubRateLimit(ReleaseError):
    """Only explicit quota responses qualify for a catch-up poll."""


def _require(test, message=_BAD):
    if not test:
        raise ReleaseError(message)


def _hash(*parts):
    return hashlib.sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()


def normalize(kind, target, tag):
    """Return canonical target and tag, including Docker Hub's library namespace."""
    _require(type(target) is str and type(tag) is str and 0 < len(target) <= 255,
             "Ziel und Tag prüfen.")
    if kind in ("github", "tags"):
        _require(re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,37}[a-zA-Z0-9])?/[a-zA-Z0-9_.-]{1,100}", target)
                 and target.split("/")[1] not in (".", ".."),
                 "GitHub-Ziel als Inhaber/Repository ohne URL eingeben.")
        _require(len(tag) <= 128 and tag.isprintable() and not re.search(r"\s|\\|\.\.|//", tag)
                 and tag.count("*") <= 12, "GitHub-Tag oder einfaches Suchmuster wie v2.* verwenden.")
        return target.lower(), tag or "*"
    _require(kind == "image", "Unbekannte Aktualisierungsquelle.")
    if target.startswith(("lscr.io/", "docker.stirlingpdf.com/")):
        from ntfy_host35 import canonical_repository
        target = canonical_repository(target, tag)
        _require(target, "Dieser öffentliche Registry-Pfad ist nicht freigegeben.")
    head, sep, path = target.partition("/")
    if head in _REGISTRIES:
        hub = head
        _require(sep, "Image-Name fehlt.")
    else:
        _require("." not in head and head != "localhost",
                 "Nur öffentliche Images auf Docker Hub oder ghcr.io verwenden.")
        hub, path = "docker.io", target
    if "/" not in path and hub == "docker.io":
        path = "library/" + path
    parts = path.split("/")
    _require(2 <= len(parts) <= 12 and len(path) <= 255 and
             all(re.fullmatch(r"[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*", p) for p in parts),
             "Image-Namen in Kleinbuchstaben ohne Protokoll, Digest und Tag eingeben.")
    _require(_TAG_NAME.fullmatch(tag or "latest"),
             "Genau einen Image-Tag angeben, zum Beispiel latest.")
    return hub + "/" + path, tag or "latest"


def validate(kind, target, tag):
    normalize(kind, target, tag)


def _etag(value):
    return value if type(value) is str and re.fullmatch(r'(?:W/)?"[!#-~]{0,180}"', value) else ""


def _digest(value):
    return type(value) is str and re.fullmatch(r"sha256:[0-9a-f]{64}", value)


def _token(value):
    return type(value) is str and re.fullmatch(r"[-a-zA-Z0-9._~+/=]{1,8192}", value)


def _number(text):
    return int(text) if re.fullmatch(r"[0-9]{1,12}", text or "") else 0


def retry_seconds(headers):
    """Return a bounded provider retry hint in seconds."""
    headers = {str(k).lower(): str(v).strip() for k, v in headers.items()}
    now = time.time()
    value = headers.get("retry-after", "")
    delay = _number(value)
    if value and not delay:
        try:
            stamp = parsedate_to_datetime(value)
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            delay = math.ceil(stamp.timestamp() - now)
        except (ValueError, OverflowError, TypeError, OSError):
            pass
    if headers.get("x-ratelimit-remaining") == "0":
        reset = _number(headers.get("x-ratelimit-reset"))
        delay = max(delay, math.ceil(reset - now) if reset > now else 60)
    window = re.fullmatch(r"0;\s*w=([0-9]{1,12})", headers.get("ratelimit-remaining", ""))
    if window and not delay:
        delay = _number(window[1])
    return min(604800, max(0, delay))


def _json(raw):
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        raise ReleaseError(_BAD) from None


class _Client:
    """One bounded poll, no environment proxy, .netrc, cookies, redirect or link traversal."""

    def __init__(self):
        self.deadline = time.monotonic() + 24
        self.delay = self.interval = 0

    def request(self, method, host, path, *, accept="application/json", token="", etag="", limit=0,
                challenge=False):
        _require(host in (_HUB, _GITHUB, _GHCR, "auth.docker.io") and method in ("HEAD", "GET"))
        if self.delay:
            if host == _GITHUB:
                raise GitHubRateLimit("GitHub bittet um eine Abfragepause.", self.interval, provider="github")
            raise ReleaseError("Anbieter bittet um eine Abfragepause.", self.delay)
        outgoing = {"User-Agent": "Books-and-Audio/ReleaseMonitor", "Accept": accept,
                    "Accept-Encoding": "identity", "Connection": "close"}
        if host == _GITHUB:
            outgoing["X-GitHub-Api-Version"] = "2026-03-10"
        if token:
            _require(_token(token) and host != "auth.docker.io" and not path.startswith("/token?"),
                     "Anmeldeinformationen für Metadaten prüfen.")
            outgoing["Authorization"] = "Bearer " + token
        if _etag(etag):
            outgoing["If-None-Match"] = etag
        conn = None
        try:
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            conn = http.client.HTTPSConnection(host, timeout=min(remaining, 7))
            conn.request(method, path, headers=outgoing)
            with conn.getresponse() as response:
                status = response.status
                headers = {}
                for key, value in response.getheaders():
                    key = key.lower()
                    if key == "link" and key in headers:
                        value = headers[key] + ", " + value
                    headers[key] = value.strip()
                self.delay = retry_seconds(headers)
                self.interval = max(self.interval, self.delay,
                                    min(604800, _number(headers.get("x-poll-interval"))))
                if status == 401 and challenge:
                    return status, headers, b""
                if status == 304 and "If-None-Match" in outgoing:
                    return status, headers, b""
                if status == 429 or status == 403 and self.delay:
                    if host == _GITHUB:
                        raise GitHubRateLimit("Abfragelimit des Anbieters erreicht.",
                                              max(self.interval, self.delay or 60), provider="github")
                    # The six-hour anonymous Docker Hub window does not apply
                    # to GHCR. Respect explicit limits from either registry.
                    fallback = 900 if host == _GHCR else 6 * 3600
                    raise ReleaseError("Abfragelimit des Anbieters erreicht.", max(self.interval, self.delay or fallback))
                if status in (401, 403, 404):
                    raise ReleaseError("Quelle oder Tag nicht verfügbar. Schreibweise und Leserechte prüfen.",
                                       self.delay or (60 if status == 403 else 0))
                if status != 200:
                    raise ReleaseError("Metadatenabfrage fehlgeschlagen (HTTP %d)." % status, self.delay)
                if method == "HEAD":
                    return status, headers, b""
                size = headers.get("content-length")
                _require(headers.get("content-encoding", "identity").lower() == "identity"
                         and (size is None or re.fullmatch(r"[0-9]{1,10}", size) and int(size) <= limit),
                         "Antwort des Anbieters ist zu groß oder nicht lesbar.")
                raw = bytearray()
                while True:
                    if time.monotonic() > self.deadline:
                        raise TimeoutError
                    part = response.read1(min(65536, limit + 1 - len(raw)))
                    if not part:
                        break
                    raw.extend(part)
                    _require(len(raw) <= limit, "Metadaten überschreiten das Größenlimit.")
                _require(not size or int(size) == len(raw))
                return status, headers, bytes(raw)
        except ReleaseError:
            raise
        except (OSError, http.client.HTTPException, ValueError, UnicodeError):
            raise ReleaseError("Metadatenanbieter derzeit nicht erreichbar.", 60) from None
        finally:
            if conn is not None:
                conn.close()


def _event(identifier, title, message):
    return dict(id=identifier, title=title, message=message, priority=3, kind="update")


def _name(text):
    return (type(text) is str and 0 < len(text) <= 255 and text.isprintable()
            and not re.search(r'[\s\\~^:?*\[<>"|]|\.\.|//', text) and not text.startswith("/"))


def _records(data, kind, pattern, prerelease, source):
    _require(type(data) is list and len(data) <= _PER_PAGE)
    rows = []
    for row in data:
        _require(type(row) is dict)
        if kind == "github":
            _require(type(row.get("draft", False)) is bool and type(row.get("prerelease", False)) is bool)
            if row.get("draft"):
                continue
            name, marker = row.get("tag_name"), row.get("id")
            _require(type(marker) is int and 0 < marker < 2**63)
            eligible = prerelease or not row.get("prerelease")
        else:
            name, commit = row.get("name"), row.get("commit")
            _require(type(commit) is dict)
            marker = commit.get("sha")
            _require(type(marker) is str and re.fullmatch(r"[a-fA-F0-9]{40}(?:[a-fA-F0-9]{24})?", marker))
            marker = marker.lower()
            eligible = True
        _require(_name(name))
        rows.append([name, _hash(source, name, marker) if eligible and fnmatchcase(name, pattern) else ""])
    return rows


def _github(client, kind, target, tag, prerelease, old, source, token):
    _require(type(token) is str and (not token or _token(token)), "GitHub-Zugang prüfen.")
    endpoint = "releases" if kind == "github" else "tags"
    previous = old.get("pages", [])
    history = old.get("seen", [])
    _require(type(previous) is list and len(previous) <= _PAGES and (not old or previous)
             and type(history) is list and len(history) <= _KEEP
             and all(type(key) is str and re.fullmatch("[0-9a-f]{64}", key) for key in history))
    for page in previous:
        _require(type(page) is dict and type(page.get("rows")) is list
                 and len(page["rows"]) <= _PER_PAGE and type(page.get("more")) is bool
                 and all(type(r) is list and len(r) == 2 and _name(r[0]) and type(r[1]) is str
                         and (not r[1] or re.fullmatch(r"[0-9a-f]{64}", r[1])) for r in page["rows"]))
    pages, rows = [], []
    for index in range(_PAGES):
        cached = previous[index] if index < len(previous) else {}
        etag = _etag(cached.get("etag"))
        path = f"/repos/{target}/{endpoint}?per_page={_PER_PAGE}&page={index+1}"
        status, headers, raw = client.request("GET", _GITHUB, path, accept="application/vnd.github+json",
                                              token=token, etag=etag, limit=4 * 1024**2)
        if status == 304:
            records, more = cached["rows"], cached["more"]
        else:
            records = _records(_json(raw), kind, tag, prerelease, source)
            # Never follow a Link URL. Increment only the local GitHub path.
            more = bool(re.search(r'\brel\s*=\s*"?next\b', headers.get("link", ""), re.I))
        pages.append(dict(etag=_etag(headers.get("etag")) or (etag if status == 304 else ""),
                          more=more, rows=records))
        rows.extend(records)
        if not more:
            break

    # A deletion at the front of a full window can uncover older records at
    # the end. Do not mistake those for new publications.
    last = len(rows)
    if previous and previous[-1]["more"]:
        known = {name for page in previous for name, _ in page["rows"]}
        edge = max((i for i, (name, _) in enumerate(rows) if name in known), default=-1)
        if edge >= 0:
            last = edge + 1
    selected = {key: name for name, key in rows if key}
    seen = set(history)
    fresh = {key: name for name, key in rows[:last] if key and key not in seen} if old else {}
    new = dict(source=source, pages=pages, seen=list(dict.fromkeys([*selected, *history]))[:_KEEP])
    events = []
    label = "GitHub-Release" if kind == "github" else "Git-Tag"
    for key, name in list(fresh.items())[:5]:
        page = "releases/tag" if kind == "github" else "tree"
        url = f"https://github.com/{target}/{page}/{quote(name, safe='')}"
        events.append(_event(key, label + " · " + target, name + "\n" + url))
    if len(fresh) > 5:
        events.append(_event(_hash(source, sorted(fresh)), "Weitere Aktualisierungen · " + target,
                             f"{len(fresh)-5} weitere Treffer auf https://github.com/{target}/{endpoint}"))
    latest = next(iter(selected.values()), "")
    summary = ("Ausgangsstand gespeichert" if not old else "Keine Änderung" if not fresh
               else f"{len(fresh)} Aktualisierungen")
    if pages[-1]["more"]:
        summary += f" · erste {_PAGES * _PER_PAGE} Einträge geprüft"
    return new, events, dict(summary=summary, latest=latest, count=len(selected),
                             changed=len(fresh), initial=not old, truncated=pages[-1]["more"])



class _Registry:
    """Only public, repository-scoped bearer access. No URLs from authentication challenges."""
    def __init__(self, client, target):
        self.client = client
        hub, self.repo = target.split("/", 1)
        self.host, self.auth, self.service = _REGISTRIES[hub]
        self.token = ""

    def request(self, method, path, **options):
        response = self.client.request(method, self.host, path, token=self.token,
                                       challenge=not self.token, **options)
        if response[0] == 401:
            query = urlencode({"service": self.service, "scope": f"repository:{self.repo}:pull"})
            raw = self.client.request("GET", self.auth, "/token?" + query, limit=32768)[2]
            payload = _json(raw)
            _require(type(payload) is dict)
            self.token = payload.get("token") or payload.get("access_token")
            _require(_token(self.token), "Öffentlicher Registry-Zugang nicht verfügbar.")
            response = self.client.request(method, self.host, path, token=self.token, **options)
        return response

    def manifest(self, ref, *, etag="", metadata=False):
        method = "GET" if metadata else "HEAD"
        path = f"/v2/{self.repo}/manifests/{ref}"
        status, headers, body = self.request(method, path, etag=etag, accept=_ACCEPT, limit=1024**2)
        current_etag = _etag(headers.get("etag"))
        if status == 304:
            return "", current_etag or etag, None
        digest = headers.get("docker-content-digest")
        _require(_digest(digest), "Die Registry liefert keinen gültigen Manifest-Digest.")
        if not metadata:
            return digest, current_etag, None
        _require(digest == "sha256:" + hashlib.sha256(body).hexdigest()
                 and (not _digest(ref) or ref == digest), "Registry-Manifest und Digest widersprechen sich.")
        manifest = _json(body)
        _require(type(manifest) is dict and manifest.get("schemaVersion") == 2)
        return digest, current_etag, manifest


def version_tag(tag):
    """Return the numeric version, literal prefix and suffix of a fixed stable tag."""
    if not isinstance(tag, str) or not _TAG_NAME.fullmatch(tag):
        return None
    match = re.fullmatch(r"(v?)([0-9]+(?:\.[0-9]+){1,3})(-[a-zA-Z][a-zA-Z0-9_.-]*)?", tag)
    if not match or re.search(r"alpha|beta|rc|dev|nightly", tag, re.I):
        return None
    return tuple(map(int, match[2].split("."))), match[1], match[3] or ""


def _next_size(header, host, path, cursor, size):
    """Validate the OCI next page. Never send a request to a URL supplied by the registry."""
    error = "Registry meldet einen ungültigen Seitenwechsel. Tag-Liste unvollständig."
    _require(len(header) <= 1024, error)
    match = re.fullmatch(r'<([^<>\s]+)>\s*;\s*rel\s*=\s*(?:"next"|next)', header, re.I)
    _require(match, error)
    try:
        url = urlsplit(match[1])
        params = parse_qs(url.query, strict_parsing=True, keep_blank_values=True, max_num_fields=2)
    except ValueError:
        raise ReleaseError(error) from None
    _require(((url.scheme == "https" and url.netloc == host) or (not url.scheme and not url.netloc))
             and url.path in ("", path) and not url.fragment and set(params) <= {"last", "n"}
             and params.get("last") == [cursor], error)
    requested = params.get("n", [str(size)])
    _require(len(requested) == 1 and 0 < _number(requested[0]) <= _TAG_PAGE, error)
    return int(requested[0])


def _all_tags(registry):
    path = f"/v2/{registry.repo}/tags/list"
    seen = set()
    cursor, size = "", _TAG_PAGE
    incomplete = "Die Registry liefert keine vollständige, eindeutige Tag-Liste."
    limit = "Die Tag-Liste überschreitet das Prüflimit. Keine neue Version ermittelt."
    for _ in range(_TAG_PAGES):
        query = {"n": size}
        if cursor:
            query["last"] = cursor
        _, headers, raw = registry.request("GET", path + "?" + urlencode(query), limit=128 * 1024)
        data = _json(raw)
        _require(type(data) is dict and data.get("name") == registry.repo and "tags" in data, incomplete)
        page = data["tags"]
        _require(type(page) is list and len(page) <= size, incomplete)
        for item in page:
            _require(type(item) is str and _TAG_NAME.fullmatch(item) and item not in seen, incomplete)
            seen.add(item)
            _require(len(seen) <= _TAG_LIMIT, limit)
        if "link" in headers:
            _require(page, incomplete)
            size = _next_size(headers["link"], registry.host, path, page[-1], size)
        elif len(page) < size:
            return seen
        # Older OCI servers omit Link even on full pages. Probe the next window
        # using only the verified tag at the boundary, never the remote URL.
        cursor = page[-1]
    raise ReleaseError(limit)


def stable_project(target, tag):
    """Only explicitly mapped, exact release tags may use the publisher shortcut."""
    return _STABLE_PROJECTS.get(target, "") if _RELEASE_NUMBER.fullmatch(tag) else ""


def _published_tag(client, project, pinned):
    # Separate provider limits and credentials, but share the poll's deadline.
    github = _Client()
    github.deadline = client.deadline
    try:
        _, _, raw = github.request("GET", _GITHUB, f"/repos/{project}/releases/latest",
                                   accept="application/vnd.github+json", limit=1024**2)
        row = _json(raw)
        tag = row.get("tag_name") if type(row) is dict else None
        _require(type(tag) is str and _TAG_NAME.fullmatch(tag) and _RELEASE_NUMBER.fullmatch(tag)
                 and row.get("draft") is False and row.get("prerelease") is False
                 and row.get("html_url") == f"https://github.com/{project}/releases/tag/{tag}"
                 and type(row.get("id")) is int and 0 < row["id"] < 2**63
                 and version_tag(tag)[0] >= pinned[0],
                 "Stabile Projektversion fehlt oder passt nicht zum installierten Image.")
        return tag, github.interval
    except ReleaseError as exc:
        exc.provider = "github"
        exc.retry_after = max(exc.retry_after, github.interval)
        raise


def stable(target, tag, previous, *, published=None):
    """Track only higher releases within the configured tag's prefix and packaging variant."""
    target, tag = normalize("image", target, tag)
    pinned = version_tag(tag)
    _require(pinned, "Für den Versionsvergleich einen stabilen Tag wie v1.2.3-alpine angeben.")
    _require(previous is None or type(previous) is dict, "Gespeicherten Prüfstand prüfen.")
    source = _hash("stable", target, tag)
    old = previous if previous and previous.get("source") == source else {}
    high = old.get("highest") if old else tag

    def rank(candidate):
        parsed = version_tag(candidate)
        if parsed and parsed[1:] == pinned[1:]:
            return parsed[0] + (0,) * (4 - len(parsed[0]))
        return ()

    floor = rank(tag)
    _require(rank(high) >= floor, "Gespeicherten Versionsstand prüfen.")
    client = _Client()
    registry = _Registry(client, target)
    project = stable_project(target, tag)
    proof = {}
    if project:
        # A sibling image in the same inventory pass may already have verified
        # this public release. Never reuse its manifest for another repository.
        candidate = published.get("latest") if published else None
        if (type(candidate) is str and _RELEASE_NUMBER.fullmatch(candidate)
                and published.get("project") == project and _digest(published.get("digest"))
                and rank(candidate) >= rank(high)):
            wait = 0
        else:
            candidate, wait = _published_tag(client, project, pinned)
        try:
            _require(rank(candidate) >= rank(high), "GitHub-Release liegt hinter der zuletzt bestätigten Version.")
            digest, _, _ = registry.manifest(candidate)
        except ReleaseError as exc:
            # The last GitHub request can exhaust its quota even when GHCR then fails.
            exc.github_retry_after = wait
            raise
        proof.update(project=project, digest=digest)
        if wait:
            proof["github_retry_after"] = wait
        tags = {candidate}
    else:
        tags = _all_tags(registry)
    # Registry tag order can be lexical, platform-specific or chronological.
    # Equal numeric versions, e.g. 3.7 and 3.7.0, must not trigger an update.
    latest = max(((rank(item), item) for item in tags), default=((), ""))
    version, name = latest if latest[0] else ((), "")
    newer = version > floor
    changed = version > rank(high)
    events = []
    if changed:
        high = name
        if old:
            events.append(_event(_hash(source, version), "Neue stabile Container-Version",
                                 f"{target}:{tag}\nNeue Version verfügbar · {name}"))
    if newer:
        summary = f"Neuere stabile Version {name} verfügbar"
    elif name:
        summary = "Keine höhere stabile Version"
    else:
        summary = "Keine stabile Version dieser Variante gefunden"
    if not old:
        summary += " · Ausgangsstand gespeichert"
    details = dict(summary=summary, latest=name, newer=newer, changed=len(events),
                   initial=not old, count=len(tags), **proof)
    if client.interval:
        details["retry_after"] = client.interval
    return dict(source=source, highest=high), events, details


def _image(client, target, tag, old, source):
    previous = old.get("digest")
    revision = old.get("revision", 0)
    _require((not old or _digest(previous)) and type(revision) is int and 0 <= revision < 2**63)
    digest, etag, _ = _Registry(client, target).manifest(tag, etag=_etag(old.get("etag")))
    digest = digest or previous
    changed = bool(old and previous != digest)
    new = dict(source=source, digest=digest, etag=etag, revision=revision + int(changed))
    events = []
    if changed:
        key = _hash(source, previous, digest, new["revision"])
        events.append(_event(key, "Container-Image aktualisiert",
                             f"{target}:{tag}\nNeuer Manifest-Digest {digest}"))
    summary = "Ausgangsstand gespeichert" if not old else "Manifest geändert" if changed else "Keine Änderung"
    return new, events, dict(summary=summary, latest=digest, count=1, changed=int(changed), initial=not old)


def poll(kind, target, tag, prerelease, previous, github_token=""):
    """Return a self-contained snapshot, notification candidates and diagnostic metadata."""
    target, tag = normalize(kind, target, tag)
    _require(type(prerelease) is bool, "Vorabversionen ein- oder ausschalten.")
    _require(previous is None or type(previous) is dict, "Gespeicherten Prüfstand prüfen.")
    source = _hash(kind, target, tag, prerelease if kind == "github" else False)
    old = previous if previous and previous.get("source") == source else {}
    client = _Client()
    if kind == "image":
        result = _image(client, target, tag, old, source)
    else:
        try:
            result = _github(client, kind, target, tag, prerelease, old, source, github_token)
        except ReleaseError as exc:
            exc.retry_after = max(exc.retry_after, client.interval)
            raise
    if client.interval:
        result[2]["retry_after"] = client.interval
    return result


def compare_image(target, tag, os_name, architecture, installed_digest="", installed_id="", variant="", *,
                  pin="", cached=None):
    """Optional inventory diagnostic. Only OCI manifest JSON, no config, layers, or Docker socket."""
    _require(not pin or (not tag and _digest(pin)), "Digest ohne Tag prüfen.")
    target, tag = normalize("image", target, tag)
    _require(all(type(v) is str and re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,31}", v)
                 for v in (os_name, architecture, *([variant] if variant != "" else []))),
             "Betriebssystem, Architektur und Variante prüfen.")
    _require(type(installed_digest) is str and type(installed_id) is str)
    known = installed_digest.split(",") if installed_digest else []
    _require(len(known) <= 16 and (known or installed_id) and all(_digest(d) for d in known)
             and (not installed_id or _digest(installed_id)), "Installierten Digest oder Image-ID angeben.")
    client = _Client()
    registry = _Registry(client, target)
    _require(not pin or pin in known, "Installierter Digest fehlt.")
    if cached and all(_digest(cached.get(k)) for k in ("digest", "platform_digest", "config_id")):
        # The inventory worker keys these verified manifests by full reference
        # and platform. Unchanged immutable content needs only a HEAD request.
        remote, _, _ = registry.manifest(pin or tag)
        if remote == cached["digest"] and (not pin or remote == pin):
            platform_digest, config_id = cached["platform_digest"], cached["config_id"]
            changed = installed_id != config_id if installed_id else not {remote, platform_digest}.intersection(known)
            return dict(changed=changed, digest=remote, platform_digest=platform_digest, config_id=config_id,
                        retry_after=client.interval)
    remote, _, data = registry.manifest(pin or tag, metadata=True)
    platform_digest = remote
    if "manifests" in data:
        _require(type(data["manifests"]) is list and len(data["manifests"]) <= 512)
        matches = []
        for child in data["manifests"]:
            _require(type(child) is dict)
            platform = child.get("platform") or {}
            _require(type(platform) is dict)
            if (platform.get("os") == os_name and platform.get("architecture") == architecture
                    and (not variant or platform.get("variant") == variant)):
                matches.append(child.get("digest"))
        _require(len(matches) == 1 and _digest(matches[0]),
                 "Plattform im Registry-Index fehlt oder ist nicht eindeutig.")
        platform_digest, _, data = registry.manifest(matches[0], metadata=True)
    config = data.get("config")
    _require(type(config) is dict and _digest(config.get("digest")))
    changed = installed_id != config["digest"] if installed_id else not {remote, platform_digest}.intersection(known)
    return dict(changed=changed, digest=remote, platform_digest=platform_digest, config_id=config["digest"],
                retry_after=client.interval)

