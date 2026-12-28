"""Import-failed release policy. Adapted from Lidarr Cleaner main.queue_removal
and Tubifarry QueueCleaner.{CleanImport,HandleFailure} 962a07d4.
No action uses a guessed client ID or a title match alone.
"""

from pathlib import PurePosixPath

import imports25_files as fs
import music_blocks32 as blocks
from music_audio import Review, digest
from music_batch import check_window
from music_lidarr import positive

SOURCES = {"rss": 1, "search": 2, "userinvokedsearch": 3, "usersearch": 3, "interactivesearch": 4}
MODES = ("hold", "remove", "block", "both")


def removable_source(db, cfg, row):
    """Only let Lidarr remove a download after proving its exact active client.

    music22.refresh separately verifies completion, path, seed target and id
    with this same profile immediately before every change.
    """
    name = row["downloadClient"]
    active = db.config
    saved = db.get("clients", {}).get(name)
    return bool(
        name
        and active.get("source") == name
        and active.get("client") == name
        and saved
        and active.get("source_profile") == saved
        and cfg["clients"].get(name, {}).get("enabled")
        and cfg["remove_client"]
        and not (row["protocol"] == "torrent" and cfg["seed"])
        and any(
            PurePosixPath(row["outputPath"]).is_relative_to(p) and row["outputPath"] != p
            for p in cfg["watch"]
        )
    )


def classification(job, cfg):
    plan = job.get("plan") or {}
    if plan.get("triage") == "env":
        return None
    if job.get("defect"):
        return "defect"
    if plan.get("policy_block") and any(
        str(x).startswith("Lidarr Cleaner ·") for x in plan.get("issues", [])
    ):
        return "filtered"
    if cfg["low_score"] and 0 <= (plan.get("cleaner") or {}).get("album_score", 101) < cfg["low_score"]:
        return "low"
    missing = bool(plan.get("missing") or (job.get("snapshot") or {}).get("missing"))
    incomplete = bool(plan.get("triage") == "mapping" or not plan.get("mbid") or not plan.get("group"))
    if (
        cfg["when"] == "always"
        or cfg["when"] == "missing"
        and missing
        or cfg["when"] == "metadata"
        and incomplete
    ):
        return "failed"
    return None


def source_allowed(cfg, data):
    if not cfg["skip_source"]:
        return True
    raw = str(data.get("releaseSource", "")).lower().replace(" ", "")
    level = SOURCES.get(raw, int(raw) if raw in ("1", "2", "3", "4") else None)
    return level is not None and level < cfg["skip_source"]


def low_proof(db, api, job, threshold):
    """Lidarr Cleaner main.cross_check. Use a fresh and complete title list,
    require a plausible active release and never treat an empty score as proof.
    """
    import music22
    from imports24 import scores
    from music_audio import inventory
    from third_party.imports.lidarr_api import (
        artist_key,
        flatten,
        similarity,
        split_candidates,
    )

    row = job["row"]
    if not job.get("input_snapshot") or not job.get("input_files"):
        return None
    source = inventory(music22.DOWNLOADS, music22.folder_of(row, db.config), db.config)
    if digest(source) != job["input_snapshot"]:
        return None
    files = api.preview(row)
    names = sorted(str(PurePosixPath(row["outputPath"]) / f) for f in job["input_files"])
    if (
        not files
        or len(files) > 250
        or sorted(f.get("path") or "" for f in files) != names
        or any(f.get("downloadId") not in ("", None, row["downloadId"]) for f in files)
    ):
        return None
    artist = api.get("artist/" + str(positive(row["artistId"])))
    album, release, _, _ = api.album(row)
    who = artist.get("artistName") or ""
    record = album.get("title") or ""
    akey = artist_key(who).replace(" ", "")
    if (
        not akey
        or akey in ("variousartists", "va")
        or not flatten(record)
        or artist.get("id") != row["artistId"]
        or album.get("id") != row["albumId"]
        or not release.get("foreignReleaseId")
        or not album.get("foreignAlbumId")
    ):
        return None
    score = scores(row, artist, album, files)
    folder = PurePosixPath(row["outputPath"]).name
    album_part = next(
        (x for a, x in split_candidates(folder) if artist_key(a).replace(" ", "") == akey), folder
    )
    title_match = max(similarity(album_part, record), similarity(row["title"], record))
    combined = flatten(folder) + " " + flatten(row["title"])
    tagged = []
    for candidate in files:
        tags = candidate.get("audioTags") or {}
        value = tags.get("albumArtist") or tags.get("artist") or tags.get("artistTitle")
        if isinstance(value, str) and flatten(value):
            tagged.append(value)
    hits = sum(akey in flatten(s) or similarity(s, who) >= 0.85 for s in tagged)
    foreign = len(tagged) >= 3 and 2 * hits < len(tagged)
    mismatch = akey not in combined and flatten(record) not in combined and title_match < threshold / 100
    if score["album_score"] >= threshold or not (foreign or mismatch):
        return None
    return dict(
        score=score["album_score"],
        foreign=foreign,
        proof=digest(
            [source, album["foreignAlbumId"], release["foreignReleaseId"], who, record, score, tagged]
        ),
    )


def evidence(api, row, cfg, *, local=False):
    events = [
        h
        for h in api.pages("history", downloadId=row["downloadId"])
        if h.get("eventType") == "grabbed" and h.get("downloadId") == row["downloadId"]
    ]
    if len(events) != 1:
        raise Review("Kein eindeutiger Downloadbeleg.")
    event = events[0]
    data = event.get("data") or {}
    if (
        event.get("sourceTitle") != row["title"]
        or data.get("indexer") != row["indexer"]
        or event.get("artistId") != row["artistId"]
        or event.get("albumId") != row["albumId"]
        or not source_allowed(cfg, data)
    ):
        raise Review("Downloadherkunft nicht freigegeben.")
    artist = api.get("artist/" + str(positive(row["artistId"])))
    if artist.get("id") != row["artistId"] or set(artist.get("tags", [])) & set(api.cfg["protected_tags"]):
        raise Review("Künstler geschützt.")
    return blocks.proof(row, event) if local else positive(event["id"])


def propose(db, ctx, api, cfg, queue, protected, now, target=""):
    import music22
    from imports23 import POLICY, filter_reason
    from imports24 import guard

    policy = db.config.get("imports23", POLICY)
    filtered = dict(
        db.config,
        imports23=dict(policy, ACTIVE_FILTERS=sorted(set(policy["ACTIVE_FILTERS"] + cfg["extra_filters"]))),
    )
    selected = []
    changes = False
    locks = blocks.active(db)
    missing = db.get("imports25.missing", {})
    for current in queue:
        if current.get("downloadClient") != db.config["client"] or not current.get("downloadId"):
            continue
        row = music22.queue_record(current)
        if target and target.casefold() not in str(row["title"]).casefold():
            continue
        job = db.job(music22.identity(db.config, row))
        if (
            not job
            or job.get("row") != row
            or job.get("config") != digest(db.config)
            or job.get("status") not in ("review", "quarantine")
            or any(job.get(k) for k in ("sent_at", "body", "block_requested", "prep_error"))
            or not music22.ready(db.config, row)
            or not row["outputPath"]
            or guard(db.config, row["outputPath"])
            or not row["indexer"]
            or not row["title"]
            or cfg["indexers"]
            and row["indexer"] not in cfg["indexers"]
            or db.get("imports25.keep:" + job["id"]) == digest(row)
            or sum(r.get("downloadId") == row["downloadId"] for r in queue) != 1
        ):
            continue
        check_window(ctx)
        try:
            blocks.check(db, row, api=api, records=locks)
            path = row["outputPath"]
            rel = fs.local(db.config, path)
            if any(fs.overlap(path, p) for p in (db.config["stage"], db.config["library"])):
                continue
            if any(
                fs.overlap(path, r["outputPath"]) for r in queue if r is not current and r.get("outputPath")
            ):
                continue
            kind = classification(job, cfg)
            mismatch = None
            if cfg["low_score"] and (
                kind == "low"
                or not (job.get("plan") or {}).get("cleaner")
                and kind not in ("defect", "filtered")
                and (job.get("plan") or {}).get("triage") != "env"
            ):
                mismatch = low_proof(db, api, job, cfg["low_score"])
                if mismatch:
                    kind = "low"
                elif kind == "low":
                    continue
            if not kind and filter_reason(filtered, {}, {"title": row["title"]}, []):
                artist = api.get("artist/" + str(positive(row["artistId"])))
                if artist.get("id") == row["artistId"] and filter_reason(
                    filtered, artist, {"title": row["title"]}, []
                ):
                    kind = "filtered"
            if not kind and not cfg["missing_folder"] and not job.get("pause23", {}).get("paused"):
                continue
            if job.get("pause23", {}).get("paused"):
                kind = "held"
            mode = cfg["block_policy"] if kind not in ("held", "filtered") else cfg[kind + "_policy"]
            entry = dict(
                path=path,
                job=job["id"],
                snapshot=digest(job),
                title=row["title"],
                id=positive(row["id"]),
                indexer=row["indexer"],
                action="hold",
                reason="Manuell zurückgestellt",
            )
            parent = rel.parent
            base = fs.root()
            state = fs.ensure(base, parent)
            marker = digest([job["id"], row, state[:2]])
            if not fs.exists(base, rel):
                if not cfg["missing_folder"]:
                    continue
                if marker not in missing:
                    missing[marker] = now
                    changes = True
                entry["reason"] = "Ordner fehlt · zweite Prüfung nach Wartezeit"
                if (now - missing[marker] >= cfg["missing_age"]
                        and not blocks.local_policy(db, ctx, current, defect=kind == "defect")
                        and mode != "block"):
                    entry.update(
                        reason="Downloadordner wiederholt nicht vorhanden",
                        action="queue",
                        kind="absent",
                        mode="remove",
                        client_delete=False,
                        history=evidence(api, row, cfg),
                    )
                selected.append(entry)
                continue
            if marker in missing:
                missing.pop(marker)
                changes = True
            if not kind:
                continue
            data = fs.manifest(base, rel, cfg=db.config, ctx=ctx)
            info = fs.measure(data)
            if info["newest"] > now - db.config["quiet"]:
                continue
            entry.update(info, kind=kind)
            if kind == "low":
                entry.update(mismatch=mismatch)
            if mode in ("remove", "both") and blocks.local_policy(db, ctx, current, defect=kind == "defect"):
                continue
            if mode != "hold":
                client_delete = bool(
                    mode in ("remove", "both")
                    and cfg["remove_client"]
                    and not (row["protocol"] == "torrent" and cfg["seed"])
                )
                if client_delete and not removable_source(db, cfg, row):
                    continue
                if mode == "block":
                    proof = evidence(api, row, cfg, local=True)
                    entry.update(local_proof=digest(proof), local_scope=proof["kind"])
                    history_id = proof["history"]
                else:
                    history_id = evidence(api, row, cfg)
                entry.update(action="queue", history=history_id, mode=mode, client_delete=client_delete)
            entry["reason"] = {
                "failed": "Zuordnung fehlgeschlagen",
                "low": "Trefferschwelle unterschritten",
                "filtered": "Inhaltsfilter",
                "held": "Zurückgestellt",
                "defect": "Defekt bestätigt",
            }[kind]
            if kind == "low":
                entry["reason"] += f" · {mismatch['score']} % · " + (
                    "Fremde Künstler-Tags"
                    if mismatch["foreign"]
                    else "Künstler und Album widersprechen der Quelle"
                )
            selected.append(entry)
        except (OSError, ValueError):
            continue
        if len(selected) >= 200:
            break
    if changes:
        db.put("imports25.missing", dict(list(missing.items())[-2000:]))
    return selected


def execute(db, ctx, api, cfg, entry, now):
    import music22
    from imports24 import guard
    from music_defects import delete, matched

    check_window(ctx)
    job = db.job(entry["job"])
    if digest(job) != entry["snapshot"] or job.get("work") and not job.get("defect"):
        raise Review("Zuordnung geändert oder Arbeitskopie in Verwendung.")
    row = job["row"]
    blocks.check(db, row, api=api)
    if entry["mode"] == "block" and (entry["client_delete"] or entry["kind"] == "absent"):
        raise Review("Lokale Sperre ohne Listen- oder Clientänderung erforderlich.")
    if entry["client_delete"] and (entry["kind"] == "absent" or not removable_source(db, cfg, row)):
        raise Review("Clientprofil geändert oder nicht eindeutig bestätigt.")
    local = entry["mode"] == "block"
    proof = evidence(api, row, cfg, local=local)
    if (guard(db.config, row["outputPath"]) or (proof["history"] if local else proof) != entry["history"]
            or local and digest(proof) != entry.get("local_proof")):
        raise Review("Herkunft geändert.")
    if entry["kind"] == "absent":
        items = [r for r in api.queue() if r.get("downloadId") == row["downloadId"]]
        if (
            len(items) != 1
            or music22.queue_record(items[0]) != row
            or fs.exists(fs.root(), fs.local(db.config, entry["path"]))
        ):
            raise Review("Fehlender Ordner oder Warteschlange geändert.")
        api.check_idle()
    else:
        music22.refresh(api, db.config, row)
        if entry["kind"] == "low" and low_proof(db, api, job, cfg["low_score"]) != entry["mismatch"]:
            raise Review("Albumabweichung nicht erneut bestätigt.")
        if (
            digest(fs.manifest(fs.root(), fs.local(db.config, entry["path"]), cfg=db.config, ctx=ctx))
            != entry["revision"]
        ):
            raise Review("Ordnerinhalt geändert.")
    if local:
        check_window(ctx)
        blocks.add(db, job, proof, now, entry["reason"])
        return
    block = entry["mode"] == "both"
    if block and matched(list(api.pages("blocklist")), row):
        raise Review("Veröffentlichung bereits blockiert")
    if entry["client_delete"]:
        import care25_client
        from imports25_held import protect_paths

        folder = fs.safe_path(db, entry["path"], protect_paths(db))
        claims = care25_client.paths(db, ctx, skip=(row["downloadClient"], row["downloadId"]))
        if care25_client.intersects(folder, claims):
            raise Review("Ein weiterer Auftrag beansprucht den Downloadordner.")
    check_window(ctx)
    job.update(block_requested=now)
    job["source_delete_requested"] = entry["client_delete"]
    db.save(job, "quarantine", "Warteschlangenaktion übermittelt. Antwort ausstehend.")
    params = dict(
        removeFromClient=str(entry["client_delete"]).lower(),
        blocklist=str(block).lower(),
        skipRedownload="true",
        changeCategory="false",
    )
    delete(api, "queue/" + str(positive(entry["id"])), params)
    if block:
        matches = matched(list(api.pages("blocklist")), row)
        if len(matches) != 1:
            raise Review("Sperre unbestätigt. Keine erneute Übermittlung.")
        job.update(block_id=positive(matches[0]["id"]), block_signature=digest(matches[0]))
    if any(r.get("id") == entry["id"] for r in api.queue()):
        raise Review("Listenänderung nicht bestätigt.")
    db.save(job, "quarantine" if block else "closed", "Lidarr hat die Listenänderung bestätigt.")
    if block and cfg["replace"] and job.get("defect") and db.config["searches"]:
        from music_defects import replacement

        replacement(db, ctx, job, now, api=api)
