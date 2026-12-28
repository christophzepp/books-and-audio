"""Fixed paths, no network, no shell and no access to the Docker socket."""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import time

OUT = Path("/var/lib/books-meta35/summary.json")
RETIRED = Path("/etc/notify-watch/kopia-retired-sources.json")
BACKUP = Path("/var/lib/stacks-backup")


def safe(ok):
    if not ok:
        raise ValueError


def read(path, fallback):
    parent = path.parent.lstat()
    safe(stat.S_ISDIR(parent.st_mode) and parent.st_uid == 0 and not parent.st_mode & 0o022)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return fallback
    with os.fdopen(fd, 'rb') as f:
        info = os.fstat(fd)
        safe(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == 0
             and not info.st_mode & 0o022 and 0 < info.st_size <= 4194304)
        buf = f.read(info.st_size + 1)
        safe(len(buf) == info.st_size and info.st_ctime_ns == os.fstat(fd).st_ctime_ns)
    return json.loads(buf)


def identity(value):
    safe(type(value) is str and 0 < len(value) < 4097)
    return hashlib.sha256(value.encode()).hexdigest()


def make(retired, receipts, active, now):
    safe(type(retired) is list and type(receipts) is dict and type(active) is dict)
    safe(len(retired) <= 1024 and len(receipts) <= 25000)
    out = dict(v=1, time=now, retired=sorted({identity(x) for x in retired}), receipts={}, running={})
    for key, values in receipts.items():
        safe(type(values) is dict)
        stamp = values.get("enqueued_at", 0)
        safe(type(stamp) in (int,float) and math.isfinite(stamp) and 0 <= stamp <= now + 60)
        if -60 <= now - stamp < 604800:
            out["receipts"][identity(key)] = int(stamp)
    if active:
        pid = active.get('owner_pid')
        invocation = active.get('invocation_id')
        started = active.get('started')
        if (type(pid) is int and 0 < pid < 2**31 and type(invocation) is str and
                re.fullmatch('[a-f0-9]{32}', invocation) and type(started) is str and
                re.fullmatch('[0-9TZ.:+-]{15,48}', started)):
            out["running"] = dict(owner_pid=pid, invocation_id=invocation, started=started)
        else:
            out["unverified"] = True
    return out


def main():
    directory = OUT.parent.lstat()
    safe(os.getuid() == os.geteuid() == directory.st_uid == 0 and len(sys.argv) == 1
         and stat.S_ISDIR(directory.st_mode) and stat.S_IMODE(directory.st_mode) == 0o750)
    try:
        summary = make(read(RETIRED, []), read(BACKUP / 'snapshot-notification-receipts.json', {}),
                       read(BACKUP / 'running.json', {}), int(time.time()))
        data = json.dumps(summary, separators=(",", ":"), allow_nan=False).encode() + b"\n"
        safe(len(data) <= 2**20)
        with tempfile.NamedTemporaryFile(dir=OUT.parent, delete=False) as tmp:
            try:
                tmp.write(data)
                tmp.flush()
                os.fchmod(tmp.fileno(), 0o640)
                os.replace(tmp.name, OUT)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
    except Exception:
        OUT.unlink(missing_ok=True)
        raise


if __name__ == '__main__':
    try:
        main()
    except Exception:
        sys.exit("Kein verifizierter Kopia-Metadatenbericht verfügbar.")
