"""Books & Audio import maintenance: previews, scoped approvals and durable actions.
Lidarr Cleaner apps.link_for, stage.watch_list, main.queue_removal and progress.py,
GPLv3 0b93053a. See IMPORTS25.md and third_party/imports/lidarr-cleaner-LICENSE.
"""

import secrets
import time
from pathlib import PurePosixPath
from urllib.parse import urlsplit, urlunsplit

import imports25_clients as clients
import imports25_files as fs
import imports25_queue as queue_tools
from imports24 import guard
from music_audio import Review, digest, relative
from music_batch import check_window, profile_revision
from music_lidarr import origin

KEY = "imports25."
SETTINGS = dict(
    interval=0,
    dry=True,
    scope="both",
    workers=1,
    limit=20,
    pause=30,
    watch=[],
    handoff="",
    blackhole="",
    failed="",
    trash="",
    retention=30,
    prune=False,
    rename=False,
    rename_tracks=False,
    junk=[],
    empty=False,
    depth=2,
    age=86400,
    leftover=3600,
    filtered="hold",
    purge_filtered=False,
    settle=1800,
    soularr="",
    soul_remote="",
    soul_local="",
    tidy=False,
    soul_clear=False,
    retry_nzb=False,
    delete_nzb=False,
    nzb_age=86400,
    clients={},
    dashboard="",
    links={},
    block_policy="hold",
    held_policy="hold",
    filtered_policy="hold",
    when="off",
    low_score=0,
    skip_source=0,
    indexers=[],
    remove_client=False,
    seed=True,
    replace=False,
    missing_folder=False,
    missing_age=3600,
    convert_extra=False,
    beets_write=False,
    log="INFO",
    notify_all=False,
    move_verified=False,
    move_released=False,
    agent_remove=False,
    auto=[],
    names_ai=False,
    full_list=False,
    exhausted=False,
    extra_filters=[],
    journal="",
)
LIMITS = dict(
    interval=(0, 2592000),
    workers=(1, 8),
    limit=(1, 200),
    pause=(0, 3600),
    depth=(1, 10),
    retention=(1, 365),
    age=(30, 2592000),
    leftover=(30, 2592000),
    settle=(0, 2592000),
    nzb_age=(300, 2592000),
    low_score=(0, 99),
    skip_source=(0, 4),
    missing_age=(300, 2592000),
)
ENUMS = dict(
    scope=("both", "queue", "folders", "blackhole", "clients"),
    filtered=("hold", "failed", "filtered"),
    block_policy=queue_tools.MODES,
    held_policy=queue_tools.MODES,
    filtered_policy=queue_tools.MODES,
    when=("off", "missing", "metadata", "always"),
    log=("DEBUG", "INFO", "WARNING", "ERROR"),
)
ACTIONS = (
    "stage",
    "blackhole",
    "failed",
    "rename",
    "rename_tracks",
    "empty",
    "junk",
    "filtered",
    "retry_nzb",
    "delete_nzb",
    "soul_clear",
    "tidy",
    "queue",
    "move_after",
)
CHANGED = "Vorschau nicht mehr aktuell. Erneut prüfen."


def scope(db):
    return digest(
        [
            db.config,
            db.get("clients", {}),
            {k: profile_revision(v) for k, v in db.get("inputs", {}).items()},
        ]
    )


def settings(db):
    saved = db.get(KEY + "profile", {})
    return SETTINGS | saved["values"] if saved and saved.get("scope") == scope(db) else SETTINGS.copy()


def validate(db, raw):
    if (
        not isinstance(raw, dict)
        or not raw.keys() <= SETTINGS.keys()
        or any(type(v) is not type(SETTINGS[k]) for k, v in raw.items())
    ):
        raise Review("Unbekannte oder ungültige Pflegeoption.")
    v = SETTINGS | raw
    for k, (lo, hi) in LIMITS.items():
        if not lo <= v[k] <= hi or k == "interval" and 0 < v[k] < 300:
            raise Review(f"Ungültiger Wert für {k}")
    if any(v[k] not in choices for k, choices in ENUMS.items()):
        raise Review("Unbekannte Ausführungsregel.")
    for name in ("watch", "junk", "indexers", "auto", "extra_filters"):
        items = v[name]
        if (
            len(items) > 40
            or any(not isinstance(s, str) or not s or not s.isprintable() or len(s) > 400 for s in items)
            or len(set(items)) != len(items)
        ):
            raise Review("Kurze eindeutige Einträge verwenden · " + name)
    if not set(v["auto"]) <= set(ACTIONS) or any("/" in s or "\\" in s for s in v["junk"]):
        raise Review("Aktionen und Begleitdateimuster prüfen.")
    from imports23 import LABELS

    if not set(v["extra_filters"]) <= set(LABELS):
        raise Review("Unbekannte Inhaltsfilter.")
    if v["journal"]:
        from imports25_journal import validate as journal_name

        journal_name(v["journal"])
    profiles = db.get("clients", {})
    for name, rule in v["clients"].items():
        if (
            name not in profiles
            or not isinstance(rule, dict)
            or rule.keys() != {"enabled", "folder", "post"}
            or type(rule["enabled"]) is not bool
            or not isinstance(rule["post"], str)
            or rule["post"]
            and (not rule["post"].isprintable() or len(rule["post"]) > 120)
        ):
            raise Review("Clientzuordnung prüfen")
        # SAB can expose the same completed root as Lidarr. This is a
        # translation base only. Actual job paths still require a strict
        # descendant; do not extend this exception to any cleanup target.
        profile = profiles[name]
        if (
            rule["folder"] == db.config["inbox"] == profile.get("prefix")
            and name == db.config.get("source")
            and profile == db.config.get("source_profile")
            and profile.get("kind") == "sabnzbd"
            and profile.get("category") and profile["category"] == db.config.get("category")
            and not rule["post"]
        ):
            relative(rule["folder"], "/")
        else:
            relative(rule["folder"], db.config["inbox"])
    if v["soularr"]:
        origin(v["soularr"])
        relative(v["soul_local"], db.config["inbox"])
        relative(v["soul_remote"], "/")
    if v["soul_clear"] and not v["soularr"] or v["soularr"] and v["tidy"]:
        raise Review("Soularr-Betrieb und Bereinigung der slskd-Liste nicht kombinieren.")
    if v["dashboard"]:
        origin(v["dashboard"])
    for name, link in v["links"].items():
        if name not in {*profiles, "Lidarr", "Beets", "Soularr"} or not isinstance(link, str):
            raise Review("Verknüpfungen prüfen.")
        origin(link)
    roots = [*v["watch"], *(v[k] for k in ("handoff", "blackhole", "failed", "trash") if v[k])]
    for i, path in enumerate(roots):
        relative(path, db.config["inbox"])
        if guard(db.config, path) or any(
            fs.overlap(path, p) for p in (db.config["library"], db.config["stage"], *roots[i + 1 :])
        ):
            raise Review("Überlappende oder geschützte Wartungsordner.")
        if path not in (v["handoff"], v["blackhole"]) and any(
            fs.overlap(path, item["folder"]) for item in db.get("inputs", {}).values()
        ):
            raise Review("Aktiver Importordner ist kein freies Bereinigungsziel.")
    if v["filtered"] == "failed" and not v["failed"]:
        raise Review("Fehlerordner angeben")
    if v["purge_filtered"] and (not v["trash"] or v["filtered"] != "filtered"):
        raise Review("Zum sofortigen Löschen zunächst gefilterte Ordner in den eigenen Papierkorb legen.")
    if v["move_released"] and not v["move_verified"]:
        raise Review("Zuerst das Verschieben bestätigter Originale auswählen.")
    if (v["junk"] or v["empty"] or v["filtered"] == "filtered" or v["move_verified"]) and not v["trash"]:
        raise Review("Eigenen Papierkorb unter der Downloadwurzel angeben")
    if v["trash"] and any(
        fs.overlap(v["trash"], d["folder"]) and d["enabled"] for d in v["clients"].values()
    ):
        raise Review("Papierkorb und Downloadziel trennen.")
    return v


def link_for(name, url, cfg):
    if name in cfg["links"]:
        return cfg["links"][name]
    if not url:
        return ""
    original = urlsplit(origin(url))
    if not cfg["dashboard"]:
        return url
    host = urlsplit(cfg["dashboard"])
    addr = host.netloc if host.port or not original.port else host.netloc + ":" + str(original.port)
    return urlunsplit((host.scheme, addr, original.path, "", ""))


def state(db):
    config = settings(db)
    profiles = db.get("clients", {})
    entries = []
    for name, p in profiles.items():
        last = db.get("client-status:" + name) or {}
        entries.append(
            dict(
                name=name,
                kind=p["kind"],
                remote=p["prefix"],
                link=link_for(name, p["url"], config),
                checked=last.get("at"),
                count=last.get("count"),
            )
        )
    census = db.get("imports23_census", {})
    counts = {}
    if census.get("scope") == digest(db.config):
        for row in census.get("rows", []):
            counts[row["status"]] = counts.get(row["status"], 0) + 1
    stack = scope(db)
    return dict(
        config=config,
        lidarr=link_for("Lidarr", db.config["url"], config),
        profiles=entries,
        counts=counts,
        limits=LIMITS,
        choices=ENUMS,
        actions=ACTIONS,
        revision=digest([stack, config]),
        journal_error=db.get("imports25.journal_error", False),
        history=[x for x in db.get(KEY + "history", []) if x.get("scope") == stack][:15],
        backups=[x for x in db.get(KEY + "backups", []) if x.get("scope") == stack][:10],
        trash=list(db.get(fs.trash_key(db), {}).values())[-200:],
        next=db.get(KEY + "next"),
        running=db.get(KEY + "run", {}),
        inbox=db.config["inbox"],
    )


def configure(db, p):
    current = state(db)
    if p.get("revision") != current["revision"] or p.get("confirm") is not True:
        raise Review(CHANGED)
    if current["running"] or db.pending():
        raise Review("Offene Übermittlungen oder Lauf zuerst abschließen.")
    cfg = validate(db, p["config"])
    if (cfg["purge_filtered"] or cfg["move_released"] or cfg["agent_remove"]) and p.get(
        "extra_confirm"
    ) is not True:
        raise Review("Erweiterte Lösch-, Verschiebe- und Sperrrechte gesondert bestätigen.")
    if (cfg["interval"] and not cfg["dry"] or cfg["prune"] or cfg["move_verified"]) and p.get(
        "auto_confirm"
    ) is not True:
        raise Review("Produktive Automatik und Aufbewahrung ausdrücklich freigeben.")
    if cfg["journal"]:
        from imports25_journal import mirror

        mirror(db, cfg["journal"])
        db.put("imports25.journal_error", False)
    now = int(time.time())
    with db.db:
        db.db.execute("BEGIN IMMEDIATE")
        db.put(
            KEY + "backups",
            [dict(at=now, scope=scope(db), config=current["config"]), *db.get(KEY + "backups", [])[:29]],
        )
        db.put(KEY + "profile", dict(scope=scope(db), values=cfg))
        db.put(KEY + "next", now + cfg["interval"] if cfg["interval"] else None)
        db.put(KEY + "preview", {})
    return state(db)


def protect(db, ctx, cfg, api, now, *, reserve_held=True):
    check_window(ctx)
    if not db.config["enabled"]:
        raise Review("Aktiven Musikzugang auswählen")
    queue = api.queue()
    paths, reports, hints = clients.collect(db, ctx, cfg, queue, now)
    import music_blocks32
    paths.extend(music_blocks32.paths(db))
    if reserve_held:
        from imports25_held import protect_paths

        paths.extend(protect_paths(db))
    # Quarantine active work against overlapping profiles, including plans waiting for a worker.
    paths.extend(t["file"]["path"] for t in db.get("batch", []) if (t.get("file") or {}).get("path"))
    # Independently prepared inputs stay reserved until their consumer has confirmed submission.
    for (path,) in db.db.execute("""SELECT json_extract(v,'$.batch.file.path') FROM meta
        WHERE k GLOB 'audio-entry:*' AND json_extract(v,'$.batch.file.path') IS NOT NULL
        AND json_extract(v,'$.status') NOT IN ('submitted','verified','cancelled')"""):
        paths.append(path)
    return queue, paths, reports, hints


def pending_moves(db, cfg, protected, ctx):
    if not cfg["move_verified"]:
        return []
    import music22
    from imports25_seeding import fully_imported

    found = []
    for job in db.jobs("status='verified'", limit=200):
        row = job["row"]
        path = row.get("outputPath")
        if (
            job.get("config") != digest(db.config)
            or not path
            or job.get("undo_for")
            or not job.get("receipt")
            or not job.get("input_snapshot")
            or row.get("protocol") not in (("usenet", "torrent") if cfg["move_released"] else ("usenet",))
            or not any(
                PurePosixPath(path).is_relative_to(parent) and parent != path for parent in cfg["watch"]
            )
        ):
            continue
        try:
            from music_audio import inventory

            rel = fs.safe_path(db, path, protected)
            if row["protocol"] == "torrent":
                from imports25_seeding import released

                if not released(db, ctx, cfg, row, rel):
                    continue
            actual = inventory(music22.DOWNLOADS, rel, db.config)
            if digest(actual) != job["input_snapshot"] or not fully_imported(job, actual):
                continue
            rows = fs.manifest(fs.root(), rel, cfg=db.config, ctx=ctx)
            found.append(
                dict(
                    action="move_after",
                    title=row["title"],
                    path=path,
                    job=job["id"],
                    reason="Bestätigter Import · Original in den Papierkorb",
                    **fs.measure(rows),
                )
            )
        except (OSError, ValueError):
            continue
    return found


def observe(db, ctx, api, cfg, now, which, target):
    queue, protected, rows, hints = protect(db, ctx, cfg, api, now)
    if which not in ("both", "clients"):
        rows = []
    if which in ("queue", "both"):
        rows += queue_tools.propose(db, ctx, api, cfg, queue, protected, now, target)
    if which in ("folders", "blackhole", "both"):
        moves = pending_moves(db, cfg, protected, ctx)
        rows += moves
        rows += fs.folders(
            db, ctx, cfg, [*protected, *(m["path"] for m in moves)], hints, target=target, scope=which
        )
    out = {}
    import music_blocks32
    withheld = music_blocks32.downloads(db)
    for item in rows:
        if item.get("client") and digest(str(item.get("id")).casefold()) in withheld:
            continue
        path = item.get("path")
        if path and guard(db.config, path):
            continue
        if target and target.casefold() not in (str(path or "") + " " + item["title"]).casefold():
            continue
        if item["action"] in ("soul_clear", "tidy", "delete_nzb") and any(
            fs.overlap(path, p) for p in protected
        ):
            continue
        if item["action"] == "retry_nzb" and path and any(
            fs.overlap(path, p) for p in music_blocks32.paths(db)
        ):
            continue
        identity = digest(item)
        out[identity] = item
        if len(out) > 2000:
            raise Review("Zu viele Ergebnisse. Suche eingrenzen.")
    return out, protected


def permitted(db, cfg):
    return bool(
        db.config["enabled"]
        and db.config["gate_confirmed"]
        and db.config["sole_owner"]
        and (
            not db.config.get("sab_url")
            or db.config.get("source")
            or any(
                v["kind"] == "sabnzbd" and v["url"] == db.config["sab_url"]
                for v in db.get("clients", {}).values()
            )
        )
        and not db.pending()
        and db.get("auto")
        and db.get("tested") == digest(db.config)
        and all(cfg["clients"].get(name, {}).get("enabled") for name in db.get("clients", {}))
    )


def report(db, run):
    run["finished"] = int(time.time())
    db.put(KEY + "history", [run, *db.get(KEY + "history", [])[:39]])
    db.put(KEY + "run", {})


def preview(db, ctx, api, p, now):
    cfg = settings(db)
    opts = p.get("options", {})
    if not isinstance(opts, dict) or not set(opts) <= {"workers", "filtered", "scope", "extra_filters"}:
        raise Review("Laufparameter prüfen.")
    cfg = validate(db, cfg | opts)
    target = p.get("target", "")
    if not isinstance(target, str) or len(target) > 200:
        raise Review("Zielfilter zu lang.")
    items, _ = observe(db, ctx, api, cfg, now, cfg["scope"], target)
    token = secrets.token_urlsafe(24)
    kept = {
        key: [row["job"], row["snapshot"]]
        for key, row in items.items()
        if row.get("job") and row["action"] in ("hold", "queue")
    }
    db.put(
        KEY + "preview",
        dict(
            token=token,
            scope=scope(db),
            hash=digest(settings(db)),
            options=opts,
            kept=kept,
            target=target,
            keys=list(items),
            until=now + 600,
        ),
    )
    return dict(
        token=token,
        until=now + 600,
        rows=[dict(data, key=k) for k, data in items.items()],
        approved=permitted(db, cfg),
    )


def start(db, ctx, api, p, now):
    plan = db.get(KEY + "preview", {})
    cfg = settings(db)
    if (
        not permitted(db, cfg)
        or not plan
        or p.get("token") != plan["token"]
        or plan["until"] <= now
        or plan["scope"] != scope(db)
        or plan["hash"] != digest(cfg)
        or p.get("confirm") is not True
        or db.get(KEY + "run")
    ):
        raise Review("Vorschau, Testimport und aktive Zuständigkeit aller Clientprofile prüfen.")
    keys = p.get("keys")
    if (
        not isinstance(keys, list)
        or not 1 <= len(keys) <= cfg["limit"]
        or len(set(keys)) != len(keys)
        or not set(keys) <= set(plan["keys"])
    ):
        raise Review("Gültige Auswahl bis zur Laufgrenze treffen.")
    db.put(KEY + "preview", {})
    run = dict(
        scope=scope(db),
        started=now,
        next=now,
        config=digest(cfg),
        options=plan["options"],
        target=plan["target"],
        total=len(keys),
        keys=keys,
        rows=[],
        scheduled=False,
    )
    db.put(KEY + "run", run)
    return run


def tick(db, api, ctx, now):
    cfg = settings(db)
    run = db.get(KEY + "run")
    if not run and (not cfg["interval"] or now < (db.get(KEY + "next") or 0)):
        return
    if db.pending() or not ctx["media_allowed"]():
        return
    if not run:
        db.put(KEY + "next", now + cfg["interval"])
        items, _ = observe(db, ctx, api, cfg, now, cfg["scope"], "")
        keys = [key for key, v in items.items() if v["action"] in cfg["auto"]][: cfg["limit"]]
        run = dict(
            scope=scope(db),
            started=now,
            next=now,
            config=digest(cfg),
            options={},
            target="",
            total=len(keys),
            keys=keys,
            rows=[],
            scheduled=True,
        )
        if cfg["dry"] or not permitted(db, cfg):
            run.update(dry=True, rows=list(items.values())[: cfg["limit"]])
            return report(db, run)
        if cfg["prune"]:
            for token, item in db.get(fs.trash_key(db), {}).items():
                if item["state"] == "stored" and now >= item["when"] + cfg["retention"] * 86400:
                    run["keys"].append("purge:" + token)
                    run["total"] += 1
                    break
        db.put(KEY + "run", run)
    if run["next"] > now:
        return
    if (
        not run["keys"]
        or run["scope"] != scope(db)
        or run["config"] != digest(cfg)
        or not permitted(db, cfg)
    ):
        return report(db, run)
    key = run["keys"].pop(0)
    run["next"] = now + cfg["pause"]
    # A worker restart after hand-off leaves a visible uncertainty, never a repeated write.
    record = dict(at=now, id=key, state="sending")
    run["rows"].append(record)
    db.put(KEY + "run", run)
    try:
        effective = validate(db, cfg | run["options"])
        if key.startswith("purge:"):
            _, protected, _, _ = protect(db, ctx, cfg, api, now)
            fs.trash_op(db, ctx, cfg, key[6:], "purge", protected, now)
            record.update(action="purge", state="done")
        else:
            items, protected = observe(db, ctx, api, effective, now, effective["scope"], run["target"])
            item = items.get(key)
            if not item or item["action"] == "hold":
                raise Review(CHANGED)
            record.update(title=item["title"], action=item["action"])
            # No replay of uncertain responses on a future scheduled sweep.
            marker = KEY + "sent:" + key
            if db.get(marker):
                raise Review("Übermittlung bereits vorgemerkt. Abgleich prüfen.")
            db.put(marker, now)
            if item["action"] == "queue":
                queue_tools.execute(db, ctx, api, effective, item, now)
            elif item["action"] == "rename_tracks":
                from imports25_names import execute

                execute(db, ctx, effective, item, protected)
            elif item["action"] in ("retry_nzb", "delete_nzb", "soul_clear", "tidy"):
                clients.execute(db, ctx, effective, item)
            else:
                if item["action"] == "move_after" and not api.verify(db.job(item["job"])):
                    raise Review("Zielbeleg geändert.")
                if item.get("purge_filtered"):
                    if not (
                        effective["purge_filtered"]
                        and item["action"] == "filtered"
                        and not run["options"].get("extra_filters")
                    ):
                        raise Review("Sofortlöschung nur mit den dauerhaft freigegebenen Filtern.")
                moved = fs.transfer(db, ctx, effective, item, protected)
                if item.get("purge_filtered"):
                    _, refreshed, _, _ = protect(db, ctx, effective, api, now)
                    fs.trash_op(db, ctx, effective, moved, "purge", refreshed, now, just_filtered=item)
                    record.update(action="purge_filtered")
            record.update(state="done")
    except Exception as exc:
        record.update(
            state="review",
            reason=str(exc)[:240]
            if isinstance(exc, Review)
            else "Keine Bestätigung. Zustand vor einem neuen Lauf prüfen.",
        )
    db.put(KEY + "run", run)
    if not run["keys"]:
        report(db, run)
    if cfg["notify_all"] or record["state"] == "review":
        ctx["notify"](
            "imports25-" + key,
            "Importpflege · " + record["state"] + " · " + record.get("title", "Auftrag prüfen"),
            "info",
        )


def handle(db, api, ctx, action, p):
    now = int(time.time())
    if action.startswith("pipeline."):
        from imports25_pipeline import handle as pipeline

        return pipeline(db, api, ctx, action[9:], p)
    if action == "results":
        from imports25_results import report

        return report(db)
    if action == "names":
        return dict(rows=[r for r in db.get("imports25.names", []) if r.get("scope") == digest(db.config)])
    if action.startswith("review."):
        from imports25_review import handle as review

        return review(db, api, ctx, action[7:], p)
    if action.startswith("assign."):
        from imports25_assignment import handle as assign

        return assign(db, api, ctx, action[7:], p)
    if action == "status":
        return state(db)
    if action == "save":
        return configure(db, p)
    if action == "preview":
        return preview(db, ctx, api, p, now)
    if action == "apply":
        return start(db, ctx, api, p, now)
    if action == "keep":
        plan = db.get(KEY + "preview", {})
        if (
            p.get("confirm") is not True
            or not plan
            or p.get("token") != plan["token"]
            or plan["until"] <= now
            or plan["scope"] != scope(db)
            or plan["hash"] != digest(settings(db))
            or not p.get("keys")
            or not set(p["keys"]) <= plan["kept"].keys()
        ):
            raise Review(CHANGED)
        with db.db:
            db.db.execute("BEGIN IMMEDIATE")
            for key in p["keys"]:
                ident, proof = plan["kept"][key]
                job = db.job(ident)
                if digest(job) != proof:
                    raise Review(CHANGED)
                db.put(KEY + "keep:" + ident, digest(job["row"]))
            db.put(KEY + "preview", {})
        return state(db)
    if action == "stop":
        run = db.get(KEY + "run")
        if not run or run["started"] != p.get("started"):
            raise Review(CHANGED)
        run["stopped"] = True
        report(db, run)
        return state(db)
    if action in ("restore", "purge"):
        cfg = settings(db)
        if (
            p.get("confirm") is not True
            or p.get("revision") != state(db)["revision"]
            or db.pending()
            or not permitted(db, cfg)
        ):
            raise Review(CHANGED)
        _, protected, _, _ = protect(db, ctx, cfg, api, now)
        fs.trash_op(db, ctx, cfg, p["id"], action, protected, now)
        return state(db)
    if action == "reset":
        if p.get("confirm") is not True or p.get("token") != db.get(KEY + "preview", {}).get("token"):
            raise Review("Zurücksetzen bestätigen.")
        db.put(KEY + "preview", {})
        return state(db)
    if action == "clear_keep":
        if (
            p.get("confirm") is not True
            or p.get("revision") != state(db)["revision"]
            or db.get(KEY + "run")
        ):
            raise Review(CHANGED)
        for job in db.jobs("status in ('review','quarantine')", limit=5000):
            if job.get("config") == digest(db.config):
                db.put(KEY + "keep:" + job["id"], None)
        return state(db)
    if action.startswith("mapper."):
        from imports25_mapper import handle as mapper

        return mapper(db, api, ctx, action[7:], p)
    if action.startswith("legacy."):
        from imports25_legacy import handle as legacy

        return legacy(db, api, ctx, action[7:], p)
    if action.startswith("held."):
        from imports25_held import handle as held

        return held(db, api, ctx, action[5:], p)
    raise Review("Unbekannte Pflegeaktion")
