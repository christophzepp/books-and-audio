"""Local release veto for Tubifarry's BlocklistOnly, never a remote DELETE.

Port of QueueCleaner.Blocklist and BaseBlocklist.SameRelease. Keep the Lidarr
origin separate from credentials, preferences and client names. Scope the GUID
to its indexer, compare torrent hashes directly and use an exact grab as the
minimum proof. A MusicBrainz album, an artist or a title is never a release.
"""
import contextlib
import json
import re
import secrets
import time
from datetime import datetime
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

from music_audio import Review, digest
from music_lidarr import Lidarr, origin, positive

KEY = "release32."
REASON = "Veröffentlichung lokal gesperrt. Unter Importfreigaben und Bereinigung in Arr entsperren."
UNCLEAR = "Herkunft für den Vergleich mit der lokalen Sperrliste nicht eindeutig."
GUID = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}", re.I)
NATIVE = re.compile(r"tidarr_nzo_([0-9]{1,18})", re.I)
NATIVE_GUID = re.compile(r"([0-9]{1,18})-(hires_lossless|lossless|high|low)")


def endpoint(url):
    p = urlsplit(origin(url))
    return KEY + digest([p.scheme, p.hostname, p.port or (443 if p.scheme == "https" else 80), p.path])


def active(db, url=None):
    url = db.config.get("url") if url is None else url
    return db.get(endpoint(url), {}) if url else {}


def _value(value):
    return value if type(value) is str and value and value.strip() == value and value.isprintable() else ""


def _hash(value):
    text = _value(value)
    return digest(text.lower()) if GUID.fullmatch(text) else ""


def _stamp(data, title, size):
    raw = _value(data.get("publishedDate") or data.get("publishDate"))
    size = str(data.get("size") or size)
    if not raw or not title or not re.fullmatch(r"[1-9][0-9]{0,18}", size):
        return ""
    try:
        when = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if when.tzinfo and when.year >= 1970:
            return digest([title, size, when.timestamp()])
    except (ValueError, OverflowError):
        pass
    return ""


def proof(row, event):
    """Accept only a single grabbed record tied to this exact queue target."""
    from music_care import safe
    data = event.get("data") or {}
    dl = _value(row.get("downloadId"))
    indexer = _value(row.get("indexer"))
    client = _value(row.get("downloadClient"))
    title = _value(row.get("title"))
    protocol = str(row.get("protocol") or "").lower()
    if not (
        dl and client and indexer and title and protocol in ("torrent", "usenet")
        and event.get("eventType") == "grabbed" and event.get("downloadId") == dl
        and event.get("artistId") == positive(row.get("artistId"))
        and event.get("albumId") == positive(row.get("albumId"))
        and event.get("sourceTitle") == title and data.get("indexer") == indexer
    ):
        raise Review(UNCLEAR)
    guid = _value(data.get("guid") or data.get("releaseGuid"))
    torrent = ""
    if protocol == "torrent":
        torrent = _hash(data.get("torrentInfoHash") or data.get("infoHash")) or _hash(dl)
        if _hash(dl) and torrent != _hash(dl):
            raise Review(UNCLEAR)
    native = NATIVE.fullmatch(dl)
    if native and (published_id := NATIVE_GUID.fullmatch(guid)) and published_id[1] != native[1]:
        raise Review(UNCLEAR)
    published = _stamp(data, title, row.get("size"))
    return dict(
        queue=positive(row.get("id")), artist=row["artistId"], album=row["albumId"],
        history=positive(event.get("id")), evidence=digest(event),
        grab=digest([client, dl]), client=safe(client),
        download=digest(dl.casefold()),
        index=digest(indexer.casefold()), indexer=safe(indexer), title=safe(title),
        guid=digest(guid) if guid else "", torrent=torrent, native=native[1] if native else "",
        publication=published, path=row.get("outputPath") or "",
        kind="TiDarr-ID" if native else "Infohash" if torrent else "Indexer und GUID" if guid
        else "Indexer, Titel, Zeitpunkt und Größe" if published else "Einzelner Download und Abrufbeleg",
    )


def matches(records, row, data=None):
    """Publication comparison is a fallback only if stronger keys are absent."""
    data = data or row
    dl = _value(row.get("downloadId"))
    client = _value(row.get("downloadClient"))
    indexer = digest(_value(row.get("indexer")).casefold())
    guid = _value(data.get("guid") or data.get("releaseGuid"))
    torrent = _hash(data.get("torrentInfoHash") or data.get("infoHash"))
    if row.get("protocol") == "torrent":
        torrent = torrent or _hash(dl)
    native = NATIVE.fullmatch(dl) or (not dl and NATIVE_GUID.fullmatch(guid))
    for entry in records.values():
        if dl and client and digest([client, dl]) == entry["grab"]:
            return True
        if native and native[1] == entry["native"]:
            return True
        if torrent and entry["torrent"]:
            if torrent == entry["torrent"]:
                return True
            continue
        if indexer != entry["index"]:
            continue
        if guid and entry["guid"]:
            if digest(guid) == entry["guid"]:
                return True
            continue
        if entry["publication"] and entry["publication"] == _stamp(data, row.get("title"), row.get("size")):
            return True
    return False


def check(db, row, *, api=None, ctx=None, url=None, get=None, records=None):
    """Recheck a new client ID with the same artist/album against its own history."""
    records = active(db, url) if records is None else records
    if not records:
        return
    if matches(records, row):
        raise Review(REASON)
    candidates = [
        e for e in records.values()
        if e["index"] == digest(_value(row.get("indexer")).casefold())
        and (e["artist"], e["album"]) == (row.get("artistId"), row.get("albumId"))
        and (e["guid"] or e["torrent"] or e["publication"])
    ]
    if not candidates or not row.get("downloadId"):
        return
    if get:
        page = get("history", downloadId=row["downloadId"], page=1, pageSize=100)
        items = page["records"]
        if page["totalRecords"] != len(items):
            raise Review(UNCLEAR)
    else:
        if api is None and (ctx is None or url and endpoint(url) != endpoint(db.config["url"])):
            raise Review(UNCLEAR)
        api = api or Lidarr(db.config, ctx)
        items = api.pages("history", downloadId=row["downloadId"])
    events = [e for e in items if e.get("eventType") == "grabbed" and e.get("downloadId") == row["downloadId"]]
    if len(events) != 1:
        raise Review(UNCLEAR)
    claim = proof(row, events[0])
    if matches(records, row, events[0]["data"]):
        raise Review(REASON)
    for entry in candidates:
        if not any(claim[k] and entry[k] for k in ("guid", "torrent", "publication")):
            raise Review(UNCLEAR)


def add(db, job, claim, now, reason):
    from music_care import safe
    key = endpoint(db.config["url"])
    with db.db:
        if not db.db.in_transaction:
            db.db.execute("BEGIN IMMEDIATE")
        records = db.get(key, {})
        if len(records) >= 5000 or matches(records, job["row"]):
            raise Review("Bereits gesperrt oder 5.000 Sperren erreicht. Liste prüfen.")
        entry = dict(claim, at=now, job=job["id"], reason=safe(reason))
        records[secrets.token_hex(16)] = entry
        db.put(key, records)
        db.save(job, "stopped", REASON)


def public(db):
    records = active(db)
    return [
        dict(id=ident, proof=digest(entry), **{k:entry[k] for k in
            ("at","reason","kind","queue","artist","album","indexer","title","client")})
        for ident, entry in sorted(records.items(), key=lambda pair: -pair[1]["at"])
    ]


def unblock(db, params):
    key = endpoint(db.config["url"])
    with db.db:
        if not db.db.in_transaction:
            db.db.execute("BEGIN IMMEDIATE")
        records = db.get(key, {})
        ident = params.get("id")
        entry = records.get(ident) if isinstance(ident, str) else None
        if not entry or params.get("confirm") is not True or params.get("proof") != digest(entry):
            raise Review("Aktuelle lokale Sperre auswählen und ausdrücklich bestätigen.")
        records.pop(ident)
        db.put(key, records)
        job = db.job(entry["job"])
        if job and job["status"] == "stopped" and job["reason"] == REASON:
            db.save(job, "stopped", "Lokale Sperre aufgehoben. Erneute Prüfung bei Bedarf manuell starten.")
        else:
            db.db.execute("INSERT INTO journal VALUES (?,?,?,?)", (entry["job"], int(time.time()),
                          "stopped", "Lokale Sperre aufgehoben."))
        db.put("arr31.preview", {})
        db.put("imports25.preview", {})


def paths(db):
    return [r["path"] for r in active(db).values() if r["path"]]


def downloads(db):
    return {entry["download"] for entry in active(db).values()}


def guard_path(db, path):
    if path:
        target = PurePosixPath(path)
        if any(target.is_relative_to(p) or PurePosixPath(p).is_relative_to(target) for p in paths(db)):
            raise Review(REASON)


def reserved(db, url=None):
    # A generic AlbumSearch cannot pass a per-release denylist to Lidarr.
    return {entry["album"] for entry in active(db, url).values()}


def local_policy(db, ctx, row, *, defect=False, api=None):
    """Block-only has priority over an older destructive defect workflow."""
    import arr31
    import imports25
    if imports25.settings(db)["block_policy"] == "block":
        return True
    if not db.get("arr31.config"):
        return False
    options = arr31.profile(db, ctx)[0]
    if options["queue"] != "block":
        return False
    if api is not None and options["when"] in ("missing", "metadata") and "statusMessages" not in row:
        # A saved job only has shortened warning titles, never trust those for this rule.
        from music22 import queue_record
        fresh = [r for r in api.queue() if r.get("downloadId") == row.get("downloadId")]
        if len(fresh) != 1 or queue_record(fresh[0]) != row:
            raise Review(UNCLEAR)
        row = fresh[0]
    return arr31.check_import(row, options["when"], defect)


def read_index(root, url):
    """Read from the same music store, including installations using PostgreSQL."""
    import pgmodules31
    path = Path(root) / "music.sqlite"
    if not pgmodules31.present(path):
        return {}
    with contextlib.closing(pgmodules31.open_db(path, read=True)) as con:
        result = con.execute("SELECT v FROM meta WHERE k=?", (endpoint(url),)).fetchone()
        return json.loads(result[0]) if result else {}


def check_tool(db, ctx, profile, plan, args, tool):
    """Gate GUI/MCP grants, including previews issued before a local block."""
    service = plan["service"].split("/")[0]
    target = plan["target"].removeprefix(plan["service"] + ":")
    if service in ("sabnzbd", "nzbget", "qbittorrent", "deluge", "transmission"):
        ident = target.removeprefix("retry/").casefold()
        if digest(ident) in downloads(db) or (_hash(ident) and any(
                e["torrent"] == _hash(ident) for e in active(db).values())):
            raise Review(REASON)
        return
    if service != "lidarr":
        return
    url = profile["url"]
    records = active(db, url)
    if not records:
        return
    if tool == "remove_queue_item":
        if any(str(e["queue"]) == target for e in records.values()):
            raise Review(REASON)
        api = Lidarr(dict(url=url, secret=profile["api_key"]), dict(ctx, unseal=lambda value: value))
        found = [row for row in api.queue() if str(row.get("id")) == target]
        if len(found) != 1:
            raise Review(UNCLEAR)
        check(db, found[0], records=records, api=api)
    elif tool == "trigger_search":
        albums = {str(a) for a in args.get("albums") or []}
        if any(str(e["artist"]) == target and (not albums or str(e["album"]) in albums)
               for e in records.values()):
            raise Review("Automatische Suche umfasst lokal gesperrte Veröffentlichungen.")
    elif tool == "grab_release":
        # The resolved target, unlike release_title, also binds title-based requests.
        for e in records.values():
            if e["guid"] == digest(target) or e["torrent"] and _hash(target) == e["torrent"]:
                raise Review(REASON)
            if e["native"] and (match := NATIVE_GUID.fullmatch(target)) and match[1] == e["native"]:
                raise Review(REASON)
            if (not e["guid"] and (e["publication"] or e["torrent"])
                    and str(e["artist"]) == str(args.get("id"))
                    and (not args.get("album") or str(e["album"]) == str(args["album"]))):
                raise Review(UNCLEAR)


@contextlib.contextmanager
def tool_guard(ctx, profile, plan, args, name):
    """Exclude concurrent local block commits through the actual handoff."""
    import music22
    import pgmodules31
    if (name not in ("remove_queue_item", "grab_release", "trigger_search", "retry_download")
            or not pgmodules31.present(Path(ctx["root"]) / "music.sqlite")):
        yield
        return
    with music22.database(ctx) as db:
        check_tool(db, ctx, profile, plan, args, name)
        yield
