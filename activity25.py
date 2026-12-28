"""Native Powarr system and imports dashboard. All reads are restricted to state databases."""

import pgmodules31
import contextlib
import json
import sqlite3
from collections import Counter
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import discovery24_queue as queue
import health24
import operations22
from music_audio import digest


def confirm(db, service, scope, entry, download, automatic):
    items = db.get(queue.STORE + service, {})
    matches = [
        r
        for r in items.values()
        if r["scope"] == scope and r.get("entry") == entry and r.get("download") == download
    ]
    if len(matches) == 1 and matches[0]["status"] in ("suggested", "orphan_pending", "closed_external", "resolve_failed"):
        matches[0].update(
            status="auto_resolved" if automatic else "accepted",
            verified=True,
            resolved=int(datetime.now(timezone.utc).timestamp()),
        )
        db.put(queue.STORE + service, items)


# Powarr backend/app/api/v1/imports.py, import_trends, using one fixed UTC snapshot.
def trends(rows, now, days):
    def _key(stamp):
        return datetime.fromtimestamp(stamp, timezone.utc).date().isoformat()

    new_map = Counter(_key(x["created"]) for x in rows)
    res_map = Counter(
        _key(x["resolved"])
        for x in rows
        if x.get("resolved") and x["status"] in ("auto_resolved", "accepted", "rejected", "orphaned")
    )
    labels, new_vals, res_vals = [], [], []
    for i in range(days - 1, -1, -1):
        day = (now - timedelta(days=i)).date().isoformat()
        labels.append(day)
        new_vals.append(int(new_map.get(day, 0)))
        res_vals.append(int(res_map.get(day, 0)))
    return {"days": days, "labels": labels, "new": new_vals, "resolved": res_vals}


@contextlib.contextmanager
def local(path):
    if path.is_symlink() or not pgmodules31.present(path):
        yield None
        return
    with contextlib.closing(pgmodules31.open_db(path, read=True, timeout=1)) as db:
        db.execute("BEGIN")
        yield db


def read_music(ops, data, now, days):
    since = (now - timedelta(days=days)).timestamp()
    with local(ops.root / "care22.sqlite") as profiles:
        scopes = (
            {k: digest(v) for k, v in profiles.execute("SELECT service,payload FROM profiles")}
            if profiles
            else {}
        )
        if profiles:
            for name, key in scopes.items():
                summary = profiles.execute(
                    "SELECT day,checked,flagged FROM series WHERE service=? AND signature=? ORDER BY day DESC LIMIT 1",
                    (name, key),
                ).fetchone()
                if summary:
                    data["libraries"][name] = dict(zip(("day", "checked", "flagged"), summary))
    with local(ops.root / "music.sqlite") as db:
        if not db:
            return

        def get(key, default):
            row = db.execute("SELECT v FROM meta WHERE k=?", (key,)).fetchone()
            return json.loads(row[0]) if row else default

        expected = digest(music22_config(get))
        data["recent"] = [
            dict(at=at, title=title or "", status=status)
            for at, title, status in db.execute(
                """SELECT updated,json_extract(data,'$.row.title'),status FROM jobs
            WHERE json_extract(data,'$.config')=? AND updated>=? ORDER BY updated DESC LIMIT 20""",
                (expected, since),
            )
        ]
        data["imports"] = dict(
            db.execute(
                "SELECT status,count(*) FROM jobs WHERE json_extract(data,'$.config')=? GROUP BY status",
                (expected,),
            )
        )
        for job in get("manualLog23", []):
            if job["stamp"] >= since and scopes.get(job["service"]) == job["scope"]:
                data["recent"].append(
                    dict(at=job["stamp"], title=job["title"], status=job["status"], service=job["service"])
                )
        data["recent"] = sorted(data["recent"], key=lambda x: -x["at"])[:30]
        jobs = get("audit24", {})
        for name, scope in scopes.items():
            items = get(queue.STORE + name, {})
            rows = [
                r
                for r in items.values()
                if r["scope"] == scope and max(r.get("resolved") or 0, r["seen"]) >= since
            ]
            if rows:
                cases = [
                    SimpleNamespace(
                        status=r["status"],
                        verified=bool(r.get("verified")),
                        raw_metadata=json.dumps({"trackedDownloadState": r.get("tracked")}),
                    )
                    for r in rows
                ]
                data["byService"][name] = dict(queue._group_stats(cases), trend=trends(rows, now, days))
            if jobs.get(name, {}).get("scope") == scope:
                data["calendar"].append(dict(id="Importprüfung · " + name, start=jobs[name].get("due")))
        for profile in get("care24.profiles", {}).values():
            if not profile.get("enabled"):
                continue
            import care24

            status = get(care24.key(profile), {})
            data["queues"].append(
                dict(
                    service=profile["name"],
                    last=status.get("last"),
                    counts=status.get("counts", {}),
                    error=bool(status.get("error")),
                )
            )


def music22_config(get):
    from music22 import DEFAULT

    return DEFAULT | get("config", {})


def overview(ops, p):
    days = p.get("days", 30)
    if type(days) != int or not 7 <= days <= 90:
        raise ValueError
    now = datetime.fromtimestamp(ops.clock(), timezone.utc)
    result = dict(
        byService={},
        queues=[],
        libraries={},
        recent=[],
        imports={},
        calendar=[],
        errors=[],
        at=now.timestamp(),
    )
    with ops.transaction(False) as con:
        result["jobs"] = dict(con.execute("SELECT state,count(*) FROM jobs GROUP BY state"))
        result["activity"] = [
            dict(x)
            for x in con.execute("""
            SELECT action,peer,state,updated,created FROM jobs
            ORDER BY state IN ('queued','running','unknown') DESC,updated DESC LIMIT 60""")
        ]
        result["workers"] = [
            dict(name=peer, updated=ops.get("heartbeat." + peer, {}, con).get("at"))
            for peer in operations22.MODULES
        ]
        result["memory"] = ops.get("processes", {}, con).get("memory", {})
    _, health = health24.report(ops, True)
    result["checks"] = [
        dict(name=k, state=x["status"], ms=x["duration"], text=x["description"])
        for k, x in health["entries"].items()
    ]
    try:
        read_music(ops, result, now, days)
    except (sqlite3.Error, OSError, TypeError, KeyError, ValueError):
        result["errors"].append("Musikdaten derzeit nicht vollständig lesbar.")
    return result


# Powarr /imports/events, adapted to the local, multi-process database journal.
# Stream only notifications. The normal authenticated API reloads current data.
import threading
import time

SLOTS = threading.BoundedSemaphore(6)
CYCLES = 15


def revision(ops):
    with local(ops.root / "music.sqlite") as db:
        if not db:
            return None
        seq = db.execute("SELECT max(rowid) FROM journal").fetchone()[0]
        versions = list(
            db.execute(
                "SELECT k,rowid FROM meta WHERE k IN ('manualLog23','audit24','care24.log') OR k LIKE 'queue24:%' ORDER BY k"
            )
        )
    return digest([seq, versions])


def stream(handler, session, token):
    from admin_web import WebError

    if not SLOTS.acquire(False):
        raise WebError(429, "Zu viele offene Anzeigen.")
    try:
        handler.send_response(200)
        for k, v in (
            ("Content-Type", "text/event-stream"),
            ("Cache-Control", "no-store"),
            ("Connection", "close"),
            ("X-Accel-Buffering", "no"),
            ("X-Content-Type-Options", "nosniff"),
        ):
            handler.send_header(k, v)
        handler.end_headers()
        handler.close_connection = True
        handler.wfile.write(b"retry: 2500\nevent: connected\ndata: {}\n\n")
        handler.wfile.flush()
        previous = handler.headers.get("Last-Event-ID", "")
        for i in range(CYCLES):
            if handler.server.auth.session(token) is not session:
                return
            current = revision(handler.server.operations)
            if current and current != previous:
                handler.wfile.write(("id: " + current + '\ndata: {"type":"imports"}\n\n').encode())
                previous = current
            else:
                handler.wfile.write(b": active\n\n")
            handler.wfile.flush()
            if i + 1 < CYCLES:
                time.sleep(2)
    except (OSError, ValueError, sqlite3.Error):
        handler.close_connection = True
    finally:
        SLOTS.release()
