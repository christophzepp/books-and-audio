"""Host-only sampler. Read service APIs and kernel counters, never media paths."""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
from pathlib import Path
import re
import tempfile
import time
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, ProxyHandler, Request

from host22 import read_config, call


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def service_probe(entry):
    url = entry["url"]
    target = urlsplit(url)
    if (target.scheme not in ("http", "https") or not target.hostname or target.username
            or target.password or target.fragment or target.query):
        raise ValueError("Host-URL ungültig")
    headers = {"Accept":"application/json"}
    if entry.get("token_file"):
        token = Path(entry["token_file"])
        if token.is_symlink() or token.stat().st_uid or token.stat().st_mode & 0o077:
            raise ValueError("Unzulässige Schlüsseldatei")
        headers[entry.get("header", "Authorization")] = entry.get("prefix", "Bearer ") + token.read_text().strip()
    req = Request(url, headers=headers)
    with build_opener(ProxyHandler({}), NoRedirect()).open(req, timeout=3) as stream:
        buf = stream.read(2097153)
        if len(buf) > 2097152:
            raise ValueError("Status zu groß")
        data = json.loads(buf)
    for field in entry.get("path", []):
        data = data[field]
    if entry["kind"] == "jellyfin":
        if not isinstance(data, list) or not all(isinstance(row, dict) and "Id" in row for row in data):
            raise ValueError("Sitzungsdaten ungültig")
        return any(row.get("NowPlayingItem") for row in data)
    if entry["kind"] in ("audiobookshelf", "queue"):
        if not isinstance(data, list):
            raise ValueError("Liste fehlt")
        return bool(data)
    if entry["kind"] == "boolean" and type(data) is bool:
        return data
    raise ValueError("Unbekannter Messwert")


def devices(names, directory=Path("/sys/class/block")):
    counters = {}
    for dev in names:
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", dev):
            raise ValueError("Ungültiges Gerät")
        # Linux field 3 and 7 count completed sectors since boot.
        stats = (directory / dev / "stat").read_text().split()
        counters[dev] = int(stats[2]) + int(stats[6])
    return counters


def collect(cfg, before, read=service_probe, sleeper=time.sleep, load=os.getloadavg):
    checks = cfg["checks"]
    required = {"jellyfin", "audiobookshelf"}
    if "downloads40" not in cfg:
        required.add("downloads")
    if not required.issubset(checks) or len(checks)>40:
        raise ValueError("Wiedergabe- oder Downloadprüfung fehlt")
    busy = set()
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        tasks = {pool.submit(read, entry): name for name, entry in checks.items()}
        sleeper(1)
        after = devices(list(before))
        for future, name in tasks.items():
            entry = checks[name]
            try:
                used = future.result()
            except Exception:
                # A session query failure may block the consumer, never count it as idle.
                used = True
            if used:
                busy.add(name)
                busy.update(entry["resources"])
    if load()[0] >= float(cfg.get("max_load", os.cpu_count() or 1)):
        busy.add("cpu")
    drives = {name:"running" if after[name] > sectors else "unknown" for name,sectors in before.items()}
    for entry in cfg.get("host_checks", []):
        if not Path(entry["argv"][0]).is_absolute():
            raise ValueError("Lokale Prüfung ungültig")
        if call(entry["argv"],timeout=3) != "idle":
            busy.update(entry["resources"])
    extra = {}
    if "downloads40" in cfg:
        import host_activity40
        states = host_activity40.download_state(cfg["downloads40"])
        extra["downloads40"] = states
        if not host_activity40.idle(states):
            busy.add("downloads")
    return dict(timestamp=time.time(), drives=drives, busy=sorted(busy), **extra,
                heavy_busy=bool(busy.intersection({"heavy","disks"})))


def store(dest, data):
    with tempfile.NamedTemporaryFile(dir=dest.parent, mode="w", delete=False) as file:
        json.dump(data, file, allow_nan=False)
        file.flush()
        os.fsync(file.fileno())
    os.replace(file.name, dest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, default=Path("/etc/books-audio/host22.json"))
    args = parser.parse_args()
    try:
        cfg = read_config(args.config)
        sample = collect(cfg, devices(cfg.get("media_devices", [])))
        store(Path(cfg["resources"]), sample)
    except Exception:
        raise SystemExit("Keine gültige Ressourcenmessung")
