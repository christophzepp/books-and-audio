"""slskd transfers started outside Books & Audio.

Port of TypNull/Tubifarry (MIT) SlskdDownloadManager.PollTransfersAsync,
TrackUnownedGroup, SlskdPathResolver, SlskdLocalFiles, SlskdTransferCleaner.
See third_party/discovery/NOTICE.md. This adapter cannot enqueue, cancel or
delete slskd downloads. It only registers copies of approved local media.
"""

import os
import re
import time
import uuid
from collections import Counter
from pathlib import PurePosixPath

import music22
import music_transfer22 as client
import music_transfer24 as extra
from music_audio import Review, digest, norm, opened, relative, stamp
from music_batch import check_overlap
from music_discovery import MBID, text
from music_lidarr import positive

PATTERN = "$" + "{SOURCE_DIRECTORY}"
DEFAULT = {"inclusive": False, "peer_root": "", "peer_pattern": PATTERN}
TOKEN = re.compile(r"\$\{([^{}]*)\}", re.IGNORECASE)


def safe(path):
    if not isinstance(path, str) or not path or len(path) > 1024 or not path.isprintable():
        raise Review("Ungültiger slskd-Pfad")
    components = path.split("/")
    if any(
        not c or c.startswith(".") or c.strip() != c or len(c) > 220 or re.search(r'[:\\*?"<>|]', c)
        for c in components
    ):
        raise Review("Unsichere Segmente im slskd-Pfad")
    return relative("/" + path, "/")


def normalize(path):
    path = text(path, 1024).replace("\\", "/").rstrip("/")
    if re.match("^[a-zA-Z]:/", path):
        safe(path[3:])
    elif path.startswith("/"):
        safe(path[1:])
    else:
        raise Review("Absoluten Downloadpfad des slskd-Dienstes angeben")
    return path


def remap(root, absolute):
    root, absolute = normalize(root), normalize(absolute)
    is_windows = root[1:3] == ":/"
    if not (absolute.casefold() if is_windows else absolute).startswith(
        (root.casefold() if is_windows else root) + "/"
    ):
        raise Review("Datei außerhalb des slskd-Downloadstamms")
    return safe(absolute[len(root) + 1 :])


def resolve(cfg, peer, f):
    path = text(f["filename"], 1024).replace("\\", "/")
    path = re.sub("^[A-Za-z]:/?", "", path)
    path = re.sub("^//[^/]+/?", "", path)
    path = re.sub("^@@[a-zA-Z0-9]{5,}/?", "", path)
    full = safe(path)
    name = full.name
    if f.get("localFilename"):
        result = remap(cfg["peer_root"], f["localFilename"])
        if result.name != name:
            raise Review("abweichender lokaler Name")
        return result
    pattern = cfg.get("peer_pattern", PATTERN)
    if pattern == "{}":
        return safe(name)
    tokens = {
        "SOURCE_USERNAME": peer,
        "SOURCE_PATH": "/".join(full.parts[:-1]),
        "SOURCE_DIRECTORY": full.parent.name,
        "BATCH_ID": f.get("batchId") or "unknown_batch_id",
        "BATCH_EXTERNAL_ID": f.get("externalId") or "unknown_batch_external_id",
        "SEARCH_ID": f.get("searchId") or "unknown_search_id",
        "SEARCH_TEXT": f.get("searchText") or "unknown_search_text",
    }

    def sub(match):
        key = match[1].upper()
        if key not in tokens:
            raise Review("Unbekannter slskd-Platzhalter")
        v = tokens[key]
        if key != "SOURCE_PATH" and "/" in v:
            raise Review("Ungültiger slskd-Ordner")
        return v

    folder = TOKEN.sub(sub, pattern)
    if any(c in folder for c in "{}"):
        raise Review("Beschädigte slskd-Vorlage")
    return safe((folder + "/" if folder else "") + name)


def validate(p):
    cfg = {k: p.get(k, v) for k, v in DEFAULT.items()}
    if type(cfg["inclusive"]) is not bool:
        raise Review("Übernahme externer slskd-Funde prüfen")
    cfg["peer_pattern"] = text(cfg["peer_pattern"], 300)
    resolve(cfg, "artist", {"filename": "album/name.mp3"})
    if cfg["peer_root"]:
        cfg["peer_root"] = normalize(cfg["peer_root"])
    return cfg


def parse(db, cfg, peer, file):
    if (
        not MBID.fullmatch(file["id"])
        or file.get("direction", "Download").lower() != "download"
        or file.get("removed")
        or file.get("isLocked")
        or file.get("username", peer) != peer
    ):
        raise Review("Unbestätigter Download")
    if (
        file.get("state") != "Completed, Succeeded"
        or positive(file["size"]) != file["bytesTransferred"]
        or file.get("bytesRemaining", 0)
    ):
        raise Review("Unvollständiger Download")
    if file["size"] > min(1024, cfg["mb"], db.config["max_mb"]) * 1048576:
        raise Review("Größenlimit")
    if file.get("batchId") and db.get("transfer:" + str(file["batchId"])):
        raise Review("Eigener Auftrag")
    mapped = resolve(cfg, peer, file)
    if mapped.parts[0].casefold() == cfg.get("subfolder", "books-audio").casefold():
        raise Review("Reservierter Zielordner")
    ext = mapped.suffix[1:].lower()
    if ext not in db.config["formats"] or ext not in ("mp3", "flac"):
        raise Review("Format prüfen")
    row = {"title": mapped.name, "ref": file["id"], "artist": peer}
    if extra.denied(row, "slskd", cfg) or any(norm(x) in norm(mapped.name) for x in db.config["exclude"]):
        raise Review("Gesperrter Treffer")
    folder = PurePosixPath(cfg["folder"]) / mapped
    return {
        "transfer": file["id"],
        "peer": peer,
        "title": mapped.name,
        "rel": str(folder),
        "size": file["size"],
        "ext": ext,
        "filename": file["filename"],
    }


def snapshot(db, ctx, owner=None):
    cfg, remote, scope = client.profile(db, "slskd")
    if not cfg.get("inclusive"):
        raise Review("Einbeziehen externer Aufträge nicht aktiviert")
    base, _, headers = client.client(remote, ctx, "slskd")
    music22.require_window(ctx)
    reply = client.request(base + "/api/v0/transfers/downloads", {}, headers)
    if not isinstance(reply, list) or len(reply) > 2000:
        raise Review("slskd-Antwort zu groß")
    candidates = []
    skipped = 0
    count = 0
    for user in reply:
        peer = text(user["username"])
        if extra.ignored(peer, cfg):
            continue
        for directory in user["directories"]:
            for f in directory["files"]:
                count += 1
                if count > 5000:
                    raise Review("Höchstens 5.000 slskd-Dateien pro Abfrage")
                try:
                    record = parse(db, cfg, peer, f)
                except (KeyError, ValueError, TypeError, AttributeError):
                    skipped += 1
                    continue
                candidates.append(record)
    counts = Counter(c["rel"].casefold() for c in candidates)
    seen = Counter(c["transfer"].lower() for c in candidates)
    rows = []
    for c in candidates:
        if (
            counts[c["rel"].casefold()] != 1
            or seen[c["transfer"].lower()] != 1
            or db.get("peer-copy25:" + digest([base, c["transfer"]])) not in (None, owner)
        ):
            skipped += 1
            continue
        rows.append(dict(c, id=digest([scope, c])))
    return cfg, scope, base, rows, skipped


def source(db, api, ctx, record):
    rel = PurePosixPath(record["rel"])
    path = PurePosixPath(db.config["inbox"]) / rel
    for other in [db.config["stage"], db.config["library"]] + [
        v["folder"] for v in db.get("inputs", {}).values()
    ]:
        if path.is_relative_to(other) or PurePosixPath(other).is_relative_to(path):
            raise Review("Überlappender Eingangsordner")
    music22.require_window(ctx)
    check_overlap(path, api.queue(), None, None)
    with opened(music22.DOWNLOADS, rel) as fd:
        st = os.fstat(fd)
    if st.st_nlink != 1 or st.st_size != record["size"] or st.st_mtime > time.time() - db.config["quiet"]:
        raise Review("Nur abgeschlossene, stabile Einzeldateien kopieren")
    return music22.DOWNLOADS, rel, stamp(st)


def verified(db, api, ctx, job):
    _cfg, scope, _base, rows, _ = snapshot(db, ctx, job["id"])
    # The unique transfer has already been reserved, so include this reservation.
    matches = [r for r in rows if r["id"] == job["local"]["id"]]
    if len(matches) != 1 or matches[0] != job["local"] or scope != job["scope"]:
        raise Review("Übernommener Auftrag nicht mehr in slskd bestätigt")
    result = source(db, api, ctx, matches[0])
    if result[2] != job["proof"]:
        raise Review("Datei nach Freigabe verändert")
    return result


def handle(db, api, ctx, action, p):
    _cfg, scope, base, rows, skipped = snapshot(db, ctx)
    if action == "list":
        page = p.get("page", 1)
        if type(page) is not int or not 1 <= page <= 100:
            raise Review("Seite prüfen")
        return {
            "rows": [
                {k: r[k] for k in ("id", "rel", "size", "peer", "title")}
                for r in rows[(page - 1) * 50 : page * 50]
            ],
            "total": len(rows),
            "skipped": skipped,
            "page": page,
        }
    row = next((x for x in rows if x["id"] == p["id"]), None)
    if not row or db.pending():
        raise Review("Zuerst laufende Aufträge prüfen oder Liste aktualisieren")
    _, _, proof = source(db, api, ctx, row)
    key = digest([row, proof])
    now = time.time()
    if action == "preview":
        db.put("inclusive25", {"key": key, "at": now})
        return {
            "key": key,
            "path": str(PurePosixPath(db.config["inbox"]) / row["rel"]),
            "title": row["title"],
            "size": row["size"],
        }
    old = db.get("inclusive25", {})
    if (
        action != "confirm"
        or p.get("authorized") is not True
        or p.get("key") != key
        or old.get("key") != key
        or not 0 <= now - old["at"] < 600
    ):
        raise Review("Aktuelle Vorschau und Berechtigung für diese Kopie bestätigen")
    pending = db.get("transfer-open", [])
    if len(pending) >= 25:
        raise Review("Zu viele offene Aufträge")
    ident = str(uuid.uuid4())
    job = {
        "id": ident,
        "scope": scope,
        "source": "slskd",
        "local": row,
        "proof": proof,
        "desc": {"ext": row["ext"]},
        "size": row["size"],
        "title": row["title"],
        "state": "waiting",
        "created": now,
        "reason": "Lokale Kopie im Medienfenster vorgemerkt",
    }
    with db.db:
        db.db.execute("BEGIN IMMEDIATE")
        db.put("peer-copy25:" + digest([base, row["transfer"]]), ident)
        db.put("inclusive25", {})
        db.put("transfer-open", pending + [ident])
        db.put("transfer-recent", ([ident] + db.get("transfer-recent", []))[:50])
        client.save(db, job)
    return client.public(job)
