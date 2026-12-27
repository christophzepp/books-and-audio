"""Per-service read-only import audits. Matching and dual gate from the vendored Powarr engine."""

import json
import time
from collections import Counter

import discovery23_accuracy
import music_care as care
from music22 import require_window
from music_audio import Review, digest
from third_party.discovery import powarr as engine

SUSPECT = (
    "lnk",
    "exe",
    "msi",
    "bat",
    "cmd",
    "com",
    "scr",
    "sh",
    "js",
    "ps1",
    "vbs",
    "app",
    "jar",
    "hta",
    "iso",
)
DEFAULT = {
    "title_weight": 0.6,
    "absolute": True,
    "stalled": True,
    "grace": 5,
    "gate": "algorithm",
    "ai": False,
    "second": False,
    "max_ai": 1,
    "ai_weight": 0.5,
    "threshold": 0.9,
    "ai_threshold": 0.85,
    "minutes": 180,
    "pause": 0,
    "errors": 3,
    "cooldown": 30,
}
LIMITS = {
    "title_weight": (0, 1),
    "grace": (0, 1440),
    "max_ai": (1, 5),
    "ai_weight": (0, 1),
    "threshold": (0.5, 1),
    "ai_threshold": (0.5, 1),
    "minutes": (15, 43200),
    "pause": (0, 5),
    "errors": (1, 20),
    "cooldown": (1, 1440),
}
STORE = "audit24"
ALARM = STORE + "Due"
SCHEDULED = object()


def settings(p):
    cfg = {k: p.get(k, v) for k, v in DEFAULT.items()}
    for k, v in cfg.items():
        valid = (type(v) in (float, int)) if type(DEFAULT[k]) is float else type(v) is type(DEFAULT[k])
        if not valid or k in LIMITS and not LIMITS[k][0] <= v <= LIMITS[k][1]:
            raise Review("Einstellung für Importprüfung prüfen – " + k)
    if cfg["gate"] == "auto" or "gate" not in p:
        cfg["gate"] = "both" if cfg["ai"] or cfg["second"] else "algorithm"
    if cfg["gate"] not in ("algorithm", "both", "llm", "either", "weighted") or (
        not (cfg["ai"] or cfg["second"]) and cfg["gate"] != "algorithm"
    ):
        raise Review("Bewertung und KI-Aufgaben aufeinander abstimmen")
    return cfg


def annotate(db, ctx, service, revision, cfg, options, rows):
    count = 0
    tasks = [k for k in ("ai", "second") if cfg[k]]
    for item in rows:
        scores = []
        if item["candidate"] and not item["suspicious"] and tasks and count < cfg["max_ai"]:
            if count and cfg["pause"]:
                time.sleep(cfg["pause"])
            count += 1
            base = dict(item)
            for name in tasks:
                require_window(ctx)
                if care.profile_scopes(ctx).get(service) != revision:
                    raise Review("Dienstprofil wurde geändert")
                report = item if name == "ai" else dict(base)
                task = "music.match" if name == "ai" else "music.second"
                key = "audit24Gate:" + service + ":" + task
                gate = db.get(key, {})
                if gate.get("scope") != revision:
                    gate = {}
                if gate.get("until", 0) > time.time():
                    report["explanation"] = "KI-Prüfung nach Fehlern vorübergehend pausiert"
                else:
                    parsed = discovery23_accuracy.review(db, ctx, service, revision, report, task,
                                                        enforced=cfg["gate"]!="algorithm")
                    if parsed:
                        db.put(key, {})
                    else:
                        failures = gate.get("errors", 0) + 1
                        until = (
                            time.time() + cfg.get("cooldown", 30) * 60
                            if failures >= cfg.get("errors", 3)
                            else 0
                        )
                        db.put(key, {"scope": revision, "errors": failures, "until": until})
                if name == "second":
                    item["second"] = {
                        k: report[k]
                        for k in ("assessment", "explanation", "confidence", "cause")
                        if k in report
                    }
                if report["cause"] == "llm_disagrees":
                    item["cause"] = report["cause"]
                if "confidence" in report:
                    scores.append(report["confidence"])
        signal = min(scores) if scores and len(scores) == len(tasks) else None
        if cfg["gate"] == "weighted":
            weighted = (1 - cfg["ai_weight"]) * item["score"] + cfg["ai_weight"] * (signal or 0)
            item["combined"] = round(weighted, 3) if signal is not None else None
            passed = signal is not None and weighted >= cfg["threshold"]
        else:
            passed = engine.passes_auto_thresholds(item["score"], signal, options)
        item["strong"] = bool(
            passed
            and item["candidate"]
            and not item["suspicious"]
            and item["cause"] not in ("llm_disagrees", "not_an_upgrade")
        )


def record(db, ctx, service, scope, result):
    now = int(time.time())
    snapshot = {
        "service": service,
        "at": now,
        "total": result["total"],
        "evaluated": len(result["rows"]),
        "strong": sum(x["strong"] for x in result["rows"]),
        "causes": dict(Counter(x["cause"] for x in result["rows"])),
        "scope": scope,
    }
    recent = [x for x in db.get("audit24Log", []) if now - x["at"] < 90 * 86400]
    db.put("audit24Log", ([snapshot] + recent)[:512])
    db.put(
        "audit24:" + service,
        {
            "scope": scope,
            "at": now,
            "rows": ctx["seal"](json.dumps(result["rows"])),
            "total": result["total"],
        },
    )


def state(db, ctx):
    scopes = care.profile_scopes(ctx)
    jobs = db.get(STORE, {})
    valid = {
        s: {k: v for k, v in j.items() if k != "scope"}
        for s, j in jobs.items()
        if j["scope"] == scopes.get(s)
    }
    log = [
        {k: v for k, v in x.items() if k != "scope"}
        for x in db.get("audit24Log", [])
        if scopes.get(x["service"]) == x["scope"]
    ]
    gates = []
    for service, scope in scopes.items():
        if service in care.ARR:
            for task in ("music.match", "music.second"):
                gate = db.get("audit24Gate:" + service + ":" + task, {})
                if gate and gate["scope"] == scope:
                    gates.append(
                        {"service": service, "task": task, "errors": gate["errors"], "until": gate["until"]}
                    )
    return {
        "jobs": valid,
        "log": log,
        "gates": gates,
        "revision": digest([jobs, scopes, gates]),
        "changed": list(set(jobs) - set(valid)),
    }


def save(db, jobs):
    with db.db:
        db.db.execute("BEGIN IMMEDIATE")
        db.put(STORE, jobs)
        db.put(ALARM, min((x["due"] for x in jobs.values() if x["due"] is not None), default=None))


def handle(db, ctx, action, p):
    current = state(db, ctx)
    if action == "state":
        return current
    service = p["service"]
    if service not in care.ARR:
        raise Review("Importdienst prüfen")
    jobs = db.get(STORE, {})
    if action == "reset":
        task = p.get("task")
        if (
            p.get("revision") != current["revision"]
            or p.get("confirm") is not True
            or task not in ("music.match", "music.second")
        ):
            raise Review("Änderung der KI-Pause prüfen")
        db.put("audit24Gate:" + service + ":" + task, {})
        return state(db, ctx)
    if action in ("save", "stop"):
        if p.get("revision") != current["revision"]:
            raise Review("Plan neu laden")
        db.put("copyAuto25:"+service,{})
        if action == "stop":
            jobs.pop(service, None)
        else:
            if p.get("confirm") is not True:
                raise Review("Wiederkehrende Prüfung bestätigen")
            jobs[service] = {
                "scope": care.profile_scopes(ctx)[service],
                "cfg": settings(p),
                "due": 0,
                "note": "",
            }
        save(db, jobs)
        return state(db, ctx)
    if action == "last":
        recent = db.get("audit24:" + service, {})
        if not recent or recent["scope"] != care.profile_scopes(ctx).get(service):
            raise Review("Keine Prüfung im aktuellen Profil")
        return {
            "total": recent["total"],
            "rows": json.loads(ctx["unseal"](recent["rows"])),
            "at": recent["at"],
        }
    raise Review("Prüffunktion unbekannt")


def tick(db, ctx):
    if not db.config["enabled"] or not ctx["media_allowed"]() or db.pending():
        return False
    jobs = db.get(STORE, {})
    now = int(time.time())
    for name, item in sorted(jobs.items(), key=lambda x: x[1]["due"] or 0):
        if item["due"] is None or item["due"] > now:
            continue
        if item["scope"] != care.profile_scopes(ctx).get(name):
            item["due"] = None
            save(db, jobs)
            continue
        import discovery23_powarr
        import discovery25_rules as policies
        if not policies.in_window(policies.get(db,name,item["scope"])):
            item["due"]=now+max(60,3600-int(now%3600))
            item["note"]="Warte auf Prüfzeit"
            save(db,jobs)
            continue

        item["due"] = now + item["cfg"]["minutes"] * 60
        save(db, jobs)
        try:
            import discovery25_auto
            auto=db.get(discovery25_auto.KEY+name,{})
            priority=[]
            if auto and auto.get("signature")==discovery25_auto.signature(db,name,item["scope"]):
                priority=auto.get("backlog",[])
            result = discovery23_powarr.handle(db, None, ctx, "imports", dict(item["cfg"], service=name,
                _worker=SCHEDULED, _cursor=item.get("cursor",""),_priority=priority))
            item["note"] = str(result["total"]) + " auffällig"
            note=discovery25_auto.advance(db,ctx,name,item,result)
            # A second pass over the very same window can confirm copy proofs.
            # Then move on even if a candidate continually changes or is held.
            repeat=bool(db.get("copyAuto25:"+name,{}).get("plans")) and not item.get("repeated")
            item["repeated"]=repeat
            if priority:
                auto=db.get(discovery25_auto.KEY+name,{})
                if auto and auto.get("signature")==discovery25_auto.signature(db,name,item["scope"]):
                    # Only one submission per pass. Do not lose other cases
                    # when the first one was sent or is being verified.
                    pending=result.get("backlog",[])
                    if not repeat and not result.get("deferred"):
                        checked={r.get("case_id") for r in result["rows"]}
                        if result.get("submitted"):
                            checked={r.get("case_id") for r in result["rows"] if r.get("download")==result["submitted"]}
                        pending=[k for k in pending if k not in checked]
                    auto["backlog"]=pending
                    db.put(discovery25_auto.KEY+name,auto)
                    item["note"]+=" · "+str(len(pending))+" offene Altvorschläge"
            elif not repeat:
                item["cursor"]=result.get("resume","")
            if result.get("rows"):
                item["note"]+=" · "+str(len(result["rows"]))+" geprüft"
                if repeat:item["note"]+=" · Zweitprüfung folgt"
                elif item["cursor"]:item["note"]+=" · Fortsetzung geplant"
            if note:
                item["note"]+=" · "+note
        except (ValueError, TypeError, KeyError, AttributeError, IndexError, RuntimeError, OSError):
            item["note"] = "Prüfung nicht abgeschlossen"
        save(db, jobs)
        return True
    save(db, jobs)
    return False
