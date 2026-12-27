"""Opt-in previews ported from Powarr's artist_preview.py and integrations
spotify.py/youtube.py. Proxies only short previews from the fixed CDN allowlist.
Audio and images are never persisted. Metadata expires on the NVMe.
"""

import re
import secrets
import time
from urllib.parse import urlsplit

import requests

import music22
from music22 import require_window
from music_audio import Review, digest, norm
from music_care import safe
from music_discovery24 import spotify
from music_lidarr import request

CACHE = "samples25"
DUE = "samples25Due"
_CACHE_TTL_HIT = 24 * 3600
_CACHE_TTL_MISS = 3600
_CACHE_MAX = 500


def locator(url, kind):
    if not isinstance(url, str) or len(url) > 512:
        return False
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.query or parsed.fragment or "\\" in url or ".." in url:
        return False
    if kind == "preview":
        return (
            parsed.netloc == "p.scdn.co"
            and re.fullmatch("/mp3-preview/[a-zA-Z0-9_-]{20,128}", parsed.path) is not None
        )
    if kind == "picture":
        if parsed.netloc == "lastfm.freetls.fastly.net":
            return re.fullmatch(r"/i/u/[0-9a-f]{32}\.jpg", parsed.path) is not None
        return (
            parsed.netloc == "i.scdn.co"
            and re.fullmatch("/image/[a-zA-Z0-9_-]{20,128}", parsed.path) is not None
        )
    return False


def query(ctx, artist, src, profile):
    require_window(ctx)
    if src == "lastfm":
        from discovery25_portraits import fetch

        return fetch(ctx, artist)
    token = ctx["unseal"](profile["secret"])
    if src == "youtube":
        result = request(
            "https://www.googleapis.com/youtube/v3/search",
            {
                "part": "snippet",
                "type": "video",
                "maxResults": 1,
                "q": f"{artist} official",
                "videoEmbeddable": "true",
                "videoCategoryId": "10",
                "key": token,
            },
            {"Accept": "application/json"},
        )
        for row in result["items"][:1]:
            vid = row["id"]["videoId"]
            if re.fullmatch("[a-zA-Z0-9_-]{11}", vid):
                return {"title": safe(row["snippet"]["title"]), "video": vid}
        return {}
    if src != "spotify":
        raise Review("Unbekannter Anbieter für Hörproben")
    if profile.get("client"):
        token = spotify(profile["client"], token)
    data = request(
        "https://api.spotify.com/v1/search",
        {"q": artist, "type": "track,artist", "limit": 5},
        {"Authorization": "Bearer " + token},
    )
    output = {}
    for candidate in data.get("artists", {}).get("items", [])[:5]:
        if norm(candidate.get("name")) == norm(artist):
            for image in reversed(candidate.get("images", [])[:6]):
                if locator(image.get("url"), "picture"):
                    output["picture"] = image["url"]
                    break
            break
    for song in data.get("tracks", {}).get("items", [])[:5]:
        if not any(norm(a["name"]) == norm(artist) for a in song.get("artists", [])):
            continue
        if locator(song.get("preview_url"), "preview") and re.fullmatch(
            "[A-Za-z0-9]{22}", song.get("id") or ""
        ):
            output.update(title=safe(song["name"]), preview=song["preview_url"], track=song["id"])
            break
    return output


def persist(db, cache):
    cache = dict(sorted(cache.items(), key=lambda i: -i[1]["at"])[:_CACHE_MAX])
    db.put(CACHE, cache)
    db.put(DUE, min((r["expire"] for r in cache.values()), default=None))


def tick(db):
    now = time.time()
    due = db.get(DUE)
    if due is None or now < due:
        return False
    persist(db, {k: r for k, r in db.get(CACHE, {}).items() if r["expire"] > now})
    return True


def previews(db, ctx, rows, p):
    provider = p.get("provider")
    profile = db.get("discovery", {}).get(provider)
    if provider not in ("youtube", "spotify", "lastfm") or not profile or p.get("consent") is not True:
        raise Review("Gewählten Dienst einrichten und Anfrage bestätigen")
    if not 1 <= len(rows) <= 10:
        raise Review("Bis zu zehn Künstler auswählen")
    scope = digest(profile)
    now = time.time()
    cache = {k: r for k, r in db.get(CACHE, {}).items() if r["expire"] > now}
    samples = []
    image_ttl = db.get("studio24", {}).get("config", {}).get("image_days", 7) * 86400
    for row in rows:
        key = digest([scope, provider, norm(row["artist"])])
        if key not in cache or cache[key].get("media_until", cache[key]["expire"]) <= now:
            try:
                info = query(ctx, row["artist"], provider, profile)
            except (ValueError, TypeError, AttributeError, RuntimeError, KeyError, OSError, IndexError):
                samples.append({"artist": row["artist"], "failed": True})
                continue
            ttl = _CACHE_TTL_HIT if info.get("video") or info.get("preview") else _CACHE_TTL_MISS
            if info.get("picture"):
                if provider == "lastfm":
                    ttl = image_ttl
                info["image_until"] = now + image_ttl
                info["media_until"] = now + ttl
                ttl = max(ttl, image_ttl)
            cache[key] = dict(
                info, at=now, expire=now + ttl, token=secrets.token_hex(16), source=provider, scope=scope
            )
        hit = cache[key]
        public = {k: hit[k] for k in ("title", "video", "track") if k in hit}
        for kind in ("preview", "picture"):
            if kind in hit and (
                kind != "picture" or now < min(hit["at"] + image_ttl, hit.get("image_until", hit["expire"]))
            ):
                public[kind] = "/api/care-audio/radio/" + kind + "/" + hit["token"]
        samples.append(dict(public, artist=row["artist"]))
    persist(db, cache)
    return {"samples": samples}


def serve(handler, kind, token, ops):
    from care24_media import bounds

    with music22.database({"root": ops.root}, write=False) as db:
        record = next((r for r in db.get(CACHE, {}).values() if r["token"] == token), {})
        source = record.get("source", "spotify")
        profile = db.get("discovery", {}).get(source)
        if source not in ("lastfm", "spotify") or source == "lastfm" and kind != "picture":
            raise Review("Unzulässige Bildquelle")
        url = record.get(kind)
        if (
            not profile
            or not db.config["recommendations"]
            or record.get("expire", 0) <= time.time()
            or kind == "preview"
            and record.get("media_until", record.get("expire", 0)) <= time.time()
            or kind == "picture"
            and min(
                record.get("image_until", record.get("expire", 0)),
                record.get("at", 0) + db.get("studio24", {}).get("config", {}).get("image_days", 7) * 86400,
            )
            <= time.time()
            or record.get("scope") != digest(profile)
            or not locator(url, kind)
        ):
            raise Review("Vorschau nicht verfügbar")
    expected = "audio/mpeg" if kind == "preview" else "image/jpeg"
    maximum = 2 * 1024 * 1024 if kind == "preview" else 512 * 1024
    with requests.Session() as session:
        session.trust_env = False
        with session.get(
            url, stream=True, allow_redirects=False, headers={"Accept-Encoding": "identity"}, timeout=(3, 8)
        ) as reply:
            size = int(reply.headers.get("Content-Length", 0))
            if (
                reply.status_code != 200
                or not 1 <= size <= maximum
                or reply.headers.get("Content-Encoding", "identity") != "identity"
                or reply.headers.get("Content-Type", "").split(";")[0].lower() != expected
            ):
                raise Review("Ungültige Vorschau")
            data = bytearray()
            for chunk in reply.iter_content(65536):
                data.extend(chunk)
                if len(data) > size:
                    raise Review("Größe überschritten")
    if len(data) != size or (kind == "picture" and not data.startswith(b"\xff\xd8\xff")):
        raise Review("Unvollständige Vorschau")
    hdr = handler.headers.get("Range")
    part = bounds(hdr, size)
    handler.send_response(416 if not part else 206 if hdr else 200)
    for k, v in [
        ("Content-Type", expected),
        ("Cache-Control", "private, no-store"),
        ("Cross-Origin-Resource-Policy", "same-origin"),
        ("X-Content-Type-Options", "nosniff"),
        ("Content-Security-Policy", "default-src 'none'; sandbox"),
        ("Accept-Ranges", "bytes"),
    ]:
        handler.send_header(k, v)
    if not part:
        handler.send_header("Content-Range", f"bytes */{size}")
        handler.send_header("Content-Length", "0")
        handler.end_headers()
        return
    lo, hi = part
    if hdr:
        handler.send_header("Content-Range", f"bytes {lo}-{hi}/{size}")
    handler.send_header("Content-Length", str(hi - lo + 1))
    handler.end_headers()
    try:
        handler.wfile.write(memoryview(data)[lo : hi + 1])
    except OSError:
        handler.close_connection = True
