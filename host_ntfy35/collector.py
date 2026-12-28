"""Publish only counts over whole seconds from a bounded system journal query."""

import json
import os
from pathlib import Path
import pwd
import re
import stat
import subprocess
import sys
import tempfile
import time


DIRECTORY = Path("/var/lib/books-kernel35")
LIMIT = 4097
MAX_LINE = 512 * 1024

# Copy the two beta.35 patterns here. Never import code from the observer's home.
CRITICAL = re.compile(
    r"I/?O error|Buffer I/O|blk_update_request.*error|EXT4-fs.*(?:error|abort|read.only)|"
    r"JBD2.*(?:error|abort|fail)|(?:abort(?:ing|ed)?|error|fail).*journal|journal.*(?:abort|error)|"
    r"hostbyte=DID_(?:ERROR|TIME_OUT|NO_CONNECT|BAD_TARGET)|rejecting I/O|device offline|"
    r"critical (?:medium|target) error", re.I
)
USB = re.compile(
    r"uas_eh_|USB disconnect|reset SuperSpeed|reset high-speed USB|xhci_hcd.*(?:error|timeout)|"
    r"device descriptor read.*error", re.I
)


def summarize(stream, end, boot_id):
    """Rebuild the window on every run. Only the consumer advances a cursor."""
    previous = -1
    start = None
    current_boot = False
    rows = []
    for index in range(LIMIT + 1):
        line = stream.readline(MAX_LINE + 1)
        if not line:
            break
        if index == LIMIT or len(line) > MAX_LINE or not line.endswith(b"\n"):
            raise ValueError
        entry = json.loads(line)
        stamp = entry["__REALTIME_TIMESTAMP"]
        if not re.fullmatch(r"[0-9]{1,20}", stamp):
            raise ValueError
        micros = int(stamp)
        if not previous <= micros <= end * 1_000_000:
            raise ValueError
        previous = micros
        second = micros // 1_000_000
        if start is None:
            # The first second may be partial after rotation or the --lines cut.
            start = max(end - 86400, second + 1)
        if entry["_BOOT_ID"] == boot_id:
            current_boot = True
        if not start <= second < end:
            continue
        message = entry["MESSAGE"]
        if isinstance(message, list) and all(type(b) is int for b in message):
            message = bytes(message).decode("utf-8", "replace")
        if not isinstance(message, str):
            raise ValueError
        message = message[:4096]
        if CRITICAL.search(message):
            column = 1
        elif USB.search(message):
            column = 2
        else:
            continue
        if not rows or rows[-1][0] != second:
            rows.append([second, 0, 0])
        rows[-1][column] += 1
    # journalctl may report success even with no permission or no kernel data.
    if not current_boot or start is None or start >= end:
        raise ValueError
    return {"v": 1, "start": start, "end": end, "rows": rows}


def collect(end, boot_id):
    args = [
        "/usr/bin/journalctl", "--system", "--no-pager", "--output=json", "--all",
        "--output-fields=MESSAGE,_BOOT_ID", f"--lines={LIMIT}", f"--until=@{end}",
        "_TRANSPORT=kernel",
    ]
    # The system unit enforces a wall-clock deadline on the whole process group.
    # Merge diagnostics so a warning invalidates the query, even on exit code 0.
    with subprocess.Popen(
        args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        cwd="/", env={"LC_ALL": "C", "PATH": "/usr/bin:/bin", "SYSTEMD_COLORS": "0"},
    ) as proc:
        try:
            result = summarize(proc.stdout, end, boot_id)
            if proc.wait(timeout=2) != 0:
                raise ValueError
            return result
        finally:
            if proc.poll() is None:
                proc.kill()


def publish(path, summary):
    data = json.dumps(summary, separators=(",", ":"), allow_nan=False).encode() + b"\n"
    if len(data) > 128 * 1024:
        raise ValueError
    # The directory default ACL grants UID 1000 only read access after fchmod.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as target:
        try:
            target.write(data)
            target.flush()
            os.fchmod(target.fileno(), 0o640)
            os.replace(target.name, path)
        finally:
            Path(target.name).unlink(missing_ok=True)


def main():
    uid = os.geteuid()
    directory = DIRECTORY.lstat()
    if (
        len(sys.argv) != 1 or uid in (0, 1000) or uid != os.getuid()
        or uid != pwd.getpwnam("books-kernel35").pw_uid
        or directory.st_uid != uid or not stat.S_ISDIR(directory.st_mode)
        or stat.S_IMODE(directory.st_mode) != 0o750
    ):
        raise PermissionError
    path = DIRECTORY / "summary.json"
    try:
        boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip().replace("-", "")
        if not re.fullmatch("[a-f0-9]{32}", boot):
            raise ValueError
        publish(path, collect(int(time.time()) - 5, boot))
    except Exception:
        path.unlink(missing_ok=True)
        raise


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.exit("Kerneljournal nicht auswertbar. Kein aktueller Bericht.")
