"""Ports of Beets-Flask extensions/providers/{bandcamp,discogs,musicbrainz,spotify}.py.
MIT, see third_party/care/beets/LICENSE. All resources are resolved server-side.
"""

import base64, json, re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, quote
import requests
from music_audio import Review
from care23_media import _ffmpeg

TRUSTED = (
    "discogs.com",
    "spotify.com",
    "scdn.co",
    "spotifycdn.com",
    "bandcamp.com",
    "bcbits.com",
    "coverartarchive.org",
    "archive.org",
    "musicbrainz.org",
)
MB = r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}"
SP = r"[a-zA-Z0-9]{22}"
STORES = ("deezer.com", "tidal.com", "beatport.com")
DISCOGS = re.compile(
    r"https://(?:www\.)?discogs\.com/(?:[^/?#]+/)?release/(\d+)(?:-[^/?#]*)?/?(?:[?#]|$)",
    re.I,
)
ARTWORK_URL_SIZE = re.compile(r"(?<=bcbits\.com/img/a)(\d+)_\d+(?=\.jpg(?:[?#]|$))")


def validate(link, extra=()):
    if (
        type(link) is not str
        or len(link) > 1500
        or not re.fullmatch(r"https://[^\s\\]+", link)
    ):
        raise Review("Ungültiger Bildlink")
    x = urlsplit(link)
    if (
        x.username is not None
        or x.password is not None
        or x.port not in (443, None)
        or not x.hostname
    ):
        raise Review("Bildadresse nicht zugelassen")
    if x.hostname not in extra and not any(
        x.hostname == s or x.hostname.endswith("." + s) for s in TRUSTED
    ):
        raise Review("Bildquelle nicht zugelassen")
    return link


def fetch(url, extra=()):
    import music_limit62 as guard
    with requests.Session() as s:
        s.trust_env = False
        for _ in range(4):
            validate(url, extra)
            guard.before(url)
            with s.get(
                url,
                timeout=(4, 8),
                stream=True,
                allow_redirects=False,
                headers={
                    "User-Agent": "BooksAndAudio/25 (https://github.com/christophzepp/books-and-audio)"
                },
            ) as r:
                if guard.applies(url):
                    guard.response(url, r.status_code, r.headers)
                if r.is_redirect:
                    url = urljoin(url, r.headers["Location"])
                    continue
                if r.status_code != 200:
                    raise Review("Bildquelle nicht verfügbar")
                out = bytearray()
                for b in r.iter_content(65536):
                    out.extend(b)
                    if len(out) > 5 * 1024 * 1024:
                        raise Review("Bild oder Vorschau zu groß")
                return bytes(out)
    raise Review("Bildquelle verweist zu oft weiter")


class JsonLD(HTMLParser):
    inside = False

    def handle_starttag(self, tag, attrs):
        self.inside = (
            tag == "script" and dict(attrs).get("type") == "application/ld+json"
        )

    def handle_endtag(self, tag):
        if tag == "script":
            self.inside = False

    def handle_data(self, data):
        if not self.inside:
            return
        try:
            item = json.loads(data)
        except ValueError:
            return
        x = item[0] if isinstance(item, list) and item else item
        if not isinstance(x, dict):
            return
        target = x.get("inAlbum") or x
        if not isinstance(target, dict):
            return
        art = target.get("image")
        if isinstance(art, list) and art:
            art = art[0]
        if isinstance(art, dict):
            art = art.get("url")
        if isinstance(art, str):
            self.image = ARTWORK_URL_SIZE.sub(r"\g<1>_4", art)


def resolve(link, plugins):
    if re.fullmatch(MB, link, re.I):
        link = "https://musicbrainz.org/release/" + link
    if re.fullmatch(SP, link):
        link = "https://open.spotify.com/album/" + link
    for name, obj in plugins.items():
        if link.startswith(name + ":"):
            suffix = link.split(":", 1)[1]
            if not re.fullmatch("[a-zA-Z0-9_-]{1,100}", suffix):
                raise Review("Ungültige Bildkennung")
            return name, [validate(obj["url"].replace("{id}", suffix), [obj["host"]])]
    validate(link)
    mb = re.fullmatch(r"https://musicbrainz\.org/release/(" + MB + ")/?", link)
    if mb:
        return "MusicBrainz", [
            "https://coverartarchive.org/release/" + mb[1] + "/front-500",
            "https://coverartarchive.org/release/" + mb[1] + "/front",
        ]
    if re.fullmatch(
        r"https://open\.spotify\.com/(?:track|album|artist)/" + SP + "/?", link
    ):
        data = json.loads(
            fetch("https://embed.spotify.com/oembed?url=" + quote(link, safe=""))
        )
        return "Spotify", [data.get("thumbnail_url")]
    match = DISCOGS.match(link)
    if match:
        data = json.loads(fetch("https://api.discogs.com/releases/" + match[1]))
        imgs = data.get("images") or [{}]
        return "Discogs", [imgs[0].get("uri"), imgs[0].get("uri150"), data.get("thumb")]
    if re.fullmatch(
        r"https://(?:[a-z0-9-]+\.)?bandcamp\.com/(?:album|track)/[a-zA-Z0-9_.-]+/?",
        link,
    ):
        parser = JsonLD()
        parser.feed(fetch(link).decode("utf-8", "replace"))
        return "Bandcamp", [getattr(parser, "image", None)]
    if urlsplit(link).hostname in (
        "i.scdn.co",
        "i.discogs.com",
        "f4.bcbits.com",
        "coverartarchive.org",
    ):
        return "Direkt", [link]
    raise Review("MusicBrainz-Ausgabe, Spotify-, Bandcamp- oder Discogs-Link wählen")


def load(link, size, plugins):
    if type(size) is not int or size not in (128, 256, 500, 800, 1024, 1500):
        raise Review("Bildgröße prüfen")
    name, urls = resolve(link, plugins)
    for url in urls:
        if not url:
            continue
        try:
            target = fetch(url, [plugins[name]["host"]] if name in plugins else ())
            if not target.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")):
                continue
            fmt = "mjpeg" if target.startswith(b"\xff") else "png_pipe"
            jpeg = _ffmpeg(
                [
                    "-f",
                    fmt,
                    "-i",
                    "pipe:0",
                    "-frames:v",
                    "1",
                    "-vf",
                    f"scale={size}:{size}:force_original_aspect_ratio=decrease",
                    "-f",
                    "mjpeg",
                    "pipe:1",
                ],
                target,
            )
            if jpeg.startswith(b"\xff\xd8\xff") and len(jpeg) <= 2 * 1024 * 1024:
                return name, jpeg
        except (requests.RequestException, Review):
            continue
    raise Review("Kein unterstütztes Titelbild gefunden")


def preview(link, plugins):
    name, pic = load(link, 256, plugins)
    return dict(name=name, jpeg=base64.b64encode(pic).decode("ascii"))


def candidates(artist, album):
    def term(s):
        if type(s) is not str or not 1 <= len(s) <= 150 or not s.isprintable():
            raise Review("Suchbegriff prüfen")
        return s.replace("\\", "\\\\").replace('"', '\\"')

    q = 'artist:"' + term(artist) + '" AND release:"' + term(album) + '"'
    data = json.loads(
        fetch(
            "https://musicbrainz.org/ws/2/release?fmt=json&limit=10&query="
            + quote(q, safe="")
        )
    )
    return [
        dict(
            id=r["id"],
            title=r.get("title", "")[:200],
            artist=credit(r),
            score=r.get("score"),
            tracks=r.get("track-count"),
            country=r.get("country"),
            date=r.get("date"),
        )
        for r in data.get("releases", [])
        if re.fullmatch(MB, r.get("id", ""))
    ][:10]


def credit(item):
    return "".join(
        x.get("name", "") + x.get("joinphrase", "")
        for x in item.get("artist-credit", [])
    )[:200]


def release(key):
    if not re.fullmatch(MB, key):
        raise Review("MusicBrainz-Ausgabe prüfen")
    data = json.loads(
        fetch(
            "https://musicbrainz.org/ws/2/release/"
            + key
            + "?fmt=json&inc=recordings+artist-credits+url-rels+release-groups"
        )
    )
    if data["id"] != key:
        raise Review("Ausgabe geändert")
    urls = []
    identifiers = []
    for rel in data.get("relations", []):
        link = rel.get("url", {}).get("resource", "")
        try:
            clean = store_url(link)
            if clean not in identifiers:
                identifiers.append(clean)
        except ValueError:
            continue
        if any(s in link for s in ("bandcamp.com/", "discogs.com/", "spotify.com/")):
            urls.append(link)
    tracks = []
    for medium in data.get("media", []):
        for row in medium.get("tracks", []):
            rec = row.get("recording", {})
            tracks.append(
                dict(
                    disc=medium["position"],
                    track=row["position"],
                    title=row.get("title", "")[:200],
                    duration=row.get("length"),
                    artist=credit(row) or credit(rec) or credit(data),
                    id=row.get("id"),
                    recording=rec.get("id"),
                )
            )
    if len(tracks) > 250:
        raise Review("Ausgabe enthält zu viele Titel")
    return dict(
        id=key,
        title=data["title"][:200],
        artist=credit(data),
        tracks=tracks,
        urls=urls[:10],
        identifiers=identifiers[:50],
        type=(data.get("release-group") or {}).get("primary-type", ""),
    )


def store_url(link):
    """URL mappings from Beets-Flask config_b_example.yaml musicbrainz.external_ids."""
    validate(link, [h for s in STORES for h in (s, "www." + s, "listen." + s)])
    url = link.partition("?")[0].partition("#")[0].rstrip("/")
    discogs = DISCOGS.match(url)
    if discogs:
        return "https://www.discogs.com/release/" + discogs[1]
    tidal = re.fullmatch(
        r"https://(?:(?:listen|www)\.)?tidal\.com/(?:browse/)?album/([0-9]{1,15})", url
    )
    if tidal:
        return "https://tidal.com/album/" + tidal[1]
    deezer = re.fullmatch(
        r"https://(?:www\.)?deezer\.com/(?:[a-z]{2}/)?album/([0-9]{1,15})", url
    )
    if deezer:
        return "https://www.deezer.com/album/" + deezer[1]
    if any(
        re.fullmatch(pattern, url)
        for pattern in (
            r"https://open\.spotify\.com/album/" + SP,
            r"https://(?:www\.)?beatport\.com/release/[a-zA-Z0-9_-]+/[0-9]{1,15}",
            r"https://[a-z0-9-]+\.bandcamp\.com/album/[a-zA-Z0-9_.-]+",
        )
    ):
        return url
    raise Review("Öffentliche Albumadresse prüfen")


def related(link):
    """Match only recognized public release URLs through MusicBrainz URL relations."""
    if type(link) is not str:
        raise Review("Quellenkennung fehlt")
    if re.fullmatch(SP, link):
        link = "https://open.spotify.com/album/" + link
    if re.fullmatch(r"[1-9]\d{0,14}", link):
        link = "https://www.discogs.com/release/" + link
    # Omit referral and share tokens. Normalize storefronts to the public resource.
    url = store_url(link)
    response = json.loads(
        fetch(
            "https://musicbrainz.org/ws/2/url?fmt=json&inc=release-rels&resource="
            + quote(url, safe="")
        )
    )
    found = {}
    for rel in response.get("relations", []):
        item = rel.get("release") or {}
        mbid = item.get("id")
        if type(mbid) is not str or not re.fullmatch(MB, mbid) or rel.get("ended"):
            continue
        found[mbid] = dict(
            id=mbid,
            title=str(item.get("title", ""))[:240],
            country=item.get("country"),
            date=item.get("date"),
        )
    return list(found.values())[:50]
