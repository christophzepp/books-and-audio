"""Unprivileged Linux ntfy observer with optional read-only night comparison."""

import fcntl
import json
import os
import signal
import socket
import stat
import struct
import sys
import time
from pathlib import Path

UID = os.getuid()
BASE_KEYS = ("docker", "systemd", "disk", "storage", "debian", "nextcloud")
ALLOWED = (*BASE_KEYS, "kopia", "sabnzbd")
TIMED = ("docker", "storage", "kopia", "sabnzbd")
LIMIT = 512


def private(path, kind, mode):
    info = path.lstat()
    if (
        info.st_uid != UID
        or stat.S_IFMT(info.st_mode) != kind
        or stat.S_IMODE(info.st_mode) != mode
        or (kind != stat.S_IFDIR and info.st_nlink != 1)
    ):
        raise PermissionError("Unsicherer Typ, Eigentümer oder Modus: " + path.name)
    return info


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def load(base):
    if UID == 0 or os.getuid() != UID or os.geteuid() != UID:
        raise PermissionError("Ein Benutzerkonto ohne Root-Rechte ist erforderlich")
    private(base, stat.S_IFDIR, 0o700)
    private(base / "socket", stat.S_IFDIR, 0o700)
    for name in ("observer36.py", "ntfy_host35.py", "ntfy_apps35.py", "ntfy_inputs35.py", "host.json"):
        private(base / name, stat.S_IFREG, 0o600)
    settings = json.loads((base / "host.json").read_bytes(), object_pairs_hook=unique)
    night = settings.get("night36", False)
    if type(night) is not bool:
        raise ValueError("Für night36 ist ein Schalter erforderlich")
    if night:
        private(base / "night_host36.py", stat.S_IFREG, 0o600)
    sys.path.append(str(base))
    import ntfy_host35

    raw = settings["ntfy35"]
    enabled = raw["enabled"]
    if (
        type(enabled) is not list
        or not enabled
        or any(key not in ALLOWED for key in enabled)
        or raw.get("discover_compose", False) is not False
    ):
        raise ValueError("Unzulässige Hostfreigabe")
    fields = (
        "enabled",
        "nextcloud_container",
        "images",
        "compare_refs",
        "mounts",
        "services",
        "maintenance_receipts",
    )
    cfg = {key: raw[key] for key in fields if key in raw}
    cfg["confirm_inventory"] = raw.get("confirm_inventory", True)
    cfg["drydock_receipts"] = raw.get("drydock_receipts") is True
    if type(cfg["confirm_inventory"]) is not bool:
        raise ValueError("Für den Bestandsvergleich ist ein Schalter erforderlich")
    if raw.get("kernel_summary") is True:
        cfg["kernel_summary"] = True
    if "kopia" in enabled:
        kopia = raw["kopia"]
        if (kopia.get("protected_summary") is not True
                or not ntfy_host35.NAME.fullmatch(kopia.get("container", "kopia"))
                or any(k in kopia for k in ("receipt_file", "running_file", "retired_file"))):
            raise ValueError("Ungültige Kopia-Freigabe")
        # Host-specific source names belong in host.json, never in the release.
        allowed = ("container", "protected_summary", "sources", "discover_extra", "summary_sources")
        cfg["kopia"] = {key: kopia[key] for key in allowed if key in kopia}
    if "sabnzbd" in enabled:
        sab = raw["sabnzbd"]
        if (sab.get("container_history") is not True or sab.get("container", "sabnzbd") != "sabnzbd"
                or sab.get("port", 8080) != 8080):
            raise ValueError("Ungültige lokale SABnzbd-Freigabe")
        details = sab.get("include_details", False)
        if type(details) is not bool:
            raise ValueError("Für SABnzbd-Details ist ein Schalter erforderlich")
        cfg["sabnzbd"] = dict(container="sabnzbd", container_history=True, include_details=details)
    ntfy_host35.validate_services(cfg.get("services", {}))
    if "nextcloud" in enabled and not ntfy_host35.NAME.fullmatch(
        cfg.get("nextcloud_container", "nextcloud")
    ):
        raise ValueError("Ungültiger Container")
    if "dockge62" in raw:
        private(base / "dockge62.py", stat.S_IFREG, 0o600)
        if not isinstance(raw["dockge62"], str) or not ntfy_host35.NAME.fullmatch(raw["dockge62"]):
            raise ValueError("Dockge-Container prüfen")
        cfg["dockge62"] = raw["dockge62"]
    if type(raw.get("media62", False)) is not bool:
        raise ValueError("Für media62 ist ein Schalter erforderlich")
    loaded = ntfy_host35.Observer({"ntfy35": cfg})
    if raw.get("media62", False):
        private(base / "brainz62.py", stat.S_IFREG, 0o600)
        import brainz62
        loaded.media62 = brainz62.Collector()

    loaded.night36 = None
    if night:
        import night_host36

        loaded.night36 = night_host36.snapshot
    return loaded


def peer_uid(conn):
    cred = conn.getsockopt(
        socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("iII")
    )
    return struct.unpack("iII", cred)[1]


def dispatch(observer, data):
    req = json.loads(data.decode("utf-8"), object_pairs_hook=unique)
    if req == {"op": "media62"}:
        return observer.media62.request() if hasattr(observer, "media62") else {}
    # No execution API or scheduler status is available on this socket.
    if req == {"op": "status"}:
        return {"night36": True} if observer.night36 is not None else {}
    if req == {"op": "night36"}:
        return observer.night36() if observer.night36 is not None else {}
    if (
        type(req) is not dict
        or req.get("op") != "ntfy35"
        or req.get("key") not in ALLOWED
    ):
        return {}
    key = req["key"]
    fields = {"op", "key", "since"} if key in TIMED else {"op", "key"}
    since = req.get("since", 0)
    if (
        set(req) - fields
        or type(since) is not int
        or not 0 <= since <= int(time.time()) + 60
    ):
        return {}
    return observer.request(req)


def handle(conn, observer):
    try:
        if peer_uid(conn) != UID:
            return
        deadline = time.monotonic() + 1
        data = bytearray()
        while b"\n" not in data:
            conn.settimeout(max(0, deadline - time.monotonic()))
            part = conn.recv(LIMIT - len(data))
            if not part:
                return
            data.extend(part)
        if data.count(b"\n") != 1 or not data.endswith(b"\n"):
            return
        reply = json.dumps(dispatch(observer, data), allow_nan=False).encode() + b"\n"
        conn.settimeout(1)
        conn.sendall(reply if len(reply) <= 260000 else b"{}\n")
    except (OSError, ValueError, TypeError, RuntimeError, struct.error):
        # A bad frame or disconnected peer must never expose errors or interrupt the service.
        return


def serve(directory, observer):
    path = directory / "agent.sock"
    private(directory, stat.S_IFDIR, 0o700)
    lock = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            private(path, stat.S_IFSOCK, 0o600)
        except FileNotFoundError:
            pass
        else:
            with socket.socket(socket.AF_UNIX) as probe:
                probe.settimeout(0.2)
                try:
                    probe.connect(str(path))
                except ConnectionRefusedError:
                    path.unlink()  # stale listener after an unclean shutdown
                else:
                    raise FileExistsError("Socket bereits belegt")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            listener.bind(str(path))
            path.chmod(0o600)
            bound = private(path, stat.S_IFSOCK, 0o600)
            try:
                listener.listen(8)
                while True:
                    conn, _ = listener.accept()
                    with conn:
                        handle(conn, observer)
            finally:
                if os.path.samestat(bound, path.lstat()):
                    path.unlink()
    finally:
        os.close(lock)


def main():
    os.umask(0o177)
    base = Path(__file__).absolute().parent
    observer = load(base)
    if sys.argv[1:] == ["--check"]:
        print("Konfiguration OK")
        return
    if sys.argv[1:] or not hasattr(socket, "SO_PEERCRED"):
        raise ValueError("Linux mit SO_PEERCRED erforderlich")
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    serve(base / "socket", observer)


if __name__ == "__main__":
    try:
        main()
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        ImportError,
        AttributeError,
    ) as exc:
        sys.exit(
            "Beobachter konnte nicht ausgeführt werden (" + type(exc).__name__ + ")"
        )
