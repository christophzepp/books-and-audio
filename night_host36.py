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


def tdarr_summary(value, now):
    """Only closed-set progress fields may cross from the host to the GUI."""
    apps = ("sonarr", "radarr", "whisparr", "whisparr-v3")
    if type(value) is not dict or value.get("state") not in (
            "ready","collecting","publishing","completed","deferred","failed","unknown"):
        return None
    stops = value.get("stops")
    if (type(stops) is not dict or set(stops) != set(apps)
            or any(type(v) is not int or v not in (0, 1) for v in stops.values())
            or any(type(value.get(k)) is not int for k in ("at","prepared","published"))
            or not 0 < value["at"] <= now or not 0 <= value["published"] <= value["prepared"] <= 3):
        return None
    state = value["state"]
    if state in ("collecting","publishing") and now - value["at"] > 3600:
        state = "unknown"
    return dict(state=state,at=value["at"],prepared=value["prepared"],published=value["published"],
                stops=dict(stops))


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
    observed = protected_sample(read)
    source = "direct"
    now = int(time.time())
    if not observed["settings"] and "last" not in observed:
        source = "unknown"
        try:
            candidate = json.loads(read(SUMMARY), object_pairs_hook=unique)
            if (type(candidate.get("version")) is int and candidate["version"] == 1
                    and type(candidate.get("timestamp")) is int
                    and 0 <= now - candidate["timestamp"] <= MAX_AGE):
                observed = clean_sample(candidate)
                source = "collector"
        except (ValueError, TypeError, OSError, AttributeError, RecursionError):
            pass
    doc["settings"] = observed["settings"]
    doc["settings_source"] = source
    if observed["settings"]:
        doc["settings_at"] = observed["timestamp"]
    last = observed.get("last")
    if last:
        doc["last"] = last
        if last["status"] in ("blocked","blocked_inflight") and (
                last["phase"] in doc["phases"] or last["phase"] == "neutarr_tail"):
            doc["blocked"] = dict(id=last["phase"], inflight=last["inflight"])
    doc["timestamp"] = now
    try:
        receipt = json.loads(read("/run/books-audio-tdarr39/status.json"), object_pairs_hook=unique)
        if summary := tdarr_summary(receipt, now):
            doc["tdarr39"] = summary
    except (OSError, ValueError, TypeError, RecursionError, KeyError):
        pass
    return doc


SUMMARY = "/run/books-night37/summary.json"
MAX_AGE = 60
SOURCES = {
    "tdarr": ("/etc/tdarr-nightly.json", ("enabled","max_files","max_source_bytes","cache_limit_bytes",
                                         "free_reserve_bytes","minimum_age_seconds","minimum_saving_ratio")),
    "maintenance": ("/etc/snapraid-guard/maintenance.json", ("enabled","weekly_scrub_day")),
    "guard": ("/etc/snapraid-guard/config.json", ("sync_enabled",)),
}


def unique(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError()
    return values


def public_last(last):
    """Send only identifiers, timestamps and closed-set state. Never return log messages."""
    if type(last) is not dict or last.get("status") not in (
            "running","blocked","blocked_inflight","completed","completed_with_deferrals"):
        return None

    def safe(key, pattern):
        value = last.get(key)
        return value if type(value) is str and re.fullmatch(pattern, value) else ""

    return dict(status=last["status"], started=safe("started",r"[0-9T.:+Z-]{16,40}"),
                finished=safe("finished",r"[0-9T.:+Z-]{16,40}"),
                phase=safe("phase",r"[a-z][a-z0-9_-]{0,62}"),
                reason=safe("reason",r"[a-z][a-z0-9_]{0,75}"),
                inflight=last["status"]=="blocked_inflight" or last.get("inflight") is not False)


def summarize_run(log):
    if type(log) is not dict:
        return None
    phases = log.get("phases")
    last = phases[-1] if type(phases) is list and phases and type(phases[-1]) is dict else {}
    extra = log.get("neutarr")
    tail = extra.get("tail") if type(extra) is dict else None
    if type(tail) is dict and tail.get("status") in ("running","blocked","blocked_inflight","deferred"):
        last = dict(tail, name="neutarr_tail")
    outstanding = (type(phases) is not list or any(type(p) is not dict or
                   p.get("may_be_running") is not False for p in phases))
    return public_last(dict(status=log.get("status"), started=log.get("started"),
                            finished=log.get("finished"), phase=last.get("name"),
                            reason=last.get("reason") or last.get("state"),
                            inflight=outstanding or last.get("status") in ("running","blocked_inflight")
                            or last.get("may_be_running",False) is not False or bool(last.get("open_jobs"))))


def clean_sample(raw):
    result = dict(version=1, timestamp=raw["timestamp"], settings={})
    settings = raw.get("settings")
    if type(settings) is not dict:
        raise ValueError()
    for prefix, (_, keys) in SOURCES.items():
        values = settings.get(prefix)
        if type(values) is not dict:
            continue
        selected = {}
        for key in keys:
            v = values.get(key)
            if key in ("enabled","sync_enabled"):
                valid = type(v) is bool
            else:
                valid = (type(v) is int or (key=="minimum_saving_ratio" and type(v) is float)) and 0 <= v <= 2**53
            if valid:
                selected[key] = v
        if selected:
            result["settings"][prefix] = selected
    full = settings.get("full")
    if (type(full) is dict and re.fullmatch(r"\d{4}-\d\d-\d\d",str(full.get("date")))
            and CLOCK.fullmatch(str(full.get("not_before")))):
        result["settings"]["full"] = dict(date=str(full["date"]),not_before=str(full["not_before"]))
    last = public_last(raw.get("last"))
    if last:
        result["last"] = last
    return result


def protected_sample(read=read_fixed):
    def get(path):
        try:
            value = json.loads(read(path),object_pairs_hook=unique)
            if isinstance(value,dict):
                return value
        except (ValueError, OSError, TypeError, RecursionError):
            pass
        return {}
    stamp = int(time.time())
    settings = {key:get(spec[0]) for key,spec in SOURCES.items()}
    settings["full"] = settings["maintenance"].get("one_time_full_scrub")
    report = get("/var/lib/media-nightly/active.json")
    last = summarize_run(report)
    # Display only. The privileged probe independently checks the task receipts.
    if last and last["status"] == "blocked" and not last["inflight"] and last["phase"] == "jellyfin_intros":
        proof = get("/var/lib/media-nightly/recovered-intros.json")
        try:
            rows = proof["results"]
            if (proof.get("schema") == 1 and proof.get("verified") is True
                    and report.get("run_id") and proof.get("run_id") == report["run_id"]
                    and len(report["phases"]) == 17 and report["phases"][-1].get("receipt") is None
                    and report["phases"][-1].get("status") == "blocked"
                    and last["reason"] in ("checkpoint_blocked", "playback_preferred", "playback_unavailable")
                    and proof.get("journal") == hashlib.sha256(json.dumps(
                        report, sort_keys=True, allow_nan=False).encode()).hexdigest()
                    and type(proof["checked"]) is int and 0 < proof["checked"] <= stamp
                    and set(rows) == {"jellyfin_intros","jellyfin_chapters","jellyfin_trickplay",
                                      "jellyfin_segments","readarr_files","bookshelf_files",
                                      "bookorbit_audiobooks","bookorbit_books","chaptarr_files"}
                    and all(v["state"] == "completed" and v["may_be_running"] is False
                            and v["id"] and 0 < v["started"] <= v["finished"] <= proof["checked"]
                            for v in rows.values())):
                import datetime as dt
                name = max(rows, key=lambda k: rows[k]["finished"])
                end = dt.datetime.fromtimestamp(rows[name]["finished"], dt.timezone.utc)
                from zoneinfo import ZoneInfo
                zone = ZoneInfo("Europe/Berlin")
                origin = dt.datetime.fromisoformat(last["started"]).astimezone(zone)
                date = origin.date() + dt.timedelta(days=int(origin.hour >= 12))
                fence = dt.datetime.combine(date, dt.time(19, 45), zone).timestamp()
                main = dt.datetime.combine(date, dt.time(22), zone).timestamp()
                if (end.timestamp() < fence and proof["checked"] < main
                        and dt.datetime.fromisoformat(last["finished"]).timestamp() < min(v["started"] for v in rows.values())):
                    last.update(status="completed_with_deferrals", reason="verified_catchup",
                                finished=end.isoformat(), phase=name)
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError, OSError, ImportError):
            pass
    return clean_sample(dict(timestamp=stamp,settings=settings,last=last))


def collect():
    """Root-only systemd oneshot. Its private runtime directory is on tmpfs."""
    import tempfile
    folder = os.path.dirname(SUMMARY)
    st = os.lstat(folder)
    if (os.geteuid() != 0 or st.st_uid != 0 or not stat.S_ISDIR(st.st_mode)
            or stat.S_IMODE(st.st_mode) != 0o750 or st.st_gid != os.getegid()):
        raise PermissionError()
    sample = protected_sample()
    data = json.dumps(sample, allow_nan=False).encode()
    with tempfile.NamedTemporaryFile(dir=folder,delete=False) as handle:
        try:
            handle.write(data)
            handle.flush()
            os.fchmod(handle.fileno(),0o640)
            os.replace(handle.name,SUMMARY)
        finally:
            if os.path.exists(handle.name):
                os.unlink(handle.name)
    if any(len(sample["settings"].get(k,{})) != len(spec[1]) for k,spec in SOURCES.items()):
        raise ValueError("Protected settings incomplete")


if __name__=="__main__":
    import sys
    if sys.argv[1:] == ["--collect"]:
        collect()
    elif len(sys.argv)==1:
        print(json.dumps(snapshot(), allow_nan=False))
    else:
        sys.exit(2)
