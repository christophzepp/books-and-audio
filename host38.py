"""One fixed read-only execution test for the host bridge. No Docker or third-party modules."""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import socket
import socketserver
import stat
import subprocess
import sys
import time

# '@' cannot occur in a scheduled task ID. A test can never claim a real job.
TASK = "@timer38"
TIMER = "media-nightly.timer"
TEMPLATE = {"kind": "systemd", "action": "show", "target": TIMER, "params": {}, "resources": []}
FINGERPRINT = hashlib.sha256(json.dumps(TEMPLATE, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
HEX = re.compile(r"[0-9a-f]{32}")


def capability(value):
    return (type(value) is dict and value.get("mode") in ("host", "check")
            and value.get("fingerprint") == FINGERPRINT and type(value.get("session")) is str
            and HEX.fullmatch(value["session"]) is not None)


def request(cap, nonce=None):
    if not capability(cap):
        raise ValueError("Keine freigegebene Prüfvorlage")
    if nonce is None:
        nonce = secrets.token_hex(16)
    if type(nonce) is not str or not HEX.fullmatch(nonce):
        raise ValueError("Ungültige Prüfkennung")
    job = hashlib.sha256((TASK + cap["session"] + nonce).encode("ascii")).hexdigest()
    return dict(op="execute", id=job, task=TASK, plan=cap["session"], nonce=nonce, fingerprint=FINGERPRINT)


def result_query(job):
    return dict(op="result", id=job["id"], task=TASK, plan=job["plan"])


def timer_active():
    """Never use the requested name, an executable from PATH or a mutable environment."""
    result = subprocess.run(
        ["/usr/bin/systemctl", "--no-pager", "show", TIMER, "--property=Id,LoadState,ActiveState"],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        env={"LC_ALL": "C", "PATH": "/usr/sbin:/usr/bin:/sbin:/bin"},
        text=True, timeout=1.5, check=True, shell=False)
    lines = result.stdout.splitlines()
    info = dict(line.split("=", 1) for line in lines)
    if (len(lines) != 3 or info.get("Id") != TIMER or info.get("LoadState") != "loaded"
            or info.get("ActiveState") not in ("active", "inactive")):
        raise ValueError("Ungeklärter Timerstatus")
    return info["ActiveState"] == "active"


def dispatch(con, cap, req):
    """Use a separate, bounded receipt journal. Never touch schedule or comparison evidence."""
    if req.get("plan") != cap["session"]:
        return {}
    job = req["id"]
    if req["op"] == "execute":
        if req.get("nonce") is None or req != request(cap, req["nonce"]):
            return {}
    elif req != result_query(req):
        return {}
    row = con.execute("SELECT stamp,active FROM probes38 WHERE id=? AND session=?", (job, cap["session"])).fetchone()
    if row is None:
        if req["op"] == "result":
            return {"state": "unknown"}
        try:
            active = timer_active()
        except (OSError, ValueError, subprocess.SubprocessError):
            return {"state": "failed"}
        row = (int(time.time()), int(active))
        con.execute("INSERT INTO probes38 VALUES(?,?,?,?)", (job, cap["session"], *row))
        con.execute("DELETE FROM probes38 WHERE rowid NOT IN (SELECT rowid FROM probes38 ORDER BY rowid DESC LIMIT 64)")
    return dict(state="done", task=TASK, id=job, plan=cap["session"], fingerprint=FINGERPRINT,
                mode=cap["mode"], at=row[0], timer_active=bool(row[1]))


def verify(cap, job, answer, now):
    if (type(answer) is not dict or type(answer.get("at")) is not int
            or type(answer.get("timer_active")) is not bool or not 0 <= now-answer["at"] <= 15
            or answer != dict(state="done", task=TASK, id=job["id"], plan=cap["session"],
                              fingerprint=FINGERPRINT, mode=cap["mode"], at=answer["at"],
                              timer_active=answer["timer_active"])):
        raise ValueError("Der Host hat keinen passenden aktuellen Prüfbeleg geliefert.")
    return dict(id=job["id"], at=answer["at"], timer_active=answer["timer_active"],
                mode=cap["mode"], verified=True)


def private(path, kind, mode):
    info = path.lstat()
    if (path.resolve(strict=True) != path or info.st_uid != os.getuid()
            or stat.S_IFMT(info.st_mode) != kind or stat.S_IMODE(info.st_mode) != mode):
        raise PermissionError("Privater Benutzerpfad erforderlich")
    return info


@contextlib.contextmanager
def serve(bridge, handler, path):
    private(path.parent, stat.S_IFDIR, 0o700)
    try:
        private(path, stat.S_IFSOCK, 0o600)
    except FileNotFoundError:
        pass
    else:
        with socket.socket(socket.AF_UNIX) as test:
            test.settimeout(0.3)
            try:
                test.connect(str(path))
            except ConnectionRefusedError:
                path.unlink()
            else:
                raise FileExistsError("Socket belegt")
    with socketserver.UnixStreamServer(str(path), handler) as server:
        server.bridge = bridge
        path.chmod(0o600)
        bound = private(path, stat.S_IFSOCK, 0o600)
        try:
            yield server
        finally:
            if path.exists() and os.path.samestat(bound, path.lstat()):
                path.unlink()


def main():
    """Separate unprivileged listener. It cannot load any host grants or run a media adapter."""
    parser = argparse.ArgumentParser(description="Books & Audio · Ausführungsprüfung ohne Wartungsrechte")
    parser.add_argument("--socket", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    args = parser.parse_args()
    if (not sys.flags.isolated or os.getuid() != os.geteuid() or os.getuid() == 0
            or not args.state.is_absolute() or args.socket.name != "execute38.sock"):
        raise PermissionError("Als normaler Benutzer mit python3 -ISB und privatem Socket ausführen")
    os.umask(0o077)
    here = Path(__file__).absolute().parent
    private(here, stat.S_IFDIR, 0o700)
    for name in ("host38.py", "host22.py"):
        private(here / name, stat.S_IFREG, 0o600)
    sys.path.append(str(here))
    import host22
    args.state.mkdir(mode=0o700, exist_ok=True)
    private(args.state, stat.S_IFDIR, 0o700)
    with (args.state / "probe38.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        bridge = host22.Bridge({}, args.state / "probe38.sqlite", check_only=True)
        with serve(bridge, host22.Request, args.socket) as server:
            server.serve_forever()


if __name__ == "__main__":
    main()
