"""Native album and track discovery, authorized metadata only.

_date, _artist, _album and _items taken from Tubifarry's Core/Python/Scripts/
streamrip_handler.py. Copyright (c) 2026 TypNull, MIT. See third_party/discovery/
Tubifarry-LICENSE.txt. Compatible source responses adapted for catalog-only use.
"""

import re
import time
from itertools import islice

from discovery25_rip import _items
from music22 import require_window
from music_audio import Review, norm

DEFAULT = "https://api.deezer.com"
CATALOGUES = {"deezer": "Deezer", "qobuz": "Qobuz", "soundcloud": "SoundCloud", "tidal": "Tidal"}
MODES = {
    k + "_" + mode: v + " · " + label
    for k, v in CATALOGUES.items()
    for mode, label in (("album", "Alben"), ("track", "Titel"))
}
FIELDS = (
    "host_runtime",
    "region",
    "app_id",
    "max_hits",
    "quality",
    "countries",
    "priority_order",
    "ban",
    "attempts",
    "tracks_delta",
    "year_delta",
    "fuzzy_video",
)
_SOUNDCLOUD_ALBUM_TYPES = {"album", "ep", "single", "compilation"}


def normalize(cfg, src, records):
    from discovery25_rip import normalize as native

    if not cfg.get("host_runtime"):
        return native(src, records)
    import json
    import subprocess
    import tempfile
    from pathlib import Path

    import beets_runtime25

    py = beets_runtime25.runtime("BA_STREAMRIP_VENV")
    # Send the selected metadata only. API credentials and service settings
    # never reach the isolated parsing process.
    payload = json.dumps([src, records], allow_nan=False).encode()
    if len(payload) > 4 * 1024**2:
        raise Review("Katalogantwort zu groß")
    try:
        with tempfile.TemporaryDirectory() as work:
            result = subprocess.run(
                [str(py), "-I", "-B", str(Path(__file__).with_name("discovery25_rip.py").resolve())],
                input=payload,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env={"HOME": work, "LANG": "C.UTF-8"},
                timeout=15,
                cwd=work,
                check=True,
            )
        rows = json.loads(result.stdout)
        if not isinstance(rows, list) or len(rows) != len(records):
            raise ValueError
        return rows
    except (ValueError, OSError, subprocess.SubprocessError):
        raise Review("Streamrip-Laufzeit und Katalogantwort prüfen") from None


def validate(key, p, previous, ctx):
    from music_discovery import text

    def number(field, default, lo, hi):
        val = p.get(field, default)
        if type(val) != int or not lo <= val <= hi:
            raise Review("Wert außerhalb des Bereichs für " + field)
        return val

    cfg = {
        "max_hits": number("max_hits", 25, 1, 50),
        "quality": number("quality", 0, 0, 3),
        "ban": text(p.get("ban", ""), 1800, True),
        "attempts": number("attempts", 6, 1, 50),
        "tracks_delta": number("tracks_delta", 0, 0, 25),
        "year_delta": number("year_delta", 0, 0, 25),
        "fuzzy_video": p.get("fuzzy_video") is True,
    }
    if key == "streamrip":
        cfg["host_runtime"] = p.get("host_runtime") is True
        if cfg["host_runtime"]:
            import beets_runtime25

            beets_runtime25.runtime("BA_STREAMRIP_VENV")
        cfg["region"] = text(p.get("region", "DE"), 2).upper()
        cfg["app_id"] = text(p.get("app_id", ""), 120, True)
        if not re.fullmatch("[A-Z]{2}", cfg["region"]) or not re.fullmatch("[a-zA-Z0-9_-]*", cfg["app_id"]):
            raise Review("Ländercode oder App-ID ungültig")
        tokens = {}
        for svc in ("qobuz", "tidal", "soundcloud", "deezer"):
            val = text(p.get(svc + "_access", ""), 4096, True)
            if val:
                if not re.fullmatch(r"[\x21-\x7e]+", val):
                    raise Review("Ungültiger Zugriffstoken")
                tokens[svc] = ctx["seal"](val)
            elif (
                p.get("forget_access") is not True
                and svc in previous.get("tokens", {})
                and (svc != "qobuz" or previous.get("app_id") == cfg["app_id"])
            ):
                tokens[svc] = previous["tokens"][svc]
        cfg["tokens"] = tokens
        if previous.get("deezer32") and tokens.get("deezer"):
            if tokens["deezer"]!=previous.get("tokens",{}).get("deezer"):
                raise Review("Geprüften Deezer-Zugang unter Katalogzugänge erneuern")
            cfg["deezer32"]=previous["deezer32"]
        if previous.get("oauth31") and tokens.get("tidal") and tokens["tidal"] == previous.get("tokens",{}).get("tidal"):
            cfg["oauth31"] = previous["oauth31"]
    elif key == "lucida":
        from discovery23_lists import MODES as modes

        countries = text(p.get("countries", ""), 54, True).upper()
        priority = text(p.get("priority_order", "deezer"), 120).lower()

        def ordered(raw):
            return list(dict.fromkeys(x.strip() for x in raw.split(",") if x.strip()))

        regions = ordered(countries)
        services = ordered(priority)
        if (
            not services
            or set(services) - set(modes["lucida"])
            or any(not re.fullmatch("[A-Z]{2}", x) for x in regions)
        ):
            raise Review("Katalogreihenfolge und Ländercodes prüfen")
        cfg.update(countries=",".join(regions), priority_order=",".join(services))
    return cfg


def public(cfg):
    visible = {k: v for k, v in cfg.items() if k in FIELDS}
    if "tokens" in cfg:
        visible["linked"] = list(cfg["tokens"])
    return visible


def accepted(row, options, match=None):
    if any(
        norm(a) in {norm(str(row.get(k, "") or "")) for k in ("artist", "album", "title", "ref")}
        for a in options.get("ban", "").split(",")
        if a.strip()
    ):
        return False
    if not match:
        return True
    if match.get("year") and row.get("release_date"):
        year = str(row["release_date"])[:4]
        if len(year) != 4 or not year.isdigit() or abs(int(year) - match["year"]) > options["year_delta"]:
            return False
    return not (
        match.get("tracks")
        and row.get("tracks")
        and abs(int(row["tracks"]) - match["tracks"]) > options["tracks_delta"]
    )


def requested(p, cfg):
    match = {}
    for k, maxval in [("tracks", 10000), ("year", 3000)]:
        n = p.get(k, 0)
        if type(n) != int or not 0 <= n <= maxval:
            raise Review("Albumangaben prüfen")
        if n:
            match[k] = n
    return match


def feed(cfg, ctx, q, mode, limit, item):
    src, kind = ("deezer_album" if mode == "default" else mode).split("_")
    count = min(cfg.get("max_hits", 25), limit)
    headers = {"Accept": "application/json", "User-Agent": "Books-and-Audio/0.1"}
    token = cfg.get("tokens", {}).get(src)
    if src != "deezer" and not token:
        raise Review("Zugriffstoken für " + CATALOGUES[src] + " einrichten")
    access = ctx["unseal"](token) if token else ""
    albums = kind == "album"
    params = {"q": q, "limit": count}
    if src == "deezer":
        until=cfg.get("deezer32",{}).get("until")
        if until and time.time()>=until:
            raise Review("Deezer-Zugang unter Katalogzugänge erneuern")
        url = DEFAULT + "/search/" + kind
        if access and cfg.get("deezer32",{}).get("oauth"):
            params["access_token"]=access
        elif access:
            headers["Authorization"]="Bearer "+access
    elif src == "qobuz":
        if not cfg.get("app_id"):
            raise Review("Qobuz-App-ID fehlt")
        url = "https://www.qobuz.com/api.json/0.2/" + kind + "/search"
        headers.update({"X-App-Id": cfg["app_id"], "X-User-Auth-Token": access})
        params = {"query": q, "limit": count}
    elif src == "soundcloud":
        url = "https://api.soundcloud.com/" + ("playlists" if albums else "tracks")
        headers["Authorization"] = "OAuth " + access
        params["linked_partitioning"] = "true"
    elif src == "tidal":
        from urllib.parse import quote

        url = (
            "https://openapi.tidal.com/v2/searchResults/" + quote(q, safe="") + "/relationships/" + kind + "s"
        )
        headers.update({"Authorization": "Bearer " + access, "Accept": "application/vnd.api+json"})
        params = {"countryCode": cfg["region"], "include": kind + "s,artists"}
    else:
        raise Review("Katalog unbekannt")
    require_window(ctx)
    from music_discovery import request

    response = request(url, params, headers, None, read_timeout=cfg.get("read_timeout", 20))
    if src == "tidal":
        data = tidal(response, kind)
    elif src == "qobuz" and not albums:
        data = response["tracks"]["items"]
    else:
        data = _items(src, [response])
    selected = []
    for obj in islice(data, count):
        if (
            albums
            and src == "soundcloud"
            and not (obj.get("is_album") or obj.get("set_type") in _SOUNDCLOUD_ALBUM_TYPES)
        ):
            continue
        selected.append(obj)
    for obj, row in zip(selected, normalize(cfg, src, selected), strict=True):
        title = row["title"]
        album = title if albums else obj.get("album") or ""
        if isinstance(album, dict):
            album = album.get("title", "")
        converted = item(title, row["artist"], album, row["id"], kind)
        converted.update(
            provider=src,
            release_date=row["date"],
            explicit=row["explicit"],
            tracks=row["tracks"],
            bit_depth=row["bit_depth"],
            sample_rate=row["sample_rate"],
        )
        if accepted(converted, cfg):
            yield converted


def tidal(result, kind):
    included = {(r["type"], str(r["id"])): r for r in result.get("included", [])}
    for link in result["data"]:
        r = included.get((kind + "s", str(link["id"])))
        if not r:
            continue
        attrs = r["attributes"]
        artists = r.get("relationships", {}).get("artists", {}).get("data", [])
        names = [
            included.get(("artists", str(a["id"])), {}).get("attributes", {}).get("name") for a in artists
        ]
        yield {**attrs, "id": r["id"], "artist": ", ".join(a for a in names if a)}


def lucida(cfg, query, mode, limit, read, item):
    from discovery23_lists import feed as read_source

    seen = set()
    countries = cfg.get("countries", "").split(",") if cfg.get("countries") else [cfg["scope"]]
    services = cfg.get("priority_order", "deezer").split(",") if mode == "default" else [mode]
    maximum = min(limit, cfg.get("max_hits", 50))
    attempts = 0
    failed = 0
    for svc in services:
        for country in countries:
            if attempts >= cfg.get("attempts", 6):
                break
            attempts += 1
            try:
                for r in read_source("lucida", country, query, svc, limit, read, item):
                    signature = (svc, r["kind"], r["ref"])
                    if signature in seen or not accepted(r, cfg):
                        continue
                    seen.add(signature)
                    yield dict(r, provider=svc, country=country)
                    if len(seen) >= maximum:
                        return
            except (Review, KeyError, ValueError, TypeError, RuntimeError):
                failed += 1
            if len(seen) >= maximum:
                return
    if failed == attempts:
        raise Review("Kein freigegebener Musikkatalog erreichbar")
