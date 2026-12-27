"""Powarr llm_assist.py + llm_match_log.py adapted for Books & Audio's
task routing, data-release settings and scoped service profiles."""

import json
import re
import time
from collections import Counter

import music_care as care
from music_audio import Review, digest
from third_party.discovery import powarr as engine

KEY = "reviewPolicies25:"
LOG = "reviewSignals25"
DEFAULT = {
    "template": "",
    "capacity": "normal",
    "style": "numeric",
    "trim": False,
    "title_cap": 0.8,
    "refine": False,
    "per_file": False,
    "mark_success": False,
    "retain": False,
    "replay": False,
    "confidence_floor": 0.0,
    "quiet_start": 0,
    "quiet_end": 0,
    "tags": "",
    "deny_ext": "",
    "reject_unsafe": False,
    "files_per_pack": 3,
}
STYLES = {
    "numeric": "Nenne eine Konfidenz zwischen 0 und 1 und eine knappe Begründung.",
    "classified": "Beschreibe die Sicherheit als hoch, mittel oder niedrig in der Begründung. Gib weiterhin eine numerische Konfidenz an.",
    "strict": "Bei mehrdeutiger Ausgabe keine Zuordnung vornehmen. Nur konkrete Übereinstimmungen begründen.",
}
SIZES = {"small": (80, 240), "normal": (160, 640), "large": (240, 1100)}
FIELDS = ("release", "candidate", "context", "service", "score")
HINTS = {
    "sonarr": "Staffel, Folge und Ausstrahlung vergleichen. Absolute Nummern gesondert prüfen.",
    "radarr": "Originaltitel, Alternativtitel und Jahr vergleichen. Neuverfilmungen trennen.",
    "lidarr": "Interpret und Album unabhängig voneinander abgleichen. Veröffentlichungsgruppe ausklammern.",
    "readarr": "Autor, Werk und Ausgabe vergleichen. Serienband und Sprache berücksichtigen.",
}


def compact_det_summary(
    match_rationale: str, heuristic_confidence: float | None, *, pack_label: str | None = None
) -> str:
    """Compress a prose match_rationale into a short structured line for LLM context."""
    parts = []
    if heuristic_confidence is not None:
        parts.append(f"heuristic={heuristic_confidence:.2f}")
    if pack_label:
        parts.append(f"pack={pack_label}")
    # Pull common tokens from the rationale without shipping the whole essay
    low = (match_rationale or "").lower()
    for label, needles in (
        ("title", ("title", "similarity")),
        ("numeric", ("episode", "season", "absolute", "s0", "numeric")),
        ("coverage", ("coverage", "mapped", "entire-season")),
        ("capped", ("capped", "title-only")),
    ):
        if any(n in low for n in needles):
            parts.append(label)
    # Keep a short slice of the original for any unique detail. The rationale is
    # Markdown bullets since v0.37.3 — flatten to plain prose for the prompt.
    snippet = (match_rationale or "").replace("\n- ", "; ").replace("**", "").lstrip("- ").replace("\n", " ")
    if len(snippet) > 180:
        snippet = snippet[:179].rstrip() + "…"
    if snippet:
        parts.append(f"notes={snippet}")
    return " | ".join(parts) if parts else "heuristic=unknown"


def options(p):
    cfg = {k: p.get(k, v) for k, v in DEFAULT.items()}
    for key, v in DEFAULT.items():
        check = cfg[key]
        if type(v) is float:
            if type(check) not in (int, float) or not 0 <= check <= 1:
                raise Review("Ungültiger Schwellenwert")
        elif type(v) != type(check):
            raise Review("Option prüfen · " + key)
    if (
        cfg["style"] not in STYLES
        or cfg["capacity"] not in SIZES
        or len(cfg["template"]) > 600
        or len(cfg["tags"]) > 200
        or not 1 <= cfg["files_per_pack"] <= 10
        or not 0 <= cfg["quiet_start"] <= 23
        or not 0 <= cfg["quiet_end"] <= 23
    ):
        raise Review("Größe, Stil, Uhrzeit und Auftragsgrenzen prüfen")
    raw = re.sub(r"\{(?:release|candidate|context|score|service)\}", "", cfg["template"])
    if (
        "{" in raw
        or "}" in raw
        or care.SECRET_PATTERN.search(raw)
        or any(ord(x) < 32 and x != "\n" for x in raw)
    ):
        raise Review("Unbekannter Platzhalter oder vertrauliche Daten in der Vorlage")
    if cfg["tags"] and not all(re.fullmatch(r"\d{1,8}", x.strip()) for x in cfg["tags"].split(",")):
        raise Review("Bibliotheken mit numerischen Tag-IDs protokollieren")
    if (
        len(cfg["deny_ext"]) > 200
        or cfg["deny_ext"]
        and not all(re.fullmatch("[a-z0-9]{1,10}", x.strip()) for x in cfg["deny_ext"].split(","))
    ):
        raise Review("Dateiendungen klein und ohne Punkt angeben")
    return cfg


def get(db, service, scope):
    saved = db.get(KEY + service, {})
    return DEFAULT | saved["config"] if saved.get("scope") == scope else DEFAULT


def in_window(cfg):
    start, end = cfg["quiet_start"], cfg["quiet_end"]
    now = time.localtime().tm_hour
    return start == end or (start <= now < end if start < end else now >= start or now < end)


def filtered(cfg, row):
    if not cfg["tags"]:
        return False
    wanted = {x.strip() for x in cfg["tags"].split(",")}
    return not any(
        str(v) in wanted
        for item in [
            row,
            *[row.get(k) or {} for k in ("artist", "author", "series", "movie", "album", "book")],
        ]
        for v in item.get("tags") or []
    )


def evidence(db, service, scope):
    valid = [
        r
        for r in db.get("musicJudgments23", [])
        if r["service"] == service
        and r["scope"] == scope
        and r["resolution"] in ("accepted", "rejected")
        and r["agrees"] is not None
        and time.time() - r["at"] < 90 * 86400
    ]
    missed = sum(r["resolution"] == "accepted" and not r["agrees"] for r in valid)
    wrong = sum(r["resolution"] == "rejected" and r["agrees"] for r in valid)
    suggestion = ""
    if len(valid) >= 3:
        if wrong > missed:
            suggestion = (
                "Früher wurden falsche Treffer bestätigt. Bei fehlenden eindeutigen Merkmalen enthalten."
            )
        elif missed > wrong:
            suggestion = "Früher wurden richtige Treffer übersehen. Prüfe Schreibvarianten und trenne sie von Widersprüchen."
    return {"samples": len(valid), "missed": missed, "wrong": wrong, "suggestion": suggestion}


def prompt(db, service, scope, row):
    cfg = get(db, service, scope)
    size, budget = SIZES[cfg["capacity"]]
    title = care.safe(row["title"])
    label = care.safe(row["candidate"])
    notes = compact_det_summary(
        " ".join(row.get("notes", [])), row.get("score"), pack_label="Paket" if row.get("package") else None
    )
    if service == "lidarr":
        checks = engine.music_title_checks(title, label)
        if checks:
            notes = "Interpret " + checks["artist"] + ", Album " + checks["album"] + ". " + notes
    data = {
        "release": title[:size],
        "candidate": label[:size],
        "context": notes[:size],
        "service": service,
        "score": str(row["score"]),
    }
    suggestion = evidence(db, service, scope)["suggestion"] if cfg["refine"] else ""
    # Port of build_review_prompt. A single substitution pass never interprets braces in media titles.
    template = cfg["template"] or "{context}"
    expanded = re.sub(r"\{([a-z]+)\}", lambda x: data[x[1]], template)
    context = " ".join(x for x in [HINTS[service], STYLES[cfg["style"]], suggestion, expanded] if x)[:budget]
    question = {
        "title": title[:size],
        "candidates": [
            {"id": "first", "title": label[:size]},
            {
                "id": "mismatch",
                "title": "Keine Übereinstimmung. Der Vorschlag bezeichnet ein anderes Werk oder eine andere Ausgabe."[
                    :size
                ],
            },
        ],
    }
    if cfg != DEFAULT:
        question.update(context=context)
    return cfg, question


def suspect(row, extra=""):
    """Apply Powarr's extension check to every file and client path variant."""
    from discovery23_manual import DENY
    from discovery24_imports import SUSPECT

    deny = [*DENY, *SUSPECT, *[k.strip() for k in extra.split(",") if k.strip()]]
    files = row.get("files")
    if files is None:
        files = []
    if not isinstance(files, list):
        return True

    def paths():
        for item in [row, *files]:
            if isinstance(item, str):
                item = {"path": item}
            if not isinstance(item, dict):
                raise Review("Ungültige Dateiliste")
            for name in ("path", "relativePath", "name", "filename", "fileName", "title", "outputPath"):
                value = item.get(name)
                if isinstance(value, str) and value:
                    yield {"path": value.replace(chr(92), "/").rstrip(" .")}

    return bool(engine.find_suspicious_files(paths(), deny))


def classify(row, service, cfg):
    if cfg["trim"]:
        row["notes"].append("Freigabegruppe vor dem Vergleich ausgeklammert")
    if row.get("package"):
        row["basis"] = (
            "Nummerierung"
            if any("season" in n.lower() or "absolute" in n.lower() for n in row["notes"])
            else "Paketdaten"
        )
    elif any(
        x in " ".join(row["notes"]).lower()
        for x in ("title only", "title-only", "titel ohne", "nur titel", "no year")
    ):
        row["basis"] = "Nur Titel"
        row["score"] = min(row["score"], cfg["title_cap"])
    elif row["candidate"]:
        row["basis"] = "Katalog"
    else:
        row["basis"] = "Offen"


def record(db, ctx, service, scope, row, cfg, task, answer, duration, verdict, parsed, question):
    from ai22 import _clean

    now = int(time.time())
    history = [v for v in db.get(LOG, []) if now - v["at"] <= 90 * 86400]
    data = {
        "task": task,
        "at": now,
        "scope": scope,
        "service": service,
        "ms": duration,
        "parsed": parsed,
        "agrees": verdict,
        "provider": care.safe(answer.get("provider")),
        "model": care.safe(answer.get("model")),
        "length": len(json.dumps(question, ensure_ascii=False)),
        "version": digest(cfg)[:12],
    }
    if cfg["retain"]:
        # Store only the validated response fields. Never expose raw provider transport envelopes.
        payload = {
            k: _clean(str(answer[k])) for k in ("reason", "confidence", "candidate_id", "ok") if k in answer
        }
        data["response"] = ctx["seal"](json.dumps(payload, ensure_ascii=False))
    db.put(LOG, ([data] + history)[:500])


def state(db, ctx, service, scope):
    cfg = get(db, service, scope)
    log = [
        r
        for r in db.get(LOG, [])
        if r["service"] == service and r["scope"] == scope and time.time() - r["at"] < 90 * 86400
    ]
    return {
        "config": cfg,
        "revision": digest([scope, cfg]),
        "sample": evidence(db, service, scope),
        "tokens": list(FIELDS),
        "count": len(log),
        "errors": sum(not x["parsed"] for x in log),
        "retained": sum(bool(x.get("response")) for x in log),
        "ms": round(sum(x["ms"] for x in log) / max(len(log), 1)),
        "models": dict(Counter(x.get("model") or "Unbekannt" for x in log)),
    }


def handle(db, ctx, action, p):
    service = p["service"]
    if service not in care.ARR:
        raise Review("Arr-Profil wählen")
    _, scope = care._profile(ctx, service)
    view = state(db, ctx, service, scope)
    if action == "get":
        return view
    if p.get("revision") != view["revision"] or p.get("confirm") is not True:
        raise Review("Profil neu laden und bestätigen")
    if action == "save":
        cfg = options(p["config"])
        if view["config"]["replay"] and not cfg["replay"]:
            from replay25 import purge
            purge(db,service,scope)
        if view["config"] != cfg:
            db.put("copyAuto25:" + service, {})
        db.put(KEY + service, {"scope": scope, "config": cfg})
        return state(db, ctx, service, scope)
    if action == "replay":
        if not view["config"]["replay"]:
            raise Review("Rohprotokoll ist deaktiviert")
        from replay25 import export
        return export(db,ctx,service,scope,p)
    if action in ("records", "erase"):
        events = db.get(LOG, [])
        valid = [
            x
            for x in events
            if x["service"] == service and x["scope"] == scope and time.time() - x["at"] < 90 * 86400
        ]
        if action == "erase":
            from replay25 import purge
            purge(db,service,scope)
            db.put(LOG, [r for r in events if r["scope"] != scope or r["service"] != service])
            return state(db, ctx, service, scope)
        rows = []
        for item in valid:
            row = {k: v for k, v in item.items() if k not in ("scope", "response")}
            if item.get("response"):
                row.update(json.loads(ctx["unseal"](item["response"])))
            rows.append(row)
        return {"rows": rows}
    raise Review("Unbekannte Prüfregel")
