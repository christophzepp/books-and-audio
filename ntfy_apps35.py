"""Opt-in host snapshots and ntfy transitions for Kopia and SABnzbd (standard library only).

Adapted from notify-apps.py:74–158. Host configuration and commands never come
from the web interface. Do not send paths, usernames, raw errors or access keys over IPC.
"""
from datetime import datetime, timezone
import hashlib
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import stat
import time
from urllib.parse import urlencode, urlsplit

FAILURE = "Anwendungsprüfung nicht verfügbar. Freigabe und Metadaten auf dem Host prüfen."
_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}\Z")
_ID = re.compile("[a-f0-9]{32}\\Z")
_EXTRA = re.compile(r"Quelle-[0-9a-f]{12}")
_TOKEN = re.compile(r"[0-9a-f]{64}")
_REVIEWED = "Geprüfter Altbestand"


def _ok(condition):
    if not condition:
        raise ValueError(FAILURE)


def _key(*values):
    return hashlib.sha256(json.dumps(values, separators=(",", ":")).encode()).hexdigest()[:32]


def _timestamp(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    _ok(dt.tzinfo is not None)
    return int(dt.timestamp())


def _file(name, limit, *, secret=False):
    """Descriptors relative to pinned directories, never a link or named pipe."""
    path = Path(name)
    _ok(type(name) is str and path.anchor == "/" and ".." not in path.parts and path.name)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open("/", flags | os.O_DIRECTORY)
    try:
        for directory in path.parts[1:-1]:
            child = os.open(directory, flags | os.O_DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = child
        file = os.open(path.name, flags, dir_fd=fd)
    finally:
        os.close(fd)
    with os.fdopen(file, "rb") as source:
        st = os.fstat(source.fileno())
        _ok(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and 0 < st.st_size <= limit
            and st.st_uid in (0, os.geteuid()) and not st.st_mode & (0o077 if secret else 0o022))
        data = source.read(limit + 1)
        _ok(len(data) == st.st_size and os.fstat(source.fileno()).st_ctime_ns == st.st_ctime_ns)
        return data


def _optional_json(cfg, field, expected=dict):
    if not cfg.get(field):
        return expected()
    try:
        result = json.loads(_file(cfg[field], 1024**2))
    except FileNotFoundError:
        return expected()
    _ok(type(result) is expected)
    return result


def _parent_start(cfg, run, now, state=None):
    if state is None:
        state = _optional_json(cfg, "running_file")
    if not state or not cfg.get("summary_sources"):
        return None
    start = _timestamp(state["started"])
    if not 0 <= now - start < 6 * 3600:
        return None
    pid, invocation = state.get("owner_pid"), state.get("invocation_id")
    unit = cfg.get("unit", "stacks-backup.service")
    _ok(type(pid) is int and pid > 0 and _ID.fullmatch(invocation)
        and _NAME.fullmatch(unit) and unit.endswith(".service"))
    try:
        fields = dict(line.split("=", 1) for line in run(["systemctl", "show", unit,
                      "--property=ActiveState,MainPID,InvocationID"], 5).splitlines() if "=" in line)
    except (OSError, ValueError):
        return None
    if (fields.get("ActiveState") in ("active", "activating") and fields.get("MainPID") == str(pid)
            and fields.get("InvocationID") == invocation):
        return start
    return None


def _count(value):
    _ok(type(value) is int and 0 <= value <= 2**53)
    return value


def _test_counterpart(path, end):
    """Only explicit trial exports with an identifiable production counterpart."""
    parts = Path(path)
    if not parts.is_absolute() or ".." in parts.parts or parts.as_posix() != path:
        return None
    if parts.parent.name == "_backup_exports" and re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9_.-]{0,80}-(?:acceptance(?:-[a-f0-9]{32})?|install-verification)",
            parts.name):
        return str(parts.parent.parent)
    if parts.name == "current" and parts.parent.parent.name == "document-apps":
        proof = re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,80}-(?:([0-9]{8})[a-z]?-proof|proof-([0-9]{8}))",
                             parts.parent.name)
        if proof:
            try:
                date = datetime.strptime(proof[1] or proof[2], "%Y%m%d").date()
            except ValueError:
                return None
            if abs((datetime.fromtimestamp(end, timezone.utc).date() - date).days) <= 1:
                return str(parts.parent.parent / "current")
    return None


def _snapshots(cfg, now, run):
    name = cfg.get("container", "kopia")
    protected = cfg.get("protected_summary") is True
    if protected:
        _ok(not any(cfg.get(k) for k in ("receipt_file", "running_file", "retired_file")))
    sources = cfg.get("sources", {})
    retired = cfg.get("retired", []) + _optional_json(cfg, "retired_file", list)
    summary = cfg.get("summary_sources", [])
    _ok(_NAME.fullmatch(name) and type(sources) is dict and len(sources) <= 100
        and len(set(sources.values())) == len(sources) and all(_NAME.fullmatch(v) for v in sources.values())
        and type(retired) is list and type(summary) is list)
    expected = {label for path, label in sources.items() if path not in retired and label not in retired}
    removed = {sources[path] for path in retired if path in sources}
    removed.update(value for value in retired if _NAME.fullmatch(value))
    receipts = _optional_json(cfg, "receipt_file")
    if protected:
        from ntfy_inputs35 import kopia_meta, digest
        retired_hashes, confirmed, running = kopia_meta(now)
        start = _parent_start(cfg, run, now, running)
        for path, label in sources.items():
            if digest(path) in retired_hashes:
                removed.add(label)
                expected.discard(label)
    else:
        start = _parent_start(cfg, run, now)
    raw = json.loads(run(["docker", "exec", name, "kopia", "snapshot", "list",
                          "--all", "--json", "--incomplete",
                          "--show-identical", "--manifest-id", "--no-retention"], 45))
    _ok(type(raw) is list)
    rows, aliases, latest = {}, {}, dict.fromkeys(expected, 0)
    extra_tokens, trials, monitored = {}, {}, set()
    for row in raw:
        src = row["source"]
        path = src["path"]
        _ok(type(path) is str and 0 < len(path) <= 4096)
        identity = f'{src.get("userName", "")}@{src.get("host", "")}:{path}'
        label = sources.get(identity) or sources.get(path)
        if not label and sources and cfg.get("discover_extra") is not True:
            continue
        label = label or "Quelle-" + _key(identity)[:12]
        if (path in retired or identity in retired or label in retired or
                protected and (digest(path) in retired_hashes or digest(identity) in retired_hashes)):
            removed.add(label)
            latest.pop(label, None)
            continue
        # The same path on two hosts must not satisfy a shared age check.
        _ok(aliases.setdefault(label, identity) == identity)
        if protected and label not in expected:
            extra_tokens[label] = [digest(path), digest(identity)]
        ref = row["id"]
        _ok(type(ref) is str and 0 < len(ref) <= 256)
        end = _timestamp(row["endTime"])
        _ok(0 < end <= now + 60)
        stats = row.get("stats", {})
        entry = row.get("rootEntry", row.get("entry", {}))
        _ok(type(stats) is dict and type(entry) is dict and type(entry.get("summ", {})) is dict)
        if protected:
            _ok("stats" in row and ("rootEntry" in row or "entry" in row))
        errors = _count(stats.get("errorCount", 0))
        ignored = _count(stats.get("ignoredErrorCount", 0))
        failed = _count((entry.get("summ") or {}).get("numFailed", 0))
        reason = row.get("incompleteReason")
        if protected and label not in expected:
            # Keep failures visible to the app even outside the 500-event window.
            if path in summary or identity in summary or label in summary or reason or errors or ignored or failed:
                monitored.add(label)
            parent = _test_counterpart(path, end)
            if parent and src.get("userName") and src.get("host"):
                trials[label] = f'{src["userName"]}@{src["host"]}:{parent}'
        if reason == "checkpoint" and not (errors or ignored or failed):
            continue
        bad = bool(reason or errors or ignored or failed)
        latest[label] = max(latest.get(label, 0), 0 if bad else end)
        state = ""
        if not bad:
            receipt = confirmed.get(digest(ref), 0) if protected else receipts.get(ref, {}).get("enqueued_at", 0)
            if receipt and 0 <= now - receipt < 7 * 86400:
                state = "reported"
            elif start and (path in summary or identity in summary) and start <= _timestamp(row["startTime"]) <= now:
                state = "pending"
        ident = _key(identity, ref)
        item = dict(id=ident, source=label, end=end, incomplete=bool(reason), errors=errors,
                    ignored=ignored, failed=failed, summary=state)
        _ok(rows.setdefault(ident, item) == item)
    _ok(len(latest) <= 100 and not set(latest).intersection(removed))
    ordered = sorted(rows.values(), key=lambda r: (r["end"], r["id"]), reverse=True)
    result = dict(stamp=now, latest=latest, rows=ordered[:500], limited=len(ordered) > 500,
                  retired=sorted(removed), configured=bool(sources) and cfg.get("discover_extra") is not True,
                  expected=sorted(expected))
    if protected and cfg.get("discover_extra") is True:
        # A retired source may no longer be present in snapshot list. Preserve
        # opaque proof across the disappearance without exposing any path.
        primary = {aliases.get(label) for label in expected}
        result.update(extra_tokens=extra_tokens, retired_tokens=sorted(retired_hashes),
                      test_exports=sorted(label for label, parent in trials.items() if parent in primary),
                      monitored_extra=sorted(monitored))
    return result


def _endpoint(cfg, run):
    if "url" in cfg:
        url = urlsplit(cfg["url"])
        _ok(url.scheme in ("http", "https") and url.hostname in ("127.0.0.1", "::1", "localhost")
            and url.username is None and not url.query and not url.fragment and url.port != 0
            and re.fullmatch(r"/(?:[a-zA-Z0-9_-]+/)*api/?", url.path))
        host = "127.0.0.1" if url.hostname == "localhost" else url.hostname
        return url.scheme, host, url.port, url.path
    container = cfg.get("container", "sabnzbd")
    port = cfg.get("port", 8080)
    _ok(_NAME.fullmatch(container) and type(port) is int and 0 < port <= 65535)
    # Only the running endpoint's address is needed. No Docker environment or
    # SAB configuration is ever read. Multiple networks require explicit selection.
    fmt = ("{{if .State.Running}}{{range $net,$node := .NetworkSettings.Networks}}"
           "{{$net}} {{$node.IPAddress}}{{println}}{{end}}{{end}}")
    report = run(["docker", "inspect", "--type", "container", "--format", fmt, container], 6)
    addresses = []
    for line in report.splitlines():
        bits = line.split()
        if len(bits) == 2 and cfg.get("network", bits[0]) == bits[0]:
            addresses.append(ipaddress.IPv4Address(bits[1]))
    _ok(len(addresses) == 1 and any(addresses[0] in ipaddress.ip_network(block)
         for block in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
    return "http", str(addresses[0]), port, "/api"


def _history(cfg, now, run):
    scheme, host, port, path = _endpoint(cfg, run)
    secret = _file(cfg["api_key_file"], 256, secret=True).decode("ascii").strip()
    _ok(re.fullmatch(r"[a-zA-Z0-9_-]{16,128}", secret))
    connection = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
    conn = connection(host, port, timeout=8)
    try:
        body = urlencode(dict(mode="history", output="json", start=0, limit=200, apikey=secret))
        conn.request("POST", path, body=body, headers={"Content-Type": "application/x-www-form-urlencoded",
                                                     "Accept": "application/json", "Connection": "close"})
        with conn.getresponse() as reply:
            _ok(reply.status == 200)
            raw = bytearray()
            deadline = time.monotonic() + 15
            while True:
                block = reply.read1(65536)
                if not block:
                    break
                raw.extend(block)
                _ok(len(raw) <= 4 * 1024**2 and time.monotonic() <= deadline)
            payload = json.loads(raw)
    finally:
        conn.close()
    _ok(type(payload) is dict and not payload.get("error"))
    slots = payload["history"]["slots"]
    _ok(type(slots) is list and len(slots) <= 200)
    rows = {}
    for item in slots:
        ident = item["nzo_id"]
        _ok(type(ident) is str and 0 < len(ident) <= 256 and type(item["status"]) is str and item["status"])
        code = _key("sabnzbd", ident)
        status = item["status"] if item["status"] in ("Completed", "Failed") else "running"
        category = item.get("category") or item.get("cat") or "default"
        if not _NAME.fullmatch(category) or secret.lower() in category.lower():
            category = "Kategorie-" + _key(category)[:10]
        title = item.get("name", "")
        if not (cfg.get("include_names") is True and type(title) is str
                and re.fullmatch(r"[\w .()+-]{1,120}", title) and secret.lower() not in title.lower()):
            title = ""
        end = _count(int(item.get("completed") or 0))
        _ok(end <= now + 60)
        job = dict(id=code, status=status, category=category, name=title, end=end)
        _ok(rows.setdefault(code, job) == job)
    return dict(stamp=now, rows=list(rows.values()), limited=len(slots) == 200)


def host_snapshot(key, cfg, since, now, run=None):
    """Called only by the explicitly enabled host observer, never with app-supplied configuration."""
    try:
        _ok(type(cfg) is dict and type(since) is int and type(now) is int and 0 <= since <= now)
        if run is None:
            from ntfy_host35 import bounded
            run = bounded
        if key == "kopia":
            return _snapshots(cfg, now, run)
        _ok(key == "sabnzbd")
        if cfg.get("container_history") is True:
            from ntfy_inputs35 import local_sab
            return local_sab(cfg, now, run)
        return _history(cfg, now, run)
    except Exception:
        raise ValueError(FAILURE) from None



def _event(key, identity, title, message, kind):
    return dict(id=hashlib.sha256(json.dumps([key, identity, kind]).encode()).hexdigest(),
                title=title, message=message, kind=kind, priority=4 if kind == "problem" else 3)


def _utc(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%d.%m.%Y %H:%M UTC")


def _watch(name, options):
    return (not options.get("include") or name in options["include"]) and name not in options.get("exclude", [])


def _clean_snapshot(row):
    return (row.get("incomplete") is False
            and all(type(row.get(k)) is int and row[k] == 0 for k in ("errors", "ignored", "failed")))


def _current_primary(rows, last, now, limit):
    if not last or not 0 <= now - last <= limit:
        return False
    latest = [row for row in rows if row["end"] >= last]
    return bool(latest) and all(row["end"] == last and _clean_snapshot(row)
                                and row.get("summary") in ("", "reported") for row in latest)


def _changed_source(previous, name, pair, old, last, entries):
    earlier = previous.get("extra_tokens", {}).get(name)
    observed = previous.get("latest", {}).get(name)
    if old:
        if entries.keys() - set(old["ids"]) or (pair and old["token"] != pair[1]):
            return True
        observed = old["last"]
    if (pair and earlier and pair != earlier) or (observed and last is not None and last != observed):
        return True
    # Even explicitly reviewed batches are limited to one short historic run.
    return len(entries) > 5 or any(not _clean_snapshot(row) or row.get("summary") != ""
                                   or not last or not 0 <= last - row["end"] < 86400
                                   for row in entries.values())


def _historical_backups(options, previous, data, groups, labels, edge):
    """Retire only an exact, inactive observation. Never issue commands or change a host policy."""
    now, latest = data["stamp"], data["latest"]
    expected = set(data.get("expected", ()))
    limit = options.get("minimum", 48) * 3600
    tokens = data.get("extra_tokens", {})
    protected = (data["configured"] is False and type(data.get("extra_tokens")) is dict
                 and type(data.get("retired_tokens")) is list
                 and all(_TOKEN.fullmatch(value) for value in data["retired_tokens"]))
    enabled = options.get("auto_cleanup", True) is True and not options.get("include")
    prior = previous.get("retired_backups", {})
    reviewed = options.get("kopia_retire", {})
    review = dict(previous.get("review61", {}))
    guard = set(previous.get("protected_extras", ())) | set(previous.get("expected", ()))
    guard.update(data.get("monitored_extra", ()))
    multiple = set(previous.get("multiple_backups", ()))
    extras = labels - expected
    retired = {}

    # Older protected observers already supplied both token fields. No inference
    # from age, number of sources, shared times or anonymous labels alone.
    complete = (protected and data["limited"] is False and now > previous.get("since", 0)
                and not (data.get("gap") or data.get("errors") or data.get("pending")))
    healthy = complete and expected and all(
        _current_primary(groups.get(name, {}).values(), latest.get(name), now, limit) for name in expected)
    for name in sorted(extras):
        if not _EXTRA.fullmatch(name):
            continue
        last = latest.get(name)
        entries = groups.get(name, {})
        old = prior.get(name)
        pair = tokens.get(name)
        if not (type(pair) is list and len(pair) == 2 and
                all(type(token) is str and _TOKEN.fullmatch(token) for token in pair)):
            pair = None
        # A new attempt, including a failed one that leaves 'latest' unchanged,
        # restores monitoring. Do not lose that evidence when retention prunes rows.
        if _changed_source(previous, name, pair, old, last, entries):
            guard.add(name)
        if len(entries) > 1:
            multiple.add(name)
        if name in guard or ((complete or last is not None) and last != review.get(name)):
            review.pop(name, None)
        if name in guard or not _watch(name, options):
            continue
        # A legacy observer with a truncated history has no independent failure
        # flags. Resume if the visible window cannot rule out a later attempt.
        unverified = (old and data["limited"] and type(data.get("monitored_extra")) is not list
                      and (not edge or edge >= old["last"]))
        if not enabled or unverified:
            if old and old["reason"] == _REVIEWED:
                review[name] = old["last"]
            continue
        if not protected or (last is not None and not pair):
            continue
        if old:
            # An unrelated outage or a truncated event window must not create
            # another batch of warnings for already verified historical entries.
            retired[name] = old
            continue
        if (not healthy or not last or now - last < 14 * 86400 or now - last <= limit
                or not any(row["end"] == last for row in entries.values())):
            continue
        if type(reviewed.get(name)) is int and reviewed[name] == last:
            reason = _REVIEWED
        elif name not in multiple and name in data.get("test_exports", ()):
            reason = "Einmaliger Testexport"
        else:
            continue
        retired[name] = dict(name=name, last=last, at=now, reason=reason,
                             ids=sorted(entries), token=pair[1])
    remaining = {name: at for name, at in review.items() if name in extras and name not in retired}
    return dict(retired_backups=retired, protected_extras=sorted(guard & extras),
                multiple_backups=sorted(multiple & extras),
                **({"review61": remaining} if remaining else {}))


def _report_backups(options, previous, data):
    now, latest = data["stamp"], data["latest"]
    minimum = options.get("minimum", 48)
    _ok(type(minimum) is int and 1 <= minimum <= 720 and len(latest) <= 100 and len(data["rows"]) <= 500)
    _ok(all(_count(end) <= now + 60 for end in latest.values()))
    retired = set(data["retired"])
    labels = set(latest)
    tokens = {**previous.get("extra_tokens", {}), **data.get("extra_tokens", {})}
    retired_tokens = set(data.get("retired_tokens", []))
    for label, fingerprints in tokens.items():
        if retired_tokens.intersection(fingerprints) and label not in labels:
            retired.add(label)
    if not data["configured"]:
        labels.update(previous.get("known", []))
        labels.update(previous.get("retired_backups", {}))
    labels.difference_update(retired)
    _ok(len(labels) <= 200 and all(_NAME.fullmatch(label) for label in labels))
    groups, rows = {}, {}
    for row in data["rows"]:
        key, label, end = row["id"], row["source"], row["end"]
        _ok(_ID.fullmatch(key) and label in latest and 0 < _count(end) <= now + 60)
        _ok(rows.setdefault(key, row) == row)
        groups.setdefault(label, {})[key] = row
    edge = min((row["end"] for row in rows.values()), default=0) if data["limited"] else 0
    history = _historical_backups(options, previous, data, groups, labels, edge)
    archived = history["retired_backups"]
    labels.difference_update(archived)
    old_seen, old_pending = set(previous.get("seen", [])), set(previous.get("pending", []))
    old_issues = set(previous.get("issues", [])) - archived.keys()
    issues, events, pending, seen = [], [], [], []
    for row in rows.values():
        key, label, end = row["id"], row["source"], row["end"]
        fresh = (previous and label not in archived and key not in old_seen and _watch(label, options)
                 and (key in old_pending or end >= previous.get("edge", 0)))
        if fresh and row["summary"] == "pending":
            pending.append(key)
            continue
        seen.append(key)
        if not fresh or row["summary"] == "reported":
            continue
        errors, ignored, failed = (_count(row[k]) for k in ("errors", "ignored", "failed"))
        bad = bool(row["incomplete"] or errors or ignored or failed)
        if not bad and label in old_issues and latest[label] == end and now - end <= minimum * 3600:
            continue  # The recovery below already reports this successful backup.
        state = "fehlerhaft" if bad else "abgeschlossen"
        body = f"{label} · Ende {_utc(end)}"
        if bad:
            body += f"\n{errors} Fehler, {ignored} ignorierte Fehler, {failed} fehlgeschlagene Einträge."
            if row["incomplete"]:
                body += " Sicherung unvollständig."
        events.append(_event("kopia", key, "Kopia · Sicherung " + state,
                             body, "problem" if bad else "success"))
    for label in sorted(labels | old_issues):
        if not _watch(label, options):
            continue
        last = latest.get(label, 0)
        if label not in labels:
            if label in old_issues:
                events.append(_event("kopia", [label,now], "Kopia · Quelle aus Überwachung entfernt",
                                     label + " wird nicht mehr geprüft.", "recovery"))
        elif not last or now - last > minimum * 3600:
            issues.append(label)
            if label not in old_issues:
                detail = ("Letzte vollständige Sicherung am " + _utc(last) + "."
                          if last else "Keine erfolgreiche Sicherung im aktuellen Bestand.")
                events.append(_event("kopia", [label,now], "Kopia · Sicherungsalter prüfen",
                                     f"{label} · Höchstalter {minimum} Stunden. {detail}", "problem"))
        elif label in old_issues:
            events.append(_event("kopia", [label,now], "Kopia · Sicherung wieder aktuell",
                                 label + " · Ende " + _utc(last), "recovery"))
    # Empty auto-discovery is itself a problem, even before a first source is known.
    empty = not (labels or retired or data["configured"] or options.get("include"))
    if empty != previous.get("empty", False):
        events.append(_event("kopia", ["inventory",now], "Kopia · Sicherungsbestand",
                             "Keine Sicherungen gefunden." if empty else "Der Sicherungsbestand ist wieder verfügbar.",
                             "problem" if empty else "recovery"))
    current = dict(since=now, known=sorted(labels), issues=issues, empty=empty, pending=pending,
                   seen=list(dict.fromkeys(seen + previous.get("seen", [])))[:1000], edge=edge)
    current.update(history)
    current["extra_tokens"] = {name: values for name, values in tokens.items() if name in labels or name in archived}
    checked = {label for label in labels if _watch(label, options)}
    primary = checked.intersection(data.get("expected", []))
    extra = checked - primary
    current["expected"] = sorted(primary)
    current["latest"] = {name:latest.get(name, 0) for name in sorted(checked)}
    summary = f"{len(checked)} Quellen geprüft. {len(issues) + int(empty)} Alterswarnungen."
    if primary and extra:
        summary += (f" {len(primary)} festgelegt ({len(primary.intersection(issues))} überfällig),"
                    f" {len(extra)} zusätzlich erkannt ({len(extra.intersection(issues))} überfällig).")
    if data["limited"]:
        summary += " Ereignisse der jüngsten 500 Sicherungen."
    if archived:
        noun = "historische Quelle" if len(archived) == 1 else "historische Quellen"
        summary += f" {len(archived)} {noun} aus der Überwachung genommen."
    sources = [dict(name=name, expected=name in primary, last=current["latest"][name],
                    overdue=name in issues) for name in sorted(checked, key=lambda x:(x not in primary,x))]
    audit = [{key: item[key] for key in ("name", "last", "at", "reason")} for item in archived.values()]
    return current, events, dict(available=sorted(labels), summary=summary, backups=sources, retired_backups=audit)


def _report_jobs(options, previous, data):
    now, rows = data["stamp"], data["rows"]
    _ok(len(rows) <= 200)
    old = previous.get("jobs", {})
    jobs, events, categories = {}, [], set()
    for row in rows:
        ident, status, category = row["id"], row["status"], row["category"]
        _ok(_ID.fullmatch(ident) and _NAME.fullmatch(category) and ident not in jobs
            and status in ("Completed","Failed","running") and _count(row["end"]) <= now + 60)
        categories.add(category)
        before, revision = old.get(ident, ["",0])
        if status != before:
            revision += 1
        jobs[ident] = [status, revision]
        if (not previous or not _watch(category, options) or status in ("running", before)
                or not before and 0 < row["end"] < previous.get("edge", 0)):
            continue
        title = "SABnzbd · Download " + ("fertig" if status == "Completed" else "fehlgeschlagen")
        who = row["name"] or "Auftrag " + ident[:10]
        body = who + " · " + category
        if status == "Failed" and row.get("reason"):
            from ntfy_inputs35 import safe_caption
            _ok(safe_caption(row["reason"], 280))
            body += "\n" + row["reason"]
        if row["end"]:
            body += "\n" + _utc(row["end"])
        kind = ("problem" if status == "Failed" else
                "recovery" if before == "Failed" else "success")
        events.append(_event("sabnzbd", [ident,status,revision], title, body, kind))
    gap = bool(data["limited"] and old and not old.keys() & jobs.keys())
    if gap and not previous.get("gap"):
        events.insert(0, _event("sabnzbd", ["gap", now], "SABnzbd · Verlauf prüfen",
            "Keine Überschneidung mit dem letzten Abruf. Ältere Abschlüsse könnten fehlen.", "problem"))
    for ident, record in old.items():
        if len(jobs) >= 600:
            break
        jobs.setdefault(ident, record)
    edge = min((r["end"] for r in rows if r["end"]), default=0) if data["limited"] else 0
    summary = f"{len(rows)} Aufträge im Verlauf. {len(events)} neue Statusmeldungen."
    if data["limited"]:
        summary += " Die letzten 200 Aufträge werden geprüft."
    if gap:
        summary += " Keine Überschneidung mit dem letzten Abruf."
    return dict(since=now, jobs=jobs, edge=edge, gap=gap), events, dict(summary=summary,available=sorted(categories))


def poll(key, options, previous, rows):
    """Pure state transition. The caller persists the new cursor together with its events."""
    try:
        _ok(key in ("kopia","sabnzbd") and type(rows["stamp"]) is int and rows["stamp"] >= previous.get("since",0))
        transition = _report_backups if key == "kopia" else _report_jobs
        new, events, details = transition(options, previous, rows)
        # Keep critical failures at the front. A burst must not overflow the outbox.
        if len(events) > 20:
            events.sort(key=lambda event: -event["priority"])
            overflow = events[19:]
            failed = sum(event["kind"] == "problem" for event in overflow)
            label = "Kopia" if key == "kopia" else "SABnzbd"
            extra = _event(key, [e["id"] for e in overflow], label + " · Weitere Meldungen",
                           f"{len(overflow)} weitere Statusänderungen, davon {failed} mit Fehler.",
                           "problem" if failed else "success")
            events = events[:19] + [extra]
        return new, events, details
    except Exception:
        raise ValueError(FAILURE) from None

