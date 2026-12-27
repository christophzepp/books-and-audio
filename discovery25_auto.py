"""Powarr file triage for Arr manual imports. Only copies, explicit independent
permission, fresh queue evidence, limited daily budget, no unattended upgrades.
"""

import time
from types import SimpleNamespace
from third_party.discovery import powarr as engine

import discovery23_accuracy as accuracy
import discovery23_manual as manual
import discovery24_imports as audit
import discovery24_queue as queue
import discovery25_rules as policies
import music_care as care
from music22 import require_window
from music_audio import Review, digest

KEY = "copyAuto25:"


# Powarr backend/app/services/import_matcher.py
def find_corroborating_episodes(candidates: list[dict], triggered_episode_id: int) -> list[dict] | None:
    """Pure: among Sonarr manual-import candidates for a download, find the file
    whose *resolved* episode list (Sonarr's own per-file scene-mapping, not our
    filename regex) includes the triggered episode. Returns that file's full
    episode list — often 2 entries for paired/segment-numbered releases, where
    an uploader packs multiple canonical episodes into one file under a
    different numbering scheme than the *arr library uses — or None if nothing
    corroborates. Used to rescue a naive S/E-parse mismatch."""
    for f in candidates:
        eps = f.get("episodes") or []
        if any(e.get("id") == triggered_episode_id for e in eps):
            return eps
    return None


def signature(db, service, scope):
    profile = db.get("manual23:" + service, {})
    job = db.get(audit.STORE, {}).get(service, {})
    if not profile or not job or job.get("scope") != scope or profile.get("scope") != scope:
        return None
    rules = dict(policies.get(db, service, scope))
    # A newly introduced, disabled recorder leaves existing approvals intact.
    if not rules.get("replay"):
        rules.pop("replay", None)
    return digest([profile, job["cfg"], rules, scope])


def backlog(db,service,scope):
    """Powarr import_matcher.py backlog drain / auto_eligible.py (suggested only).

    Historical scores prioritize a new scan. They never authorize a copy.
    """
    job = db.get(audit.STORE,{}).get(service,{})
    if job.get("scope") != scope:
        return []
    cfg = audit.settings(job["cfg"])
    options = SimpleNamespace(high_confidence_threshold=cfg["threshold"],llm_auto_threshold=cfg["ai_threshold"],
                              auto_import_mode=cfg["gate"])
    threshold=policies.get(db, service, scope)["confidence_floor"]
    records=db.get(queue.STORE + service, {})
    result=[]
    for key,c in sorted(records.items(),key=lambda x:x[1].get("created",0)):
        if (c.get("scope")!=scope or c.get("status")!="suggested" or not c.get("entry") or not c.get("download")
            or c.get("suspicious") or c.get("basis")=="Nur Titel" or time.time()-c.get("seen",0)>=90*86400
            or c.get("cause") in ("not_an_upgrade","llm_disagrees","year_mismatch","weak_numeric_match","suspicious_file")):
            continue
        scores=[c.get(k) for k,use in [("first_score",cfg["ai"]),("second_score",cfg["second"])] if use]
        if None in scores:
            continue
        signal=min(scores) if scores else None
        score=c.get("score") or 0
        if cfg["gate"]=="weighted":
            passed=signal is not None and (1-cfg["ai_weight"])*score+cfg["ai_weight"]*signal>=cfg["threshold"]
        else:
            passed=engine.passes_auto_thresholds(score,signal,options)
        if passed and score>=threshold:
            result.append(key)
    return result


def state(db, ctx, service, scope):
    cfg = db.get(KEY + service, {})
    sig = signature(db, service, scope)
    valid = bool(sig and cfg.get("signature") == sig)
    eligible=backlog(db,service,scope) if sig else []
    return {
        "possible": bool(sig),
        "active": valid,
        "revision": digest([scope, sig, cfg, eligible]),
        "eligible":len(eligible),
        "pending":len(cfg.get("backlog",[])) if valid else 0,
        "limit": cfg["limit"] if valid else 1,
        "log": cfg.get("log", [])[:20] if valid else [],
    }


def reference(db, ctx, receipt):
    service = receipt["service"]
    if not policies.get(db, service, receipt["scope"])["mark_success"]:
        return
    identifiers = db.get("assessments25:" + receipt["key"], [])
    if not identifiers:
        return
    records = accuracy.recent(db, ctx)
    for case in records:
        if (
            case["id"] in identifiers
            and case["scope"] == receipt["scope"]
            and not case.get("resolution")
            and not case.get("manual")
        ):
            case["resolution"] = "accepted"
            case["resolved_at"] = int(time.time())
            case["verified"] = True
    db.put(accuracy.STORE, records)


def handle(db, ctx, action, p):
    service = p["service"]
    if service not in manual.KINDS:
        raise Review("Sonarr, Radarr oder Readarr wählen")
    _, scope = care._profile(ctx, service)
    view = state(db, ctx, service, scope)
    if action == "get":
        return view
    if action=="backlog":
        if not view["active"] or p.get("revision")!=view["revision"] or p.get("confirm") is not True:
            raise Review("Freigegebene Kopierautomatik und Rückstand prüfen")
        cfg=db.get(KEY+service,{})
        cfg["backlog"]=backlog(db,service,scope)
        db.put(KEY+service,cfg)
        return state(db,ctx,service,scope)
    if action == "save":
        limit = p["limit"]
        if (
            type(limit) is not int
            or not 1 <= limit <= 10
            or view["revision"] != p.get("revision")
            or p.get("confirm") is not True
            or type(p["active"]) is not bool
        ):
            raise Review("Tagesgrenze und individuelle Kopierfreigabe prüfen")
        if not p["active"]:
            db.put(KEY + service, {})
        else:
            if not view["possible"]:
                raise Review("Kopierrechte und Prüfplan zuerst einrichten")
            db.put(
                KEY + service,
                {"limit": limit, "signature": signature(db, service, scope), "plans": {}, "log": [],
                 "backlog":backlog(db,service,scope)},
            )
        return state(db, ctx, service, scope)
    if action == "files":
        cfg = policies.get(db, service, scope)
        if not cfg["per_file"] or p.get("confirm") is not True:
            raise Review("Einzeldateibewertung in den KI-Prüfregeln aktivieren und bestätigen")
        check = manual.dispatch(db, ctx, p, False)
        if check["key"] != db.get("manualPreview23")["key"]:
            raise Review("Paket geändert")
        assessed = []
        for file in check["files"][: cfg["files_per_pack"]]:
            require_window(ctx)
            if care.profile_scopes(ctx).get(service) != scope:
                raise Review("Profil geändert")
            report = {
                "title": file["file"],
                "candidate": check["parent"] + " / " + ", ".join(file["targets"]),
                "score": 0,
                "notes": ["Dateizuordnung aus manueller Importvorschau"],
                "package": True,
            }
            accuracy.review(db, ctx, service, scope, report)
            assessed.append(
                {
                    "file": file["file"],
                    "explanation": report["explanation"],
                    "decision": "Bestätigt"
                    if report.get("confidence")
                    else "Abweichung"
                    if report.get("cause") == "llm_disagrees"
                    else "Offen",
                }
            )
        # The assessment is informational. A new copy preview must be requested after it.
        db.put("manualPreview23", None)
        return {"rows": assessed, "remaining": len(check["files"]) - len(assessed)}
    raise Review("Unbekannte Kopieraktion")


def advance(db, ctx, service, job, result):
    if service not in manual.KINDS:
        return ""
    settings = db.get(KEY + service, {})
    if not settings or settings.get("signature") != signature(db, service, job["scope"]):
        return ""
    now = int(time.time())
    reports = db.get("manualLog23", [])
    active = [r for r in reports if r["service"] == service and r["scope"] == job["scope"]]
    pending = [r for r in active if r["status"] != "Bestätigt"]
    if pending:
        result["deferred"]=True
        try:
            manual.verify(db, ctx, {"key": pending[-1]["key"]})
            return "Zieldateien und Importverlauf bestätigt"
        except (ValueError, TypeError, KeyError, OSError, RuntimeError, AttributeError):
            return "Vorherigen Auftrag prüfen"
    if sum(1 for r in active if now - r["stamp"] < 86400) >= settings["limit"]:
        result["deferred"]=True
        return "Tageslimit für Kopierimporte erreicht"
    records = db.get(queue.STORE + service, {})
    before = settings["plans"]
    plans = {}
    options = job["cfg"]
    for row in result["rows"]:
        # A negative/unknown result, hold or explicit rejection always wins.
        if (
            not row.get("strong")
            or not row.get("entry")
            or not row.get("candidate")
            or row.get("suspicious")
            or row.get("cause")
            in ("not_an_upgrade", "llm_disagrees", "year_mismatch", "weak_numeric_match", "suspicious_file")
            or row.get("basis") == "Nur Titel"
            or records.get(row["case_id"], {}).get("status") != "suggested"
            or options["ai"]
            and row.get("confidence") is None
            or options["second"]
            and (row.get("second") or {}).get("confidence") is None
        ):
            continue
        if len(plans) >= 3:
            break
        args = {"service": service, "entry": row["entry"]}
        try:
            require_window(ctx)
            check = manual.dispatch(db, ctx, args, False)
        except (ValueError, TypeError, KeyError, OSError, RuntimeError, AttributeError):
            continue
        proof = db.get("manualPreview23")["proof"]
        sig = digest([proof, row["candidate"], row["download"], row["entry"]])
        stamp = before.get(sig, now)
        plans[sig] = stamp
        if not 60 <= now - stamp <= 7 * 86400:
            db.put("manualPreview23", None)
            if now - stamp > 7 * 86400:
                plans[sig] = now
            continue
        if settings["signature"] != signature(db, service, job["scope"]):
            raise Review("Kopierprofil wurde geändert")
        old = {r["key"] for r in db.get("manualLog23", [])}
        manual.dispatch(db, ctx, dict(args, key=check["key"], confirm=True), True)
        sent = [
            r
            for r in db.get("manualLog23", [])
            if r["key"] not in old and r["service"] == service and r["download"] == row["download"]
        ]
        if len(sent) != 1:
            raise Review("Kopierantwort unklar. Verlauf prüfen.")
        receipt = sent[0]
        ids = [row.get("assessment"), (row.get("second") or {}).get("assessment")]
        db.put("assessments25:" + receipt["key"], [k for k in ids if k])
        result["submitted"]=receipt["download"]
        settings["plans"] = {}
        settings["log"] = (
            [{"stamp": now, "files": len(check["files"]), "status": receipt["status"]}] + settings["log"]
        )[:20]
        db.put(KEY + service, settings)
        return "Ein Kopierauftrag · " + receipt["status"]
    settings["plans"] = plans
    db.put(KEY + service, settings)
    return str(len(plans)) + " Kopien zur erneuten Prüfung vorgemerkt" if plans else ""
