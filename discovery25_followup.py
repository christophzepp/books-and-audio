"""Delayed Arr cleanup adapted from Powarr deletion_preview and Sonarr/Radarr.
Only a verified matching file deletion enables a separate optional follow-up.
"""

import re
import time

import music_care as care
from music22 import require_window
from music_audio import Review, digest
from music_lidarr import origin, positive, request


def stamps(service, parent):
    fields = {"radarr": ["tmdbId"], "sonarr": ["tvdbId"], "lidarr": ["foreignArtistId"]}[service]
    return digest([service, parent["id"], parent["path"], [parent.get(k) for k in fields]])


def seerr(ctx):
    profile, _ = care._profile(ctx, "seerr")
    skipped = set()
    expected = None
    seen = 0
    for page in range(100):
        require_window(ctx)
        result = care.api(
            profile, "seerr", "/api/v1/request", {"take": 100, "skip": page * 100, "sort": "added"}
        )
        rows = result["results"]
        total = result.get("pageInfo", {}).get("results")
        if (
            not isinstance(rows, list)
            or len(rows) > 100
            or total is not None
            and (type(total) is not int or total < 0 or (page and expected != total))
        ):
            raise Review("Seerr-Antwort unvollständig oder geändert")
        expected = total
        seen += len(rows)
        for row in rows:
            media = row["media"]
            kind = media["mediaType"]
            if kind not in ("movie", "tv"):
                continue
            ids = {k: positive(media[k]) for k in ("tmdbId", "tvdbId") if media.get(k)}
            required = "tmdbId" if kind == "movie" else "tvdbId"
            if not ids.get(required):
                raise Review("Seerr-Anfrage ohne eindeutige Kennung")
            skipped.update((kind, k, v) for k, v in ids.items())
        if seen == total or total is None and not rows:
            return skipped
        if not rows or total is not None and seen > total or len(rows) < 100 and total is not None:
            break
    raise Review("Seerr-Anfragen nicht vollständig geprüft")


def requested(row, kind, blocked):
    typ = "movie" if kind == "Movie" else "tv"
    for k, v in (row.get("ProviderIds") or {}).items():
        if (
            str(k).lower() in ("tmdb", "tvdb")
            and str(v).isdigit()
            and (typ, str(k).lower() + "Id", int(v)) in blocked
        ):
            return True
    for entry in [*(row.get("Guid") or []), {"id": row.get("guid", "")}]:
        m = re.fullmatch(r"(tmdb|tvdb)://(\d+)", str(entry.get("id")))
        if m and (typ, m[1] + "Id", int(m[2])) in blocked:
            return True
    return False


def stage(db, ctx, p):
    import discovery24_cleanup as disposal

    hist = db.get(disposal.LOG, [])
    scope = disposal.scope(db, ctx)
    if db.get(disposal.GRANT, {}).get("scope") != scope or db.pending():
        raise Review("Aktive Freigabe und abgeschlossene Aufträge erforderlich")
    matches = [
        r
        for r in hist
        if r.get("receipt") == p["receipt"] and r["scope"] == scope and r["status"] == "Bestätigt"
    ]
    if len(matches) != 1:
        raise Review("Verifizierter Auftrag fehlt")
    receipt = matches[0]
    if receipt.get("next") or not 0 <= time.time() - receipt["at"] < 7 * 86400:
        raise Review("Auftrag abgelaufen oder Folgeschritt schon gesendet")
    app = receipt["arr"]
    cfg, _ = care._profile(ctx, app)
    parent = positive(receipt["parent"])
    name = care.ARR[app][1]
    prefix = "/api/" + care.ARR[app][0] + "/"

    def read(path, **params):
        require_window(ctx)
        return care.api(cfg, app, prefix + path, params)

    route = name + "/" + str(parent)
    row = read(route)
    if (
        row.get("id") != parent
        or stamps(app, row) != receipt.get("parent_stamp")
        or care.protected(dict(row, monitored=False), cfg)
        or read("queue", page=1, pageSize=1)["totalRecords"] != 0
        or read("system/status")["appName"].lower() != app
    ):
        raise Review("Elternobjekt, Schutzregel oder Warteschlange geändert")
    disposal.guards(ctx, app, row, care.profile_scopes(ctx))
    command = p["command"]
    if command not in ("stop", "drop"):
        raise Review("Folgeschritt prüfen")
    if command == "stop" and row.get("monitored") is not True:
        raise Review("Überwachung ist bereits beendet")
    if command == "drop" and row.get("monitored") is not False:
        raise Review("Zuerst Überwachung beenden")
    if app == "radarr":
        if row.get("hasFile") is not False or row.get("movieFileId") or row.get("movieFile"):
            raise Review("Filmdatei vorhanden")
    elif app == "sonarr":
        episodes = read("episode", seriesId=parent)
        if (
            read("episodefile", seriesId=parent) != []
            or not isinstance(episodes, list)
            or any(
                x.get("seriesId") != parent or x.get("hasFile") is not False or care.protected(x, cfg)
                for x in episodes
            )
        ):
            raise Review("Serienbestand oder aktive Episode schützen")
    else:
        albums = read("album", artistId=parent)
        if (
            read("trackfile", artistId=parent) != []
            or not isinstance(albums, list)
            or any(x.get("artistId") != parent or care.protected(x, cfg) for x in albums)
        ):
            raise Review("Alben oder aktive Überwachung schützen")
    if scope != disposal.scope(db, ctx):
        raise Review("Profile geändert")
    label = "ÜBERWACHUNG BEENDEN" if command == "stop" else "LEEREN EINTRAG ENTFERNEN"
    result = {
        "title": care.title(row),
        "id": parent,
        "app": app,
        "key": digest([scope, row, receipt, command]),
        "phrase": label + " " + str(parent),
        "command": command,
    }
    return hist, receipt, result, cfg, prefix + route, row


def handle(db, ctx, action, p):
    import discovery24_cleanup as disposal

    hist, entry, plan, cfg, path, row = stage(db, ctx, p)
    if action == "preview":
        db.put("follow25", {"key": plan["key"], "at": time.time()})
        return plan
    old = db.get("follow25", {})
    if (
        action != "confirm"
        or p.get("key") != plan["key"]
        or old.get("key") != plan["key"]
        or p.get("confirm") is not True
        or p.get("phrase") != plan["phrase"]
        or not 0 <= time.time() - old["at"] < 300
    ):
        raise Review("Folgeschritt erneut bestätigen")
    require_window(ctx)
    entry["next"] = "Antwort prüfen"
    db.put(disposal.LOG, hist)
    url = origin(cfg["url"]) + path
    headers = {"X-Api-Key": cfg["key"]}
    if plan["command"] == "stop":
        request(url, {}, headers, data=dict(row, monitored=False), method="PUT")
        after = request(url, {}, headers)
        if after.get("monitored") is False and stamps(plan["app"], after) == entry["parent_stamp"]:
            entry["next"] = "Überwachung beendet"
    else:
        params = {"deleteFiles": "false", "addImportExclusion": "false"}
        if plan["app"] == "sonarr":
            params["addImportListExclusion"] = "false"
        status = request(url, params, headers, method="DELETE", status_only=True)
        if status in (200, 204) and request(url, {}, headers, status_only=True) == 404:
            entry["next"] = "Leerer Eintrag entfernt"
    db.put(disposal.LOG, hist)
    return disposal.state(db, ctx)
