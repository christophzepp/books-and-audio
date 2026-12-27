"""Based on Cleanuparr.Api/Controllers/HealthController.cs. No media probes."""

import importlib
import os
import shutil
import sqlite3
import time
from care24_stats import capture, iso
from operations22 import MODULES, service_processes


def report(ops, detailed=False):
    started = time.perf_counter()
    now = ops.clock()
    entries = {}

    def check(name, run, role="readiness"):
        start = time.perf_counter()
        try:
            ok, description, data = run()
        except (OSError, ValueError, TypeError, KeyError, AttributeError, sqlite3.Error):
            ok, description, data = False, "Prüfung nicht möglich", {}
        entries[name] = dict(
            status="healthy" if ok else "unhealthy",
            description=description,
            duration=round((time.perf_counter() - start) * 1000, 2),
            tags=[role],
            data=data,
        )

    def database():
        with ops.transaction(False) as con:
            con.execute("SELECT seq FROM journal ORDER BY seq DESC LIMIT 1").fetchone()
            version = con.execute("PRAGMA user_version").fetchone()[0]
        return version <= 1, "Auftragsdatenbank", dict(version=version,backend="PostgreSQL" if getattr(ops,'pg_id',None) else "SQLite")

    def storage():
        if ops.root.is_symlink() or ops.db.is_symlink():
            return False, "Ungültiges Zustandsverzeichnis", {}
        free = shutil.disk_usage(ops.root).free
        threshold = int(os.environ.get("BA_HEALTH_FREE_MIB", "64"))
        if not 1 <= threshold <= 1048576:
            raise ValueError
        ok = (
            free >= threshold * 1024**2
            and os.access(ops.root, os.W_OK | os.R_OK | os.X_OK)
            and (bool(getattr(ops,'pg_id',None)) or os.access(ops.db, os.W_OK | os.R_OK))
        )
        return ok, "Lokaler Zustandsspeicher", dict(freeMiB=free // 1048576, minimumMiB=threshold)

    def workers():
        with ops.transaction(False) as con:
            p = ops.get("processes", {}, con)
            optional = service_processes()
            required={"sync",*MODULES,*optional}
            if os.environ.get('BA_HEADLESS')!='1':required.add('web')
            missing = sorted(required - set(p.get("live", [])))
            stale = []
            for name in MODULES:
                beat = ops.get("heartbeat." + name, {}, con)
                if (
                    not beat.get("pid")
                    or beat["pid"] != p.get("pids", {}).get(name)
                    or not 0 <= now - beat.get("at", 0) < 900
                ):
                    stale.append(name)
        for name in optional:
            if name not in missing and not importlib.import_module(name).healthy(ops, p.get("pids", {}).get(name)):
                stale.append(name)
        return (
            not missing and not stale and 0 <= now - p.get("at", 0) <= 60,
            "Dienste und letzte Rückmeldungen",
            dict(missing=missing, stale=stale),
        )

    def clients():
        _, apps, clients, _ = capture(ops)
        return (
            not any(x["isHealthy"] is False for x in apps + clients),
            "Letzte lokale Dienstprüfungen",
            dict(downloadClients=clients, arrInstances=apps),
        )

    check("database", database)
    check("filesystem", storage)
    check("processes", workers)
    if detailed:
        check("connections", clients, "monitoring")
    ok = all(row["status"] == "healthy" for row in entries.values())
    result = dict(status="ready" if ok else "not_ready", timestamp=iso(now))
    if detailed:
        result.update(
            status="healthy" if ok else "unhealthy",
            entries=entries,
            totalDuration=round((time.perf_counter() - started) * 1000, 2),
        )
    return (200 if ok else 503), result
