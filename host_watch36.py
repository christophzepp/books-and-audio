"""Optional entry point for the original media-nightly.service, never a second timer.

Only a root administrator may select this as the original service's sole ExecStart:
/usr/bin/python3 -ISB /usr/local/lib/books-audio/host_watch36.py
No arguments. Direct maintenance, recovery and --resume commands stay unchanged.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import time


NATIVE = Path("/usr/local/lib/media-nightly")
STATE = Path("/var/lib/media-nightly")
ENTRY = Path("/usr/local/lib/books-audio/host_watch36.py")


def trusted(path, directory=False):
    info = path.lstat()
    kind = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    if not kind or info.st_uid != 0 or info.st_mode & 0o022 or path.resolve(strict=True) != path:
        raise PermissionError


def publish(key, record):
    trusted(STATE, True)
    with tempfile.NamedTemporaryFile(dir=STATE, delete=False) as out:
        try:
            out.write(json.dumps(record, allow_nan=False).encode())
            out.flush()
            os.replace(out.name, STATE / ("books-watch36-" + key + ".json"))
        finally:
            Path(out.name).unlink(missing_ok=True)


def observe(runner, invocation, write=publish, clock=time.time):
    """Instrument calls inside the existing lock. Never retry a native call."""
    host = runner.neutarr_night
    before, phase, log = host.before_main, host.phase, host.log_state
    inspect, save = host.inspect_engine, runner.Chain.save
    pending = {}

    def emit(key, response, **fields):
        try:
            payload = json.dumps(response, sort_keys=True, separators=(",", ":"), allow_nan=False)
            write(key, dict(v=1, key=key, invocation=invocation, night=host.night(),
                            sha256=hashlib.sha256(payload.encode()).hexdigest(), **fields))
        except Exception:
            pass  # Failure to observe must never alter native execution or its receipts.

    def check(mode):
        answer = inspect(mode)
        if mode == "reconcile" and "handoff" in pending:
            jobs = answer.get("open_jobs") if type(answer) is dict else None
            pending["clear"] = ((type(jobs) is int and jobs == 0) or jobs == []) and (
                answer.get("may_be_running", False) is False and not answer.get("status")
                and answer.get("state", "clear") == "clear"
                and answer.get("run_id", host.night()) == host.night())
        return answer

    def handoff(ctx):
        pending["handoff"] = clock()
        answer = before(ctx)
        if pending.get("clear") and answer is None:
            pending["returned"] = clock()
        return answer

    def saved(chain):
        answer = save(chain)
        if "returned" in pending:
            end = pending.pop("returned")
            # The first successfully published active.json identifies the exact
            # invocation. A fallback or failed before_main has no positive proof.
            if chain.record.get("status") == "running" and chain.record.get("phases") == []:
                emit("handoff", {k: chain.record[k] for k in ("run_id", "started")},
                     started=pending["handoff"], finished=end)
        return answer

    def measured(ctx, name):
        pending[name] = clock()
        answer = phase(ctx, name)
        end = clock()
        if name in ("evening", "tail"):
            emit(name, answer, started=pending.pop(name), finished=end)
        return answer

    def logged(ctx, key, result):
        answer = log(ctx, key, result)
        if key in ("evening", "tail") and key in pending and result.get("status") == "running":
            emit(key, result, started=pending[key])
        return answer

    host.before_main, host.phase, host.log_state = handoff, measured, logged
    host.inspect_engine, runner.Chain.save = check, saved
    try:
        return runner.main()
    finally:
        host.before_main, host.phase, host.log_state = before, phase, log
        host.inspect_engine, runner.Chain.save = inspect, save


def main():
    invocation = os.environ.get("INVOCATION_ID", "")
    if (os.getuid() != 0 or os.geteuid() != 0 or len(sys.argv) != 1
            or not sys.flags.isolated or not sys.flags.no_site or not sys.flags.dont_write_bytecode
            or Path(__file__).absolute() != ENTRY or not re.fullmatch("[a-f0-9]{32}", invocation)):
        raise PermissionError
    for path in (ENTRY.parent, NATIVE):
        trusted(path, True)
    for path in (ENTRY, NATIVE / "runner.py", NATIVE / "night_host.py", *NATIVE.glob("*.py")):
        trusted(path)
    sys.path.append(str(NATIVE))
    import runner

    if (Path(runner.__file__) != NATIVE / "runner.py" or runner.STATE != STATE
            or Path(runner.neutarr_night.__file__) != NATIVE / "night_host.py"):
        raise PermissionError
    return observe(runner, invocation)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        sys.exit("Medienlauf nicht verfügbar. Kein automatischer zweiter Versuch.")
