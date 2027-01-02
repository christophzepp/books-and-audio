"""Host-managed media forecast and revision-checked additional dependencies."""
import contextlib
import datetime as dt
import json
import os
import stat
import tempfile

import managed40
import media_plan36
import night65_host as native
from operations22 import digest

CAUSE = {
    "storage": "Kopia, Speicherwartung oder Zustandssperre. Freigabe und Sicherungsbeleg prüfen.",
    "budget": "Zeitgrenze erreicht. Laufzeiten und Startreserven der vorherigen Schritte prüfen.",
    "playback": "Wiedergabe aktiv oder nicht sicher auszuschließen. Sitzungen und Erreichbarkeit prüfen.",
    "dependency": "Voraussetzung ohne Erfolgsbeleg",
    "native": "Der Dienst plant eine eigene Ordnerprüfung. Den zugehörigen Befehlsbeleg prüfen.",
    "external": "Dienst belegt. Externe Suche oder laufende Aufträge prüfen.",
    "operator": "Manueller Stopp. Dienst vor dem nächsten Lauf prüfen.",
    "provider": "Anbieter gedrosselt. Sperrfrist und Anbieterstatus prüfen.",
    "receipt": "Abschlussbeleg fehlt oder ist widersprüchlich. Dienstverlauf abgleichen.",
    "instance": "Dienst gestoppt oder Instanz gewechselt. Neustarts und Auftragsverlauf prüfen.",
    "transport": "Dienst nicht erreichbar oder Zugriff abgelehnt. Verbindung und Zugang prüfen.",
    "unknown": "Ursache offen. Dienstprotokoll und Auftragsbeleg prüfen.",
}


@contextlib.contextmanager
def control():
    fd = os.open(managed40.REQUEST.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        native.check(info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == 0o700)
        yield fd, native.read_edges(fd, os.geteuid())
    finally:
        os.close(fd)


def save(ctx, cfg, payload):
    from maintenance22 import _plan40_lock, host
    if (not managed40.selected() or cfg["mode"] != "active" or cfg["zone"] != "Europe/Berlin"
            or set(payload) != {"revision", "version", "edges"}):
        raise ValueError("Für dieses Profil sind zusätzliche Abhängigkeiten nicht verfügbar.")
    graph = native.edges(payload["edges"])
    ops = ctx["ops"]
    snapshot = ctx.get("host", host)({"op": "status"})
    with _plan40_lock(), control() as (fd, previous):
        if (payload["revision"] != digest(ops.get("schedule")) or payload["version"] != digest(previous)):
            raise ValueError("Der Zeitplan hat sich geändert. Bitte neu laden.")
        if not (managed40.read(ops.clock(), cfg)["ready"] and current(snapshot, ops.clock())):
            raise ValueError("Die Rückmeldung der Nachtplanung fehlt. Bitte neu laden.")
        with tempfile.NamedTemporaryFile(dir=managed40.REQUEST.parent, delete=False) as out:
            try:
                out.write(json.dumps(dict(schema=1, edges=graph), sort_keys=True).encode())
                out.flush()
                os.fchmod(out.fileno(), 0o600)
                os.fsync(out.fileno())
                os.replace(out.name, "night65.json", dst_dir_fd=fd)
                os.fsync(fd)
            finally:
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(out.name)
    return dict(ok=True)


def current(snap, now):
    return (snap.get("resources40") is True and type(snap.get("timestamp")) in (float, int)
            and 0 <= now - snap["timestamp"] <= 60 and type(snap.get("night65")) is dict
            and type(snap["night65"].get("stats")) is dict and type(snap["night65"].get("phases")) is dict)


def forecast(now, report, graph):
    """Project the 25 serial phases, using Berlin wall clocks and absolute durations."""
    local = dt.datetime.fromtimestamp(now, native.ZONE)
    day = local.date() - dt.timedelta(days=int(local.hour < 12))
    def at(value):
        clock = dt.time.fromisoformat(value)
        return dt.datetime.combine(day + dt.timedelta(days=int(clock.hour < 12)), clock, native.ZONE).timestamp()
    if now >= at("03:30"):
        day += dt.timedelta(days=1)
    start, deadline, backup = at("22:00"), at("03:30"), at("01:30")
    same = start <= report["started"] <= now < deadline
    applied = report.get("applied")
    pending = applied != graph
    if same and applied is not None:
        graph = native.edges(applied)
    tasks = {t["id"]: t for t in media_plan36.preset()["tasks"]}
    rows, risks = [], []
    cursor = max(start, now)
    open_count = 0
    missing = set()
    stopped = same and any(x.get("state") in ("blocked", "uncertain") for x in report["phases"].values())
    for name in native.ORDER:
        task = tasks[name]
        params = task["params"]
        stats = report["stats"].get(name, {})
        seconds = stats.get("seconds", task["duration"] * 60)
        reserve = native.reserve(name, report["stats"], params["min_start_minutes"] * 60, task["duration"])
        latest = at(params["latest_dispatch"]) - reserve
        end = at(params["finish_by"])
        observed = report["phases"].get(name, {})
        state = observed.get("state")
        problem = observed and state not in ("running", "verified")
        if same and problem:
            missing.add(name)
        cause = CAUSE.get(observed.get("cause"), CAUSE["unknown"]) if problem else ""
        if cause and observed.get("missing"):
            cause += " · " + ", ".join(observed["missing"])
        duration = observed.get("finished", 0) - observed.get("started", 0) if "started" in observed else 0
        row = dict(id=name, seconds=seconds, samples=stats.get("n", 0), latest=latest,
                   result=state, cause=cause, retried=observed.get("retried") is True,
                   elapsed=max(0, round(duration)), risk=False)
        rows.append(row)
        if same and state and state != "running":
            if problem:
                risks.append(name)
            continue
        if stopped:
            continue
        if same and any(a in missing and b == name for a, b in graph):
            missing.add(name)
            row["risk"] = True
            risks.append(name)
            continue
        open_count += 1
        running = same and state == "running" and observed.get("started")
        begin = running or cursor
        finish = max(cursor + 1, begin + seconds)
        if (not running and begin >= latest) or finish > end:
            row["risk"] = True
            risks.append(name)
        row.update(begin=begin, finish=finish)
        cursor = finish
    if stopped:
        cursor = None
    elif same and not open_count:
        cursor = max((x.get("finished", 0) for x in report["phases"].values()), default=0) or None
    return dict(day=str(day), start=start, deadline=deadline, eta=cursor, risks=risks, rows=rows,
                backup=backup, same=same, observed=report["started"], pending=pending, stopped=stopped,
                active=same and open_count > 0)


def view(ctx, cfg, snap, status):
    if not status:
        return None
    now = ctx["ops"].clock()
    if not current(snap, now):
        return {"error": "Keine aktuelle Rückmeldung des Hostmoduls für die Laufzeitprognose."}
    try:
        with control() as (_, graph):
            result = forecast(now, snap["night65"], graph)
        result.update(edges=graph, version=digest(graph), ready=status["ready"],
                      playback=bool(set(snap.get("busy", ())) & {"gpu", "media", "jellyfin", "audiobookshelf"}),
                      storage=any(snap.get(k) is not False for k in ("backup", "snapraid", "storage")),
                      confirmed=snap.get("backup_finished"), extras={
                          k: snap.get("phase_states", {}).get(k) for k in ("neutarr_evening", "neutarr_tail")})
        return result
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError):
        return {"error": "Nachtbericht oder Abhängigkeiten ungültig. Hostkonfiguration prüfen."}
