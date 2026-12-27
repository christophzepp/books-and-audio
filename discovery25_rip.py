"""Native album and track discovery, authorized metadata only.

_date, _artist, _album and _items taken from Tubifarry's Core/Python/Scripts/
streamrip_handler.py. Copyright (c) 2026 TypNull, MIT. See third_party/discovery/
Tubifarry-LICENSE.txt. Compatible source responses adapted for catalog-only use.
"""

import json
import sys


def _date(item):
    for key in ("release_date_original", "release_date", "releaseDate", "display_date", "created_at"):
        value = item.get(key)
        if isinstance(value, str) and value:
            return value[:10]
    return None


def _artist(item):
    for value in (item.get("performer"), item.get("artist"), item.get("user")):
        if isinstance(value, dict) and (value.get("name") or value.get("username")):
            return value.get("name") or value.get("username")
        if isinstance(value, str) and value:
            return value
    publisher = item.get("publisher_metadata") or {}
    return publisher.get("artist") or "Unknown"


def _album(source, item):
    title = (item.get("title") or "").strip()
    version = (item.get("version") or "").strip()
    duration = item.get("duration") or 0
    if source == "soundcloud":
        duration = duration // 1000
    image = item.get("image") if isinstance(item.get("image"), dict) else {}
    tidal_quality = str(item.get("audioQuality") or "")
    tidal_cover = item.get("cover") if source == "tidal" and isinstance(item.get("cover"), str) else ""
    return {
        "id": str(item["id"]),
        "type": "playlist" if source == "soundcloud" else "album",
        "title": f"{title} ({version})" if version else title,
        "artist": _artist(item),
        "tracks": item.get("tracks_count")
        or item.get("nb_tracks")
        or item.get("numberOfTracks")
        or item.get("track_count")
        or 0,
        "date": _date(item),
        "duration": duration,
        "explicit": bool(item.get("parental_warning") or item.get("explicit_lyrics") or item.get("explicit")),
        "bit_depth": item.get("maximum_bit_depth")
        or (24 if tidal_quality.startswith("HI_RES") else 16 if tidal_quality == "LOSSLESS" else 0),
        "sample_rate": item.get("maximum_sampling_rate") or 0,
        "url": item.get("url") or item.get("link") or item.get("permalink_url") or "",
        "cover": image.get("large")
        or item.get("cover_xl")
        or item.get("artwork_url")
        or (
            f"https://resources.tidal.com/images/{tidal_cover.replace('-', '/')}/640x640.jpg"
            if tidal_cover
            else ""
        ),
    }


def _items(source, pages):
    for page in pages:
        if source == "soundcloud":
            yield from page.get("collection", [])
        elif source == "qobuz":
            yield from page.get("albums", {}).get("items", [])
        elif source == "deezer":
            yield from page.get("data", [])
        else:
            yield from page.get("items", [])


def normalize(source, records):
    return [_album(source, item) for item in records]


if __name__ == "__main__":
    provider, records = json.load(sys.stdin)
    if provider not in ("deezer", "tidal", "qobuz", "soundcloud") or len(records) > 50:
        raise ValueError
    print(json.dumps(normalize(provider, records), allow_nan=False))
