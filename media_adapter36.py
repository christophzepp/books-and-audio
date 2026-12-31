"""One host-approved media phase per invocation, never a complete nightly run.

Install together with media_plan36.py in a root-owned program directory. Only
host22 invokes this entry point after checking the approved fingerprint, owner,
resources and timer handover. Use /usr/bin/python3 -ISB. No command line options.
"""
import contextlib
import datetime as dt
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import signal
import stat
import sys
import tempfile
import time
from zoneinfo import ZoneInfo

NATIVE = Path("/usr/local/lib/media-nightly")
LOCK = Path("/run/lock/media-nightly.lock")
TDARR = Path("/etc/tdarr-nightly.json")
GIB = 2**30
# The controller reserves 10 GiB inside its cache before admitting any work.
# These are limits on the *requested* policy. They do not reconfigure the host.
TDARR_BOUNDS = {
    "max_files": (1, 3),
    "max_source_gib": (1, 50),
    "cache_limit_gib": (11, 150),
    "min_free_gib": (200, 100000),
    "min_age_hours": (24, 87600),
    "min_saving_percent": (15, 99),
    "finalization_minutes": (10, 59),
}
ZONE = ZoneInfo("Europe/Berlin")
ID = re.compile(r"[0-9a-f]{64}\Z")
TERMINAL = ("done", "deferred")
DEFERRED = {"deferred_native_due", "deferred_native_scheduled", "deferred_recent_native_task",
            "deferred_book_pilot", "deferred_lidarr_external_search"}


def require(ok):
    if not ok:
        raise ValueError()


def encoded(value):
    return json.dumps(value, separators=(",", ":"), sort_keys=True, allow_nan=False).encode()


def unique(items):
    result = dict(items)
    require(len(items) == len(result))
    return result


def digest(value):
    return hashlib.sha256(encoded(value)).hexdigest()


def trusted(info, directory=False):
    require(info.st_uid == os.geteuid() and not info.st_mode & 0o022)
    require(stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1)


def read(path):
    trusted(path.parent.lstat(), True)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        trusted(info)
        if path == TDARR:
            require(stat.S_IMODE(info.st_mode) == 0o600)
        require(0 < info.st_size <= 2**20)
        raw = stream.read(info.st_size + 1)
        require(len(raw) == info.st_size and os.fstat(fd).st_ctime_ns == info.st_ctime_ns)
    return json.loads(raw, object_pairs_hook=unique)


def commit(path, doc):
    data = encoded(doc)
    require(len(data) <= 2**20)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        try:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
            os.replace(file.name, path)
            fd = os.open(path.parent, os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            Path(file.name).unlink(missing_ok=True)


@contextlib.contextmanager
def locked():
    fd = os.open(LOCK, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        trusted(os.fstat(fd))
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def clock(day, text):
    require(re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", text))
    hour, minute = map(int, text.split(":"))
    date = day + dt.timedelta(days=int(hour < 12))
    wall = dt.datetime.combine(date, dt.time(hour, minute), ZONE)
    while dt.datetime.fromtimestamp(wall.timestamp(), ZONE) != wall:
        wall += dt.timedelta(minutes=1)
    return wall.timestamp()


def validate(req, plan, now):
    require(set(req) == {"id", "task", "night", "template", "minutes", "deadline", "after_backup", "backup_ok"})
    require(ID.fullmatch(req["id"]))
    local = dt.datetime.fromtimestamp(now, ZONE)
    day = local.date() - dt.timedelta(days=int(local.hour < 12))
    require(req["night"] == str(day) and req["backup_ok"] in ("", str(day)))
    task, = [t for t in plan["tasks"] if t["id"] == req["task"] and t["enabled"]]
    require(req["after_backup"] is task["after_backup"])
    require(not task["after_backup"] or req["backup_ok"] == str(day))
    require(type(req["minutes"]) is int and 1 <= req["minutes"] <= task["duration"])
    require(type(req["deadline"]) in (int, float) and math.isfinite(req["deadline"]))
    p, start, dispatch, finish = check_template(task, req["template"], day)
    require(start <= now)
    deadline = min(finish, req["deadline"], now + req["minutes"] * 60)
    if task["target"] == "neutarr" and task["action"] == "run":
        require(deadline >= finish)
    return day, task, p, dispatch, finish, deadline


def check_template(task, template, day):
    require(set(template) == {"kind", "target", "action", "resources", "params"})
    for key in ("kind", "target", "action"):
        require(template[key] == task[key])
    resources = template["resources"]
    require(type(resources) is list and len(resources) <= 32 and set(task["resources"]) <= set(resources)
            and all(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}", k) for k in resources))
    # Approved parameters can restrict timing and reassign a numeric BookOrbit
    # library. The Tdarr controller must independently meet every tightened cap.
    policy = task["params"]
    p = template["params"]
    require(type(p) is dict and p.keys() == policy.keys())
    for key, value in p.items():
        default = policy[key]
        require(type(value) is type(default))
        if key in ("finish_by", "latest_dispatch", "encoder_end"):
            require(clock(day, task["start"]) < clock(day, value) <= clock(day, default))
        elif key == "min_start_minutes":
            require(default <= value <= 720)
        elif task["target"] in ("tdarr", "jellyfin") and key == "poll_seconds":
            require(1 <= value <= default)
        elif task["target"] == "jellyfin" and key == "min_publish_seconds":
            require(default <= value <= 3600)
        elif task["id"] == "jellyfin_library" and key == "cancel_timeout_seconds":
            # Older signed templates remain valid. A longer cancellation
            # confirmation needs an explicitly reviewed host template.
            require(value in (60, 300))
        elif task["target"] == "bookorbit" and key == "library_id":
            require(1 <= value < 2**31)
        elif task["target"] == "tdarr" and key in TDARR_BOUNDS:
            low, high = TDARR_BOUNDS[key]
            require(type(value) is int and low <= value <= high)
            if key in ("max_files", "max_source_gib", "cache_limit_gib"):
                require(value <= default)
            else:
                require(value >= default)
        else:
            require(value == default)
    start, dispatch, finish = (clock(day, t) for t in (task["start"], p["latest_dispatch"], p["finish_by"]))
    require(start < dispatch <= finish)
    if task["target"] == "neutarr" and task["action"] == "run":
        # The original engine controls its own lease. It cannot honor shorter
        # deadlines or changed phase windows, so do not claim to enforce them.
        require(p == policy)
    if task["target"] == "tdarr":
        require(dispatch <= clock(day, p["encoder_end"]) <= finish)
    return p, start, dispatch, finish


def native_phase(runner, task, p):
    name, target = task["id"], task["target"]
    spec, = [s for s in runner.PHASES if s[0] == name]
    _, kind, value, minutes, heavy = spec
    require((kind, value) == phase_selector(task,p) and minutes == task["duration"])
    require(heavy is (target == "jellyfin" and p.get("playback", False)))
    return kind, value, heavy


def phase_selector(task, p):
    target=task["target"]
    expect = {
        "tubearchivist": ("ta", p.get("task")), "tdarr": ("tdarr", "video"),
        "jellyfin": ("jf", p.get("task")), "bookorbit": ("book", task["params"].get("library_id")),
        "sportarr": ("sportarr", "sportarr"),
    }
    if target == "bazarr":
        method = {"check_health": "bazarr_health", "full_scan": "bazarr",
                  "missing": "bazarr_missing", "upgrade": "bazarr_upgrade"}[p["task"]]
        expected = method, p.get("scope", "check_health")
    elif target in {"readarr", "lidarr", "chaptarr", "bookshelf"}:
        expected = "folder_scan", target
    else:
        expected = expect.get(target, ("arr", target))
    return expected


def tdarr_policy(p):
    cfg = read(TDARR)
    require(type(cfg) is dict and cfg.get("enabled") is True)
    # In Python a bool compares equal to an int, and JSON can contain Infinity.
    # Only the saving ratio is fractional. No rounding of host thresholds.
    for key in ("max_files", "max_source_bytes", "cache_limit_bytes",
                "free_reserve_bytes", "minimum_age_seconds"):
        require(type(cfg.get(key)) is int)
    saving = cfg.get("minimum_saving_ratio")
    require(type(saving) is float and math.isfinite(saving)
            and p["min_saving_percent"] / 100 <= saving < 1)
    require(1 <= cfg["max_files"] <= p["max_files"]
            and 0 < cfg["max_source_bytes"] <= p["max_source_gib"] * GIB
            and cfg["minimum_age_seconds"] >= p["min_age_hours"] * 3600)
    # The installed controller's load_config currently pins these two values.
    # A stricter draft must never fall back to a less restrictive native run.
    require(cfg["cache_limit_bytes"] == 150 * GIB and cfg["free_reserve_bytes"] == 200 * GIB)
    require(cfg["cache_limit_bytes"] <= p["cache_limit_gib"] * GIB
            and cfg["free_reserve_bytes"] >= p["min_free_gib"] * GIB)


def neutarr(runner, name, job, previous):
    host = runner.neutarr_night
    require(host.night() == job["night"])
    if name == "handoff":
        host.before_main(runner)  # Reconcile only. The original checks the journal on failure.
        # A normal return can also mean the engine failed and the native
        # module had to fall back to its signed-off idle journal.
        sidecar = runner.STATE / ("neutarr-" + job["night"] + ".json")
        try:
            doc = read(sidecar)
        except FileNotFoundError:
            doc = {"night": job["night"]}
        require(doc["night"] == job["night"])
        if "handoff" in doc:
            require(doc["handoff"] == {"status":"deferred","reason":"engine_unavailable_journal_clear"})
            job["proof"] = digest(doc["handoff"])
            return "deferred"
        proof = host.inspect_engine("status")
        require(type(proof) is dict and proof.get("may_be_running", False) is False
                and proof.get("run_id", job["night"]) == job["night"]
                and not proof.get("status")
                and (proof.get("open_jobs") == [] or type(proof.get("open_jobs")) is int
                     and proof["open_jobs"] == 0))
        job["proof"] = digest(proof)
        return "done"
    if name == "evening":
        require(host.evening_slot())
        host.inspect_engine("reconcile")
    else:
        require(name == "tail")
        if previous["chaptarr_files"]["backup_at_end"] is False:
            return "deferred"
        require(previous["chaptarr_files"]["backup_at_end"] is True and host.last_backup())
    receipt = host.phase(runner, name)
    host.log_state(runner, name, receipt)
    job["proof"] = digest(receipt)
    status = receipt.get("status", receipt.get("state"))
    def idle(evidence):
        jobs = evidence.get("open_jobs")
        return (type(jobs) is int and jobs == 0) or jobs == []

    require(receipt.get("may_be_running", False) is False)
    if status == "deferred" and receipt.get("reason") == "backup_storage_or_capacity":
        require(idle(host.inspect_engine("status")))
        return "deferred"
    if "run_id" in receipt:
        from media_plan36 import ledger_outcome
        outcome=ledger_outcome(receipt,name,job["night"],time.time(),host.inspect_engine("status"))
        require(outcome in ("completed","deferred"))
        return "done" if outcome=="completed" else "deferred"
    require(status in ("completed", "already_finished") and idle(receipt))
    proof = host.inspect_engine("status")
    require(idle(proof))
    phase, = [row for row in proof["phases"] if row["phase"] == name]
    outcome = phase.get("status", phase.get("state", status))
    require(outcome == "completed")
    return "done"


def media(runner, limits, job, previous, save):
    day, task, p, dispatch, finish, deadline = limits
    kind, value, heavy = native_phase(runner, task, p)
    cutoff = dispatch - p["min_start_minutes"] * 60
    expired = time.time() >= min(cutoff, deadline)
    if kind != "tdarr" and expired:
        job["budget_closed"] = True
        return "deferred"
    chain = runner.Chain()
    chain.window = dict(chain.window)
    chain.window["dispatch_end"] = min(chain.window["dispatch_end"], dispatch)
    if kind != "tdarr":
        chain.window["finish"] = min(chain.window["finish"], finish)
    chain.phase = dict(name=task["id"], status="running", may_be_running=False)
    chain.record["phases"].append(chain.phase)
    original_check = chain.checkpoint
    readarr_dispatched = False

    def checkpoint(intensive=False):
        if time.time() >= deadline:
            raise runner.Blocked("phase_deadline")
        original_check(intensive)

    def receipt(item):
        nonlocal readarr_dispatched
        # The native helper calls this *before* any submission. Do not write
        # active.json or impersonate a completed run of the legacy scheduler.
        chain.phase["receipt"] = item
        job["proof"] = digest(item)
        if kind == "ta":
            job["continuation"] = {key: item[key] for key in ("task_name", "task_id", "epoch") if key in item}
        if kind == "folder_scan" and value == "readarr":
            from media_plan36 import readarr_dispatch_possible
            readarr_dispatched |= readarr_dispatch_possible(item)
        save()

    chain.receipt = receipt
    chain.checkpoint = checkpoint
    if kind == "tdarr":
        # Always query idle, including when admission has already closed. The
        # native adapter cannot submit at or beyond the admission deadline.
        encoder = min(deadline - 60 * p["finalization_minutes"], clock(day, p["encoder_end"]),
                      chain.window["tdarr_encoder_end"])
        admit = min(dispatch - 60 * p["min_start_minutes"], encoder, chain.window["tdarr_admission_end"])
        if not expired and time.time() < admit:
            tdarr_policy(p)
        else:
            # Keep the native preflight under its original 03:30 checkpoint,
            # but make a new submission impossible even after a clock adjustment.
            admit = 0
        result = runner.run_tdarr(deadline=deadline, admission_deadline=admit, encoder_deadline=encoder,
                                  checkpoint=original_check, playback_busy=chain.preference.check,
                                  on_receipt=receipt, poll_interval=p["poll_seconds"],
                                  cancel_timeout=p["cancel_timeout_seconds"])
        require(result["idle"] is True and result["may_be_running"] is False
                and result["status"] in ("completed", "deferred"))
        require(admit or result["status"] == "deferred")
        job["proof"] = digest(result)
        return "done" if result["status"] == "completed" else "deferred"

    if task["id"] == "jellyfin_library":
        runner.autopulse_observation(min(cutoff, deadline))
    while heavy and time.time() < min(cutoff, deadline) and chain.preference.check():
        checkpoint()
        time.sleep(min(30, max(0, min(cutoff, deadline) - time.time())))
    if time.time() >= min(cutoff, deadline):
        return "deferred"
    # Jellyfin's adapter knows whether a POST was attempted. Let it handle
    # a playback change after the wait, while preserving all hard stops.
    checkpoint(heavy if kind != "jf" else False)
    result = None
    try:
        if kind == "ta":
            chain.run_ta(value, deadline)
        elif kind == "sportarr":
            chain.run_sportarr(deadline)
        elif kind == "arr":
            result = chain.run_arr(value, deadline)
        elif kind == "folder_scan":
            result = chain.run_folder_scan(value, deadline)
        elif kind == "book":
            require(not any(j.get("library_id") == p["library_id"] for j in previous.values()))
            job["library_id"] = p["library_id"]
            chain.run_book(p["library_id"], deadline)
        elif kind == "jf":
            result = runner.run_task(value, request=chain.jf, app_epoch=lambda: runner.epoch("jellyfin"),
                                     deadline=deadline, minimum_start_seconds=p["min_publish_seconds"],
                                     checkpoint=lambda: chain.jf_checkpoint(heavy), on_receipt=receipt,
                                     poll_interval=p["poll_seconds"], cancel_timeout=p["cancel_timeout_seconds"])
        elif kind in ("bazarr", "bazarr_health", "bazarr_missing", "bazarr_upgrade"):
            if kind == "bazarr_upgrade":
                parents = [previous["bazarr_missing_" + scope] for scope in ("movies", "series")]
                if any(row.get("throttled") for row in parents):
                    return "deferred"
            result = chain.run_bazarr(kind, value, deadline)
        else:
            raise ValueError()
    except runner.JellyfinRunError as err:
        if (kind == "jf" and heavy and err.may_be_running is False
                and chain.safely_deferred(err, value) is True):
            return "deferred"
        if err.cancellation_confirmed is True and err.may_be_running is False:
            return "deferred"
        raise
    except runner.BazarrRunError as err:
        if kind == "bazarr_missing" and err.reason == "providers_throttled" and err.may_be_running is False:
            job["throttled"] = True
            return "deferred"
        if kind == "bazarr_upgrade" and runner.bazarr_upgrade_finished_incompletely(err):
            return "deferred"
        raise

    proof = result if isinstance(result, dict) else chain.phase["receipt"]
    job["proof"] = digest(proof)
    require(proof.get("may_be_running", False) is False)
    state = proof.get("state", proof.get("status"))
    if kind == "folder_scan" and value == "readarr":
        from media_plan36 import READARR_RUNTIME, readarr_native_deferred, readarr_runtime_deferred
        if state == READARR_RUNTIME:
            require(not readarr_dispatched and readarr_runtime_deferred(task["id"], proof))
            return "deferred"
        if state in DEFERRED:
            require(not readarr_dispatched and readarr_native_deferred(state, proof))
            return "deferred"
        if state in ("completed", "Completed"):
            require(proof.get("scan_success_verified", True) is True
                    and proof.get("status", state) in ("completed", "Completed")
                    and proof.get("reason") != "deadline_no_safe_cancel")
    if kind == "ta":
        require(state == "SUCCESS" and proof["reason"] == "COMPLETED" and proof["task_name"] == value
                and proof["workers"] == 1 and proof.get("task_id") and not any(proof[k] for k in
                ("own_active", "own_reserved", "own_scheduled", "reindex_queued", "reindex_active_markers")))
    elif kind == "book":
        require(state == "completed" and proof["library_id"] == p["library_id"]
                and type(proof["job_id"]) is int and proof["job_id"] > 0)
    elif kind == "sportarr":
        require(state == "Completed" and proof.get("may_be_running") is False
                and type(proof["task_id"]) is int and proof["task_id"] > 0)
    elif kind == "jf":
        require(state == "completed" and proof["key"] == value and proof["task_id"]
                and proof.get("may_be_running") is False and proof["terminal_status"] == "Completed")
    elif kind == "folder_scan" and state in DEFERRED:
        require(proof.get("may_be_running") is False)
        if state == "deferred_lidarr_external_search":
            require(value == "lidarr" and proof.get("stage") == "lidarr_rescan"
                    and proof.get("command_id") is None and proof.get("submission_intent") is False
                    and proof.get("dispatch_attempted") is False)
        return "deferred"
    else:
        require(state in ("completed", "Completed"))
    return "done"


def execute(req, runner, plan):
    """Run under the original exclusive flock and keep uncertainty across process restarts."""
    now = time.time()
    day, task, p, dispatch, finish, deadline = limits = validate(req, plan, now)
    state = runner.STATE
    trusted(state.lstat(), True)
    journal = state / "books-media36.json"
    try:
        doc = read(journal)
    except FileNotFoundError:
        doc = {"night": str(day), "jobs": {}}
    jobs = doc["jobs"]
    fingerprint = digest(req["template"])
    if req["id"] in jobs:
        old = jobs[req["id"]]
        require(old["template"] == fingerprint and old["task"] == task["id"] and old["night"] == str(day))
        return old["state"]
    require(all(j["state"] in TERMINAL for j in jobs.values()))
    if doc["night"] != str(day):
        require(dt.date.fromisoformat(doc["night"]) < day)
        commit(state / ("books-media36-" + doc["night"] + ".json"), doc)
        doc = {"night": str(day), "jobs": {}}
        jobs = doc["jobs"]
    previous = {j["task"]: j for j in jobs.values()}
    require(task["id"] not in previous and set(task["deps"]) <= previous.keys())
    try:
        active = read(state / "active.json")
    except FileNotFoundError:
        active = None
    if active is not None:
        require(active["status"] in ("completed", "completed_with_deferrals", "success"))
        require(all(row.get("may_be_running") is False for row in active["phases"]))
        started = dt.datetime.fromisoformat(active["started"].replace("Z", "+00:00"))
        require(started.tzinfo is not None and started.timestamp() < clock(day, "12:00"))
    require(not runner.STOP and not runner.maintenance_busy())
    with runner.janitorr_state_change_lock(timeout=0):
        pass  # The pilot and NeutArr must reacquire these locks themselves at submission.
    job = jobs[req["id"]] = dict(task=task["id"], night=str(day), template=fingerprint,
                                  started=now, state="unknown")

    def save():
        commit(journal, doc)

    save()
    if task["target"] == "neutarr":
        require(time.time() < min(dispatch - p["min_start_minutes"] * 60, deadline))
        status = neutarr(runner, p["phase"], job, previous)
    else:
        status = media(runner, limits, job, previous, save)
    require(status in TERMINAL)
    finished = time.time()
    if task["id"] == "chaptarr_files":
        job["backup_at_end"] = runner.neutarr_night.last_backup() is True
    job.update(state=status, finished=finished)
    save()
    return status


def answer(req, runner, plan):
    ident = req.get("id") if type(req) is dict else None
    if type(ident) is not str or not ID.fullmatch(ident):
        raise ValueError()
    try:
        validate(req, plan, time.time())
    except Exception:
        return {"id": ident, "state": "failed"}  # No native helper has been called.
    try:
        with locked():
            state = execute(req, runner, plan)
            require(state in (*TERMINAL, "unknown"))
    except Exception:
        state = "unknown"
    return {"id": ident, "state": state}


def main():
    require(os.getuid() == os.geteuid() == 0 and len(sys.argv) == 1 and sys.flags.isolated)
    here = Path(__file__).absolute().parent
    for base in (here, NATIVE):
        require(base.resolve(strict=True) == base)
        trusted(base.lstat(), True)
    for path in (here / "media_plan36.py", NATIVE / "runner.py", *NATIVE.glob("*.py")):
        trusted(path.lstat())
    raw = sys.stdin.buffer.read(16385)
    require(len(raw) <= 16384)
    req = json.loads(raw, object_pairs_hook=unique)
    sys.path.append(str(here))
    import media_plan36
    sys.path.pop()
    sys.path.append(str(NATIVE))
    import runner
    signal.signal(signal.SIGTERM, runner.signal_stop)
    signal.signal(signal.SIGINT, runner.signal_stop)
    return answer(req, runner, media_plan36.preset())


if __name__ == "__main__":
    # Even native helpers which print diagnostics have no access to the reply stream.
    result_fd = os.dup(1)
    with open(os.devnull, "wb") as null:
        os.dup2(null.fileno(), 1)
        os.dup2(null.fileno(), 2)
    try:
        os.write(result_fd, encoded(main()) + b"\n")
    except BaseException:
        sys.exit(2)
