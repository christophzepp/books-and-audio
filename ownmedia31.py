"""Catalogue identity -> operator-authorized local originals, without network I/O.

MIT adaptations of Tubifarry by TypNull (2026), commit 962a07d4eba39cfbdbe906e503bf23f5e9066cc1.
Sources below are relative to Tubifarry/Download/Clients; see third_party/discovery/Tubifarry-LICENSE.txt.
This mode does NOT implement a download from any streaming service. It imports independent copies
of operator-chosen, fully inspected MP3/FLAC uploads or the current approved Beets profile (including
its attached library). No new agent, token, manifest, executable or host install is needed.
"""
import html
import json
import os
import re
from pathlib import Path

import care24_media as media
import care25_library as lib
import music_transfer24 as extra
from music22 import require_window
from music_audio import Review, digest, norm, sha256_file

SOURCES = ("lucida", "streamrip", "youtube")
UPLOAD = "audio-entry:"
BEETS = lib.STORE + ".audio."
QUALITIES = [(0, 0), (16, 44100), (24, 96000), (24, 192000)]


def identity(src, rows):
    # Streamrip/StreamripDownloadManager.cs:29-55 splits provider, type and item id,
    # rejecting a wrong source. Keep all three instead of treating an id as global.
    if src not in SOURCES or len(rows) != 1:
        raise Review("Ein Album oder einen Titel aus einem unterstützten Katalog auswählen")
    row = rows[0]
    provider = row.get("provider") or src
    tracks = row.get("tracks") or 0
    if isinstance(tracks, str) and re.fullmatch(r"[0-9]{1,5}", tracks):
        tracks = int(tracks)
    if (row.get("kind") not in ("album", "track")
            or type(tracks) is not int or not 0 <= tracks <= 10000
            or type(provider) is not str or type(row.get("ref")) is not str
            or not re.fullmatch(r"[a-zA-Z0-9._-]{1,64}", provider)
            or not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,128}", row.get("ref", ""))
            or not norm(row.get("artist")) or not norm(row.get("title"))):
        raise Review("Katalog, Kennung, Titel und Interpret sind erforderlich")
    return dict(source=src, provider=provider, kind=row["kind"], ref=row["ref"],
                title=row["title"], artist=row["artist"], tracks=tracks)


def number(value):
    first = str(value).split("/")[0].strip()
    return int(first) if re.fullmatch("[0-9]{1,4}", first) else 0


def track_matches(catalog, title, artist):
    pair = norm(title), norm(artist)
    if pair == (norm(catalog["title"]), norm(catalog["artist"])):
        return True
    if catalog["source"] != "youtube":
        return False
    # Channel titles from the videos API may include the standard topic suffix.
    # Strip only a redundant prefix verified against that same channel.
    channel = norm(html.unescape(catalog["artist"])).removesuffix(" - topic")
    video = norm(html.unescape(catalog["title"]))
    return pair == (video.removeprefix(channel + " - "), channel)


def match(record, managed, scope, catalog, row, account, cfg):
    if (record.get("status") != "inspected" or record.get("ext") not in (".flac", ".mp3")
            or not re.fullmatch(r"[a-f0-9]{32}", record["id"])
            or not re.fullmatch(r"[a-f0-9]{64}", record.get("hash", ""))
            or not record.get("proof", {}).get("pcm")):
        return
    if managed:
        if record.get("scope") != scope:
            return
    elif any(record.get(k) for k in ("parent", "transfer", "source", "job", "batch", "destination")):
        return
    proof = record["proof"]
    return describe(proof["tags"], catalog, row, account, cfg, record["ext"][1:],proof["bits"],proof["rate"],
                    managed=managed, id=record["id"], proof=digest(record), size=record["size"],
                    checksum=record["hash"], pcm=proof["pcm"], name=Path(record["name"]).name)


def describe(tags, catalog, row, account, cfg, ext, bits, rate, **extra_fields):
    # Lucida/LucidaMetadataExtractor.cs:424-473,489-515. Wrap a standalone track
    # as a single; only require an album for an album request. Preserve disc numbers.
    album = tags.get("album") or ""
    title = tags.get("title") or ""
    artist = tags.get("artist") or tags.get("albumartist")
    if not norm(title) or not norm(artist):
        return
    # YouTube/YouTubeDownloadRequest.cs:212-239. Fall back to the release artist
    # and keep the original position, including unknown (0), instead of renumbering.
    track = number(tags.get("tracknumber"))
    disc = number(tags.get("discnumber")) or 1
    if catalog["kind"] == "album":
        if norm(catalog["title"]) != norm(album) or norm(catalog["artist"]) != norm(tags.get("albumartist") or artist):
            return
        if catalog["tracks"] and track > catalog["tracks"]:
            return
    elif (not track_matches(catalog, title, artist)
          or row.get("album") and norm(row["album"]) != norm(album)):
        return
    if ext != "flac" and cfg["codec"] == "flac":
        return
    quality = account.get("quality", 0)
    if type(quality) is not int or not 0 <= quality < len(QUALITIES):
        raise Review("Qualitätsprofil prüfen")
    if quality and (ext != "flac" or (bits, rate) != QUALITIES[quality]):
        return
    return dict(catalog=catalog, track=track, disc=disc, artist=artist, title=title, album=album,
                source_ext=ext, rate=rate, bits=bits, **extra_fields)


def options(db, src, rows, profile, limits, account):
    catalog = identity(src, rows)
    scope = lib.scope(lib.profile(db))
    cfg = profile["config"]
    if extra.denied(rows[0], src, limits) or any(norm(x) in norm(catalog["title"]) for x in db.config["exclude"]):
        raise Review("Katalogtreffer ausgeschlossen")
    # Only read NVMe proof records; never walk attachments, probe the network or use
    # file names from the browser. At most 250 matches may be returned per selection.
    choices = {}
    for prefix in (UPLOAD, BEETS):
        records = db.db.execute("SELECT k,v FROM meta WHERE k LIKE ?", (prefix + "%",))
        for key, raw in records:
            record = json.loads(raw)
            if not record or key != prefix + record.get("id", ""):
                continue
            candidate = match(record, prefix == BEETS, scope, catalog, rows[0], account, cfg)
            if not candidate or not 0 < candidate["size"] <= limits["mb"] * 1048576:
                continue
            if len(choices) >= 250:
                raise Review("Mehr als 250 passende Aufnahmen. Einen einzelnen Titel wählen")
            choices[digest([profile["scope"], candidate])] = candidate
    return choices


def candidates(db, ctx, src, p):
    from music_discovery import selection
    from music_transfer25 import checked

    profile, limits, account = checked(db, ctx, src, True)
    source, rows = selection(db, p)
    if source != src:
        raise Review("Katalog stimmt nicht mit der Auswahl überein")
    results = options(db, src, rows, profile, limits, account)
    fields = ("managed", "name", "checksum", "size", "album", "title", "artist", "disc", "track", "rate", "bits")
    output = [dict(token=key, **{k: row[k] for k in fields}) for key, row in results.items()]
    return dict(rows=sorted(output, key=lambda x: (x["disc"], x["track"], x["title"])),
                limit=1 if rows[0]["kind"] == "track" else min(limits["count"], 20))


def expand(db, src, rows, selected, profile, limits, account, *, library=None):
    from music_transfer25 import date_gate

    catalog = identity(src, rows)
    if (not isinstance(selected, list) or not 1 <= len(selected) <= min(20, limits["count"])
            or catalog["kind"] == "track" and len(selected) != 1
            or catalog["kind"] == "album" and catalog["tracks"] and len(selected) > catalog["tracks"]
            or not all(isinstance(s, str) and len(s) == 64 for s in selected)):
        raise Review("Auswahl und Mengenlimit prüfen")
    choices = options(db, src, rows, profile, limits, account) if library is None else library
    cfg = profile["config"]
    original = rows[0]
    gate = date_gate(original.get("release_date") or original.get("date"),
                     None if cfg["early_unlimited"] else cfg["before"], cfg["require_date"])
    output, descriptors, used = [], [], set()
    for token in selected:
        candidate = choices.get(token)
        if not candidate:
            raise Review("Quelle oder Audiofreigabe geändert. Erneut auswählen")
        if library is not None and descriptors and descriptors[0].get("edition") != candidate.get("edition"):
            raise Review("Nur Titel derselben Bibliotheksausgabe auswählen")
        slot = position(candidate)
        if slot in used:
            raise Review("Eine Originaldatei je Position auswählen")
        used.add(slot)
        output.append(dict(original, kind="track", title=candidate["title"], artist=candidate["artist"],
                           album=candidate["album"], catalogue31=catalog, number31=candidate["track"],
                           disc31=candidate["disc"]))
        descriptors.append(dict(candidate, source=src, ref=catalog["ref"], not_before=gate,
                                output=candidate["source_ext"] if cfg["codec"] == "original" else cfg["codec"]))
    return output, descriptors


def position(candidate):
    if candidate["catalog"]["kind"] == "track":
        return "track"
    return "album:%d:%s" % (candidate["disc"], candidate["track"] or norm(candidate["title"]))


def materialize(db, ctx, desc, path):
    require_window(ctx)
    managed = desc["managed"]
    key = desc["id"]
    row = db.get((BEETS if managed else UPLOAD) + key)
    if (not row or digest(row) != desc["proof"] or row["hash"] != desc["checksum"]
            or managed and row.get("scope") != lib.scope(lib.profile(db))):
        raise Review("Freigegebenes Original nicht mehr unverändert vorhanden")
    if managed:
        row = lib.media(db, ctx, key)
    with media.audio(row, managed=managed) as (source, stamp):
        with path.open("xb") as target:
            left = desc["size"]
            while left:
                chunk = source.read(min(left, 512 * 1024))
                if not chunk:
                    raise Review("Original unvollständig")
                target.write(chunk)
                left -= len(chunk)
            target.flush()
            os.fsync(target.fileno())
        if media.stamp(source.fileno()) != stamp or sha256_file(path) != desc["checksum"]:
            raise Review("Original während der Übernahme verändert")
    return path

