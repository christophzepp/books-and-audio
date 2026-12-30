"""Queue analysis and resumable Lidarr rechecks on the existing music worker.

Dry runs consume the NVMe observations only. A productive run can only submit a
previously verified, eligible queue item to the normal origin/ownership checks.
"""

import datetime as dt
import re
import secrets
import time
from pathlib import PurePosixPath
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from music_activation53 import intake_formats
from imports24_upstream import next_run, should_send
from music_audio import Review, digest, norm
from third_party.imports import lidarr_api

KEY = "imports24."
START = dict(
    enabled=False,
    every="day",
    at="22:00",
    zone="Europe/Berlin",
    dry=True,
    interval=60,
    keep=30,
    backups=5,
    stop_on_error=False,
    max_retries=2,
    retry_delay=180,
    limit=200,
    client="",
    term="",
    notify="off",
    link="",
    tools=0,
    tags=False,
    match_size=12,
    gap_size=5,
    duration=4,
    albums_per_type=0,
    receipt_timeout=1800,
    immediate_review=False,
    rescan_artist=False,
    inspect_beets=True,
    beet_timeout=60,
)
LIMITS = dict(
    interval=(0, 3600),
    keep=(1, 120),
    backups=(0, 30),
    max_retries=(0, 8),
    retry_delay=(30, 86400),
    limit=(1, 2000),
    tools=(0, 6),
    match_size=(1, 50),
    gap_size=(1, 30),
    duration=(0, 30),
    albums_per_type=(0, 200),
    receipt_timeout=(0, 86400),
    beet_timeout=(5, 300),
)
FILTER = dict(
    min_tracks=0,
    title_score=0,
    album_score=0,
    folder_score=0,
    timeout=20,
    manual_timeout=20,
    connect_retries=0,
    service_retries=0,
    read_delay=1,
    expanded=False,
    loose_score=0,
    recordings=False,
    agent_fix=False,
    whole_upgrades=False,
    takeout_flac=False,
    tag_match=False,
    recalculate=False,
    protect=[],
    forbidden=[],
    system=[],
    junk=[],
)
UNSAFE = "Geänderte Auswahl. Bitte die Einstellungen neu laden."


def key(db):
    return digest(
        [
            db.config.get(f)
            for f in ("url", "secret", "client", "source_profile", "inbox", "library", "stage", "category")
        ]
    )


def invalidate(db):
    """Revoke productive schedules when switching a music profile. Preserve reports."""
    if db.get(KEY + "active"):
        run = db.get(KEY + "active")
        run.update(interrupted=True, finished=int(time.time()))
        persist_report(db, run)
    saved = db.get(KEY + "config")
    if saved:
        saved["values"].update(enabled=False, dry=True)
        db.put(KEY + "config", dict(saved, next=None))


def options(db):
    state = db.get(KEY + "config", {})
    return START | state["values"] if state.get("scope") == key(db) else START.copy()


def validate(values, rules):
    if (
        not isinstance(values, dict)
        or values.keys() != START.keys()
        or not isinstance(rules, dict)
        or rules.keys() != FILTER.keys()
        or any(type(values[k]) is not type(v) for k, v in START.items())
        or any(type(rules[k]) is not type(v) for k, v in FILTER.items())
    ):
        raise Review("Vollständige Importregeln angeben.")
    for field, (lo, hi) in LIMITS.items():
        if not lo <= values[field] <= hi:
            raise Review(f"{field} muss zwischen {lo} und {hi} liegen.")
    for field in ("min_tracks", "title_score", "album_score", "folder_score"):
        if not 0 <= rules[field] <= (250 if field == "min_tracks" else 100):
            raise Review("Ungültige Mindestanzahl oder Prozentgrenze.")
    if any(not 2 <= rules[key] <= 120 for key in ("timeout", "manual_timeout")):
        raise Review("Zeitlimit zwischen 2 und 120 Sekunden angeben.")
    if any(not 0 <= rules[k] <= 3 for k in ("connect_retries","service_retries")) or not 1<=rules["read_delay"]<=10:
        raise Review("Höchstens drei Wiederholungen und eine Pause von 1 bis 10 Sekunden wählen.")
    if not 0<=rules["loose_score"]<=100:
        raise Review("Mindestwert für Einzeltitel von 0 bis 100 wählen.")
    if (
        values["notify"] not in ("off", "problems", "always")
        or values["every"] not in ("day", "weekdays", "1h", "6h", "12h")
        or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", values["at"])
        or any(
            len(values[k]) > 120 or not values[k].isprintable() for k in ("zone", "client", "term", "link")
        )
    ):
        raise Review("Zeitplan, Suche oder Benachrichtigung prüfen.")
    if values["link"]:
        u = urlsplit(values["link"])
        if (
            u.scheme not in ("http", "https")
            or not u.hostname
            or u.username is not None
            or u.query
            or u.fragment
            or any(ch.isspace() for ch in values["link"])
        ):
            raise Review("Nur eine Webadresse ohne Anmeldedaten oder Abfrageparameter angeben.")
    try:
        ZoneInfo(values["zone"])
    except (ValueError, ZoneInfoNotFoundError):
        raise Review("Zeitzone unbekannt.") from None
    for field in ("protect", "forbidden", "system", "junk"):
        if len(rules[field]) > 50 or any(
            not isinstance(s, str)
            or not s.strip()
            or len(s) > 160
            or not s.isprintable()
            or s.count("*") > 2
            for s in rules[field]
        ):
            raise Review("Maximal 50 nichtleere Filter pro Feld verwenden.")
        rules[field] = list(dict.fromkeys(s.strip() for s in rules[field]))
    for folder in rules["protect"]:
        p = PurePosixPath(folder)
        if not p.is_absolute() or ".." in p.parts or "*" in folder or "?" in folder:
            raise Review("Geschützte Ordner als absoluten Lidarr-Pfad angeben.")


def guard(cfg, path):
    f = cfg.get("imports24", FILTER)
    p = PurePosixPath(str(path or ""))
    if any(p.is_relative_to(folder) for folder in f["protect"]):
        return "Geschützter Ordner"
    if any(s.casefold() in str(p).casefold() for s in f["forbidden"]):
        return "Ausgeschlossener Pfadteil"
    if any(component.casefold() in {s.casefold() for s in f["system"]} for component in p.parts):
        return "Ausgeschlossener Systemordner"


def webhook(db, payload, now):
    """Importarr app.py dedupe, scoped per stack and persisted across worker restarts."""
    from imports24_upstream import audio_folder_from_files

    folders = payload.get("trackFiles")
    download = payload.get("downloadId") or ""
    if not isinstance(download, str) or len(download) > 512:
        return dict(ok=True, ignored="download")
    if payload.get("downloadClient") not in (None, "", db.config.get("client")):
        return dict(ok=True, ignored="client")
    if "trackFiles" in payload:
        if (
            not isinstance(folders, list)
            or not 1 <= len(folders) <= 500
            or any(not isinstance(e, dict) or not isinstance(e.get("path"), str) for e in folders)
        ):
            return dict(ok=True, ignored="no files")
        folder = audio_folder_from_files([e["path"] for e in folders])
        if (
            not folder
            or not folder.startswith("/")
            or ".." in PurePosixPath(folder).parts
            or guard(db.config, folder)
        ):
            return dict(ok=True, ignored="no audio")
    elif not download:
        return dict(ok=True, ignored="no files")
    else:
        # Older Lidarr versions may report only the download ID.
        folder = ""
    identity = digest([key(db), download, folder])
    db.db.execute("CREATE TABLE IF NOT EXISTS imports24_events(id TEXT PRIMARY KEY, at INTEGER)")
    with db.db:
        db.db.execute("BEGIN IMMEDIATE")
        db.db.execute("DELETE FROM imports24_events WHERE at<=? OR at>?", (now - 3600, now))
        if db.db.execute("SELECT 1 FROM imports24_events WHERE id=?", (identity,)).fetchone():
            return dict(ok=True, deduped=True)
        db.db.execute("INSERT INTO imports24_events VALUES (?,?)", (identity, now))
        db.put("last", 0)
    return dict(ok=True, queued=True)


def scores(row, artist, album, preview):
    folder = PurePosixPath(row.get("outputPath") or "").name[:220]

    def score(a, b):
        if not a or not b:
            return 0
        if norm(a) == norm(b):
            return 100
        return round(lidarr_api.similarity(str(a)[:220], str(b)[:220]) * 100)

    title = album.get("title", "")
    who = artist.get("artistName", "")
    choices = [(score(folder, title), 0)]
    for name, record in lidarr_api.split_candidates(folder)[:20]:
        choices.append((score(record, title), score(name, who)))
    folder_score, artist_score = max(choices, key=lambda p: (sum(p), p[0]))
    titles = []
    for item in preview:
        tracks = item.get("tracks") or []
        if len(tracks) != 1:
            titles.append(0)
            continue
        tags = item.get("audioTags") or {}
        filename = PurePosixPath(item.get("path") or "").stem
        observed = tags.get("title") if isinstance(tags, dict) else None
        name = observed or re.sub(r"^\s*(?:\d{1,3}[ ._\-]+){1,2}", "", filename)
        titles.append(score(name, tracks[0].get("title")))
    overall = [folder_score, *titles]
    if artist_score or lidarr_api.split_candidates(folder):
        overall.append(artist_score)
    return dict(
        folder_score=folder_score,
        title_score=min(titles, default=0),
        album_score=round(sum(overall) / len(overall)),
        artist_score=artist_score,
    )


def evaluate(cfg, artist, album, preview, row, result):
    rules = cfg.get("imports24")
    if not rules:
        return
    reasons = []
    blocked = guard(cfg, row.get("outputPath"))
    if blocked:
        reasons.append(blocked)
    if any(guard(cfg, i.get("path")) for i in preview):
        reasons.append("Mindestens eine Datei in einem ausgeschlossenen Bereich")
    score = result["cleaner"] = scores(row, artist, album, preview)
    if len(preview) < rules["min_tracks"]:
        reasons.append("Unter der Mindestzahl für ein Album")
    for k, label in [
        ("title_score", "Titelnamen"),
        ("album_score", "Gesamtvergleich"),
        ("folder_score", "Albumordner"),
    ]:
        if score[k] < rules[k]:
            reasons.append(f"{label} {score[k]} % unter der Grenze von {rules[k]} %")
    if (
        rules["whole_upgrades"]
        and any(x.get("old_id") for x in result["actions"])
        and len(result["actions"]) < len(result["tracks"])
    ):
        reasons.append("Qualitätswechsel nur für vollständige Alben erlaubt")
    if reasons:
        result["policy_block"] = True
        result["issues"][:0] = reasons


def due(cfg, now):
    if not cfg["enabled"]:
        return None
    settings = dict(SCHEDULE_ENABLED=True, SCHEDULE_AT=cfg["at"], SCHEDULE_EVERY=cfg["every"])
    zone = ZoneInfo(cfg["zone"])
    stamp = dt.datetime.fromtimestamp(now, zone)
    return int(next_run(settings, stamp).timestamp())


def compare_downloads(db, rows, report):
    """Adapted from Lidarr Cleaner main.file_rank, claimed_by and claim (GPL-3.0).

    Compare announced quality to prioritise inspections only. The imported file
    still needs to pass the real checks, and any remaining title may fill gaps.
    """
    from music22 import ready
    from third_party.imports.rules import quality_rank

    groups = {}
    for raw, item in zip(rows, report, strict=True):
        target = raw.get("artistId"), raw.get("albumId")
        if (
            not item["job"]
            or not ready(db.config, raw)
            or any(type(i) is not int or i <= 0 for i in target)
        ):
            continue
        props = raw.get("quality")
        value = props.get("quality") if isinstance(props, dict) else None
        name = value.get("name") if isinstance(value, dict) else ""
        if not isinstance(name, str):
            name = ""
        rank = quality_rank(name)
        if not any(name.lower().startswith(fmt) for fmt in intake_formats(db.config)):
            rank = 0
        groups.setdefault(target, []).append((rank, name[:64], item))
    for target, group in groups.items():
        if len(group) < 2 or len({item["job"] for rank, name, item in group}) != len(group):
            continue
        best = max(rank for rank, name, item in group)
        for rank, name, item in group:
            item["comparison"] = dict(
                quality=name, rank=rank, target=list(target), count=len(group), best=best
            )


def preferred_download(db, job):
    """A claim cannot preempt explicit approvals or a recovery operation."""
    if job["status"] != "new" or job.get("config") != digest(db.config):
        return job
    snapshot = db.get("imports23_census", {})
    if snapshot.get("scope") != job["config"]:
        return job
    target = [job["row"].get("artistId"), job["row"].get("albumId")]
    candidates = {
        item["job"]: item["comparison"]["rank"]
        for item in snapshot["rows"]
        if item.get("comparison", {}).get("target") == target
    }
    own = candidates.pop(job["id"], None)
    if own is None:
        return job
    for key, rank in sorted(candidates.items(), key=lambda entry: -entry[1])[:40]:
        if rank <= own:
            break
        other = db.job(key)
        if (
            other
            and other["status"] == "new"
            and other.get("config") == job["config"]
            and [other["row"].get("artistId"), other["row"].get("albumId")] == target
        ):
            return other
    return job


def rescan_after_import(db, api, ctx, job):
    """Port of Lidarr Cleaner 0b93053a lidarr_api.rescan_artists, GPL-3.0.

    Only scan the known artist that owns every path of this verified receipt.
    Record submission before the POST. A missing reply is never retried blindly.
    """
    from music_audio import relative
    from music_lidarr import positive

    cfg = db.config
    if (
        job.get("status") != "verified"
        or job.get("config") != digest(cfg)
        or job.get("undo_for")
        or job.get("artist_scan")
        or job.get("rescan23")
        or not job.get("receipt")
        or not cfg["enabled"]
        or not options(db)["rescan_artist"]
    ):
        return
    try:
        if not ctx["media_allowed"]():
            raise Review("Medienfenster geschlossen.")
        ident = positive(job["row"]["artistId"])
        artist = api.get("artist/" + str(ident))
        folder = artist["path"]
        relative(folder, cfg["library"])
        if (
            positive(artist["id"]) != ident
            or guard(cfg, folder)
            or set(artist.get("tags") or []) & set(cfg["protected_tags"])
            or any(PurePosixPath(p).is_relative_to(folder) for p in cfg.get("imports24", FILTER)["protect"])
        ):
            raise Review("Geschützter Künstlerordner.")
        for item in job["receipt"].values():
            relative(item["path"], folder)
            if guard(cfg, item["path"]):
                raise Review("Geschütztes Scan-Ziel.")
        payload = dict(name="RescanFolders", folders=[folder], artistIds=[ident], addNewArtists=False)
        api.check_idle()
        if not ctx["media_allowed"]():
            raise Review("Medienfenster geschlossen.")
        job["artist_scan"] = dict(state="sending")
        db.save(job, "verified", job["reason"])
        command = positive(api.call("command", data=payload)["id"])
        job["artist_scan"] = dict(state="sent", command=command)
        db.save(job, "verified", "Import bestätigt und Künstlerordner zum Einlesen übergeben")
    except Exception:
        uncertain = bool(job.get("artist_scan"))
        job["artist_scan"] = dict(state="unknown" if uncertain else "skipped")
        message = "Künstlerscan unbestätigt" if uncertain else "Künstlerscan übersprungen"
        db.save(job, "verified", "Import bestätigt · " + message)


def status(db):
    cfg = options(db)
    saved = db.get(KEY + "config", {})
    filters = FILTER | db.config.get("imports24", {})
    current = db.get(KEY + "active", {})
    stack = key(db)
    histories = [r for r in db.get(KEY + "history", []) if r["scope"] == stack]
    backups = [
        dict(b, config=START | b["config"], filters=FILTER | b["filters"])
        for b in db.get(KEY + "backups", [])
        if b["scope"] == stack
    ]
    return dict(
        config=cfg,
        filters=filters,
        enabled=db.config["enabled"],
        history=histories,
        next=saved.get("next") if cfg["enabled"] else None,
        backups=backups,
        current=summary(current) if current and current["scope"] == stack else None,
        revision=digest([db.config, saved]),
        approved=bool(db.get("auto") and db.get("tested") == digest(db.config)),
    )


def summary(run):
    return {k: v for k, v in run.items() if k not in ("items", "config", "rows", "source")}


def configure(db, p, now):
    s = status(db)
    values = p.get("config")
    filters = p.get("filters")
    validate(values, filters)
    if db.get(KEY + "active"):
        raise Review("Aktuellen Lauf zuerst beenden.")
    changed = filters != s["filters"]
    if changed and db.pending():
        raise Review("Übermittelte Aufträge zuerst prüfen.")
    if p.get("confirm") is not True:
        raise Review("Regeln ausdrücklich bestätigen.")
    if values["enabled"] and not values["dry"] and (not s["approved"] or changed):
        raise Review(
            "Vor dem automatischen Wiederholen zuerst die Filter speichern und den Testimport bestätigen."
        )
    stack = key(db)
    with db.db:
        db.db.execute("BEGIN IMMEDIATE")
        backups = db.get(KEY + "backups", [])
        backup = dict(scope=stack, at=now, config=s["config"], filters=s["filters"])
        db.put(
            KEY + "backups",
            [backup, *[b for b in backups if b["scope"] == stack]][: values["backups"]]
            + [b for b in backups if b["scope"] != stack],
        )
        if changed:
            if filters == FILTER:
                db.config.pop("imports24", None)
            else:
                db.config["imports24"] = filters
            db.put("config", db.config)
            db.put("auto", False)
            db.put("tested", None)
            db.put("last", 0)
            db.put("imports23_run", {})
        if any(
            values[k] != s["config"][k] for k in ("gap_size", "duration", "albums_per_type", "match_size")
        ):
            db.put("imports23_run", {})
            db.db.execute("DELETE FROM meta WHERE k GLOB 'imports23_artist:*'")
        db.put(KEY + "config", dict(scope=stack, values=values, next=due(values, now)))
        prune(db, values["keep"])
    return status(db)


def prune(db, keep, erase=None):
    rows = db.get(KEY + "history", [])
    retained = []
    count = 0
    scope = key(db)
    for row in rows:
        if row["scope"] != scope:
            retained.append(row)
            continue
        remove = erase is not None and (erase == row["id"] or erase == "dry" and row["dry"])
        if remove or count >= keep:
            db.db.execute("DELETE FROM meta WHERE k=?", (KEY + "report." + row["id"],))
        else:
            retained.append(row)
            count += 1
    if retained != rows:
        db.put(KEY + "history", retained)


def start(db, cfg, now, dry, trigger):
    if db.get(KEY + "active"):
        raise Review("Ein Lauf ist bereits vorgemerkt.")
    if not db.config["enabled"] or db.pending() or db.get("error"):
        raise Review("Musikprofil, offene Übertragungen und Verbindungsfehler prüfen.")
    if not dry and not status(db)["approved"]:
        raise Review("Zuerst den Testimport bestätigen und die Musikautomatik aktivieren.")
    snap = db.get("imports23_census", {})
    if snap.get("scope") != digest(db.config) or not db.get("last"):
        raise Review("Der erste vollständige Abruf der aktuellen Warteschlange fehlt.")
    items = []
    for row in snap["rows"]:
        if cfg["client"] and norm(cfg["client"]) != norm(row["client"]):
            continue
        if cfg["term"] and norm(cfg["term"]) not in norm(row["title"]):
            continue
        job = db.job(row["job"]) if row.get("job") else None
        items.append(
            dict(
                title=row["title"],
                client=row["client"],
                job=row.get("job", ""),
                state=row["status"],
                signature=digest(job) if job else "",
            )
        )
        if len(items) >= cfg["limit"]:
            break
    run = dict(
        id=secrets.token_hex(10),
        started=now,
        at=db.get("last"),
        scope=key(db),
        source=digest(db.config),
        config=cfg,
        dry=dry,
        trigger=trigger,
        total=len(items),
        completed=0,
        attention=0,
        queued=0,
        failed=0,
        interrupted=False,
        items=items,
        rows=[],
        next=now,
        attempt=0,
    )
    db.put(KEY + "active", run)
    return run


def notify(ctx, cfg, run):
    if not should_send(dict(NOTIFICATIONS_ENABLED=cfg["notify"] != "off", NOTIFY_WHEN=cfg["notify"]), run):
        return
    state = "Vorschau" if run["dry"] else "Wiedervorlage"
    msg = (
        f"Musik · {state} · {run['completed']}/{run['total']} geprüft, {run['attention']} auffällig, "
        f"{run['queued']} vorgemerkt, {run['failed']} Fehler."
    )
    if run["interrupted"]:
        msg += " Lauf beendet."
    if cfg["link"]:
        msg += " " + cfg["link"]
    ctx["notify"]("music-import-" + run["id"], msg, "info")


def persist_report(db, run):
    db.put(KEY + "report." + run["id"], dict(summary(run), rows=run["rows"]))
    db.put(KEY + "history", [summary(run), *db.get(KEY + "history", [])])
    db.put(KEY + "active", {})
    prune(db, run["config"]["keep"])


def finish(db, ctx, run, now):
    run["finished"] = now
    with db.db:
        db.db.execute("BEGIN IMMEDIATE")
        persist_report(db, run)
    notify(ctx, run["config"], run)


def process(db, api, ctx, run, item, now):
    import helpers23
    import music22

    j = db.job(item["job"]) if item["job"] else None
    row = dict(title=item["title"], client=item["client"], status=item["state"])
    if not j:
        return dict(row, result="Keine Zuordnung zum aktiven Client")
    if digest(j) != item["signature"] or j.get("config") != run["source"]:
        return dict(row, result="Auftrag inzwischen geändert", attention=True)
    row.update(reason=str(j.get("reason") or "")[:250], score=(j.get("plan") or {}).get("cleaner"))
    if not helpers23._selectable(db, j):
        return dict(row, result="Keine Wiedervorlage", attention=j.get("status") == "review")
    settings = helpers23._settings(db)
    timer = helpers23._schedule(j, settings, now)
    if (
        timer["state"] != "due"
        or (j.get("plan") or {}).get("policy_block")
        or guard(db.config, j["row"].get("outputPath"))
    ):
        return dict(row, result="Zurückgestellt oder geschützt", attention=True)
    if run["dry"]:
        return dict(row, result="Wiedervorlage möglich", attention=True)
    if not status(db)["approved"] or db.get("error") or db.pending():
        raise Review("Musikautomatik oder Freigabe nicht mehr gültig.")
    music22.require_window(ctx)
    music22.refresh(api, db.config, j["row"])
    music22.require_window(ctx)
    with db.db:
        db.db.execute("BEGIN IMMEDIATE")
        helpers23._change(db, j, "retry", settings, now)
        helpers23._log(db, "scheduled", 1, now)
    return dict(row, result="Zur regulären Importprüfung vorgemerkt", queued=True)


def tick(db, api, ctx, now):
    run = db.get(KEY + "active")
    if not run:
        cfg = options(db)
        saved = db.get(KEY + "config", {})
        if not cfg["enabled"] or not saved.get("next") or now < saved["next"]:
            return False
    if not ctx["media_allowed"]() or db.pending():
        return False
    if not run:
        run = start(db, cfg, now, cfg["dry"], "Zeitplan")
        db.put(KEY + "config", dict(saved, next=due(cfg, now)))
    if run["source"] != digest(db.config) or not db.config["enabled"]:
        run["interrupted"] = True
        finish(db, ctx, run, now)
        return True
    if now < run["next"]:
        return False
    for _ in range(50 if run["dry"] else 1):
        if run["completed"] >= run["total"]:
            break
        item = run["items"][run["completed"]]
        try:
            row = process(db, api, ctx, run, item, now)
        except Exception as exc:
            if not isinstance(exc, Review) and run["attempt"] < run["config"]["max_retries"]:
                run.update(attempt=run["attempt"] + 1, next=now + run["config"]["retry_delay"])
                db.put(KEY + "active", run)
                return True
            row = dict(
                title=item["title"],
                client=item["client"],
                result=str(exc)[:180] if isinstance(exc, Review) else "Verbindung fehlgeschlagen",
                failed=True,
            )
            run["interrupted"] = run["config"]["stop_on_error"]
        run["rows"].append(row)
        run["completed"] += 1
        for counter in ("attention", "queued", "failed"):
            run[counter] += int(bool(row.get(counter)))
        run.update(attempt=0, next=now + run["config"]["interval"])
        if run["interrupted"]:
            break
    if run["completed"] == run["total"] or run["interrupted"]:
        finish(db, ctx, run, now)
    else:
        db.put(KEY + "active", run)
    return True


def handle(db, api, ctx, action, p):
    now = int(time.time())
    snapshot = status(db)
    if action == "status":
        return snapshot
    if action == "report":
        if not any(r["id"] == p.get("id") for r in snapshot["history"]):
            raise Review("Bericht nicht mehr verfügbar.")
        return db.get(KEY + "report." + p["id"])
    if p.get("revision") != snapshot["revision"]:
        raise Review(UNSAFE)
    if action == "configure":
        return configure(db, p, now)
    if action == "start":
        if type(p.get("dry")) is not bool or not p["dry"] and p.get("confirm") is not True:
            raise Review("Wiedervorlage bestätigen.")
        cfg = snapshot["config"].copy()
        if "target" in p:
            cfg["term"] = p["target"]
            validate(cfg, snapshot["filters"])
            if not cfg["term"] or not norm(cfg["term"]):
                raise Review("Bitte einen nichtleeren Filter angeben.")
        start(db, cfg, now, p["dry"], "Manuell")
    elif action == "stop":
        run = db.get(KEY + "active")
        if not run or run["id"] != p.get("id") or run["scope"] != key(db):
            raise Review(UNSAFE)
        run["interrupted"] = True
        finish(db, ctx, run, now)
    elif action == "erase":
        if p.get("confirm") is not True or not p.get("id"):
            raise Review("Löschen der Berichte bestätigen.")
        with db.db:
            db.db.execute("BEGIN IMMEDIATE")
            prune(db, snapshot["config"]["keep"], p["id"])
    elif action == "test":
        cfg = snapshot["config"]
        if cfg["notify"] == "off":
            raise Review("Zuerst den Versand aktivieren.")
        notify(
            ctx,
            cfg,
            dict(
                id=secrets.token_hex(8),
                dry=True,
                completed=0,
                total=0,
                attention=1,
                failed=0,
                queued=0,
                interrupted=False,
            ),
        )
    else:
        raise Review("Unbekannter Laufbefehl.")
    return status(db)
