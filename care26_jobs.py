"""Cleanuparr StatsService.GetJobV2StatsAsync + UpgradesTab adapted for scheduled
Books & Audio work. GPL-3.0, see third_party/care/cleanuparr/LICENSE. Counters
never contain file paths, secret material or exceptions from external services.
"""

from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import json
import sqlite3

import care24_rules as rules
from music_audio import digest, Review

scope = ContextVar("care26_scheduled", default=None)
JOBS = (
    "QueueCleaner",
    "MalwareBlocker",
    "DownloadCleaner",
    "BlacklistSynchronizer",
    "Seeker",
    "CustomFormatScoreSyncer",
)


@contextmanager
def scheduled(db, now):
    token = scope.set((db, now))
    try:
        yield
    finally:
        scope.reset(token)


@contextmanager
def track(*names):
    target = scope.get()
    error = None
    try:
        yield
    except Exception as exc:
        # Keep a non-sensitive error class, never the API response or URL.
        error = type(exc).__name__[:64]
        raise
    finally:
        if names and target is not None:
            db, now = target
            try:
                con = db.db
                con.execute(
                    "CREATE TABLE IF NOT EXISTS care26_runs(stamp INTEGER NOT NULL,kind TEXT NOT NULL,problem TEXT)"
                )
                con.execute(
                    "CREATE INDEX IF NOT EXISTS care26_time ON care26_runs(stamp)"
                )
                con.executemany(
                    "INSERT INTO care26_runs(stamp,kind,problem) VALUES (?,?,?)",
                    [(now, k, error) for k in names if k in JOBS],
                )
                con.execute(
                    "DELETE FROM care26_runs WHERE stamp<?", (now - 365 * 86400,)
                )
            except sqlite3.Error:
                # A failed statistics write must never replay a completed action.
                pass


def planned(c, last, now):
    """Estimate the next eligible start, with quiet hours, timezone and DST transitions."""
    if not c.get("enabled"):
        return None
    c = rules.DEFAULT | c
    expr = c["cron"]
    if not expr:
        start = max(now, last + c["minutes"] * 60)
        if not rules.quiet(c, start):
            return start
        start -= start % 60
        return next(
            (
                stamp
                for stamp in range(int(start), int(start) + 26 * 3600, 60)
                if not rules.quiet(c, stamp)
            ),
            None,
        )
    if rules.due(c, last, now):
        return now
    zone = ZoneInfo(c["zone"])
    first = datetime.fromtimestamp(now, zone)
    minute, hour, days, month, dow = expr.split()
    hours = [
        h
        for h in range(24)
        if rules.cron("* " + hour + " * * *", first.replace(hour=h))
    ]
    minutes = [
        m for m in range(60) if rules.cron(minute + " * * * *", first.replace(minute=m))
    ]
    hours = [h for h in hours if not rules.quiet(c, first.replace(hour=h).timestamp())]
    if not hours:
        return None
    for offset in range(370):
        day = first + timedelta(days=offset)
        if not rules.cron(" ".join(("*", "*", days, month, dow)), day):
            continue
        for h in hours:
            candidates = []
            for m in minutes:
                for fold in (0, 1):
                    candidate = day.replace(
                        hour=h, minute=m, second=0, microsecond=0, fold=fold
                    )
                    stamp = candidate.timestamp()
                    if (
                        stamp > max(last, now)
                        and datetime.fromtimestamp(stamp, zone) == candidate
                        and not rules.quiet(c, stamp)
                    ):
                        candidates.append(stamp)
            if candidates:
                return min(candidates)
    return None


def arr_jobs(cfg):
    names = ["QueueCleaner"]
    if cfg.get("client_filter") or cfg.get("mode", "off") != "off":
        names.append("MalwareBlocker")
    if cfg.get("search") or cfg.get("replace"):
        names.append("Seeker")
    if cfg.get("format") and cfg.get("search"):
        names.append("CustomFormatScoreSyncer")
    return names


def client_jobs(opts):
    names = ["DownloadCleaner"]
    if opts.get("mode", "off") != "off":
        names.append("MalwareBlocker")
    if opts.get("sync_list"):
        names.append("BlacklistSynchronizer")
    return names


def summary(con, start, end):
    import care24_stats as stats
    from care24_clients import STORE as torrents
    from care25_client import STORE as clients

    def get(name, default=None):
        value = con.execute("SELECT v FROM meta WHERE k=?", (name,)).fetchone()
        return json.loads(value[0]) if value else default

    counters = {
        name: dict(
            total=0,
            completed=0,
            failed=0,
            lastRunAt=None,
            lastRunError=None,
            lastRunStatus=None,
            nextRunAt=None,
        )
        for name in JOBS
    }
    if con.execute(
        "SELECT 1 FROM sqlite_master WHERE name='care26_runs' AND type='table'"
    ).fetchone():
        for name, total, failed in con.execute(
            "SELECT kind, COUNT(*), SUM(problem IS NOT NULL) FROM care26_runs WHERE stamp BETWEEN ? AND ? GROUP BY kind",
            (start, end),
        ):
            if name not in counters:
                continue
            t, error = con.execute(
                "SELECT stamp,problem FROM care26_runs WHERE kind=? AND stamp BETWEEN ? AND ? ORDER BY stamp DESC,rowid DESC LIMIT 1",
                (name, start, end),
            ).fetchone()
            counters[name].update(
                total=total,
                completed=total - failed,
                failed=failed,
                lastRunAt=stats.iso(t),
                lastRunStatus="Failed" if error else "Completed",
                lastRunError=error,
            )

    def next_time(options, slot, names):
        state = get(slot + (".test" if options.get("dry") else ".live"), {})
        if state.get("pending"):
            return
        try:
            at = planned(options, state.get("last", state.get("at", 0)), end)
        except (ValueError, TypeError, KeyError):
            return
        if at is None:
            return
        value = stats.iso(at)
        for k in names:
            old = counters[k]["nextRunAt"]
            if not old or value < old:
                counters[k]["nextRunAt"] = value

    blocked = set()
    ruleset = get(torrents, {})
    for name, cfg in get("clients", {}).items():
        key = digest([name, cfg])
        extras = get(clients + "." + key, {})
        if extras.get("paused"):
            blocked.add(name)
            continue
        if extras.get("enabled"):
            next_time(
                dict(extras, minutes=extras.get("schedule", 60)),
                clients + "." + key,
                ["DownloadCleaner"],
            )
        options = ruleset.get(key, {})
        if options:
            next_time(options, torrents + "." + key, client_jobs(options))
    for ident, cfg in get("care24.profiles", {}).items():
        if cfg.get("client_guard") not in blocked:
            next_time(cfg, "care24." + ident, arr_jobs(cfg))
    return dict(
        byType=counters,
        **{
            key: sum(row[key] for row in counters.values())
            for key in ("total", "completed", "failed")
        },
    )


def dashboard(db, now, p):
    hours = p.get("hours", 168)
    if type(hours) is not int or not 1 <= hours <= 8760:
        raise Review("Zeitraum prüfen")
    now = int(now)
    after = now - 3600 * hours
    jobs = summary(db.db, after, now)
    rows = []
    profiles = []
    for ident, cfg in db.get("care24.profiles", {}).items():
        state = db.get("care24." + ident + (".test" if cfg.get("dry") else ".live"), {})
        profiles.append(
            dict(
                id=ident,
                name=cfg["name"],
                service=cfg["service"],
                dry=cfg["dry"],
                enabled=cfg["enabled"],
                error=bool(state.get("error") or state.get("pending")),
                last=state.get("last"),
                counts=state.get("counts", {}),
            )
        )
        for r in state.get("improvements", []):
            if after <= r["at"] <= now and r["score"] > r["previous"]:
                rows.append(
                    dict(
                        r,
                        instance=ident,
                        name=cfg["name"],
                        type=rules.APPS[cfg["service"]][1],
                        dry=cfg["dry"],
                    )
                )
    sort = p.get("sort", "at")
    offset = p.get("offset", 0)
    term = p.get("q", "")
    if (
        sort
        not in (
            "at",
            "title",
            "profile",
            "previous",
            "score",
            "goal",
            "type",
            "name",
            "gain",
        )
        or type(offset) is not int
        or offset < 0
        or type(term) is not str
        or len(term) > 200
    ):
        raise Review("Sortierung, Seite oder Suchbegriff prüfen")
    for r in rows:
        r.update(gain=r["score"] - r["previous"])
    rows = [
        r
        for r in rows
        if (not p.get("instance") or r["instance"] == p["instance"])
        and (not p.get("type") or r["type"] == p["type"])
        and term.casefold()
        in (" ".join(str(r[k]) for k in ("title", "profile", "name"))).casefold()
    ]

    def order(r):
        x = r.get(sort)
        return x if type(x) in (float, int) else str(x or "").casefold()

    rows.sort(key=order, reverse=p.get("descending", True) is True)
    return dict(
        jobs=jobs,
        profiles=profiles,
        upgrades=rows[offset : offset + 50],
        total=len(rows),
        offset=offset,
    )
