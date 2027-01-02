"""Newznab für gesprochene Titel. Nur Metadaten, keine Mediendateien oder Downloads.

Profil pro Zugang: audiobooks, dramas, approved_series (leere Liste erlaubt alle
Hörspielreihen), language (z. B. de oder leer), unabridged
(ungekürzte Ausgabe bevorzugen), quality (best/lossless). Die optionale library
enthält den Listenarr-Katalog. Downloadlinks erzeugt allein der authentifizierte
Aufrufer und nur für die angeforderte Seite. Die Vorschau erzeugt keinen Link.
"""
import contextlib
import json
import re
import sqlite3
import threading
import time
from collections import defaultdict
from urllib.parse import urlencode

from bookcatalog30 import (ALBUM_ID, BOOK, CAPS, MUSIC, NUMBER, SERIAL_PREFIX, Release,
                           cached_episode_matches, feed, parse_album, releases, tidal_album_id,
                           url_spoken, valid_text, words)

CATALOG_TTL = 6 * 3600


def fetch_albums(query, get, country="DE"):
    """Read metadata through an authenticated, fixed-origin Tidarr GET callback."""
    if not re.fullmatch(r"[A-Z]{2}", country) or not valid_text(query) or len(query) > 512:
        raise ValueError("Ungültige Katalogabfrage")
    if not query.strip():
        return []
    album_id = tidal_album_id(query)
    if album_id:
        path = f"/proxy/tidal/v1/albums/{album_id}?countryCode={country}"
    elif "://" in query:
        return []
    else:
        path = "/proxy/tidal/v2/search?" + urlencode(dict(query=query, countryCode=country, limit=20, offset=0))
    data = get(path)
    try:
        if not isinstance(data, bytes) or len(data) > 10_000_000:
            raise ValueError
        value = json.loads(data)
        items = [value] if album_id else value["albums"]["items"]
        if not isinstance(items, list) or len(items) > 100 or any(not isinstance(i, dict) for i in items):
            raise ValueError
        return items
    except (ValueError, KeyError, TypeError, RecursionError):
        raise OSError("Unvollständige Tidarr-Antwort") from None


class Catalog:
    """The original bridge's bounded query cache and persistent, verified episode list."""

    def __init__(self, native, db_path, interval=300, verified_interval=CATALOG_TTL):
        self.native, self.db_path = native, db_path
        self.interval, self.verified_interval = interval, verified_interval
        self.cache_lock = threading.Lock()
        self.search_cache = {}
        with self.db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS verified_catalog
                (album_id TEXT PRIMARY KEY, artist TEXT NOT NULL, album TEXT NOT NULL, tracks INTEGER NOT NULL,
                 size INTEGER NOT NULL, date TEXT NOT NULL, verified INTEGER NOT NULL)""")
            # Leave the original table schema usable for a rollback. A cached hit must
            # retain the same language, narrator and edition evidence after a restart.
            db.execute("""CREATE TABLE IF NOT EXISTS verified_metadata30
                (album_id TEXT PRIMARY KEY, verified INTEGER NOT NULL, language TEXT, narrator TEXT,
                 kind TEXT, edition TEXT, season TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS recent_feed30
                (client TEXT PRIMARY KEY, scope TEXT NOT NULL, album_id TEXT NOT NULL, verified INTEGER NOT NULL)""")

    @contextlib.contextmanager
    def db(self):
        with contextlib.closing(sqlite3.connect(self.db_path, timeout=15)) as db, db:
            db.execute("PRAGMA trusted_schema=OFF")
            yield db

    def remember_recent(self, client, scope, rel):
        # A profile can test its own previously approved search result. Never
        # populate another client's empty feed from shared Listenarr history.
        with self.db() as db:
            db.execute("""INSERT OR REPLACE INTO recent_feed30(client,scope,album_id,verified)
                       SELECT ?,?,album_id,verified FROM verified_catalog
                       WHERE album_id=? AND artist=? AND album=? AND tracks=?
                         AND verified>?""", (client, scope, rel.album_id, rel.artist, rel.album,
                                              rel.tracks, time.time() - self.verified_interval))

    def recent(self, client, scope):
        with self.db() as db:
            row = db.execute("""SELECT c.album_id, c.artist, c.album, c.tracks, c.size, c.date,
                                       m.language, m.narrator, m.kind, m.edition, m.season
                                FROM recent_feed30 f JOIN verified_catalog c
                                ON c.album_id=f.album_id AND c.verified=f.verified
                                LEFT JOIN verified_metadata30 m ON m.album_id=c.album_id AND m.verified=c.verified
                                WHERE f.client=? AND f.scope=? AND f.verified>?""",
                             (client, scope, time.time() - self.verified_interval)).fetchone()
        return [Release(*row[:6], True, *(t or "" for t in row[6:]))] if row else []

    def verified_matches(self, query, album_id):
        with self.db() as db:
            sql = """SELECT c.album_id, c.artist, c.album, c.tracks, c.size, c.date,
                            m.language, m.narrator, m.kind, m.edition, m.season
                     FROM verified_catalog c LEFT JOIN verified_metadata30 m
                     ON m.album_id=c.album_id AND c.verified=m.verified WHERE c.verified > ?"""
            args = [time.time() - self.verified_interval]
            if album_id:
                sql += " AND c.album_id=?"
                args.append(album_id)
            matches = []
            for row in db.execute(sql, args):
                rel = Release(*row[:6], True, *(t or "" for t in row[6:]))
                if (url_spoken(rel.artist, rel.album, rel.kind) if album_id else cached_episode_matches(query, rel)):
                    matches.append(rel)
                    if len(matches) > 100:
                        return []
        if len({rel.artist.casefold() for rel in matches}) > 1:
            return []
        return matches

    def remember(self, items):
        now = int(time.time())
        with self.db() as db:
            for table in ("verified_catalog", "verified_metadata30"):
                db.execute(f"DELETE FROM {table} WHERE verified <= ?", (now - self.verified_interval,))
            db.executemany("""INSERT OR REPLACE INTO verified_catalog(album_id,artist,album,tracks,size,date,verified)
                              VALUES (?,?,?,?,?,?,?)""",
                           [(r.album_id, r.artist, r.album, r.tracks, r.size, r.date, now)
                            for r in items if r.streamable])
            db.executemany("INSERT OR REPLACE INTO verified_metadata30 VALUES(?,?,?,?,?,?,?)",
                           [(r.album_id, now, r.language, r.narrator, r.kind, r.edition, r.season)
                            for r in items if r.streamable])

    def lookup(self, query, *, on_request=None):
        if not valid_text(query) or len(query) > 512:
            raise ValueError("Ungültige Suche")
        album_id = tidal_album_id(query)
        if not query.strip() or ("://" in query and not album_id):
            return []
        key = ("album", album_id) if album_id else ("query", query)
        # Keep the original single-flight constraint. The native client enforces
        # persistent Retry-After even when users issue multiple different searches.
        with self.cache_lock:
            cached = self.search_cache.get(key)
            fresh = cached and cached[0] > time.monotonic()
            if fresh and cached[1]:
                return list(cached[1])
            items = self.verified_matches(query, album_id)
            if items or fresh:
                return items
            if on_request:
                on_request()
            data = self.native.album(album_id) if album_id else self.native.search(query)
            try:
                if album_id:
                    album = parse_album(json.loads(data), expected_id=album_id) if data is not None else None
                    items = [album] if album else []
                else:
                    items = releases(data, query)
            except (ValueError, TypeError, KeyError, RecursionError):
                raise OSError("Ungültige Tidarr-Katalogantwort") from None
            self.remember(items)
            self.search_cache = {k: v for k, v in self.search_cache.items() if v[0] > time.monotonic()}
            if len(self.search_cache) >= 256:
                self.search_cache.pop(next(iter(self.search_cache)))
            self.search_cache[key] = time.monotonic() + self.interval, tuple(items)
            return items


# Port of the server's TidarrSeriesEpisode, including its sole short-name exception.
ALBUM = re.compile(r"(?:(?:Folge|Episode|Teil)\s+([0-9]{1,6})\s*[:/-]|([0-9]{1,6})\s*/)\s*(.+)", re.I)
DRAMA = re.compile(r"hörspiel|hoerspiel|audio ?drama|radio ?play", re.I)
EDITION = re.compile(r"[(\[]\s*(?:(?:un)?abridged(?: edition)?|dramati[sz]ed(?: adaptation)?|audio drama)\s*[)\]]", re.I)
FULL = re.compile(r"\b(?:ungekürzt\w*|ungekuerzt\w*|unabridged)\b", re.I)
SHORT = re.compile(r"\b(?:gekürzt\w*|gekuerzt\w*|abridged)\b", re.I)
LANGUAGES = {"german": "de", "deutsch": "de", "deu": "de", "ger": "de", "english": "en",
             "englisch": "en", "eng": "en", "français": "fr", "french": "fr", "fra": "fr",
             "spanish": "es", "español": "es", "spa": "es", "italian": "it", "italiano": "it"}


def _language(value):
    code = str(value or "").lower().strip().split("-")[0].split("_")[0]
    return LANGUAGES.get(code, code)


def _number(value):
    return int(value) if re.fullmatch(r"[0-9]{1,6}", str(value)) else None


def _drama(book):
    base = str(book.get("basePath") or "").rstrip("/")
    return (base == "/audio-dramas" or base.startswith("/audio-dramas/") or
            any(str(g).strip().lower() in {"hörspiel", "hörspiele", "audio drama", "audio dramas"}
                for g in book.get("genres") or []))


def _short(series):
    return "Benjamin" if words(series) == ["benjamin", "blümchen"] else ""


def _author(book):
    return next((a.strip() for a in book.get("authors") or [] if valid_text(a) and a.strip()), "")


def series_query(book):
    """Derive the dedicated term from the local book, never from an arbitrary upstream URL."""
    series = str(book.get("series") or "").strip()
    number = _number(book.get("seriesNumber"))
    title = str(book.get("title") or "").strip()
    if not series or not title or not number:
        return None
    title = " ".join(EDITION.sub(" ", title).split()).strip(" ,;:-") or title
    if not _drama(book):
        return title if title.casefold().startswith(series.casefold() + " ") else f"{series} {title}"
    for prefix in (series, _short(series)):
        if prefix and title.casefold().startswith(prefix.casefold() + " "):
            title = title[len(prefix):].strip()
            break
    return f"{series} Folge {number} {title}"


def _lookup_title(query, library):
    """Only use an exact, unique library reference for a stock Listenarr search."""
    if not library or "://" in query:
        return query, None
    matched = []
    wanted = words(query)
    for book in library:
        if not isinstance(book, dict) or not valid_text(book.get("title")):
            continue
        title = book["title"].strip()
        authored = _author(book)
        raw = " ".join(EDITION.sub(" ", title).split()).strip(" ,;:-") or title
        term = series_query(book)
        choices = [title, raw, f"{title} {authored}", f"{raw} {authored}", f"{authored} {title}", term or ""]
        if wanted and any(wanted == words(choice) for choice in choices):
            matched.append((term or (raw if _drama(book) else query), book))
            if len(matched) > 1:
                return "", None
    return matched[0] if matched else (query, None)


def _episode_error(book, rel):
    series = str(book["series"]).strip()
    position = _number(book.get("seriesNumber"))
    album = ALBUM.fullmatch(rel.album.strip())
    if not position or words(rel.artist) != words(series):
        return "Reihe ungeklärt"
    if not album or int(album[1] or album[2]) != position:
        return "Folgennummer weicht ab"
    for member in book.get("seriesMemberships") or []:
        if not isinstance(member, dict):
            return "Reihenzuordnung unklar"
        name = member.get("seriesName") or member.get("name") or ""
        if words(str(name)) == words(series):
            value = member.get("position", member.get("seriesNumber"))
            if _number(value) != position:
                return "Widersprüchliche Reihenpositionen"
    subtitle = str(book.get("subtitle") or "").strip()
    if subtitle:
        redundant = re.fullmatch(r"(.+?)\s*[,(:–#-]?\s*(?:Folge|Episode|Band|Teil|Book|Bk|Volume|Vol|Part|#)?\s*([0-9]{1,6})\)?",
                                 subtitle, re.I)
        if not redundant or words(redundant[1]) != words(series) or int(redundant[2]) != position:
            return "Abweichender Untertitel"
    name = album[3].strip()
    variants = [name, f"{series} {name}"]
    if _short(series):
        variants.append(f"{_short(series)} {name}")
    if not any(words(x) == words(book["title"]) for x in variants):
        return "Episodentitel oder Fassung weicht ab"
    if rel.edition and words(rel.edition) != words(name) and not _phrase(rel.edition, name):
        return "Zusatzfassung nicht bestätigt"
    return ""


def _phrase(term, text):
    return (" " + " ".join(words(term)) + " ") in (" " + " ".join(words(text)) + " ")


def _check(rel, query, params, profile, book):
    if (not ALBUM_ID.fullmatch(rel.album_id) or not all(valid_text(t) for t in (rel.artist, rel.album, rel.date))
            or not rel.artist.strip() or not rel.album.strip() or MUSIC.search(rel.title) or MUSIC.search(rel.edition)):
        return "Keine sichere Sprachaufnahme"
    if rel.language and any(_language(candidate) != _language(rel.language)
                            for candidate in (profile.get("language", "de"), (book or {}).get("language")) if candidate):
        return "Sprache weicht ab"
    content = f"{rel.album} {rel.edition} {rel.kind}"
    number = NUMBER.search(rel.album) or SERIAL_PREFIX.match(rel.album)
    approved = profile.get("approved_series") or []
    known = any(words(rel.artist) == words(name) for name in approved)
    drama = bool((book and _drama(book)) or DRAMA.search(content) or
                 (number and not BOOK.search(content)) or known)
    if drama and approved and not known:
        return "Reihe nicht freigegeben"
    if not profile.get("dramas" if drama else "audiobooks", True):
        return "Hörspiele deaktiviert" if drama else "Hörbücher deaktiviert"
    if params.get("year") and rel.date[12:16] != params["year"]:
        return "Erscheinungsjahr weicht ab"
    if params.get("narrator") and not (words(params["narrator"]) == words(rel.narrator) or
                                       _phrase(params["narrator"], rel.album)):
        return "Sprecher nicht bestätigt"
    narrators = (book or {}).get("narrators")
    if rel.narrator and isinstance(narrators, list) and narrators and not any(
            valid_text(name) and words(name) == words(rel.narrator) for name in narrators):
        return "Sprecher weicht ab"
    if params.get("series") and words(params["series"]) != words(rel.artist):
        return "Reihe weicht ab"
    requested = NUMBER.search(query)
    wanted = params.get("episode") or (requested[1] if requested else None)
    if wanted and (not number or int(number[1]) != int(wanted)):
        return "Folgennummer weicht ab"
    season = params.get("season") or (book or {}).get("seasonNumber") or (book or {}).get("season")
    if season and (not _number(season) or _number(season) != _number(rel.season)):
        return "Staffel nicht bestätigt"
    reference = (book or {}).get("title") or query
    if (FULL.search(reference) and not FULL.search(content)) or (SHORT.search(reference) and not SHORT.search(content)):
        return "Fassung weicht ab"
    if book and drama and not book.get("series"):
        return "Reihe ungeklärt"
    if book and book.get("series") and (drama or book.get("seriesNumber")):
        return _episode_error(book, rel)
    if requested and _phrase(rel.artist, query):
        body = query[requested.end():].strip(" :-–/.,")
        album = ALBUM.fullmatch(rel.album.strip())
        if body and (not album or words(album[3]) != words(body)):
            return "Episodentitel oder Fassung weicht ab"
    if params.get("author") and not drama and not (_phrase(params["author"], rel.artist) or
                                                     _phrase(params["author"], rel.album)):
        return "Autor nicht bestätigt"
    if params.get("title") and not _phrase(params["title"], f"{rel.artist} {rel.album}"):
        return "Buchtitel weicht ab"
    return ""


def _audio_category(params):
    categories = {v.strip() for v in params.get("cat", "").split(",") if v.strip()}
    return not categories or bool(categories.intersection({"3000", "3030"}))


def _parameters(params):
    if not isinstance(params, dict) or params.get("t", "search") not in ("search", "book"):
        raise ValueError("Nicht unterstützte Suchart")
    fields = ("q", "author", "title", "series", "episode", "season", "narrator", "year", "cat")
    if any(not valid_text(params.get(f, "")) for f in fields):
        raise ValueError("Ungültige Suchparameter")
    page = []
    for field, default, upper in (("offset", "0", 100000), ("limit", "100", 100)):
        value = params.get(field, default)
        if not isinstance(value, str) or not re.fullmatch("[0-9]{1,8}", value):
            raise ValueError("Ungültige Seitengrenze")
        page.append(min(int(value), upper))
    if any(params.get(k) and not _number(params[k]) for k in ("season", "episode")):
        raise ValueError("Ungültige Folgenangabe")
    if params.get("year") and not re.fullmatch("[0-9]{4}", params["year"]):
        raise ValueError("Ungültiges Jahr")
    if not _audio_category(params):
        return "", *page
    episode = f"Folge {params['episode']}" if params.get("episode") else ""
    query = params.get("q", "").strip() or " ".join(filter(None, (params.get("series"), episode,
                      params.get("author"), params.get("title"), params.get("narrator")))).strip()
    if len(query) > 512:
        raise ValueError("Suchbegriff zu lang")
    return query, *page


def _rank(params, profile, fetch):
    query, offset, limit = _parameters(params)
    if profile.get("quality", "best") not in ("best", "lossless"):
        raise ValueError("Diese Quelle unterstützt nur verlustfreies FLAC")
    client, scope = profile.get("client"), profile.get("scope")
    cache = getattr(fetch, "__self__", None)
    if not (isinstance(cache, Catalog) and scope and client in
            ("chaptarr", "readarr", "bookshelf", "shelfmark", "readmeabook", "prowlarr", "bookorbit")):
        cache = None
    empty = not any(params.get(k, "").strip() for k in ("q", "author", "title", "series", "episode", "narrator"))
    if cache and empty and limit and not offset and _audio_category(params):
        # A legacy *arr test uses an empty RSS query and requires at least one
        # real result. No remote request, synthetic album or queue operation.
        rows = [(rel, _check(rel, "", params, profile, None), None) for rel in cache.recent(client, scope)]
        return rows, offset, limit
    # Stock Listenarr strips the scheme separators and '/' in the manual search UI.
    # Recover only a fully qualified, known album ID. Never follow the submitted URL.
    if client == "listenarr":
        flat = re.fullmatch(r"https(?:(?:www|listen)\.)?tidal\.com(?:browse)?album([1-9][0-9]{0,15})",query,re.I)
        if flat:
            query = "https://tidal.com/album/" + flat[1]
    query, book = _lookup_title(query, profile.get("library"))
    if not query or offset >= 100 or not limit or ("://" in query and not tidal_album_id(query)):
        return [], offset, limit
    if not valid_text(query) or len(query) > 512:
        raise ValueError("Ungültiger Suchbegriff")
    # Only an actual remote query can clear (or increment) a source incident.
    mark = profile.get("_observed72")
    if mark and isinstance(getattr(fetch, "__self__", None), Catalog):
        items = fetch(query, on_request=mark)
    else:
        if mark:
            mark()
        items = fetch(query)
    if not isinstance(items, (list, tuple)) or len(items) > 100:
        raise OSError("Ungültige Trefferliste")
    results = {}
    groups = defaultdict(list)
    for item in items:
        rel = item if isinstance(item, Release) else parse_album(item, query=query, expected_id=tidal_album_id(query))
        if not rel:
            continue
        if rel.album_id in results:
            if results[rel.album_id][0] != rel:
                raise OSError("Unterschiedliche Metadaten zur selben Kennung")
            continue
        error = _check(rel, query, params, profile, book)
        reference = None
        if book and book.get("series") and _number(book.get("seriesNumber")) and not error:
            reference = dict(title=book["title"], author=_author(book), number=int(book["seriesNumber"]))
        results[rel.album_id] = [rel, error, reference]
        if not error:
            name = tuple(words(FULL.sub("", SHORT.sub("", rel.album))))
            groups[(tuple(words(rel.artist)), name)].append(results[rel.album_id])
    for group in groups.values():
        if len(group) < 2:
            continue
        full = [row for row in group if FULL.search(f"{row[0].album} {row[0].edition}")]
        preferred = full[0] if profile.get("unabridged", True) and len(full) == 1 else None
        for row in group:
            if row is not preferred:
                row[1] = "Mehrdeutige Ausgabe" if preferred is None else "Ungekürzte Ausgabe bevorzugt"
    if cache and not tidal_album_id(query):
        first = next((r for r, err, _ in results.values() if not err and r.streamable), None)
        if first:
            cache.remember_recent(client, scope, first)
    return list(results.values()), offset, limit


def preview(params, profile, fetch):
    """Use the same eligibility checks as the feed without reserving any tokens."""
    rows, _, _ = _rank(params, profile, fetch)
    return [dict(id=rel.album_id, title=rel.title, artist=rel.artist, reason=error or "Eindeutig",
                 accepted=not error, quality="lossless") for rel, error, _ in rows]


def respond(params, profile, fetch, release_link):
    if params.get("t") == "caps":
        return CAPS
    rows, offset, limit = _rank(params, profile, fetch)
    accepted = [(rel, title) for rel, error, title in rows if not error]
    page = []
    for rel, title in accepted[offset:offset+limit]:
        target = release_link(rel, "lossless")
        if target:
            page.append((rel, target, title))
    return feed(profile.get("origin", "urn:books-audio:spoken"), page, offset, total=len(accepted), direct=True)
