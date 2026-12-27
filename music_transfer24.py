"""Direct clear, operator-approved originals with Tubifarry-compatible source requests.
DABMusicDownloadRequest.cs and TripleTripleDownloadRequest.cs ported as a metadata +
single-file state machine. See DISCOVERY24.md. Protected streams are never processed.
"""

import re
import time
from urllib.parse import unquote, urlsplit

import requests

from music22 import require_window
from music_audio import Review, digest, norm
from music_discovery import text
from music_lidarr import origin, positive, request

DIRECT = ("dabmusic", "invidious", "triple")
DEFAULT = {
    "external":"",
    "inclusive":False,
    "peer_retry":0,
    "auto_empty":False,
    "peer_root":"",
    "peer_pattern":"${SOURCE_DIRECTORY}",
    "speed": 0,
    "timeout": 120,
    "retries": 0,
    "deny": {},
    "ignore": "",
    "per_peer": 25,
    "peer_hours": 24,
    "concurrent": 1,
    "codec": "flac",
    "subfolder": "books-audio",
    "peer_subdir": "",
    "peer_hours_limit":24,
    "destination": {},
}


def validate(p, sources):
    rules = DEFAULT | {k: p[k] for k in DEFAULT if k in p}
    for key, lo, hi in [
        ("speed", 0, 1048576),
        ("timeout", 5, 3600),
        ("retries", 0, 3),
        ("peer_retry", 0, 10),
        ("per_peer", 1, 100),
        ("peer_hours", 1, 168),
        ("peer_hours_limit", 1, 168),
        ("concurrent", 1, 25),
    ]:
        if type(rules[key]) is not int or not lo <= rules[key] <= hi:
            raise Review("Grenzen der Übertragung prüfen – " + key)
    if rules['peer_subdir'] not in ('','date','type','date_type','title'):raise Review('Unterordner der Übernahme prüfen')
    if type(rules["auto_empty"]) is not bool:
        raise Review("Bereinigungsoption prüfen")
    if rules["codec"] not in ("mp3", "flac") or not re.fullmatch(r"[A-Za-z0-9_-]{1,60}", rules["subfolder"]):
        raise Review("Codec und relativen Zielnamen prüfen")
    if not isinstance(rules["deny"], dict) or not set(rules["deny"]) <= set(sources):
        raise Review("Sperrlisten prüfen")
    rules["deny"] = {k: text(v, 2000, True) for k, v in rules["deny"].items() if v}
    import discovery25_inclusive
    rules.update(discovery25_inclusive.validate(p))
    rules["ignore"] = text(rules["ignore"], 4000, True)
    if rules["external"]:rules["external"]=origin(text(rules["external"],400))
    targets = rules["destination"]
    if not isinstance(targets, dict) or not set(targets) <= set(DIRECT):
        raise Review("Medienserver prüfen")
    rules["destination"] = {k: origin(text(v, 400)) for k, v in targets.items() if v}
    return rules


def denied(row, source, settings):
    banned = {norm(v) for v in settings.get("deny", {}).get(source, "").split(",") if v.strip()}
    if not banned:
        return False
    return bool(banned & {norm(row.get(k, "") or "") for k in ("title", "ref", "artist", "album")})


def ignored(name, settings):
    return name.strip().casefold() in {v.strip().casefold() for v in settings.get("ignore", "").split(",")}


def quota(db, desc, settings, now, *, replacing=None):
    if ignored(desc["peer"], settings):
        raise Review("Dieser Anbieter ist ausgeschlossen")
    peers = db.get("peer24", {})
    key = digest(desc["peer"].strip().casefold())
    peers = {
        k: [i for i in v if now - i < 604800] for k, v in peers.items() if any(now - i < 604800 for i in v)
    }
    if sum(now - i < settings.get("peer_hours", 24) * 3600 for i in peers.get(key, [])) >= settings.get(
        "per_peer", 25
    ):
        raise Review("Limit für diesen Anbieter erreicht")
    pending = [db.get("transfer:" + j) for j in db.get("transfer-open", []) if j != replacing]
    if sum(j["desc"].get("peer", "").casefold() == desc["peer"].casefold() for j in pending) >= settings.get(
        "concurrent", 1
    ):
        raise Review("Bereits zu viele offene Übernahmen von diesem Anbieter")
    peers.setdefault(key, []).append(now)
    return peers


def target(url, base, allowed):
    # An administrator selects a source and optionally a media origin. Neither
    # the source nor a track response may choose a new host or borrow API tokens.
    url = text(url, 4096)
    if url.startswith("/") and not url.startswith("//"):
        url = base + url
    parts = urlsplit(url)
    clean = unquote(parts.path)
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.username is not None
        or parts.fragment
        or "\\" in url
        or "\\" in clean
        or ".." in clean.split("/")
        or clean != unquote(clean)
        or any(c.isspace() for c in url)
    ):
        raise Review("Ungültige Adresse des Originals")
    for prefix in (base, allowed):
        if prefix and url.startswith(prefix + "/") and parts.netloc == urlsplit(prefix).netloc:
            return url
    raise Review("Medienserver stimmt nicht mit der freigegebenen Adresse überein")


def direct(row, source, base, headers, remote, ctx):
    cfg = remote.get("policy", {})
    ref = row["ref"]
    require_window(ctx)
    if source == "dabmusic":
        metadata = request(base + "/api/track", {"trackId": ref}, headers)
        if str(metadata["id"]) != ref:
            raise Review("Unpassende Track-ID")
        require_window(ctx)
        media = request(base + "/api/stream", {"trackId": ref}, headers)
        url = media["url"]
    elif source == "triple":
        if not re.fullmatch("[a-zA-Z]{2}", remote["scope"]):
            raise Review("Ländercode prüfen")
        rows = request(
            base + "/api/amazon-music/media-from-asin",
            {"asin": ref, "country": remote["scope"].upper(), "codec": cfg.get("codec", "flac")},
            headers,
        )
        entries = [x for x in rows if x.get("asin") == ref]
        if len(entries) != 1 or entries[0].get("streamable", entries[0].get("stremeable")) is not True:
            raise Review("Keine eindeutige verfügbare Aufnahme")
        result = entries[0]
        if result.get("decryptionKey"):
            raise Review("Nur ungeschützte Originale werden unterstützt")
        metadata = result["tags"]
        media = result["streamInfo"]
        url = media["streamUrl"]
    elif source == "invidious":
        result = request(base + "/api/v1/videos/" + ref, {}, headers)
        if result.get("videoId") != ref:
            raise Review("Abweichende Video-ID")
        metadata = {"title": result["title"], "artist": result.get("author")}
        formats = [
            x
            for x in result.get("adaptiveFormats", [])
            if x.get("type", "").split(";")[0] in ("audio/mpeg", "audio/flac", "audio/x-flac", "audio/mp3")
        ]
        if not formats:
            raise Review("Kein freigegebenes MP3- oder FLAC-Original verfügbar")
        media = max(formats, key=lambda r: int(r.get("bitrate") or 0))
        url = media["url"]
    else:
        raise Review("Unbekannte Quelle für Originale")
    if any(
        media.get(k)
        for k in ("pssh", "kid", "drm", "decryptionKey", "cipher", "signatureCipher", "encrypted")
    ):
        raise Review("Nur ungeschützte Originale werden unterstützt")
    if any(row.get(k) and norm(row[k]) != norm(metadata.get(k)) for k in ("title", "artist")):
        raise Review("Künstler oder Titel stimmt nicht überein")
    url = target(url, base, cfg.get("destination", {}).get(source))
    require_window(ctx)
    with requests.Session() as s:
        s.trust_env = False
        with s.head(
            url, headers={"Accept-Encoding": "identity"}, allow_redirects=False, timeout=(4, 10)
        ) as r:
            mime = r.headers.get("Content-Type", "").split(";")[0].casefold()
            ext = {"audio/flac": "flac", "audio/x-flac": "flac", "audio/mpeg": "mp3", "audio/mp3": "mp3"}.get(
                mime
            )
            if r.status_code != 200 or not ext or r.headers.get("Content-Encoding", "identity") != "identity":
                raise Review("Medienserver bestätigt kein Audio-Original")
            size = positive(int(r.headers.get("Content-Length", 0)))
            proof = [
                ref,
                metadata.get("title"),
                metadata.get("artist"),
                metadata.get("isrc"),
                urlsplit(url).netloc,
                urlsplit(url).path,
                r.headers.get("ETag"),
                r.headers.get("Last-Modified"),
            ]
    return {"ext": ext, "size": size, "identity": digest(proof), "direct": True}, url


def throttle(config, size, started):
    rate = config.get("speed", 0)
    deadline = config.get("timeout", 120)
    elapsed = time.monotonic() - started
    delay = max(0, size / (1024 * rate) - elapsed) if rate else 0
    if elapsed + delay > deadline:
        raise Review("Zeitlimit der Übertragung überschritten")
    if delay:
        time.sleep(delay)
