"""Tubifarry metadata/lyrics ports. Copyright (c) 2026 TypNull, MIT.
See third_party/discovery/Tubifarry-LICENSE.txt, CARE24.md. No external
requests unless the operator first approves the exact provider list.
"""

from html.parser import HTMLParser
import json
import re
import time
from urllib.parse import urlsplit, quote_plus
from xml.etree import ElementTree as ET

import requests
import yaml

from music_audio import Review, digest
from music_lidarr import origin
from music_sources22 import norm, signature, UA

STORE = "care24.lyrics"
URLS = dict(
    lrclib="https://lrclib.net",
    binimum="https://lyrics-api.binimum.org",
    lyricsplus="https://lyrics.geeked.wtf",
    unison="https://unison.boidu.dev",
    netease="https://music.163.com",
    genius="https://api.genius.com",
    tekstowo="https://www.tekstowo.pl",
)
DEFAULT = dict(
    enabled=False,
    priority=["lrclib"],
    base=URLS["lrclib"],
    prefer_sync=True,
    format="lrc",
)


def fetch(url, params=None, *, key=None, text=False, referer=None):
    if key and url != "https://api.genius.com/search":
        raise Review("Ungültiges Schlüsselziel")
    headers = {"User-Agent": UA}
    if key:
        headers["Authorization"] = "Bearer " + key
    if referer:
        headers["Referer"] = referer
    with requests.Session() as s:
        s.trust_env = False
        with s.get(
            url,
            params=params,
            headers=headers,
            allow_redirects=False,
            stream=True,
            timeout=(2, 4),
        ) as res:
            if res.status_code != 200:
                raise Review("Quelle nicht verfügbar")
            data = bytearray()
            for chunk in res.iter_content(16384):
                data.extend(chunk)
                if len(data) > (2 * 1048576 if url.startswith("https://genius.com/") else 262144):
                    raise Review("Antwort der Liedtextquelle zu groß")
            return data.decode("utf-8-sig") if text else json.loads(data)


class Tekstowo(HTMLParser):
    """Mapper source from beets-config.yaml. No embedded ads or arbitrary links."""

    def __init__(self):
        super().__init__()
        self.trail = []
        self.links = []
        self.parts = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "div":
            self.trail.append((attrs.get("class") or "").split())
        if tag == "a" and self.trail and "flex-group" in self.trail[-1]:
            path = attrs.get("href") or ""
            if re.fullmatch(r"/piosenka,[\w%.(),+-]+\.html", path):
                self.links.append((attrs.get("title") or "", path))
        if tag == "br":
            self.handle_data("\n")

    def handle_endtag(self, tag):
        if tag == "div" and self.trail:
            self.trail.pop()

    def handle_data(self, value):
        if len(self.trail) >= 2 and "song-text" in self.trail[-2] and "inner-text" in self.trail[-1]:
            self.parts.append(value)


class Genius(HTMLParser):
    def __init__(self):
        super().__init__()
        self.depth = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag == "div" and (self.depth or dict(attrs).get("data-lyrics-container") == "true"):
            self.depth += 1
        if tag == "br" and self.depth:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if self.depth and tag == "div":
            self.depth -= 1
            if not self.depth:
                self.parts.append("\n")

    def handle_data(self, data):
        if self.depth:
            self.parts.append(data)


def milliseconds(value):
    if value is None:
        return None
    text = str(value)
    if not re.fullmatch(r"(?:\d{1,3}:){0,2}\d{1,8}(?:\.\d{1,7})?(?:ms|s)?", text):
        raise ValueError()
    if text.endswith("ms"):
        return round(float(text[:-2]))
    seconds = 0
    for part in text.rstrip("s").split(":"):
        seconds = seconds * 60 + float(part)
    return round(seconds * 1000)


def line(text, start=None, end=None, words=None):
    return {
        k: v
        for k, v in dict(text=text.strip(), start_ms=start, end_ms=end, words=words or None).items()
        if v is not None
    }


def lyrics_plus(syllabus):
    # LyricsPlusProvider.BuildWords joins syllables until the source emits whitespace.
    result = []
    word = []
    start = end = None
    for s in syllabus:
        text = s.get("text") or ""
        if start is None:
            start = s["time"]
        end = s["time"] + s["duration"]
        word.append(text)
        if text and text[-1].isspace():
            if "".join(word).strip():
                result.append(line("".join(word), start, end))
            word = []
            start = None
    if "".join(word).strip():
        result.append(line("".join(word), start, end))
    return result


def read(raw):
    if not isinstance(raw, str) or not 1 <= len(raw.encode()) <= 131072 or "\x00" in raw:
        raise ValueError()
    result = []
    if re.match(r"\s*<(?:\?xml|(?:\w+:)?tt\b)", raw):
        if "<!" in raw:
            raise ValueError()
        xml = ET.fromstring(raw)
        for tag in xml.iter():
            if tag.tag.rsplit("}", 1)[-1] != "p":
                continue
            words = [
                line(
                    "".join(w.itertext()),
                    milliseconds(w.get("begin")),
                    milliseconds(w.get("end")),
                )
                for w in tag
                if w.get("begin") and "".join(w.itertext()).strip()
            ]
            result.append(
                line(
                    "".join(tag.itertext()),
                    milliseconds(tag.get("begin")),
                    milliseconds(tag.get("end")),
                    words,
                )
            )
    else:
        for text in raw.splitlines():
            if not text.strip() or re.match(r"^\[(?:ar|al|ti|by|length|offset|re|ve):", text, re.I):
                continue
            m = re.match(r"^\[(\d+:\d+(?:\.\d+)?)\](.*)$", text)
            if not m:
                result.append(line(text))
                continue
            words = [
                line(w, milliseconds(t))
                for t, w in re.findall(r"<(\d+:\d+(?:\.\d+)?)>([^<]*)", m[2])
                if w.strip()
            ]
            result.append(
                line(
                    re.sub(r"<\d+:\d+(?:\.\d+)?>", "", m[2]),
                    milliseconds(m[1]),
                    words=words,
                )
            )
    return [r for r in result if r["text"]]


def quality(lines):
    if not lines or len(lines) > 2000:
        raise ValueError()
    for r in lines:
        for unit in [r, *r.get("words", [])]:
            if any(not c.isprintable() and c not in "\n\r\t" for c in unit["text"]):
                raise ValueError()
            if any(
                type(unit[k]) is not int or not 0 <= unit[k] <= 86400000
                for k in ("start_ms", "end_ms")
                if k in unit
            ):
                raise ValueError()
    return 2 if any(r.get("words") for r in lines) else 1 if any("start_ms" in r for r in lines) else 0


def lookup(provider, cfg, key, meta):
    title, artist, album, seconds = (meta[k] for k in ("title", "artist", "album", "duration"))
    q = artist + " " + title

    def matches(t, a, b, d):
        return (
            all(norm(x) == norm(y) for x, y in zip((title, artist, album), (t, a, b)))
            and abs(float(d) - seconds) <= 1
        )

    if provider == "lrclib":
        r = fetch(
            cfg["base"] + "/api/get",
            dict(artist_name=artist, album_name=album, track_name=title, duration=seconds),
        )
        if not r.get("instrumental") and matches(
            r["trackName"], r["artistName"], r["albumName"], r["duration"]
        ):
            return read(r.get("syncedLyrics") or r["plainLyrics"]), True
    if provider == "unison":
        r = fetch(
            URLS[provider] + "/lyrics",
            dict(song=title, artist=artist, album=album, duration=seconds),
        )
        d = r["data"]
        if r.get("success") and matches(d["song"], d["artist"], d["album"], d["duration"]):
            return read(d["lyrics"]), True
    if provider == "binimum":
        data = fetch(URLS[provider] + "/", dict(q=q, duration=seconds))
        hits = [
            r
            for r in data["results"]
            if matches(r["track_name"], r["artist_name"], r["album_name"], r["duration"])
        ]
        if len(hits) == 1:
            url = hits[0]["lyricsUrl"]
            if (
                urlsplit(url).scheme == "https"
                and urlsplit(url).netloc == urlsplit(URLS[provider]).netloc
                and "\\" not in url
            ):
                return read(fetch(url, text=True)), True
    if provider == "netease":
        r = fetch(
            URLS[provider] + "/api/search/get",
            dict(type=1, limit=10, s=q),
            referer=URLS[provider] + "/",
        )
        hits = [
            s
            for s in r["result"]["songs"]
            if matches(
                s["name"],
                ", ".join(a["name"] for a in s["artists"]),
                s["album"]["name"],
                s["duration"] / 1000,
            )
        ]
        if len(hits) == 1 and type(hits[0]["id"]) is int:
            r = fetch(
                URLS[provider] + "/api/song/lyric",
                dict(id=hits[0]["id"], lv=1, kv=1, tv=-1),
                referer=URLS[provider] + "/",
            )
            if not r.get("nolyric") and not r.get("uncollected"):
                return read(r["lrc"]["lyric"]), True
    if provider == "lyricsplus":
        r = fetch(
            URLS[provider] + "/v2/lyrics/get",
            dict(title=title, artist=artist, album=album, duration=seconds),
        )
        m = r["metadata"]
        if (
            norm(m.get("title")) == norm(title)
            and abs(milliseconds(m.get("totalDuration")) - seconds * 1000) <= 1000
        ):
            return [
                line(
                    v["text"],
                    v["time"],
                    v["time"] + v["duration"],
                    lyrics_plus(v.get("syllabus") or []),
                )
                for v in r["lyrics"]
                if v.get("text", "").strip()
            ], False
    if provider == "tekstowo":
        matches_page = Tekstowo()
        matches_page.feed(fetch(URLS[provider] + "/szukaj," + quote_plus(q) + ".html", text=True))
        paths = {
            href
            for label, href in matches_page.links
            if " - " in label and list(map(norm, label.split(" - ", 1))) == [norm(artist), norm(title)]
        }
        if len(paths) == 1:
            song = Tekstowo()
            song.feed(fetch(URLS[provider] + paths.pop(), text=True))
            return read("".join(song.parts)), False
    if provider == "genius" and key:
        r = fetch(URLS[provider] + "/search", dict(q=q), key=key)
        paths = [
            s["result"]["path"]
            for s in r["response"]["hits"]
            if s.get("type") == "song"
            and norm(s["result"]["title"]) == norm(title)
            and norm(s["result"]["primary_artist"]["name"]) == norm(artist)
        ]
        if len(paths) == 1 and re.fullmatch(r"/[\w%-]+", paths[0]):
            page = Genius()
            page.feed(fetch("https://genius.com" + paths[0], text=True))
            return read("".join(page.parts)), False
    raise Review("Keine eindeutige Zuordnung")


def export(lines, kind, meta):
    level = quality(lines)
    plain = "\n".join(r["text"] for r in lines)
    if kind == "txt":
        return plain
    if kind == "yaml":
        fields = dict(
            title=meta["title"],
            artist=meta["artist"],
            album=meta["album"],
            duration_ms=meta["duration"] * 1000,
            instrumental=False,
        )
        return yaml.safe_dump(
            dict(version="1.0", metadata=fields, lines=lines, plain=plain),
            sort_keys=False,
            allow_unicode=True,
        )
    if not level:
        raise Review("Quelle enthält keine Zeitangaben")

    def stamp(ms):
        return f"{ms // 60000:02d}:{ms // 1000 % 60:02d}.{ms % 1000:03d}"

    if kind == "ttml":
        root = ET.Element("tt", xmlns="http://www.w3.org/ns/ttml")
        div = ET.SubElement(ET.SubElement(root, "body"), "div")
        for r in lines:
            node = ET.SubElement(div, "p")

            def set_times(element, data):
                for key, name in [("start_ms", "begin"), ("end_ms", "end")]:
                    if key in data:
                        element.set(name, str(data[key]) + "ms")

            set_times(node, r)
            if r.get("words"):
                for i, w in enumerate(r["words"]):
                    span = ET.SubElement(node, "span")
                    set_times(span, w)
                    span.text = w["text"]
                    if i + 1 < len(r["words"]):
                        span.tail = " "
            else:
                node.text = r["text"]
        return ET.tostring(root, encoding="unicode")
    if kind not in ("lrc", "elrc") or kind == "elrc" and level < 2:
        raise Review("Quelle enthält keine Wortzeiten")
    out = []
    for r in lines:
        text = r["text"]
        if kind == "elrc" and r.get("words"):
            text = " ".join("<" + stamp(w["start_ms"]) + ">" + w["text"] for w in r["words"])
        out.append(("[" + stamp(r["start_ms"]) + "]" if "start_ms" in r else "") + text)
    return "\n".join(out)


def settings(db):
    value = db.get(STORE, {})
    return value["config"] if value.get("scope") == signature(db) else DEFAULT


def select(db, ctx, meta, automatic):
    cfg = settings(db)
    if not cfg["enabled"] or not db.config.get("enabled"):
        raise Review("Quellen deaktiviert")
    if not (
        all(
            type(meta.get(k)) is str and meta[k].strip() and meta[k].isprintable() and len(meta[k]) <= 250
            for k in ("artist", "album", "title")
        )
        and type(meta["duration"]) is int
        and 0 < meta["duration"] <= 86400
    ):
        raise Review("Interpret, Titel, Album und Laufzeit erforderlich")
    secret = db.get(STORE, {}).get("secret")
    best = None
    deadline = time.monotonic() + 15
    for provider in cfg["priority"]:
        if not ctx["media_allowed"]() or time.monotonic() >= deadline:
            break
        if automatic and provider in ("lyricsplus", "genius", "tekstowo"):
            continue  # These APIs do not prove artist, title, album AND duration.
        try:
            token = ctx["unseal"](secret) if provider == "genius" and secret else None
            lines, exact = lookup(provider, cfg, token, meta)
            rank = quality(lines)
            if automatic and not exact:
                continue
            if best is None or rank > best[0]:
                best = rank, lines, provider, exact
            if not cfg["prefer_sync"] or rank == 2:
                break
        except (
            KeyError,
            AttributeError,
            IndexError,
            ValueError,
            TypeError,
            OverflowError,
            OSError,
            ET.ParseError,
            RecursionError,
        ):
            continue
    if not best:
        raise Review("Keine Liedtexte mit passender Zuordnung gefunden")
    return best


def automatic(db, ctx, action):
    meta = dict(action["tags"], duration=round(action["duration"] / 1000))
    cfg = settings(db)
    rank, lines, _, _ = select(db, ctx, meta, True)
    result = export(
        lines,
        "txt"
        if rank == 0 or cfg["format"] == "txt"
        else "elrc"
        if rank == 2 and cfg["format"] == "elrc"
        else "lrc",
        meta,
    )
    return result if 0 < len(result.encode()) <= 131072 else None


def handle(db, ctx, action, p):
    active = db.get(STORE, {})
    if action == "save":
        if p.get("revision") != digest(active):
            raise Review("Einstellungen neu laden")
        cfg = p.get("config")
        if (
            type(cfg) is not dict
            or set(cfg) != set(DEFAULT)
            or type(cfg["enabled"]) is not bool
            or type(cfg["prefer_sync"]) is not bool
            or cfg["format"] not in ("lrc", "elrc", "txt")
            or type(cfg["priority"]) is not list
            or not 1 <= len(cfg["priority"]) <= len(URLS)
            or any(type(i) is not str or i not in URLS for i in cfg["priority"])
            or len(set(cfg["priority"])) != len(cfg["priority"])
            or not isinstance(cfg["base"], str)
        ):
            raise Review("Liedtextquellen prüfen")
        cfg["base"] = origin(cfg["base"])
        if urlsplit(cfg["base"]).scheme != "https":
            raise Review("Für LRCLib eine HTTPS-Adresse verwenden")
        if cfg["enabled"] and (not db.config.get("enabled") or p.get("confirm") is not True):
            raise Review("Aktives Musikprofil und Zustimmung zur Datenübertragung erforderlich")
        secret = active.get("secret") if active.get("scope") == signature(db) else None
        if p.get("key"):
            if not isinstance(p["key"], str) or not re.fullmatch(r"[\w.~-]{1,512}", p["key"], re.ASCII):
                raise Review("Genius-Zugang prüfen")
            secret = ctx["seal"](p["key"])
        if "genius" not in cfg["priority"]:
            secret = None
        elif not secret:
            raise Review("Genius erfordert einen Zugangsschlüssel")
        db.put(STORE, dict(scope=signature(db), config=cfg, secret=secret))
        active = db.get(STORE)
    if action in ("settings", "save"):
        return dict(config=settings(db), providers=URLS, revision=digest(active))
    if action == "export":
        from care23_beets import source

        row = source(db, p.get("id"))
        if row.get("status") != "inspected" or p.get("confirm") is not True:
            raise Review("Arbeitskopie und externe Abfrage bestätigen")
        proof = row["proof"]
        meta = dict(proof["tags"], duration=round(proof["samples"] / proof["rate"]))
        level, lines, provider, verified = select(db, ctx, meta, False)
        values = {}
        for fmt in ["txt", "yaml"] + (["lrc", "ttml"] if level else []) + (["elrc"] if level == 2 else []):
            value = export(lines, fmt, meta)
            if 0 < len(value.encode()) <= 262144:
                values[fmt] = value
        return dict(files=values, verified=verified, provider=provider)
    raise Review("Aktion unbekannt")
