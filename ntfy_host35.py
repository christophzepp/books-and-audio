"""Read-only host probes and app-side state transitions. No credentials or raw logs over IPC."""
import hashlib
import json
import os
from pathlib import Path
import re
import selectors
import shutil
import stat
import subprocess
import threading
import time

try:
    import tdarr_notice39
except ImportError:
    tdarr_notice39 = None  # Older standalone observers keep reporting every outage.

KEYS = ("docker", "systemd", "disk", "debian", "nextcloud", "storage", "kopia", "sabnzbd")
TIMED = ("docker", "storage", "kopia", "sabnzbd")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")
UNIT = re.compile(r"[a-zA-Z0-9_@.\\:-]{1,200}\Z")
VERSION = re.compile(r"[a-zA-Z0-9_+.~:-]{1,100}\Z")
CID = re.compile(r"[a-f0-9]{64}\Z")
FAILURE = "Hostprüfung nicht verfügbar oder unvollständig. Hostfreigabe und Dienst prüfen."


def require(ok):
    if not ok:
        raise ValueError(FAILURE)


def bounded(args, timeout=6):
    """Fixed local CLI only. Discard stderr, cap output and do not inherit client environments."""
    env = {"LC_ALL": "C", "PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "HOME": "/root"}
    deadline = time.monotonic() + timeout
    data = bytearray()
    with selectors.DefaultSelector() as sel, subprocess.Popen(
            args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            cwd="/", env=env, start_new_session=True) as proc:
        try:
            sel.register(proc.stdout, selectors.EVENT_READ)
            while True:
                left = deadline - time.monotonic()
                if left <= 0 or not sel.select(left):
                    raise TimeoutError
                block = os.read(proc.stdout.fileno(), 65536)
                if not block:
                    break
                data.extend(block)
                require(len(data) <= 4 * 1024**2)
            require(proc.wait(timeout=max(0, deadline - time.monotonic())) == 0)
        finally:
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, 9)
                except ProcessLookupError:
                    pass
    return data.decode("utf-8")


class Observer:
    """One bounded, demand-driven worker per explicitly approved probe. Never wait on the socket."""
    def __init__(self, cfg, stopped=lambda: {}, run=bounded):
        self.cfg = cfg["ntfy35"]
        self.root = Path(cfg.get("stack_root", "/opt/stacks"))
        self.stopped = stopped
        self.run = run
        self.lock = threading.Lock()
        self.work = {}
        self.ready = {}
        self.compose = {}
        self.images = {}

    def request(self, req):
        key = req.get("key")
        enabled = self.cfg.get("enabled")
        if key not in KEYS or type(enabled) is not list or key not in enabled:
            return {"state": "disabled"}
        allowed = {"op", "key", "since"} if key in TIMED else {"op", "key"}
        since = req.get("since", 0)
        if set(req) - allowed or type(since) is not int or not 0 <= since <= int(time.time()) + 60:
            return {"state": "error"}
        with self.lock:
            pending = {"state": "pending", "key": key}
            old = self.work.get(key)
            now = time.monotonic()
            # Overlapping filters can use different cursors. Keep a few undelivered observations
            # until their callers collect them, without spawning concurrent work for one probe.
            history = self.ready.setdefault(key, {})
            for cursor, done in tuple(history.items()):
                if now - done["finished"] >= (5 if done.get("sent") else 300):
                    history.pop(cursor)
            if since in history:
                history[since]["sent"] = True
                return history[since]["result"]
            if old and ("result" not in old or now - old["finished"] < 3):
                return pending
            task = self.work[key] = {"since": since}
            threading.Thread(target=self._collect, args=(key, task), daemon=True).start()
            return pending

    def _collect(self, key, task):
        try:
            now = int(time.time())
            since = task["since"]
            require(since <= now)
            config = self.cfg.get(key, {})
            target = self.cfg.get("nextcloud_container", "nextcloud") if key == "nextcloud" else config.get("container", key)
            if (key in ("kopia", "nextcloud", "sabnzbd") and not config.get("url")
                    and self._planned_stop(target, now)):
                result = {"state": "pending", "deferred": True, "key": key}
            else:
                if key in ("kopia", "sabnzbd"):
                    from ntfy_apps35 import host_snapshot
                    data = host_snapshot(key, config, since, now, self.run)
                else:
                    data = getattr(self, key)(since, now)
                stamp = data.pop("journal_end", now) if key == "storage" else now
                result = {"state": "ready", "key": key, "stamp": stamp, "data": data}
            require(len(json.dumps(result, allow_nan=False)) < 260000)
        except Exception:
            result = {"state": "error"}
        with self.lock:
            task.update(finished=time.monotonic(), result=result)
            history = self.ready.setdefault(key, {})
            history[task["since"]] = task
            if len(history) > 4:
                history.pop(next(iter(history)))

    def disk(self, since, now):
        disk = shutil.disk_usage("/var/lib")
        require(0 <= disk.free <= disk.total and disk.total > 0)
        return {"free": disk.free, "total": disk.total}

    def debian(self, since, now):
        # A broken package source must not hide an independent reboot request.
        reboot = Path("/run/reboot-required").exists()
        try:
            return {"versions": self._apt_versions(), "reboot": reboot}
        except (ValueError, OSError, subprocess.SubprocessError):
            return {"versions": {}, "reboot": reboot, "apt_error": True}

    def _apt_versions(self):
        report = self.run(["apt", "list", "--upgradable"], 12)
        versions = {}
        for line in report.splitlines():
            if line.startswith("Listing...") or not line.strip():
                continue
            match = re.fullmatch(r"([a-z0-9][a-z0-9+.-]*(?::[a-z0-9-]+)?)/\S+\s+(\S+)\s+\S+\s+\[.*\]", line)
            require(match and VERSION.fullmatch(match[2]))
            versions[match[1]] = match[2]
        return versions

    def nextcloud(self, since, now):
        name = self.cfg.get("nextcloud_container", "nextcloud")
        require(NAME.fullmatch(name))
        base = ["docker", "exec", "--user", "www-data", name, "php", "occ"]
        apps = json.loads(self.run(base + ["app:list", "--output=json", "--no-interaction"], 12))
        installed = {}
        for section in ("enabled", "disabled"):
            entries = apps[section]
            if entries == []:
                continue
            require(isinstance(entries, dict))
            for app, version in entries.items():
                require(NAME.fullmatch(app))
                if version is not None and version != "":
                    require(isinstance(version, str))
                    # occ can report the shipped version followed by the installed version.
                    if section == "disabled" and " (installed " in version:
                        shipped, _, suffix = version.partition(" (installed ")
                        require(VERSION.fullmatch(shipped) and suffix.endswith(")"))
                        version = suffix[:-1]
                    require(VERSION.fullmatch(version))
                installed[app] = version or ""
        require(installed)
        updates = self.run(base + ["app:update", "--showonly", "--no-interaction", "--no-ansi"], 45)
        versions = {}
        for line in updates.splitlines():
            if not line.strip() or re.fullmatch(r"No (?:updates? available|apps? to update)\.?", line.strip(), re.I):
                continue
            match = re.fullmatch(r"([\w.-]+) new version available: (\S+)", line.strip())
            require(match and match[1] in installed and VERSION.fullmatch(match[2]))
            versions[match[1]] = match[2]
        return {"versions": versions, "installed": installed}

    def systemd(self, since, now):
        if not self.cfg.get("confirm_inventory"):
            return self._unit_snapshot(now)
        # Compare the same objects within the observation. A later cron sample
        # may already belong to a different restart or a different oneshot.
        for _ in range(2):
            snap = self._unit_snapshot(now)
            check = json.loads(self.run(["systemctl", "list-units", "--failed",
                                         "--no-pager", "--output=json"]))
            require(type(check) is list)
            actual = {row["unit"] for row in check}
            failures = {name for name, state in snap["units"].items() if state == "failed"}
            if failures == actual:
                snap["verified"] = True
                return snap
        raise ValueError(FAILURE)

    def _unit_snapshot(self, now):
        output = self.run(["systemctl", "list-units", "--all", "--output=json", "--no-pager"])
        rows = json.loads(output)
        require(isinstance(rows, list) and rows)
        states = {}
        for unit in rows:
            name = unit["unit"]
            if not UNIT.fullmatch(name) or not (name.endswith(".service") or unit["active"] == "failed"):
                continue
            active, sub = unit["active"], unit["sub"]
            if active == "failed":
                states[name] = "failed"
            elif sub == "running":
                states[name] = "running"
            elif active in ("activating", "reloading", "deactivating") or sub in ("start", "start-pre", "start-post", "auto-restart"):
                states[name] = "starting"
            else:
                states[name] = "idle"
        # A long-running Type=oneshot service may still be observed mid-run.
        running = {name for name, state in states.items() if state == "running" and not name.startswith("-")}
        if running:
            require(len(running) < 1024)
            report = self.run(["systemctl", "show", "--property=Id,Type", "--", *sorted(running)], 6)
            for block in report.strip().split("\n\n"):
                fields = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
                if fields.get("Type") == "oneshot" and fields.get("Id") in running:
                    states[fields["Id"]] = "idle"
        muted = []
        for doc in self._receipts(now):
            name, invocation = doc.get("unit", ""), doc.get("invocation", "")
            if (states.get(name) == "failed" and doc.get("confirmed") is True
                    and UNIT.fullmatch(name) and not name.startswith("-")
                    and re.fullmatch(r"[a-f0-9]{32}", invocation)):
                # Only a matching systemd invocation can suppress an already-sent detailed report.
                active = self.run(["systemctl", "show", name, "--property=InvocationID", "--value"], 3)
                if active.strip() == invocation:
                    muted.append(name)
        return {"units": states, "muted": muted}

    def _receipts(self, now):
        paths = self.cfg.get("maintenance_receipts", [])
        require(type(paths) is list and len(paths) <= 8)
        for path in paths:
            try:
                doc = protected_json(path)
                require(doc["kind"] in ("storage", "snapraid", "backup"))
                require(type(doc["started"]) is int and type(doc["deadline"]) is int)
                require(0 <= now - doc["started"] <= 86400)
                require(doc["started"] < doc["deadline"] <= doc["started"] + 86400)
                require(type(doc.get("containers", [])) is list and all(
                    isinstance(entry, dict) and CID.fullmatch(entry.get("id", ""))
                    and isinstance(entry.get("target"), str) for entry in doc.get("containers", [])))
                yield doc
            except (OSError, ValueError, TypeError, KeyError):
                continue  # Incomplete or untrusted evidence is never a reason to suppress an alarm.

    def _pauses(self, now):
        leases = {}
        for ident, (target, stamp) in self.stopped().items():
            if 0 <= now - stamp < 12 * 3600:
                leases[ident] = (target, stamp + 12 * 3600, "paused", False)
        for doc in self._receipts(now):
            if doc.get("result") == "success":
                finished = doc.get("finished")
                if type(finished) is not int or not doc["started"] <= finished <= now < finished + 90:
                    continue
                phase, until = "resumed", finished + 90
            elif doc.get("result") == "running" and now < doc["deadline"] and owner_alive(doc):
                phase, until = "paused", doc["deadline"]
            else:
                continue
            for entry in doc.get("containers", []):
                ident = entry.get("id", "")
                if CID.fullmatch(ident):
                    leases[ident] = (entry["target"], until, phase, entry.get("cold_copy") is True)
        return leases

    def _planned_stop(self, name, now):
        leases = self._pauses(now)
        if not leases:
            return False
        require(NAME.fullmatch(name))
        ids = self.run(["docker", "ps", "-aq", "--no-trunc", "--filter",
                        "name=^/" + re.escape(name) + "$"]).split()
        row = self._inspect(ids).get(name)
        return bool(row and row["id"] in leases and planned(row, leases[row["id"]]))

    def storage(self, since, now):
        observed = mount_table()
        mounts = {}
        for label, spec in self.cfg.get("mounts", {}).items():
            require(NAME.fullmatch(label) and label != "kernel")
            try:
                mounts[label] = check_mount(spec, observed)
            except (OSError, ValueError, TypeError, KeyError):
                mounts[label] = "unknown"
        summary = {"mounts": mounts, "critical": 0, "usb": 0, "gap": False}
        if self.cfg.get("kernel_summary") is True:
            # Carry the collector's actual watermark, including any ingestion lag.
            try:
                from ntfy_inputs35 import kernel
                summary.update(kernel(since, now))
            except Exception:
                summary["journal_error"] = True
            return summary
        start = max(since or now - 300, now - 86400)
        if start < now:
            try:
                logs = self.run(["journalctl", "_TRANSPORT=kernel", "-n", "1001", "--no-pager", "-o", "json",
                                "--output-fields=MESSAGE", "--since=@" + str(start), "--until=@" + str(now)], 8)
                lines = logs.splitlines()
                summary["gap"] = len(lines) > 1000 or (0 < since < start)
                for line in lines:
                    item = json.loads(line)
                    if not start * 1000000 <= int(item["__REALTIME_TIMESTAMP"]) < now * 1000000:
                        continue
                    message = str(item.get("MESSAGE", ""))[:4096]
                    if CRITICAL.search(message):
                        summary["critical"] += 1
                    elif USB.search(message):
                        summary["usb"] += 1
            except Exception:
                # A failed journal must not hide an unavailable mount or advance the journal cursor.
                summary.update(journal_error=True, critical=0, usb=0, gap=False)
        return summary

    def _expected(self):
        declared, errors, pending = dict(self.cfg.get("services", {})), [], False
        if self.cfg.get("discover_compose") is True:
            # Only administratively trusted, local Dockge projects. Never accept a path over IPC.
            require(self.root.is_absolute() and not self.root.is_symlink() and self.root.is_dir())
            allowed = ("compose.yaml", "compose.yml", "docker-compose.yaml", "docker-compose.yml")
            paths = [p for d in self.root.iterdir() if NAME.fullmatch(d.name) and not d.is_symlink()
                     and d.is_dir() for p in (d / f for f in allowed) if not p.is_symlink() and p.is_file()]
            require(len(paths) <= 512)
            budget = time.monotonic() + 4
            for path in sorted(paths):
                env = path.parent / ".env"
                stamp = (path.stat().st_mtime_ns, env.stat().st_mtime_ns if env.is_file() else 0)
                cache = self.compose.get(path)
                if not cache or cache[0] != stamp or (cache[1] is None and time.monotonic() - cache[2] > 300):
                    if time.monotonic() >= budget:
                        pending = True
                        continue
                    try:
                        out = self.run(["docker", "compose", "-f", str(path), "config", "--format", "json",
                                        "--no-env-resolution"], 4)
                        doc = json.loads(out)
                        project = doc.get("name", path.parent.name)
                        items = {project + "/" + key: spec.get("container_name") or ""
                                 for key, spec in doc["services"].items() if not spec.get("profiles")
                                 and spec.get("scale", 1) != 0 and spec.get("deploy", {}).get("replicas", 1) != 0}
                        validate_services(items)
                    except Exception:
                        items = None
                    cache = self.compose[path] = stamp, items, time.monotonic()
                if cache[1] is None:
                    errors.append(path.parent.name)
                else:
                    declared.update(cache[1])
            self.compose = {p: self.compose[p] for p in paths if p in self.compose}
        validate_services(declared)
        return declared, sorted(set(errors)), pending

    def _inspect(self, ids):
        if not ids:
            return {}
        require(len(ids) <= 1024 and all(CID.fullmatch(item) for item in ids))
        # Never pass environment, mounts, arbitrary labels, healthcheck output or arguments to the app.
        output = self.run(["docker", "inspect", "--type", "container", "--format", INSPECT, *ids], 9)
        rows = {}
        for line in output.splitlines():
            fields = line.split("\t")
            require(len(fields) in (13, 14, 16))
            dates = fields[14:]
            fields = fields[:14]
            override = fields.pop() if len(fields) == 14 else ""
            ident, name, status, health, restart, code, oom, policy, project, service, oneoff, image_id, reference = fields
            if override:
                # The optional reference is a hint only. _images still requires
                # RepoDigests for this repository on the actual installed image.
                candidate = json.loads(override)
                if isinstance(candidate, str) and public_image(candidate):
                    reference = candidate
            name = name.removeprefix("/")
            require(CID.fullmatch(ident) and NAME.fullmatch(name) and name not in rows)
            require(status in ("running", "created", "paused", "exited", "restarting", "dead", "removing"))
            require(health in ("", "starting", "healthy", "unhealthy") and oom in ("true", "false"))
            target = project + "/" + service if NAME.fullmatch(project) and NAME.fullmatch(service) else ""
            oneoff = oneoff.lower() == "true"
            persistent = not oneoff and (bool(target) or policy in ("always", "unless-stopped", "on-failure"))
            if policy in ("", "no") and status == "exited" and code == "0":
                persistent = False
            rows[name] = dict(id=ident, status=status, health=health, restarts=int(restart), exit=int(code),
                              oom=oom == "true", target=target if not oneoff else "", persistent=persistent,
                              _image=(image_id, reference))
            if tdarr_notice39 and name in tdarr_notice39.APPS and len(dates) == 2:
                rows[name]["_dates"] = dates
        require({row["id"] for row in rows.values()} == set(ids))
        return rows

    def _images(self, refs):
        wanted = {name: (ident, normalized) for name, (ident, ref) in refs.items()
                  if DIGEST.fullmatch(ident) and (normalized := public_image(ref))}
        ids = sorted({ident for ident, _ in wanted.values()})
        if not ids:
            return []
        now = time.monotonic()
        self.images = {key: obj for key, obj in self.images.items() if key in ids and now - obj[0] < 300}
        missing = [ident for ident in ids if ident not in self.images]
        output = self.run(["docker", "image", "inspect", "--format", IMAGE, *missing], 9) if missing else ""
        for line in output.splitlines():
            fields = line.split("\t")
            require(len(fields) in (5, 7))
            ident, os_name, arch, variant, manifests = fields[:5]
            require(ident in ids and all(re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,31}", x)
                                        for x in (os_name, arch, variant or "none")))
            # containerd also assigns RepoDigests to local Compose builds.
            # Match both Compose conventions using the *image's* build labels.
            # Container labels alone would also match ordinary pulled images.
            generated = ()
            if len(fields) == 7:
                project, service = (json.loads(v) if v.startswith('"') else v for v in fields[5:])
                if NAME.fullmatch(project) and NAME.fullmatch(service):
                    generated = (project + "-" + service, project + "_" + service)
            self.images[ident] = now, os_name, arch, variant, json.loads(manifests) or [], generated
        images = []
        for name, (ident, (repo, tag, digest)) in wanted.items():
            _, os_name, arch, variant, manifests, generated = self.images[ident]
            # Inspect the original unqualified name before Docker Hub expansion.
            # A second container may reference the same ID through a real registry.
            if refs[name][1].partition("@")[0].partition(":")[0] in generated:
                continue
            verified = {parts[2] for ref in manifests if (parts := public_image(ref))
                        and parts[0] == repo and parts[2]}
            ref = repo + (":" + tag if tag else "") + ("@" + digest if digest else "")
            if not verified or digest and digest not in verified:
                # Optional, exact host grant for a public comparison target only.
                # A Docker ID is not a RepoDigest. Never infer provenance or follow a pin.
                if not digest and tag and self.cfg.get("compare_refs", {}).get(name) == ref:
                    images.append(dict(name=name, image=ref, target=repo, tag=tag, digests=[],
                                       id=ident, compare_only=True, os=os_name, architecture=arch, variant=variant))
                continue
            # The config ID is the primary comparison. Keep pinned manifests first and cap
            # supplementary digests to retain the complete inventory on the bounded socket.
            digests = sorted(verified, key=lambda value: (value != digest, value))[:2]
            # With Docker's containerd image store, Id can be the index or platform
            # manifest itself. Never pass that as a config ID. Compare exactly this
            # verified repo digest, so another tag on the host cannot hide drift.
            config_id = ident
            if ident in verified:
                config_id = ""
                digests = [ident]
            images.append(dict(name=name, image=ref, target=repo, tag=tag, digests=digests,
                               id=config_id, os=os_name, architecture=arch, variant=variant))
        return images

    def _events(self, since, now):
        if not since or since >= now:
            return [], False
        raw = self.run(["docker", "events", "--since", str(max(since, now - 86400)), "--until", str(now),
                        "--filter", "type=container", "--filter", "event=oom", "--filter", "event=die",
                        "--filter", "event=restart", "--filter", "event=health_status", "--format", EVENTS], 6)
        result = []
        for line in raw.splitlines():
            stamp, ident, name, action, code = line.split("\t")
            if action.startswith("health_status: "):
                if action != "health_status: unhealthy":
                    continue
                action = "unhealthy"
            require(CID.fullmatch(ident) and action in ("die", "oom", "restart","unhealthy"))
            if not NAME.fullmatch(name) or not since * 10**9 <= int(stamp) < now * 10**9:
                continue
            if action != "die" or code != "0":
                result.append([int(stamp), ident, name, action, int(code or 0)])
        require(len(result) <= 512)
        # The daemon's 256-record history includes successful exits. Counting
        # only fault events silently loses evidence during a deployment.
        return result, len(raw.splitlines()) >= 256

    def _stable_docker(self):
        def ids():
            return self.run(["docker", "ps", "-aq", "--no-trunc"]).split()
        if not self.cfg.get("confirm_inventory"):
            return self._inspect(ids())
        for attempt in range(2):
            before = ids()
            try:
                rows = self._inspect(before)
            except (OSError, ValueError):
                if attempt or set(before) == set(ids()):
                    raise
                continue
            if set(before) == set(ids()):
                return rows
        raise ValueError(FAILURE)

    def docker(self, since, now):
        services, errors, pending = self._expected()
        events, truncated = self._events(since, now)
        rows = self._stable_docker()
        # A manager can resume while Docker is inspecting other containers.
        # Confirm a clean exit before interpreting the short-lived stop receipt.
        confirm = [row["id"] for row in rows.values() if row["health"] == "unhealthy"
                   or ("_dates" in row and row["status"] == "exited" and row["exit"] == 0)]
        if confirm:
            rows.update(self._inspect(confirm))
        stopped = self._pauses(now)
        for name, row in rows.items():
            dates = row.pop("_dates", None)
            if row["id"] in stopped and planned(row, stopped[row["id"]]):
                row["planned"] = True
                row["deadline"] = stopped[row["id"]][1]
            elif dates and row["persistent"]:
                until = tdarr_notice39.planned(name, dict(row, started=dates[0], finished=dates[1]))
                if until:
                    row.update(planned=True, tdarr=True, deadline=until)
        refs = {name: row.pop("_image") for name, row in rows.items()}
        images, unavailable = [], False
        if self.cfg.get("images", True) is True:
            try:
                images = self._images(refs)
            except Exception:
                unavailable = True
        data = dict(rows=rows, services=services, errors=errors, pending=pending, events=events,
                    gap=truncated or 0 < since < now - 86400, images=images,
                    images_unavailable=unavailable)
        if self.cfg.get("confirm_inventory"):
            data["verified"] = True
        if self.cfg.get("images", True) is True and not unavailable:
            public = {row["name"] for row in images}
            data["local_ids"] = {name: hashlib.sha256(ident.encode()).hexdigest()
                                 for name, (ident, _) in refs.items() if name not in public and DIGEST.fullmatch(ident)}
        if self.cfg.get("images", True) is not True:
            data["images_disabled"] = True
        if images and len(json.dumps(data)) > 258000:
            for image in images:
                image["digests"] = image["digests"][:1]
        if self.cfg.get("drydock_receipts") is True:
            from ntfy_inputs35 import drydock
            data["drydock"] = drydock(now)
            if len(json.dumps(data)) > 258000:
                data["drydock"] = {"state":"unavailable"}
        if len(json.dumps(data)) > 258000:
            data.update(images=[], images_unavailable=True)
        if self.cfg.get("dockge62"):
            # A local, explicit grant only. Never let a busy or unavailable
            # Dockge interrupt Docker health, events or registry monitoring.
            try:
                from dockge62 import inventory
                require(data.get("verified") is True)
                data["dockge62"] = inventory(rows, self.run, self.cfg["dockge62"], now)
                require(len(json.dumps(data)) <= 258000)
            except Exception:
                data["dockge62"] = {"state": "unavailable"}
        return data


# Docker's inspector first executes the template on typed Go structs. Use ID, Health
# and Variant directly to avoid a failed template and a second JSON decode per object.
INSPECT = "\t".join(["{{.ID}}", "{{.Name}}", "{{.State.Status}}", '{{with .State.Health}}{{.Status}}{{end}}',
                    "{{.RestartCount}}", "{{.State.ExitCode}}", "{{.State.OOMKilled}}",
                    "{{.HostConfig.RestartPolicy.Name}}"] +
                    ['{{with .Config.Labels}}{{index . "com.docker.compose.'+key+'"}}{{end}}'
                     for key in ("project", "service", "oneoff")] + ["{{.Image}}", "{{.Config.Image}}",
                    '{{with .Config.Labels}}{{with index . "io.christophzepp.registry-reference"}}{{json .}}{{end}}{{end}}',
                    "{{.State.StartedAt}}", "{{.State.FinishedAt}}"])
IMAGE = "\t".join(["{{.ID}}", "{{.Os}}", "{{.Architecture}}", '{{.Variant}}',
                  "{{json .RepoDigests}}"] +
                 ['{{with .Config}}{{with .Labels}}{{json (index . "com.docker.compose.' + key +
                  '")}}{{else}}""{{end}}{{else}}""{{end}}' for key in ("project", "service")])
DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")
EVENTS = '\t'.join(["{{.TimeNano}}", "{{.Actor.ID}}", '{{index .Actor.Attributes "name"}}', "{{.Action}}",
                    '{{index .Actor.Attributes "exitCode"}}'])


def protected_json(path):
    require(Path(path).is_absolute())
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022)
        raw = stream.read(131073)
        require(len(raw) <= 131072)
        return json.loads(raw)


def owner_alive(doc):
    try:
        pid = doc["owner_pid"]
        require(type(pid) is int and pid > 1)
        proc = Path("/proc") / str(pid)
        fields = (proc / "stat").read_text().rsplit(")", 1)[1].split()
        return proc.stat().st_uid == 0 and fields[0] != "Z" and int(fields[19]) == doc["owner_start"]
    except (OSError, KeyError, ValueError, IndexError):
        return False


def planned(row, lease):
    target, _, phase, cold_copy = lease
    if not target or target != row["target"] or row["oom"]:
        return False
    if phase == "resumed":
        return row["status"] == "running"
    return row["status"] in ("running", "paused") or (
        row["status"] == "exited" and row["exit"] in ((0, 143) if cold_copy else (0,)))


def canonical_repository(repo, tag):
    """Resolve two public aliases locally. Never follow a registry-supplied URL."""
    host, _, path = repo.partition("/")
    if host == "lscr.io":
        if path.startswith("linuxserver/") and path.count("/") == 1:
            return "ghcr.io/" + path
        return ""
    if host == "docker.stirlingpdf.com":
        if path == "stirlingtools/stirling-pdf" and tag in ("", "latest"):
            return "docker.io/" + path
        return ""
    return repo


def public_image(reference):
    base, at, digest = reference.partition("@")
    if len(reference) > 400 or (at and not DIGEST.fullmatch(digest)) or DIGEST.fullmatch(base):
        return None
    repo, sep, tag = base.partition(":")
    if sep and (not re.fullmatch(r"[\w][\w.-]{0,127}", tag, re.ASCII) or tag == "local"):
        return None
    repo = canonical_repository(repo, tag)
    if not repo:
        return None
    if "/" not in repo:
        repo = "docker.io/library/" + repo
    elif not repo.startswith(("docker.io/", "ghcr.io/")):
        if "." in repo.split("/")[0] or repo.startswith(("localhost/", "local/")):
            return None
        repo = "docker.io/" + repo
    if repo.startswith("docker.io/") and repo.count("/") == 1:
        repo = "docker.io/library/" + repo[10:]
    parts = repo.split("/")[1:]
    if not 2 <= len(parts) <= 12 or not all(re.fullmatch(r"[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*", p) for p in parts):
        return None
    return repo, tag or ("" if at else "latest"), digest


def validate_services(services):
    require(len(services) <= 1024)
    for target, name in services.items():
        require(len(target.split("/")) == 2 and all(NAME.fullmatch(k) for k in target.split("/")))
        require(name == "" or NAME.fullmatch(name))


CRITICAL = re.compile(r"I/?O error|Buffer I/O|blk_update_request.*error|EXT4-fs.*(?:error|abort|read.only)|"
                      r"JBD2.*(?:error|abort|fail)|(?:abort(?:ing|ed)?|error|fail).*journal|journal.*(?:abort|error)|"
                      r"hostbyte=DID_(?:ERROR|TIME_OUT|NO_CONNECT|BAD_TARGET)|rejecting I/O|device offline|"
                      r"critical (?:medium|target) error", re.I)
USB = re.compile(r"uas_eh_|USB disconnect|reset SuperSpeed|reset high-speed USB|xhci_hcd.*(?:error|timeout)|"
                 r"device descriptor read.*error", re.I)


def mount_table():
    # Kernel metadata only. Avoid probing or reading the media disks themselves.
    rows = {}
    with Path("/proc/self/mountinfo").open() as source:
        for line in source:
            left, right = line.split(" - ", 1)
            fields = left.split()
            path = re.sub(r"\\([0-7]{3})", lambda x: chr(int(x[1], 8)), fields[4])
            superblock = right.split()
            options = set(fields[5].split(","))
            if "ro" in superblock[2].split(","):
                options.discard("rw")
                options.add("ro")
            rows[path] = fields[2], superblock[0], options
    require(rows)
    return rows


def check_mount(spec, rows):
    path, fstype, mode = spec["path"], spec["fstype"], spec.get("mode", "rw")
    uuid = spec.get("uuid", "")
    require(Path(path).is_absolute() and NAME.fullmatch(fstype) and mode in ("rw", "ro"))
    if path not in rows:
        return "missing"
    device, actual, options = rows[path]
    if actual != fstype:
        return "filesystem"
    if uuid:
        require(re.fullmatch(r"[a-zA-Z0-9-]{1,80}", uuid))
        try:
            info = (Path("/dev/disk/by-uuid") / uuid).stat()
            if not stat.S_ISBLK(info.st_mode) or device != f"{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}":
                return "uuid"
        except OSError:
            return "uuid"
    return "ok" if mode in options else "mode"


class Scan:
    def __init__(self, key, options, previous, stamp):
        self.key = key
        self.stamp = stamp
        self.old = previous
        self.new = {"since": stamp}
        self.events = []
        self.details = {}
        self.cleanup = options.get("auto_cleanup", True) is True
        self.fresh_for = max(300, int(options.get("minutes", 1)) * 120)
        self.include = set(options.get("include", []))
        self.exclude = set(options.get("exclude", []))

    def watches(self, *names):
        return not self.exclude.intersection(names) and (not self.include or bool(self.include.intersection(names)))

    def emit(self, name, title, body, kind="problem", priority=None, token=None):
        token = self.stamp if token is None else token
        event_id = hashlib.sha256(json.dumps([self.key, name, kind, token], sort_keys=True).encode()).hexdigest()
        self.events.append(dict(id=event_id, title=title, message=body, kind=kind,
                                priority=priority or (4 if kind == "problem" else 3)))

    def issue(self, name, failed, title, body, recovery, priority=4):
        old = self.old.get("issues", {}).get(name, False)
        if failed:
            self.new.setdefault("issues", {})[name] = failed
            if old != failed:
                self.emit(name, title, body, priority=priority)
        elif old:
            self.emit(name, recovery, "Die Prüfung ist wieder erfolgreich.", "recovery")

    def docker(self, data):
        now = self.stamp
        from retirement61 import Reconcile
        prev = dict(self.old.get("containers", {}))
        reconcile = Reconcile(self, data)
        inactive = reconcile.docker(data, prev)
        current = self.new["containers"] = {}
        rows, services = data["rows"], data["services"]
        known = {row["target"]: name for name, row in rows.items() if row["target"]}
        before = {row["target"]: name for name, row in prev.items() if row["target"]}
        available = set(rows) | set(known)
        events = {}
        for stamp, ident, name, action, code in data["events"]:
            events.setdefault((name, ident), {})[action] = (stamp, code)
        for name, row in rows.items():
            ident, target = row["id"], row["target"]
            old = prev.get(name) or (prev.get(before.get(target)) if target else None) or {}
            same = old if old.get("id") == ident else {}
            recent = events.pop((name, ident), {})
            if name in inactive or not self.watches(name, target):
                continue
            status, health = row["status"], row["health"]
            require(status in ("running", "created", "paused", "exited", "restarting", "dead", "removing"))
            require(health in ("", "starting", "unhealthy", "healthy"))
            recheck = name in self.recheck and (recent or not same or status != "created" or row["oom"] or row["exit"] or health)
            was_down = bool(old.get("down")) and not recheck
            oom = row["oom"] and not same.get("oom") or ("oom" in recent and not same.get("oom"))
            raised = same and row["restarts"] > same.get("count", 0)
            # Tdarr performs a clean stop/start. An OOM, restart or nonzero
            # death in this polling interval is always an independent failure.
            tdarr = bool(row.get("tdarr"))
            planned = bool(row.get("planned")) and not (tdarr and (set(recent)-{"unhealthy"} or raised))
            # Never double-count the same event when a bulk inspection just preceded our cursor.
            restart = raised or ("restart" in recent and not same.get("just_restarted") and not planned)
            checkpoint = dict(id=ident, target=target, count=row["restarts"], oom=row["oom"], expected=target in services,
                              persistent=row["persistent"], down=was_down)
            if same.get("managed62") or (reconcile.complete and reconcile.catalogue.declared(target)):
                checkpoint["managed62"] = True
            if row["oom"] or (status in ("exited", "dead") and row["exit"] != 0 and not planned) or (
                    old.get("fault61") and (status != "running" or health not in ("healthy", ""))) or (
                    not planned and (health == "unhealthy" or status in ("dead", "restarting", "paused"))):
                checkpoint["fault61"] = True
            if raised:
                checkpoint["just_restarted"] = True
            if row["persistent"]:
                current[name] = checkpoint
            if not row["persistent"]:
                if row["oom"] or (status in ("exited", "dead") and row["exit"] != 0):
                    current[name] = checkpoint
                    if not same.get("seen_error"):
                        body = "Docker meldet Speichermangel." if oom else "Exitcode " + str(row["exit"]) + "."
                        self.emit(name, "Hilfsauftrag fehlgeschlagen · " + name, body)
                    checkpoint["seen_error"] = True
                elif oom or restart or ("die" in recent and not planned):
                    self.emit(name, "Hilfsauftrag prüfen · " + name,
                              "Docker meldet Speichermangel." if oom else "Docker meldet eine Unterbrechung.")
                continue
            down = status != "running" or health == "unhealthy"
            if planned:
                checkpoint["planned"] = True
                checkpoint["grace"] = row.get("deadline", now + 90)
                if tdarr:
                    checkpoint["tdarr"] = True
            elif health == "starting" and status == "running" and "grace" in same:
                checkpoint["grace"] = same["grace"]
                down = bool(same.get("tdarr")) or now >= same["grace"]
            reason = []
            if oom:
                reason.append("Docker meldet Speichermangel (OOM).")
            if restart:
                reason.append("Docker meldet einen Neustart. Neustartzähler " + str(row["restarts"]) + ".")
            if not planned:
                if down:
                    checkpoint["down"] = True
                    if not was_down:
                        if health == "unhealthy" and status == "running":
                            reason.append("Der Docker-Healthcheck ist fehlgeschlagen.")
                        elif status == "running":
                            reason.append("Der Dienst ist nach der Wartungsfrist noch nicht bereit.")
                        else:
                            reason.append(f"Status {status}, Exitcode {row['exit']}.")
                elif was_down and health in ("healthy", "") and not reason:
                    checkpoint["down"] = False
                    self.emit(name, "Dienst wieder verfügbar · " + name,
                              "Docker meldet healthy." if health else
                              "Der Container läuft wieder. Für diesen Dienst ist kein Docker-Healthcheck definiert.",
                              "recovery")
                elif ("die" in recent and not was_down and not reason and not same.get("just_restarted")
                      and (not same.get("planned") or same.get("tdarr"))):
                    reason.append(f"Ein Prozess wurde mit Exitcode {recent['die'][1]} beendet.")
                elif ("unhealthy" in recent and (same or recheck) and not (reason or was_down or same.get("planned"))
                      and health == "healthy"):
                    reason.append("Healthcheck zwischen zwei Prüfungen fehlgeschlagen. Aktueller Status wieder healthy.")
            if reason:
                title = "Speichermangel" if oom else ("Container-Neustart" if restart else "Dienst prüfen")
                self.emit(name, title + " · " + name, " ".join(reason))

        removed = set()
        for (name, ident), recent in events.items():
            # A destroyed old instance cannot overwrite a replacement's state.
            old = prev.get(name, {})
            if not self.watches(name, old.get("target", "")) or old.get("seen_error") and old.get("id") == ident:
                continue
            if "oom" in recent and not (old.get("id") == ident and old.get("oom")):
                self.emit(name, "Speichermangel · " + name, "Docker meldet einen OOM-Vorfall.", token=recent["oom"][0])
                removed.add(name)
            elif ("die" in recent and name not in rows and (not old.get("down") or name in self.recheck)
                  and (not old.get("planned") or old.get("tdarr"))):
                self.emit(name, "Container beendet · " + name,
                          f"Exitcode {recent['die'][1]}. Der Container wurde bereits entfernt.", token=recent["die"][0])
                removed.add(name)

            elif name in self.recheck and name not in rows and ("unhealthy" in recent or "restart" in recent):
                self.emit(name, "Dienst prüfen · " + name,
                          "Nach erneuter Aktivität hat Docker einen Fehler oder Neustart gemeldet.")
                removed.add(name)

        # Verify absence on a second complete inventory. Do not mix in failed Docker queries.
        missing = {}
        for target, cname in services.items():
            label = cname or before.get(target) or target
            available.add(target)
            if target not in known and (not cname or cname not in rows):
                missing[label] = target
        for name, old in prev.items():
            if name in rows or not old["persistent"] or old["target"] in known:
                continue
            if old["target"] and (old["target"] in services or old.get("expected")):
                if old["target"] not in services and (data["pending"] or data["errors"]):
                    current[name] = old
                continue
            missing[name] = old["target"]
        for name, target in missing.items():
            available.add(name)
            old = prev.get(name) or prev.get(before.get(target)) or {}
            if not self.watches(name, target):
                continue
            state = current[name] = dict(old, id=old.get("id", ""), target=target, persistent=True,
                                         expected=target in services, missing=now,
                                         down=bool(old.get("down")) or name in removed)
            if name in removed or old.get("fault61") or any(key[0] == name for key in events):
                state["fault61"] = True
            if old.get("missing", now) < now and not state["down"]:
                state["down"] = True
                self.emit(name, "Dienst fehlt · " + name, "Zwei Docker-Abgleiche fanden keinen zugehörigen Container.")
        failures = self.old.get("issues", {})
        for project in set(data["errors"]) | {name[8:] for name in failures if name.startswith("compose/")}:
            if self.watches(project) and not data["pending"]:
                self.issue("compose/" + project, project in data["errors"], "Compose prüfen · " + project,
                           "Die Dienstdefinition konnte nicht ausgewertet werden.", "Compose wieder lesbar · " + project)
            elif data["pending"] and "compose/" + project in failures:
                self.new.setdefault("issues", {})["compose/" + project] = True
        self.issue("event-gap", data["gap"], "Docker-Ereignisse unvollständig",
                   "Der vollständige Verlauf ist nicht garantiert. Die Bestandsprüfung läuft weiter.",
                   "Docker-Ereignisse wieder im Prüfintervall")
        down = sum(bool(v.get("down")) for v in current.values())
        images = [image for image in data.get("images", []) if self.watches(image["name"], rows[image["name"]]["target"])]
        # Host snapshot includes stopped and short-lived containers. Never use
        # expected services (which may not exist yet) as inventory evidence.
        containers = {name: row["status"] for name, row in rows.items() if self.watches(name, row["target"])}
        local_ids = {name: key for name, key in data.get("local_ids", {}).items()
                     if name in containers and re.fullmatch(r"[a-f0-9]{64}", key)}
        if data.get("verified"):
            self.new["verified_at"] = self.stamp
        if "drydock" in data:
            proof = data["drydock"]
            require(proof["state"] in ("ready", "disabled", "unavailable"))
            self.details["drydock"] = dict(at=self.stamp, state=proof["state"],
                receipts={name: row for name, row in proof.get("receipts", {}).items() if name in containers})
        self.details.update(available=sorted(available), images=images, containers=containers, local_ids=local_ids,
                            images_unavailable=data.get("images_unavailable", False),
                            images_disabled=data.get("images_disabled", False),
                            summary=f"{len(rows)} Container, {down} aktuelle Probleme." +
                            (" Container-IDs gegengeprüft." if data.get("verified") else "") +
                            (" Drydock-Belege nicht lesbar." if data.get("drydock",{}).get("state")=="unavailable" else "") +
                            (" Image-Bestand nicht lesbar." if data.get("images_unavailable") else "") +
                            (" Compose-Bestand wird ergänzt." if data["pending"] else ""))
        if "dockge62" in data:
            snapshot = self.details["dockge62"] = reconcile.catalogue.summary()
            self.details["summary"] += (
                f" Dockge · {snapshot['projects']} Projekte geprüft, {snapshot['excluded']} ausgenommen."
                if snapshot["state"] == "ready" else " Dockge-Bestand unbestätigt, automatische Zuordnung pausiert.")

    def systemd(self, data):
        units = data["units"]
        from retirement61 import Reconcile
        previous = dict(self.old.get("units", {}))
        current = self.new["units"] = {}
        was_daemon = set(self.old.get("daemons", []))
        Reconcile(self, data).systemd(data, previous, was_daemon)
        daemons = set()
        for name in sorted(set(units) | set(previous)):
            if not self.watches(name):
                continue
            if name in data.get("muted", []):
                continue
            if name in self.new.get("candidates61", {}):
                current[name] = previous[name]
                daemons.add(name)
                continue
            state = units.get(name, "idle")
            require(state in ("failed", "idle", "running", "starting"))
            old = previous.get(name, "")
            daemon = name in was_daemon or old in ("running", "stopped")
            if state == "running" or daemon:
                daemons.add(name)
            if state == "starting":
                if old:
                    current[name] = old
                continue
            if state == "failed" or (state == "idle" and daemon):
                # Preserve actual failed state even for a formerly running
                # daemon. Reset-failed alone is not proof of recovery.
                current[name] = "failed" if state == "failed" else "stopped"
                if old not in ("failed", "stopped"):
                    self.emit(name, "Systemdienst prüfen · " + name, "Systemd meldet einen Fehler." if state == "failed"
                              else "Ein zuvor laufender Dienst wurde beendet.")
            else:
                if old in ("failed", "stopped"):
                    self.emit(name, "Systemdienst erholt · " + name, "Systemd meldet keinen Fehler mehr.", "recovery")
                if state == "running":
                    current[name] = "running"
        # A failed job can later appear merely stopped after reset-failed.
        # Neither state permits retirement without a verified recovery.
        unresolved = set(self.old.get("unresolved61", ())) | {n for n, state in previous.items() if state == "failed"}
        stale = sorted(n for n in unresolved if current.get(n) in ("failed", "stopped"))
        if stale:
            self.new["unresolved61"] = stale
        self.new["daemons"] = sorted(daemons)
        failed = sorted(name for name, state in units.items() if state == "failed")
        self.details.update(available=sorted(set(units) | set(current)),
                            summary=f"{len(units)} Einheiten, {sum(x != 'running' for x in current.values())} Probleme." +
                            (" Fehlerstatus gegengeprüft." if data.get("verified") else ""))
        self.new["failed"] = failed
        self.new["muted"] = sorted(set(data.get("muted", [])) & set(failed))
        if data.get("verified"):
            self.new["verified_at"] = self.stamp

    def updates(self, data):
        versions = data["versions"]
        available = set(data.get("installed", versions))
        if self.key == "debian":
            available.add("reboot-required")
            if self.watches("reboot-required"):
                self.issue("reboot-required", data["reboot"], "Debian benötigt einen Neustart",
                           "Das System fordert einen Neustart an.", "Kein Neustart mehr erforderlich")
            if data.get("apt_error"):
                self.new["versions"] = self.old.get("versions", {})
                self.details.update(available=sorted(available | set(self.new["versions"])),
                                    partial="Debian-Paketliste nicht lesbar. Letzter Stand bleibt erhalten.",
                                    summary="Neustart erforderlich." if data["reboot"] else "Kein Neustart erforderlich.")
                return
        new = self.new["versions"] = {}
        source = "Debian" if self.key == "debian" else "Nextcloud"
        for app, version in sorted(versions.items()):
            if self.watches(app):
                new[app] = version
                if self.old.get("versions", {}).get(app) != version:
                    installed = data.get("installed", {}).get(app)
                    self.emit(app, source + "-Update · " + app,
                              ("Installiert " + installed + ". " if installed else "") + "Neue Version " + version + ".",
                              "update", token=version)
        self.details.update(available=sorted(available), summary=f"{len(new)} verfügbare Updates." +
                            (" Neustart erforderlich." if data.get("reboot") else ""))

    def disk(self, data, options):
        minimum = options.get("minimum", 5)
        require(type(minimum) in (float, int) and 0 <= minimum <= 100 and 0 <= data["free"] <= data["total"]
                and data["total"] > 0)
        percent = data["free"] * 100 / data["total"]
        self.new.update(free=data["free"], total=data["total"], minimum=minimum)
        if self.watches("system"):
            self.issue("system", percent < minimum, "Wenig Platz auf dem Systemlaufwerk",
                       f"Nur {percent:.1f} % frei ({data['free']/2**30:.1f} GiB). Mindestwert {minimum} %.",
                       "Systemlaufwerk wieder ausreichend frei", 5)
        self.details.update(available=["system"],
                            summary=f"Systemlaufwerk · {percent:.1f} % frei · {data['free']/2**30:.1f} GiB.")

    def storage(self, data):
        conditions = {"missing": "nicht eingehängt", "filesystem": "falsches Dateisystem", "unknown": "nicht prüfbar",
                      "uuid": "falsches Gerät oder UUID nicht prüfbar", "mode": "unerwarteter Mountmodus", "ok": ""}
        for label, status in data["mounts"].items():
            if self.watches(label):
                self.issue(label, status if status != "ok" else False, "Speicherproblem · " + label,
                           "Mount ist " + conditions[status] + ".", "Mount wiederhergestellt · " + label, 5)
        self.new["mounts"] = {k:v for k,v in data["mounts"].items() if self.watches(k)}
        if self.watches("kernel"):
            error = data.get("journal_error", False)
            if error:
                self.new["since"] = self.old.get("since") or max(0, self.stamp - 300)
            self.issue("kernel", error or data["gap"], "Kernelprotokoll prüfen",
                       "Das Journal ist nicht lesbar oder das Zeitfenster unvollständig.",
                       "Kernelprotokoll wieder lesbar")
            critical, usb = data["critical"], data["usb"]
            self.new["last_critical_io_at"] = self.stamp if critical else self.old.get("last_critical_io_at", 0)
            self.new["last_usb_warning_at"] = self.stamp if usb else self.old.get("last_usb_warning_at", 0)
            last = self.old.get("notice", {})
            if (critical or usb) and (not last or self.stamp - last["at"] >= 300 or critical and not last["critical"]):
                self.emit("io", "Kernel-Speicherfehler" if critical else "USB-Ereignisse",
                          f"{critical} kritische Meldungen und {usb} USB-Warnungen. Details im lokalen Kernelprotokoll.",
                          priority=5 if critical else 4)
                last = {"at": self.stamp, "critical": bool(critical)}
            self.new["notice"] = last
        self.details.update(available=sorted(["kernel", *data["mounts"]]),
                            summary=f"{len(data['mounts'])} Mounts, {len(self.new.get('issues', {}))} Probleme.")


def poll(host, key, options, previous):
    """Retry pending probes later. Save the returned state and its events in the same transaction."""
    try:
        require(key in KEYS)
        previous = previous or {}
        request = {"op": "ntfy35", "key": key}
        if key in TIMED:
            request["since"] = previous.get("since", 0)
        reply = host(request)
        if reply.get("state") == "pending" and reply.get("deferred"):
            return previous, [], {"pending": True, "deferred": True, "retry_after": 60,
                                  "summary": "Wegen bestätigter Wartung zurückgestellt."}
        if reply.get("state") == "pending":
            return previous, [], {"pending": True, "summary": "Die Hostprüfung läuft."}
        require(reply.get("state") == "ready" and reply["key"] == key)
        stamp = reply["stamp"]
        require(type(stamp) is int and stamp >= previous.get("since", 0))
        if key in ("kopia", "sabnzbd"):
            from ntfy_apps35 import poll as poll_apps
            if key == "kopia":
                options = dict(options or {}, kopia_retire=previous.get("review61", {}))
            updated, events, details = poll_apps(key, options or {}, previous, reply["data"])
            return dict(updated, since=stamp), events, details
        scan = Scan(key, options or {}, previous, stamp)
        if key in ("nextcloud", "debian"):
            scan.updates(reply["data"])
        elif key == "disk":
            scan.disk(reply["data"], options or {})
        else:
            getattr(scan, key)(reply["data"])
        return scan.new, scan.events, scan.details
    except Exception:
        raise ValueError(FAILURE) from None
