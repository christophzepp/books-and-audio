"""Local event history and pack audit ported from ConniptionFit/Powarr
backend/app/services/{malformed_audit,import_matcher}.py. See DISCOVERY24.md.
No requests to import or change media, no inference based on file names alone.
"""

import time
from datetime import UTC, datetime

import music_care as care
from discovery23_manual import protected_item
from music22 import require_window
from music_audio import Review, digest
from third_party.discovery.powarr import _parse_release_numbers

STORE = "musicPackAudit24"
DUE = "musicPackAudit24Due"
EVENTS = {
    "downloadFolderImported",
    "downloadFailed",
    "grabbed",
    "trackFileImported",
    "bookFileImported",
    "episodeFileImported",
    "movieFileImported",
}
DEFAULT = {"hours": 24, "days": 60, "minimum": 90, "anime": True, "anime_minimum": 90}


def instant(date):
    when = datetime.fromisoformat(str(date))
    return (when if when.tzinfo else when.replace(tzinfo=UTC)).timestamp()


def _aired(e):
    try:
        return instant(e.get("airDateUtc")) <= time.time()
    except (ValueError, TypeError, OverflowError, OSError):
        return False


def pack_scope_episodes(
    eps: list[dict], target_seasons: set | None, absolute_range: tuple[int, int] | None = None
) -> list[dict]:
    """Aired episodes a pack release claims to cover — shared by _pack_coverage
    (live scan) and the FI-10 nightly malformed-import audit (re-checking
    already-imported packs), so both agree on what "in scope" means.

    absolute_range (FI-08, opt-in): scopes to episodes whose
    absoluteEpisodeNumber falls in the range instead of season number — for
    an anime batch pack with no season marker at all ("001-100"), season-
    based scoping would instead count against the WHOLE aired show. Episodes
    with no populated absoluteEpisodeNumber are excluded rather than guessed
    at."""
    if absolute_range:
        lo, hi = absolute_range
        return [
            e
            for e in eps
            if _aired(e)
            and e.get("absoluteEpisodeNumber") is not None
            and lo <= e["absoluteEpisodeNumber"] <= hi
        ]
    return [
        e
        for e in eps
        if _aired(e)
        and (e.get("seasonNumber") in target_seasons if target_seasons else (e.get("seasonNumber") or 0) > 0)
    ]


def _pack_label(parsed: dict) -> str:
    if parsed["absolute_range"]:
        lo, hi = parsed["absolute_range"]
        return f"{lo}-{hi} (absolut)"
    if parsed["complete"] and not parsed["pack_seasons"]:
        return "Gesamte Serie"
    seasons = parsed["pack_seasons"] or set()
    if not seasons:
        return "Gesamte Serie"
    lo, hi = min(seasons), max(seasons)
    return f"S{lo:02d}" if lo == hi else f"S{lo:02d}-S{hi:02d}"


def read_history(ctx, cfg, service, pages=5, grabs=False, *, page_number=None):
    if page_number is not None:
        # Keep the entire page for download-wide protection and snapshot validation.
        require_window(ctx)
        args = dict(page=page_number, pageSize=100, sortKey="date", sortDirection="ascending")
        args["include" + care.ARR[service][1].capitalize()] = "true"
        return care.api(cfg, service, "/api/" + care.ARR[service][0] + "/history", args)
    data = []
    for page in range(1, pages + 1):
        require_window(ctx)
        args = {"page": page, "pageSize": 100, "sortKey": "date", "sortDirection": "descending"}
        if grabs:
            args["eventType"] = 1
            args["includeSeries"] = "true"
        result = care.api(cfg, service, "/api/" + care.ARR[service][0] + "/history", args)
        if "page" in result and result["page"] != page:
            raise Review("Reihenfolge der Historie prüfen")
        rows = result["records"]
        if not isinstance(rows, list) or len(rows) > 100:
            raise Review("Unvollständige Historie")
        for row in rows:
            if protected_item(row, cfg) or any(
                protected_item(row.get(k) or {}, cfg)
                for k in ("artist", "album", "book", "movie", "series", "episode", "author")
            ):
                continue
            if row.get("eventType") in EVENTS and (not grabs or row["eventType"] == "grabbed"):
                data.append(row)
        if not rows or len(rows) < 100 or result.get("totalRecords", 0) <= 100 * page:
            break
    return data


def archive(db, ctx, cfg, service, scope, action, p):
    key = "importEvents24:" + service
    saved = db.get(key, {})
    old = saved.get("events", {}) if saved.get("scope") == scope else {}
    new_count = 0
    if action == "pull":
        if not db.config["enabled"] or p.get("confirm") is not True:
            raise Review("Verlaufsimport bestätigen")
        rows = read_history(ctx, cfg, service)
        for row in rows:
            try:
                stamp = int(instant(row.get("date")))
            except (ValueError, TypeError, OSError, OverflowError):
                continue
            if not 0 < stamp <= time.time() + 300:
                continue
            title = care.safe(row.get("sourceTitle") or care.title(row))
            status = row["eventType"]
            ident = digest([scope, row.get("id"), row.get("downloadId"), stamp, status, title])
            if ident not in old:
                new_count += 1
                old[ident] = {"at": stamp, "status": status, "secret": ctx["seal"](title)}
        old = dict(sorted(old.items(), key=lambda x: -x[1]["at"])[:1000])
        if care.profile_scopes(ctx).get(service) != scope:
            raise Review("Dienstprofil geändert")
        db.put(key, {"scope": scope, "events": old})
    page = p.get("page", 1)
    if type(page) is not int or not 1 <= page <= 20:
        raise Review("Seitenzahl prüfen")
    values = sorted(old.values(), key=lambda x: -x["at"])
    result = [
        {"date": e["at"], "status": e["status"], "title": ctx["unseal"](e["secret"])}
        for e in values[50 * (page - 1) : 50 * page]
    ]
    return {"rows": result, "page": page, "total": len(old), "new": new_count}


def options(p):
    cfg = {k: p.get(k, val) for k, val in DEFAULT.items()}
    for key, limit in [("hours", 8760), ("days", 730), ("minimum", 100), ("anime_minimum", 100)]:
        if type(cfg[key]) is not int or not 1 <= cfg[key] <= limit:
            raise Review("Rückblick, Mindestanteil und Zeitabstand prüfen")
    if type(cfg["anime"]) is not bool:
        raise Review("Absolute Nummerierung prüfen")
    return cfg


def read_saved(db, scope):
    saved = db.get(STORE, {})
    if saved.get("scope") != scope:
        saved = {
            "scope": scope,
            "config": DEFAULT,
            "rows": {},
            "dismissed": [],
            "scheduled": False,
            "at": 0,
            "note": "Noch keine Prüfung",
            "checked": 0,
            "skipped": 0,
        }
    return saved


def state(db, ctx, saved):
    rows = []
    for key, row in saved["rows"].items():
        rows.append(
            dict(
                {k: v for k, v in row.items() if k != "secret"},
                id=key,
                title=ctx["unseal"](row["secret"]),
                ignored=key in saved["dismissed"],
            )
        )
    return dict(
        {k: v for k, v in saved.items() if k not in ("dismissed", "scope", "rows")},
        rows=rows,
        revision=digest(saved),
        due=db.get(DUE),
    )


def run(db, ctx, cfg, saved):
    """Adapted from Powarr run_malformed_import_audit with fail-closed queue checks."""
    if not db.config["enabled"] or db.pending():
        raise Review("Aktiven Auftrag abwarten oder Musik aktivieren")
    opts = saved["config"]
    require_window(ctx)
    base = "/api/" + care.ARR["sonarr"][0]
    queue = care.api(
        cfg, "sonarr", base + "/queue", {"page": 1, "pageSize": 500, "includeUnknownSeriesItems": "true"}
    )
    if not isinstance(queue.get("records"), list) or queue.get("totalRecords") != len(queue["records"]):
        raise Review("Keine vollständige Sonarr-Warteschlange")
    active = {str(x["downloadId"]).casefold() for x in queue["records"] if x.get("downloadId")}
    history = read_history(ctx, cfg, "sonarr", grabs=True)
    seen = set()
    cache = {}
    now = time.time()
    cutoff = now - opts["days"] * 86400
    result = {}
    checked = skipped = 0
    for h in history:
        raw = h.get("downloadId")
        series_id = h.get("seriesId")
        title = h.get("sourceTitle") or ""
        if (
            not raw
            or type(series_id) is not int
            or series_id <= 0
            or not isinstance(title, str)
            or len(title) > 512
        ):
            continue
        dl = str(raw).casefold()
        if (series_id, dl) in seen or dl in active:
            continue
        seen.add((series_id, dl))
        try:
            if not cutoff <= instant(h.get("date")) <= now:
                continue
        except (ValueError, OSError, OverflowError):
            continue
        parsed = _parse_release_numbers(title)
        absolute = parsed["absolute_range"]
        if parsed["episode"] is not None or not (parsed["pack_seasons"] or parsed["complete"] or absolute):
            continue
        if absolute and not opts["anime"]:
            continue
        if series_id not in cache:
            if len(cache) >= 20:
                skipped += 1
                continue
            require_window(ctx)
            series = care.api(cfg, "sonarr", base + "/series/" + str(series_id), {})
            if series.get("id") != series_id or protected_item(series, cfg):
                cache[series_id] = None
                continue
            require_window(ctx)
            eps = care.api(cfg, "sonarr", base + "/episode", {"seriesId": series_id})
            if (
                not isinstance(eps, list)
                or len(eps) > 5000
                or any(
                    v.get("seriesId") != series_id
                    or type(v.get("hasFile")) is not bool
                    or protected_item(v, cfg)
                    for v in eps
                )
            ):
                raise Review("Sonarr-Folgendaten unvollständig oder geschützt")
            cache[series_id] = eps
        eps = cache[series_id]
        if not eps:
            skipped += 1
            continue
        scope = pack_scope_episodes(eps, parsed["pack_seasons"], absolute)
        if not scope:
            continue
        checked += 1
        total = len(scope)
        missing = [x for x in scope if not x["hasFile"]]
        mapped = total - len(missing)
        if 100 * mapped >= total * opts["anime_minimum" if absolute else "minimum"]:
            continue
        key = digest([saved["scope"], series_id, dl, title, sorted(str(v["id"]) for v in missing)])
        labels = [
            str(v["absoluteEpisodeNumber"])
            if absolute
            else f"S{int(v['seasonNumber']):02d}E{int(v['episodeNumber']):02d}"
            for v in missing[:60]
        ]
        result[key] = {
            "secret": ctx["seal"](care.safe(title)),
            "scope": _pack_label(parsed),
            "missing": labels,
            "total": total,
            "present": mapped,
            "time": int(instant(h["date"])),
        }
    if care.profile_scopes(ctx).get("sonarr") != saved["scope"]:
        raise Review("Sonarr-Verbindung wurde geändert")
    saved.update(rows=result, at=now, note="Geprüft", checked=checked, skipped=skipped)


def persist(db, saved):
    db.put(STORE, saved)
    db.put(DUE, int(time.time()) + saved["config"]["hours"] * 3600 if saved["scheduled"] else None)


def handle(db, ctx, action, p):
    service = p["service"]
    if service not in care.ARR:
        raise Review("Dienst prüfen")
    cfg, scope = care._profile(ctx, service)
    if action in ("archive", "pull"):
        return archive(db, ctx, cfg, service, scope, action, p)
    if service != "sonarr":
        raise Review("Paketprüfung ist nur in Sonarr verfügbar")
    saved = read_saved(db, scope)
    if action == "state":
        return state(db, ctx, saved)
    if p.get("revision") != digest(saved) or p.get("confirm") is not True:
        raise Review("Prüffunde erneut laden und bestätigen")
    if action in ("run", "save"):
        saved["config"] = options(p)
        if action == "run":
            run(db, ctx, cfg, saved)
        else:
            saved["scheduled"] = True
    elif action == "stop":
        saved["scheduled"] = False
    elif action in ("ignore", "restore"):
        ident = p["id"]
        if ident not in saved["rows"]:
            raise Review("Unbekannter Prüffund")
        dismissed = [k for k in saved["dismissed"] if k != ident]
        if action == "ignore":
            dismissed.append(ident)
        saved["dismissed"] = dismissed[-1000:]
        db.put(STORE, saved)
        return state(db, ctx, saved)
    else:
        raise Review("Prüfaktion unbekannt")
    persist(db, saved)
    return state(db, ctx, saved)


def tick(db, ctx):
    if not db.config["enabled"] or db.pending() or not ctx["media_allowed"]():
        return False
    saved = db.get(STORE, {})
    if not saved.get("scheduled"):
        return False
    if care.profile_scopes(ctx).get("sonarr") != saved["scope"]:
        db.put(DUE, None)
        return False
    try:
        cfg, scope = care._profile(ctx, "sonarr")
        if scope != saved["scope"]:
            raise Review("Profilwechsel")
        run(db, ctx, cfg, saved)
    except (ValueError, TypeError, KeyError, OSError, RuntimeError, AttributeError, OverflowError):
        saved["note"] = "Prüfung unterbrochen. Letzten Stand prüfen."
    persist(db, saved)
    return True
