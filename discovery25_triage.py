"""Arr queue review adapted from Powarr import matching and rejection workflow.
Local rejection, blocklisting and download removal remain separate permissions.
"""

import re
import time
from pathlib import PurePosixPath

import discovery25_removal as removal
import music_care as care
from discovery23_manual import protected_item, ref, roots, target
from discovery24_imports import SUSPECT
from discovery24_queue import STORE, identify
from discovery25_rules import get as policy
from music22 import require_window
from music_audio import Review, digest
from music_lidarr import origin, positive, request
from third_party.discovery import powarr as engine

NAMES = {"radarr": "movie", "sonarr": "series", "lidarr": "artist", "readarr": "author"}
MODES = {
    "block": "VERÖFFENTLICHUNG SPERREN",
    "client": "DOWNLOAD LÖSCHEN",
    "both": "SPERREN UND LÖSCHEN",
    "missing": "FEHLENDEN EINTRAG ENTFERNEN",
}
ARGS = {
    "pageSize": 100,
    "includeSeries": "true",
    "includeEpisode": "true",
    "includeMovie": "true",
    "includeArtist": "true",
    "includeAuthor": "true",
}


def pages(get):
    first = get("queue", page=1, **ARGS)
    total = first.get("totalRecords")
    rows = first["records"]
    if total is None or not rows or total == len(rows) <= 100:
        return first
    if total < len(rows):
        raise Review("Ungültige Eintragszahl")
    if type(total) is not int or total > 2000 or len(rows) != 100:
        raise Review("Warteschlange unvollständig oder über 2.000 Einträge")
    records = list(rows)
    for n in range(2, (total + 99) // 100 + 1):
        more = get("queue", page=n, **ARGS)
        if more.get("totalRecords") != total or len(more["records"]) != min(100, total - len(records)):
            raise Review("Warteschlange während des Abrufs geändert")
        records.extend(more["records"])
    if len({r.get("id") for r in records}) != total or any(not r.get("id") for r in records):
        raise Review("Doppelte oder fehlende Warteschlangen-ID")
    return dict(first, records=records)


def alternatives(service, row, library, queue):
    if service == "sonarr":
        rows = [
            (
                (r.get("series") or {}).get("title", "")
                + " · "
                + (r.get("episode") or {}).get("title", ""),
                r.get("episodeId"),
                None,
            )
            for r in queue
            if row.get("downloadId") and r.get("downloadId") == row["downloadId"]
        ]
    else:
        render = {
            "radarr": care.title,
            "lidarr": engine._album_display_title,
            "readarr": engine._book_display_title,
        }[service]
        rows = [(render(r), r.get("id"), engine.candidate_year(r)) for r in library]
    picks = []
    for label, ident, year in rows:
        if not label:
            continue
        score = engine.title_similarity(row["title"], label[:200], source_app=service)
        picks.append({"name": care.safe(label), "id": ident, "year": year, "score": round(score, 3)})
    return sorted(picks, key=lambda r: -r["score"])[:10]


def get_arr(ctx, service, cfg):
    def get(path, **params):
        require_window(ctx)
        return care.api(cfg, service, "/api/" + care.ARR[service][0] + "/" + path, params)

    return get


def choices(ctx, service, cfg, scope, key):
    get = get_arr(ctx, service, cfg)
    raw = pages(get)
    items = [x for x in raw["records"] if identify(service, scope, x) == key]
    if len(items) != 1:
        raise Review("Warteschlangeneintrag geändert")
    row = items[0]
    download = row.get("downloadId") or ""
    if (
        not re.fullmatch(r"[A-Za-z0-9._:-]{1,160}", download)
        or not engine._is_stuck(row)
        or row.get("status") != "completed"
        or any(
            protected_item(row.get(k) or {}, cfg)
            for k in ("artist", "album", "book", "movie", "series", "episode")
        )
        or protected_item(row, cfg)
    ):
        raise Review("Nur abgeschlossene, ungeschützte und festhängende Einträge prüfen")
    return row, get, raw


def files(ctx, service, cfg, scope, key):
    row, get, _ = choices(ctx, service, cfg, scope, key)
    entries = get("manualimport", downloadId=row["downloadId"], filterExistingFiles="false")
    if not isinstance(entries, list) or len(entries) > 1000:
        raise Review("Zu viele oder unvollständige Dateien")
    result = []
    for item in entries:
        if protected_item(item, cfg) or item.get("downloadId") not in ("", None, row["downloadId"]):
            continue
        name = PurePosixPath((item.get("path") or "").replace("\\", "/")).name
        result.append(
            {
                "name": care.safe(name),
                "size": item.get("size"),
                "suspicious": bool(engine.find_suspicious_files([item], SUSPECT)),
                "reason": [
                    care.safe(r.get("reason") or r.get("type")) for r in (item.get("rejections") or [])[:10]
                ],
                "episodes": [care.title(e) for e in (item.get("episodes") or [])[:20]],
                "album": care.title(item["album"]) if item.get("album") else "",
            }
        )
    return {"rows": result}


def queue_signature(service, scope, row, records):
    paths = sorted(digest([r.get("id"), r.get("downloadId"), r.get("outputPath")]) for r in records)
    return digest(
        [
            ref(service, row, scope),
            paths,
            row.get("downloadClient"),
            row.get("protocol"),
            row.get("canBeRemoved"),
            row.get("seedTime"),
            row.get("seedRatio"),
            engine._queue_messages(row),
        ]
    )


def proposed(db, ctx, service, cfg, scope, key, mode):
    row, get, raw = choices(ctx, service, cfg, scope, key)
    if service == "lidarr":
        import music_blocks32
        music_blocks32.check(db, row, get=get, url=cfg["url"])
    if mode not in MODES:
        raise Review("Ablehnungsart prüfen")
    case = db.get(STORE + service, {}).get(key, {})
    if (
        case.get("scope") != scope
        or case.get("status") != "rejected"
        or case.get("download") != digest(row["downloadId"])
        or not 0 <= time.time() - case["seen"] < 86400
    ):
        raise Review("Erst aktuell prüfen und ausdrücklich als fehlend oder abgelehnt markieren")
    if (
        engine._within_grace(row, 30)
        or len(raw["records"]) != raw.get("totalRecords")
        or len([r for r in raw["records"] if r.get("downloadId") == row["downloadId"]]) != 1
    ):
        raise Review("Nur einzeln zugeordnete Downloads außerhalb der Schonfrist")
    if get("system/status")["appName"].lower() != service:
        raise Review("Zieldienst prüfen")
    kind = NAMES[service]
    parent = target(row, kind)
    original = get(kind + "/" + str(parent))
    if original["id"] != parent or protected_item(original, cfg):
        raise Review("Elternobjekt ist geschützt")
    download = row["downloadId"]
    entries = get("manualimport", downloadId=download, filterExistingFiles="false")
    if not isinstance(entries, list) or len(entries) > 100:
        raise Review("Dateinachweis fehlt oder zu groß")
    if any(protected_item(x, cfg) or x.get("downloadId") not in ("", None, download) for x in entries):
        raise Review("Paket umfasst geschützte oder andere Daten")
    messages = engine._queue_messages(row).lower()
    denied = engine.find_suspicious_files(
        entries, list(SUSPECT) + policy(db, service, scope)["deny_ext"].split(",")
    )
    if mode == "missing":
        if entries or not any(
            msg in messages
            for msg in (
                "path does not exist",
                "folder not found",
                "directory does not exist",
                "file not found",
                "download missing",
                "no files found",
                "ordner nicht gefunden",
            )
        ):
            raise Review("Fehlender Download ist nicht bestätigt")
    elif not denied and not any(
        x in messages for x in ("corrupt", "damaged", "password protected", "checksum failed")
    ):
        raise Review("Kein belegter Defekt oder gesperrtes Dateiformat")
    if mode in ("client", "both"):
        if (
            row.get("protocol", "").lower() != "usenet"
            or not row.get("downloadClient")
            or not denied
            or len(denied) != len(entries)
            or len(engine.find_suspicious_files(entries, list(SUSPECT))) != len(entries)
            or any(row.get(k) for k in ("seedTime", "seedRatio"))
            or row.get("canBeRemoved") is False
        ):
            raise Review("Clientlöschung nur für eindeutig gesperrte, getrennte Usenet-Dateien")
        path = row.get("outputPath", "")
        root = PurePosixPath(path)
        if (
            not root.is_absolute()
            or len(root.parts) < 3
            or ".." in root.parts
            or any(
                not PurePosixPath(x["path"]).is_relative_to(root) or ".." in PurePosixPath(x["path"]).parts
                for x in entries
            )
            or any(
                (
                    PurePosixPath(r.get("outputPath") or "/").is_relative_to(root)
                    or root.is_relative_to(PurePosixPath(r.get("outputPath") or "/"))
                )
                and r["id"] != row["id"]
                for r in raw["records"]
            )
        ):
            raise Review("Gemeinsam genutzter Downloadpfad")
    if care.profile_scopes(ctx).get(service) != scope or engine.queue_looks_like_quality_covered(messages):
        raise Review("Dienst geändert oder vorhandene Qualität geschützt")
    proposal = {
        "mode": mode,
        "case": key,
        "title": care.title(row),
        "service": service,
        "id": positive(row["id"]),
        "files": [care.safe(x) for x in denied],
        "client": mode in ("client", "both"),
        "block": mode in ("block", "both"),
        "phrase": MODES[mode] + " " + str(row["id"]),
    }
    if proposal["client"]:
        roots(get, db.config["inbox"])
        proposal["_evidence"] = removal.capture(db, ctx, row, entries)
        proposal["_evidence"]["service"] = service
        proposal["_evidence"]["queue_signature"] = queue_signature(service, scope, row, raw["records"])
        proposal["clientKind"] = proposal["_evidence"]["serviceKind"]
    proposal["key"] = digest(
        [
            proposal,
            scope,
            case,
            ref(service, row, scope),
            parent,
            entries,
            messages,
            download,
            row.get("downloadClient"),
            row.get("protocol"),
        ]
    )
    return proposal


def handle(db, ctx, action, p):
    service = p["service"]
    if service not in care.ARR:
        raise Review("Unbekannter Importdienst")
    cfg, scope = care._profile(ctx, service)
    if action == "mismatch":
        from discovery25_history import audit

        return audit(db, ctx, cfg, service, scope, p)
    key = p["case"]
    if action == "coverage":
        if service != "sonarr":
            raise Review("Sonarr erforderlich")
        row, get, _ = choices(ctx, service, cfg, scope, key)
        result = coverage(get, cfg, row)
        if care.profile_scopes(ctx).get(service) != scope:
            raise Review("Profil geändert")
        return result
    if action in ("restore", "keep"):
        import discovery24_queue as queue

        case = db.get(STORE + service, {}).get(key, {})
        if case.get("status") != "rejected" or db.get("triage25:" + key) or p.get("confirm") is not True:
            raise Review("Nur lokal abgelehnte Importe ohne Löschauftrag erneut prüfen")
        if action == "restore":
            row, _, _ = choices(ctx, service, cfg, scope, key)
            if (
                case.get("download") != digest(row["downloadId"])
                or care.profile_scopes(ctx).get(service) != scope
            ):
                raise Review("Veröffentlichung oder Dienst geändert")
        return queue.handle(
            db, ctx, "mark", dict(p, ids=[key], target="suggested" if action == "restore" else "keep")
        )
    if action == "files":
        return files(ctx, service, cfg, scope, key)
    receipt = "triage25:" + key
    if action == "verify":
        if not db.get(receipt) or not db.get(removal.STORE + key):
            raise Review("Kein übermittelter Löschauftrag für diesen Eintrag.")
        return verify_client(db, ctx, service, cfg, scope, key)
    if db.get(receipt):
        raise Review("Dieser Auftrag wurde bereits versendet. In Arr prüfen.")
    plan = proposed(db, ctx, service, cfg, scope, key, p["mode"])
    evidence = plan.pop("_evidence", None)
    if action == "preview":
        db.put("triage25", {"key": plan["key"], "at": time.time()})
        return plan
    old = db.get("triage25", {})
    if (
        action != "confirm"
        or p.get("confirm") is not True
        or p.get("phrase") != plan["phrase"]
        or old.get("key") != plan["key"]
        or p.get("key") != plan["key"]
        or not 0 <= time.time() - old["at"] < 300
        or db.pending()
    ):
        raise Review("Aktuelle Vorschau und ausgeschriebene Bestätigung erforderlich")
    require_window(ctx)
    if care.profile_scopes(ctx).get(service) != scope:
        raise Review("Dienstprofil geändert.")
    if plan["client"]:
        # A long client read may have allowed an unrelated queue item to replace
        # this one. Check Arr once more immediately before recording the intent.
        current, _, raw = choices(ctx, service, cfg, scope, key)
        if (
            len(raw["records"]) != raw.get("totalRecords")
            or queue_signature(service, scope, current, raw["records"]) != evidence["queue_signature"]
            or care.profile_scopes(ctx).get(service) != scope
            or not 0 <= time.time() - old["at"] < 300
        ):
            raise Review("Arr-Warteschlange während der Clientprüfung geändert.")
        require_window(ctx)
        removal.remember(db, ctx, evidence, key, scope, plan["id"])
    db.put(receipt, "unconfirmed")
    db.put("triage25", {})
    params = {
        "blocklist": str(plan["block"]).lower(),
        "removeFromClient": str(plan["client"]).lower(),
        "skipRedownload": "true",
    }
    url = origin(cfg["url"]) + "/api/" + care.ARR[service][0] + "/queue/" + str(plan["id"])
    try:
        status = request(url, params, {"X-Api-Key": cfg["key"]}, method="DELETE", status_only=True)
    except Exception:
        raise Review("Antwort unklar. Nicht erneut senden. Endzustand im Dienst prüfen.") from None
    if plan["client"]:
        if status not in (200, 204):
            raise Review("Antwort unklar. Nur den Endzustand erneut prüfen.")
        return verify_client(db, ctx, service, cfg, scope, key)
    records = pages(get_arr(ctx, service, cfg))
    if (
        status not in (200, 204)
        or records.get("totalRecords") != len(records["records"])
        or any(r["id"] == plan["id"] for r in records["records"])
    ):
        raise Review("Antwort unklar. Nicht erneut senden und im Dienst prüfen.")
    db.put(receipt, "removed")
    return {"removed": True}


def verify_client(db, ctx, service, cfg, scope, key):
    try:
        get = get_arr(ctx, service, cfg)
        if get("system/status")["appName"].lower() != service:
            raise Review("Zieldienst geändert.")
        outcome = removal.verify(db, ctx, key, scope, service, pages(get))
        if care.profile_scopes(ctx).get(service) != scope:
            raise Review("Dienstprofil geändert.")
    except Review as exc:
        raise Review(str(exc) + " Keine erneute Löschung auslösen. Endzustand erneut prüfen.") from None
    except Exception:
        raise Review("Endzustand unklar. Nur die Prüfung wiederholen.") from None
    db.put("triage25:" + key, "removed")
    return outcome


def coverage(get, cfg, row):
    """Powarr import_matcher._pack_coverage with restricted series and batch checks."""
    from discovery24_packs import _pack_label, pack_scope_episodes

    series = target(row, "series")
    parent = get("series/" + str(series))
    if parent.get("id") != series or protected_item(parent, cfg):
        raise Review("Serie geschützt oder geändert")
    parsed = engine._parse_release_numbers(row["title"])
    absolute = parsed["absolute_range"]
    if absolute and parent.get("seriesType") != "anime":
        raise Review("Absolute Zählung nur für Anime")
    if parsed["episode"] is not None or not (parsed["pack_seasons"] or parsed["complete"] or absolute):
        raise Review("Kein eindeutig erkanntes Paket")
    eps = get("episode", seriesId=series)
    if not isinstance(eps, list) or len(eps) > 10000:
        raise Review("Episodenbestand prüfen")
    expected = pack_scope_episodes(eps, parsed["pack_seasons"], absolute)
    by_id = {positive(r["id"]): r for r in expected}
    if (
        not expected
        or len(by_id) != len(expected)
        or any(r["seriesId"] != series or protected_item(r, cfg) for r in expected)
    ):
        raise Review("Keine eindeutige und freigegebene Liste ausgestrahlter Episoden")
    files = get("manualimport", downloadId=row["downloadId"], filterExistingFiles="false")
    if not isinstance(files, list) or len(files) > 1000:
        raise Review("Zu viele Dateien für Einzelprüfung")
    claimed = set()
    report = []
    for f in files:
        if protected_item(f, cfg) or f.get("downloadId") not in (None, "", row["downloadId"]):
            raise Review("Dateizuordnung prüfen")
        episodes = f.get("episodes") or []
        ids = [int(x["id"]) for x in episodes]
        ok = (
            bool(ids)
            and all(x.get("seriesId", series) == series and not protected_item(x, cfg) for x in episodes)
            and set(ids) <= set(by_id)
        )
        if ok and (set(ids) & claimed or len(ids) != len(set(ids))):
            raise Review("Mehrfache Episodenzuordnung prüfen")
        if ok:
            claimed.update(ids)
        report.append(
            {
                "file": care.safe(PurePosixPath(f["path"].replace("\\", "/")).name),
                "episodes": [care.title(by_id[x]) for x in ids] if ok else [],
            }
        )
    return {
        "package": _pack_label(parsed),
        "total": len(by_id),
        "matched": len(claimed),
        "files": report,
        "missing": [care.title(ep) for k, ep in by_id.items() if k not in claimed],
    }
