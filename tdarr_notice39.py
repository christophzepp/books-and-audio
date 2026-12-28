"""Short-lived, root-issued receipts for intentional Tdarr publication stops.

The publisher and both Docker monitors use the same local, fixed directory.
There is one slot per ARR manager. No media paths, client data or credentials.
An absent, invalid or stale receipt always leaves the normal monitor in charge.
"""
import calendar
from contextlib import contextmanager
import datetime
import json
import os
import re
import stat
import time
import uuid


APPS = frozenset(("sonarr", "radarr", "whisparr", "whisparr-v3"))
_RUN = "/run"
_DIR = "books-audio-tdarr39"
_ROOT = 0
_SECOND = 10**9
_LIMIT = 300 * _SECOND
_GRACE = 90 * _SECOND
_FIELDS = {"schema", "app", "id", "started", "request", "pid", "ticks", "begin", "until",
           "finished", "resumed"}


def _check(ok):
    if not ok:
        raise ValueError("Invalid Tdarr stop receipt")


def _timestamp(value):
    """Parse Docker's UTC RFC3339Nano timestamps without losing event order."""
    m = re.fullmatch(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,9}))?(?:Z|\+00:00)", value)
    _check(m)
    stamp = datetime.datetime.strptime(m[1], "%Y-%m-%dT%H:%M:%S")
    return calendar.timegm(stamp.timetuple()) * _SECOND + int((m[2] or "").ljust(9, "0"))


def _ticks(pid):
    path = "/proc/%d/stat" % pid
    with open(path, "rb") as stream:
        _check(os.fstat(stream.fileno()).st_uid == _ROOT)
        fields = stream.read(4096).rsplit(b") ", 1)[1].split()
    _check(fields[0] not in (b"Z", b"X", b"x"))
    return int(fields[19])


@contextmanager
def _directory(write=False):
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parent = os.open(_RUN, flags)
    try:
        info = os.fstat(parent)
        _check(info.st_uid == _ROOT and not info.st_mode & 0o022)
        created = False
        if write:
            _check(os.geteuid() == _ROOT)
            try:
                os.mkdir(_DIR, 0o755, dir_fd=parent)
                created = True
            except FileExistsError:
                pass
        fd = os.open(_DIR, flags, dir_fd=parent)
    finally:
        os.close(parent)
    try:
        info = os.fstat(fd)
        _check(info.st_uid == _ROOT)
        if created:
            os.fchmod(fd, 0o755)
        else:
            _check(stat.S_IMODE(info.st_mode) == 0o755)
        if write:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield fd
    finally:
        os.close(fd)


def _validate(doc, app):
    _check(set(doc) == _FIELDS and type(doc["schema"]) is int and doc["schema"] == 1)
    _check(doc["app"] == app and app in APPS and re.fullmatch("[0-9a-f]{64}", doc["id"]))
    _check(str(uuid.UUID(doc["request"])) == doc["request"])
    _check(all(type(doc[k]) is int for k in ("begin", "until", "pid", "ticks", "finished")))
    _check(doc["pid"] > 1 and doc["ticks"] > 0)
    _check(0 < _timestamp(doc["started"]) < doc["begin"] < doc["until"] <= doc["begin"] + _LIMIT)
    if doc["finished"]:
        _check(doc["begin"] <= _timestamp(doc["resumed"]) <= doc["finished"] < doc["until"])
        _check(doc["until"] <= doc["finished"] + _GRACE)
    else:
        _check(doc["resumed"] == "")


def _read(fd, app):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(app + ".json", flags, dir_fd=fd), "rb") as stream:
        info = os.fstat(stream.fileno())
        _check(stat.S_ISREG(info.st_mode) and info.st_uid == _ROOT and info.st_nlink == 1
               and stat.S_IMODE(info.st_mode) == 0o644 and 0 < info.st_size <= 2048)
        raw = stream.read(2049)
        _check(len(raw) == info.st_size)
    doc = json.loads(raw)
    _validate(doc, app)
    return doc


def _write(fd, app, doc):
    _validate(doc, app)
    tmp = "." + uuid.uuid4().hex
    handle = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=fd)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(json.dumps(doc, separators=(",", ":")).encode())
            stream.flush()
            os.fchmod(stream.fileno(), 0o644)
        os.replace(tmp, app + ".json", src_dir_fd=fd, dst_dir_fd=fd)
    except BaseException:
        os.unlink(tmp, dir_fd=fd)
        raise


def begin(app, container_id, started, request_id, deadline):
    """Call only for a running manager just before stopping the inspected ID."""
    try:
        _check(app in APPS and type(deadline) in (float, int))
        now = time.time_ns()
        pid = os.getpid()
        doc = dict(schema=1, app=app, id=container_id, started=started, request=request_id,
                   pid=pid, ticks=_ticks(pid), begin=now, until=min(int(deadline * _SECOND), now + _LIMIT),
                   finished=0, resumed="")
        with _directory(write=True) as fd:
            _write(fd, app, doc)
        return True
    except Exception:
        return False


def finish(app, request_id, success, resumed_started=None):
    """Revoke on failure. Allow only the newly inspected run a brief startup grace."""
    try:
        _check(app in APPS)
        with _directory(write=True) as fd:
            doc = _read(fd, app)
            _check(doc["request"] == request_id and not doc["finished"]
                   and doc["pid"] == os.getpid() and doc["ticks"] == _ticks(os.getpid()))
            if success is True:
                now = time.time_ns()
                doc.update(finished=now, resumed=resumed_started, until=min(doc["until"], now + _GRACE))
                try:
                    _write(fd, app, doc)
                except Exception:
                    # Invalid evidence of resumption must revoke the earlier stop.
                    os.unlink(app + ".json", dir_fd=fd)
                    raise
            else:
                os.unlink(app + ".json", dir_fd=fd)
        return True
    except Exception:
        return False


def planned(app, row):
    """Return the absolute expiry in seconds, or None for normal monitoring.

    Only a clean stop of the exact old run or startup of its replacement run
    on the same container is expected. Healthy, unhealthy, OOM, restarting,
    missing, and all nonzero exits continue through the usual alert logic.
    """
    try:
        if app not in APPS or row["oom"] is not False:
            return None
        stopped = row["status"] == "exited" and type(row["exit"]) is int and row["exit"] == 0
        starting = row["status"] == "running" and row["health"] == "starting"
        if not (stopped or starting):
            return None
        with _directory() as fd:
            doc = _read(fd, app)
        now = time.time_ns()
        _check(doc["id"] == row["id"] and doc["begin"] <= now < doc["until"])
        if not doc["finished"]:
            _check(_ticks(doc["pid"]) == doc["ticks"])
        if stopped:
            _check(not doc["finished"] and doc["started"] == row["started"])
            _check(doc["begin"] <= _timestamp(row["finished"]) <= now)
        else:
            _check(doc["begin"] <= _timestamp(row["started"]) <= now)
            _check(not doc["finished"] or doc["resumed"] == row["started"])
        return doc["until"] // _SECOND
    except Exception:
        return None
