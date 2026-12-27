"""Spoken release rules and Newznab XML adapted from the deployed Listenarr–Tidarr catalog.py."""
import datetime
import email.utils
import json
import re
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from urllib.parse import urlsplit

# Listenarr 1.10.6 reads the newznab.com namespace; native Tidarr emits newzbin.com.
NS = "http://www.newznab.com/DTD/2010/feeds/attributes/"
# Use a document-local prefix. The music indexer uses the same prefix with a different URI.
BOOK = re.compile(r"(?<!\w)(?:(?:original|kinder|kriminal|motivations)[- ]?)?(?:hörspiel|hoerspiel|hörbuch|hoerbuch|audiobook|audio ?drama|audio ?book|radio ?play|lesung|ungekürzte? lesung|unabridged)(?:fassung)?(?:e|er)?(?!\w)", re.I)
MUSIC = re.compile(r"(?<!\w)(?:songs?|songsammlung|soundtrack\w*|filmmusik|musikalbum|musicals?|lieder\w*|titellied\w*|titelsong\w*|sing[- ]?along|mitsing\w*|karaoke|remix\w*|instrumental\w*|theme song|fan[- ]?lieder)(?!\w)", re.I)
NUMBER = re.compile(r"\b(?:folge|episode no\.?|episode|teil|band)\s*[:.#-]?\s*0*([0-9]{1,6})\b", re.I)
SERIAL_PREFIX = re.compile(r"^\s*0*([0-9]{1,6})\s*[/.:\-)]+\s*\S")
NOISE = set("folge episode teil band kapitel original hörspiel hörbuch ungekürzt das der den dem des die ein eine eines und in im am auf mit für als von the and part edition".split())

def words(text):
    normalized = unicodedata.normalize("NFKC", text).casefold()
    # The two audiobook series Die drei ??? and Die drei !!! have different casts.
    normalized = normalized.replace("???", " drei fragezeichen ").replace("!!!", " drei ausrufezeichen ")
    return re.findall(r"[^\W_]+", normalized)

def significant(text):
    return {w for w in words(text) if len(w) > 2 and w not in NOISE and not w.isdigit()}

def is_spoken(query, artist, album, kind):
    if not query.strip() or not artist.strip() or not album.strip() or MUSIC.search(album) or MUSIC.search(artist):
        return False
    qwords = words(query)
    awords = words(artist)
    has_artist = bool(awords) and f" {' '.join(awords)} " in f" {' '.join(qwords)} "
    requested = NUMBER.search(query)
    numbered = NUMBER.search(album)
    number = numbered or SERIAL_PREFIX.match(album)
    if requested and number and int(requested[1]) != int(number[1]):
        return False
    query_topics = significant(query) - set(awords)
    title_topics = significant(album) - set(awords)
    matched_topics = query_topics & title_topics
    distinctive = len(matched_topics) >= 2 or any(len(w) >= 5 for w in matched_topics)
    episode_matches = has_artist and bool(requested and number and int(requested[1]) == int(number[1]))
    if BOOK.search(album) or BOOK.fullmatch(kind.strip()):
        return distinctive or episode_matches or (has_artist and not query_topics)
    # Numeric album names or titles like "Vol. 1" alone are equally common in music.
    # A numbered episode needs the series artist and title/episode evidence in the search.
    if number and has_artist and (distinctive or episode_matches):
        return bool(numbered or requested or (SERIAL_PREFIX.match(album) and "/" in album[:7] and distinctive))
    return False

@dataclass(frozen=True)
class Release:
    album_id: str
    artist: str
    album: str
    tracks: int
    size: int
    date: str
    streamable: bool = False
    language: str = ""
    narrator: str = ""
    kind: str = ""
    edition: str = ""
    season: str = ""

    @property
    def title(self):
        return f"{self.artist} - {self.album} [FLAC]"

ALBUM_ID = re.compile(r"[1-9][0-9]{0,15}")
EPISODE_LABEL = re.compile(r"^\s*(?:folge|episode|teil)\s*[:.#-]?\s*[0-9]{1,6}\s*[/.:,)–—-]\s*", re.I)
TIDAL_PATH = re.compile(r"/(?:browse/)?album/(?:[\w%-]+/)?([1-9][0-9]{0,15})/?")

def tidal_album_id(query):
    # The supplied host and path are never used to establish an upstream connection.
    try:
        link = urlsplit(query)
    except ValueError:
        return None
    if link.scheme != "https" or link.netloc.lower().removesuffix(":443") not in {"tidal.com", "www.tidal.com", "listen.tidal.com"}:
        return None
    match = TIDAL_PATH.fullmatch(link.path)
    return match[1] if match else None

def valid_text(value):
    return isinstance(value, str) and len(value) <= 600 and all(
        unicodedata.category(c) not in {"Cc", "Cs", "Cf", "Cn"} for c in value)


def url_spoken(artist, album, kind):
    # An explicit URL identifies an album, but supplies no spoken-word evidence.
    label = EPISODE_LABEL.match(album)
    return not MUSIC.search(artist) and not MUSIC.search(album) and bool(
        BOOK.search(album) or BOOK.fullmatch(kind.strip()) or (label and significant(album[label.end():])))


def parse_album(item, query=None, expected_id=None):
    if not isinstance(item, dict):
        return None
    album_id = str(item.get("id", ""))
    if not ALBUM_ID.fullmatch(album_id) or expected_id is not None and album_id != expected_id:
        return None
    primary = item.get("artist") or {}
    credited = item.get("artists") or []
    artist = primary.get("name") if isinstance(primary, dict) else None
    if not artist and isinstance(credited, list) and credited and isinstance(credited[0], dict):
        artist = credited[0].get("name")
    album, tracks = item.get("title"), item.get("numberOfTracks")
    if (not isinstance(artist, str) or not artist.strip() or not isinstance(album, str) or not album.strip() or
            max(len(artist), len(album)) > 600 or type(tracks) is not int or not 0 < tracks < 10000):
        return None
    if not valid_text(artist) or not valid_text(album):
        return None
    modes = item.get("audioModes") or []
    if not isinstance(modes, list) or (modes and "STEREO" not in modes and
                                      all(m in ("DOLBY_ATMOS", "SONY_360RA") for m in modes)):
        return None
    flags = [item[key] for key in ("allowStreaming", "streamReady") if key in item]
    if any(flag is not True for flag in flags) or (expected_id is not None and not flags):
        return None
    metadata = item.get("mediaMetadata") or {}
    tags = metadata.get("tags") if isinstance(metadata, dict) else None
    quality = item.get("audioQuality")
    available = {quality.upper()} if isinstance(quality, str) else set()
    if isinstance(tags, list):
        available.update(t.upper() for t in tags if isinstance(t, str))
    if not available.intersection({"LOSSLESS", "HI_RES_LOSSLESS", "HIRES_LOSSLESS", "HI_RES"}):
        return None
    kind = item.get("type") or ""
    if not valid_text(kind):
        return None
    edition = item.get("version") or item.get("edition") or ""
    narrator = item.get("narrator") or ""
    language = item.get("language") or ""
    season = str(item.get("seasonNumber") or item.get("season") or "")
    if not all(valid_text(t) for t in (edition, narrator, language, season)) or MUSIC.search(edition):
        return None
    if expected_id is None:
        if not is_spoken(query or "", artist, album, kind):
            return None
    elif not url_spoken(artist, album, kind):
        return None
    date = ""
    try:
        released = datetime.date.fromisoformat(str(item.get("releaseDate", ""))[:10])
        date = email.utils.format_datetime(datetime.datetime.combine(released, datetime.time(tzinfo=datetime.timezone.utc)), usegmt=True)
    except ValueError:
        pass
    # Native Tidarr publishes this lossless size estimate.
    return Release(album_id, artist, album, tracks, tracks * 40 * 1024**2, date, bool(flags),
                   language, narrator, kind, edition, season)

def releases(data, query):
    albums = json.loads(data)["albums"]["items"]
    if not isinstance(albums, list) or len(albums) > 100 or any(not isinstance(a, dict) for a in albums):
        raise ValueError("Invalid Tidarr album listing")
    result = {}
    for item in albums:
        rel = parse_album(item, query=query)
        if rel:
            if rel.album_id in result and rel != result[rel.album_id]:
                raise ValueError("Conflicting Tidarr album metadata")
            result[rel.album_id] = rel
    return list(result.values())

def cached_episode_matches(query, rel):
    """Reuse a verified episode only for an identifiable series/number or full episode title."""
    q = words(query)
    artist = words(rel.artist)
    if not artist or not q or MUSIC.search(query):
        return False
    number = NUMBER.search(rel.album) or SERIAL_PREFIX.match(rel.album)
    requested = NUMBER.search(query)
    series_matches = f" {' '.join(artist)} " in f" {' '.join(q)} "
    if requested:
        if not number or int(requested[1]) != int(number[1]):
            return False
        if series_matches:
            return True
    label = EPISODE_LABEL.match(rel.album)
    title = rel.album[label.end():] if label else rel.album
    body = words(title)
    if not body or not significant(title):
        return False
    phrase = " ".join(body)
    full_query = " ".join(q)
    if series_matches:
        return f" {phrase} " in f" {full_query} "
    if len(significant(title)) < 2:
        return False
    # A bare exact title or an unambiguous protagonist prefix is common in book metadata.
    # Example: "Benjamin kriegt ein Geschenk Elfie Donnelly" vs the credit "Benjamin Blümchen".
    if full_query == phrase:
        return True
    # Same narrow short-name exception as TidarrSeriesEpisode.ShortSeriesName.
    return artist == ["benjamin", "blümchen"] and (full_query + " ").startswith(f"benjamin {phrase} ")

def xml(root):
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)

def feed(origin, rows, offset=0, *, total=None, direct=False):
    """Emit the original wire format. Direct rows include a scoped URL and normalized title."""
    root = ET.Element("rss", version="2.0", attrib={"xmlns:newznab": NS})
    channel = ET.SubElement(root, "channel")
    ET.SubElement(channel, "title").text = "Tidarr – Hörspiele und Hörbücher"
    ET.SubElement(channel, "link").text = origin
    ET.SubElement(channel, "description").text = "TIDAL via Tidarr"
    ET.SubElement(channel, "newznab:response", offset=str(offset), total=str(len(rows) if total is None else total))
    for row in rows:
        item = ET.SubElement(channel, "item")
        if direct:
            rel, target, reference = row
        else:
            rel, token = row
            target, reference = f"{origin}/grab/{token}.nzb", None
        title = rel.title
        if reference:
            # Only provided after a unique, complete local series match. The
            # unmodified artist and album below remain the job's identity.
            prefix = reference["author"] + " - " if reference["author"] else ""
            title = f'{prefix}{rel.artist}, Bk {reference["number"]} - {reference["title"]} [FLAC]'
        ET.SubElement(item, "guid", isPermaLink="false").text = "TIDAL-AUDIOBOOK-" + rel.album_id
        ET.SubElement(item, "title").text = title
        ET.SubElement(item, "link").text = target
        if rel.date:
            ET.SubElement(item, "pubDate").text = rel.date
        ET.SubElement(item, "category").text = "Audio > Audiobook"
        ET.SubElement(item, "enclosure", url=target, length=str(rel.size), type="application/x-nzb")
        attributes = {"size": rel.size, "category": 3030, "format": "FLAC", "artist": rel.artist,
                      "album": rel.album}
        if direct:
            attributes.update(filetype="FLAC", files=rel.tracks, booktitle=rel.album)
            if reference:
                attributes.update(booktitle=reference["title"], series=rel.artist,
                                  seriesnumber=reference["number"])
                if reference["author"]:
                    attributes["author"] = reference["author"]
            if rel.language:
                attributes["language"] = rel.language
            if rel.narrator:
                attributes["narrator"] = rel.narrator
        for name, value in attributes.items():
            ET.SubElement(item, "newznab:attr", name=name, value=str(value))
    return xml(root)

CAPS = b'''<?xml version="1.0" encoding="UTF-8"?><caps>
<server version="1.0" title="Tidarr Spoken Audio"/><limits max="100" default="100"/>
<searching><search available="yes" supportedParams="q"/><book-search available="yes" supportedParams="q,author,title"/></searching>
<categories><category id="3000" name="Audio"><subcat id="3030" name="Audiobook"/></category></categories></caps>'''
