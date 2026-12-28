"""AD-18, adapted from Powarr artist_preview.py. Provider metadata only.
Only the user's verified local recordings can enter the in-app player.
"""

import html
import json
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
QUEUE = "samples31.queue"
ORDER = ("local","spotify","youtube")
_CACHE_TTL_HIT = 24 * 3600
_CACHE_TTL_MISS = 3600
_CACHE_MAX = 500


def locator(url, kind):
    if not isinstance(url, str) or len(url) > 512:
        return False
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.query or parsed.fragment or "\\" in url or ".." in url:
        return False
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
                "videoCategoryId": "10",
                "key": token,
            },
            {"Accept": "application/json"},
        )
        for row in result["items"][:1]:
            vid = row["id"]["videoId"]
            if re.fullmatch("[a-zA-Z0-9_-]{11}", vid):
                return {"title": safe(row["snippet"]["title"]), "video": vid,
                        "channel":safe(row["snippet"].get("channelTitle"))}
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
        if re.fullmatch("[A-Za-z0-9]{22}", song.get("id") or ""):
            output.update(title=safe(song["name"]), track=song["id"])
            break
    return output


def persist(db, cache):
    for hit in cache.values():
        hit.pop("preview", None)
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


def _provider(db, ctx, rows, p, cached_only=False):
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
            if cached_only:
                samples.append({"artist":row["artist"], "stale":True})
                continue
            try:
                info = query(ctx, row["artist"], provider, profile)
            except (ValueError, TypeError, AttributeError, RuntimeError, KeyError, OSError, IndexError):
                samples.append({"artist": row["artist"], "failed": True})
                continue
            ttl = _CACHE_TTL_HIT if info.get("video") or info.get("track") else _CACHE_TTL_MISS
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
        public = {k: hit[k] for k in ("title", "video", "track", "channel") if k in hit}
        for kind in ("picture",):
            if kind in hit and (
                kind != "picture" or now < min(hit["at"] + image_ttl, hit.get("image_until", hit["expire"]))
            ):
                public[kind] = "/api/care-audio/radio/" + kind + "/" + hit["token"]
        samples.append(dict(public, artist=row["artist"]))
    if not cached_only:
        persist(db, cache)
    return {"samples": samples}


def serve(handler, kind, token, ops):
    from care24_media import bounds

    if kind != "picture":
        raise Review("Nur lokale Hörproben verfügbar")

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
    expected = "image/jpeg"
    maximum = 512 * 1024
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


def _matching_records(db, prefix, names):
    """Fetch small index columns once, and full proofs in bounded batches.

    Loading every proof into memory is expensive on PostgreSQL. Looking up
    every matching song individually also adds a round trip per recording.
    """
    query = """SELECT k, json_extract(v,'$.proof.tags.artist'),
                      json_extract(v,'$.proof.tags.albumartist')
               FROM meta WHERE (k LIKE 'audio-entry:%' OR k LIKE ?)
                 AND json_extract(v, '$.status')='inspected'"""

    def read(keys):
        slots = ",".join("?" for _ in keys)
        for key, raw in db.db.execute(f"SELECT k,v FROM meta WHERE k IN ({slots})", keys):
            row = json.loads(raw)
            tags = row.get("proof", {}).get("tags", {})
            artist = tags.get("artist") or tags.get("albumartist")
            if row.get("status") == "inspected" and norm(artist) in names:
                yield key, row, artist

    keys = []
    for key, artist, albumartist in db.db.execute(query, (prefix + "%",)):
        if norm(artist or albumartist) in names:
            keys.append(key)
            if len(keys) == 64:
                yield from read(keys)
                keys.clear()
    if keys:
        yield from read(keys)


def _local(db, rows, catalogues, choice=None, include_local=True):
    """Match only inspected metadata on the NVMe. The player rechecks the file on play."""
    import care25_library as lib

    prefix = lib.STORE + ".audio."
    current = lib.scope(lib.profile(db))
    names = {norm(row["artist"]) for row in rows}
    from ownmedia31 import track_matches

    by_name = {}
    wanted = {}
    for provider, items in catalogues.items():
        for i, item in enumerate(items):
            if item.get("title") and not item.get("stale"):
                artist = rows[i]["artist"]
                channel = item.get("channel") if provider == "youtube" else artist
                if channel and (norm(html.unescape(channel)).removesuffix(" - topic")
                                if provider == "youtube" else norm(channel)) == norm(artist):
                    wanted.setdefault(norm(artist), []).append((
                        dict(source=provider, artist=channel, title=item["title"]), item, {}))
    if not include_local:
        names = names.intersection(wanted)
        if not names:
            if choice is not None:
                raise Review("Treffer oder Audiofassung geändert. Hörproben neu laden.")
            return [{} for _ in rows]
    for key, row, artist in _matching_records(db, prefix, names):
        label = norm(artist)
        managed = key.startswith(prefix)
        ident = row.get("id")
        proof = row.get("proof", {})
        if (not isinstance(ident,str) or not re.fullmatch("[a-f0-9]{32}",ident)
                or key != (prefix if managed else "audio-entry:") + ident
                or not re.fullmatch("[a-f0-9]{64}",row.get("hash") or "") or not proof.get("pcm")
                or row.get("ext") not in (".mp3",".flac")
                or managed and (row.get("scope") != current or row.get("profile",{}).get("external"))
                or not managed and (row.get("destination","") or row.get("source","upload") != "upload")):
            continue
        tags = proof.get("tags", {})
        title = safe(tags.get("title")) or "Lokale Aufnahme"
        info = dict(title=title, preview="/api/care-audio/"+ident)
        for catalog, _, matches in wanted.get(label, []):
            if (tags.get("title") and track_matches(catalog,title,artist)
                    and re.fullmatch("[a-f0-9]{64}", str(proof["pcm"]))):
                # Collapse identical audio across uploads and library entries. A
                # remembered choice also binds the file hash, never just the title.
                pcm=proof["pcm"]
                if pcm not in matches or ident< matches[pcm]["id"]:
                    matches[pcm] = dict(id=ident, stamp=digest([ident,row["hash"],pcm,row.get("scope")]),
                        album=safe(tags.get("album")), format=row["ext"][1:].upper(), managed=managed)
        # One title per artist. Prefer a managed library item to an inspected upload.
        score = (not managed,norm(title),ident)
        if label not in by_name or score < by_name[label][0]:
            by_name[label] = score,info
    picks=db.get("samples33.picks",{})
    profiles=db.get("discovery",{})
    changed=False
    for candidates in wanted.values():
        for catalog, item, matches in candidates:
            provider=catalog["source"]
            ref=item.get("track") if provider=="spotify" else item.get("video")
            if not ref:
                continue
            key=digest([catalog, ref, profiles.get(provider)])
            variants=sorted(matches.values(),key=lambda m:(not m["managed"],m["album"],m["id"]))
            by_token={digest([key,m["stamp"]]):m for m in variants[:12]}
            old=picks.get(key,{}).get("token")
            stamp=digest([key,sorted(by_token),old])
            if choice is not None and type(choice) is dict and choice.get("stamp")==stamp:
                token=choice.get("token")
                if token=="" and old:
                    picks.pop(key,None)
                elif isinstance(token,str) and token in by_token:
                    picks[key]=dict(token=token,at=time.time())
                else:
                    raise Review("Aufnahme nicht mehr in der geprüften Auswahl")
                old=token or None
                changed=True
                stamp=digest([key,sorted(by_token),old])
            selected=by_token.get(old) if old else (variants[0] if len(variants)==1 else None)
            if selected:
                item["local32"]="/api/care-audio/"+selected["id"]
            if len(variants)>1 or old:
                item["versions33"]=dict(stamp=stamp,selected=old or "",total=len(variants),
                    versions=[dict(token=t,album=m["album"],format=m["format"],
                                  origin="Beets" if m["managed"] else "Upload",short=m["id"][:8])
                              for t,m in by_token.items()])
    if choice is not None:
        if not changed:
            raise Review("Treffer oder Audiofassung geändert. Hörproben neu laden.")
        db.put("samples33.picks",dict(sorted(picks.items(),key=lambda x:-x[1]["at"])[:500]))
    return [by_name.get(norm(r["artist"]), (None,{}))[1] for r in rows]


def _option(provider, item):
    status = ("unconfigured" if item.get("missing") else "failed" if item.get("failed")
              else "expired" if item.get("stale") else "missing")
    src = dict(source=provider, status=status, available=False)
    if provider == "local" and item.get("preview"):
        src.update(preview=item["preview"])
    elif provider == "youtube" and re.fullmatch(r"[a-zA-Z0-9_-]{11}", item.get("video") or ""):
        src.update(href="https://www.youtube.com/watch?v="+item["video"])
    elif provider == "spotify" and re.fullmatch(r"[a-zA-Z0-9]{22}", item.get("track") or ""):
        src.update(href="https://open.spotify.com/track/"+item["track"])
    else:
        return src
    if src.get("href") and item.get("versions33"):
        src["versions33"]=item["versions33"]
    if src.get("href") and item.get("local32"):
        src.update(preview=item["local32"],local_match=True)
    src.update(title=safe(item.get("title")), available=True, status="hit")
    return src


def previews(db, ctx, rows, p):
    if p.get("provider") == "lastfm":
        return _provider(db, ctx, rows, p)
    providers = p.get("providers", [p.get("provider")])
    if (p.get("consent") is not True or not 1 <= len(rows) <= 10
            or not isinstance(providers, list) or not 1 <= len(providers) <= len(ORDER)
            or not all(isinstance(v,str) and v in ORDER for v in providers)
            or len(set(providers)) != len(providers)):
        raise Review("Bis zu zehn Künstler und mindestens eine Quelle bestätigen")
    sources = {}
    cached = p.get("restore") is True
    for provider in providers:
        if provider == "local":
            continue
        elif not db.get("discovery",{}).get(provider):
            sources[provider] = [{"missing":True} for _ in rows]
        else:
            sources[provider] = _provider(db,ctx,rows,dict(p,provider=provider),cached)["samples"]
    for provider, items in sources.items():
        sources[provider] = [{k:v for k,v in item.items() if k != "local32"} for item in items]
    found = _local(db, rows, sources, p.get("choose33") if cached else None, "local" in providers)
    if "local" in providers:
        sources["local"] = found
    samples = []
    for i, row in enumerate(rows):
        options = [_option(k,sources[k][i]) for k in providers]
        hits = [s for s in options if s["available"]]
        samples.append(dict(id=row["id"], artist=row["artist"], sources=options,
                            preferred=hits[0]["source"] if hits else None,
                            fallback=bool(hits and not options[0]["available"])))
    return dict(samples=samples,providers=providers)


def queues(db, archive, revision, scope, hours):
    """Only keep queues for unexpired runs of the current listening profile."""
    saved = db.get(QUEUE, {})
    if not isinstance(saved, dict):
        return {}
    if saved.get("scope34") == scope:
        batches = saved.get("batches", {})
    elif saved.get("revision") == revision and isinstance(saved.get("batch"), str):
        # The previous storage format held one selection. Its revision must
        # still match exactly before the selection is carried over.
        batches = {saved["batch"]: saved}
    else:
        return {}
    if not isinstance(batches, dict):
        return {}
    now = time.time()
    result = {}
    for run in archive[:12]:
        key = run.get("batch")
        item = batches.get(key)
        if not isinstance(item, dict) or not 0 <= now - run["at"] < hours * 3600:
            continue
        ids, providers = item.get("ids"), item.get("providers")
        if (
            not isinstance(ids, list)
            or not 1 <= len(ids) <= 10
            or not all(isinstance(x, str) for x in ids)
            or len(set(ids)) != len(ids)
            or not set(ids).issubset(r["id"] for r in run["rows"])
            or not isinstance(providers, list)
            or not 1 <= len(providers) <= len(ORDER)
            or not all(x in ORDER for x in providers)
            or len(set(providers)) != len(providers)
        ):
            continue
        result[key] = dict(ids=ids, providers=providers)
    return result


def queue_stamp(scope, batch, item):
    return digest([scope, batch, item]) if item else ""


def queue(db, ctx, active, p):
    from discovery24 import selection

    scope = active["queue_scope"]
    batch = p.get("batch")
    if not isinstance(batch, str) or not batch:
        raise Review("Empfehlungslauf prüfen")
    saved = queues(db, active["archive"], active["revision"], scope, active["config"]["cache_hours"])
    current = saved.get(batch)
    if "queue_stamp" in p and p["queue_stamp"] != queue_stamp(scope, batch, current):
        raise Review("Die Auswahl wurde geändert. Gespeicherte Auswahl neu laden.")
    if p.get("clear") is True:
        if not current:
            raise Review("Warteschlange erneut laden")
        del saved[batch]
        db.put(QUEUE, dict(scope34=scope, batches=saved) if saved else {})
        return dict(samples=[], queue_stamp="")
    if p.get("restore") is True:
        if not current:
            raise Review("Für diesen Lauf ist keine Warteschlange gespeichert")
        order = p.get("ids", current["ids"])
        if not isinstance(order, list) or not all(item in current["ids"] for item in order):
            raise Review("Gespeicherte Künstler prüfen")
        p = dict(current, batch=batch, ids=order, restore=True, consent=True, choose33=p.get("choose33"))
    rows = selection(db, active["config"], active, p)
    if len(rows) > 10 or p.get("provider") == "lastfm":
        raise Review("Bis zu zehn Künstler für Hörproben auswählen")
    index = {r["id"]: r for r in rows}
    result = previews(db, ctx, [index[k] for k in p["ids"]], p)
    item = dict(ids=p["ids"], providers=result["providers"])
    if item != current:
        saved[batch] = item
        db.put(QUEUE, dict(scope34=scope, batches=saved))
    return dict(result, queue_stamp=queue_stamp(scope, batch, item))
