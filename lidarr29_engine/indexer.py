"""Authenticated Lidarr-only Newznab search filter. Native Tidarr supplies the NZB."""
import contextlib
import email.utils
import hashlib
import hmac
import http.client
import ipaddress
import json
import math
import os
import re
import sqlite3
import threading
import time
import unicodedata
import xml.etree.ElementTree as ET
from collections import OrderedDict
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from .edition import FixedEditions
from .sab_history import DESCRIPTOR, SAB_PATH, forward_sab, unavailable_ids

NS = "http://www.newzbin.com/DTD/2010/feeds/attributes/"
ET.register_namespace("newznab", NS)
ET.register_namespace("atom", "http://www.w3.org/2005/Atom")
JOB = re.compile(r"tidarr_nzo_([0-9]{1,18})", re.I)
GUID = re.compile(r"([0-9]{1,18})-(hires_lossless|lossless|high|low)")
MAX_RESPONSE = 8 * 1024 * 1024
# The local, non-paginated artist catalogue exceeds the normal 8 MiB cap.
# Keep the smaller bound for all upstream responses and every other endpoint.
MAX_ARTISTS = 32 * 1024 * 1024
MAX_CACHE_BYTES = 16 * 1024 * 1024


class Problem(Exception):
    def __init__(self, status, message, retry=0):
        self.status, self.message, self.retry = status, message, retry
        super().__init__(message)


class Backend:
    def __init__(self, origin, key):
        u = urlsplit(origin)
        if (u.scheme not in ("http", "https") or not u.hostname or u.username is not None
                or u.password is not None or u.path.strip("/") or u.query or u.fragment):
            raise ValueError("Expected a fixed HTTP(S) origin")
        if not isinstance(key, str) or not re.fullmatch(r"[!-~]{8,512}", key):
            raise ValueError("Invalid source credentials")
        self.url = origin.rstrip("/")
        self.parts, self.key = u, key
        self.hold_until = 0
        self.lock = threading.Lock()

    def get(self, path, params=None):
        with self.lock:
            wait = math.ceil(self.hold_until - time.monotonic())
        if wait > 0:
            raise Problem(429, "Upstream rate limited", wait)
        transport = http.client.HTTPSConnection if self.parts.scheme == "https" else http.client.HTTPConnection
        conn = transport(self.parts.hostname, self.parts.port, timeout=8)
        try:
            target = path + ("?" + urlencode(params) if params else "")
            conn.request("GET", target, headers={"X-Api-Key": self.key})
            res = conn.getresponse()
            if res.status == 429:
                header = res.getheader("Retry-After", "")
                try:
                    delay = (int(header) if header.isdecimal() else
                             email.utils.parsedate_to_datetime(header).timestamp() - time.time())
                    wait = max(1, min(math.ceil(delay), 86400))
                except (ValueError, TypeError, OverflowError):
                    wait = 120
                with self.lock:
                    self.hold_until = max(self.hold_until, time.monotonic() + wait)
                raise Problem(429, "Upstream rate limited", max(wait, 1))
            if res.status != 200:
                raise Problem(503, "Upstream request failed")
            limit = MAX_ARTISTS if path == "/api/v1/artist" else MAX_RESPONSE
            data = res.read(limit + 1)
            if len(data) > limit:
                raise Problem(503, "Upstream response exceeded limit")
            if res.length not in (0, None):
                raise Problem(503, "Incomplete upstream response")
            return data
        except (OSError, http.client.HTTPException):
            raise Problem(503, "Upstream unavailable") from None
        finally:
            conn.close()


def canon(value):
    chars = unicodedata.normalize("NFKD", (value or "").casefold().replace("&", " and "))
    return " ".join(re.findall(r"[^\W_]+", "".join(c for c in chars if not unicodedata.combining(c))))


def best_quality(album):
    tags = {str(x).upper() for x in ((album.get("mediaMetadata") or {}).get("tags") or [])}
    tags.add(str(album.get("audioQuality", "")).upper())
    for tag, quality in (("HIRES_LOSSLESS", "hires_lossless"), ("HI_RES_LOSSLESS", "hires_lossless"),
                         ("LOSSLESS", "lossless"), ("HIGH", "high"), ("LOW", "low")):
        if tag in tags:
            return quality
    return None


def forms(text):
    # Older cached Lidarr capabilities use CleanArtistQuery/CleanAlbumQuery.
    # Lidarr strips a leading "The", accents and punctuation including "&".
    if not text:
        return set()
    clean = re.sub(r"^the\s", "", text, flags=re.I)
    clean = re.sub(r"[^\w']+", " ", clean)
    return {canon(text), canon("VA" if text == "Various Artists" else clean)} - {""}


def artist_names(album):
    artists = (album.get("artists") or []) + [album.get("artist") or {}]
    return [a["name"] for a in artists if isinstance(a, dict) and a.get("name")]


def album_matches(album, artist, title, q):
    if any(album.get(key) is False for key in ("allowStreaming", "streamReady")):
        return False
    names = {form for name in artist_names(album) for form in forms(name)}
    raw_title = album.get("title") or ""
    base = canon(raw_title)
    version = canon(album.get("version"))
    modes = album.get("audioModes") or []
    if modes and "STEREO" not in modes and set(modes) <= {"DOLBY_ATMOS", "SONY_360RA"}:
        return False
    if not base or not names or (artist and canon(artist) not in names):
        return False
    alternate = (version and version not in ("explicit", "original", "original version")
                 and not (" " + base + " ").endswith(" " + version + " "))
    titles = forms(raw_title + (" " + album["version"] if alternate else ""))
    query = canon(q)
    if title:
        if canon(title) not in titles:
            return False
        if not artist and query and query not in titles:
            return any(query in (name, name + " " + full, full + " " + name) for name in names for full in titles)
        return True
    if (artist and (not q or query == canon(artist))) or (not artist and query in names):
        qualifier = re.search(r"\b(?:karaoke|tribute to|live (?:at|in concert|from)|instrumental versions?)\b"
                              r"|[(\[]\s*(?:live|instrumental)\s*[)\]]", raw_title, re.I)
        return not alternate and not qualifier
    return any(query in (name + " " + full, full + " " + name) for name in names for full in titles)


NATIVE_TIER = re.compile(r"\b(?:FLAC(?: 24bit)?|AAC-320|MP3-96)(?= \[WEB\]-Tidarr(?: \(\d+ tracks\))?$)", re.I)


def release_identity(title):
    # Lidarr's usenet blacklist is title-based. Keep title, year, explicit flag,
    # source group and track count. Normalize only Tidarr's quality marker.
    normalized, count = NATIVE_TIER.subn("TIDARR-TIER", title or "")
    return " ".join(normalized.casefold().split()) if count else ""


def native_id(row):
    match = JOB.fullmatch(str(row.get("downloadId") or ""))
    return match[1] if match else None


def timestamp(raw):
    return datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()


def evidence_key(ident, quality, artist, album, release):
    return ":".join(map(str, (ident, quality, artist, album, release)))


def occupancy(tracks, aid, artist):
    """Only reuse the decision while edition, recordings and file bindings agree."""
    if not tracks or not isinstance(tracks, list):
        return None
    facts = []
    for row in tracks:
        if (row.get("albumId") != aid or row.get("artistId") != artist or not row.get("id")
                or not row.get("foreignTrackId") or not row.get("foreignRecordingId")
                or type(row.get("trackFileId")) is not int):
            return None
        facts.append([row[k] for k in ("id", "foreignTrackId", "foreignRecordingId", "trackFileId",
                                        "mediumNumber", "trackNumber", "duration", "title")])
    return hashlib.sha256(json.dumps(sorted(facts), separators=(",", ":")).encode()).hexdigest()


class ReviewedOffers:
    """Compare only positively identified catalogue hits with confirmed imports.
    Ambiguous hits must be exhausted on *every* plausible target to be hidden.
    An unscoped search never inherits a rejection from a different target.
    """
    def __init__(self, path, backend):
        self.backend = backend
        self.entries = {}
        if path.is_file():
            data = json.loads(path.read_bytes())
            if (not data or not isinstance(data, dict) or
                    not all(re.fullmatch(r"[0-9]{1,18}:(?:hires_lossless|lossless|high|low):[0-9]+:[0-9]+:[0-9]+", k)
                            and re.fullmatch(r"[0-9a-f]{64}", v) for k, v in data.items())):
                raise ValueError("Invalid reviewed catalogue")
            self.entries = data

    def exhausted(self, ident, quality, target, memo):
        aid = target.album_id
        artist = target.artist_id
        expected = self.entries.get(evidence_key(ident, quality, artist, aid, target.release_id))
        if not expected:
            return False
        if aid not in memo:
            try:
                payload = self.backend.get("/api/v1/track", {"albumId": aid})
                memo[aid] = occupancy(json.loads(payload), aid, artist)
            except (TypeError, ValueError, AttributeError, KeyError, Problem):
                # Defer this specific previously reviewed hit until it can be checked.
                memo[aid] = None
        return memo[aid] is None or expected == memo[aid]


class DownloadGuard:
    """Use current Lidarr queue plus an expiring record of native grabs."""
    def __init__(self, lidarr, cooldown, db_path=None, *, native=None, shadow=False):
        self.lidarr, self.cooldown = lidarr, cooldown
        self.native, self.shadow = native, shadow
        self.lock = threading.Lock()
        self.until = self.last_history = self.blocklist_until = 0
        self.titles = frozenset()
        self.blocked, self.recent = set(), {}
        self.db_path = Path(db_path) if db_path else None
        if self.db_path and not shadow:
            with contextlib.closing(sqlite3.connect(self.db_path)) as db, db:
                db.execute("CREATE TABLE IF NOT EXISTS grabs(album TEXT PRIMARY KEY, grabbed REAL NOT NULL)")
        if self.db_path and self.db_path.is_file():
            with self.readonly() as db:
                self.recent = dict(db.execute("SELECT album, grabbed FROM grabs WHERE grabbed>=?",
                                              (time.time() - cooldown,)))

    def readonly(self):
        return contextlib.closing(sqlite3.connect(self.db_path.resolve().as_uri() + "?mode=ro", uri=True))

    def local_blocks(self):
        root = getattr(self, "music_root", None)
        if not root:
            return set()
        from music_blocks32 import read_index
        try:
            entries = read_index(root, self.lidarr.url)
            return {r["native"] for r in entries.values() if r["native"]}
        except Exception:
            raise Problem(503, "Local release checks unavailable") from None

    def pages(self, path, params):
        size = 250
        for page in range(1, 33):
            result = json.loads(self.lidarr.get("/api/v1/" + path, dict(params, page=page, pageSize=size)))
            rows = result["records"]
            total = int(result["totalRecords"])
            if not isinstance(rows, list) or len(rows) > size:
                raise Problem(503, "Unexpected Lidarr paging response")
            yield rows
            if page * size >= total:
                return
            if len(rows) < size:
                raise Problem(503, "Incomplete Lidarr paging response")
        raise Problem(503, "Lidarr page limit exceeded")

    def blocked_titles(self):
        with self.lock:
            if time.monotonic() >= self.blocklist_until:
                titles = set()
                for page in self.pages("blocklist", {"includeArtist": "false", "sortKey": "date",
                                                      "sortDirection": "descending"}):
                    for row in page:
                        key = release_identity(row.get("sourceTitle"))
                        if key:
                            titles.add(key)
                self.titles = frozenset(titles)
                self.blocklist_until = time.monotonic() + 60
            return self.titles

    def current(self):
        with self.lock:
            if time.monotonic() < self.until:
                return self.blocked
            now = time.time()
            active = set()
            for page in self.pages("queue", {"includeUnknownArtistItems": "true", "includeArtist": "false",
                                             "includeAlbum": "false"}):
                for row in page:
                    album = native_id(row)
                    if album and str(row.get("trackedDownloadState", "")).casefold() not in ("imported", "ignored"):
                        active.add(album)
            recent = {a: t for a, t in self.recent.items() if t > now - self.cooldown}
            updates = {}
            if self.cooldown:
                cutoff = max(now - self.cooldown, self.last_history - 120)
                for page in self.pages("history", {"eventType": 1, "sortKey": "date", "sortDirection": "descending"}):
                    for row in page:
                        grabbed = timestamp(row["date"])
                        album = native_id(row)
                        if album and row.get("eventType") in ("grabbed", 1) and grabbed > now - self.cooldown:
                            updates[album] = max(updates.get(album, 0), grabbed)
                    if not page or timestamp(page[-1]["date"]) <= cutoff:
                        break
            for album, grabbed in updates.items():
                recent[album] = max(recent.get(album, 0), grabbed)
            if self.db_path and not self.shadow:
                with contextlib.closing(sqlite3.connect(self.db_path)) as db, db:
                    db.execute("DELETE FROM grabs WHERE grabbed<=?", (now - self.cooldown,))
                    db.executemany("INSERT INTO grabs VALUES(?,?) ON CONFLICT(album) DO UPDATE SET "
                                   "grabbed=max(grabbed,excluded.grabbed)", updates.items())
            self.recent, self.last_history = recent, now
            self.blocked = active | set(recent)
            self.until = time.monotonic() + 12
            return self.blocked


def xml_bytes(root):
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def matching_targets(album, targets):
    """Require one plausible group, without mixing type and size from different groups."""
    count = album.get("numberOfTracks")
    kind = canon(album.get("type"))
    known_count = type(count) is int and count > 0
    known_kind = kind in ("album", "ep", "single")
    return tuple(t for t in targets if (not known_kind or not t.kind or t.kind == kind)
                 and (not known_count or not t.counts or count in t.counts))


def filter_feed(feed, metadata, params, blocked, native, banned_titles=frozenset(), expected_counts=None, guard=None,
                targets=()):
    root = ET.fromstring(feed)
    channel = root.find("channel")
    if channel is None:
        raise Problem(503, "Invalid Tidarr feed")
    if os.getenv("BA_BOOK30") == "1":
        from booksab30 import owned_ids, shared_state
        blocked = blocked | {job.removeprefix("tidarr_nzo_") for job in owned_ids(shared_state())}
    seen = set()
    kept = []
    memo = {}
    reviewed = getattr(guard, "reviewed", None)
    raw_albums = {str(x.get("id")): x for x in metadata["albums"]["items"] if isinstance(x, dict)}
    allowed_categories = set(params.get("cat", "").split(",")) - {""}
    if params.get("album") and not params.get("artist") and canon(params.get("q")) in ("", canon(params["album"])):
        identities = {canon((a.get("artist") or (a.get("artists") or [{}])[0]).get("name"))
                      for a in raw_albums.values() if album_matches(a, None, params["album"], params.get("q"))}
        if len(identities) > 1:
            raw_albums.clear()
    requested_artist = canon(params.get("artist"))
    if requested_artist:
        exact = {i for i, a in raw_albums.items() if requested_artist in {canon(n) for n in artist_names(a)}}
        if exact:
            raw_albums = {i: raw_albums[i] for i in exact}
        else:
            possible = {canon(n) for a in raw_albums.values() for n in artist_names(a) if requested_artist in forms(n)}
            if len(possible) > 1:
                raw_albums.clear()
    for item in channel.findall("item"):
        channel.remove(item)
        match = GUID.fullmatch(item.findtext("guid", ""))
        enclosure = item.find("enclosure")
        if not match or enclosure is None:
            continue
        ident, quality = match.groups()
        album = raw_albums.get(ident)
        if not album or ident in seen or ident in blocked or quality != best_quality(album):
            continue
        count = album.get("numberOfTracks")
        if expected_counts and type(count) is int and count > 0 and count not in expected_counts:
            continue
        if params.get("year") and str(album.get("releaseDate", ""))[:4] != params["year"]:
            continue
        if not album_matches(album, params.get("artist"), params.get("album"), params.get("q")):
            continue
        # A plain-text query can also match another artist/title split or
        # reversed order. Never apply the local target to such a different hit.
        scoped = tuple(t for t in targets if album_matches(album, t.artist, t.title, None))
        applicable = matching_targets(album, scoped)
        if scoped and not applicable:
            continue
        if applicable and isinstance(reviewed, ReviewedOffers) and all(
                reviewed.exhausted(ident, quality, t, memo) for t in applicable):
            continue
        attrs = {e.get("name"): e.get("value") for e in item.findall(f"{{{NS}}}attr")}
        if allowed_categories and not {"3000", attrs.get("category")} & allowed_categories:
            continue
        # A candidate from a different host/path must never carry the native secret.
        url = urlsplit(enclosure.get("url", ""))
        if ((url.scheme, url.netloc) != (native.parts.scheme, native.parts.netloc) or url.fragment
                or url.path != f"/api/lidarr/download/{ident}/{quality}"
                or parse_qs(url.query) != {"apikey": [native.key]}):
            raise Problem(503, "Unexpected native download URL")
        version = (album.get("version") or "").strip()
        release_title = item.find("title")
        if release_title is None or release_identity(release_title.text) in banned_titles:
            continue
        if version and release_title is not None and canon(version) not in canon(album.get("title")):
            # Preserve the native quality/WEB tokens consumed by Lidarr's parser.
            release_title.text = re.sub(r"(?= (?:\(\d{4}\) |\[EXPLICIT\] |FLAC|AAC-320|MP3-96))",
                                        lambda _: " (" + version + ")", release_title.text or "", count=1)
        if release_identity(release_title.text) in banned_titles:
            continue
        if quality == "hires_lossless":
            # Keep native MAX in GUID/NZB. A catalogue tag is not a guarantee
            # that all tracks are delivered as 24-bit PCM (verified on GASOLINE).
            release_title.text = NATIVE_TIER.sub("FLAC", release_title.text or "")
            desc = item.find("description")
            if desc is not None:
                desc.text = release_title.text
            for attr in item.findall(f"{{{NS}}}attr"):
                if attr.get("name", "").lower() in {"bitrate", "bitdepth", "samplerate"}:
                    item.remove(attr)
        seen.add(ident)
        kept.append((ident, item))
    if guard is not None and kept:
        omitted = unavailable_ids(seen, {"X-Api-Key": native.key}, guard)
        kept = [(ident, item) for ident, item in kept if ident not in omitted]
    offset = int(params.get("offset", 0))
    limit = int(params.get("limit", 100))
    for _, item in kept[offset:offset+limit]:
        channel.append(item)
    marker = channel.find(f"{{{NS}}}response")
    if marker is None:
        marker = ET.SubElement(channel, f"{{{NS}}}response")
    marker.set("offset", str(offset))
    marker.set("total", str(len(kept)))
    return xml_bytes(root)


# Tidarr 1.2.9 api/src/lidarr/utils/lidarr.ts. These are its estimated sizes
# and its release name/ID/download contract. Audio availability comes from TIDAL.
QUALITY = {
    "low": ("MP3-96", "3050", "Other", 2),
    "high": ("AAC-320", "3010", "MP3", 6),
    "lossless": ("FLAC", "3040", "Lossless", 40),
    "hires_lossless": ("FLAC 24bit", "3040", "Lossless", 80),
}
LOWER_WORDS = set("a an and as at but by for in into near nor of on onto or the to with".split())


def display_name(raw):
    words = re.split(r"(\s+)", raw.strip())
    count = 0
    for i, word in enumerate(words):
        if re.fullmatch("[a-zA-Z]+", word):
            lower = word.lower()
            words[i] = lower if count and lower in LOWER_WORDS else lower.capitalize()
            count += 1
    return "".join(words)


def catalog_feed(albums, native):
    root = ET.Element("rss", version="2.0")
    channel = ET.SubElement(root, "channel")
    origin = native.parts.geturl().rstrip("/")
    ET.SubElement(channel, "title").text = "Tidarr"
    ET.SubElement(channel, "link").text = origin + "/api/lidarr"
    ET.SubElement(channel, "description").text = "Tidal Music Indexer"
    for album in albums:
        ident = str(album.get("id") or "")
        quality = best_quality(album)
        if not re.fullmatch("[0-9]{1,18}", ident) or not quality:
            continue
        # Native uses the current date if releaseDate is missing. Request the real
        # feed in that rare case instead of inventing a date at the proxy.
        try:
            released = datetime.fromisoformat(album["releaseDate"].replace("Z", "+00:00"))
        except (KeyError, TypeError, ValueError, AttributeError):
            return None
        if released.tzinfo is None:
            released = released.replace(tzinfo=timezone.utc)
        published = released.astimezone(timezone.utc)
        artist = album.get("artist") or (album.get("artists") or [{}])[0]
        name = artist.get("name") or "Unknown Artist"
        title = album.get("title") or ""
        tracks = album.get("numberOfTracks")
        if not title or (tracks is not None and (type(tracks) is not int or tracks < 0)):
            return None
        tag, cat, label, mb = QUALITY[quality]
        size = str((tracks or 10) * mb * 1024 ** 2)
        prefix = f"{display_name(name)} - {display_name(title)} ({published.year})"
        explicit = "[EXPLICIT]" if album.get("explicit") else ""
        item = ET.SubElement(channel, "item")
        track_suffix = f" ({tracks} tracks)" if tracks else ""
        ET.SubElement(item, "title").text = f"{prefix} {explicit} {tag} [WEB]-Tidarr{track_suffix}"
        ET.SubElement(item, "guid", isPermaLink="false").text = f"{ident}-{quality}"
        ET.SubElement(item, "link").text = origin + "/album/" + ident
        ET.SubElement(item, "comments").text = origin + "/album/" + ident + "#comments"
        ET.SubElement(item, "pubDate").text = email.utils.format_datetime(published, usegmt=True)
        ET.SubElement(item, "category").text = "Audio > " + label
        # The album category certifies a tier, not a concrete sample rate.
        ET.SubElement(item, "description").text = f"{prefix} {explicit} [{tag}]{track_suffix}"
        download = origin + f"/api/lidarr/download/{ident}/{quality}?" + urlencode({"apikey": native.key})
        ET.SubElement(item, "enclosure", url=download, length=size, type="application/x-nzb")
        attributes = {"artist": name, "album": title, "category": cat, "size": size, "year": str(published.year)}
        if tracks:
            attributes["tracks"] = str(tracks)
        if album.get("type"):
            attributes["type"] = album["type"]
        for key, value in attributes.items():
            ET.SubElement(item, f"{{{NS}}}attr", name=key, value=value)
    return xml_bytes(root)


def _hint_key(artist, title, count):
    # Same canonicalization as studiosuche. No artist names, queries,
    # credentials, download URLs or file paths are stored in this database.
    raw = [re.sub(r"^the ", "", canon(n)) for n in (artist, title)] + [count]
    return hashlib.sha256(json.dumps(raw, separators=(",", ":")).encode()).hexdigest()


def _manifest(native, ident, count, country, artist):
    """Fetch a complete authenticated catalogue, never any audio."""
    raw = native.get("/proxy/tidal/v1/albums/" + ident + "/tracks",
                     {"countryCode": country, "offset": 0, "limit": 100})
    blob = json.loads(raw)
    items = blob.get("items")
    if (blob.get("offset") != 0 or blob.get("totalNumberOfItems") != count
            or not isinstance(items, list) or len(items) != count):
        return None
    rows = []
    for t in items:
        if (str((t.get("album") or {}).get("id")) != ident
                or not t.get("title") or not t.get("id")
                or not any(canon(artist) == canon(name) for name in artist_names(t))
                or not all(type(t.get(k)) is int and t[k] > 0
                           for k in ("duration", "trackNumber", "volumeNumber"))):
            return None
        name, version = canon(t["title"]), canon(t.get("version"))
        if version and not name.endswith(" " + version):
            name += " " + version
        rows.append([hashlib.sha256(name.encode()).hexdigest(), t["duration"] * 1000,
                     t["volumeNumber"], t["trackNumber"], best_quality(t), t.get("explicit") is True])
    return rows


def catalogue_for_studio(feed, metadata, native, country, db_path):
    """Enrich only surviving, explicitly requested studio candidates.

    The private state volume is shared with NeutArr and the batch CLI. Never
    issue a request for arbitrary IDs supplied by either client. A provider
    failure leaves the normal feed intact, without certifying a partial album.
    """
    if not db_path or not os.path.isfile(db_path):
        return
    now = time.time()
    with contextlib.closing(sqlite3.connect(db_path, timeout=1)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='studio_hints'").fetchone():
            return
        hints = dict(db.execute("SELECT signature,kind FROM studio_hints WHERE expires>?", (now,)))
        if not hints:
            return
        published = {m[1] for item in ET.fromstring(feed).findall("channel/item")
                     if (m := GUID.fullmatch(item.findtext("guid", "")))}
        lookups = 0
        for album in metadata["albums"]["items"]:
            ident = str(album.get("id"))
            count = album.get("numberOfTracks")
            if ident not in published or type(count) is not int or count < 1:
                continue
            artist = (album.get("artist") or (album.get("artists") or [{}])[0]).get("name")
            title = album.get("title")
            if not artist or not title:
                continue
            key = _hint_key(artist, title, count)
            if key not in hints:
                continue
            if db.execute("SELECT 1 FROM studio_catalog WHERE aid=? AND signature=? AND expires>?",
                          (ident, key, now)).fetchone():
                continue
            kind = canon(album.get("type"))
            if kind not in {"album", "ep", "single"}:
                kind = ""
            # Query at most two eligible releases for each actual feed.
            # A bounded lifetime also avoids repeating structured/text lookups.
            manifest = None
            if (count <= 100 and lookups < 2 and kind in ("", hints[key])
                    and not album.get("version")):
                lookups += 1
                try:
                    manifest = _manifest(native, ident, count, country, artist)
                except (Problem, ValueError, KeyError, TypeError, AttributeError):
                    pass
            with db:
                db.execute("INSERT OR REPLACE INTO studio_catalog VALUES(?,?,?,?,?)",
                           (ident, key, kind, json.dumps(manifest), now + (900 if manifest else 180)))


class Search:
    def __init__(self, native, guard, country, editions=None):
        if not re.fullmatch(r"[A-Z]{2}", country):
            raise ValueError("Invalid TIDARR_COUNTRY")
        self.native, self.guard, self.country = native, guard, country
        self.editions = editions
        self.cache, self.inflight, self.lock = OrderedDict(), {}, threading.Lock()
        self.cache_bytes = 0
        self.parallel = threading.BoundedSemaphore(3)
        self.studio_lock = threading.Lock()
        self.studio_db = None

    def catalog(self, query, *, on_request=None):
        # Structured album search and the plain-text fallback share one upstream
        # query. Store catalogue rows independently of temporary download guards.
        cache_key = " ".join(query.casefold().split())
        with self.lock:
            hit = self.cache.get(cache_key)
            if hit and hit[0] > time.monotonic():
                return hit[1:3]
            event = self.inflight.get(cache_key)
            owner = event is None
            if owner:
                event = self.inflight[cache_key] = threading.Event()
        if not owner:
            if not event.wait(20):
                raise Problem(503, "Search pending", 3)
            with self.lock:
                hit = self.cache.get(cache_key)
                if hit and hit[0] > time.monotonic():
                    return hit[1:3]
            raise Problem(503, "Upstream search unavailable", 5)
        try:
            if not self.parallel.acquire(timeout=5):
                raise Problem(503, "Search busy", 3)
            try:
                if on_request:
                    on_request()
                raw = self.native.get("/proxy/tidal/v2/search", {"query": query, "countryCode": self.country,
                                                                    "offset": 0, "limit": 20})
                metadata = json.loads(raw)
                albums = metadata.get("albums", {}).get("items")
                if not isinstance(albums, list) or any(not isinstance(a, dict) for a in albums):
                    raise Problem(503, "Invalid TIDAL album response")
                feed = catalog_feed(albums, self.native)
                if feed is None:
                    feed = self.native.get("/api/lidarr", {"t": "search", "q": query})
                    if not ET.fromstring(feed).findall("channel/item"):
                        raise Problem(503, "Tidarr native metadata unavailable")
            finally:
                self.parallel.release()
            with self.lock:
                size = len(raw) + len(feed)
                old = self.cache.pop(cache_key, None)
                if old:
                    self.cache_bytes -= old[3]
                self.cache[cache_key] = (time.monotonic() + (150 if albums else 60), feed, metadata, size)
                self.cache_bytes += size
                while len(self.cache) > 256 or self.cache_bytes > MAX_CACHE_BYTES:
                    self.cache_bytes -= self.cache.popitem(last=False)[1][3]
            return feed, metadata
        finally:
            with self.lock:
                self.inflight.pop(cache_key).set()

    def run(self, params, *, on_request=None):
        search_type = params.get("t", "search")
        if search_type == "caps":
            caps = ET.fromstring(self.native.get("/api/lidarr", {"t": "caps"}))
            for capability in ("search", "music-search", "audio-search"):
                element = caps.find("searching/" + capability)
                if element is not None:
                    element.set("searchEngine", "raw")
            return xml_bytes(caps)
        if search_type not in ("music", "audio", "search"):
            raise Problem(400, "Unsupported search type")
        for field in ("offset", "limit"):
            if field in params and not re.fullmatch(r"[0-9]{1,6}", params[field]):
                raise Problem(400, "Invalid paging")
        if params.get("year") and not re.fullmatch(r"(?:19|20)\d{2}", params["year"]):
            raise Problem(400, "Invalid year")
        params = dict(params)
        if params.get("artist") and params.get("album"):
            params.pop("q", None)
        if params.get("q") and not params.get("artist") and not params.get("album"):
            # Lidarr appends the publication year to self-titled fallback queries.
            words = params["q"].split()
            n = (len(words)-1)//2
            if (n > 0 and words[:n] == words[n:-1] and re.fullmatch("(?:19|20)[0-9]{2}", words[-1])):
                params["q"] = " ".join(words[:-1])
                params.setdefault("year", words[-1])
        query = params.get("q") or " ".join(params[k] for k in ("artist", "album") if params.get(k))
        if not query.strip():
            # Native health check with one synthetic 'test' item; never query the catalogue.
            return self.native.get("/api/lidarr", {"t": "search"})
        blocked = self.guard.current()
        if isinstance(self.guard, DownloadGuard):
            blocked = blocked | self.guard.local_blocks()
        feed, metadata = self.catalog(query, on_request=on_request)
        targets = ()
        if self.editions and any(album_matches(a, params.get("artist"), params.get("album"), params.get("q"))
                                 for a in metadata["albums"]["items"]):
            targets = self.editions.targets(params)
        filtered = filter_feed(feed, metadata, params, blocked, self.native, self.guard.blocked_titles(),
                               guard=self.guard, targets=targets)
        if self.studio_db:
            with self.studio_lock, contextlib.suppress(sqlite3.Error, ValueError, TypeError,
                                                       KeyError, AttributeError, OSError):
                catalogue_for_studio(filtered, metadata, self.native, self.country, self.studio_db)
        return filtered


def comparison_feed(feed, key):
    """Keep Newznab metadata but never hand out live NZB URLs during a comparison."""
    root = ET.fromstring(feed)
    for node in root.iter():
        if node.tag.rsplit("}", 1)[-1] == "enclosure":
            node.attrib.pop("url", None)
        for field in ("text", "tail"):
            text = getattr(node, field)
            if text and ("/download/" in text or "apikey=" in text or key in text):
                setattr(node, field, None)
        for name, value in list(node.attrib.items()):
            if "/download/" in value or "apikey=" in value or key in value:
                del node.attrib[name]
    return xml_bytes(root)


def scoped_sab(method, query, headers, body, guard, mode):
    """Keep the internal audio relay and the direct listener equally scoped."""
    if os.getenv("BA_BOOK30") != "1":
        return forward_sab(method, query, headers, body, guard=guard)
    from booksab30 import Fault, album_mutex, owned_ids, shared_state, without_books
    if method == "POST":
        markers = DESCRIPTOR.findall(body)
        if len(markers) != 1:
            raise Problem(400, "Invalid Tidarr descriptor")
        album = markers[0][0].decode("ascii")
        try:
            with album_mutex(shared_state(), album):
                if "tidarr_nzo_" + album in owned_ids(shared_state()):
                    raise Problem(409, "Spoken release is reserved")
                return forward_sab(method, query, headers, body, guard=guard)
        except Fault as exc:
            raise Problem(exc.status, "Submission deferred") from None
    code, extra, data = forward_sab(method, query, headers, body, guard=guard)
    if code == 200 and mode in ("history", "queue"):
        page = json.loads(data)
        without_books(page[mode])
        extra["X-BA-Book-Scope"] = "filtered"
        data = json.dumps(page, separators=(",", ":")).encode()
    return code, extra, data


class Handler(BaseHTTPRequestHandler):
    timeout = 15

    def log_message(self, *_args):
        pass  # Standard request logs would contain Newznab API keys.

    def send_error(self, code, message=None, explain=None):
        # Never echo the original request line (it may contain an API key).
        super().send_error(code)

    def do_POST(self):
        self.dispatch()

    def do_GET(self):
        self.dispatch()

    def dispatch(self):
        extra_headers = {}
        observe = None
        try:
            if len(self.path) > 4096:
                raise Problem(414, "Request too long")
            u = urlsplit(self.path)
            if u.scheme or u.netloc or u.fragment or u.path not in ("/api", "/api/lidarr", "/api/lidarr/api", SAB_PATH):
                raise Problem(404, "Unknown endpoint")
            fields = parse_qs(u.query, max_num_fields=32, keep_blank_values=True)
            key = fields.pop("apikey", self.headers.get_all("X-Api-Key") or [])
            if len(key) != 1 or not hmac.compare_digest(key[0].encode(), self.server.access_key):
                raise Problem(401, "Invalid API key")
            if any(len(v) != 1 for v in fields.values()):
                raise Problem(400, "Duplicate parameters")
            if self.server.shadow and self.command != "GET":
                raise Problem(403, "Comparison is read-only")
            if self.command == "GET" and ("Transfer-Encoding" in self.headers
                    or (self.headers.get_all("Content-Length") or ["0"]) != ["0"]):
                raise Problem(400, "Unexpected request body")
            if u.path == SAB_PATH:
                request_body = b""
                if self.command == "POST":
                    lengths = self.headers.get_all("Content-Length") or []
                    if self.headers.get("Transfer-Encoding") or len(lengths) != 1 or not lengths[0].isdecimal():
                        raise Problem(411, "Content-Length required")
                    length = int(lengths[0])
                    if length > 2 * 1024 * 1024:
                        raise Problem(413, "NZB upload exceeded limit")
                    self.connection.settimeout(12)
                    request_body = self.rfile.read(length)
                    if len(request_body) != length:
                        raise Problem(400, "Incomplete NZB upload")
                code, extra_headers, body = scoped_sab(self.command, u.query, self.headers, request_body,
                                                      self.server.search.guard, fields.get("mode", [""])[0].lower())
                lowered = {k.lower(): v for k, v in extra_headers.items()}
                mime = lowered.pop("content-type", "application/json")
                retry = lowered.pop("retry-after", 0)
                extra_headers = lowered
            elif self.command == "GET":
                if (not self.server.shadow and fields.get("t", ["search"])[0] in ("music","audio","search")
                        and any(fields.get(k, [""])[0].strip() for k in ("q","artist","album"))):
                    observe = getattr(self.server, "observe72", None)
                    started = time.time()
                params = {k: v[0].strip() for k, v in fields.items()}
                search = self.server.search
                if observe and isinstance(search, Search):
                    # Cache hits and coalesced requests are not new health observations.
                    callback, observe = observe, None
                    def mark_request():
                        nonlocal observe, started
                        observe, started = callback, time.time()
                    body = search.run(params, on_request=mark_request)
                else:
                    body = search.run(params)
                if self.server.shadow:
                    body = comparison_feed(body, self.server.search.native.key)
                code, mime, retry = 200, "application/xml; charset=utf-8", 0
            else:
                raise Problem(405, "Unsupported method")
        except Problem as exc:
            code, body, mime, retry = exc.status, exc.message.encode(), "text/plain", exc.retry
        except (ValueError, LookupError, TypeError, AttributeError, ET.ParseError, sqlite3.Error, OSError,
                ArithmeticError, RecursionError):
            code, body, mime, retry = 503, b"Search data unavailable", "text/plain", 5
        if observe:
            observe(started, code, retry)
        self.send_response(code)
        for name, value in extra_headers.items():
            self.send_header(name, value)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if retry:
            self.send_header("Retry-After", str(retry))
        self.end_headers()
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            self.wfile.write(body)


class Server(ThreadingHTTPServer):
    def handle_error(self, *_args):
        pass  # Avoid traceback output containing user-provided request data.


@contextlib.contextmanager
def listeners(config, bind, port, state_dir, shadow):
    """One search cache and download guard across the media and local audio-gate listeners."""
    if type(shadow) is not bool:
        raise ValueError("Invalid source mode")
    hosts = ["127.0.0.1"]
    if not shadow:
        addr = ipaddress.IPv4Address(bind)
        if addr.is_unspecified or addr.is_multicast or not addr.is_private:
            raise ValueError("Expected private media address")
        if str(addr) != hosts[0]:
            hosts.append(str(addr))
    tidarr = Backend(config["tidarr_url"], config["tidarr_key"])
    lidarr = Backend(config["lidarr_url"], config["lidarr_key"])
    hours = config["cooldown_hours"]
    if type(hours) not in (int, float) or not 0 <= hours <= 168:
        raise ValueError("Cooldown must be between 0 and 168 hours")
    root = Path(state_dir)
    studio = Path(config.get("studio_dir", root / "studio"))
    if not shadow:
        root.mkdir(mode=0o700, exist_ok=True, parents=True)
    if (root / "grabs.sqlite3").is_symlink():
        raise ValueError("Invalid indexer state path")
    guard = DownloadGuard(lidarr, hours * 3600, root / "grabs.sqlite3", native=tidarr, shadow=shadow)
    guard.music_root = config.get("music_root")
    guard.reviewed = ReviewedOffers(studio / "reviewed174.json", lidarr)
    editions = FixedEditions(lidarr.get, canon, forms, Problem)
    search = Search(tidarr, guard, config["country"], editions)
    if not shadow:
        search.studio_db = studio / "studio-offers-v1.sqlite3"
    with contextlib.ExitStack() as stack:
        servers = []
        for host in hosts:
            server = stack.enter_context(Server((host, port), Handler))
            port = server.server_port
            server.access_key = tidarr.key.encode()
            server.shadow = shadow
            server.search = search
            server.observe72 = config.get("observe72")
            servers.append(server)
        yield servers


def serve(config, bind, port, state_dir, shadow):
    """Blocking process entry point. The supervisor owns restarts and profile changes."""
    os.umask(0o077)
    with listeners(config, bind, port, state_dir, shadow) as servers:
        threads = [threading.Thread(target=server.serve_forever, daemon=True) for server in servers]
        for thread in threads:
            thread.start()
        try:
            while all(t.is_alive() for t in threads):
                threads[0].join(timeout=1)
            raise RuntimeError("Indexer listener stopped")
        finally:
            for server in servers:
                server.shutdown()
