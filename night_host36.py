"""Read the effective systemd timers and the declared phase list. No action endpoint.

Stand-alone with python3 -ISB night_host36.py on Linux, or opt in on host22.
Fixed targets only. Neither commands nor file paths come from the client.
"""
import ast
import hashlib
import json
import os
import re
import stat
import subprocess
import time

TIMERS = {
    "media": "media-nightly.timer",
    "backup": "stacks-backup.timer",
    "snapraid": "snapraid-guard.timer",
    "storage": "storage-maintenance-retry.timer",
}
# Only read existing monitors. Keep the start-to-start and end-to-start semantics distinct.
WATCHES = {
    "koillection-guard-review": ("OnUnitInactiveUSec",300,False),
    "storage-watch": ("calendar",120,True),
    "service-watch": ("OnUnitActiveUSec",120,False),
    "books-kernel35": ("OnUnitActiveUSec",20,False),
    "books-meta35": ("OnUnitActiveUSec",25,False),
}
SERVICES = ("media-nightly", "stacks-backup", "snapraid-guard", "storage-maintenance-retry",
            "storage-maintenance-scrub", "storage-maintenance-full-check",
            "storage-maintenance-recover", "stacks-backup-recover", "tdarr-recovery", *WATCHES)
NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}\Z")
CLOCK = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]\Z")


def numeric(part, limit):
    values = set()
    for item in part.split(","):
        if not re.fullmatch(r"[0-9]{1,2}(?:\.\.[0-9]{1,2})?", item):
            raise ValueError()
        a, *end = map(int, item.split(".."))
        b = end[0] if end else a
        if not a <= b < limit:
            raise ValueError()
        values.update(range(a, b + 1))
    return sorted(values)


def expand(calendar):
    """The host uses only daily Berlin timers. Reject unsupported rules as unknown."""
    match = re.fullmatch(r"\*-\*-\* ([\d.,]+):([\d.,]+):00 Europe/Berlin", calendar)
    if not match:
        raise ValueError()
    return {f"{h:02d}:{m:02d}" for h in numeric(match[1], 24) for m in numeric(match[2], 60)}


def watch(name,pairs,state,persistence):
    mode,_,_=WATCHES[name]
    if persistence not in ("yes","no"):
        raise ValueError()
    intervals={}
    for key,text in pairs:
        if key=="TimersMonotonic":
            match=re.search(r"(On[A-Za-z]+USec)=([0-9]+)(s|min|h)\s*;", text)
            if not match or match[1] in intervals:
                raise ValueError()
            intervals[match[1]]=int(match[2])*{"s":1,"min":60,"h":3600}[match[3]]
        if key=="TimersCalendar":
            if "calendar" in intervals or not re.search(r"OnCalendar=\*-\*-\* \*:\*:00\s*;", text):
                raise ValueError()
            intervals["calendar"]=60
    if set(intervals)!={"OnBootUSec",mode}:
        raise ValueError()
    return dict(interval=intervals[mode],boot=intervals["OnBootUSec"],active=state=="active",
                persistent=persistence=="yes")


def system_units(run=subprocess.run):
    proc = run(["/usr/bin/systemctl", "show", "--no-pager",
                "-p", "Id,LoadState,ActiveState,TimersCalendar,TimersMonotonic,Persistent,Result,ExecMainStatus",
                *TIMERS.values(), *(s + ".timer" for s in WATCHES), *(s + ".service" for s in SERVICES)],
               env={"PATH": "/usr/bin:/bin", "LC_ALL": "C", "SYSTEMD_COLORS":"0"},
               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
               text=True, timeout=1.5, check=False)
    if len(proc.stdout) > 262144:
        raise ValueError()
    timers, units = {}, {}
    for block in proc.stdout.strip().split("\n\n"):
        pairs = [line.split("=", 1) for line in block.splitlines() if "=" in line]
        fields = dict(pairs)
        if fields.get("LoadState") != "loaded":
            continue
        name = fields.get("Id", "")
        state = fields.get("ActiveState")
        if state not in ("active", "inactive", "failed", "activating", "deactivating", "reloading"):
            continue
        if name.endswith(".timer") and name[:-6] in WATCHES:
            try:
                timers[name[:-6]]=watch(name[:-6],pairs,state,fields.get("Persistent"))
            except ValueError:
                continue
        elif name in TIMERS.values():
            try:
                if "TimersMonotonic" in fields:
                    raise ValueError()
                times = set()
                for key, line in pairs:
                    if key == "TimersCalendar":
                        value = re.search(r"OnCalendar=([^;]+);", line)
                        if not value:
                            raise ValueError()
                        times.update(expand(value[1].strip()))
                if not 1 <= len(times) <= 96 or fields.get("Persistent") not in ("yes","no"):
                    continue
                timers[next(k for k,v in TIMERS.items() if name == v)] = dict(
                    times=sorted(times), active=state == "active", persistent=fields["Persistent"] == "yes")
            except ValueError:
                continue
        elif name.removesuffix(".service") in SERVICES:
            units[name.removesuffix(".service")] = dict(
                state=state, failed=state == "failed" or fields.get("Result") not in (None,"","success"))
    return timers, units


def read_fixed(path):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        st = os.fstat(fd)
        if not (stat.S_ISREG(st.st_mode) and st.st_uid == 0 and not st.st_mode & 0o022
                and 0 < st.st_size <= 1024**2):
            raise ValueError()
        raw = stream.read(st.st_size + 1)
        if len(raw) != st.st_size or os.fstat(fd).st_ctime_ns != st.st_ctime_ns:
            raise ValueError()
        return raw


def selector(kind,value):
    # Compare declared operations without returning the runner's command arguments.
    return hashlib.sha256(json.dumps([kind,value],ensure_ascii=True,allow_nan=False).encode()).hexdigest()


def phases(source):
    tree = ast.parse(source)
    parts, = [ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
              and len(node.targets) == 1 and getattr(node.targets[0], "id", None) == "PHASES"]
    if not 0 < len(parts) <= 128:
        raise ValueError()
    result = {}
    for name, kind, value, minutes, heavy in parts:
        if (not NAME.fullmatch(name) or not NAME.fullmatch(kind) or name in result or type(value) not in (int,str)
                or type(minutes) is not int or not 1 <= minutes <= 720 or type(heavy) is not bool):
            raise ValueError()
        result[name] = dict(duration=minutes, heavy=heavy, order=len(result), selector=selector(kind,value))
    return result


def snapshot(read=read_fixed, units=system_units):
    doc = dict(version=1, timers={}, units={}, phases={}, settings={})
    try:
        doc["timers"],doc["units"] = units()
    except (ValueError, OSError, subprocess.SubprocessError):
        pass
    try:
        doc["phases"] = phases(read("/usr/local/lib/media-nightly/runner.py"))
    except (OSError, SyntaxError, ValueError, TypeError, RecursionError):
        pass
    # Return only the numerical policy needed to compare the GUI with the running host.
    for prefix, path, keys in (
        ("tdarr", "/etc/tdarr-nightly.json", ("enabled","max_files","max_source_bytes","cache_limit_bytes",
                                             "free_reserve_bytes","minimum_age_seconds","minimum_saving_ratio")),
        ("maintenance","/etc/snapraid-guard/maintenance.json", ("enabled","weekly_scrub_day")),
        ("guard","/etc/snapraid-guard/config.json", ("sync_enabled",)),
    ):
        try:
            values = json.loads(read(path))
            doc["settings"][prefix] = {k:values[k] for k in keys if k in values and
                    type(values[k]) in (int,float,bool) and 0 <= values[k] <= 2**53}
            if prefix=="maintenance":
                date = values.get("one_time_full_scrub") or {}
                if (isinstance(date,dict) and re.fullmatch(r"\d{4}-\d\d-\d\d",str(date.get("date")))
                        and CLOCK.fullmatch(str(date.get("not_before")))):
                    doc["settings"]["full"] = dict(date=date["date"],not_before=date["not_before"])
        except (ValueError, OSError, TypeError, AttributeError):
            pass
    try:
        log=json.loads(read("/var/lib/media-nightly/active.json"))
        if isinstance(log,dict) and log.get("status") in ("blocked","blocked_inflight"):
            phases_seen=log.get("phases",[])
            if isinstance(phases_seen,list) and phases_seen and isinstance(phases_seen[-1],dict):
                last=phases_seen[-1]
                if (last.get("name") in doc["phases"] and last.get("status") in ("blocked","blocked_inflight")
                        and type(last.get("may_be_running")) is bool):
                    doc["blocked"]=dict(id=last["name"],inflight=last["may_be_running"])
    except (ValueError,OSError,TypeError):
        pass
    doc["timestamp"] = int(time.time())
    return doc


if __name__ == "__main__":
    print(json.dumps(snapshot(), allow_nan=False))
