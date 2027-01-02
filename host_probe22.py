"""Read bounded NVMe evidence for the host bridge. No media or SMART requests."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import time
from zoneinfo import ZoneInfo
from host22 import call, read_config

NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,69}(/[a-zA-Z0-9_.-]{1,70})?")
DEFERRED = frozenset({
    "deferred_budget", "deferred_cancelled", "deferred_incomplete", "deferred_providers",
    "deferred_native_due", "deferred_native_scheduled", "deferred_recent_native_task",
    "deferred_tdarr", "deferred_book_pilot", "deferred_lidarr_external_search",
})
TERMINAL = ("completed", "completed_with_deferrals", "success")
EXTRAS = ("evening", "handoff", "tail")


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


def _unique(items):
    values = dict(items)
    if len(values) != len(items):
        raise ValueError("Doppeltes Feld im Statusbeleg")
    return values


def document(path):
    path = Path(path)
    parent = path.parent.lstat()
    if parent.st_uid or parent.st_mode & 0o022 or not stat.S_ISDIR(parent.st_mode):
        raise ValueError("Ungeeignetes Statusverzeichnis")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        st = os.fstat(fd)
        if (st.st_uid != 0 or st.st_mode & 0o022 or not stat.S_ISREG(st.st_mode)
                or st.st_nlink != 1 or not 1 <= st.st_size <= 2**20):
            raise ValueError("Ungeeigneter Statusbeleg")
        raw = source.read(2**20 + 1)
        if len(raw) != st.st_size or os.fstat(fd).st_ctime_ns != st.st_ctime_ns:
            raise ValueError("Ungeeigneter Statusbeleg")
    return json.loads(raw, object_pairs_hook=_unique)


def _phase_state(phase, native):
    status = phase.get("status")
    if status in ("started", "running", "waiting"):
        return "waiting" if status == "waiting" else "running"
    if status in ("blocked", "blocked_inflight"):
        return "blocked"
    receipt = phase.get("receipt", {})
    if (not isinstance(receipt, dict) or receipt.get("may_be_running", False) is not False
            or phase.get("may_be_running", native or status != "completed") is not False):
        return "unknown"
    from media_plan36 import READARR_RUNTIME, readarr_dispatch_possible, readarr_runtime_deferred
    if status == READARR_RUNTIME or receipt.get("state") == READARR_RUNTIME:
        if (status == READARR_RUNTIME and not readarr_dispatch_possible(phase)
                and readarr_runtime_deferred(phase.get("name"), receipt)):
            return "deferred"
        return "unknown"
    if phase.get("name") == "readarr_files":
        if status in DEFERRED:
            from media_plan36 import readarr_native_deferred
            if readarr_dispatch_possible(phase):
                return "unknown"
            if status == "deferred_budget" and not receipt:
                return "deferred"
            return "deferred" if readarr_native_deferred(status, receipt) else "unknown"
        if status == "completed" and (
                "deadline_no_safe_cancel" in (phase.get("reason"), receipt.get("reason"))
                or receipt.get("scan_success_verified", True) is not True
                or receipt.get("state", status) not in ("completed", "Completed")
                or receipt.get("status", status) not in ("completed", "Completed")):
            return "unknown"
    if status == "completed":
        return "completed"
    if status in DEFERRED:
        if status == "deferred_lidarr_external_search" and (
                receipt.get("stage") != "lidarr_rescan" or receipt.get("command_id") is not None
                or receipt.get("submission_intent") is not False or receipt.get("dispatch_attempted") is not False
                or receipt.get("may_be_running") is not False):
            return "unknown"
        return "deferred"
    return "unknown"


def _extra_state(key, item, night, now):
    status = item.get("status", item.get("state"))
    if status in ("blocked", "blocked_inflight"):
        return "blocked"
    if key in ("evening", "tail") and "run_id" in item:
        from media_plan36 import ledger_outcome
        return ledger_outcome(item, key, night, now, host_result=True)
    if status == "running":
        return "running"
    jobs = item.get("open_jobs")
    empty = (type(jobs) is int and jobs == 0) or jobs == []
    if item.get("may_be_running", False) is not False or ("open_jobs" in item and not empty):
        return "unknown"
    if status == "not_run" and key == "evening":
        return "not_run"
    if status == "deferred" and item.get("reason") in (
            "backup_storage_or_capacity", "engine_unavailable_journal_clear", "outside_post_backup_window"):
        return "deferred"
    if empty and status == "completed":
        return "completed"
    if empty and status == "already_finished" and any(
            row.get("phase") == key for row in item.get("phases", [])):
        return "completed"
    return "unknown"


def _record(result, name, state, night, now, zone, started, finished):
    # Never substitute the file mtime, the wrapper's finish time or a duration
    # for the moment when the legacy dispatcher actually made this decision.
    if state in ("completed", "deferred"):
        result[state].setdefault(night, []).append(name)
    elif state != "not_run":
        result["inflight"] = True
    if night == day(now, zone):
        result["phase_states"][name] = state
        # Evidence for comparisons only. Do not invent times for old deferrals.
        if state in ("completed", "deferred") and finished is not None:
            result.setdefault("phase_ends40", {})[name] = dict(night=night, state=state, at=finished)
        action = "wait" if state == "deferred" else "start" if state in ("running", "completed") else None
        at = finished if action == "wait" else started
        if action and at is not None and 0 <= now - at <= 60:
            result["observed"][name] = dict(night=night, decision=action, at=at)


def _times(item, night, zone, latest):
    start = timestamp(item["started"]) if "started" in item else None
    end = timestamp(item["finished"]) if "finished" in item else None
    if (any(t > latest or day(t, zone) != night for t in (start, end) if t is not None)
            or (start is not None and end is not None and end < start)):
        raise ValueError("Widersprüchliche Phasenzeit")
    return start, end


def _watched(watch, key, answer, night, zone, now):
    """Only timings matching a native reply or the exact new chain can supplement it."""
    row = watch.get(key)
    if not isinstance(row, dict):
        return None
    try:
        raw = json.dumps(answer, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        if (type(row["v"]) is not int or row["v"] != 1 or row["key"] != key or row["night"] != night
                or not re.fullmatch("[a-f0-9]{32}", row["invocation"])
                or row["sha256"] != hashlib.sha256(raw).hexdigest()):
            return None
        start, end = _times(row, night, zone, now)
        if start is not None and (end is not None or answer.get("status") == "running"):
            return start, end
    except (ValueError, KeyError, TypeError, OSError, OverflowError):
        pass
    return None


def runner(doc, now, zone, neutarr=None, watch=None):
    """Keep terminal deferrals, actual completions and observations distinct."""
    native = "schema" in doc
    if (not isinstance(doc.get("phases"), list) or len(doc["phases"]) > 128
            or not isinstance(doc.get("run_id"), str) or not doc["run_id"]
            or native and (type(doc["schema"]) is not int or doc["schema"] != 1)):
        raise ValueError("Unbekannter Nachtbericht")
    status = doc.get("status")
    started = timestamp(doc["started"])
    if started > now:
        raise ValueError("Zeit des Nachtberichts liegt in der Zukunft")
    night = day(started, zone)
    current = day(now, zone)
    watch = watch or {}
    _, finished = _times(doc, night, zone, now)
    result = dict(observed={}, completed={}, deferred={}, phase_states={}, inflight=status not in TERMINAL)
    seen = set()
    # A continuation contains earlier phases from the same night, including
    # the original start of a reconciled task. It is not a second dispatch.
    previous = None if doc.get("continued_from") else started
    media_safe = bool(doc["phases"])
    for phase in doc["phases"]:
        name = phase["name"]
        if (not NAME.fullmatch(name) or name in seen or name in {"neutarr_" + key for key in EXTRAS}):
            raise ValueError("Unbekannte oder doppelte Phase")
        seen.add(name)
        start, end = _times(phase, night, zone, finished if finished is not None else now)
        for at in (start, end):
            if at is not None:
                if previous is not None and at < previous:
                    raise ValueError("Überlappende Medienphasen")
                previous = at
        state = _phase_state(phase, native)
        if state == "completed" and (start is None or native and end is None):
            state = "unknown"
        media_safe &= state in ("completed", "deferred")
        _record(result, name, state, night, now, zone, start, end)
    embedded = doc.get("neutarr")
    # after_main can defer only the evening or tail operation, even when
    # every primary media phase completed. Do not mix in a newer sidecar.
    deferred = bool(result["deferred"])
    for key in ("evening", "tail"):
        if embedded and key in embedded:
            item = embedded[key]
            if night != current and _extra_state(key, item, night, now) not in ("completed", "deferred", "not_run"):
                media_safe = False
            deferred |= item.get("status") == "deferred"
    if native and status in TERMINAL and (
            finished is None or deferred != (status == "completed_with_deferrals")):
        media_safe = False
    if not media_safe:
        result["inflight"] = True

    if embedded is not None and embedded.get("night") != night:
        raise ValueError("NeutArr-Nacht stimmt nicht überein")
    if embedded and "tail" in embedded:
        # Display evidence bound to THIS main report. phase_states and the
        # sidecar deliberately switch to the next dispatch day at noon. Do
        # not extend execution windows, dependencies or media_finished.
        item = embedded["tail"]
        state = _extra_state("tail", item, night, now)
        first, last = _times(item, night, zone, now)
        if any(t is not None and t < started for t in (first,last)):
            state = "unknown"
        result["tail73"] = dict(night=night, started=started, state=state,
                                outside=state=="deferred" and item.get("reason")=="outside_post_backup_window")
    elif night != current:
        # A newer sidecar may already exist. Its result has no bearing on
        # this older report, including when that report has no tail at all.
        result["tail73"] = dict(night=night,started=started,state="absent")
    if neutarr is not None and neutarr.get("night") != current:
        raise ValueError("NeutArr-Nebenbeleg stimmt nicht überein")
    extras = dict(embedded or {}) if night == current else {}
    if neutarr is not None:
        for key in EXTRAS:
            if key in extras and key in neutarr and extras[key] != neutarr[key]:
                if (key == "tail" and extras[key] == {"status": "running"}
                        and neutarr[key].get("status") == "running"):
                    continue  # The separate running receipt adds the live Lidarr result.
                raise ValueError("Widersprüchliche NeutArr-Belege")
        extras.update(neutarr)
    if extras or native and night == current:
        # A normal before_main() does not write a handoff receipt.
        result["phase_states"]["neutarr_handoff"] = "unknown"
    if (native and night == current and "handoff" not in extras and not doc.get("continued_from")
            and status in (*TERMINAL, "running")):
        proof = _watched(watch, "handoff", {k: doc[k] for k in ("run_id", "started")}, current, zone, now)
        if proof and proof[1] <= started:
            _record(result, "neutarr_handoff", "completed", current, now, zone, *proof)
    for key in EXTRAS:
        if key in extras:
            item = extras[key]
            state = _extra_state(key, item, current, now)
            start, end = _times(item, current, zone, now)
            if (start is None and end is None and item.get("state") != "already_finished"
                    and key in ("evening", "tail")):
                # The observer captured phase() before the host added its
                # verified summary. All other fields must match exactly.
                raw = item
                if ("run_id" in item and "status" in item and state in ("completed","deferred")):
                    raw = {k: v for k, v in item.items() if k != "status"}
                start, end = _watched(watch, key, raw, current, zone, now) or (None, None)
            if key == "handoff" and state == "completed" and (start is None or end is None):
                state = "unknown"
            _record(result, "neutarr_" + key, state, current, now, zone, start, end)

    # after_main() overwrites "finished" after a tail attempt. Only the
    # untouched primary completion time can establish the post-backup window.
    tail = extras.get("tail")
    if (night == current and media_safe and finished is not None and (
            not result["inflight"] and (tail is None or tail.get("reason") == "outside_post_backup_window")
            or status == "running" and tail and tail.get("status") == "running")):
        result["media_finished"] = finished
    result["last_ok"] = not result["inflight"] and 0 <= now - started <= 48 * 3600
    return result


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
    extra = {}
    if "downloads40" in values:
        import host_activity40
        states = values["downloads40"]
        if not host_activity40.valid(states):
            raise ValueError("Ungültiger Downloadnachweis")
        extra["downloads40"] = states
        if not host_activity40.idle(states) and "downloads" not in busy:
            busy = [*busy, "downloads"]
    return dict(busy=busy, heavy_busy=values["heavy_busy"], **extra,
                all_drives_running=bool(drives) and isinstance(drives, dict)
                and all(v == "running" for v in drives.values()))


def service(unit):
    result = call(["systemctl", "--timestamp=unix", "show", unit, "-p", "LoadState", "-p", "Result",
                   "-p", "ExecMainStatus", "-p", "ActiveState", "-p", "ExecMainStartTimestamp",
                   "-p", "ExecMainExitTimestamp", "-p", "InvocationID", "-p", "Id",
                   "-p", "Job", "-p", "MainPID", "-p", "Type", "-p", "NeedDaemonReload"], timeout=1)
    return _unique([row.split("=", 1) for row in result.splitlines() if "=" in row])


def _successful(unit):
    return (unit.get("LoadState") == "loaded" and unit.get("Result") == "success"
            and unit.get("ExecMainStatus") == "0" and unit.get("ActiveState") == "inactive")


def _unit_time(value):
    if isinstance(value, str) and re.fullmatch(r"@?[0-9]{1,12}(?:\.[0-9]{1,6})?", value):
        return float(value.lstrip("@"))
    return timestamp(value)


def _backup_finished(cfg, proof, backup, now, zone, journal=None):
    if not _successful(backup):
        return None
    end = timestamp(proof["finished"])
    if not 0 <= now - end <= 12 * 3600 or day(end, zone) != day(now, zone):
        return None
    if Path(cfg["backup_receipt"]).name != "last-success.json":
        # Older installations may publish the documented independent receipt.
        # Never accept it as a substitute for the native composite report.
        if (set(proof) == {"verified", "snapshot_id", "finished"} and proof["verified"] is True
                and isinstance(proof["snapshot_id"], str) and proof["snapshot_id"].strip()):
            return end
        return None
    started = timestamp(proof["started"])
    if (journal is not None and backup.get("ExecMainStartTimestamp") == backup.get("ExecMainExitTimestamp") == ""
            and cfg["backup_receipt"] == "/var/lib/stacks-backup/last-success.json"
            and cfg["guards"]["backup"] == "stacks-backup.service"):
        # A collected oneshot appears as a freshly loaded, inactive unit. Only
        # the read-only, pinned host profile can supply independent job evidence.
        entered, exited = journal(backup, now)
        if not (0 <= started - entered <= 60 and 0 <= exited - end <= 180):
            return None
    else:
        entered = _unit_time(backup["ExecMainStartTimestamp"])
        exited = _unit_time(backup["ExecMainExitTimestamp"])
    # systemd's Unix format can omit fractions of a second.
    if (not entered <= started <= end < exited + 1 or not entered <= exited <= now
            or day(entered, zone) != day(end, zone) or day(exited, zone) != day(end, zone)):
        return None
    local = dt.datetime.fromtimestamp(exited, zone)
    if local.hour >= 12 or (local.hour, local.minute) < (1, 30):
        return None
    for key in ("snapshot_ids", "nextcloud_snapshot_ids", "document_snapshot_ids"):
        ids = proof[key]
        if (not isinstance(ids, list) or not ids or not all(
                isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", value) for value in ids)
                or len(set(ids)) != len(ids)):
            return None
    if (proof.get("status", "success") != "success"
            or proof["source"] != cfg.get("stack_root", "/opt/stacks")
            or type(proof["containers"]) is not int or proof["containers"] <= 0
            or not re.fullmatch("[a-f0-9]{64}", proof["export_manifest_sha256"])
            or proof["nextcloud_technical_status"] not in ("success", "verified")
            or proof["nextcloud_portable_status"] not in ("complete", "success", "verified")
            or proof["nextcloud_error"] is not None or proof["document_error"] is not None
            or not isinstance(proof["document_capture_run_id"], str) or not proof["document_capture_run_id"].strip()
            or proof["anytype_initial_recovery_error"] is not None
            or proof["anytype_backup"]["status"] != "success" or proof["anytype_backup"].get("error")):
        return None
    return exited


def _adapter_finish(journal, now, zone):
    """Only a complete, serial adapter chain establishes when its media work ended."""
    from media_plan36 import preset

    today = day(now, zone)
    night = journal["night"]
    jobs = journal["jobs"]
    if type(jobs) is not dict or len(jobs) > 28 or not isinstance(night, str) or night > today:
        raise ValueError("Unbekanntes Medienjournal")
    required = [row["id"] for row in preset()["tasks"] if row["id"] not in ("neutarr_evening", "neutarr_tail")]
    if len(required) != 26 or required[0] != "neutarr_handoff" or required[-1] != "chaptarr_files":
        raise ValueError("Hauptkette weicht vom geprüften Ablauf ab")
    by_name = {}
    for key, job in jobs.items():
        name = job["task"]
        if (not re.fullmatch("[a-f0-9]{64}", key) or not re.fullmatch("[a-f0-9]{64}", job["template"])
                or name in by_name or name not in (*required, "neutarr_evening", "neutarr_tail")
                or job["night"] != night or job["state"] not in ("done", "deferred")
                or type(job["started"]) not in (int, float) or type(job["finished"]) not in (int, float)
                or not 0 < job["started"] <= job["finished"] <= now
                or day(job["started"], zone) != night or day(job["finished"], zone) != night):
            raise ValueError("Offener oder unklarer Medienauftrag")
        by_name[name] = job
    if night != today or not set(required) <= by_name.keys():
        return None
    for first, following in zip(required, required[1:]):
        if by_name[first]["finished"] > by_name[following]["started"]:
            raise ValueError("Medienaufträge nicht nacheinander abgeschlossen")
    last = by_name["chaptarr_files"]
    if last.get("backup_at_end") is True:
        return last["finished"]
    return None



# A late recovery is a separate, root-issued receipt. The failed run and its
# timestamps stay immutable. Never use a daytime result to open tonight's tail.
RECOVERY = "/var/lib/media-nightly/recovered-intros.json"
RECOVERY_TASKS = ("jellyfin_intros", "jellyfin_chapters", "jellyfin_trickplay",
                  "jellyfin_segments", "readarr_files", "bookshelf_files",
                  "bookorbit_audiobooks", "bookorbit_books", "chaptarr_files")


def recovered_intros(report, receipt, now, zone):
    """Match exactly one pre-dispatch failure and nine independently verified results."""
    if (report.get("schema") != 1 or report.get("status") != "blocked"
            or receipt.get("schema") != 1 or receipt.get("verified") is not True
            or not report.get("run_id") or receipt.get("run_id") != report["run_id"]
            or receipt.get("journal") != hashlib.sha256(json.dumps(
                report, sort_keys=True, allow_nan=False).encode()).hexdigest()):
        return False
    phases = report["phases"]
    if (len(phases) != 17 or phases[-1]["name"] != "jellyfin_intros"
            or phases[-1]["status"] != "blocked" or phases[-1].get("receipt") is not None
            or phases[-1].get("reason") not in ("checkpoint_blocked", "playback_preferred",
                                                "playback_unavailable")
            or any(p.get("may_be_running") is not False for p in phases)
            or any(p["name"] in RECOVERY_TASKS or _phase_state(p, True) not in ("completed", "deferred")
                   for p in phases[:-1]) or (report.get("neutarr") or {}).get("tail") is not None):
        return False
    start, stop = timestamp(report["started"]), timestamp(report["finished"])
    night = day(start, zone)
    next_day = dt.date.fromisoformat(night) + dt.timedelta(days=1)
    fence = dt.datetime.combine(next_day, dt.time(19, 45), zone).timestamp()
    # The 19:45 preparation is independent. A receipt can be verified
    # after preparation, but none of its work may belong to that slot.
    main = dt.datetime.combine(next_day, dt.time(22), zone).timestamp()
    checked = timestamp(receipt["checked"])
    results = receipt["results"]
    if (not start < stop < checked <= now or checked >= main
            or day(stop, zone) != night or night >= day(now, zone)
            or set(results) != set(RECOVERY_TASKS)):
        return False
    intervals = []
    for name in RECOVERY_TASKS:
        item = results[name]
        a, b = timestamp(item["started"]), timestamp(item["finished"])
        key = item.get("id")
        valid_id = (isinstance(key, str) and re.fullmatch("[a-f0-9]{32}", key)
                    if name.startswith("jellyfin_") else type(key) is int and key > 0)
        if (item.get("state") != "completed" or item.get("may_be_running") is not False
                or not stop < a <= b <= checked or b >= fence or not valid_id):
            return False
        intervals.append((a, b))
    return (len({results[name]["id"] for name in RECOVERY_TASKS[:4]}) == 4
            and all(intervals[i][1] <= intervals[i+1][0] for i in range(3)))


def apply_recovery(state, report, read, current, now, zone):
    # This never overrides a failed, active or unknown unit, a new journal,
    # an in-flight sidecar or an uncertain launch. No current-night credit.
    if (report.get("status") != "blocked" or current.get("LoadState") != "loaded"
            or current.get("ActiveState") != "inactive" or current.get("Result") != "success"):
        return False
    try:
        proof = read(RECOVERY)
        if not _successful(current):
            # Some systemd releases retain the original exit status after
            # reset-failed. Only the exact acknowledged invocation can match.
            if (current.get("ExecMainStatus") != "1" or not proof.get("invocation")
                    or current.get("InvocationID") not in ("", proof["invocation"])
                    or abs(_unit_time(current["ExecMainStartTimestamp"]) - timestamp(report["started"])) > 5
                    or abs(_unit_time(current["ExecMainExitTimestamp"]) - timestamp(report["finished"])) > 5):
                return False
        if not recovered_intros(report, proof, now, zone):
            return
        night = day(timestamp(report["started"]), zone)
        prefix = {p["name"] for p in report["phases"][:-1]}
        settled = set(state["completed"].get(night, [])) | set(state["deferred"].get(night, []))
        if (len(prefix) != 16 or not prefix <= settled
                or any(v not in ("unknown", "completed", "deferred", "not_run")
                       for v in state["phase_states"].values())
                or any(k != "neutarr_handoff" and v == "unknown"
                       for k, v in state["phase_states"].items())):
            return
        for key, row in (report.get("neutarr") or {}).items():
            if key in EXTRAS and _extra_state(key, row, night, now) not in ("completed", "deferred", "not_run"):
                return
        state["completed"].setdefault(night, []).extend(RECOVERY_TASKS)
        state.update(inflight=False, last_ok=0 <= now - timestamp(report["started"]) <= 48 * 3600)
        return True
    except (OSError, KeyError, ValueError, TypeError, AttributeError, OverflowError, RecursionError):
        return


def snapshot(cfg, now, read=document, unit=service, *, backup_journal=None):
    zone = ZoneInfo(cfg.get("zone", "Europe/Berlin"))
    evidence = read(cfg["resources"])
    state = resources(evidence, now)
    expected = set(cfg.get("media_devices", []))
    if not expected or expected != set(evidence.get("drives", {})):
        state["all_drives_running"] = False
    state["timestamp"] = timestamp(evidence["timestamp"])
    report = read(cfg["night_report"])
    sidecar = None
    path = Path(cfg["night_report"])
    if path.name == "active.json":
        try:
            sidecar = read(str(path.with_name("neutarr-" + day(now, zone) + ".json")))
        except FileNotFoundError:
            pass  # before_main() need not create an auxiliary report
    current = unit("media-nightly.service")
    watch = {}
    if cfg.get("night36") is True and cfg.get("watch36") is True and path.name == "active.json":
        for key in EXTRAS:
            try:
                row = read(str(path.with_name("books-watch36-" + key + ".json")))
                if (current.get("InvocationID") == row["invocation"]
                        or _successful(current) and "finished" in row and not current.get("InvocationID")):
                    watch[key] = row
            except (OSError, ValueError, TypeError, KeyError):
                pass  # An optional observation never grants anything on its own.
    state.update(runner(report, now, zone, sidecar, watch))
    # Additional display evidence only. Never feed native end timestamps or
    # retry proposals into phase_states, execution grants or dependencies.
    if "night_budget62.py" in cfg.get("native_hashes40", {}):
        try:
            import night_budget62
            state["night62"] = dict(night_budget62.summary(report), started=timestamp(report["started"]))
        except (ImportError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
            pass
    if "night65_host.py" in cfg.get("native_hashes40", {}) and path == Path("/var/lib/media-nightly/active.json"):
        try:
            import night65_host
            state["night65"] = night65_host.summary(path.parent, report, now)
        except (ImportError, ValueError, TypeError, KeyError, AttributeError, OSError, OverflowError, RecursionError):
            pass  # The additional evidence never replaces the existing interlocks.
    recovered = (path == Path("/var/lib/media-nightly/active.json")
                 and apply_recovery(state, report, read, current, now, zone))
    if not _successful(current) and not recovered:
        state["inflight"] = True
        state["last_ok"] = False
        if (current.get("ActiveState") not in ("active", "activating")
                or report.get("status") != "running"
                or (report.get("neutarr") or {}).get("tail", {}).get("status") != "running"):
            state.pop("media_finished", None)
    # Report legacy activity independently so the comparison can distinguish
    # decisions of the previous scheduler from conflicting third-party work.
    state["legacy_active"] = state["inflight"]
    if (cfg.get("night36") is True and path.name == "active.json" and not state["legacy_active"]
            and day(timestamp(report["started"]), zone) < day(now, zone)
            and all(row.get("may_be_running") is False for row in report["phases"])):
        timer = unit("media-nightly.timer")
        if timer.get("LoadState") == "loaded" and timer.get("ActiveState") == "inactive":
            try:
                journal = read(str(path.with_name("books-media36.json")))
            except FileNotFoundError:
                pass  # No adapter work has been recorded yet.
            else:
                try:
                    finished = _adapter_finish(journal, now, zone)
                except (AttributeError, ValueError, TypeError, KeyError, OSError, OverflowError):
                    state.update(inflight=True, last_ok=False)
                else:
                    if finished is not None:
                        state["media_finished"] = finished
    state["backup_ok"] = ""
    if cfg.get("backup_receipt"):
        try:
            proof = read(cfg["backup_receipt"])
            backup = unit(cfg["guards"]["backup"])
            end = _backup_finished(cfg, proof, backup, now, zone, backup_journal)
            if end is not None:
                state["backup_ok"] = day(end, zone)
                state["backup_finished"] = end
        except (AttributeError, ValueError, TypeError, KeyError, OSError, OverflowError):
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
