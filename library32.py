"""Operator-owned OpenSubsonic recordings for a selection in another catalogue.

Adapted from TypNull's Tubifarry (MIT), SubSonicDownloadRequest.cs
ProcessAlbumAsync/GetSongAsync/GetAlbumAsync, QueueTrackDownload and
CreateTrackFromSubSonicData. See third_party/discovery/Tubifarry-LICENSE.txt.
All URLs and credentials are supplied by the approved library profile.
"""

import json
import os
import re
import secrets
import stat

import music_transfer24 as extra
import music_transfer25 as delivery
import ownmedia31 as own
from music22 import require_window
from music_audio import Review, digest, norm, sha256_file, stamp
from music_transfer22 import client


def connection(db, ctx):
    profile, _, server = delivery.checked(db, ctx, "subsonic")
    if not server["url"].startswith("https://") or not server.get("secret"):
        raise Review("Eigene OpenSubsonic-Bibliothek mit HTTPS und Zugang einrichten")
    if profile["config"].get("proxy_url"):
        raise Review("Eigene Bibliothek ohne Übertragungsproxy verbinden")
    return server, digest([server, profile])


def song_proof(item):
    return digest(
        [
            str(item.get(key) or "")
            for key in (
                "id",
                "title",
                "artist",
                "album",
                "albumId",
                "size",
                "suffix",
                "duration",
                "track",
                "discNumber",
                "bitDepth",
                "samplingRate",
                "updated",
                "created",
                "musicBrainzId",
            )
        ]
    )


def valid_id(value):
    return (type(value) is str or type(value) is int and value > 0) and bool(
        delivery.SAFE.fullmatch(str(value))
    )


def songs(server, ctx, catalog):
    base, auth, headers = client(server, ctx, "subsonic")

    def get(method, **params):
        require_window(ctx)
        response = delivery.request(
            base + "/rest/" + method + ".view", dict(auth, f="json", **params), headers
        )
        data = response.get("subsonic-response", {})
        if data.get("status") != "ok":
            raise Review("OpenSubsonic-Abfrage fehlgeschlagen")
        return data

    album = catalog["kind"] == "album"
    result = get(
        "search3",
        query=catalog["title"],
        artistCount=0,
        albumCount=10 if album else 0,
        songCount=0 if album else 100,
    ).get("searchResult3", {})
    if not album:
        yield from result.get("song", [])[:100]
        return
    seen = set()
    for hit in result.get("album", [])[:10]:
        ident = str(hit.get("id", ""))
        if (
            not valid_id(hit.get("id"))
            or ident in seen
            or norm(hit.get("name")) != norm(catalog["title"])
            or norm(hit.get("artist")) != norm(catalog["artist"])
        ):
            continue
        seen.add(ident)
        data = get("getAlbum", id=ident).get("album", {})
        if (
            str(data.get("id")) != ident
            or norm(data.get("name")) != norm(catalog["title"])
            or norm(data.get("artist")) != norm(catalog["artist"])
        ):
            raise Review("Albumidentität vor der Auswahl geändert")
        for item in data.get("song", []):
            if str(item.get("albumId")) == ident:
                yield dict(item, albumArtist=data["artist"])


def options(db, ctx, src, rows, profile, limits, account):
    catalog = own.identity(src, rows)
    if extra.denied(rows[0], src, limits) or any(
        norm(x) in norm(catalog["title"]) for x in db.config["exclude"]
    ):
        raise Review("Katalogtreffer ausgeschlossen")
    server, scope = connection(db, ctx)
    choices = {}
    seen = set()
    for item in songs(server, ctx, catalog):
        ident = str(item.get("id", ""))
        size = item.get("size")
        ext = str(item.get("suffix", "")).lower()
        if (
            not valid_id(item.get("id"))
            or not item.get("title")
            or item.get("isVideo")
            or ext not in ("mp3", "flac")
            or type(size) is not int
            or not 0 < size <= min(delivery.MAX, limits["mb"] * 1048576)
            or not all(
                isinstance(item.get(k, ""), str) and len(item.get(k, "")) <= 240
                for k in ("artist", "title", "album", "albumArtist")
            )
        ):
            continue
        if ident in seen:
            raise Review("Mehrdeutige Titelkennung in der Bibliothek")
        seen.add(ident)
        delivery.exclude_drm(item)
        tags = dict(
            title=item.get("title"),
            artist=item.get("artist"),
            album=item.get("album"),
            albumartist=item.get("albumArtist"),
            tracknumber=item.get("track"),
            discnumber=item.get("discNumber"),
        )
        if extra.denied(dict(tags, ref=ident), "subsonic", limits):
            continue
        bits, rate = (item.get(k) or 0 for k in ("bitDepth", "samplingRate"))
        if any(type(n) is not int or n < 0 or n > 1000000 for n in (bits, rate)):
            continue
        desc = own.describe(
            tags,
            catalog,
            rows[0],
            account,
            profile["config"],
            ext,
            bits,
            rate,
            id=ident,
            proof=song_proof(item),
            library=server["url"],
            scope32=scope,
            size=size,
            edition=str(item.get("albumId") or ""),
            name=tags["title"] + "." + ext,
        )
        if not desc:
            continue
        if len(choices) >= 250:
            raise Review("Mehr als 250 Aufnahmen. Einen Titel auswählen")
        if ext == "flac" and bits and rate:
            desc.update(requested_bits=bits, requested_rate=rate)
        if type(item.get("duration")) is int and item["duration"] > 0:
            desc["duration33"] = item["duration"]
        choices[digest([profile["scope"], desc])] = desc
    return choices


def candidates(db, ctx, src, p):
    from music_discovery import selection

    profile, limits, account = delivery.checked(db, ctx, src, True)
    source, rows = selection(db, p)
    if source != src:
        raise Review("Katalog stimmt nicht mit Auswahl überein")
    items = options(db, ctx, src, rows, profile, limits, account)
    fields = ("name", "size", "album", "title", "artist", "disc", "track", "rate", "bits")
    output, receipts = [], {}
    for key, row in items.items():
        lock = db.get("transfer-id:" + digest(["subsonic", row["library"], row["id"]]))
        data = dict(token=key, origin="subsonic", **{k: row[k] for k in fields})
        if lock:
            data["reserved"] = True
            if lock not in receipts:
                previous = db.get(delivery.STORE + "job:" + lock, {})
                ticket = releasable(previous, src, profile, row["scope32"], row["catalog"], p["batch"])
                receipts[lock] = previous, ticket
            previous, ticket = receipts[lock]
            if previous.get("source") == src and previous.get("scope") == profile["scope"]:
                data["state"] = previous.get("status")
                if ticket:
                    data["release34"] = ticket
                for d in previous.get("descriptors", []):
                    if d.get("scope32") == row["scope32"] and d["id"] == row["id"]:
                        if previous["status"] == "ready" and d.get("checksum"):
                            data["original33"] = d["checksum"]
                        if previous["status"] == "queued" and d.get("cached34"):
                            data["cached34"] = True
        output.append(data)
    return dict(
        rows=sorted(output, key=lambda r: (r["disc"], r["track"], r["title"])),
        limit=1 if rows[0]["kind"] == "track" else min(limits["count"], 20),
    )


def releasable(job, src, profile, scope, catalog, batch):
    """Only unsent jobs with no published, staged or in-progress files are releasable."""
    descriptors = job.get("descriptors", [])
    reserved = job.get("reservations33", [])
    if (job.get("source") != src or job.get("scope") != profile["scope"]
            or not job.get("library32") or job.get("status") != "review"
            or job.get("entries") != [] or job.get("register33") or job.get("interrupted")
            or not descriptors or len(reserved) != 2 * len(descriptors)
            or any(not re.fullmatch("transfer-id:[0-9a-f]{64}", k) for k in reserved)
            or any(d.get("cached34") or d.get("catalog") != catalog for d in descriptors)):
        return None
    return dict(job=job["id"], title=job["title"], count=len(descriptors),
                proof=digest([job, profile, scope, batch]))


def release(db, ctx, src, p):
    """Revoke just the temporary reservations. Preserve evidence and transfer counters."""
    from music_discovery import selection
    profile, _, _ = delivery.checked(db, ctx, src, True)
    _, scope = connection(db, ctx)
    source, rows = selection(db, p)
    ticket = p.get("release34")
    if (source != src or p.get("confirm") is not True or not isinstance(ticket, dict)
            or type(ticket.get("job")) is not str or not re.fullmatch("[0-9a-f]{32}", ticket["job"])):
        raise Review("Aktuelle Vormerkung auswählen und bestätigen")
    with db.db:
        if not db.db.in_transaction:
            db.db.execute("BEGIN IMMEDIATE")
        key = ticket["job"]
        job = db.get(delivery.STORE + "job:" + key, {})
        if (ticket != releasable(job, src, profile, scope, own.identity(src, rows), p["batch"])
                or key in db.get(delivery.QUEUE, [])
                or any(db.get(k) != key for k in job["reservations33"])):
            raise Review("Übernahme geändert oder bereits ausgeführt")
        for k in job["reservations33"]:
            db.db.execute("DELETE FROM meta WHERE k=?", (k,))
        job.update(status="released", note="Vormerkung aufgehoben. Neue Übernahme erfordert eine Freigabe.")
        delivery.save_receipt(db, job)
    return {"released": True}


def capacity(db, count, size):
    """Keep the original upload and trash budget, including the *whole* proposed batch."""
    for (raw,) in db.db.execute("SELECT v FROM meta WHERE k LIKE 'audio-entry:%' OR k LIKE 'trash23:%'"):
        size += json.loads(raw)["size"]
        count += 1
    if count > 250 or size > db.config["max_mb"] * 1048576:
        raise Review("Gesamtlimit der Einzelimporte erreicht")


def _intermediate(root, desc):
    """Only an attested, single-link, private file in the approved staging folder."""
    receipt = desc["cached34"]
    if (not re.fullmatch(r"done-[0-9a-f]{32}", receipt["name"])
            or root.name != receipt["folder"]):
        raise Review("Arbeitsordner für die Fortsetzung geändert")
    file = root / receipt["name"]
    s = file.lstat()
    if (not stat.S_ISREG(s.st_mode) or s.st_nlink != 1 or s.st_uid != os.geteuid()
            or s.st_mode & 0o077 or s.st_size != desc["size"] or stamp(s) != receipt["stamp"]):
        raise Review("Zwischenkopie geändert. Übernahme prüfen.")
    return file


def remaining(root, descriptions):
    """A missing file can be fetched again, still pinned to the original checksum."""
    for desc in descriptions:
        if desc.get("cached34"):
            try:
                _intermediate(root, desc)
            except FileNotFoundError:
                del desc["cached34"]
    return sum(d["size"] for d in descriptions if not d.get("cached34"))


def stage(root, desc, path):
    """Retain a complete prefix of the batch while a later request may still fail."""
    if desc.get("cached34"):
        return
    file = root / ("done-" + secrets.token_hex(16))
    path.chmod(0o600)
    os.link(path, file, follow_symlinks=False)
    path.unlink()
    desc["cached34"] = dict(name=file.name, folder=root.name, stamp=stamp(file.lstat()))


def consume(root, desc, path):
    if desc.get("cached34"):
        file = _intermediate(root, desc)
        os.link(file, path, follow_symlinks=False)
        file.unlink()
        del desc["cached34"]


def discard(job):
    """On a final failure remove only unmodified job-owned temporary copies."""
    for desc in job.get("descriptors", []):
        cache = desc.get("cached34")
        if not cache:
            continue
        try:
            root = delivery.workspace({"folder": cache["folder"]}, job["source"])
            _intermediate(root, desc).unlink()
            del desc["cached34"]
        except (OSError, KeyError, TypeError, ValueError):
            job["note"] = "Zwischenkopie unklar. Arbeitsbereich vor Wiederholung prüfen."


def materialize(db, ctx, desc, row, profile, limits, path, root=None):
    server, scope = connection(db, ctx)
    if scope != desc["scope32"] or server["url"] != desc["library"]:
        raise Review("OpenSubsonic-Freigabe geändert")
    source = dict(row, ref=desc["id"], libraryProof32=desc["proof"])
    if extra.denied(source, "subsonic", limits):
        raise Review("Aufnahme ausgeschlossen")
    direct = {"config": dict(profile["config"], proxy_url="", chunks=1)}
    live, origin = delivery.resolve(ctx, "subsonic", source, direct, server)
    if (
        any(live[k] != desc[k] for k in ("source_ext", "output", "size"))
        or live["not_before"] > delivery.time.time()
    ):
        raise Review("Aufnahme geändert oder noch nicht freigegeben")
    if desc.get("cached34"):
        file = _intermediate(root, desc)
        if sha256_file(file) != desc["checksum"]:
            raise Review("Zwischenkopie hat sich seit der Übernahme geändert")
        return path
    checksum = delivery.download(ctx, direct, limits, live, origin, path)
    if desc.get("checksum") and desc["checksum"] != checksum:
        raise Review("Original hat sich seit dem vorherigen Versuch geändert")
    desc["checksum"] = checksum
    return path


def recheck(db, ctx, job):
    """No new request until the exact approval and all reservations are proven."""
    server, scope = connection(db, ctx)
    for item in job["descriptors"]:
        if item["scope32"] != scope or item["library"] != server["url"]:
            raise Review("OpenSubsonic-Freigabe geändert")
        key = "transfer-id:" + digest(["subsonic", item["library"], item["id"]])
        if db.get(key) != job["id"]:
            raise Review("Zuordnung der Aufnahme zu diesem Auftrag geändert")
    if any(db.get(key) != job["id"] for key in job.get("reservations33", [])):
        raise Review("Auftragsreservierung hat sich geändert")


def publish(db, ctx, job):
    """Recover only a complete verified set. No source requests or file edits."""
    import music_metadata as meta

    profile, limits, _ = delivery.checked(db, ctx, job["source"], True)
    if job["profile"] != digest([profile, limits]):
        raise Review("Übertragungsprofil vor der Registrierung geändert")
    recheck(db, ctx, job)
    rows = job["register33"]
    if job["entries"] or not rows or len(rows) != len(job["descriptors"]):
        raise Review("Unvollständige Registrierung. Arbeitskopien prüfen.")
    ids, hashes, verified = set(), set(), []
    for row, desc in zip(rows, job["descriptors"], strict=True):
        require_window(ctx)
        if (not re.fullmatch(r"[a-f0-9]{32}", row["id"])
                or row.get("destination", "") != profile["config"].get("destination", "")
                or row["ext"] != "." + desc["output"]
                or profile["config"]["codec"] == "original" and row["hash"] != desc["checksum"]):
            raise Review("Dateinachweis vor der Registrierung geändert")
        path = meta.path_of(row)
        state = path.lstat()
        if (row["id"] in ids or row["original31"] in hashes or row["transfer"] != job["id"]
                or row["original31"] != desc["checksum"] or not stat.S_ISREG(state.st_mode)
                or state.st_uid != os.geteuid() or state.st_nlink != 1
                or state.st_size != row["size"] or sha256_file(path) != row["hash"]):
            raise Review("Arbeitskopie verändert oder doppelt")
        ids.add(row["id"])
        hashes.add(row["original31"])
        verified.append((path, stamp(state)))
    require_window(ctx)
    ready = dict(job, entries=[row["id"] for row in rows], status="ready",
                 note="Stapel vollständig geprüft. Unter Einzelimporte freigeben.")
    ready.pop("register33")
    ready.pop("interrupted", None)
    with db.db:
        if not db.db.in_transaction:
            db.db.execute("BEGIN IMMEDIATE")
        if any(stamp(path.lstat()) != proof for path, proof in verified):
            raise Review("Arbeitskopie während der Prüfung verändert")
        capacity(db, len(rows), sum(row["size"] for row in rows))
        for row in rows:
            lock = "transfer-own:" + row["original31"]
            if db.get(lock) or db.get(own.UPLOAD + row["id"]):
                raise Review("Original ist bereits in einem Auftrag enthalten")
            db.put(lock, job["id"])
            meta.store(db, row)
        delivery.save_receipt(db, ready)
    job.clear()
    job.update(ready)
