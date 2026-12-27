"""Client-scoped SAB gateway for spoken audio.

Adapted from the server's listenarr-tidarr bridge.py and server.py. Preserve
Listenarr's virtual IDs, pinned releases, hidden jobs and FLAC count checks.
The native Tidarr queue also contains Lidarr jobs. Never send this entire
queue, or privileged SAB responses/configuration, to a book client.
"""
import contextlib
import email.policy
import hashlib
import os
import re
import secrets
import sqlite3
import stat
import time
from email.parser import BytesParser
from pathlib import Path, PurePosixPath
from urllib.parse import parse_qsl, urlsplit
from xml.parsers import expat

from lidarr29_engine.decode167 import FORMATS
from lidarr29_engine.sab_history import DESCRIPTOR, QUALITY

TOKEN = re.compile(r"[0-9a-f]{64}")
LEGACY = re.compile(r"[0-9a-f]{32}")
ALBUM = re.compile(r"[1-9][0-9]{0,15}")
JOB = re.compile(r"[a-zA-Z0-9_-]{1,128}")
CATEGORY = "listenarr-tidarr"
ACTIVE = {"queue_download", "download", "queue_processing", "processing"}
DATABASE = "booksab30.sqlite"


class Fault(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _check(condition, detail="Invalid SAB request", status=400):
    if not condition:
        raise Fault(status, detail)


def _number(value, maximum):
    _check(isinstance(value, str) and re.fullmatch(r"[0-9]{1,8}", value))
    return min(int(value), maximum)


def _safe_path(value):
    path = PurePosixPath(value)
    _check(path.is_absolute() and ".." not in path.parts and str(path) == str(value).rstrip("/")
           and not str(path).startswith("//") and not re.search(r"[\\\x00-\x1f]", str(path)),
           "Invalid download path")
    return path


@contextlib.contextmanager
def _db(state):
    state = Path(state)
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    file = state / DATABASE
    _check(not state.is_symlink() and not file.is_symlink(), "Invalid state location", 503)
    with contextlib.closing(sqlite3.connect(file, timeout=10)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("""CREATE TABLE IF NOT EXISTS jobs (
            ref TEXT PRIMARY KEY, client TEXT NOT NULL, service TEXT NOT NULL,
            job TEXT COLLATE NOCASE UNIQUE, title TEXT NOT NULL, artist TEXT, album TEXT,
            tracks INTEGER, quality TEXT, submitted INTEGER NOT NULL,
            completed INTEGER NOT NULL DEFAULT 0, hidden INTEGER NOT NULL DEFAULT 0)""")
        db.execute("""CREATE TABLE IF NOT EXISTS legacy (
            token TEXT PRIMARY KEY, album_id TEXT, artist TEXT, album TEXT, tracks INTEGER)""")
        db.execute("""CREATE TABLE IF NOT EXISTS imported (
            ref TEXT PRIMARY KEY, job TEXT UNIQUE, submitted INTEGER, completed INTEGER, hidden INTEGER)""")
        yield db


def owned_ids(state):
    """IDs to exclude from Lidarr, including uncertain and locally dismissed jobs."""
    file = Path(state) / DATABASE
    _check(not file.is_symlink() and not file.parent.is_symlink(), "Invalid state location", 503)
    if not file.exists():
        _check(not (file.parent / "jobs.sqlite3").exists(), "Legacy migration pending", 503)
        return set()
    with contextlib.closing(sqlite3.connect(file.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        return {"tidarr_nzo_" + row[0] for row in db.execute(
            "SELECT ref FROM jobs WHERE service='tidarr'")}


def shared_state():
    return Path(os.getenv("BA22_ROOT", "/admin-state/automation22")) / "book30"


@contextlib.contextmanager
def album_mutex(state, ident):
    """Serialize competing Lidarr and book submissions in separate workers."""
    if os.getenv("BA_BOOK30") != "1":
        yield
        return
    import fcntl
    state = Path(state)
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    _check(not state.is_symlink(), "Invalid state location", 503)
    # Keep a bounded number of lock files, even for large libraries.
    path = state / ("submission-%02d.lock" % (int(ident) % 64))
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Fault(409, "Another submission is in progress") from None
        yield
    finally:
        os.close(fd)


def _music_reserved(state, ident):
    if os.getenv("BA_BOOK30") != "1":
        return False
    path = Path(state).parent / "lidarr29" / "grabs.sqlite3"
    _check(not path.is_symlink() and not path.parent.is_symlink(), "Invalid music state", 503)
    if not path.exists():
        return False
    with contextlib.closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sab_submissions'").fetchone():
            return bool(db.execute("SELECT 1 FROM sab_submissions WHERE album=? AND expires>?",
                                   (ident, int(time.time()))).fetchone())
    return False


def without_books(page):
    """Filter one SAB response page, querying the ownership ledger once."""
    rows = page.get("slots")
    _check(isinstance(rows, list), "Invalid Tidarr page", 502)
    if not rows:
        return
    owned = owned_ids(shared_state())
    kept = []
    for row in rows:
        ident = row.get("nzo_id")
        _check(isinstance(ident, str) and re.fullmatch(r"tidarr_nzo_[0-9]{1,18}", ident, re.I),
               "Invalid native job ID", 502)
        if ident.lower() not in owned:
            kept.append(row)
    page["slots"] = kept
    if "noofslots" in page:
        page["noofslots"] = max(len(kept), int(page["noofslots"]) - (len(rows) - len(kept)))
    if not kept and not page.get("noofslots") and page.get("status") == "Downloading":
        page["status"] = "Idle"


def _release(values):
    ident, quality, title, artist, album, tracks = values
    ident = str(ident)
    _check(ALBUM.fullmatch(ident) and quality in {"lossless", "hires_lossless"}
           and type(tracks) is int and 0 < tracks < 10000 and all(
               isinstance(v, str) and 0 < len(v.strip()) <= 1250 and not re.search(r"[\x00-\x1f]", v)
               for v in (title, artist, album)), "Invalid spoken release")
    return ident, quality, title, artist, album, tracks


def _legacy_release(row):
    return _release((row["album_id"], "lossless", f'{row["artist"]} - {row["album"]} [FLAC]',
                     row["artist"], row["album"], row["tracks"]))


def import_legacy(state):
    """Migrate an offline SQLite backup, keeping old descriptors and all job identities.

    Never open the original adapter database for writing. Re-running this on
    startup may add previously unseen rows but cannot resurrect hidden jobs.
    """
    source = Path(state) / "jobs.sqlite3"
    if not source.exists():
        return 0
    _check(source.is_file() and not source.is_symlink(), "Invalid legacy database", 503)
    with contextlib.closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as old, _db(state) as db:
        old.row_factory = sqlite3.Row
        old.execute("PRAGMA trusted_schema=OFF")
        if not old.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='releases'").fetchone():
            return 0
        db.execute("BEGIN IMMEDIATE")
        count = 0
        for row in old.execute("SELECT album_id,token,artist,album,tracks,job,submitted,completed,hidden FROM releases"):
            ident, quality, title, artist, album, tracks = _legacy_release(row)
            _check(LEGACY.fullmatch(row["token"]), "Invalid legacy descriptor", 503)
            db.execute("INSERT OR IGNORE INTO legacy VALUES(?,?,?,?,?)",
                       (row["token"], ident, artist, album, tracks))
            saved = db.execute("SELECT * FROM legacy WHERE token=?", (row["token"],)).fetchone()
            _check(_legacy_release(saved) == _legacy_release(row), "Conflicting legacy descriptor", 409)
            if row["job"] is None:
                continue
            _check(JOB.fullmatch(row["job"]) and row["hidden"] in (0, 1),
                   "Invalid legacy job", 503)
            snapshot = (ident, row["job"], row["submitted"], row["completed"], row["hidden"])
            previous = db.execute("SELECT * FROM imported WHERE ref=?", (ident,)).fetchone()
            if previous and tuple(previous) != snapshot:
                # Final pre-cutover refresh. Accept only if the previous shadow
                # copy has not simultaneously changed on this side.
                local = db.execute("""SELECT ref,job,submitted,completed,hidden FROM jobs
                                    WHERE ref=? AND service='tidarr' AND client='listenarr'""", (ident,)).fetchone()
                _check(local and tuple(local) in {tuple(previous), snapshot},
                       "Both sides changed a legacy job", 409)
                db.execute("UPDATE jobs SET job=?,submitted=?,completed=?,hidden=? WHERE ref=?",
                           (*snapshot[1:], ident))
            else:
                db.execute("""INSERT OR IGNORE INTO jobs
                           VALUES(?,'listenarr','tidarr',?,?,?,?,?,?,?,?,?)""",
                           (ident, row["job"], title, artist, album, tracks, quality,
                            row["submitted"], row["completed"], row["hidden"]))
            saved = db.execute("SELECT * FROM jobs WHERE job=?", (row["job"],)).fetchone()
            _check(saved and saved["ref"] in {ident, "retired:" + ident + ":" + row["job"]}
                   and saved["client"] == "listenarr"
                   and saved["artist"] == artist and saved["album"] == album and saved["tracks"] == tracks,
                   "Conflicting legacy job", 409)
            if not previous or tuple(previous) != snapshot:
                db.execute("""INSERT INTO imported VALUES(?,?,?,?,?) ON CONFLICT(ref) DO UPDATE SET
                           job=excluded.job,submitted=excluded.submitted,completed=excluded.completed,
                           hidden=excluded.hidden""", snapshot)
            count += 1
        return count


def _descriptor(token, marker):
    return ('<?xml version="1.0" encoding="utf-8"?>\n<nzb xmlns="http://www.newzbin.com/DTD/2003/nzb">'
            '<head><meta type="' + marker + '">' + token + '</meta></head></nzb>').encode()


def nzb(token, title):
    # Do not expose the album ID or the API key. The release title is returned
    # by the authenticated indexer, never trusted from an uploaded descriptor.
    _check(TOKEN.fullmatch(token))
    return _descriptor(token, "books-audio-spoken")


def _legacy_lookup(state, token):
    _check(LEGACY.fullmatch(token))
    with _db(state) as db:
        row = db.execute("SELECT * FROM legacy WHERE token=?", (token,)).fetchone()
    _check(row, "Unknown spoken release", 404)
    return _legacy_release(row)


def legacy_nzb(state, token):
    _legacy_lookup(state, token)
    return _descriptor(token, "listenarr-tidarr")


def _from_url(url, profile):
    base = profile["base_url"].rstrip("/")
    match = re.fullmatch(re.escape(base) + r"/nzb/([0-9a-f]{64})\.nzb", url)
    if match:
        return match[1]
    if profile["client"] == "listenarr" and profile.get("legacy_url"):
        origin = profile["legacy_url"].rstrip("/")
        value = urlsplit(url)
        path = url.split("?", 1)[0]
        match = re.fullmatch(re.escape(origin) + r"/grab/([0-9a-f]{32})\.nzb", path)
        if match and not value.fragment and all(k == "apikey" for k, _ in parse_qsl(
                value.query, keep_blank_values=True, max_num_fields=1)):
            return match[1]
    raise Fault(400, "Foreign NZB URL")


def _parts(body, content_type, maximum):
    _check(0 < len(body) <= 16 * 1024**2, "Invalid upload size", 413)
    _check(len(content_type) <= 512 and "\r" not in content_type and "\n" not in content_type
           and content_type.lower().startswith("multipart/form-data;"), "Expected multipart upload")
    # ReadMeABook includes the key in the form. Reject nested messages
    # and bound the number of fields even before processing that key.
    _check(body.lower().count(b"content-disposition:") <= maximum and not
           re.search(rb"(?im)^content-type:\s*(?:multipart|message)/", body), "Invalid upload")
    message = BytesParser(policy=email.policy.default).parsebytes(
        b"Content-Type: " + content_type.encode("ascii") + b"\r\nMIME-Version: 1.0\r\n\r\n" + body)
    _check(not message.defects and message.is_multipart(), "Expected multipart upload")
    parts = list(message.iter_parts())
    _check(0 < len(parts) <= maximum and all(not p.defects and not p.is_multipart()
           and p.get_content_disposition() == "form-data" and len(p.get_all("content-disposition")) == 1
           for p in parts), "Invalid multipart upload")
    return parts


def _filename(part):
    # Chaptarr and ReadMeABook use a filename instead of an nzbname query
    # parameter. Preserve that name without relaying the untrusted MIME headers.
    name = part.get_filename() or ""
    name = re.split(r"[/\\]", name)[-1]
    return re.sub(r"(?i)\.nzb$", "", name) if name.isprintable() and len(name) <= 600 else ""


def _multipart(body, content_type, args=None):
    part = _parts(body, content_type, 1)[0]
    _check(part.get_param("name", header="content-disposition") == "name", "Expected one NZB file")
    if args is not None and _filename(part):
        args.setdefault("nzbname", _filename(part))
    return part.get_payload(decode=True) or b""


def normalize_upload(content_type, body):
    """Convert ReadMeABook's FormData to a strict single-file SAB request."""
    data = None
    args = {}
    for part in _parts(body, content_type, 7):
        name = part.get_param("name", header="content-disposition")
        raw = part.get_payload(decode=True) or b""
        if name == "nzbfile":
            _check(data is None and raw, "Expected one NZB file")
            data = raw
            if _filename(part):
                args["nzbname"] = _filename(part)
        else:
            _check(name in {"mode", "cat", "output", "priority", "pp", "apikey"} and name not in args
                   and len(raw) <= 160 and raw.isascii() and raw.decode().isprintable(), "Invalid upload field")
            args[name] = raw.decode()
    _check(data and args.get("mode") == "addfile" and args.get("apikey")
           and args.get("output") == "json" and args.get("pp", "3") == "3", "Incomplete upload")
    return (args, *_pack(data))


def _read_token(data):
    """Only a genuine segment-bearing NZB may go to regular SAB."""
    if len(data) < 1024:
        found = re.search(rb'<meta type="(books-audio-spoken|listenarr-tidarr)">([0-9a-f]+)</meta>', data)
        if found:
            marker, token = (x.decode("ascii") for x in found.groups())
            pattern = TOKEN if marker == "books-audio-spoken" else LEGACY
            _check(pattern.fullmatch(token) and data == _descriptor(token, marker),
                   "Invalid private descriptor")
            return token
    _check(not re.search(rb"books-audio-spoken|listenarr-tidarr|tidarr album|<!ENTITY", data, re.I),
           "Invalid private descriptor")
    # Parse incrementally, avoiding an XML node per article in large NZBs.
    stack = []
    has_segment = False

    def start(name, attrs):
        nonlocal has_segment
        if not stack:
            _check(name == "nzb")
        _check(len(stack) < 16 and attrs.get("type") not in {"listenarr-tidarr", "books-audio-spoken"})
        if stack == ["nzb", "file", "segments"] and name == "segment":
            has_segment = True
        stack.append(name)

    reader = expat.ParserCreate()
    reader.StartElementHandler = start
    reader.EndElementHandler = lambda name: stack.pop()
    reader.EntityDeclHandler = lambda *_: _check(False)
    try:
        reader.Parse(data, True)
    except expat.ExpatError:
        raise Fault(400, "Invalid NZB XML") from None
    _check(has_segment, "No Usenet segments")
    return None


def _pack(data):
    boundary = secrets.token_hex(20)
    head = (f'--{boundary}\r\nContent-Disposition: form-data; name="name"; filename="release.nzb"\r\n'
            'Content-Type: application/x-nzb\r\n\r\n').encode()
    return head + data + f"\r\n--{boundary}--\r\n".encode(), "multipart/form-data; boundary=" + boundary


def _native(upstream, ids, *, polling=False):
    # Reading Tidarr's normal SAB history would walk every music folder.
    # Instead consume the metadata-only queue and retain only our IDs.
    page = upstream.jobs() if polling and hasattr(upstream, "jobs") else upstream("native", {}, b"", "")
    rows = page.get("queue")
    _check(isinstance(rows, list) and type(page.get("offset")) is int and page["offset"] == 0
           and type(page.get("total")) is int and page["total"] == len(rows),
           "Incomplete Tidarr queue", 503)
    selected = {}
    for item in rows:
        _check(isinstance(item, dict) and type(item.get("id")) in (str, int)
               and str(item["id"]).strip() and str(item["id"]) == str(item["id"]).strip(),
               "Invalid Tidarr queue", 503)
        ident = str(item["id"])
        if ident in ids:
            _check(ident not in selected, "Ambiguous Tidarr identity", 409)
            selected[ident] = item
    return selected


def _matches(item, row):
    return bool(item and item.get("source") == "lidarr" and item.get("type") == "album"
                and item.get("artist") == row["artist"] and item.get("title") == row["album"]
                and item.get("quality") == QUALITY[row["quality"]])


def _staging(profile):
    root = Path(_safe_path(profile.get("staging", "/ssd_downloads/complete/tidarr")))
    _check(root.is_dir() and root.resolve() == root, "Staging unavailable", 503)
    return root


def completed_size(root, album_id, tracks):
    """Accept exactly the expected FLAC tracks under an isolated album folder."""
    if not ALBUM.fullmatch(album_id):
        return 0
    folder = root / album_id

    def access_error(exc):
        raise exc

    size = count = 0
    try:
        if root.resolve() != root or folder.is_symlink() or not folder.is_dir():
            return 0
        device = root.stat().st_dev
        for base, dirs, files in os.walk(folder, followlinks=False, onerror=access_error):
            for name in dirs:
                info = (Path(base) / name).lstat()
                if not stat.S_ISDIR(info.st_mode) or info.st_dev != device:
                    return 0
            for name in files:
                path = Path(base) / name
                info = path.lstat()
                if not stat.S_ISREG(info.st_mode) or info.st_dev != device:
                    return 0
                if path.suffix.lower() in FORMATS:
                    if path.suffix.lower() != ".flac" or info.st_size <= 0:
                        return 0
                    count += 1
                    size += info.st_size
    except OSError:
        return 0
    return size if count == tracks else 0


def seed_sab(state, client, ids):
    """Adopt only known regular SAB IDs from a verified client migration."""
    with _db(state) as db:
        db.execute("BEGIN IMMEDIATE")
        for job in ids:
            _check(JOB.fullmatch(job) and not job.lower().startswith(("tidarr_nzo_", "listenarr_tidarr_")),
                   "Invalid inherited SAB ID")
            db.execute("""INSERT OR IGNORE INTO jobs(ref,client,service,job,title,submitted)
                       VALUES(?,?,'sab',?,'',0)""", ("seed:" + job, client, job))
            saved = db.execute("SELECT client,service FROM jobs WHERE job=?", (job,)).fetchone()
            _check(saved and saved["service"] == "sab" and saved["client"] == client,
                   "Conflicting inherited SAB ID", 409)


def _ack(job):
    return {"status": True, "nzo_ids": [job]}


def _submit_tidarr(profile, state, upstream, release, requested_name=""):
    ident, quality, title, artist, album, tracks = _release(release)
    client = profile["client"]
    # BookOrbit rediscovers its own jobs by the stable prefix it includes
    # in nzbname. Use that name only for display and ownership, never for
    # native release validation or filesystem access.
    if client == "bookorbit" and requested_name:
        _check(re.fullmatch(r"bookorbit-[0-9]{1,20}-[A-Fa-f0-9]{40,64}-[^\x00-\x1f]{1,1024}", requested_name),
               "Invalid BookOrbit job identity")
        title = requested_name
    cooldown = int(profile.get("cooldown_hours", 24))
    _check(0 <= cooldown <= 168)
    with _db(state) as db:
        prior = db.execute("SELECT * FROM jobs WHERE ref=?", (ident,)).fetchone()
    if prior and not prior["hidden"]:
        _check(prior["client"] == client and prior["artist"] == artist and prior["album"] == album
               and prior["tracks"] == tracks and prior["quality"] == quality
               and (client != "bookorbit" or prior["title"] == title),
               "Prior submission cannot be verified for this client", 409)
        current = _native(upstream, {ident}).get(ident)
        _check(_matches(current, prior) and current.get("status") in ACTIVE | {"finished"},
               "Prior submission cannot be verified for this client", 409)
        return _ack(prior["job"])
    if prior:
        _check(time.time() >= max(prior["submitted"], prior["completed"]) + cooldown * 3600,
               "Release is on cooldown", 409)
    _check(not profile.get("legacy_only"), "Legacy endpoint is for existing jobs", 403)
    _check(not _music_reserved(state, ident), "Album is reserved by the music client", 409)
    root = _staging(profile)
    _check(not os.path.lexists(root / ident) and not _native(upstream, {ident}),
           "Album or staging folder is already in use", 409)
    data = upstream("descriptor", {"id": ident, "quality": quality}, b"", "")
    _check(isinstance(data, bytes) and len(data) <= 1024**2
           and DESCRIPTOR.findall(data) == [(ident.encode(), quality.encode())]
           and data.count(b'<meta type="title">Tidarr Album ') == 1,
           "Unexpected Tidarr descriptor", 502)
    body, mime = _pack(data)
    # Reserve globally across profiles *before* POST. After response loss we
    # only adopt an exact native match. There is no automatic resubmission.
    job = "LISTENARR_TIDARR_" + secrets.token_hex(16).upper()
    with _db(state) as db:
        db.execute("BEGIN IMMEDIATE")
        current = db.execute("SELECT * FROM jobs WHERE ref=?", (ident,)).fetchone()
        _check(current == prior, "Another submission is in progress", 409)
        if prior:
            db.execute("UPDATE jobs SET service='retired',ref=? WHERE ref=?",
                       ("retired:" + ident + ":" + prior["job"], ident))
        db.execute("""INSERT INTO jobs(ref,client,service,job,title,artist,album,tracks,quality,submitted)
                   VALUES(?,?,'tidarr',?,?,?,?,?,?,?)""",
                   (ident, client, job, title, artist, album, tracks, quality, int(time.time())))
    pending_post = True
    try:
        _check(not os.path.lexists(root / ident) and not _native(upstream, {ident}),
               "Album identity changed", 409)
        pending_post = False
        ack = upstream("tidarr", {"mode": "addfile", "output": "json"}, body, mime)
    except Exception as exc:
        # The provider explicitly refused a rate-limited request. Any other
        # transport error after dispatch might conceal an accepted submission.
        if pending_post or getattr(exc, "status", None) == 429:
            with _db(state) as db:
                db.execute("DELETE FROM jobs WHERE job=?", (job,))
                if prior:
                    db.execute("UPDATE jobs SET service='tidarr',ref=? WHERE job=?", (ident, prior["job"]))
        raise
    _check(ack.get("status") is True and ack.get("nzo_ids") == ["tidarr_nzo_" + ident],
           "Unexpected Tidarr acknowledgement", 502)
    item = _native(upstream, {ident}).get(ident)
    _check(_matches(item, dict(artist=artist, album=album, quality=quality))
           and item.get("status") in ACTIVE | {"finished"},
           "Unconfirmed Tidarr submission", 502)
    return _ack(job)


def _sab_enabled(profile):
    return profile.get("sab_enabled", True) is True and not profile.get("legacy_only")


def _submit_regular(profile, state, upstream, params, data):
    _check(_sab_enabled(profile), "Regular SAB is disabled", 403)
    client = profile["client"]
    ref = "sab:" + hashlib.sha256(data).hexdigest()
    args = {"mode": "addfile", "output": "json", "cat": profile.get("sab_category", profile["category"])}
    for key in ("nzbname", "priority", "password"):
        if key in params:
            _check(len(params[key]) <= 1024 and not re.search(r"[\r\n\x00]", params[key]))
            args[key] = params[key]
    body, mime = _pack(data)
    with _db(state) as db:
        db.execute("BEGIN IMMEDIATE")
        prior = db.execute("SELECT * FROM jobs WHERE ref=?", (ref,)).fetchone()
        if prior:
            _check(prior["client"] == client and prior["job"] and not prior["hidden"],
                   "Prior SAB submission cannot be reused", 409)
            return _ack(prior["job"])
        db.execute("""INSERT INTO jobs(ref,client,service,title,submitted)
                   VALUES(?,?,'sab',?,?)""", (ref, client, params.get("nzbname", ""), int(time.time())))
    response = upstream("sab", args, body, mime)
    ids = response.get("nzo_ids")
    _check(response.get("status") is True and isinstance(ids, list) and len(ids) == 1
           and isinstance(ids[0], str) and JOB.fullmatch(ids[0])
           and not ids[0].lower().startswith(("tidarr_nzo_", "listenarr_tidarr_")),
           "Unexpected SAB acknowledgement", 502)
    with _db(state) as db:
        _check(db.execute("UPDATE OR IGNORE jobs SET job=? WHERE ref=? AND job IS NULL",
                          (ids[0], ref)).rowcount, "SAB identity conflict", 409)
    return _ack(ids[0])


def _tidarr_slots(mode, rows, profile, state, upstream, category):
    if not rows:
        return []
    native = _native(upstream, {r["ref"] for r in rows}, polling=True)
    slots = []
    for row in rows:
        ident, job = row["ref"], row["job"]
        item = native.get(ident)
        stage = item.get("status") if _matches(item, row) else None
        if stage in ACTIVE:
            if mode == "queue":
                slots.append((row["submitted"], dict(
                    nzo_id=job, filename=row["title"], cat=category,
                    status="Downloading" if stage in {"download", "processing"} else "Queued",
                    timeleft="0:00:00", percentage=0, mb=0, mbleft=0)))
            continue
        if mode != "history" or stage is None and time.time() - row["submitted"] < 60:
            continue
        size = 0
        if stage == "finished":
            size = completed_size(_staging(profile), ident, row["tracks"])
        status = "Completed" if size else "Failed"
        message = ("" if size else "Tidarr staging is incomplete or unsafe" if stage == "finished"
                   else "Tidarr job failed or is unavailable")
        if size and not row["inherited"] and profile.get("gate_status"):
            verdict = profile["gate_status"](8081, dict(
                nzo_id="tidarr_nzo_" + ident, storage="/downloads/" + ident, name=row["title"]))
            if verdict != "ok":
                status = "Failed" if verdict in ("absent", "previous", "defekt") else "Verifying"
                size, message = 0, "Audio verification: " + status
        when = row["completed"]
        if not when and status != "Verifying":
            when = int(time.time())
            if profile.get("live") is True:
                with _db(state) as db:
                    db.execute("UPDATE jobs SET completed=? WHERE job=? AND completed=0", (when, job))
        slots.append((row["submitted"], dict(
            nzo_id=job, name=row["title"], category=category, bytes=size, completed=when,
            status=status, fail_message=message,
            storage=str(_safe_path(profile["tidarr_path"]) / ident) if size else "")))
    return slots


def _regular_slots(mode, rows, profile, upstream, category):
    if not rows:
        return []
    owned = {r["job"].lower(): r for r in rows}
    args = {"mode": mode, "output": "json",
            "category": profile.get("sab_category", profile["category"])}
    if len(rows) <= 80:
        args["nzo_ids"] = ",".join(r["job"] for r in rows)
    # SAB defaults to a short page even for limit=0. Large installations
    # should poll by category, not once per group of historical job IDs.
    # Some versions ignore filters. Recheck ownership and category locally.
    slots, seen = [], set()
    offset = 0
    expected = None
    while True:
        response = upstream("sab", dict(args, start=str(offset), limit="500"), b"", "")
        page = response.get(mode, {})
        entries = page.get("slots")
        _check(isinstance(entries, list), "Invalid SAB response", 502)
        total = str(page.get("noofslots", len(entries)))
        _check(re.fullmatch(r"[0-9]{1,6}", total) and int(total) <= 100000, "Invalid SAB size", 502)
        if expected is None:
            expected = int(total)
        _check(expected == int(total) and offset + len(entries) <= expected
               and (entries or expected == 0), "Incomplete SAB response", 502)
        for source in entries:
            _check(isinstance(source, dict), "Invalid SAB item", 502)
            key = str(source.get("nzo_id", "")).lower()
            _check(key and key not in seen, "SAB page changed during read", 502)
            seen.add(key)
            if key not in owned:
                continue
            row = owned[key]
            if str(source.get("category") or source.get("cat") or "").casefold() != args["category"].casefold():
                continue
            status = source.get("status")
            _check(isinstance(status, str) and re.fullmatch(r"[a-zA-Z _-]{1,48}", status),
                   "Invalid SAB status", 502)
            fields = ("filename", "timeleft", "percentage", "mb", "mbleft", "size", "sizeleft",
                      "priority") if mode == "queue" else ("name", "bytes", "completed", "download_time", "size")
            slot = {k: source[k] for k in fields if k in source and type(source[k]) in (str, int, float)}
            slot.update(status=status, nzo_id=row["job"])
            if mode == "queue":
                slot["cat"] = category
            else:
                slot["category"] = category
                slot["fail_message"] = "SAB download failed" if status.lower() == "failed" else ""
                slot["storage"] = ""
                if status.lower() == "completed":
                    path = _safe_path(source.get("storage") or "")
                    root = _safe_path(profile.get("sab_root", "/ssd_downloads/complete"))
                    _check(root in path.parents and path.relative_to(root).parts[0] != "tidarr",
                           "Unexpected SAB download path", 502)
                    slot["storage"] = str(_safe_path(profile.get("sab_path", str(root))) / path.relative_to(root))
            slots.append((row["submitted"], slot))
        offset += len(entries)
        if offset == expected:
            break
    return slots


def _slots(params, profile, state, upstream):
    mode = params["mode"]
    start = _number(params.get("start", "0"), 10_000_000)
    limit = _number(params.get("limit", "0"), 100_000)
    requested = {s.lower() for s in (params.get("nzo_ids") or params.get("nzo_id", "")).split(",") if s}
    category = profile.get("sab_category", profile["category"]) if _sab_enabled(profile) else profile["category"]
    category = params.get("cat") or params.get("category") or category
    with _db(state) as db:
        rows = db.execute("""SELECT jobs.*, EXISTS(SELECT 1 FROM imported WHERE imported.job=jobs.job) AS inherited
                             FROM jobs WHERE client=? AND job IS NOT NULL AND hidden=0
                             ORDER BY submitted DESC,rowid DESC""", (profile["client"],)).fetchall()
    if profile.get("legacy_only"):
        rows = [r for r in rows if r["inherited"]]
    if requested:
        rows = [r for r in rows if r["job"].lower() in requested]
    slots = _tidarr_slots(mode, [r for r in rows if r["service"] == "tidarr"],
                          profile, state, upstream, category)
    if _sab_enabled(profile):
        slots.extend(_regular_slots(mode, [r for r in rows if r["service"] == "sab"],
                                    profile, upstream, category))
    slots.sort(key=lambda pair: pair[0], reverse=True)
    page = slots[start:start + limit] if limit else slots[start:]
    result = {"noofslots": len(slots), "slots": [item for _, item in page]}
    if mode == "queue":
        result.update(status="Downloading" if slots else "Idle", paused=False, speed="0")
    return {mode: result}


def handle(params, body, content_type, profile, state, upstream, resolve):
    """Handle a pre-authenticated, single-client request after HTTP validation."""
    mode = params.get("mode")
    _check(re.fullmatch(r"[a-zA-Z0-9._-]{1,64}", profile["client"]))
    _check(params.get("output", "json") == "json" and (mode == "addfile" or not body))
    category = profile["category"]
    categories = [category]
    if _sab_enabled(profile) and profile.get("sab_category") and profile["sab_category"] != category:
        categories.append(profile["sab_category"])
    _check(all((not params.get(k) or params[k] in categories) for k in ("category", "cat")),
           "Unexpected download category")
    if mode in {"addurl", "addfile"}:
        _check(profile.get("live") is True, "Read-only comparison", 403)
        if mode == "addfile":
            params = dict(params)
            data = _multipart(body, content_type, params)
            token = _read_token(data)
            if not token:
                return _submit_regular(profile, state, upstream, params, data)
        else:
            token = _from_url(params.get("name", ""), profile)
        if LEGACY.fullmatch(token):
            _check(profile["client"] == "listenarr", "Unknown spoken release", 404)
            release = _legacy_lookup(state, token)
        else:
            release = resolve(token)
        with album_mutex(state, _release(release)[0]):
            return _submit_tidarr(profile, state, upstream, release, params.get("nzbname", ""))
    if mode in {"queue", "history"}:
        action = params.get("name")
        if action == "delete":
            # As on the old adapter, dismiss only our local record. Never
            # forward a deletion to Tidarr, SAB or the shared media mount.
            _check(profile.get("live") is True and profile["client"] == "listenarr",
                   "Only Listenarr may dismiss its own entries", 403)
            with _db(state) as db:
                row = db.execute("SELECT * FROM jobs WHERE job=? AND client=?",
                                 (params.get("value", ""), profile["client"])).fetchone()
                _check(row and (row["service"] == "tidarr" or _sab_enabled(profile)),
                       "Unknown client job", 404)
                db.execute("UPDATE jobs SET hidden=1 WHERE job=?", (row["job"],))
            return {"status": True}
        _check(not action and not set(params).intersection({"del_files", "value"}),
               "Unsupported queue action")
        if params.get("archive") == "1" and mode == "history":
            return {"history": {"slots": [], "noofslots": 0}}
        _check("archive" not in params)
        return _slots(params, profile, state, upstream)
    _check(not params.get("name"), "Unexpected action")
    if mode == "version":
        return {"version": "3.0.0"}
    if mode == "get_cats":
        return {"categories": categories}
    root = str(_safe_path(profile["tidarr_path"]))
    if mode == "get_config":
        entries = [{"name": c, "dir": root} for c in categories]
        if profile["client"] == "readmeabook":
            entries = [{"name": c, "dir": ""} for c in ["*", *categories]]
        return {"config": {"version": "3.0.0", "categories": entries,
                           "misc": {"complete_dir": root, "download_dir": root, "history_retention": "0"}}}
    if mode == "fullstatus":
        return {"status": {"completedir": root}}
    raise Fault(400, "Unsupported SAB operation")
