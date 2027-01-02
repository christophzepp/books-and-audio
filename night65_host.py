"""Learning and additional vetoes for the pinned serial media pass. No dispatch."""
import contextlib
import datetime as dt
import json
import math
import os
from pathlib import Path
import re
import stat
import time
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("Europe/Berlin")
CONTROL = Path("/opt/stacks/book-progress-sync/state/control")
ORDER = (
    "ta_metadata", "ta_thumbnails", "tdarr_video", "sonarr_files", "sportarr_files",
    "radarr_files", "whisparr_files", "whisparr-v3_files", "lidarr_files",
    "jellyfin_library", "bazarr_health", "bazarr_movies", "bazarr_series",
    "bazarr_missing_movies", "bazarr_missing_series", "bazarr_upgrades",
    "jellyfin_intros", "jellyfin_chapters", "jellyfin_trickplay", "jellyfin_segments",
    "readarr_files", "bookorbit_audiobooks", "bookorbit_books", "bookshelf_files", "chaptarr_files",
)
JELLY = dict(zip(("jellyfin_library", *ORDER[16:20]), (
    "RefreshLibrary", "IntroSkipperDetectSegmentsTask", "RefreshChapterImages",
    "RefreshTrickplayImages", "TaskExtractMediaSegments")))


def check(value):
    if not value:
        raise ValueError("Ungültige Nachtplanung oder unklarer Beleg.")


def edges(value):
    check(type(value) is list and len(value) <= 64)
    result = []
    for row in value:
        check(type(row) is list and len(row) == 2 and all(type(k) is str and k in ORDER for k in row))
        before, after = row
        check(ORDER.index(before) < ORDER.index(after) and row not in result)
        # Its independent native idle check is mandatory even after midnight.
        check(after != "tdarr_video")
        result.append([before, after])
    return sorted(result)


def unique(items):
    result = dict(items)
    check(len(items) == len(result))
    return result


def read_edges(directory, uid):
    try:
        fd = os.open("night65.json", os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory)
    except FileNotFoundError:
        return []
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(fd)
        check(stat.S_ISREG(info.st_mode) and info.st_uid == uid and info.st_nlink == 1
              and stat.S_IMODE(info.st_mode) == 0o600 and 0 < info.st_size <= 8192)
        data = f.read(info.st_size + 1)
        check(len(data) == info.st_size and os.fstat(fd).st_ctime_ns == info.st_ctime_ns)
    doc = json.loads(data, object_pairs_hook=unique)
    check(type(doc) is dict and set(doc) == {"schema", "edges"}
          and type(doc["schema"]) is int and doc["schema"] == 1)
    return edges(doc["edges"])


def policy(path=CONTROL, uid=1000):
    # Hold directories open from / to the last component, refusing all links.
    with contextlib.ExitStack() as stack:
        previous = None
        for index, name in enumerate(path.parts):
            previous = os.open(name, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW, dir_fd=previous)
            stack.callback(os.close, previous)
            info = os.fstat(previous)
            if index < len(path.parts) - 3:
                check(info.st_uid == 0 and not info.st_mode & 0o022)
            else:
                check(info.st_uid == info.st_gid == uid and stat.S_IMODE(info.st_mode) == 0o700)
        return read_edges(previous, uid)


def stamp(raw):
    check(isinstance(raw, str))
    # Python <3.11 cannot parse the 7-digit fractional UTC timestamps from .NET.
    iso = re.sub(r"(\.\d{6})\d+(?=Z|[+-]\d\d:\d\d)", r"\1", raw)
    parsed = dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))
    check(parsed.tzinfo is not None)
    return parsed.timestamp()


def positive(value):
    return type(value) is int and value > 0


def verified(phase, now):
    """Check a terminal service receipt, independently of the unit and chain exit."""
    try:
        start, end = stamp(phase["started"]), stamp(phase["finished"])
        name, r = phase["name"], phase["receipt"]
        check(name in ORDER and 0 < start <= end <= now and phase["status"] == "completed"
              and phase["may_be_running"] is False and type(r) is dict
              and r.get("may_be_running", False) is False and not r.get("error")
              and not r.get("cancellation_confirmed") and not r.get("exception")
              and r.get("reason") != "deadline_no_safe_cancel")
        state = r.get("state", r.get("status"))
        if name.startswith("ta_"):
            return (state == "SUCCESS" and r["reason"] == "COMPLETED" and bool(r["task_id"])
                    and r["task_name"] == ("check_reindex" if name == "ta_metadata" else "thumbnail_check")
                    and r["workers"] == 1 and not any(r[k] for k in (
                        "own_active", "own_reserved", "own_scheduled", "reindex_queued", "reindex_active_markers")))
        if name == "tdarr_video":
            return (r["schema"] == 1 and bool(r["request_id"]) and r["status"] == "completed"
                    and r["idle"] is True and r["may_be_running"] is False
                    and r.get("failed", 0) == r.get("deferred", 0) == 0)
        check(state in ("completed", "Completed") and r.get("status", state) in ("completed", "Completed"))
        if name in JELLY:
            result = r["result"]
            begun, finished = stamp(result["StartTimeUtc"]), stamp(result["EndTimeUtc"])
            return (r["key"] == result["Key"] == JELLY[name] and r["terminal_status"] == result["Status"] == "Completed"
                    and r["may_be_running"] is False and r["task_id"] == result["Id"] and bool(result["Id"])
                    and begun <= finished and start - 2 <= finished <= end + 2
                    and (r["mode"] == "followed" or r["mode"] == "submitted" and begun >= start - 2))
        if name.startswith("bookorbit_"):
            return r["library_id"] == (1 if name.endswith("audiobooks") else 2) and positive(r["job_id"])
        if name == "sportarr_files":
            return positive(r["task_id"]) and r["may_be_running"] is False
        if name.endswith("_files"):
            return (positive(r["command_id"]) and r.get("scan_success_verified", True) is True
                    and r.get("result", "successful") == "successful")
        if name == "bazarr_upgrades":
            return set(r["jobs"]) == {"episodes", "movies"} and all(
                positive(x["job_id"]) and x["status"] == "completed" and x["completion_marker"] is True
                for x in r["jobs"].values())
        return (name.startswith("bazarr_") and bool(r.get("job_id") or r.get("task_id"))
                and r.get("completion_marker", True) is True)
    except (ValueError, KeyError, TypeError, OSError, AttributeError, OverflowError):
        return False


def missing(name, graph, phases, now):
    return [parent for parent, child in graph if child == name and not any(
        p["name"] == parent and verified(p, now) for p in phases)]


def movable(books, queue, graph):
    """Only move book tasks whose prerequisites are already before them."""
    pending = {item[0] for item in queue}
    ready = []
    for item in books:
        if any(before in pending for before, after in graph if after == item[0]):
            break
        ready.append(item)
        pending.remove(item[0])
    return ready


def estimate(seconds):
    ordered = sorted(seconds)
    n = len(ordered)
    p80 = ordered[math.ceil(0.8 * n) - 1]
    return dict(n=n, seconds=p80, reserve=math.ceil(1.2 * p80) + 60)


def history(folder, boundary, uid=0):
    """Use at most one journal per night, skipping ambiguous replays."""
    nights = {}
    candidates = []
    for path in folder.glob("run-*.json"):
        if re.fullmatch(r"run-[0-9a-f-]{36}\.json", path.name):
            try:
                candidates.append((path.lstat().st_mtime, path))
            except OSError:
                continue
    for _, path in sorted(candidates, reverse=True)[:32]:
        try:
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
                s = os.fstat(f.fileno())
                check(s.st_uid == uid and not s.st_mode & 0o022 and s.st_nlink == 1
                      and stat.S_ISREG(s.st_mode) and 0 < s.st_size <= 2**20)
                raw = f.read(s.st_size + 1)
                check(len(raw) == s.st_size and os.fstat(f.fileno()).st_ctime_ns == s.st_ctime_ns)
            run = json.loads(raw, object_pairs_hook=unique)
            start, end = stamp(run["started"]), stamp(run["finished"])
            at = dt.datetime.fromtimestamp(start, ZONE)
            check(run["schema"] == 1 and path.name == "run-" + run["run_id"] + ".json"
                  and not run.get("continued_from") and at.hour == 22
                  and boundary - 35 * 86400 < start < end <= boundary and end - start <= 7 * 3600
                  and run["status"] in ("completed", "completed_with_deferrals", "blocked")
                  and type(run["phases"]) is list and len(run["phases"]) <= 64)
            samples = {}
            previous = start
            seen = set()
            for phase in run["phases"]:
                name = phase["name"]
                check(name not in seen)
                seen.add(name)
                if verified(phase, end) and phase["receipt"].get("mode") != "followed":
                    a, b = stamp(phase["started"]), stamp(phase["finished"])
                    check(previous <= a <= b <= end)
                    previous = b
                    samples[name] = max(1, math.ceil(b - a))
            nights[at.date()] = {} if at.date() in nights else samples
        except (ValueError, TypeError, OSError, KeyError, OverflowError, AttributeError, RecursionError):
            continue
    rows = list(nights.values())[:28]
    return {name: estimate([row[name] for row in rows if name in row])
            for name in ORDER if any(name in row for row in rows)}


def reserve(name, stats, admission, minutes):
    item = stats.get(name)
    if not item or item["n"] < 3:
        return admission
    return max(admission, min(item["reserve"], minutes * 60))


def library_initial(start, deadline, stats):
    # Retain the original first hour and the progress-gated incremental extension.
    item = stats.get("jellyfin_library")
    if item and item["n"] >= 3:
        return min(deadline, start + max(3600, item["reserve"]))
    return deadline


def wait_clear(available, *, until, stopped, now=time.time, sleep=time.sleep):
    """Wait only before a first dispatch. All original checks run again afterwards."""
    for attempt in range(41):
        if stopped() or now() >= until:
            return False, attempt
        try:
            if available() is True and not stopped() and now() < until:
                return True, attempt
        except Exception:
            return False, attempt
        if attempt >= 40 or stopped() or now() + 15 >= until:
            return False, attempt
        sleep(15)
    return False, 40


def retry_lidarr(receipt):
    return (type(receipt) is dict and receipt.get("state") == "deferred_lidarr_external_search"
            and receipt.get("stage") == "lidarr_rescan" and "command_id" in receipt
            and receipt["command_id"] is None and receipt.get("reason") != "deadline_no_safe_cancel"
            and all(receipt.get(k, False) is False for k in ("submitted", "inflight", "command_id_present"))
            and all(receipt.get(k) is False for k in (
                "submission_intent", "dispatch_attempted", "may_be_running")))


CAUSES = {
    "playback": ("playback", "usage_observed"),
    "provider": ("providers_throttled", "provider_wait", "throttle"),
    "budget": ("deadline", "budget", "outside_window", "latest_start", "window_closed"),
    "storage": ("maintenance", "state_lock", "backup", "snapraid", "capacity", "storage"),
    "native": ("native_", "recent_native"),
    "external": ("external_search", "queue_busy", "not_idle", "existing_scan"),
    "operator": ("operator_stop",),
    "dependency": ("dependency65",),
    "receipt": ("unconfirmed", "uncorrelatable", "completion_marker", "incomplete", "unknown"),
    "instance": ("instance_changed", "epoch_changed", "not_running"),
    "transport": ("transport", "unavailable", "auth", "connection"),
}


def outcome(p, now):
    status = p.get("status", "")
    receipt = p.get("receipt") or {}
    if verified(p, now):
        result = "verified"
    elif status in ("waiting", "running"):
        result = "running"
    elif p.get("may_be_running") is not False or receipt.get("may_be_running", False) is not False:
        result = "uncertain"
    elif status.startswith("deferred"):
        result = "deferred"
    elif status == "completed":
        result = "unverified"
    else:
        result = "blocked"
    reason = p.get("reason") or receipt.get("reason") or receipt.get("stop_reason") or status
    cause = next((key for key, phrases in CAUSES.items() if any(x in str(reason) for x in phrases)), "unknown")
    if p.get("storage65") is True:
        cause = "storage"
    if result == "unverified":
        cause = "receipt"
    row = dict(state=result, cause=cause, retried=p.get("retry62") is True or p.get("retry65") is True,
               missing=[n for n in p.get("missing65", []) if n in ORDER])
    for key in ("started", "finished"):
        if key in p:
            row[key] = stamp(p[key])
    return row


def summary(folder, report, now):
    """Only counts, reviewed identifiers, timestamps and categories leave the host."""
    local = dt.datetime.fromtimestamp(now, ZONE)
    night = local.date() - dt.timedelta(days=int(local.hour < 12))
    boundary = dt.datetime.combine(night, dt.time(22), ZONE).timestamp()
    return dict(stats=history(folder, boundary), started=stamp(report["started"]),
                applied=edges(report["edges65"]) if "edges65" in report else None,
                phases={p["name"]: outcome(p, now) for p in report["phases"] if p["name"] in ORDER})
