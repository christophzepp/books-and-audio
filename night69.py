"""Read-only maintenance diagnostics. Receipts never authorize host jobs or writes."""
import datetime as dt
from zoneinfo import ZoneInfo
import managed40
import night65
from operations22 import digest

DAY = "night69.daily"
SNAPSHOT = "night70.snapshot"
JOBS = {
    "media-nightly": ("schedule", "Mediennacht"),
    "stacks-backup": ("kopia", "Kopia-Sicherung"),
    "snapraid-guard": ("snapraid", "SnapRAID"),
    "storage-maintenance-retry": ("schedule", "Speicherwartung"),
}


def finding(task, key, title, reason, proposal, evidence, *, verified=False):
    job = key if isinstance(key, str) and (key in JOBS or key == "lidarr_tail") else ""
    category = ("job" if job else "phase" if "phase" in evidence else
                "forecast" if key == "projection" else "diagnostic")
    return dict(category=category, job=job, slot="", task="maintenance." + task,
                key=digest(["night69", key]), title=title,
                reason="Durch aktuellen Beleg bestätigt" if verified else reason, proposal=proposal,
                evidence=evidence, details={}, action="review", risk="read", cost="lokal", duration="Sekunden",
                state="resolved" if verified else "open")


def _last_slot(now, times):
    local = dt.datetime.fromtimestamp(now, night65.native.ZONE)
    today = local.strftime("%H:%M")
    slots = [value for value in times if value <= today]
    day = local.date() if slots else local.date() - dt.timedelta(days=1)
    return str(day) + "T" + max(slots or times)


DEFERRED71 = {
    "busy": "Dienst belegt", "clients_unavailable": "Download-Dienste nicht erreichbar",
    "storage": "Speicher gesperrt", "backup": "Sicherung läuft", "playback": "Wiedergabe aktiv",
    "timeout": "Zeitfenster abgelaufen", "snapraid": "SnapRAID aktiv", "downloads": "Downloads aktiv",
}


def _follow71(receipt, proof, success, row, now, facts):
    if receipt.get("slot") != row["last_slot"]:
        return
    follow = receipt.get("lidarr")
    if not follow:
        if not success:
            return
        if receipt.get("lidarr_expected") is False:
            facts["lidarr_tail"] = "disabled"
            return
        start = dt.datetime.fromisoformat(row["last_slot"]).replace(tzinfo=night65.native.ZONE).timestamp()
        if now < proof.get("finished", start) + 900:
            facts["lidarr_tail"] = "pending"
            return
        facts["lidarr_tail"] = "unverified"
        yield finding("snapraid", "lidarr_tail", "Lidarr-Nachlauf",
                      "15 Minuten nach SnapRAID fehlt der Beleg für den erwarteten Nachlauf.",
                      "Dienst und Auftragsbeleg der Dublettenprüfung prüfen.", dict(status="unverified"))
        return
    state = facts["lidarr_tail"] = follow["status"]
    if state == "running":
        return
    verified = success and state == "verified"
    result = {k: follow[k] for k in ("verified", "removed", "confirmed") if k in follow}
    failure = {"failed": "Der Dienst meldet einen Fehler nach SnapRAID.",
               "deferred": "Dublettenprüfung zurückgestellt · " +
               DEFERRED71.get(follow.get("cause"), "Grund vom Dienst nicht gemeldet")}
    code = state if verified or state in failure else "unverified"
    facts["lidarr_tail"] = code
    if state == "deferred" and follow.get("cause") in DEFERRED71:
        result["cause"] = facts["lidarr_cause"] = follow["cause"]
    yield finding("snapraid", "lidarr_tail", "Lidarr-Nachlauf",
                  failure.get(code, "Aktueller Nachweis beider Prüfschritte fehlt."),
                  "Auftragsbeleg der Dublettenprüfung und Speicherfreigabe prüfen.",
                  dict(status=code, **result), verified=verified)


def _scheduler(status, snap, now, facts, cfg=None):
    ready = status["ready"]
    facts["status"] = "ready" if ready else "unavailable"
    yield finding("schedule", "clock", "Wartungsplan", "Der Server hat den aktiven Zeitplan nicht bestätigt.",
                  "Hostbrücke und Zeitplanbeleg prüfen.", dict(status=facts["status"]), verified=ready)
    if not ready:
        return
    receipt = status.get("receipt59") or status.get("completion71") or {}
    archival = receipt.get("historical") is True
    if "checked" in receipt:
        facts["receipt_age_seconds"] = max(0, int(now-receipt["checked"]))
    for job, (task, title) in JOBS.items():
        row = status["jobs"][job]
        key = managed40.KEYS[job]
        state = row["status"]
        if len(row["times"]) == 1:
            facts[key + "_start_minute"] = int(row["times"][0][:2])*60 + int(row["times"][0][3:])
        if not row["enabled"]:
            facts[key] = "disabled"
            continue
        if row["last_slot"] != _last_slot(now, row["times"]):
            facts[key] = state if state in ("idle", "running", "started", "pending") else "idle"
            continue
        facts[key] = state
        tail = None
        if job == "media-nightly" and row["last_slot"].endswith("T22:00"):
            start = dt.datetime.fromisoformat(row["last_slot"]).replace(tzinfo=night65.native.ZONE)
            configured = any(t["id"]=="neutarr_tail" and t["enabled"] and start.weekday() in t.get("days",range(7))
                             for t in (cfg or {}).get("tasks",[]))
            tail = night65.tail_status(snap,now,start.timestamp(),configured and state=="done")
            if tail:
                facts["neutarr_tail"] = tail
        open_tail = tail in ("running","blocked","failed","deferred","unverified")
        if state not in ("failed", "skipped", "done") and not (state=="running" and open_tail):
            continue
        evidence = dict(status=state)
        reason = "Auftrag fehlgeschlagen." if state == "failed" else "Auftrag übersprungen."
        success = state == "done"
        if success and task == "snapraid":
            # verified59 binds the report to the current slot, controller and freshness.
            proof = receipt.get("snapraid")
            success = bool(proof and receipt.get("slot") == row["last_slot"])
            reason = "Der Aufruf ist beendet. Der Abgleich ist noch nicht bestätigt."
            facts[key] = evidence["status"] = proof["status"] if success else "unverified"
            if success:
                evidence.update({k: proof[k] for k in ("equal", "changed", "restarted")})
            if success and archival:
                # The last proof confirms this slot, not current host conditions.
                # Never use it to close a failure or infer the outcome of an active child.
                facts[key] = "archived"
                child = receipt.get("lidarr") or {}
                facts["lidarr_tail"] = ("archived" if child.get("status") == "verified" else
                                        "disabled" if receipt.get("lidarr_expected") is False else "expired")
                continue
            yield from _follow71(receipt, proof, success, row, now, facts)
        elif success and job == "media-nightly":
            start = dt.datetime.fromisoformat(row["last_slot"]).replace(tzinfo=night65.native.ZONE).timestamp()
            if row["last_slot"].endswith("T19:45"):
                end = snap.get("phase_ends40", {}).get("neutarr_evening", {})
                success = (_fresh(snap, now) and end.get("state") == "completed"
                           and end.get("night") == row["last_slot"][:10]
                           and type(end.get("at")) in (float, int) and start <= end["at"] <= now)
                reason = "Abschlussbeleg der Abendvorbereitung fehlt."
            else:
                report = snap.get("night65") or {}
                begin = report.get("started")
                phases = report.get("phases") or {}
                success = (night65.current(snap, now) and type(begin) in (float, int)
                           and start <= begin <= now and row["last_slot"].endswith("T22:00")
                           and snap.get("inflight",False) is False and snap.get("legacy_active",False) is False
                           and snap.get("last_ok",True) is True and tail in (None,"verified","not_run")
                           and all(phases.get(k, {}).get("state") == "verified" for k in night65.native.ORDER))
                reason = "Es sind noch nicht alle Phasen des Nachtlaufs bestätigt."
            facts[key] = evidence["status"] = "verified" if success else "unverified"
        elif success and job == "storage-maintenance-retry":
            # The retry is a poll and may legitimately be a no-op. Its exit
            # alone says nothing about the array or outstanding storage work.
            retry = dt.datetime.fromisoformat(row["last_slot"]).replace(tzinfo=night65.native.ZONE).timestamp()
            checked = receipt.get("checked")
            success = (_fresh(snap, now) and retry <= snap["timestamp"] <= now
                       and type(checked) is int and retry <= checked <= now and (archival or now-checked<=180)
                       and snap.get("storage") is False and snap.get("snapraid") is False
                       and receipt.get("slot") == _last_slot(now, status["jobs"]["snapraid-guard"]["times"])
                       and receipt.get("slot") == _last_slot(retry, status["jobs"]["snapraid-guard"]["times"])
                       and bool(receipt.get("snapraid")))
            if success and archival:
                facts[key] = "archived"
                continue
            reason = "Abgleich oder Freigabe der Speicherwartung noch nicht bestätigt."
            facts[key] = evidence["status"] = "verified" if success else "unverified"
        elif success and task == "kopia":
            end = snap.get("backup_finished")
            start = dt.datetime.fromisoformat(row["last_slot"]).replace(tzinfo=night65.native.ZONE).timestamp()
            # The resource bridge intentionally drops that night's receipt at
            # local noon. Its absence then is neither a failure nor a recovery.
            if _last_slot(now, ["12:00"]) > row["last_slot"]:
                facts[key] = "expired"
                continue
            success = (type(end) in (float, int) and start <= end <= now and _fresh(snap, now))
            facts[key] = evidence["status"] = "verified" if success else "unverified"
            reason = "Die Zeitsteuerung ist fertig. Der aktuelle Kopia-Abschlussbeleg fehlt."
        if open_tail and state not in ("failed","skipped"):
            # One durable media job. A pending tail does not duplicate its
            # incident or let an earlier completed parent trigger a recovery.
            title = "NeutArr-Nachlauf"
            reason = {"running":"Nachsuche läuft noch.", "blocked":"Nachsuche blockiert.",
                      "failed":"Nachsuche fehlgeschlagen.", "deferred":"Nachsuche zurückgestellt."}.get(
                          tail,"Kein gültiger Abschlussbeleg für die Nachsuche.")
            evidence.update(phase="neutarr_tail",status=tail)
        name = managed40.job_key(job, row)
        item = finding(task, name, title if name == job else "Abendvorbereitung", reason,
                       "Aktuellen Abschlussbeleg und Wartungssperren prüfen.", evidence, verified=success)
        item.update(category="job", job=name, slot=row["last_slot"])
        yield item


def _fresh(snap, now):
    return (snap.get("resources40") is True and type(snap.get("timestamp")) in (float, int)
            and 0 <= now - snap["timestamp"] <= 60)


def _phases(view, snap, now, facts):
    plan, rows = night65.evidence(view, snap, now)
    facts.update(plan)
    if plan["forecast"] != "missing":
        # Projection only, keep changes of remaining minutes out of the case fingerprint.
        yield finding("schedule", "projection", "Laufzeitprognose",
                      "Die Zeitreserve reicht möglicherweise nicht für alle Aufgaben.",
                      "Erste gefährdete Phase und Abhängigkeiten prüfen. Sperrzeiten beibehalten.",
                      {k: plan[k] for k in ("forecast", "risks", "first_risk") if k in plan},
                      verified=not plan["risks"] and not view["stopped"])
    if not _fresh(snap, now):
        return
    if not rows and plan.get("receipts") != "current":
        # Legacy report. A native end time or a catch-up proposal is not success.
        pending = snap.get("night62") or {}
        start = pending.get("started")
        slot = dt.datetime.fromisoformat(_last_slot(now, ["22:00"])).replace(tzinfo=night65.native.ZONE)
        current = type(start) in (float, int) and slot.timestamp() <= start <= now
        for name in night65.native.ORDER:
            state = snap.get("phase_states", {}).get(name)
            item = pending.get("items", {}).get(name) if current else None
            if state in ("unknown", "deferred", "blocked", "failed") or item in ("review", "next_slot", "native_end_only"):
                rows[name] = dict(status="deferred" if state == "deferred" or item == "next_slot" else "uncertain",
                                  cause="receipt")
        facts.update(unresolved=sum(r["status"] == "uncertain" for r in rows.values()),
                     deferred=sum(r["status"]=="deferred" for r in rows.values()),
                     receipts="limited" if current else "missing")
    for name, row in rows.items():
        if row["status"] == "running":
            continue
        phase = name.replace("-", "_")
        if row["status"] != "verified":
            facts.setdefault("first_issue", phase)
            facts.setdefault("cause", row["cause"])
        yield finding("schedule", ["phase", name], "Nachtlauf · " + name,
                      "Zurückgestellt." if row["status"] == "deferred" else "Ausführung nicht sicher bestätigt.",
                      night65.CAUSE[row["cause"]], dict(phase=phase, **row), verified=row["status"] == "verified")


def collect(db, ctx, cfg, snap=None, status=None, view=None, decisions=None):
    """Use only the scheduler receipt and read-only resource snapshot, never a service scan."""
    facts = dict(paused=int(cfg["paused"]), tasks=sum(bool(t["enabled"]) for t in cfg["tasks"]))
    if not managed40.selected():
        from maintenance22 import clock, signature
        if decisions is None:
            timeline = db.get("timeline", {})
            valid = (timeline.get("plan") == signature(cfg)
                     and 0 <= db.clock() - timeline.get("at", 0) <= max(180, 3 * cfg["interval"]))
            decisions = timeline.get("decisions", {}) if valid else {}
        facts.update(status="local", media_start_minute=clock(cfg["start"]), end_minute=clock(cfg["end"]),
                     done=sum(v == "done" for v in decisions.values()),
                     failed=sum(v in ("failed", "unknown") for v in decisions.values()))
        rows = []
        for task in cfg["tasks"]:
            state = decisions.get(task["id"])
            if not task["enabled"] or state not in ("failed", "unknown", "done"):
                continue
            rows.append(finding("schedule", ["local", task["id"]], "Wartungsauftrag · " + task["id"],
                                "Ausführung offen oder fehlgeschlagen.", "Auftragsverlauf und Hostbeleg prüfen.",
                                dict(status=state, duration=task["duration"], dependencies=len(task["deps"])),
                                verified=state == "done"))
            rows[-1]["category"] = "job"
        return facts, rows
    if snap is None:
        snap = ctx["host"]({"op": "status"}) if "host" in ctx else {}
    now = db.clock()
    if status is None:
        status = managed40.read(now, cfg)
    if view is None:
        view = night65.view(ctx, cfg, snap, status)
    items = list(_scheduler(status, snap, now, facts,cfg))
    if facts["status"] == "ready" and not cfg["paused"]:
        items.append(finding("server", "resources", "Ressourcenbericht", "Der Ressourcenbericht ist nicht aktuell.",
                             "Statusbrücke und Zeitpunkt der letzten Meldung prüfen.",
                             dict(check="resources", current=_fresh(snap, now)), verified=_fresh(snap, now)))
        items += list(_phases(view, snap, now, facts))
    for item in items:
        if item["job"] == "lidarr_tail":
            item["slot"] = status["jobs"]["snapraid-guard"]["last_slot"]
        elif item["category"] == "phase":
            item["slot"] = _last_slot(now, ["22:00"])
    return facts, items


def overview(db):
    """Last shared observation. Expiry is never confirmation of a repair."""
    data = db.get(SNAPSHOT, {})
    if not managed40.selected() or not isinstance(data, dict):
        data = {}
    stamp = data.get("at")
    if type(stamp) not in (float, int) or not 0 <= db.clock() - stamp <= 75:
        return dict(at=stamp or 0, current=False, ready=False, rows=[], facts={})
    return data


def publish(db, ctx, cfg, status):
    import problems68
    stamp = db.clock()
    try:
        if not 0 <= stamp - status.get("updated", stamp) <= 75:
            status = dict(status, ready=False)
        facts, rows = collect(db, ctx, cfg, status=status, snap=None if status["ready"] else {})
        snapshot = dict(at=stamp, current=True, ready=facts["status"] == "ready", rows=rows, facts=facts)
    except Exception:
        snapshot = dict(at=stamp, current=True, ready=False, facts=dict(status="unavailable"),
                        error="Wartungsbelege unvollständig", rows=[finding(
                            "schedule", "observation", "Wartungsbelege", "Auswertung fehlgeschlagen.",
                            "Status der Hostbrücke prüfen.", dict(status="unavailable"))])
    else:
        if snapshot["ready"]:
            snapshot["rows"].append(finding("schedule", "observation", "Wartungsbelege", "",
                                             "Auswertung bestätigt.", dict(status="ready"), verified=True))
    db.put(SNAPSHOT, snapshot)
    try:
        policy = problems68.policy(db)
        if policy["night"] != "off":
            # Avoid re-encrypting the entire repair ledger every 10–30 seconds
            # while the same phase is running. A changed receipt is immediate.
            token = digest([snapshot["rows"], policy])
            last = db.get("night70.observed", {})
            if token != last.get("token") or not 0 <= stamp-last.get("at", 0) < 300:
                problems68.observe(db, "night", snapshot["rows"], policy)
                db.put("night70.observed", dict(token=token, at=stamp))
    except Exception:
        snapshot["error"] = "Problemliste konnte nicht aktualisiert werden."
        db.put(SNAPSHOT, snapshot)
    return snapshot


def scan(db, ctx, opts):
    from maintenance22 import DEFAULTS
    cached = overview(db)
    if cached.get("current") and not cached.get("error"):
        return cached["rows"]
    return collect(db, ctx, db.get("schedule", DEFAULTS))[1]


def _summary(db, facts, policy):
    now = int(db.clock())
    metrics = dict(hours=24, jobs_done=0, jobs_error=0, jobs_failed=0, jobs_deferred=0, jobs_unknown=0)
    with db.transaction(False) as con:
        for state, count in con.execute("SELECT state,count(*) FROM journal "
                "WHERE created>=? AND created<? GROUP BY state", (now-86400, now)):
            if state in ("done", "error", "failed", "deferred", "unknown"):
                metrics["jobs_" + state] = count
        if policy["server"] != "off":
            metrics["alarms"] = con.execute("SELECT count(*) FROM notices WHERE level='critical' "
                                            "AND stamp>=? AND stamp<?", (now-86400, now)).fetchone()[0]
            metrics["incidents"] = con.execute("SELECT count(*) FROM incidents WHERE active=1").fetchone()[0]
            metrics["delivery_errors"] = con.execute("SELECT count(*) FROM deliveries WHERE state IN "
                    "('failed','unknown') AND stamp>=? AND stamp<?", (now-86400, now)).fetchone()[0]
    if policy["server"] != "off" and policy["night"] != "off":
        import overview70
        summary = overview70.status(db)
        counts = summary["counts"]
        if summary.get("host_jobs") is not None:
            metrics["waiting"] = summary["waiting"]
            metrics.update({"host_"+k:v for k,v in summary["host_jobs"].items()})
        for key in ("problems_open", "maintenance_open", "unverified", "forecasts", "delivery_open"):
            if type(counts.get(key)) is int:
                metrics[key] = counts[key]
    return dict(metrics, **facts)


def _enabled(policy):
    return policy["night"] != "off" and policy["ai"] in ("review", "auto")


def display(db, ctx, cfg, snap, status, view, decisions):
    from problems68 import policy
    try:
        rules = policy(db)
        facts, _ = collect(db, ctx, cfg, snap, status, view, decisions)
        return dict(enabled=_enabled(rules), auto=_enabled(rules) and rules["ai"] == "auto",
                    daily=db.get(DAY, {}) if rules["night"] != "off" else {}, facts=facts)
    except (ValueError, KeyError, TypeError, AttributeError, OSError, OverflowError):
        # A partial report must not prevent use of the separate maintenance controls.
        return dict(enabled=False, error="Diagnosebelege oder Freigaben unvollständig. Bitte neu laden.")


def _advise(ctx, cfg, facts, policy, summary):
    from diagnosis69 import advise
    from problems68 import policy as current_policy
    from maintenance22 import DEFAULTS
    if summary:
        case = finding("summary", "summary", "Tagesüberblick",
            "Auswertung der Betriebsbelege und Zähler der letzten 24 Stunden.",
            "Fasse Ergebnisse, offene Nachweise und nächste Prüfungen getrennt zusammen.",
            _summary(ctx["ops"], facts, policy))
    else:
        case = finding("schedule", "suggest", "Wartungsplan",
            "Prüfe Plan, Prognose und tatsächliche Laufbelege getrennt.",
            "Ordne Engpässe und Abhängigkeiten ein. Startwerte in Minuten ab Mitternacht. Alle Sperren bleiben verbindlich.", facts)
    if current_policy(ctx["ops"]) != policy or ctx["ops"].get("schedule", DEFAULTS) != cfg:
        raise ValueError("Zeitplan oder KI-Freigabe geändert. Bitte neu laden.")
    day=str(dt.datetime.fromtimestamp(ctx["ops"].clock(), ZoneInfo(cfg["zone"])).date())
    return advise(ctx, case, area="night", revision=digest([day, cfg, policy]))


def manual(ctx, cfg, snap, decisions, payload, summary):
    from problems68 import policy
    db = ctx["ops"]
    rules = policy(db)
    if not _enabled(rules):
        raise ValueError("Für Hinweise die Nachtprüfung und die KI-Fallanalyse freigeben.")
    if payload.get("revision") != digest(cfg):
        raise ValueError("Zeitplan hat sich geändert. Bitte neu laden.")
    facts, _ = collect(db, ctx, cfg, snap, decisions=decisions)
    return _advise(ctx, cfg, facts, rules, summary)


def daily(db, ctx, opts):
    """Claim the local report date once, independently of dispatch, alerts and the repair ledger."""
    from maintenance22 import DEFAULTS
    from problems68 import policy
    now = int(db.clock())
    with db.transaction() as con:
        rules = policy(db, con)
        if not _enabled(rules) or rules["ai"] != "auto":
            return 0
        cfg = db.get("schedule", DEFAULTS, con)
        local = dt.datetime.fromtimestamp(now, ZoneInfo(cfg["zone"]))
        slot = cfg["reports"]["daily"]
        day = str(local.date())
        if not slot or local.strftime("%H:%M") < slot or db.get(DAY, {}, con).get("day", "") >= day:
            return 0
        db.put(DAY, dict(day=day, at=now, ok=False, text="Zusammenfassung noch nicht bestätigt."), con)
    try:
        facts, _ = collect(db, ctx, cfg)
        result = _advise(ctx, cfg, facts, rules, True)
    except Exception:
        result = dict(ok=False, text="Auswertung nicht verfügbar. Freigabe und KI-Verbindung prüfen.")
    with db.transaction() as con:
        if db.get(DAY, {}, con).get("day") == day and policy(db, con) == rules:
            db.put(DAY, dict(day=day, at=now, **{k: result[k] for k in ("ok", "text", "model", "confidence")
                                                 if k in result}), con)
    return 1
