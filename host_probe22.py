"""Read bounded NVMe evidence for the host bridge. No media or SMART requests."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
from pathlib import Path
import re
import stat
import time
from zoneinfo import ZoneInfo
from host22 import call, read_config

NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,69}(/[a-zA-Z0-9_.-]{1,70})?")


def timestamp(value):
    if isinstance(value, str):
        stamp = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            raise ValueError("Zeitzone fehlt")
        return stamp.timestamp()
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("Zeit nicht belegt")
    return value


def day(stamp, zone):
    loc = dt.datetime.fromtimestamp(stamp, zone)
    return str(loc.date() - dt.timedelta(days=int(loc.hour < 12)))


def document(path):
    path = Path(path)
    st = path.lstat()
    if (st.st_uid != 0 or st.st_mode & 0o022 or not stat.S_ISREG(st.st_mode)
            or not 1 <= st.st_size <= 2**20):
        raise ValueError("Ungeeigneter Statusbeleg")
    return json.loads(path.read_text())


def runner(doc, now, zone):
    """Only real timestamps and explicit legacy decisions qualify for comparison."""
    observed = {}
    completed = {}
    inflight = doc.get("status") == "running"
    if not isinstance(doc.get("phases"), list) or not doc.get("run_id"):
        raise ValueError("Unbekannter Nachtbericht")
    started = timestamp(doc["started"])
    if started > now:
        raise ValueError("Zeit des Nachtberichts liegt in der Zukunft")
    night = day(started, zone)
    for phase in doc["phases"]:
        name = phase["name"]
        if not NAME.fullmatch(name):
            continue
        status = phase["status"]
        if phase.get("may_be_running") or status in ("started", "running", "unknown"):
            inflight = True
        if status == "completed":
            completed.setdefault(night, []).append(name)
        action = "wait" if status.startswith("deferred") else "start" if status in (
            "running", "completed", "started") else None
        at = phase.get("started") if action == "start" else phase.get("finished")
        if action and at and 0 <= now - timestamp(at) <= 60:
            observed[name] = dict(night=night, decision=action, at=timestamp(at))
    return dict(observed=observed, completed=completed, inflight=inflight,
                last_ok=not inflight and doc.get("status") in ("completed", "success")
                and 0 <= now-started <= 48*3600)


def resources(values, now):
    if not 0 <= now - timestamp(values["timestamp"]) <= 45:
        raise ValueError("Ressourcennachweis zu alt")
    busy = values["busy"]
    if (not isinstance(busy, list) or len(busy) > 160 or not all(NAME.fullmatch(v) for v in busy)
            or type(values["heavy_busy"]) is not bool):
        raise ValueError("Ressourcenstatus unklar")
    # Positive proof is mandatory in daytime. Neither an empty list nor an unobserved
    # volume constitutes proof. Values come from the trusted, non-waking monitor.
    drives = values.get("drives", {})
    return dict(busy=busy, heavy_busy=values["heavy_busy"],
                all_drives_running=bool(drives) and isinstance(drives, dict)
                and all(v == "running" for v in drives.values()))


def service(unit):
    result = call(["systemctl", "show", unit, "-p", "LoadState", "-p", "Result",
                   "-p", "ExecMainStatus", "-p", "ActiveState"], timeout=1)
    return dict(row.split("=", 1) for row in result.splitlines() if "=" in row)


def snapshot(cfg, now, read=document, unit=service):
    zone = ZoneInfo(cfg.get("zone", "Europe/Berlin"))
    evidence = read(cfg["resources"])
    state = resources(evidence, now)
    expected = set(cfg.get("media_devices", []))
    if not expected or expected != set(evidence.get("drives", {})):
        state["all_drives_running"] = False
    state["timestamp"] = timestamp(evidence["timestamp"])
    state.update(runner(read(cfg["night_report"]), now, zone))
    current = unit("media-nightly.service")
    if current.get("ActiveState") not in ("inactive", "failed"):
        state["inflight"] = True
    if not (current.get("LoadState") == "loaded" and current.get("Result") == "success"
            and current.get("ExecMainStatus") == "0" and not state["inflight"]):
        state["last_ok"] = False
    # Report legacy activity independently so the comparison can distinguish
    # decisions of the previous scheduler from conflicting third-party work.
    state["legacy_active"] = state["inflight"]
    state["backup_ok"] = ""
    if cfg.get("backup_receipt"):
        try:
            proof = read(cfg["backup_receipt"])
            end = timestamp(proof["finished"])
            backup = unit(cfg["guards"]["backup"])
            if (proof["verified"] is True and proof.get("snapshot_id") and 0 <= now-end <= 12*3600
                    and backup.get("Result") == "success" and backup.get("ExecMainStatus") == "0"
                    and backup.get("ActiveState") == "inactive"):
                state["backup_ok"] = day(end, zone)
        except (ValueError, KeyError, OSError):
            pass
    return state


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, default=Path("/etc/books-audio/host22.json"))
    args = parser.parse_args()
    try:
        print(json.dumps(snapshot(read_config(args.config), time.time()), allow_nan=False))
    except Exception:
        raise SystemExit("Hostnachweis fehlt, ist veraltet oder nicht lesbar")
