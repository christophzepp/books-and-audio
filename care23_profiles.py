"""Read-only clients based on Cleanuparr's RTorrentClient, AmuleClient and wrappers.
Adapted 2026-12-23 from 651a6eb6a69a9dfca5b1e743726d8d14a9797f62.
Copyright Cleanuparr contributors, GPL-3.0, see third_party/care/cleanuparr/LICENSE.
"""
import re
import time
from urllib.parse import unquote
from xmlrpc.client import dumps, loads

from music_audio import Review
from music_clients import row


TORRENT_FIELDS = (
    "d.hash=", "d.name=", "d.is_private=", "d.size_bytes=", "d.completed_bytes=",
    "d.down.rate=", "d.ratio=", "d.state=", "d.complete=", "d.timestamp.finished=",
    "d.custom1=", "d.base_path=", "d.directory=", "d.is_active=", "d.is_multi_file=",
)
FILE_FIELDS = ("f.path=", "f.size_bytes=", "f.priority=", "f.completed_chunks=", "f.size_chunks=")


def _xml(session, key=None, *, trackers=False):
    if key is None:
        method, fields, limit = "d.multicall2", TORRENT_FIELDS, 1000
        args = ("", "main", *fields)
    else:
        if not re.fullmatch(r"[a-fA-F0-9]{40}", key):
            raise Review("Ungültige Torrent-Kennung")
        method, fields, limit = ("t.multicall", ("t.url=",), 250) if trackers else ("f.multicall", FILE_FIELDS, 5000)
        args = (key, "", *fields)
    raw = session.fetch("", raw=True, data=dumps(args, methodname=method).encode(),
                        headers={"Content-Type": "text/xml"}, auth=(session.user, session.key))
    if (b"<!" in raw or b"\0" in raw or raw.count(b"<value") > 31000
            or not raw.decode("utf-8").lstrip().startswith(("<?xml", "<methodResponse"))):
        raise Review("Unzulässige rTorrent-Antwort")
    # Reject alternate encodings and embedded DTDs before feeding the XML parser.
    if raw.lstrip().startswith(b"<?xml"):
        header = raw.split(b"?>", 1)[0].lower()
        if b"encoding" in header and not re.search(rb"""encoding\s*=\s*['"]utf-8['"]""", header):
            raise Review("rTorrent erwartet UTF-8")
    params, method_name = loads(raw)
    if method_name or len(params) != 1 or not isinstance(params[0], list) or len(params[0]) > limit:
        raise Review("Unerwartete Größe der rTorrent-Liste")
    if any(not isinstance(entry, list) or len(entry) != len(fields) for entry in params[0]):
        raise Review("rTorrent meldet unvollständige Angaben")
    return params[0]


def rt_files(session, key):
    return [{"path": entry[0], "size": entry[1]} for entry in _xml(session, key)]


def _seconds(since):
    now = int(time.time())
    return now - since if type(since) is int and 0 < since <= now else None


def _identity(seen, value, size):
    if not isinstance(value, str) or len(value) != size or not re.fullmatch("[a-fA-F0-9]+", value):
        raise Review("Client-Kennung unvollständig")
    key = value.lower()
    if key in seen:
        raise Review("Mehrdeutige Client-Kennung")
    seen.add(key)
    return key


def _join(folder, name):
    if (not isinstance(folder, str) or not folder.startswith("/") or not isinstance(name, str)
            or not name or "/" in name or "\\" in name or name in (".", "..")):
        return None
    return folder.rstrip("/") + "/" + name


def _rtorrent(session):
    seen = set()
    for entry in _xml(session):
        (key, name, private, size, done, speed, ratio, state, complete, since, label,
         base, directory, active, multi) = entry
        _identity(seen, key, 40)
        path = base or (directory if multi else _join(directory, name))
        finished = complete == 1 and size > 0 and done == size
        status = "stopped" if not state or not active else "seeding" if finished else "downloading"
        data = row(key, name, unquote(label), path, status, finished,
                   ratio / 1000 if ratio >= 0 else None, _seconds(since) if finished else None)
        yield dict(data, private=private == 1, finished=finished, speed=speed)


def _amule(session, detail_offset=0):
    response = session.fetch("/api/v1/auth/login", params={"include_token": "true"},
                             json={"password": session.key})
    token = response.get("token")
    if not isinstance(token, str) or not re.fullmatch("[a-zA-Z0-9._~+/=-]{1,8192}", token):
        raise Review("aMule-Anmeldung fehlgeschlagen")
    headers = {"Authorization": "Bearer " + token}

    def collection(resource, **params):
        result = session.fetch("/api/v1/" + resource, headers=headers, params=dict(params, limit=1001))
        items = result[resource]
        if (not isinstance(items, list) or len(items) > 1000
                or result.get("total", len(items)) != len(items)):
            raise Review("aMule-Liste zu groß oder unvollständig")
        return items

    categories = {}
    paths = {}
    for cat in sorted(collection("categories"), key=lambda item: item["index"]):
        if cat["index"] in categories:
            raise Review("aMule-Kategorie mehrdeutig")
        categories[cat["index"]] = cat
        if cat.get("save_path"):
            paths.setdefault(cat["save_path"].rstrip("/"), cat.get("name"))
    active = set()
    for item in collection("downloads", status="all"):
        key = _identity(active, item["hash"], 32)
        category = categories.get(item.get("category_index"), {})
        path = _join(category.get("save_path"), item["name"])
        yield row(key, item["name"], category.get("name"), path, item["status"], False)
    shared = set()
    remaining = 8
    skipped = 0
    for item in collection("shared"):
        key = _identity(shared, item["hash"], 32)
        if key in active or item.get("incomplete") is not False:
            continue
        # The list may omit the directory. Bound detail queries and never invent a category.
        if not item.get("directory") and skipped<detail_offset:
            skipped+=1
        elif not item.get("directory") and remaining:
            remaining -= 1
            detail = session.fetch("/api/v1/shared/" + key, headers=headers)
            if (detail["hash"].lower() != key or detail["name"] != item["name"]
                    or detail["size_bytes"] != item["size_bytes"] or detail.get("incomplete") is not False):
                raise Review("aMule-Freigabe hat sich geändert")
            item = detail
        directory = item.get("directory") or ""
        category = paths.get(directory.rstrip("/"))
        size, sent = item["size_bytes"], item.get("uploaded_bytes_total")
        ratio = sent / size if type(sent) is int and sent >= 0 and size > 0 else None
        data = row(key, item["name"], category, _join(directory, item["name"]), "shared", True,
                   ratio, _seconds(item.get("shared_since_at")))
        yield dict(data, finished=True)


def read(session, cfg):
    try:
        if cfg["kind"] == "rtorrent":
            yield from _rtorrent(session)
        elif cfg["kind"] == "amule":
            yield from _amule(session)
        else:
            raise Review("Ungültiges Leseprofil")
    except Review:
        raise
    except Exception:
        raise Review("Clientdaten unvollständig oder ungültig") from None
