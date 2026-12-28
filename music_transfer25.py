"""Approved, independently checked downloads into the local NVMe work area.

Request sequence and options ported from Tubifarry's DABMusicSessionManager,
DABMusicDownloadRequest, InvidiousDownloadRequest, SponsorBlock,
SubSonicDownloadRequest, TripleTripleDownloadRequest and YouTubeProviderSettings.
No session extraction, signature processing, DRM or protected stream support.
"""

import hashlib
import math
import os
import re
import secrets
import shutil
import stat
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import requests

import codec25
import music22
import music_metadata as meta
import music_transfer24 as extra
from music22 import require_window
from music_audio import Review, digest, mounted, norm, sha256_file, stamp
from music_lidarr import MissingResource, origin, positive, request

STORE = "delivery25:"
QUEUE = "delivery25-open"
RECENT = "delivery25-recent"
ROOT = "delivery"
SOURCES = ("dabmusic", "invidious", "youtube", "triple", "subsonic", "lucida", "spotify", "web", "streamrip")
DEFAULT = {
    "active": False,
    "own_active": False,
    "parallel": 1,
    "retries": 2,
    "before": 0,
    "early_unlimited": False,
    "require_date": False,
    "destination": "",
    "folder": "",
    "chunks": 1,
    "delay_low": 0,
    "delay_high": 0,
    "codec": "original",
    "bitrate": 192,
    "id3": 3,
    "proxy": True,
    "sponsor": "",
    "endpoint": "",
    "media": "",
    "proxy_url": "",
    "priority": 0,
}
MIME = {
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/flac": "flac",
    "audio/x-flac": "flac",
    "audio/mp4": "m4a",
    "audio/aac": "aac",
    "audio/ogg": "ogg",
    "audio/opus": "opus",
    "audio/eac3": "eac3",
    "audio/e-ac-3": "eac3",
    "audio/webm": "webm",
    "audio/wav": "wav",
}
SAFE = re.compile(r"[a-zA-Z0-9_-]{1,128}")
MAX = 512 * 1048576


def settings(p):
    cfg = {k: p.get(k, v) for k, v in DEFAULT.items()}
    for key, lo, hi in [
        ("parallel", 1, 4),
        ("retries", 0, 5),
        ("before", 0, 365),
        ("delay_low", 0, 5000),
        ("delay_high", 0, 5000),
        ("chunks", 1, 4),
        ("bitrate", 64, 320),
        ("id3", 3, 4),
        ("priority", 0, 50),
    ]:
        if type(cfg[key]) is not int or not lo <= cfg[key] <= hi:
            raise Review("Übertragungsoption prüfen · " + key)
    if (
        cfg["codec"] not in ("original", "flac", "mp3", "opus", "eac3")
        or cfg["delay_low"] > cfg["delay_high"]
        or not re.fullmatch(r"[a-zA-Z0-9_-]{0,60}", cfg["folder"])
        or type(cfg["active"]) is not bool
        or type(cfg["own_active"]) is not bool
        or type(cfg["proxy"]) is not bool
    ):
        raise Review("Verzeichnis, Format, Erlaubnis oder Wartezeit prüfen")
    meta.destination_parts(cfg["destination"])
    if type(cfg["early_unlimited"]) is not bool or type(cfg["require_date"]) is not bool:
        raise Review("Freigabe für vorzeitige Übertragung prüfen")
    for key in ("endpoint", "media", "sponsor", "proxy_url"):
        if cfg[key]:
            cfg[key] = origin(cfg[key])
            if key == "proxy_url" and not cfg[key].startswith("https://"):
                raise Review("HTTPS-Proxy verwenden")
    return cfg


def session(url, user, password):
    # Tubifarry DABMusicSessionManager.Login + ExtractSessionCookie.
    if not url.startswith("https://") or not password or not re.fullmatch(r"[^\s@]+@[^\s@]+", user):
        raise Review("DAB-Anmeldung erfordert HTTPS, E-Mail und Passwort")
    with requests.Session() as s:
        s.trust_env = False
        with s.post(
            url + "/api/auth/login",
            json={"email": user, "password": password},
            timeout=(4, 15),
            stream=True,
            allow_redirects=False,
        ) as response:
            cookie = response.cookies.get("session")
            if (
                response.status_code != 200
                or not cookie
                or not re.fullmatch(r"[A-Za-z0-9_+=.:%/-]{1,4096}", cookie)
            ):
                raise Review("DAB-Sitzung nicht bestätigt")
            return "session=" + cookie


def origin_key(db, src):
    profile = db.get("discovery", {}).get(src)
    if not profile:
        raise Review("Musikquelle zuerst einrichten")
    from providers31 import scope_profile
    return digest([scope_profile(profile), db.config])


def current(db, src):
    profile = db.get(STORE + src, {})
    scope = origin_key(db, src)
    return profile if profile.get("scope") == scope else {"config": dict(DEFAULT), "scope": scope}


def config(db, ctx, src, p):
    old = current(db, src)
    if digest(old) != p.get("revision") or p.get("confirm") is not True:
        raise Review("Übertragungsprofil neu laden und bestätigen")
    cfg = settings(p)
    if cfg["own_active"] and src not in ("lucida", "streamrip", "youtube"):
        raise Review("Eigene Katalogzuordnung für diese Quelle nicht verfügbar")
    if src != "triple" and cfg["codec"] in ("opus", "eac3"):
        raise Review("Opus und E-AC-3 als Original für TripleTriple auswählen")
    if cfg["sponsor"] and src not in ("invidious", "youtube"):
        raise Review("SponsorBlock ist für Videoquellen vorgesehen")
    if cfg["active"] and (src in ("youtube", "streamrip") and not cfg["endpoint"]):
        raise Review("Adresse des freigegebenen Medienservers angeben")
    val = {"scope": old["scope"], "config": cfg}
    for secret in ("proxy_secret", "media_secret"):
        host = "proxy_url" if secret == "proxy_secret" else "endpoint"
        raw = p.get(secret, "")
        if not isinstance(raw, str) or len(raw) > 1024 or any(not 33 <= ord(c) <= 126 for c in raw):
            raise Review("Zugangsdaten prüfen")
        if raw:
            if not cfg[host].startswith("https://") or secret == "proxy_secret" and ":" not in raw:
                raise Review("Zugangsdaten erfordern HTTPS und einen passenden Zugang")
            val[secret] = ctx["seal"](raw)
        elif old["config"][host] == cfg[host] and old.get(secret) and not p.get("forget"):
            val[secret] = old[secret]
    db.put(STORE + src, val)


def public(db, src):
    val = current(db, src)
    queue = [db.get(STORE + "job:" + k) for k in db.get(RECENT, [])]
    fields = ("id", "title", "source", "status", "note", "updated", "not_before", "entries", "tries")
    return {
        "config": DEFAULT | val["config"],
        "revision": digest(val),
        "proxy_secret": bool(val.get("proxy_secret")),
        "media_secret": bool(val.get("media_secret")),
        "rows": [
            {k: j[k] for k in fields if k in j}
            for j in queue
            if j and j["source"] == src and j["scope"] == val["scope"]
        ],
    }


def exclude_drm(*rows):
    for row in rows:
        if any(
            row.get(k)
            for k in (
                "kid",
                "pssh",
                "drm",
                "decryptionKey",
                "cipher",
                "signatureCipher",
                "encrypted",
                "isDrmProtected",
                "hls",
                "manifest",
            )
        ):
            raise Review("Nur ungeschützte Dateien sind zugelassen")


def options(cfg, ctx):
    proxy = cfg["config"]["proxy_url"]
    if not proxy:
        return {}
    if cfg.get("proxy_secret"):
        from urllib.parse import quote

        user, pwd = ctx["unseal"](cfg["proxy_secret"]).split(":", 1)
        proxy = "https://" + quote(user, safe="") + ":" + quote(pwd, safe="") + "@" + proxy[8:]
    return {"proxies": {"https": proxy, "http": proxy}}


def segments(cfg, video, ctx):
    if not cfg["sponsor"]:
        return []
    require_window(ctx)
    try:
        # TypNull/Tubifarry, YouTube/SponsorBlock.cs, GetSegmentsAsync.
        data = request(
            cfg["sponsor"] + "/api/skipSegments",
            {"videoID": video, "category": "music_offtopic", "actionType": "skip"},
            {},
        )
    except MissingResource:
        return []
    if not isinstance(data, list) or len(data) > 32:
        raise Review("Ungültige Segmentliste")
    rows = []
    for item in data:
        if item.get("category") != "music_offtopic" or item.get("actionType", "skip") != "skip":
            continue
        a, b = map(float, item["segment"])
        if not 0 <= a < b <= 14400:
            raise Review("Ungültiger Segmentbereich")
        rows.append([round(a, 3), round(b, 3)])
    # Merge overlapping cuts before building the bounded filter.
    merged = []
    for a, b in sorted(rows):
        if merged and merged[-1][1] >= a:
            merged[-1][1] = max(b, merged[-1][1])
        else:
            merged.append([a, b])
    return merged


def validate_match(row, metadata):
    for k in ("title", "artist"):
        if row.get(k) and norm(row[k]) != norm(metadata.get(k)):
            raise Review("Titel oder Interpret hat sich geändert")


def date_gate(date, before, require=False):
    # Tubifarry IndexerSettings.EarlyReleaseLimit is nullable. Zero always means release day.
    if date in (None, ""):
        if require:
            raise Review("Erscheinungsdatum fehlt. Auftrag bis zur Klärung zurückstellen.")
        return 0
    if before is None:
        return 0
    if isinstance(date, bool):
        raise Review("Ungültiges Veröffentlichungsdatum")
    try:
        if isinstance(date, str):
            d = datetime.fromisoformat(date)
            date = (d if d.tzinfo else d.replace(tzinfo=UTC)).timestamp()
        if not math.isfinite(date) or date > 4102444800:
            raise ValueError()
        return max(0, int(date) - before * 86400)
    except (TypeError, ValueError, OverflowError, OSError) as exc:
        raise Review("Veröffentlichungsdatum prüfen") from exc


def video(entry, cfg, ref, row, base):
    if entry["videoId"] != ref:
        raise Review("Abweichende Video-ID")
    validate_match(row, {"title": entry["title"], "artist": entry.get("author")})
    formats = []
    for stream in entry.get("adaptiveFormats", []):
        mime = stream.get("type", "").split(";")[0]
        if mime not in MIME or cfg["codec"] == "original" and MIME[mime] not in ("flac", "mp3"):
            continue
        if cfg["codec"] == "flac" and MIME[mime] != "flac":
            continue
        try:
            exclude_drm(entry, stream)
            url = extra.target(stream["url"], base, cfg["media"])
        except (KeyError, Review):
            continue
        formats.append((int(stream.get("bitrate") or 0), url))
    if not formats:
        raise Review("Kein freigegebenes Audioformat verfügbar. Gegebenenfalls MP3-Konvertierung aktivieren.")
    return max(formats)[1]


def resolve(ctx, src, row, profile, account):
    from music_transfer22 import client

    cfg = profile["config"]
    ref = row["ref"]
    if not SAFE.fullmatch(ref) or row.get("kind") != "track":
        raise Review("Nur Titel mit eindeutiger ID auswählen")
    require_window(ctx)
    base, params, headers = client(account, ctx, src)
    media_headers = {"Accept-Encoding": "identity"}
    extra_meta = {}
    media_params = {}
    date = row.get("release_date")
    original = None
    if src in ("youtube", "invidious"):
        if src == "youtube":
            base = cfg["endpoint"]
            headers = {"Accept": "application/json"}
            if profile.get("media_secret"):
                headers["Authorization"] = "Bearer " + ctx["unseal"](profile["media_secret"])
        result = request(base + "/api/v1/videos/" + ref, {"local": str(cfg["proxy"]).lower()}, headers)
        date = result.get("published") or date
        url = video(result, cfg, ref, row, base)
        extra_meta["segments"] = segments(cfg, ref, ctx)
    elif src == "subsonic":
        response = request(base + "/rest/getSong.view", dict(params, id=ref, f="json"), headers)[
            "subsonic-response"
        ]
        item = response["song"]
        if response["status"] != "ok" or str(item["id"]) != ref or item.get("isVideo"):
            raise Review("Song nicht verfügbar")
        validate_match(row, item)
        exclude_drm(item)
        media_params = dict(params, id=ref)
        media_headers.update({k: v for k, v in headers.items() if k != "Accept"})
        original = positive(item["size"])
        url = base + "/rest/download.view"
        released = item.get("releaseDate") or {}
        if (
            isinstance(released, dict)
            and released.get("year")
            and released.get("month")
            and released.get("day")
        ):
            date = f"{int(released['year']):04d}-{int(released['month']):02d}-{int(released['day']):02d}"
        extra_meta["source_ext"] = str(item["suffix"]).lower()
        extra_meta["duration"] = item.get("duration")
        if row.get("libraryProof32"):
            import library32
            if library32.song_proof(item)!=row["libraryProof32"]:
                raise Review("Ausgabe, Position oder Audioqualität hat sich geändert")
    elif src == "dabmusic":
        result = request(base + "/api/track", {"trackId": ref}, headers)
        if str(result["id"]) != ref:
            raise Review("Track-ID geändert")
        validate_match(row, result)
        date = result.get("releaseDate") or date
        require_window(ctx)
        stream = request(base + "/api/stream", {"trackId": ref}, headers)
        exclude_drm(result, stream)
        url = extra.target(stream["url"], base, cfg["media"])
    elif src == "triple":
        if not re.fullmatch("[a-zA-Z]{2}", account["scope"]):
            raise Review("Ländercode prüfen")
        results = request(
            base + "/api/amazon-music/media-from-asin",
            {
                "asin": ref,
                "country": account["scope"].upper(),
                "codec": "flac" if cfg["codec"] == "original" else cfg["codec"],
            },
            headers,
        )
        matches = [i for i in results if i.get("asin") == ref]
        if len(matches) != 1 or matches[0].get("streamable", matches[0].get("stremeable")) is not True:
            raise Review("Aufnahme nicht eindeutig verfügbar")
        record = matches[0]
        validate_match(row, record["tags"])
        date = record["tags"].get("releaseDate") or date
        exclude_drm(record, record["streamInfo"])
        url = extra.target(record["streamInfo"]["streamUrl"], base, cfg["media"])
    else:
        # A collection owner may publish an explicit permission manifest for a track.
        # Never pass API tokens from an unrelated catalogue to this provider.
        if src in ("lucida", "spotify", "streamrip"):
            base = cfg["endpoint"]
            if not base:
                raise Review("Medienserver für eigene Originale einstellen")
            headers = {}
            if profile.get("media_secret"):
                headers["Authorization"] = "Bearer " + ctx["unseal"](profile["media_secret"])
        provider = row.get("provider", src)
        if not SAFE.fullmatch(provider):
            raise Review("Unbekannter Katalog")
        route = base + "/originals/" + provider + "/" + ref
        quality = account.get("quality", 0)
        args = {"quality": ("original", "16-44", "24-96", "24-192")[quality]} if quality else {}
        result = request(route + ".json", args, headers)
        if quality:
            depth, rate = [(0, 0), (16, 44100), (24, 96000), (24, 192000)][quality]
            if (
                result.get("bitDepth") != depth
                or result.get("sampleRate") != rate
                or result.get("suffix") != "flac"
            ):
                raise Review("Angeforderte verlustfreie Qualität ist nicht verfügbar")
            extra_meta.update(requested_bits=depth, requested_rate=rate)
        exclude_drm(result)
        if (
            result.get("authorized") is not True
            or str(result["id"]) != ref
            or result["source"] != provider
            or not re.fullmatch("[0-9a-f]{64}", result.get("sha256", ""))
        ):
            raise Review("Das Original wurde nicht verifiziert oder freigegeben")
        validate_match(row, result)
        url = extra.target(result.get("url") or route + "." + result["suffix"], base, cfg["media"])
        if url.startswith(base + "/"):
            media_headers.update({k: v for k, v in headers.items() if k != "Accept"})
        date = result.get("releaseDate") or date
        original = positive(result["size"])
        extra_meta.update(checksum=result["sha256"], source_ext=result["suffix"].lower())
    require_window(ctx)
    if original is None:
        with requests.Session() as s:
            s.trust_env = False
            with s.head(
                url, headers=media_headers, allow_redirects=False, timeout=(4, 12), **options(profile, ctx)
            ) as r:
                mime = r.headers.get("Content-Type", "").split(";")[0].casefold()
                if (
                    r.status_code != 200
                    or mime not in MIME
                    or r.headers.get("Content-Encoding", "identity") != "identity"
                ):
                    raise Review("Kein eindeutiges Audio-Original")
                original = positive(int(r.headers.get("Content-Length", 0)))
                extra_meta.update(
                    source_ext=MIME[mime], etag=r.headers.get("ETag"), modified=r.headers.get("Last-Modified")
                )
    ext = extra_meta["source_ext"]
    if ext not in set(MIME.values()) | {"opus", "oga"}:
        raise Review("Audioformat nicht freigegeben")
    dest = ext if cfg["codec"] == "original" else cfg["codec"]
    # TripleTripleDownloadRequest uses FLAC, Opus or E-AC-3 as a request
    # parameter. Preserve the selected original, never fake an upgrade.
    if dest in ("opus", "eac3"):
        valid = ("ogg", "oga", "opus") if dest == "opus" else ("eac3",)
        if src != "triple" or ext not in valid:
            raise Review("Der Server liefert den gewählten Originalcodec nicht")
    elif dest not in ("flac", "mp3") or dest == "flac" and ext not in ("flac", "wav"):
        raise Review("Kein passendes Ausgabeformat. Verlustbehaftete Quellen benötigen ein MP3-Ziel.")
    if extra_meta.get("segments") and cfg["codec"] == "original":
        raise Review("Für den Zuschnitt ein Ausgabeformat festlegen")
    desc = {
        "size": original,
        "output": dest,
        "ref": ref,
        "source": src,
        "not_before": date_gate(
            date, None if cfg.get("early_unlimited") else cfg["before"], cfg.get("require_date", False)
        ),
        **extra_meta,
    }
    return desc, (url, media_params, media_headers)


def checked(db, ctx, src, own=False):
    require_window(ctx)
    profile = current(db, src)
    limits = db.get("transfer-settings", {})
    if (
        not profile["config"].get("own_active" if own else "active")
        or src not in limits.get("enabled", [])
        or not db.config["enabled"]
        or not db.config["recommendations"]
    ):
        raise Review("Empfehlungen, Übernahmequelle und Übertragungsprofil aktivieren")
    return profile, limits, db.get("discovery")[src]


def preview(db, ctx, src, p, confirm):
    from music_discovery import selection

    library = "library32" in p
    if library and "own" in p:
        raise Review("Nur eine Originalquelle pro Auftrag auswählen")
    own = "own" in p or library
    profile, limits, account = checked(db, ctx, src, own)
    source, rows = selection(db, p)
    if source != src or not 1 <= len(rows) <= min(20, limits["count"]):
        raise Review("Passende Einzeltitel einer Quelle innerhalb des Mengenlimits auswählen")
    if own:
        import ownmedia31
        choices = None
        if library:
            import library32
            choices = library32.options(db, ctx, src, rows, profile, limits, account)
        rows, originals = ownmedia31.expand(db, src, rows, p["library32" if library else "own"],
                                           profile, limits, account, library=choices)
    descriptors = []
    identifiers = []
    for i, row in enumerate(rows):
        if extra.denied(row, src, limits) or any(norm(x) in norm(row["title"]) for x in db.config["exclude"]):
            raise Review("Titel steht auf einer Ausschlussliste")
        identity = [src, account["url"], row["ref"]]
        if own and originals[i]["catalog"]["kind"] == "album":
            identity.append(ownmedia31.position(originals[i]))
        key = "transfer-id:" + digest(identity)
        if row.get("provider"):
            if db.get(key):
                raise Review("Original bereits in einem Auftrag enthalten")
            key = "transfer-id:" + digest(identity + [row["provider"]])
        if db.get(key) or key in identifiers:
            raise Review("Original bereits in einem Auftrag enthalten")
        if own:
            desc = originals[i]
            audio_key = ("transfer-id:" + digest(["subsonic", desc["library"], desc["id"]])
                         if library else "transfer-own:" + desc["checksum"])
            if db.get(audio_key) or audio_key in identifiers:
                raise Review("Eigene Aufnahme bereits in einem Auftrag enthalten")
            identifiers.append(audio_key)
        else:
            desc, _ = resolve(ctx, src, row, profile, account)
        from imports25_audio import allowed

        if desc["output"] in ("opus", "eac3") and "." + desc["output"] not in allowed(db):
            raise Review("Für Opus oder E-AC-3 zuerst weitere Importformate erlauben")
        if desc["output"] not in (*db.config["formats"], "opus", "eac3") or not 0 < desc["size"] <= min(
            MAX, limits["mb"] * 1048576
        ):
            raise Review("Format- oder Größenlimit prüfen")
        descriptors.append(desc)
        identifiers.append(key)
    size = sum(x["size"] for x in descriptors)
    if size > min(2**30, db.config["max_mb"] * 1048576):
        raise Review("Stapel zu groß für den Arbeitsbereich")
    cfg = profile["config"]
    not_before = max(x["not_before"] for x in descriptors)
    now = time.time()
    proof = digest([profile, limits, p["batch"], rows, descriptors])
    if not confirm:
        db.put(STORE + "preview", {"at": now, "key": proof})
        return {
            "key": proof,
            "count": len(rows),
            "size": size,
            "not_before": not_before,
            "folder": "/".join(meta.destination_parts(cfg.get("destination", ""))) or "Einzelimporte",
            "host": "Eigene OpenSubsonic-Bibliothek" if library else "Eigene Aufnahmen" if own else cfg["endpoint"] or account["url"],
            "titles": [r["title"] for r in rows],
            "cuts": sum(len(r.get("segments", [])) for r in descriptors),
        }
    prev = db.get(STORE + "preview", {})
    if (
        p.get("authorized") is not True
        or prev.get("key") != proof
        or p.get("key") != proof
        or not 0 <= now - prev["at"] < 900
    ):
        raise Review("Vorschau und Berechtigung erneut bestätigen")
    recent = [a for a in db.get("transfer-quota", []) if now - a < 86400]
    pending = db.get(QUEUE, [])
    if len(pending) >= 15 or len(rows) + sum(now - a < limits["seconds"] for a in recent) > limits["count"]:
        raise Review("Mengenlimit für Übernahmen erreicht")
    ident = secrets.token_hex(16)
    job = {
        "id": ident,
        "scope": profile["scope"],
        "own": own,
        "library32": library,
        **({"reservations33": identifiers} if library else {}),
        "profile": digest([profile, limits]),
        "source": src,
        "title": rows[0]["title"] + (" + " + str(len(rows) - 1) if len(rows) > 1 else ""),
        "rows": rows,
        "descriptors": descriptors,
        "entries": [],
        "not_before": not_before,
        "status": "queued",
        "note": "Im Medienfenster vorgemerkt",
        "updated": now,
        "tries": 0,
    }
    db.db.execute("BEGIN IMMEDIATE")
    try:
        for label in identifiers:
            if db.get(label):
                raise Review("Aufnahme bereits vorgemerkt")
            db.put(label, ident)
        db.put(QUEUE, pending + [ident])
        db.put(RECENT, list(dict.fromkeys([ident, *pending, *db.get(RECENT, [])]))[:100])
        db.put(STORE + "job:" + ident, job)
        db.put("transfer-quota", recent + [now] * len(rows))
        db.put(STORE + "preview", {})
        db.db.commit()
    except Exception:
        db.db.rollback()
        raise
    return public(db, src)


def download(ctx, profile, limits, desc, origin_data, path):
    url, params, headers = origin_data
    cfg = profile["config"]
    size = desc["size"]
    pieces = min(size, cfg["chunks"])
    sha = hashlib.sha256()
    start = time.monotonic()
    with requests.Session() as s, path.open("xb") as f:
        s.trust_env = False
        for i in range(pieces):
            lo, hi = i * size // pieces, (i + 1) * size // pieces - 1
            if cfg["delay_high"]:
                ms = cfg["delay_low"] + secrets.randbelow(cfg["delay_high"] - cfg["delay_low"] + 1)
                time.sleep(ms / 1000)
            require_window(ctx)
            h = dict(headers)
            if pieces > 1:
                h["Range"] = f"bytes={lo}-{hi}"
            if desc.get("etag"):
                h["If-Match"] = desc["etag"]
            with s.get(
                url,
                params=params,
                headers=h,
                timeout=(4, 15),
                stream=True,
                allow_redirects=False,
                **options(profile, ctx),
            ) as r:
                mime = r.headers.get("Content-Type", "").split(";")[0].casefold()
                if (
                    r.status_code != (206 if pieces > 1 else 200)
                    or mime not in MIME
                    and mime != "application/octet-stream"
                    or r.headers.get("Content-Encoding", "identity") != "identity"
                    or int(r.headers.get("Content-Length", hi - lo + 1)) != hi - lo + 1
                    or (pieces > 1 and r.headers.get("Content-Range") != f"bytes {lo}-{hi}/{size}")
                    or (desc.get("etag") and r.headers.get("ETag") != desc["etag"])
                ):
                    raise Review("Antwort oder Bytebereich des Originals hat sich geändert")
                for block in r.iter_content(131072):
                    require_window(ctx)
                    if len(block) + f.tell() > hi + 1:
                        raise Review("Quelle hat zu viele Daten geliefert")
                    extra.throttle(limits, f.tell() + len(block), start)
                    f.write(block)
                    sha.update(block)
                if f.tell() != hi + 1:
                    raise Review("Unvollständige Übertragung")
        f.flush()
        os.fsync(f.fileno())
    if desc.get("checksum") and sha.hexdigest() != desc["checksum"]:
        raise Review("Original weicht von freigegebener Prüfsumme ab")
    return sha.hexdigest()


def convert(ctx, cfg, desc, row, path, limit):
    from discovery24_audio import GROUPS, INPUTS, probe, source_args
    from music_audio import verify_copy

    require_window(ctx)
    ext = desc["source_ext"]
    if ext in ("mp3", "flac"):
        proof = verify_copy(path)
        if desc.get("scope32"):
            from ownmedia31 import number
            tags = proof["tags"]
            if (norm(tags.get("title")) != norm(desc["title"])
                or (desc.get("duration33") and abs(proof["samples"]/proof["rate"] - desc["duration33"]) > 1)
                or norm(tags.get("artist") or tags.get("albumartist")) != norm(desc["artist"])
                or (tags.get("album") and desc["album"] and norm(tags["album"]) != norm(desc["album"]))
                or any(tags.get(k+"number") and desc[k] and number(tags[k+"number"]) != desc[k]
                       for k in ("track","disc"))):
                raise Review("Datei und bestätigter Bibliothekstitel stimmen nicht überein")
        if desc.get("pcm") and desc["pcm"] != proof["pcm"]:
            raise Review("Die Tonspur entspricht nicht dem geprüften Original")
        if desc.get("requested_bits") and (proof["bits"], proof["rate"]) != (
            desc["requested_bits"],
            desc["requested_rate"],
        ):
            raise Review("Die tatsächliche Bit- oder Abtastrate weicht von der freigegebenen Qualität ab")
    else:
        info = probe(path, GROUPS)
        if desc["output"] in ("opus", "eac3"):
            if info["codec"] != desc["output"] or path.stat().st_size > limit:
                raise Review("Die Tonspur stimmt mit dem gewählten Originalformat nicht überein")
            if ext == desc["output"]:
                return path
            target = path.with_name("converted." + desc["output"])
            os.link(path, target, follow_symlinks=False)
            path.unlink()
            return target
    if cfg["codec"] == "original":
        return path
    target = path.with_name("converted." + desc["output"])
    demux = ext if ext in ("mp3", "flac") else INPUTS[ext][0]
    cmd = [
        codec25.program("ffmpeg"),
        "-hide_banner",
        "-v",
        "error",
        "-nostdin",
        "-xerror",
        "-max_alloc",
        "33554432",
        "-threads",
        "1",
        "-protocol_whitelist",
        "file",
        *source_args(path, demux),
        "-map",
        "0:a:0",
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
        "-vn",
        "-sn",
        "-dn",
        "-threads",
        "1",
    ]
    if desc.get("segments"):
        expr = "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in desc["segments"])
        cmd += ["-af", f"aselect='not({expr})',asetpts=N/SR/TB"]
    for field in ("title", "artist", "album"):
        if row.get(field):
            cmd += ["-metadata", field + "=" + row[field]]
    if desc["output"] == "mp3":
        cmd += [
            "-ac",
            "2",
            "-c:a",
            "libmp3lame",
            "-b:a",
            str(cfg["bitrate"]) + "k",
            "-id3v2_version",
            str(cfg["id3"]),
        ]
    else:
        cmd += ["-c:a", "flac"]
    # -fs alone can succeed after truncation. Reject outputs approaching the cap.
    cmd += ["-fs", str(limit + 1048576), "-n", str(target)]
    result = subprocess.run(
        cmd,
        check=False,
        stdin=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        timeout=300,
    )
    if result.returncode or not 0 < target.stat().st_size <= limit:
        raise Review("Konvertierung fehlgeschlagen oder Zieldatei zu groß")
    require_window(ctx)
    verify_copy(target)
    return target


def workspace(cfg, src):
    stage = mounted(music22.STAGE)
    for name in (ROOT, cfg["folder"] or src):
        if not re.fullmatch("[a-zA-Z0-9_-]{1,60}", name):
            raise Review("Eingangsname prüfen")
        stage = stage / name
        stage.mkdir(mode=0o700, exist_ok=True)
        s = stage.lstat()
        if not stat.S_ISDIR(s.st_mode) or s.st_mode & 0o077 or s.st_uid != os.geteuid():
            raise Review("Eigener privater NVMe-Eingang erforderlich")
    return stage


def save_receipt(db, job):
    job["updated"] = time.time()
    db.put(STORE + "job:" + job["id"], job)


def work(db, ctx, job):
    own = job.get("own", False)
    profile, limits, account = checked(db, ctx, job["source"], own)
    if job["profile"] != digest([profile, limits]):
        raise Review("Quellenprofil oder Übertragungsgrenzen geändert")
    if job.get("library32"):
        import library32
        library32.recheck(db, ctx, job)
    cfg = profile["config"]
    if cfg["codec"] in ("opus", "eac3"):
        from imports25_audio import allowed

        if "." + cfg["codec"] not in allowed(db):
            raise Review("Freigabe für weitere Audioformate zurückgenommen")
    count = len(job["rows"])
    limit = min(MAX, limits["mb"] * 1048576)
    src = job["source"]
    original = cfg["codec"] == "original"
    if job.get("library32"):
        library32.capacity(db, count, sum(r["size"] for r in job["descriptors"]) if original else 0)
    root = workspace(cfg, src)
    needed = (library32.remaining(root, job["descriptors"]) if job.get("library32")
              else sum(r["size"] for r in job["descriptors"]))
    if shutil.disk_usage(root).free < needed + (0 if original else count * limit) + 134217728:
        raise Review("Zu wenig freier Speicher für den Transfer")
    with tempfile.TemporaryDirectory(dir=root, prefix="received-") as name:
        # Metadata and credentials are only used by this job. Workers never share database handles.
        def fetch(i):
            row = job["rows"][i]
            desc, data = resolve(ctx, src, row, profile, account)
            if desc != job["descriptors"][i]:
                raise Review("Quelle hat sich seit Bestätigung verändert")
            folder = Path(name) / str(i)
            folder.mkdir(mode=0o700)
            path = folder / ("source." + desc["source_ext"])
            download(ctx, profile, limits, desc, data, path)
            return path

        if own:
            import ownmedia31
            paths = []
            for i, desc in enumerate(job["descriptors"]):
                folder = Path(name) / str(i)
                folder.mkdir(mode=0o700)
                path = folder / ("source." + desc["source_ext"])
                if job.get("library32"):
                    import library32
                    paths.append(library32.materialize(db,ctx,desc,job["rows"][i],profile,limits,path,root))
                    if (db.get("transfer-own:" + desc["checksum"])
                            or any(r["checksum"] == desc["checksum"] for r in job["descriptors"][:i])):
                        raise Review("Original bereits in einem Auftrag enthalten")
                    if i + 1 < count and not desc.get("cached34"):
                        library32.stage(root, desc, path)
                        save_receipt(db, job)
                else:
                    paths.append(ownmedia31.materialize(db, ctx, desc, path))
            if job.get("library32"):
                for desc, path in zip(job["descriptors"], paths, strict=True):
                    library32.consume(root, desc, path)
                save_receipt(db, job)
        else:
            with ThreadPoolExecutor(max_workers=cfg["parallel"]) as pool:
                paths = list(pool.map(fetch, range(count)))
        # Only one full decoder runs at a time under the shared memory limit.
        if job.get("library32"):
            before = [stamp(path.lstat()) for path in paths]
        outputs = [
            convert(ctx, cfg, job["descriptors"][i], job["rows"][i], path, limit)
            for i, path in enumerate(paths)
        ]
        total = sum(v.stat().st_size for v in outputs)
        if total > db.config["max_mb"] * 1048576:
            raise Review("Ausgabe überschreitet das Speicherlimit")
        if job.get("library32"):
            # Keep all receipts private until the last independent file has been verified.
            if before != [stamp(path.lstat()) for path in paths]:
                raise Review("Original während der Audioaufbereitung verändert")
            if not original:
                library32.capacity(db, count, total)
            rows = []
            for output, source, desc in zip(outputs, job["rows"], job["descriptors"], strict=True):
                require_window(ctx)
                title = re.sub(r"[/\\\x00-\x1f]", "-", source["title"])[:200]
                size = output.stat().st_size
                row = meta.create(db, title + output.suffix, size, destination=cfg.get("destination", ""))
                rows.append(dict(row, status="ready", bytes=size, hash=desc["checksum"] if original else sha256_file(output),
                                 transfer=job["id"], source=src, catalogue31=source["catalogue31"],
                                 original31=desc["checksum"], number31=source["number31"], disc31=source["disc31"]))
            job.update(status="copying", note="Arbeitskopien werden registriert", register33=rows)
            save_receipt(db, job)
            for output, row in zip(outputs, rows, strict=True):
                require_window(ctx)
                os.link(output, meta.path_of(row), follow_symlinks=False)
                output.unlink()
            library32.publish(db, ctx, job)
            return
        job.update(status="copying", note="Arbeitskopien werden registriert")
        save_receipt(db, job)
        for i, output in enumerate(outputs):
            require_window(ctx)
            source = job["rows"][i]
            size = output.stat().st_size
            title = re.sub(r"[/\\\x00-\x1f]", "-", source["title"])[:200]
            row = meta.create(db, title + output.suffix, size, destination=cfg.get("destination", ""))
            dest = meta.path_of(row)
            sha = sha256_file(output)
            os.link(output, dest, follow_symlinks=False)
            output.unlink()
            if dest.stat().st_nlink != 1 or sha256_file(dest) != sha:
                raise Review("Arbeitskopie hat sich geändert")
            row.update(status="ready", bytes=size, hash=sha, transfer=job["id"], source=src)
            if own:
                row.update(catalogue31=source["catalogue31"], original31=job["descriptors"][i]["checksum"],
                           number31=source["number31"], disc31=source["disc31"])
            meta.store(db, row)
            job["entries"].append(row["id"])
            save_receipt(db, job)
    job.update(status="ready", note="Audio geprüft. Unter Einzelimporte freigeben.")


def tick(db, ctx):
    if not db.config["enabled"] or not ctx["media_allowed"]() or db.pending():
        return False
    ids = db.get(QUEUE, [])
    jobs = [db.get(STORE + "job:" + key) for key in ids]
    for j in sorted(
        jobs, key=lambda r: -db.get(STORE + r["source"], {}).get("config", {}).get("priority", 0)
    ):
        if j.get("not_before", 0) > time.time():
            continue
        if j["status"] == "copying" and j.get("library32") and j.get("register33"):
            import library32
            try:
                library32.publish(db, ctx, j)
            except (ValueError, KeyError, TypeError, OSError, RuntimeError):
                j.update(status="review", interrupted=True,
                         note="Stapel unvollständig, geändert oder gesperrt. Arbeitskopien prüfen.")
        elif j["status"] == "queued":
            try:
                work(db, ctx, j)
            except (
                ValueError,
                TypeError,
                KeyError,
                AttributeError,
                RuntimeError,
                OSError,
                TimeoutError,
                subprocess.SubprocessError,
                IndexError,
            ) as exc:
                retries = (
                    current(db, j["source"])["config"]["retries"]
                    if db.get("discovery", {}).get(j["source"])
                    else 0
                )
                if (
                    isinstance(exc, (requests.RequestException, RuntimeError, TimeoutError))
                    and not isinstance(exc, requests.exceptions.SSLError)
                    and not re.fullmatch(r"Dienst meldet HTTP (?:400|401|403|404|405|410)", str(exc))
                    and j["status"] == "queued"
                    and j["tries"] < retries
                ):
                    j["tries"] += 1
                    j.update(
                        not_before=time.time() + min(3600, 60 * 2 ** (j["tries"] - 1)),
                        note="Erneuter Versuch vorgemerkt",
                    )
                else:
                    j.update(
                        status="review",
                        interrupted=j["status"] == "copying",
                        note=str(exc)
                        if isinstance(exc, Review)
                        else "Übertragung nicht bestätigt. Profil und Arbeitskopien prüfen.",
                    )
        elif j["status"] == "copying":
            j.update(
                status="review",
                interrupted=True,
                note="Unterbrochene Registrierung. Eingänge vor Wiederholung prüfen.",
            )
        if j.get("library32") and j["status"] == "review":
            import library32
            library32.discard(j)
        # Library publication already committed the ready receipt with its entries.
        if not (j.get("library32") and j["status"] == "ready"):
            save_receipt(db, j)
        if j["status"] != "queued":
            db.put(QUEUE, [key for key in ids if key != j["id"]])
        return True
    return False


def handle(db, ctx, action, p):
    src = p["source"]
    if src not in SOURCES:
        raise Review("Übernahmequelle unbekannt")
    if action == "get":
        return public(db, src)
    if action == "library32":
        import library32
        return library32.candidates(db,ctx,src,p)
    if action == "release34":
        import library32
        return library32.release(db,ctx,src,p)
    if action == "own_list":
        import ownmedia31
        return ownmedia31.candidates(db, ctx, src, p)
    if action == "save":
        config(db, ctx, src, p)
        return public(db, src)
    if action in ("preview", "confirm"):
        return preview(db, ctx, src, p, action == "confirm")
    if action == "retry" and p.get("confirm") is True:
        job = db.get(STORE + "job:" + p["id"])
        if not job or job["source"] != src:
            raise Review("Übernahme vor Wiederholung prüfen")
        profile, limits, _ = checked(db, ctx, src, job.get("own", False))
        if job.get("library32"):
            import library32
            library32.recheck(db, ctx, job)
        if (
            job["source"] != src
            or job["status"] != "review"
            or job["entries"]
            or job["profile"] != digest([profile, limits])
            or len(db.get(QUEUE, [])) >= 15
            or job.get("interrupted")
        ):
            raise Review("Übernahme vor Wiederholung prüfen")
        job.update(status="queued", tries=0, note="Erneut vorgemerkt")
        with db.db:
            if not db.db.in_transaction:
                db.db.execute("BEGIN IMMEDIATE")
            save_receipt(db, job)
            db.put(QUEUE, list(dict.fromkeys([*db.get(QUEUE, []), job["id"]])))
        return public(db, src)
    raise Review("Unbekannte Aktion für Übernahmen")
