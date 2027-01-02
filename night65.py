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


def tail_status(snap, now, start, configured=False):
    """Display-only status for after_main. Never add a phase to the 25-step host plan."""
    report = snap.get("night65") or {}
    began = report.get("started")
    if not current(snap, now) or type(began) not in (int,float) or not start <= began <= now:
        return None
    phase = "neutarr_tail"
    night = str(dt.datetime.fromtimestamp(start, native.ZONE).date())
    local = dt.datetime.fromtimestamp(now,native.ZONE)
    if night != str(local.date()-dt.timedelta(days=int(local.hour<12))) and "tail73" in snap:
        # After midday, phase_states and the sidecar concern the upcoming
        # night. Only the matching main report can still prove its old tail.
        proof = snap["tail73"]
        begun = dt.datetime.fromtimestamp(began,native.ZONE)
        if (type(proof) is not dict or proof.get("night") != night
                or proof.get("started") != began
                or night != str(begun.date()-dt.timedelta(days=int(begun.hour<12)))):
            return "unverified"
        state = proof.get("state")
        if state=="absent":
            return "unverified" if configured else None
        if state in ("blocked","failed","running"):
            return state
        if (snap.get("inflight") is not False or snap.get("legacy_active",False) is not False
                or snap.get("last_ok") is not True):
            return "unverified"
        if state=="deferred":
            return "not_run" if proof.get("outside") is True else "deferred"
        return "verified" if state=="completed" else "unverified"
    state = (snap.get("phase_states") or {}).get(phase)
    closed = {s for s in ("completed","deferred") if phase in (snap.get(s) or {}).get(night, [])}
    if state is None and len(closed)==1:
        state = next(iter(closed))
    if closed and closed != {state}:
        return "unverified"
    if state in ("blocked", "failed", "running", "waiting"):
        return "running" if state=="waiting" else state
    settled = (snap.get("inflight",False) is False and snap.get("legacy_active",False) is False
               and snap.get("last_ok",True) is True)
    if not settled:
        return "unverified" if state is not None or configured else None
    stamp = (snap.get("phase_ends40") or {}).get(phase)
    if stamp and (stamp.get("night")!=night or stamp.get("state")!=state
                  or type(stamp.get("at")) not in (float,int) or not began<=stamp["at"]<=now):
        return "unverified"
    if state=="not_run":
        return "not_run"
    if state=="completed":
        return "verified"
    if state=="deferred":
        # host_probe22.runner retains the primary end alongside a deferred
        # tail only for outside_post_backup_window. Other deferrals stay open.
        end=snap.get("media_finished")
        return "not_run" if type(end) in (float,int) and began<=end<=now else "deferred"
    return "unverified" if configured or state is not None else None


def view(ctx, cfg, snap, status):
    if not status:
        return None
    now = ctx["ops"].clock()
    if not current(snap, now):
        return {"error": "Keine aktuelle Rückmeldung des Hostmoduls für die Laufzeitprognose."}
    try:
        with control() as (_, graph):
            result = forecast(now, snap["night65"], graph)
        slot = dt.datetime.fromtimestamp(now,native.ZONE).replace(hour=22,minute=0,second=0,microsecond=0)
        if slot.timestamp()>now:
            slot-=dt.timedelta(days=1)
        tail=tail_status(snap,now,slot.timestamp())
        result.update(edges=graph, version=digest(graph), ready=status["ready"],
                      playback=bool(set(snap.get("busy", ())) & {"gpu", "media", "jellyfin", "audiobookshelf"}),
                      storage=any(snap.get(k) is not False for k in ("backup", "snapraid", "storage")),
                      confirmed=snap.get("backup_finished"), extras={
                          "neutarr_evening":snap.get("phase_states", {}).get("neutarr_evening"),
                          "neutarr_tail":tail})
        return result
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError):
        return {"error": "Nachtbericht oder Abhängigkeiten ungültig. Hostkonfiguration prüfen."}


def evidence(view, snap, now):
    """Fixed diagnostic vocabulary only. Never promote projections to receipts."""
    if not view or view.get("error") or not current(snap, now):
        return dict(forecast="missing"), {}
    rows = {r["id"]: r for r in view["rows"] if r["id"] in native.ORDER}
    risks = [name for name in native.ORDER if name in view["risks"]]
    result = dict(forecast="stopped" if view["stopped"] else "risk" if risks else "ready",
                  phases=len(rows), risks=len(risks), measured=sum(bool(r.get("samples")) for r in rows.values()),
                  dependencies=len(view["edges"]), changes_pending=int(view["pending"]),
                  playback_guard=int(view["playback"]), storage_guard=int(view["storage"]))
    if view["eta"] is not None:
        result["reserve_minutes"] = max(-1440, min(1440, round((view["deadline"] - view["eta"]) / 60)))
    if risks:
        result["first_risk"] = risks[0].replace("-", "_")
        risk = rows.get(risks[0], {})
        result["risk_expected_min"] = max(0, min(1440, round(risk.get("seconds", 0) / 60)))
    # After 03:30 the projection refers to the next night. The last report
    # can still describe the just-finished pass until the next 22:00 slot.
    local = dt.datetime.fromtimestamp(now, native.ZONE)
    start = local.replace(hour=22, minute=0, second=0, microsecond=0)
    if start > local:
        start -= dt.timedelta(days=1)
    if not start.timestamp() <= view["observed"] <= now:
        result["receipts"] = "stale"
        return result, {}
    states = {}
    for name in native.ORDER:
        phase = snap["night65"]["phases"].get(name, {})
        state = phase.get("state")
        if state not in ("verified", "running", "uncertain", "blocked", "deferred", "unverified"):
            continue
        cause = phase.get("cause")
        states[name] = dict(status=state, cause=cause if cause in CAUSE else "unknown",
                            retried=int(phase.get("retried") is True))
        elapsed = rows[name].get("elapsed", 0)
        if 0 < elapsed <= 86400:
            states[name]["elapsed"] = elapsed
            if elapsed > result.get("longest_seconds", 0):
                result.update(longest_seconds=elapsed, phase=name.replace("-", "_"))
    result.update(receipts="current", verified=sum(r["status"] == "verified" for r in states.values()),
                  deferred=sum(r["status"] == "deferred" for r in states.values()),
                  unresolved=sum(r["status"] in ("uncertain", "blocked", "unverified") for r in states.values()))
    return result, states
