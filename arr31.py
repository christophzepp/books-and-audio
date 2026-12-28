"""Profile-bound Arr imports, release decisions and scheduled soundtrack matching.

Adapted from Powarr and Tubifarry. See PARITY31-ARR.md for upstream methods.
The public actions never accept a file path, a command body or an API route.
"""

import json
import secrets
import time
from pathlib import PurePosixPath

import discovery23_manual as manual
import discovery24_cleanup as disposal
import discovery24_queue as cases
import discovery25_followup as follow
import discovery25_rules as rules
import discovery25_triage as triage
import imports25 as maintenance
import imports25_queue as cleaner
import music_care as care
import music_blocks32 as blocks
from music22 import require_window
from music_audio import Review, digest
from music_lidarr import origin, positive, request
from third_party.discovery import powarr as engine

OPTIONS = dict(
    move=False,
    quality=[],
    quality_remove=False,
    queue="off",
    when="defect",
    auto_clean=False,
    retry=False,
    sources=[],
    new_artists=False,
    quality_profile=0,
    metadata_profile=0,
    minutes=60,
)
CONFIG, JOBS, DUE, PREVIEW = ("arr31." + name for name in ("config", "jobs", "due", "preview"))
WAITING = "Vorgemerkt"
FAILURES = (ValueError, KeyError, TypeError, AttributeError, OSError, RuntimeError, IndexError)
MODES = {
    "file": "Nur Datei",
    "stop": "Überwachung beenden",
    "season": "Staffel nicht mehr überwachen",
    "drop": "Leeren Eintrag entfernen",
}
ACTIONS = {
    "copy": "Kopieren",
    "move": "Verschieben",
    "quality": "Qualität ablehnen",
    "delete": "Löschen",
    "queue": "Lidarr bereinigen",
    "scores": "Soundtrack aufnehmen",
}
QUEUE = {
    "off": "Aus",
    "block": "Lokal sperren, Warteschlange und Client behalten",
    "remove": "Entfernen",
    "both": "Sperren und entfernen",
}


def scope(db, ctx):
    return digest(
        [
            db.config,
            care.profile_scopes(ctx),
            db.get("discovery"),
            db.get("clients"),
            db.get("imports25.profile"),
            db.get(disposal.GRANT),
            db.get("auto"),
            db.get("tested"),
            [db.get("manual23:" + s) for s in manual.KINDS],
            [db.get(rules.KEY + s) for s in care.ARR],
        ]
    )


def profile(db, ctx):
    stored = db.get(CONFIG, {})
    key = scope(db, ctx)
    cfg = stored.get("options", OPTIONS) if stored.get("scope") == key else OPTIONS
    if cfg["queue"] == "block" and cfg["retry"]:
        cfg = dict(cfg, retry=False)
    return cfg, digest([stored, key])


def validate(db, ctx, raw):
    if (
        not isinstance(raw, dict)
        or set(raw) - OPTIONS.keys()
        or any(type(value) is not type(OPTIONS[key]) for key, value in raw.items())
    ):
        raise Review("Ungültige Arr-Einstellungen")
    cfg = OPTIONS | raw
    if cfg["queue"] == "block":
        cfg["retry"] = False
    for name, possible in [("sources", ("sonarr", "radarr")), ("quality", care.ARR)]:
        items = cfg[name]
        if (
            len(items) > len(possible)
            or any(type(x) is not str or x not in possible for x in items)
            or len(set(items)) != len(items)
        ):
            raise Review("Dienste einzeln auswählen")
    if (
        not 30 <= cfg["minutes"] <= 10080
        or cfg["queue"] not in QUEUE
        or cfg["when"] not in ("defect", "missing", "metadata", "always")
        or any(not 0 <= cfg[key] <= 2147483647 for key in ("metadata_profile", "quality_profile"))
        or cfg["retry"]
        and cfg["queue"] not in ("block", "both")
        or cfg["auto_clean"]
        and cfg["queue"] == "off"
    ):
        raise Review("Intervall, Warteschlangenmodus oder Ersatzsuche prüfen")
    if set(cfg["quality"]) - care.profile_scopes(ctx).keys():
        raise Review("Arr-Verbindung fehlt")
    for s in cfg["sources"]:
        if not db.config["recommendations"] or not db.get("discovery", {}).get(s, {}).get("secret"):
            raise Review("Musikvorschläge und Soundtrack-Quelle einrichten")
    if cfg["new_artists"] and not (cfg["metadata_profile"] and cfg["quality_profile"]):
        raise Review("Für neue Künstler beide Profil-IDs angeben")
    return cfg


def movement(db, ctx, get, service, signature, current, download, body, summary):
    from discovery25_removal import capture

    raw = triage.pages(get)
    rows = raw["records"]
    matches = [
        r for r in rows if manual.ref(service, r, signature) == current and r.get("downloadId") == download
    ]
    if len(matches) != 1 or len(rows) != raw["totalRecords"] or summary["covered"]:
        raise Review("Teilimporte oder geteilte Quellen nur kopieren")
    row = matches[0]
    folder = PurePosixPath(row["outputPath"])
    if row.get("protocol") != "usenet" or any(
        not r.get("outputPath")
        or folder.is_relative_to(r["outputPath"])
        or PurePosixPath(r["outputPath"]).is_relative_to(folder)
        for r in rows
        if r.get("downloadId") != download
    ):
        raise Review("Download wird noch benötigt oder ist nicht eindeutig")
    entries = [
        dict(path=f["path"], size=v["size"]) for f, v in zip(body["files"], summary["files"], strict=True)
    ]
    return capture(db, ctx, row, entries)


def is_quality_downgrade(candidates):
    # Powarr import_matcher.is_quality_downgrade
    if not candidates:
        return False
    for candidate in candidates:
        if not engine.file_is_covered(candidate):
            return False
    return True


def case_plan(db, ctx, cfg, kind, svc, key, *, observed=None):
    if svc not in (care.ARR if kind == "quality" else manual.KINDS):
        raise Review("Dienst unterstützt diesen Import nicht")
    conn, stamp = care._profile(ctx, svc)
    policy = rules.get(db, svc, stamp)
    saved = db.get(cases.STORE + svc, {}).get(key, {})
    if observed and kind == "quality" and not saved:
        saved = dict(
            scope=stamp,
            status="suggested",
            seen=time.time(),
            download=digest(observed["downloadId"]),
            entry=manual.ref(svc, observed, stamp),
        )
    if (
        saved.get("scope") != stamp
        or saved.get("suspicious")
        or saved.get("status") != "suggested"
        or not 0 <= time.time() - saved["seen"] < 86400
        or not rules.in_window(policy)
    ):
        raise Review("Aktuellen, ungeschützten Vorschlag im Zeitfenster wählen")
    row, get, raw = triage.choices(ctx, svc, conn, stamp, key)
    if svc == "lidarr":
        blocks.check(db, row, url=conn["url"], get=get)
    if (
        rules.filtered(policy, row)
        or rules.suspect(row, policy["deny_ext"])
        or saved.get("download") != digest(row["downloadId"])
        or svc != "lidarr"
        and saved.get("entry") != manual.ref(svc, row, stamp)
    ):
        raise Review("Eintrag oder Freigabe geändert")
    if kind == "quality":
        if (
            len(raw["records"]) != raw["totalRecords"]
            or get("system/status")["appName"].lower() != svc
            or engine._within_grace(row, 5)
            or sum(r.get("downloadId") == row["downloadId"] for r in raw["records"]) != 1
        ):
            raise Review("Wartezeit, Dienst oder Mehrfachzuordnung prüfen")
        kind = triage.NAMES[svc]
        target = manual.target(row, kind)
        parent = get(kind + "/" + str(target))
        if parent["id"] != target or manual.protected_item(parent, conn):
            raise Review("Elternobjekt ist geschützt")
        if any(
            log.get("service") == svc
            and log.get("download") == saved["download"]
            and log.get("status") in ("Eingereicht", "Unbestätigt")
            for log in db.get("manualLog23", [])
        ):
            raise Review("Import ist bereits eingereicht")
        if svc == "lidarr" and cfg["quality_remove"]:
            from music22 import identity

            bound = db.job(identity(db.config, row))
            if blocks.local_policy(db, ctx, row, defect=bool(bound and bound.get("defect"))):
                raise Review("Lokale Sperrregel schützt diesen Eintrag vor der Entfernung.")
            if (
                origin(conn["url"]) != origin(db.config["url"])
                or bound
                and (
                    bound["status"] != "review"
                    or any(bound.get(k) for k in ("work", "sent_at", "block_requested"))
                )
            ):
                raise Review("Aktiver Musikimport oder abweichende Dienstadresse")
        files = get("manualimport", downloadId=row["downloadId"], filterExistingFiles="false")
        if (
            not isinstance(files, list)
            or len(files) > 100
            or any(
                f.get("downloadId") not in ("", None, row["downloadId"]) or manual.protected_item(f, conn)
                for f in files
            )
            or rules.suspect(dict(files=files), policy["deny_ext"])
            or not (
                is_quality_downgrade(files)
                if files
                else engine.queue_looks_like_quality_covered(engine._queue_messages(row))
            )
        ):
            raise Review("Bestehende gleichwertige oder bessere Ausgabe nicht eindeutig bestätigt")
        detail = "Kein Upgrade · " + (
            "Arr-Eintrag entfernen, Download behalten" if cfg["quality_remove"] else "nur Vorschlag ablehnen"
        )
        return dict(
            title=care.title(row),
            detail=detail,
            proof=digest([triage.queue_signature(svc, stamp, row, raw["records"]), files, stamp, target]),
        ), (conn, get, row)
    move = kind == "move"
    if move and not cfg["move"]:
        raise Review("Verschieben zuerst freigeben")
    args = dict(service=svc, entry=saved["entry"])
    check = manual.dispatch(db, ctx, args, False, inspect_only=True, package31=True, move31=move)
    detail = " · ".join(v["file"] + " → " + ", ".join(v["targets"]) for v in check["files"])
    if check["covered"]:
        detail += f" · {check['covered']} bereits vorhanden"
    return dict(title=check["title"], detail=detail, proof=check["key"]), args


def reject(db, ctx, cfg, item, data):
    svc, key = item["service"], item["ref"]
    conn, get, row = data
    saved = db.get(cases.STORE + svc)
    if cfg["quality_remove"]:
        qid = positive(row["id"])
        if any(c["status"] not in ("completed", "failed", "aborted", "cancelled") for c in get("command")):
            raise Review("Arr-Dienst ist beschäftigt")
        require_window(ctx)
        status = request(
            origin(conn["url"]) + "/api/" + care.ARR[svc][0] + "/queue/" + str(qid),
            dict(removeFromClient="false", blocklist="false", skipRedownload="true", changeCategory="false"),
            {"X-Api-Key": conn["key"]},
            method="DELETE",
            status_only=True,
        )
        after = triage.pages(get)
        if (
            status not in (200, 204)
            or len(after["records"]) != after["totalRecords"]
            or any(r["id"] == qid for r in after["records"])
        ):
            raise Review("Entfernung in Arr prüfen")
    saved[key].update(
        status="rejected", cause="not_an_upgrade", resolved=int(time.time()), quality_downgrade=True
    )
    db.put(cases.STORE + svc, saved)
    return "Abgelehnt · Client unverändert"


def check_import(row, when, defect=False):
    """Tubifarry CheckImport. Always applies only to actual import failures."""
    if row.get("trackedDownloadState") != "importFailed" or row.get("status") != "completed":
        return False
    if when == "defect":
        return defect
    if when == "always":
        return True
    messages = [
        m.casefold()
        for sm in row.get("statusMessages") or []
        for m in sm.get("messages") or []
        if isinstance(m, str)
    ]
    phrases = {
        "missing": ("has missing tracks", "fewer tracks than existing release"),
        "metadata": (
            "album match is not close enough",
            "couldn't find similar album",
            "has unmatched tracks",
            "worst track match",
        ),
    }
    return any(s in m for m in messages for s in phrases.get(when, ()))


def queue_plans(db, ctx, api, cfg):
    if cfg["queue"] == "off":
        raise Review("Aktion für fehlgeschlagene Importe auswählen")
    base = maintenance.settings(db)
    effective = maintenance.validate(db, dict(base, block_policy=cfg["queue"], when="always", replace=False))
    if not maintenance.permitted(db, effective):
        raise Review("Getestete Importpflege und bestätigte Clientprofile erforderlich")
    observed, _ = maintenance.observe(db, ctx, api, effective, time.time(), "queue", "")
    fresh = {r["id"]: r for r in api.queue()}
    found = {}
    for entry in observed.values():
        if (
            entry.get("action") != "queue"
            or entry.get("mode") != cfg["queue"]
            or entry.get("kind") not in ("failed", "defect", "low", "filtered")
        ):
            continue
        row = fresh.get(entry["id"], {})
        job = db.job(entry["job"])
        if not job or not check_import(row, cfg["when"], entry["kind"] == "defect"):
            continue
        if entry["client_delete"] and cfg["queue"] == "block":
            raise Review("Clientdateien geschützt")
        detail = QUEUE[cfg["queue"]] + (
            " · Clientdateien entfernen" if entry["client_delete"] else " · Clientdateien behalten"
        )
        if entry.get("local_scope"):
            detail += " · " + entry["local_scope"]
        if cfg["retry"] and cfg["queue"] == "both":
            detail += " · begrenzte Ersatzsuche"
        found[entry["job"]] = (
            dict(
                title=care.safe(entry["title"]),
                detail=detail,
                proof=digest([entry, row.get("statusMessages")]),
            ),
            (effective, entry),
        )
    return found


def clean(db, ctx, api, cfg, data):
    effective, entry = data
    if effective["dry"] or not maintenance.permitted(db, effective):
        raise Review("Importpflege im Testmodus oder nicht freigegeben")
    now = int(time.time())
    cleaner.execute(db, ctx, api, effective, entry, now)
    if entry["mode"] == "block":
        return "Lokal gesperrt · Warteschlange und Client unverändert"
    if cfg["retry"]:
        from music_defects import replacement

        job = db.job(entry["job"])
        try:
            # Even a failed metadata match can identify the monitored album by
            # its original grab. Never substitute a different release.
            old = job.get("plan") or {}
            row = job["row"]
            record, release, _, _ = api.album(row)
            claims = dict(
                group=record.get("foreignAlbumId"),
                mbid=release.get("foreignReleaseId"),
                release=positive(release["id"]),
            )
            if (
                not all(claims.values())
                or record["id"] != row["albumId"]
                or record["artistId"] != row["artistId"]
                or any(old.get(k) and old[k] != v for k, v in claims.items())
            ):
                raise Review("Ausgabe abweichend oder unvollständig. Keine Ersatzsuche.")
            job["plan"] = old | claims
            job["plan"].setdefault("revision", digest([entry["history"], claims]))
            replacement(db, ctx, job, now, api=api)
        except FAILURES as exc:
            return "Sperre bestätigt · " + (str(exc) if isinstance(exc, Review) else "Ersatzsuche prüfen")
        return "Sperre und Ersatzsuche bestätigt"
    return "Listenänderung bestätigt"


def season_info(ctx, cfg, plan):
    sid = plan["parent"]
    episode = care.api(cfg, "sonarr", "/api/v3/episodefile/" + str(plan["id"]))
    nr = episode.get("seasonNumber")
    if episode.get("seriesId") != sid or type(nr) is not int or nr < 0:
        raise Review("Staffel nicht eindeutig zugeordnet")
    return nr


def delete_plan(db, ctx, key, mode):
    entry = db.get(disposal.QUEUE, {}).get(key)
    grant = db.get(disposal.GRANT, {})
    if (
        not entry
        or mode not in MODES
        or grant.get("scope") != disposal.scope(db, ctx)
        or entry["scope"] != grant["scope"]
        or time.time() < entry["due"]
    ):
        raise Review("Datei zuvor einzeln vormerken und Schonfrist abwarten")
    snapshot = json.loads(ctx["unseal"](entry["payload"]))
    plan, config, _ = disposal.inspect(db, ctx, snapshot, entry["file"])
    if plan["key"] != entry["key"] or plan["app"] != entry["arr"]:
        raise Review("Datei oder Freigabe geändert")
    season = None
    if mode == "season":
        if entry["arr"] != "sonarr":
            raise Review("Staffel nur für Sonarr wählen")
        season = season_info(ctx, config, plan)
    detail = f"{plan['app']} · {plan['name']} · {plan['size']} Byte · {MODES[mode]}"
    if season is not None:
        detail += f" · Staffel {season}"
    return dict(title=entry["title"], detail=detail, proof=digest([plan, mode, season, entry["due"]])), season


def unmonitor(db, ctx, receipt, season):
    """Stop only a verified scope after deletion and preserve other seasons."""
    app, pid = receipt["arr"], receipt["parent"]
    if (
        disposal.scope(db, ctx) != receipt["scope"]
        or db.pending()
        or db.get(disposal.GRANT, {}).get("scope") != receipt["scope"]
    ):
        raise Review("Freigabe für Überwachung geändert")
    cfg, stamp = care._profile(ctx, app)
    get = triage.get_arr(ctx, app, cfg)
    path = care.ARR[app][1] + "/" + str(positive(pid))
    parent = get(path)
    if (
        follow.stamps(app, parent) != receipt["parent_stamp"]
        or manual.protected_item(parent, cfg)
        or get("system/status")["appName"].lower() != app
        or get("queue", page=1, pageSize=1)["totalRecords"] != 0
    ):
        raise Review("Neue Aktivität oder geschützter Eintrag")
    disposal.guards(ctx, app, parent, care.profile_scopes(ctx))

    def control(record):
        if season is None:
            return record
        matches = [s for s in record["seasons"] if s["seasonNumber"] == season]
        if len(matches) != 1 or manual.protected_item(matches[0], cfg):
            raise Review("Staffel geschützt oder nicht eindeutig")
        return matches[0]

    target = control(parent)
    if type(target.get("monitored")) is not bool:
        raise Review("Status der Überwachung unklar")
    if target["monitored"]:
        if season is None:
            # An independently re-enabled parent must be empty before a write.
            return follow_up(db, ctx, receipt, "stop")
        if stamp != care.profile_scopes(ctx).get(app) or parent != get(path):
            raise Review("Serienprofil hat sich geändert")
        target["monitored"] = False
        require_window(ctx)
        request(
            origin(cfg["url"]) + "/api/v3/" + path, {}, {"X-Api-Key": cfg["key"]}, data=parent, method="PUT"
        )
        after = get(path)
        unchanged = lambda row: [(x["seasonNumber"], x["monitored"]) for x in row["seasons"]]
        if (
            follow.stamps(app, after) != receipt["parent_stamp"]
            or control(after)["monitored"] is not False
            or unchanged(after) != unchanged(parent)
            or after["monitored"] != parent["monitored"]
        ):
            raise Review("Staffel in Sonarr prüfen")
    return "Überwachung aus" if season is None else f"Staffel {season} unbeobachtet"


def follow_up(db, ctx, receipt, command):
    p = dict(receipt=receipt["receipt"], command=command)
    plan = follow.handle(db, ctx, "preview", p)
    answer = follow.handle(db, ctx, "confirm", dict(p, key=plan["key"], phrase=plan["phrase"], confirm=True))
    saved = next(x for x in answer["history"] if x["receipt"] == p["receipt"])
    if saved.get("next") not in ("Überwachung beendet", "Leerer Eintrag entfernt"):
        raise Review("Folgeschritt in Arr prüfen")
    return saved["next"]


def erase(db, ctx, item, season):
    p = dict(id=item["ref"], revision=disposal.state(db, ctx)["revision"])
    check = disposal.handle(db, ctx, "check", p)
    result = disposal.handle(
        db,
        ctx,
        "execute",
        dict(p, key=check["key"], revision=check["revision"], phrase=disposal.PHRASE, confirm=True),
    )
    if result["result"] != "Bestätigt":
        raise Review("Ausgang unbestätigt · Bereinigungsverlauf prüfen")
    receipt = result["history"][0]
    mode = item["mode"]
    if mode == "file":
        return "Gelöscht"
    try:
        extra = follow_up(db, ctx, receipt, "drop") if mode == "drop" else unmonitor(db, ctx, receipt, season)
        return "Gelöscht · " + extra
    except FAILURES as exc:
        return "Gelöscht · " + (str(exc) if isinstance(exc, Review) else "Folgeschritt in Arr prüfen")


def source_rows(db, ctx, svc, ident=None):
    from music_discovery24 import soundtrack_allowed

    require_window(ctx)
    connection = db.get("discovery", {})[svc]
    url = origin(connection["url"]) + "/api/v3/" + ("movie" if svc == "radarr" else "series")
    if ident:
        url += "/" + str(positive(int(ident)))
    raw = request(url, {}, {"X-Api-Key": ctx["unseal"](connection["secret"]), "Accept": "application/json"})
    rows = [raw] if ident else raw
    if not isinstance(rows, list) or len(rows) > 20000:
        raise Review("Quellenliste nicht vollständig")
    out = {}
    for row in rows:
        key = str(positive(row["id"]))
        if not soundtrack_allowed(row, connection) or not row.get("title"):
            continue
        if key in out:
            raise Review("Doppelte Medienkennung")
        out[key] = dict(
            ref=key,
            title=row["title"] + " Soundtrack",
            year=str(row.get("year") or ""),
            origin=row.get("tmdbId" if svc == "radarr" else "tvdbId"),
        )
    return out


def soundtrack(db, ctx, api, cfg, svc, row, fresh=False):
    from discovery23_sources import normalized, soundtracks
    from music_discovery import lidarr_preview

    if svc not in cfg["sources"] or not db.config["recommendations"]:
        raise Review("Soundtrack-Quelle nicht freigegeben")
    groups = soundtracks(db, ctx, svc, row, True, fresh=fresh)["rows"]
    if len(groups) != 1:
        raise Review("Keine eindeutige Soundtrack-Gruppe")
    hit = groups[0]
    name = normalized(row["title"])
    actual = normalized(hit["title"])
    if (
        not name
        or actual
        not in (name, name + " original", name + " original motion picture", name + " original television")
        or not row["year"].isdigit()
        or hit.get("year") != row["year"]
        or not hit.get("artist")
    ):
        raise Review("Titel, Jahr oder Künstler nicht eindeutig")
    plan = lidarr_preview(
        api,
        db.config,
        dict(
            kind="album",
            term="lidarr:" + hit["id"],
            id=hit["id"],
            quality=cfg["quality_profile"],
            metadata=cfg["metadata_profile"],
        ),
    )
    if plan["newArtist"] and not cfg["new_artists"]:
        raise Review("Neuer Künstler benötigt Einzelfreigabe")
    if (
        normalized(plan["record"]["artist"]) != normalized(hit["artist"])
        or normalized(plan["record"]["title"]) != actual
        or plan["record"].get("year") != row["year"]
    ):
        raise Review("Widersprüchliche Lidarr-Zuordnung")
    title = care.safe(hit["title"]) + " · " + care.safe(hit["artist"])
    return dict(
        title=title,
        detail=svc + " · " + row["year"] + " · unbeobachtet ohne Suche",
        proof=digest([row, hit, plan]),
    ), plan


def add_score(db, ctx, api, plan):
    from discovery25_artist import apply, verify

    api.check_idle()
    require_window(ctx)
    marker = "discovery-add:" + digest([db.config, plan])
    if db.get(marker):
        raise Review("Bereits übergeben · Lidarr prüfen")
    db.put(marker, "sending")
    response = apply(api, ctx, db.config, plan)
    verify(plan, response)
    verify(plan, api.get("album/" + str(positive(response["id"]))))
    db.put(marker, "created")
    return "Unbeobachtet in Lidarr aufgenommen"


def state(db, ctx):
    cfg, rev = profile(db, ctx)
    available = care.profile_scopes(ctx)
    tickets = [
        dict(service=s, **entry)
        for s in care.ARR
        if s in available
        for entry in cases.list_cases(db, ctx, s, available[s])["rows"]
        if entry["status"] == "suggested"
    ]
    public = []
    receipts = {r["key"]: r for r in db.get("manualLog23", []) if available.get(r["service"]) == r["scope"]}
    for item in db.get(JOBS, []):
        if item["revision"] != rev:
            continue
        row = {k: item[k] for k in ("id", "title", "kind", "service", "status", "at", "detail")}
        if item.get("receipt") in receipts:
            row["status"] = receipts[item["receipt"]]["status"]
        public.append(row)
    return dict(
        options=cfg,
        revision=rev,
        profiles=sorted(available),
        cases=tickets,
        deleting=disposal.state(db, ctx)["rows"],
        jobs=public,
        changed=bool(db.get(CONFIG) and scope(db, ctx) != db.get(CONFIG)["scope"]),
        schedule=db.get("arr31.schedule", {}) if db.get(CONFIG, {}).get("scope") == scope(db, ctx) else {},
        notes=db.get("arr31.notes", {}) if db.get(CONFIG, {}).get("scope") == scope(db, ctx) else {},
        dry=maintenance.settings(db)["dry"],
        blocks=blocks.public(db),
    )


def pending(db, jobs):
    # Awaken before publishing a job. A restart can leave an empty tick but
    # cannot strand a confirmed batch or replay a delivery of uncertain outcome.
    count = sum(j["status"] == WAITING for j in jobs)
    if count > 100:
        raise Review("Höchstens 100 offene Aufträge")
    if count:
        db.put(DUE, 0)
    active = [j for j in jobs if j["status"] == WAITING]
    history = [j for j in jobs if j["status"] != WAITING]
    db.put(JOBS, active + history[:100])


def issue(db, rows, rev, now):
    jobs = db.get(JOBS, [])
    for row in rows:
        if any(
            j["revision"] == rev
            and (j["status"] == WAITING or j.get("uncertain") and j["proof"] == row["proof"])
            and j["ref"] == row["ref"]
            and j["service"] == row["service"]
            for j in jobs
        ):
            raise Review("Eintrag bereits vorgemerkt")
        jobs.insert(0, dict(row, id=secrets.token_hex(16), revision=rev, status=WAITING, at=now))
    pending(db, jobs)


def select(db, api, ctx, cfg, kind, svc, mode, refs):
    if kind == "queue":
        results = queue_plans(db, ctx, api, cfg)
        return [
            dict(v[0], ref=k, kind=kind, service="lidarr", mode=mode)
            for k, v in results.items()
            if not refs or k in refs
        ][:20]
    if not refs:
        raise Review("Mindestens einen Vorschlag wählen")
    rows = []
    for key in refs:
        if kind == "delete":
            details, _ = delete_plan(db, ctx, key, mode)
            svc = db.get(disposal.QUEUE)[key]["arr"]
        else:
            details, _ = case_plan(db, ctx, cfg, kind, svc, key)
        rows.append(dict(details, ref=key, kind=kind, service=svc, mode=mode))
    return rows


def handle(db, api, ctx, action, p):
    if action == "state":
        return state(db, ctx)
    cfg, rev = profile(db, ctx)
    if p.get("revision") != rev:
        raise Review("Verbindungen oder Freigaben geändert. Bitte neu laden.")
    now = int(time.time())
    if action == "unblock":
        blocks.unblock(db, p)
        return state(db, ctx)
    if action == "settings":
        cfg = validate(db, ctx, p["options"])
        if p.get("confirm") is not True or cfg["sources"] and p.get("consent") is not True:
            raise Review("Einstellungen und Weitergabe der Titel an MusicBrainz bestätigen")
        if cfg["auto_clean"] and (
            maintenance.settings(db)["dry"] or not maintenance.permitted(db, maintenance.settings(db))
        ):
            raise Review("Importpflege im Testmodus oder nicht freigegeben")
        schedule = {s: now for s in cfg["sources"]}
        schedule.update({"quality/" + s: now for s in cfg["quality"]})
        if cfg["auto_clean"]:
            schedule["queue"] = now
        with db.db:
            db.db.execute("BEGIN IMMEDIATE")
            db.put(CONFIG, dict(options=cfg, scope=scope(db, ctx), nonce=secrets.token_hex(16)))
            db.put(PREVIEW, {})
            db.put("arr31.schedule", schedule)
            db.put("arr31.cursor", {})
            db.put("arr31.notes", {})
            jobs = db.get(JOBS, [])
            for j in jobs:
                if j["status"] == WAITING:
                    j["status"] = "Widerrufen"
            pending(db, jobs)
            db.put(DUE, now if schedule else None)
        return state(db, ctx)
    if action == "cancel":
        jobs = db.get(JOBS, [])
        matches = [j for j in jobs if j["id"] == p["id"] and j["revision"] == rev and j["status"] == WAITING]
        if len(matches) != 1:
            raise Review("Auftrag ist nicht mehr offen")
        matches[0]["status"] = "Widerrufen"
        pending(db, jobs)
        return state(db, ctx)
    if not db.config["enabled"] or db.pending():
        raise Review("Musikmodul aktivieren oder laufende Übermittlung abwarten")
    if action == "prepare":
        db.put(PREVIEW, {})
        require_window(ctx)
        kind, refs = p["kind"], p.get("ids", [])
        if (
            kind not in ("delete", "copy", "move", "quality", "queue")
            or not isinstance(refs, list)
            or len(refs) > 20
            or any(type(r) is not str or len(r) > 128 for r in refs)
            or len(set(refs)) != len(refs)
        ):
            raise Review("Aktion und bis zu 20 eindeutige Einträge auswählen")
        rows = select(db, api, ctx, cfg, kind, p.get("service"), p.get("mode", "file"), refs)
        if not rows or refs and len(rows) != len(refs):
            raise Review("Keine eindeutigen Treffer mit aktuellem Nachweis")
        phrase = ("DATEI LÖSCHEN" if kind == "delete" else ACTIONS[kind].upper()) + " " + str(len(rows))
        preview = dict(rows=rows, revision=rev, phrase=phrase, key=secrets.token_hex(20), at=now)
        db.put(PREVIEW, preview)
        return preview
    if action == "confirm":
        prior = db.get(PREVIEW, {})
        if (
            not prior
            or prior["revision"] != rev
            or prior["key"] != p.get("key")
            or p.get("confirm") is not True
            or p.get("phrase") != prior["phrase"]
            or not 0 <= now - prior["at"] < 300
        ):
            raise Review("Vorschau wiederholen und angezeigten Text bestätigen")
        if prior["rows"][0]["kind"] == "queue" and maintenance.settings(db)["dry"]:
            raise Review("Importpflege im Testmodus")
        with db.db:
            db.db.execute("BEGIN IMMEDIATE")
            issue(db, prior["rows"], rev, now)
            db.put(PREVIEW, {})
        return state(db, ctx)
    raise Review("Unbekannte Arr-Funktion")


def run(db, api, ctx, cfg, j):
    svc, ref, kind = j["service"], j["ref"], j["kind"]
    if kind == "delete":
        proof, data = delete_plan(db, ctx, ref, j["mode"])
    elif kind == "queue":
        proof, data = queue_plans(db, ctx, api, cfg).get(ref, ({}, None))
    elif kind == "scores":
        if svc not in cfg["sources"]:
            raise Review("Soundtrack-Quelle nicht freigegeben")
        proof, data = soundtrack(db, ctx, api, cfg, svc, source_rows(db, ctx, svc, ref)[ref], True)
    else:
        proof, data = case_plan(db, ctx, cfg, kind, svc, ref)
    require_window(ctx)
    if proof.get("proof") != j["proof"] or j["revision"] != profile(db, ctx)[1] or db.pending():
        raise Review("Nachweis oder Freigabe geändert")
    if kind == "quality":
        return reject(db, ctx, cfg, j, data)
    if kind == "delete":
        return erase(db, ctx, j, data)
    if kind == "queue":
        return clean(db, ctx, api, cfg, data)
    if kind == "scores":
        return add_score(db, ctx, api, data)
    # dispatch checks the live plan and guarded destination again. Preview
    # data for an interactive import stays independent from this worker.
    manual.dispatch(
        db,
        ctx,
        dict(data, confirm=True, key=j["proof"]),
        True,
        direct=lambda: {"plan": j["proof"]},
        package31=True,
        move31=kind == "move",
    )
    record = db.get("manualLog23")[0]
    j["receipt"] = record["key"]
    return record["status"]


def automated(db, api, ctx, cfg, rev, key, now):
    if key == "queue" and cfg["auto_clean"]:
        found = select(db, api, ctx, cfg, "queue", "lidarr", "file", [])
        if found:
            issue(db, found[:1], rev, now)
        return False
    svc = key.split("/")[-1]
    quality = key.startswith("quality/")
    if quality and svc in cfg["quality"]:
        sig = care.profile_scopes(ctx).get(svc)
        if not sig or not rules.in_window(rules.get(db, svc, sig)):
            return False
        # Load the queue alone, never the entire catalogue. Native reviews
        # stay untouched except for previously unseen, in-scope items.
        conn, current = care._profile(ctx, svc)
        get = triage.get_arr(ctx, svc, conn)
        raw = triage.pages(get)
        if (
            current != sig
            or get("system/status")["appName"].lower() != svc
            or len(raw["records"]) != raw["totalRecords"]
        ):
            raise Review("Dienstprofil oder Warteschlange erneut prüfen")
        saved = db.get(cases.STORE + svc, {})
        candidates = {}
        policy = rules.get(db, svc, sig)
        for row in raw["records"]:
            ref = cases.identify(svc, sig, row)
            if (
                ref
                and row.get("downloadId")
                and row.get("status") == "completed"
                and engine._is_stuck(row)
                and not rules.filtered(policy, row)
                and not rules.suspect(row, policy["deny_ext"])
                and not any(
                    manual.protected_item(r, conn)
                    for r in (
                        row,
                        *(
                            row.get(k) or {}
                            for k in ("artist", "author", "movie", "series", "album", "book", "episode")
                        ),
                    )
                )
                and saved.get(ref, {}).get("status", "suggested") == "suggested"
            ):
                candidates[ref] = row
    elif not quality and svc in cfg["sources"]:
        candidates = source_rows(db, ctx, svc)
    else:
        return False
    cursors = db.get("arr31.cursor", {})
    remaining = sorted(k for k in candidates if k > cursors.get(key, ""))
    if not remaining:
        cursors[key] = ""
        db.put("arr31.cursor", cursors)
        return False
    ref = remaining[0]
    cursors[key] = ref if len(remaining) > 1 else ""
    db.put("arr31.cursor", cursors)
    if quality:
        row = candidates[ref]
        if ref not in saved:
            case_plan(db, ctx, cfg, "quality", svc, ref, observed=row)
            item = dict(
                title=care.title(row),
                candidate="",
                cause="quality_check",
                score=0,
                entry=manual.ref(svc, row, sig),
                download=digest(row["downloadId"]),
            )
            cases.observe(db, ctx, svc, sig, raw, [(row, item)])
        rows = select(db, api, ctx, cfg, "quality", svc, "file", [ref])
    else:
        result, _ = soundtrack(db, ctx, api, cfg, svc, candidates[ref])
        rows = [dict(result, ref=ref, kind="scores", service=svc, mode="file")]
    issue(db, rows, rev, now)
    return bool(cursors[key])


def tick(db, api, ctx):
    if not db.config["enabled"] or db.pending() or not ctx["media_allowed"]():
        return False
    now = int(time.time())
    cfg, rev = profile(db, ctx)
    jobs = db.get(JOBS, [])
    for j in reversed(jobs):
        if j["status"] != WAITING:
            continue
        if j["kind"] == "scores" and time.time() - db.get("mbLast", 0) < 1.1:
            return False
        # Commit before the first possible external mutation. A stopped
        # process must never silently submit the same command twice.
        j["status"] = "Ausgang prüfen"
        j["uncertain"] = True
        pending(db, jobs)
        try:
            if j["revision"] != rev or not 0 <= now - j["at"] < 86400:
                raise Review("Freigabe widerrufen oder abgelaufen")
            j["status"] = run(db, api, ctx, cfg, j)
            j["uncertain"] = False
        except FAILURES as exc:
            j["status"] = care.safe(str(exc)) if isinstance(exc, Review) else "Ausgang im Dienst prüfen"
        pending(db, jobs)
        return True
    schedule = db.get("arr31.schedule", {})
    if not schedule or db.get(CONFIG, {}).get("scope") != scope(db, ctx):
        db.put(DUE, None)
        return False
    key = min(schedule, key=schedule.get)
    if schedule[key] > now:
        db.put(DUE, schedule[key])
        return False
    if key in cfg["sources"] and time.time() - db.get("mbLast", 0) < 1.1:
        return False
    schedule[key] = now + cfg["minutes"] * 60
    db.put("arr31.schedule", schedule)
    try:
        more = automated(db, api, ctx, cfg, rev, key, now)
        last = db.get("arr31.notes", {})
        if key in last:
            last.pop(key)
            db.put("arr31.notes", last)
    except FAILURES as exc:
        more = bool(db.get("arr31.cursor", {}).get(key))
        last = db.get("arr31.notes", {})
        last[key] = dict(
            at=now, reason=care.safe(str(exc)) if isinstance(exc, Review) else "Dienst oder Profil prüfen"
        )
        db.put("arr31.notes", last)
    if more:
        schedule[key] = now + 30
        db.put("arr31.schedule", schedule)
    return True
