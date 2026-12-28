"""Relay Lidarr's native SAB requests to Tidarr, preserving download IDs and paths."""

import contextlib
import http.client
import json
import re
import sqlite3
import time
from datetime import datetime
from urllib.parse import parse_qsl, urlencode


SAB_PATH = "/api/sabnzbd/api"
HISTORY_WINDOW = 500
QUEUE_PATH = "/api/queue/list?offset=0&limit=20000"
MAX_SAB_RESPONSE = 64 * 1024 * 1024
DESCRIPTOR = re.compile(rb'<meta type="title">Tidarr Album ([0-9]{1,18})\|(hires_lossless|lossless|high|low)</meta>')
QUALITY = {"hires_lossless": "max", "lossless": "high", "high": "normal", "low": "low"}
SOURCE_PARENT = "/ssd_downloads/complete/"
SOURCE_ROOT = SOURCE_PARENT + "tidarr/"


def _error(status, message):
    return status, {"Content-Type": "application/json"}, message


def _read_only(pairs):
    p = dict(pairs)
    return (len(p) == len(pairs) and set(p) <= {"mode", "apikey", "output", "start", "limit"}
            and p.get("mode") in {"queue", "history", "version"} and p.get("output", "json") == "json"
            and all(re.fullmatch(r"[0-9]{1,8}", p[k]) for k in ("start", "limit") if k in p))


def forward_sab(method, query, headers, body=b"", *, guard=None):
    """Return (status, response headers, body). Authentication stays with Tidarr."""
    try:
        pairs = parse_qsl(query, keep_blank_values=True, max_num_fields=64)
    except ValueError:
        return _error(400, b'{"status":false,"error":"Invalid SAB query"}')
    if not guard or not guard.native:
        return _error(503, b'{"status":false,"error":"Missing source profile"}')
    if guard.shadow:
        if method != "GET" or body or not _read_only(pairs):
            return _error(403, b'{"status":false,"error":"Comparison is read-only"}')
        # Re-encode validated parameters. Never pass an opaque request target to a live queue.
        query = urlencode(pairs)
    params = {}
    for name, value in pairs:
        if name in ("mode", "name", "start", "limit"):
            if name in params:
                return _error(400, b'{"status":false,"error":"Ambiguous SAB query"}')
            params[name] = value
    mode = params.get("mode", "").lower()
    if mode in ("history", "queue") and params.get("name", "").lower() == "delete":
        return _error(403, b'{"status":false,"error":"Deletion disabled"}')
    # Lidarr uploads multipart only for addfile. Other operations have no request body.
    if (method not in ("GET", "POST") or (method == "POST" and mode != "addfile")
            or (method == "GET" and mode in ("addfile", "addurl"))):
        return _error(405, b'{"status":false,"error":"Unsupported SAB request"}')
    if method == "GET" and mode == "history" and not params.get("name"):
        try:
            start = int(params.get("start", 0))
            limit = int(params.get("limit", 0))
        except ValueError:
            return _error(400, b'{"status":false,"error":"Invalid history pagination"}')
        if start == 0 and (0 < limit < HISTORY_WINDOW or "limit" not in params):
            query = urlencode([(k, v) for k, v in pairs if k != "limit"] + [("limit", HISTORY_WINDOW)])

    request_headers = {
        k: v for k, v in headers.items()
        if k.lower() in {"accept", "authorization", "content-type", "content-encoding", "x-api-key"}
    }
    path = SAB_PATH + "?" + query
    if method == "POST":
        return _submit(path, body, pairs, request_headers, guard)
    return _native("GET", path, request_headers, guard=guard)


def _native(method, path, headers, body=None, *, guard):
    if guard.shadow and method != "GET":
        return _error(403, b'{"status":false,"error":"Comparison is read-only"}')
    parts = guard.native.parts
    transport = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    conn = transport(parts.hostname, parts.port, timeout=45)
    try:
        conn.request(method, path, body=body, headers=headers)
        res = conn.getresponse()
        if not 200 <= res.status < 300:
            status = res.status if 400 <= res.status < 600 else 502
            return _error(status, b'{"status":false,"error":"Tidarr request failed"}')
        response_headers = {
            k: v for k, v in res.getheaders()
            if k.lower() in {"content-type", "content-encoding", "retry-after"}
            and "\r" not in v and "\n" not in v
        }
        data = res.read(MAX_SAB_RESPONSE + 1)
        if len(data) > MAX_SAB_RESPONSE:
            return _error(502, b'{"status":false,"error":"Tidarr response exceeds limit"}')
        # A bounded read can return a valid JSON prefix on premature EOF.
        if res.length not in (0, None):
            return _error(502, b'{"status":false,"error":"Incomplete Tidarr response"}')
        return res.status, response_headers, data
    except (OSError, http.client.HTTPException):
        return _error(502, b'{"status":false,"error":"Tidarr unavailable"}')
    finally:
        conn.close()


def _queue_rows(headers, guard):
    # The SAB view hides other clients' items. The full native queue includes them.
    status, _, data = _native("GET", QUEUE_PATH, headers, guard=guard)
    if status != 200:
        raise ValueError("Native status unavailable")
    page = json.loads(data)
    rows = page["queue"]
    if not isinstance(rows, list) or page.get("total") != len(rows) or page.get("offset") != 0:
        raise ValueError("Incomplete native queue")
    if any(not isinstance(row, dict) or not str(row.get("id") or "").strip() for row in rows):
        raise ValueError("Invalid native queue entry")
    return rows


def _existing(album, headers, guard):
    return next((row for row in _queue_rows(headers, guard) if str(row["id"]) == album), None)


def unavailable_ids(candidates, headers, guard):
    """Apply the addfile guard before Lidarr can choose an ineligible native ID."""
    if not candidates:
        return set()
    blocked = set()
    if guard.db_path and (not guard.shadow or guard.db_path.is_file()):
        with guard.readonly() as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sab_submissions'").fetchone():
                blocked.update(row[0] for row in db.execute(
                    "SELECT album FROM sab_submissions WHERE expires>?", (int(time.time()),)) if row[0] in candidates)
    # Read once per filtered feed, including cached catalogues. Never cache consent to retry.
    by_id = {}
    for row in _queue_rows(headers, guard):
        ident = str(row["id"])
        if ident in candidates:
            if ident in by_id:
                blocked.add(ident)
            by_id[ident] = row
    for ident, row in by_id.items():
        if ident not in blocked and not _retryable(ident, row, guard):
            blocked.add(ident)
    return blocked


def _reserve(album, guard):
    # Commit before POST. A crash or a lost response cannot immediately submit it again.
    if not guard.db_path or guard.shadow:
        return False
    with contextlib.closing(sqlite3.connect(guard.db_path, timeout=5)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS sab_submissions(album TEXT PRIMARY KEY, expires INTEGER NOT NULL)")
        now = int(time.time())
        db.execute("DELETE FROM sab_submissions WHERE expires<=?", (now,))
        return db.execute("INSERT OR IGNORE INTO sab_submissions VALUES (?,?)",
                          (album, now + 600)).rowcount == 1


def _retryable(album, row, guard):
    if not guard or row.get("source") != "lidarr" or row.get("type") != "album":
        return False
    if row.get("status") not in ("finished", "error"):
        return False
    job = "tidarr_nzo_" + album
    page = json.loads(guard.lidarr.get("/api/v1/history", {
        "downloadId": job, "eventType": 1, "pageSize": 1, "sortKey": "date", "sortDirection": "descending"}))
    if not page["records"]:
        return False
    grab = page["records"][0]
    if (grab.get("downloadId", "").lower() != job or grab.get("eventType") not in ("grabbed", 1)
            or not grab.get("albumId") or datetime.fromisoformat(grab["date"].replace("Z", "+00:00")).timestamp()
            > time.time() - guard.cooldown):
        return False
    # /filesystem/type returns "folder" even for missing paths. Check actual listings.
    parent = json.loads(guard.lidarr.get("/api/v1/filesystem", {"path": SOURCE_PARENT}))
    if not any(d["path"].rstrip("/") == SOURCE_ROOT.rstrip("/") for d in parent["directories"]):
        return False
    root = json.loads(guard.lidarr.get("/api/v1/filesystem", {"path": SOURCE_ROOT, "includeFiles": "true"}))
    if root["parent"].rstrip("/") != SOURCE_PARENT.rstrip("/"):
        return False
    return not any(e["name"] == album for e in root["directories"] + root["files"])


def _submit(path, body, pairs, headers, guard):
    markers = DESCRIPTOR.findall(body)
    if len(markers) != 1 or body.count(b'<meta type="title">Tidarr Album ') != 1:
        return _error(400, b'{"status":false,"error":"Expected one native Tidarr album descriptor"}')
    album, quality = [part.decode("ascii") for part in markers[0]]
    if album in getattr(guard, "local_blocks", set)():
        return _error(409, b'{"status":false,"error":"Release blocked in Books & Audio"}')
    auth = {k: v for k, v in headers.items() if k.lower() in {"authorization", "x-api-key"}}
    if "apikey" in dict(pairs):
        auth["X-Api-Key"] = dict(pairs)["apikey"]
    try:
        previous = _existing(album, auth, guard)
        if previous is not None and not _retryable(album, previous, guard):
            return _error(409, b'{"status":false,"error":"Album already present in Tidarr. Existing job preserved."}')
        if not _reserve(album, guard):
            return _error(409, b'{"status":false,"error":"Album submission already in progress"}')
        if previous is not None and _existing(album, auth, guard) != previous:
            return _error(409, b'{"status":false,"error":"Native job changed during retry check"}')
        response = _native("POST", path, headers, body, guard=guard)
        if response[0] != 200:
            return response
        ack = json.loads(response[2])
        if ack.get("status") is not True:
            return response
        if ack.get("nzo_ids") != ["tidarr_nzo_" + album]:
            raise ValueError("Unexpected acknowledgement")
        row = _existing(album, auth, guard)
        accepted = {"queue_download", "download", "queue_processing", "processing"}
        if previous is None:
            accepted.add("finished")
        if (not row or row.get("source") != "lidarr" or row.get("type") != "album"
                or row.get("quality") != QUALITY[quality] or row.get("status") not in accepted):
            raise ValueError("New job not confirmed")
        return response
    except (sqlite3.Error, KeyError, ValueError, TypeError, AttributeError):
        return _error(503, b'{"status":false,"error":"Unable to confirm native Tidarr submission"}')
