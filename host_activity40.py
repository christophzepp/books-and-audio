"""Loopback-only download evidence. No redirects, names, credentials or URLs in results."""
from __future__ import annotations

import http.client
import json
import os
from pathlib import Path
import re
import stat
from urllib.parse import urlencode

MAX_BYTES = 16 * 1024 * 1024
SOURCES = ("sabnzbd", "tidarr")


def require(ok):
    if not ok:
        raise ValueError("Unbestätigte Downloadaktivität")


def credential(path):
    """Use a private systemd credential or root-owned file, never application arguments."""
    path = Path(path)
    require(path.is_absolute() and path.resolve(strict=True) == path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_uid == 0
                and not info.st_mode & 0o077 and info.st_nlink == 1 and 0 < info.st_size <= 1024)
        value = stream.read(1025).strip()
        require(os.fstat(fd).st_ctime_ns == info.st_ctime_ns and re.fullmatch(rb"[!-~]{12,1024}", value))
    return value.decode("ascii")


def _unique(items):
    result = dict(items)
    require(len(items) == len(result))
    return result


def query(source, port, token, connection=http.client.HTTPConnection):
    require(source in SOURCES and type(port) is int and 0 < port <= 65535)
    headers = {"Accept":"application/json", "Connection":"close"}
    client = connection("127.0.0.1", port, timeout=3)
    try:
        if source == "sabnzbd":
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            body = urlencode(dict(mode="queue", output="json", start=0, limit=1, apikey=token))
            client.request("POST", "/api", body=body, headers=headers)
        else:
            headers["X-Api-Key"] = token
            # The SAB emulation omits downloads from other clients. Read native queue.
            client.request("GET", "/api/queue/list?offset=0&limit=20000", headers=headers)
        with client.getresponse() as response:
            require(response.status == 200)
            wire = response.read(MAX_BYTES + 1)
            require(len(wire) <= MAX_BYTES and response.length in (None, 0))
            return json.loads(wire, object_pairs_hook=_unique)
    finally:
        client.close()


def classify(source, doc):
    """Only explicit terminal evidence permits idle. Invalid or partial samples never do."""
    require(type(doc) is dict and not doc.get("error"))
    queue = doc["queue"]
    if source == "sabnzbd":
        require(type(queue) is dict and type(queue["slots"]) is list)
        count = queue["noofslots"]
        require(type(count) is int and count >= 0 and type(queue["paused"]) is bool)
        if count or queue["slots"] or queue["paused"]:
            return "busy"
        require(queue.get("status", "").lower() == "idle")
        return "idle"
    require(source == "tidarr" and type(queue) is list and type(doc["offset"]) is int
            and doc["offset"] == 0 and type(doc["total"]) is int and doc["total"] == len(queue) <= 20000)
    require(all(type(row) is dict and type(row.get("id")) in (str,int) and str(row["id"]).strip()
                and type(row.get("status")) is str and row["status"] for row in queue))
    return "busy" if any(row["status"] not in ("finished", "error") for row in queue) else "idle"


def download_state(config, read=credential, fetch=query):
    """Read both sources independently. A missing source blocks NeutArr but no unrelated task."""
    states = {}
    for source in SOURCES:
        try:
            settings = config[source]
            data = fetch(source, settings["port"], read(settings["key_file"]))
            states[source] = classify(source, data)
        except Exception:
            states[source] = "unknown"
    return states


def valid(states):
    return (type(states) is dict and set(states) == set(SOURCES)
            and all(value in ("idle", "busy", "unknown") for value in states.values()))


def idle(states):
    return valid(states) and all(value == "idle" for value in states.values())


def sectors(expected, mountinfo=Path("/proc/self/mountinfo"), sysfs=Path("/sys/dev/block"),
            udev=Path("/run/udev/data")):
    """Resolve reviewed UUIDs via udev metadata only. Never open devices or media."""
    require(type(expected) is dict and 1 <= len(expected) <= 64
            and all(type(k) is str and k.startswith("/mnt/") and re.fullmatch(r"[a-z0-9-]{8,64}",v)
                    for k,v in expected.items()) and len(set(expected.values()))==len(expected))
    seen=set()
    result={}
    for line in mountinfo.read_text().splitlines():
        details,kind=line.split(" - ",1)
        fields=details.split()
        name=fields[4]
        if name not in expected:
            continue
        dev=fields[2]
        require(re.fullmatch(r"[0-9]+:[0-9]+",dev) and kind.split()[0]=="ext4"
                and fields[3]=="/" and "rw" in fields[5].split(","))
        info=(udev/("b"+dev)).read_text().splitlines()
        require([v[13:] for v in info if v.startswith("E:ID_FS_UUID=")]==[expected[name]])
        disk=(sysfs/dev).resolve(strict=True)
        if (disk/"partition").exists():
            disk=disk.parent
        require(disk not in seen and name not in result and (disk/"queue/rotational").read_text().strip()=="1")
        seen.add(disk)
        values=(disk/"stat").read_text().split()
        result[name]=(str(disk),dev,int(values[2]),int(values[6]))
    require(set(result)==set(expected))
    return result


def activity(expected,before,after):
    require(bool(expected) and set(before)==set(after)==set(expected))
    result={}
    for name in expected:
        first,last=before[name],after[name]
        require(first[:2]==last[:2] and last[2]>=first[2] and last[3]>=first[3])
        result[name]="running" if last[2]>first[2] or last[3]>first[3] else "unknown"
    return result
