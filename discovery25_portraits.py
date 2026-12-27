"""Artist portraits ported from LastfmImageScraper.ExtractImageUrls and
LastFmSimilarArtistsService.FetchArtistImages, TypNull/Tubifarry (MIT).
Only static HTTPS resources at Last.fm. No cookies, credentials or redirects.
"""

import re
from urllib.parse import quote_plus

import requests

from music22 import require_window
from music_audio import Review

LIST = re.compile(r'<ul\s+class="image-list"\s*>', re.IGNORECASE)
ID = re.compile(r'href="[^"]*/\+images/([0-9a-f]{32})"')
ORIGIN = "https://lastfm.freetls.fastly.net/i/u/"


def extract(page):
    match = LIST.search(page)
    if not match:
        return []
    end = page.find("</ul>", match.end())
    if end < 0:
        return []
    return [ORIGIN + key + ".jpg" for key in dict.fromkeys(ID.findall(page, match.end(), end))][:5]


def fetch(ctx, artist):
    if (
        not isinstance(artist, str)
        or not artist.strip()
        or len(artist) > 160
        or artist.strip() in (".", "..")
    ):
        raise Review("Künstlername fehlt")
    require_window(ctx)
    url = "https://www.last.fm/music/" + quote_plus(artist, safe="") + "/+images"
    with requests.Session() as s:
        s.trust_env = False
        with s.get(
            url,
            headers={
                "Accept": "text/html",
                "User-Agent": "Books-and-Audio/0.1",
                "Accept-Encoding": "identity",
            },
            stream=True,
            allow_redirects=False,
            timeout=(4, 8),
        ) as response:
            if (
                response.status_code != 200
                or response.headers.get("Content-Encoding", "identity") != "identity"
                or response.headers.get("Content-Type", "").split(";")[0].lower() != "text/html"
            ):
                raise Review("Last.fm liefert keine Bildliste")
            raw = bytearray()
            for chunk in response.iter_content(16384):
                raw.extend(chunk)
                if len(raw) > 1024 * 1024:
                    raise Review("Bildliste zu groß")
    images = extract(raw.decode("utf8"))
    return {"picture": images[0]} if images else {}
