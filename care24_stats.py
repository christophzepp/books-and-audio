"""Port of Cleanuparr's StatsV2Controller / StatsService using the local guard journal.
No live queries, no credentials or paths in the output.
"""

import pgmodules31
from collections import Counter
import datetime as dt
import sqlite3
import json

UTC = dt.timezone.utc
STRIKES = {"import", "download", "metadata", "stall", "speed", "filter"}
METRICS = {
    "removed": {"remove"},
    "recovered": {"recovered"},
    "strikesIssued": STRIKES,
    "malwareBlocked": {"malware"},
}


def iso(value):
    return (
        dt.datetime.fromtimestamp(value, UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
        if value
        else None
    )


def bucket_start(at, size):
    point = dt.datetime.fromtimestamp(at, UTC).replace(minute=0, second=0, microsecond=0)
    if size == "hour":
        return point
    point = point.replace(hour=0)
    if size == "day":
        return point
    if size == "week":
        return point - dt.timedelta(days=point.weekday())
    if size == "month":
        return point.replace(day=1)
    raise ValueError("Ungültiges Zeitraster.")


def timeline(rows, begin, end, metric, size):
    counts = Counter(
        bucket_start(row["at"], size)
        for row in rows
        if metric not in METRICS or row["event"] in METRICS[metric]
    )
    point = bucket_start(begin, size)
    items = []
    while point.timestamp() <= end:
        items.append({"date": iso(point.timestamp()), "count": counts[point]})
        if size == "month":
            point = (point + dt.timedelta(days=32)).replace(day=1)
        else:
            point += dt.timedelta(hours={"hour": 1, "day": 24, "week": 168}[size])
    return items


def capture(ops):
    from care24_clients import STORE
    from music_audio import digest

    path = ops.root / "music.sqlite"
    if not pgmodules31.present(path):
        return [], [], [], 0
    if not pgmodules31.present(path) or path.is_symlink():
        raise ValueError("Lokaler Speicher nicht verfügbar.")
    db = pgmodules31.open_db(path, read=True, timeout=2)
    try:
        db.execute("BEGIN")

        def get(name, default=None):
            row = db.execute("SELECT v FROM meta WHERE k=?", (name,)).fetchone()
            return json.loads(row[0]) if row else default

        clients, servers = [], []
        active = 0
        profiles = get("care24.profiles", {})
        for k, profile in profiles.items():
            state = get("care24." + k + (".test" if profile.get("dry") else ".live"), {})
            active += state.get("counts", {}).get("violations", 0)
            servers.append(health(k, profile["name"], profile.get("service"), state))
        sources = {
            digest([name, details]): (name, details["kind"]) for name, details in get("clients", {}).items()
        }
        for k, cfg in get(STORE, {}).items():
            if k not in sources:
                continue
            name, kind = sources[k]
            state = get(STORE + "." + k + (".test" if cfg.get("dry") else ".live"), {})
            clients.append(health(k[:10], name, kind, state))
        return get("care24.log", []), servers, clients, active
    finally:
        db.close()


def health(key, name, kind, state):
    return dict(
        id=key,
        name=name,
        type=kind,
        lastChecked=iso(state.get("last")),
        isHealthy=(not state.get("error") and not state.get("pending")) if state.get("last") else None,
        errorMessage="Prüfung offen" if state.get("error") or state.get("pending") else None,
    )


def summarize(ops, p, series=False):
    hours = max(1, min(8760, int(p.get("hours", 720 if series else 168))))
    include = str(p.get("includeDryRun", "false")).lower()
    if include not in ("true", "false"):
        raise ValueError("Testlaufoption prüfen.")
    now = ops.clock()
    start = now - hours * 3600
    logs, instances, clients, active = capture(ops)
    rows = [row for row in logs if start <= row["at"] <= now and (include == "true" or not row.get("dry"))]
    if series:
        return timeline(
            rows, start, now, p.get("metric", "events"), p.get("bucket", "hour" if hours <= 24 else "day")
        )
    counts = Counter(row["event"] for row in rows)
    strikes = {k: v for k, v in counts.items() if k in STRIKES}

    def group(events):
        reasons = Counter(row.get("reason") or row["event"] for row in rows if row["event"] in events)
        return dict(total=sum(reasons.values()), byReason=dict(reasons))

    jobs = Counter()
    grouped = {}
    with ops.transaction(False) as con:
        for record in con.execute(
            "SELECT peer,action,state,updated FROM jobs WHERE updated BETWEEN ? AND ? "
            "AND peer='music22' AND state IN ('error','done','unknown') ORDER BY updated",
            (start, now),
        ):
            op = record["action"]
            bucket = grouped.setdefault(op, dict(total=0, completed=0, failed=0))
            result = "completed" if record["state"] == "done" else "failed"
            bucket["total"] += 1
            bucket[result] += 1
            bucket.update(lastRunAt=iso(record["updated"]), lastRunStatus=result.capitalize())
            jobs[result] += 1
    # Separate scheduled execution from explicit UI submissions, including test runs.
    import care26_jobs
    store=ops.root/'music.sqlite'
    if pgmodules31.present(store) and not store.is_symlink():
        db=pgmodules31.open_db(store, read=True, timeout=2)
        try:
            db.execute("BEGIN")
            scheduled=care26_jobs.summary(db,start,now)
        finally:
            db.close()
    else:
        scheduled=dict(byType={},total=0,completed=0,failed=0)
    return dict(
        events=dict(total=len(rows), byType=dict(counts), bySeverity=dict(Counter(r["level"] for r in rows))),
        strikes=dict(
            total=sum(strikes.values()), byType=strikes, recovered=counts["recovered"], active=active
        ),
        removals=group({"remove"}),
        cleaned=group({"detach", "purge", "orphan","expire","move","blocked"}),
        searches=dict(
            **group({"search"}),
            completed=counts["cycle"],
            failed=counts["searchFailed"],
            grabbed=counts["grab"]+counts["grabbed"],
        ),
        jobs=scheduled,
        requests=dict(
            total=sum(jobs.values()), completed=jobs["completed"], failed=jobs["failed"], byType=grouped
        ),
        health=dict(downloadClients=clients, arrInstances=instances),
        coverage=dict(
            earliestRetained=iso(min((r["at"] for r in logs), default=None)),
            windowHours=hours,
            includeDryRun=include == "true",
        ),
    )
