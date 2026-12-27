"""Local cross-service triage, adapted from Powarr import_funnel.py.
Only complete queue snapshots may close a local case. This never changes Arr.
"""

from __future__ import annotations

import json
import time
from types import SimpleNamespace

import music_care as care
from music22 import require_window
from music_audio import Review, digest

STORE = "queue24:"
LIMIT = 500

# ConniptionFit/powarr backend/app/services/import_funnel.py (revision in NOTICE.md).
# Successful terminal outcomes vs. failure terminal outcomes — everything else
# (suggested, orphan_pending) is still open, not yet counted either way.
_SUCCESS_STATUSES = {"accepted", "auto_resolved"}
_FAILURE_STATUSES = {"rejected", "orphaned", "resolve_failed"}
_QUEUE_STUCK_STATES = ("importPending", "importFailed", "importBlocked")


def _tracked_state(row: SimpleNamespace) -> str:
    """The *arr `trackedDownloadState` this row was stuck at when created, or
    'orphaned' if Powarr's own tracking later found the files gone, or
    'unknown' when neither is available (older rows predate the field)."""
    if row.status == "orphaned":
        return "orphaned"
    try:
        meta = json.loads(row.raw_metadata or "{}")
    except (ValueError, TypeError):
        meta = {}
    state = meta.get("trackedDownloadState")
    return state if state in _QUEUE_STUCK_STATES else "unknown"


def _group_stats(rows: list[SimpleNamespace]) -> dict:
    total = len(rows)
    by_status: dict[str, int] = {}
    for r in rows:
        by_status[r.status] = by_status.get(r.status, 0) + 1

    accepted_or_auto = sum(by_status.get(s, 0) for s in _SUCCESS_STATUSES)
    verified = sum(1 for r in rows if r.status in _SUCCESS_STATUSES and r.verified)
    failed = sum(by_status.get(s, 0) for s in _FAILURE_STATUSES)

    reason_breakdown: dict[str, int] = {}
    for r in rows:
        if r.status not in _FAILURE_STATUSES:
            continue
        reason = _tracked_state(r)
        reason_breakdown[reason] = reason_breakdown.get(reason, 0) + 1

    return {
        "total": total,
        "suggested": by_status.get("suggested", 0),
        "accepted": by_status.get("accepted", 0),
        "auto_resolved": by_status.get("auto_resolved", 0),
        "accepted_or_auto": accepted_or_auto,
        "verified": verified,
        "verified_rate": round(verified / accepted_or_auto, 3) if accepted_or_auto else None,
        "rejected": by_status.get("rejected", 0),
        "orphaned": by_status.get("orphaned", 0),
        "resolve_failed": by_status.get("resolve_failed", 0),
        "closed_external": by_status.get("closed_external", 0),
        "failed": failed,
        "failed_rate": round(failed / total, 3) if total else None,
        "failure_reason_breakdown": reason_breakdown,
    }


def identify(service, scope, row):
    if not row.get("downloadId") and not row.get("id"):
        return None
    return digest(
        [service, scope, row.get("id"), row.get("downloadId"), row.get("episodeId"), row.get("movieId")]
    )


def observe(db, ctx, service, scope, raw, examined):
    if care.profile_scopes(ctx).get(service) != scope:
        raise Review("Dienstprofil geändert")
    now = int(time.time())
    saved = db.get(STORE + service, {})
    cases = {k: c for k, c in saved.items() if c["scope"] == scope and now - c["seen"] < 90 * 86400}
    present = {identify(service, scope, row) for row in raw["records"]}
    total = raw.get("totalRecords")
    full = type(total) is int and total == len(raw["records"]) <= 2000 and None not in present
    # Match before protection filtering. A protected or still-downloading title is not absent.
    for key, c in cases.items():
        if key in present:
            c.pop("missing", None)
            if c["status"] in ("orphan_pending", "orphaned", "closed_external"):
                c.update(status="suggested")
                c.pop('resolved',None)
        elif full and c["status"] in ("suggested", "orphan_pending"):
            if c["status"] == "suggested":
                c.update(status="orphan_pending", missing=now)
            elif now - c["missing"] >= 600:
                c.update(status="closed_external", closed=now)
    new=[]
    for row, item in examined:
        key = identify(service, scope, row)
        if not key:
            continue
        old = cases.get(key, {})
        if not old and item.get("candidate") and not item.get("suspicious"):
            new.append((key,dict(item,queue_id=row.get('id'))))
        status = old.get("status", "suggested")
        if status in ("orphan_pending", "orphaned", "closed_external"):
            status = "suggested"
        if item.get('auto_reject') and status=='suggested':
            status='rejected'
        payload = ctx["seal"](json.dumps([item["title"], item["candidate"]], ensure_ascii=False))
        cases[key] = {
            "scope": scope,
            "seen": now,
            "created": old.get("created", now),
            "status": status,
            "score": item["score"],
            "first_score": item.get("confidence"),
            "second_score": (item.get("second") or {}).get("confidence"),
            "basis":item.get("basis"),
            "suspicious":bool(item.get("suspicious")),
            "encrypted": payload,
            "pair": digest([item["title"],item["candidate"]]),
            "human": old.get("human",False) and old.get("pair")==digest([item["title"],item["candidate"]]) and old.get("status")==status,
            "tracked": row.get("trackedDownloadState"),
            "entry":item.get("entry"),
            "download":item.get("download"),
            "resolved":old.get("resolved"),
            "verified":old.get("verified",False) and old.get("pair")==digest([item["title"],item["candidate"]]),
            "cause": item["cause"],
        }
    db.put(STORE + service, dict(sorted(cases.items(), key=lambda x: -x[1]["seen"])[:LIMIT]))
    if new:
        import decision25
        decision25.schedule(db,ctx,service,scope,new)


def list_cases(db, ctx, service, scope):
    saved = db.get(STORE + service, {})
    now = int(time.time())
    data = []
    for key, c in saved.items():
        if c["scope"] != scope or now - c["seen"] >= 90 * 86400:
            continue
        title, candidate = json.loads(ctx["unseal"](c["encrypted"]))
        data.append(
            {
                "id": key,
                "title": title,
                "candidate": candidate,
                "seen": c["seen"],
                "status": c["status"],
                "cause": c["cause"],
                "score": c["score"],
                "tracked": c["tracked"],
            }
        )
    rows = sorted(data, key=lambda x: -x["seen"])
    summary = _group_stats(
        [
            SimpleNamespace(
                status=x["status"],
                verified=False,
                raw_metadata=json.dumps({"trackedDownloadState": x["tracked"]}),
            )
            for x in rows
        ]
    )
    return {"rows": rows, "summary": summary, "revision": digest([scope, saved])}


def handle(db, ctx, action, p):
    service = p["service"]
    if service not in care.ARR:
        raise Review("Dienst prüfen")
    cfg, scope = care._profile(ctx, service)
    state = list_cases(db, ctx, service, scope)
    if action == "list":
        return state
    if action == "history":
        from discovery23_manual import protected_item

        require_window(ctx)
        result = care.api(
            cfg,
            service,
            "/api/" + care.ARR[service][0] + "/history",
            {"page": 1, "pageSize": 100, "sortKey": "date", "sortDirection": "descending"},
        )
        items = []
        for row in result["records"][:100]:
            if protected_item(row, cfg) or any(
                protected_item(row.get(k) or {}, cfg)
                for k in ("artist", "album", "book", "movie", "series", "episode")
            ):
                continue
            if row.get("eventType") not in (
                "downloadFolderImported",
                "downloadFailed",
                "grabbed",
                "trackFileImported",
                "bookFileImported",
            ):
                continue
            items.append(
                {
                    "title": care.safe(row.get("sourceTitle")),
                    "status": row["eventType"],
                    "date": care.safe(row.get("date")),
                }
            )
        if care.profile_scopes(ctx).get(service) != scope:
            raise Review("Dienstprofil geändert")
        return {"rows": items}
    if action != "mark" or p.get("confirm") is not True or p.get("revision") != state["revision"]:
        raise Review("Prüfliste aktualisieren und Änderung bestätigen")
    ids = p["ids"]
    target = p["target"]
    permitted = {
        "orphaned": {"orphan_pending", "closed_external", "keep"},
        "keep": {"orphan_pending", "closed_external", "orphaned", "rejected", "suggested"},
        "rejected": {"suggested", "keep"},
        "suggested": {"rejected", "keep", "closed_external", "orphaned", "resolve_failed"},
    }
    if (
        target not in permitted
        or not isinstance(ids, list)
        or not 1 <= len(ids) <= 100
        or len(ids) != len(set(ids))
        or set(ids) - {x["id"] for x in state["rows"] if x["status"] in permitted[target]}
    ):
        raise Review("Gültige Einträge für gemeinsamen Prüfstatus auswählen")
    saved = db.get(STORE + service, {})
    if target == "orphaned" and any(not saved[k].get("missing") for k in ids):
        raise Review("Nur in vollständiger Rückmeldung fehlende Aufträge bestätigen")
    for key in ids:
        saved[key]["status"] = target
        saved[key]["human"] = target in ("rejected","orphaned")
        saved[key]["resolved"] = int(time.time()) if target in _FAILURE_STATUSES else None
    db.put(STORE + service, saved)
    return list_cases(db, ctx, service, scope)
