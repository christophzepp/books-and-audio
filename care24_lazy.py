"""LazyLibrarianService.cs port, Cleanuparr contributors, GPLv3.
See third_party/care/cleanuparr/LICENSE. All SNATCHED hashes are reserved.
"""

import re
import time
from ai22 import _clean
from music_audio import Review, digest
import requests
import json
from music_lidarr import origin

STORE = "care24.lazy"
TORRENT = (
    "QBITTORRENT",
    "TRANSMISSION",
    "DELUGEWEBUI",
    "DELUGERPC",
    "UTORRENT",
    "RTORRENT",
)


def request(url, params, headers):
    import care25_transport
    with requests.Session() as session:
        care25_transport.configure(session,params["cmd"] not in ("queueBook","searchBook"))
        session.trust_env = False
        with session.get(
            url,
            params=params,
            headers=headers,
            stream=True,
            allow_redirects=False,
            timeout=(4, care25_transport.timeout(15)),
        ) as res:
            if res.status_code != 200:
                raise Review("Dienst nicht verfügbar")
            raw = bytearray()
            for block in res.iter_content(65536):
                raw.extend(block)
                if len(raw) > 6 * 1048576:
                    raise Review("Antwort zu groß")
            if params["cmd"] in ("queueBook", "searchBook") and raw.strip() == b"OK":
                return dict(Success=True)
            return json.loads(raw)


def call(ctx, cfg, command, **kw):
    if not ctx["media_allowed"]() or not cfg.get("enabled"):
        raise Review("Medienfenster oder LazyLibrarian-Zugang prüfen")
    if cfg["dry"] and command in ("queueBook", "searchBook"):
        raise Review("Testmodus")
    try:
        data = request(
            cfg["url"] + "/api",
            dict(cmd=command, apikey=ctx["unseal"](cfg["secret"]), **kw),
            {},
        )
        if command == "getHistory":
            if (
                not isinstance(data, list)
                or len(data) > 20000
                or any(type(r) is not dict for r in data)
            ):
                raise Review("Historie ungültig oder zu groß")
        elif (
            command == "getDownloadProgress"
            and isinstance(data, dict)
            and "Data" in data
            and data.get("Success", True) is True
        ):
            return data
        elif not isinstance(data, dict) or data.get("Success") is not True:
            raise Review("Befehl nicht bestätigt")
        return data
    except Exception:
        raise Review("LazyLibrarian konnte den Abruf nicht bestätigen") from None


def group(items):
    adopted = {
        str(i.get("DownloadID")).casefold()
        for i in items
        if str(i.get("Origin") or "new").casefold() != "new"
    }
    result = {}
    for i in items:
        key = i.get("DownloadID")
        if (
            not isinstance(key, str)
            or not key
            or str(i.get("Status")).casefold() != "snatched"
        ):
            continue
        category = str(i.get("NZBmode")).casefold()
        source = str(i.get("Source")).upper()
        ident = key.casefold()
        entry = result.setdefault(
            ident,
            dict(
                title=_clean(str(i.get("NZBtitle") or "Ohne Titel"))[:180],
                books=[],
                source=source,
                id=key,
                protected=False,
                adopted=ident in adopted,
            ),
        )
        valid = (
            source in TORRENT
            and category in ("torrent", "torznab", "magnet")
            or source == "SABNZBD"
            and category == "nzb"
        )
        book = i.get("BookID")
        library = str(i.get("AuxInfo")).casefold()
        if (
            not valid
            or source != entry["source"]
            or not isinstance(book, str)
            or not book
            or len(book) > 100
            or not book.isprintable()
            or book.casefold() == "unknown"
            or library not in ("ebook", "audiobook")
        ):
            entry["protected"] = True
        elif (book, library) not in entry["books"]:
            entry["books"].append((book, library))
    return result


def reservations(db, ctx):
    cfg = db.get(STORE, {})
    return group(call(ctx, cfg, "getHistory")) if cfg.get("enabled") else {}


def handle(db, ctx, op, p):
    cfg = db.get(STORE, {})
    state = db.get(STORE + ".state", {})

    def status():
        return dict(
            enabled=cfg.get("enabled", False),
            url=cfg.get("url", ""),
            dry=cfg.get("dry", True),
            blocked=bool(state.get("pending")),
            revision=digest(cfg),
        )

    if op == "settings":
        return status()
    if digest(cfg) != p.get("revision"):
        raise Review("Profil neu laden")
    if op == "ack" and p.get("confirm") is True:
        state.pop("pending", None)
        db.put(STORE + ".state", state)
        return status()
    if state.get("pending"):
        raise Review("Unbestätigte Aktion zuerst prüfen")
    if op == "save":
        url = origin(p["url"])
        key = p.get("key")
        if key and (
            not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9._~-]{1,256}", key)
        ):
            raise Review("API-Schlüssel prüfen")
        if not key and cfg.get("url") != url:
            raise Review("Neuer Zugang benötigt einen neuen Schlüssel")
        if (
            type(p.get("enabled")) is not bool
            or type(p.get("dry")) is not bool
            or p.get("confirm") is not True
        ):
            raise Review("Zugang und Betriebsart bestätigen")
        cfg = dict(
            enabled=p["enabled"],
            dry=p["dry"],
            url=url,
            secret=ctx["seal"](key) if key else cfg["secret"],
        )
        if cfg["enabled"]:
            call(ctx, cfg, "getVersion")
        db.put(STORE, cfg)
        return status()
    if op not in ("preview", "search") or not cfg.get("enabled"):
        raise Review("Zugang aktivieren")
    records = reservations(db, ctx)
    now = int(time.time())

    def match(row):
        return digest([cfg, row])

    if op == "preview":
        rows = []
        for item in list(records.values())[:250]:
            rows.append(
                dict(
                    title=item["title"],
                    source=item["source"],
                    books=len(item["books"]),
                    token=match(item)
                    if not item["protected"]
                    and not item["adopted"]
                    and 1 <= len(item["books"]) <= 10
                    else None,
                )
            )
        state.update(at=now, offers=[r["token"] for r in rows if r["token"]])
        db.put(STORE + ".state", state)
        return dict(total=len(records), rows=rows)
    token = p.get("token")
    selected = next((x for x in records.values() if match(x) == token), None)
    if (
        p.get("confirm") is not True
        or token not in state.get("offers", [])
        or not selected
        or not 0 <= now - state["at"] <= 180
        or now - state.get("used", {}).get(token, 0) < 86400
    ):
        raise Review("Vorschau fehlt, wurde verwendet oder ist veraltet")
    progress = call(
        ctx,
        cfg,
        "getDownloadProgress",
        source=selected["source"],
        downloadid=selected["id"],
    )
    if (progress.get("Data") or progress.get("data") or {}).get("progress") != -1:
        raise Review("Client hält den Download noch oder sein Zustand ist unklar")
    if cfg["dry"]:
        return dict(simulated=True)
    state["pending"] = token
    state["used"] = {k: t for k, t in state.get("used", {}).items() if now - t < 86400}
    state["used"][token] = now
    db.put(STORE + ".state", state)
    for book, library in selected["books"]:
        call(
            ctx,
            cfg,
            "queueBook",
            id=book,
            **({"type": "AudioBook"} if library == "audiobook" else {}),
        )
    for book in dict(selected["books"]):
        call(ctx, cfg, "searchBook", id=book)
    state.pop("pending")
    state["offers"] = []
    db.put(STORE + ".state", state)
    return dict(simulated=False)
