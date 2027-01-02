"""Field-limited facts for the AI router. Advice can never represent a repair grant."""
import math
import re
import time
from ai22 import _clean
from operations22 import digest

TASKS = {
    "library": {"music.quality", "music.import", "series.numbering", "books.catalog",
                "books.match", "audiobooks.match", "podcasts.match", "podcasts.delivery"},
    "server": {"maintenance.server", "maintenance.snapraid", "maintenance.kopia",
               "maintenance.docker", "maintenance.ntfy", "maintenance.repair"},
    "night": {"maintenance.schedule", "maintenance.summary", "maintenance.server",
              "maintenance.snapraid", "maintenance.kopia", "maintenance.docker", "maintenance.ntfy"},
}
RETRYABLE = {"busy", "timeout", "network", "transport", "connection", "rate", "rate_limit",
             "http_429", "http_408", "provider", "unavailable", "temporary", "upstream", "schema"}
PRIVATE_KEY = re.compile(r"(?:^|_)(?:id|ids|uid|uuid|user|host|path|url|name|file|key|token|secret|login|"
                         r"hash|sha|sha256|fingerprint|password|title|artist|album|log|raw|message|detail|"
                         r"address|author|service|version|provider|model|metadata|ref)(?:_|$)")
SYMBOLS = {"status", "code", "check", "master", "phase", "stage", "result", "type", "language",
           "kind", "state", "operation", "reason", "format", "source", "quality", "mode", "error",
           "forecast", "receipts", "backup", "snapraid", "storage", "media", "lidarr_tail", "neutarr_tail",
           "first_risk", "first_issue", "category", "method", "scope", "outcome", "action", "risk", "cause"}
METADATA = {"name", "title", "author", "artist", "album", "series", "year", "number", "season", "episode",
            "language", "format", "edition", "publisher", "quality", "track", "duration"}
STATES = {"new", "review", "approved", "running", "uncertain", "waiting", "held", "manual",
          "failed", "resolved", "open", "completed"}
REDACT = re.compile(r"(?i)(?:[A-Z]:\\|\\{2}|~[/\\])\S+|\b(?:api[ _-]?key|password|passwort|bearer|"
                    r"token|secret|authorization|cookie|credential)\s*[:= ]+\S+|"
                    r"\b(?:sk-|mp_|ghp_)[\w-]+|\b[a-f0-9]{16,}\b|\b[\w.-]+\.(?:lan|local|internal)\b")


def safe(value, limit=260):
    if not isinstance(value, str):
        return ""
    return " ".join(_clean(REDACT.sub("[entfernt]", value[:1500])).split())[:limit]


def task_for(item, area):
    if item.get("key") == "scanner69." + area:
        return "maintenance.repair"
    if area == "media":
        return {"replace": "video.replace", "remux": "video.remux"}.get(item.get("action"), "video.probe")
    if area == "catalog":
        subtitles = item.get("action") == "bazarr" or item.get("evidence", {}).get("check") == "subtitles"
        return "video.subtitles" if subtitles else "video.catalog"
    task = item.get("task", "maintenance.server" if area == "server" else "maintenance.repair")
    return task if task in TASKS.get(area, ()) else "maintenance.repair"


def _number(v):
    return type(v) in (float, int) and abs(v) < 10**18 and math.isfinite(v)


def facts(evidence):
    """No paths, raw logs, local identifiers or free-form metadata in diagnostic metrics."""
    if not isinstance(evidence, dict):
        return []
    out = []
    for key, v in sorted(evidence.items()):
        if key == "fingerprint" and type(v) is bool:
            out.append(f"fingerprint_verified={v}")
            continue
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", key) or PRIVATE_KEY.search(key):
            continue
        if type(v) is bool or _number(v):
            out.append(f"{key}={v}")
        elif key in SYMBOLS and isinstance(v, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,35}", v):
            if safe(v) == v:
                out.append(f"{key}={v}")
        elif key == "audio_tracks" and isinstance(v, list):
            for i, track in enumerate(v[:12]):
                if isinstance(track, str) and re.fullmatch(r"[a-z0-9_]{1,14}:[a-z]{2,3}:[0-9]{1,2}", track):
                    out.append(f"audio_{i+1}={track}")
    return out[:48]


def similarity(item, area):
    categorical = [v for v in facts(item.get("evidence")) if v.partition("=")[0] in SYMBOLS]
    return digest([area, task_for(item, area), item.get("action"), item.get("risk"),
                   item.get("reason"), categorical])


def snapshot(item, area, state, history, learned=None, receipt=None):
    # Older server entries may embed a raw log line. Only freshly projected
    # incident templates have a typed task and may be sent for diagnosis.
    if area == "server" and item.get("task") not in TASKS["server"]:
        return {}
    issue = safe(item.get("reason"))
    evidence = facts(item.get("evidence"))
    if not re.search(r"\w", issue.replace("[entfernt]", "")):
        return {}
    history = [h["state"] for h in (history or [])[-10:] if h.get("state") in STATES]
    if history:
        evidence.insert(0, "Verlauf " + " → ".join(history))
    if learned:
        evidence.insert(0, "Vergleichbare bestätigte Korrektur · " + safe(learned.get("proposal"), 140)
                        + ". Nur als Hinweis verwenden.")
    if receipt:
        evidence.insert(0, "Ergebnis " + safe(receipt.get("state"), 32) + " · " +
                        safe(receipt.get("message"), 170) + " · " + ", ".join(facts(receipt.get("evidence"))[:10]))
    payload = dict(issue=issue, status=state if state in STATES else "review",
                   action=safe(item.get("action"), 40), module=area, context=safe(item.get("proposal"), 220))
    if area == "server" and item.get("category") == "incident":
        # Provider field selection separately controls sharing the service name.
        details = item.get("evidence") or {}
        if details.get("operation") in ("progress_fetch", "music_search", "book_search"):
            from booksources30 import CLIENTS
            svc = details.get("service")
            if isinstance(svc, str) and svc in ("floppy", "lidarr", *CLIENTS):
                payload["service"] = svc
    if evidence:
        payload["evidence"] = " · ".join(evidence)[:1180]
    for key, value in (item.get("metadata") or {}).items():
        if key in METADATA and (isinstance(value, str) or _number(value)):
            payload[key] = safe(value, 120) if isinstance(value, str) else value
    return payload


def advise(ctx, item, area="night", state="review", history=None, *, revision=None,
           learned=None, receipt=None, outcome=False):
    """Send only a bounded snapshot to a dedicated advisory route with per-task grants."""
    task = "maintenance.outcome" if outcome else task_for(item, area)
    payload = snapshot(item, area, state, history, learned, receipt)
    if not payload or (outcome and not receipt) or not item.get("key"):
        ans = dict(ok=False, code="no_data", reason="Konkreter Befund oder Nachweis fehlt.")
    elif "ai_incident" not in ctx:
        ans = dict(ok=False, code="off", reason="Keine Verbindung zur KI-Diagnose.")
    else:
        scope = digest([task, area, item["key"], revision, item.get("details"), item.get("evidence"),
                        item.get("metadata"), item.get("risk"), receipt, payload])
        try:
            ans = ctx["ai_incident"](task, payload, scope)
        except Exception:
            ans = dict(ok=False, code="unavailable", reason="KI-Dienst nicht erreichbar.")
    ok = ans.get("ok") is True
    code = safe(ans.get("code"), 48) or ("ok" if ok else "unknown")
    text = safe(ans.get("reason") or ans.get("message") or ans.get("error"), 800)
    result = dict(task=task, ok=ok, code=code, text=text or ("Bewertung erhalten." if ok else "Bewertung nicht verfügbar."),
                  model=safe(ans.get("model"), 100), provider=safe(ans.get("provider"), 64),
                  cached=ans.get("cached") is True, basis=safe(ans.get("basis"), 32) or "unknown",
                  at=int(ctx["ops"].clock() if ctx.get("ops") else time.time()))
    for key in ("confidence", "cost", "tokens", "input_tokens", "output_tokens"):
        if _number(ans.get(key)):
            result[key] = ans[key]
    if ans.get("warning"):
        result["warning"] = safe(ans["warning"])
    if isinstance(ans.get("second"), dict):
        other = ans["second"]
        result["second"] = dict(ok=other.get("ok") is True, model=safe(other.get("model"), 100),
                                text=safe(other.get("reason") or other.get("error"), 480))
    return result
