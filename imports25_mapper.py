"""Resumable native port of beets-lidarr-mapper/scripts/beets_lidarr_cleanup.sh.
Album paths, flags, log files and marker semantics derive from the original.
Writes require a second, explicit alias of the exact library, complete MB IDs
on both copies, a frozen album inventory and independent recovery copies.
"""

import ctypes
import os
import re
import secrets
import shutil
import stat
import tempfile
import time
from pathlib import Path, PurePosixPath

import yaml

import care24_mapper as control
import imports23_mapper as adapter
import imports25_files as fs
from imports24 import guard
from music_audio import (
    Review,
    copy_checked,
    digest,
    sha256_file,
    stamp,
    verify_copy,
)
from music_batch import check_window

RUN = "imports25.mapper"
FLAGS = dict(
    write=False,
    mark=False,
    rescan=False,
    cover=False,
    genres=False,
    featuring=False,
    lyrics=False,
    synced=True,
    genius=False,
    tekstowo=False,
    as_is=False,
)
IDS = ("musicbrainz_albumid", "musicbrainz_trackid", "musicbrainz_releasetrackid")


def effective(config, options):
    """Allow only the four original plugins, never plugin paths or command text."""
    flags = options.get("mapper25")
    if not flags:
        return config
    config["import"]["quiet_fallback"] = "asis" if flags["as_is"] else "skip"
    if flags["cover"]:
        config["plugins"].append("embedart")
        config.update(art_filename="folder", embedart=dict(auto=True, ifempty=True))
    if flags["lyrics"]:
        config["plugins"].append("lyrics")
        sources = ["lrclib"] + [name for name in ("genius", "tekstowo") if flags[name]]
        config["lyrics"] = dict(auto=True, force=False, sources=sources, synced=flags["synced"])
    return config


def template(text):
    if not isinstance(text, str) or not text or len(text) > 65536:
        raise Review("Mapper-YAML mit maximal 64 KiB angeben")
    try:
        for token in yaml.scan(text):
            if isinstance(token, (yaml.tokens.AliasToken, yaml.tokens.AnchorToken, yaml.tokens.TagToken)):
                raise Review("Keine Verweise in Mapper-YAML.")
        root = yaml.safe_load(text)
    except (yaml.YAMLError, RecursionError):
        raise Review("Ungültiges Mapper-YAML.") from None
    if not isinstance(root, dict):
        raise Review("Mapper-Objekt angeben.")
    raw = root.get("plugins", [])
    plugins = raw.split() if isinstance(raw, str) else raw
    if (
        not isinstance(plugins, list)
        or not all(isinstance(s, str) for s in plugins)
        or not set(plugins) <= {"embedart", "lastgenre", "lyrics", "ftintitle"}
    ):
        raise Review("Nur die Originalplugins der Mapper-Vorlage zulässig.")
    match = root.get("match", {})
    prefs = match.get("preferred", {}) if isinstance(match, dict) else None
    imp = root.get("import", {})
    genre = root.get("lastgenre", {})
    lyric = root.get("lyrics", {})
    if not all(isinstance(x, dict) for x in (match, prefs, imp, genre, lyric)):
        raise Review("Ungültige Mapper-Bereiche.")
    opts = {
        k: match[k]
        for k in ("medium_rec_thresh", "rec_gap_thresh", "track_length_grace", "track_length_max")
        if k in match
    }
    for sec, dest, source in (
        (prefs, "original_year", "original_year"),
        (imp, "group_albums", "group_albums"),
        (imp, "quiet_fallback", "quiet_fallback"),
        (genre, "genre_count", "count"),
        (genre, "genre_weight", "min_weight"),
        (genre, "genre_source", "source"),
    ):
        if source in sec:
            opts[dest] = sec[source]
    values = control.validated(opts)
    sources = lyric.get("sources", [])
    if isinstance(sources, str):
        sources = sources.split()
    if not isinstance(sources, list) or not all(v in ("lrclib", "genius", "tekstowo") for v in sources):
        raise Review("Nicht unterstützte Liedtextquelle.")
    flags = dict(
        FLAGS,
        genres="lastgenre" in plugins,
        featuring="ftintitle" in plugins,
        cover="embedart" in plugins,
        lyrics="lyrics" in plugins,
        genius="genius" in sources,
        tekstowo="tekstowo" in sources,
        synced=lyric.get("synced", True) is True,
        as_is=values["quiet_fallback"] == "asis",
    )
    return dict(flags=flags, template=yaml.safe_dump(values, sort_keys=False, allow_unicode=True))


def signature(db):
    return digest([db.config, control.settings(db), db.get("imports23_options", adapter.OPTIONS)])


def configuration(db, flags):
    from imports24 import options

    if (
        not isinstance(flags, dict)
        or not flags.keys() <= FLAGS.keys()
        or any(type(v) is not bool for v in flags.values())
    ):
        raise Review("Ungültige Mapper-Optionen.")
    flags = FLAGS | flags
    return dict(
        db.get("imports23_options", adapter.OPTIONS),
        custom=control.settings(db),
        mapper25=flags,
        timeout=options(db)["beet_timeout"],
        genres=flags["genres"],
        featuring=flags["featuring"],
    )


def state(db):
    run = db.get(RUN, {})
    valid = signature(db) == run.get("scope")
    info = {k: v for k, v in run.items() if k != "rows"}
    rows = [
        {k: v for k, v in x.items() if k != "proofs"}
        for x in (run.get("rows") or [])
        if x.get("state") != "outside"
    ]
    prefs = db.get("imports25.mapper_defaults", {})
    defaults = prefs["flags"] if prefs.get("scope") == digest(db.config) else FLAGS
    return dict(**info, available=valid, rows=rows[-20:] if valid else [], defaults=defaults)


def exact(db, ctx, folder, snapshot):
    check_window(ctx)
    if guard(db.config, folder):
        raise Review("Geschützter Künstlerordner.")
    result = adapter.disk_files(db.config, ctx, folder, snapshot)
    if any(f["stamp"][-1] != 1 or guard(db.config, f["path"]) for f in result):
        raise Review("Verknüpfte oder geschützte Quelldatei.")
    return result


def fresh(db, api, ctx, p):
    check_window(ctx)
    if db.pending() or not db.config["enabled"] or db.get(RUN, {}).get("active"):
        raise Review("Importe zuerst abschließen und Musikprofil aktivieren.")
    cache = adapter.known(db, api, p.get("refresh") is True)
    work = adapter.folders(ctx, db.config, cache["paths"])
    prior = db.get(RUN, {})
    if any(x.get("state") == "running" for x in prior.get("rows", [])):
        raise Review("Vor einem neuen Stapel den unterbrochenen Vorgang prüfen.")
    done = (
        {x["group"]: x for x in prior.get("rows", []) if x.get("state") == "done"}
        if prior.get("scope") == signature(db)
        else {}
    )
    base = fs.root(library=True)
    rows = []
    for path, (n, group) in sorted(work.items()):
        if guard(db.config, path) or fs.exists(base, fs.local(db.config, path, True) / ".beets_done"):
            continue
        rows.append(done.get(group, dict(folder=path, count=n, group=group, state="outside")))
    token = secrets.token_urlsafe(24)
    db.put(
        RUN,
        dict(
            rows=rows,
            scope=signature(db),
            revision=token,
            active=False,
            at=int(time.time()),
            total=len(rows),
            complete=len([r for r in rows if r["state"] == "done"]),
            found=len(rows),
        ),
    )
    return state(db)


def resume(db, api, ctx, p):
    from imports25 import permitted, settings

    run = db.get(RUN, {})
    flags = p.get("flags")
    if (
        not run
        or run["scope"] != signature(db)
        or run.get("active")
        or p.get("revision") != run["revision"]
        or p.get("confirm") is not True
        or p.get("external") is not True
        or not db.config["enabled"]
        or not isinstance(flags, dict)
        or not flags.keys() <= FLAGS.keys()
        or any(type(v) is not bool for v in flags.values())
    ):
        raise Review("Neue Vorschau und Bestätigung der gewählten Metadatenquellen erforderlich.")
    flags = FLAGS | flags
    if flags["write"] or flags["mark"]:
        check_window(ctx)
        if p.get("write_confirm") is not True or not permitted(db, settings(db)):
            raise Review("Schreibrechte, Testimport und ausdrückliche Zustimmung erforderlich.")
        fs.root(library=True, write=True)
    if p.get("refresh") is True:
        check_window(ctx)
        adapter.known(db, api, True)
    if p.get("retry") is True:
        for row in run["rows"]:
            if row["state"] == "failed" and not row.get("backup"):
                row["state"] = "outside"
    for row in run["rows"]:
        if (flags["write"] or flags["mark"]) and row["state"] == "existing":
            row["state"] = "outside"
    run.pop("finished", None)
    run.update(
        active=True,
        flags=flags,
        revision=secrets.token_urlsafe(24),
        started=int(time.time()),
        complete=sum(r["state"] != "outside" for r in run["rows"]),
    )
    db.put(RUN, run)
    return state(db)


def swap(fd, a, b):
    lib = ctypes.CDLL(None, use_errno=True)
    if hasattr(lib, "renameat2"):
        fn, flag = lib.renameat2, 2
    elif hasattr(lib, "renameatx_np"):
        fn, flag = lib.renameatx_np, 2
    else:
        raise Review("Atomarer Austausch nicht verfügbar.")
    if fn(fd, os.fsencode(a), fd, os.fsencode(b), flag) != 0:
        raise OSError(ctypes.get_errno(), "Kein atomarer Austausch auf diesem Dateisystem möglich.")


def exchange(fd, name, src, expected, newsha):
    """Swap exactly the approved inode, undo a detected conflict before returning."""
    tmp = ".ba-copy-" + secrets.token_hex(16)
    old = os.stat(name, dir_fd=fd, follow_symlinks=False)
    if not stat.S_ISREG(old.st_mode) or stamp(old) != expected or old.st_nlink != 1:
        raise Review("Bibliothekstitel seit Freigabe geändert.")
    dst = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_EXCL, 0o600, dir_fd=fd)
    with os.fdopen(dst, "wb") as out, src.open("rb") as source:
        shutil.copyfileobj(source, out, 524288)
        if old.st_uid != os.geteuid() or old.st_gid != os.fstat(out.fileno()).st_gid:
            os.fchown(out.fileno(), old.st_uid, old.st_gid)
        os.fchmod(out.fileno(), stat.S_IMODE(old.st_mode) & 0o777)
        out.flush()
        os.fsync(out.fileno())
        prepared = os.fstat(out.fileno())
    import hashlib

    with os.fdopen(os.open(tmp, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd), "rb") as data:
        if hashlib.file_digest(data, "sha256").hexdigest() != newsha:
            raise Review("Arbeitskopie verändert.")
    if stamp(os.stat(name, dir_fd=fd, follow_symlinks=False)) != expected:
        raise Review("Quelldatei während der Vorbereitung verändert.")
    swap(fd, name, tmp)
    swapped = os.stat(tmp, dir_fd=fd, follow_symlinks=False)
    if (
        not os.path.samestat(old, swapped)
        or swapped.st_mtime_ns != old.st_mtime_ns
        or swapped.st_nlink != 1
    ):
        if os.path.samestat(prepared, os.stat(name, dir_fd=fd, follow_symlinks=False)):
            swap(fd, name, tmp)
        raise Review("Austausch nicht bestätigt. Sicherung prüfen.")
    os.unlink(tmp, dir_fd=fd)
    os.fsync(fd)
    return stamp(os.stat(name, dir_fd=fd, follow_symlinks=False))


def album(db, api, ctx, run, row):
    import music_metadata
    from imports25 import permitted, settings

    folder = row["folder"]
    files = exact(db, ctx, folder, row["group"])
    flags = run["flags"]
    root = fs.root(library=True)
    stage = music_metadata.stage()
    rel = fs.local(db.config, folder, True)
    if folder in adapter.known(db, api, True)["paths"]:
        raise Review("Album im Katalog inzwischen belegt.")
    amount = sum(f["stamp"][2] for f in files)
    if amount > db.config["max_mb"] * 1048576 or shutil.disk_usage(stage).free < amount * 3 + 134217728:
        raise Review("Arbeitsbereich zu klein.")
    with tempfile.TemporaryDirectory(prefix="ba-map-", dir=stage) as home:
        tmp = Path(home)
        work = tmp / "album"
        work.mkdir()
        sources = {}
        for i, item in enumerate(files):
            check_window(ctx)
            name = PurePosixPath(item["path"]).name
            dest = work / (str(i) + Path(name).suffix.lower())
            sha = copy_checked(root, rel / name, dest, item["stamp"])
            sources[name] = (sha, dest, verify_copy(dest), item["stamp"])
        if flags["cover"]:
            for name in ("cover.jpg", "folder.jpg", "cover.png", "folder.png"):
                try:
                    copy_checked(root, rel / name, work / name, limit=5 * 1048576)
                except FileNotFoundError:
                    continue
                break
        check_window(ctx)
        config = configuration(db, flags)
        adapter.run_beets(tmp, work, config)
        updates = []
        unverified = 0
        album_ids = set()
        seen = set()
        for name, (sha, dest, original, proof) in sources.items():
            check_window(ctx)
            st = dest.lstat()
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
                raise Review("Unerwartete Ausgabe des Taggers.")
            after = verify_copy(dest)
            if original["pcm"] != after["pcm"] or original["samples"] != after["samples"]:
                raise Review("Audiodaten verändert.")
            if not all(
                re.fullmatch(
                    r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", original["tags"].get(k, "")
                )
                and original["tags"][k] == after["tags"].get(k)
                for k in IDS
            ):
                unverified += 1
                continue
            edition = original["tags"]["musicbrainz_albumid"]
            identity = original["tags"]["musicbrainz_releasetrackid"]
            if identity in seen:
                raise Review("Mehrfacher Titel in der Ausgabe.")
            seen.add(identity)
            album_ids.add(edition)
            newsha = sha256_file(dest)
            if sha != newsha:
                updates.append((name, dest, proof, sha, newsha))
        row["beets"] = dict(state="preview", count=len(updates), reason=f"{unverified} ohne eindeutige ID")
        if unverified or len(album_ids) != 1:
            if flags["as_is"]:
                row.update(state="existing", reason="Unverändert behalten · Zuordnung unklar.")
                return
            raise Review("Gemeinsame Ausgabe nicht ausreichend belegt.")
        if not (flags["write"] or flags["mark"]):
            row.update(state="existing", reason="Metadaten geprüft, Bibliothek unverändert.")
            return
        if not permitted(db, settings(db)) or not db.config["enabled"]:
            raise Review("Schreibfreigabe abgelaufen.")
        root = fs.root(library=True, write=True)
        if files != exact(db, ctx, folder, row["group"]) or folder in adapter.known(db, api, True)["paths"]:
            raise Review("Zuordnung seit Vorschau geändert.")
        api.check_idle()
        with fs.directory(root, rel) as fd:
            if updates and flags["write"]:
                backup = stage / ("mapper-backup-" + secrets.token_hex(16))
                backup.mkdir(mode=0o700)
                row["backup"] = backup.name
                row["proofs"] = {}
                db.put(RUN, run)
                for name, _, old, sha, newsha in updates:
                    check_window(ctx)
                    if copy_checked(root, rel / name, backup / name, old) != sha:
                        raise Review("Originalkopie nicht verifizierbar.")
                    row["proofs"][name] = dict(old=sha, new=newsha)
                db.put(RUN, run)
                for name, dest, old, _, newsha in updates:
                    check_window(ctx)
                    row["proofs"][name]["current"] = exchange(fd, name, dest, old, newsha)
                    db.put(RUN, run)
            if flags["mark"] and (flags["write"] or not updates):
                check_window(ctx)
                if not fs.exists(root, rel / ".beets_done"):
                    mark = os.open(
                        ".beets_done",
                        os.O_WRONLY | os.O_NOFOLLOW | os.O_CREAT | os.O_EXCL,
                        0o600,
                        dir_fd=fd,
                    )
                    row["marker"] = stamp(os.fstat(mark))
                    os.close(mark)
            if flags["write"] and updates:
                # Persist recovery evidence beyond this run. No deduplication by album path.
                db.put(
                    "imports25.backup:" + row["backup"],
                    dict(scope=run["scope"], folder=folder, proofs=row["proofs"], marker=row.get("marker")),
                )
            row.update(
                state="done" if flags["write"] or not updates else "existing",
                reason="Vollständiger Ausgabenachweis vorhanden.",
            )
            row["beets"]["state"] = "corrections" if flags["write"] and updates else "preview"


def tick(db, api, ctx, now):
    run = db.get(RUN, {})
    if not run.get("active") or not ctx["media_allowed"]() or db.pending():
        return
    if run["scope"] != signature(db):
        run.update(active=False, reason="Regeln geändert")
        db.put(RUN, run)
        return
    if any(r["state"] == "running" for r in run["rows"]):
        run.update(active=False, reason="Unterbrochene Albumprüfung. Sicherungen vor Weiterarbeit prüfen.")
        db.put(RUN, run)
        return
    row = next((x for x in run["rows"] if x["state"] == "outside"), None)
    if row:
        row.update(state="running", at=now)
        db.put(RUN, run)
        try:
            album(db, api, ctx, run, row)
        except Exception as exc:
            reason = (
                str(exc)[:160]
                if isinstance(exc, Review)
                else "Prüfung abgebrochen. Sicherung kontrollieren."
            )
            row.update(state="failed", reason=reason, beets=dict(state="failed", reason=reason))
        run.update(complete=sum(r["state"] != "outside" for r in run["rows"]))
        db.put(RUN, run)
        return
    run.update(active=False, finished=now)
    db.put(RUN, run)
    if run["flags"]["rescan"] and any(r["state"] == "done" for r in run["rows"]) and not run.get("rescan"):
        check_window(ctx)
        api.check_idle()
        run["rescan"] = "sending"
        db.put(RUN, run)
        try:
            run["rescan"] = adapter.send_scan(api, db.config["library"])
        except Exception:
            run["rescan"] = "unbestätigt"
        db.put(RUN, run)


def archive(db, p):
    """Create one immutable report per export in a private NVMe directory."""
    import music_metadata

    run = db.get(RUN, {})
    if (
        not run
        or run.get("active")
        or run.get("scope") != signature(db)
        or not run.get("revision")
        or p.get("revision") != run["revision"]
        or p.get("confirm") is not True
    ):
        raise Review("Beendeten Stapel auswählen und Protokollablage bestätigen.")
    export = control.logs(run.get("rows", []))
    stage = music_metadata.stage()
    if stage.is_symlink() or stage.absolute() != stage.resolve() or not stage.is_dir():
        raise Review("Unsicherer Ablagepfad.")
    logs = export["files"]
    if any(
        not re.fullmatch(r"beets(?:_[a-z_]+)?\.log", name) or len(text) > 4000000
        for name, text in logs.items()
    ):
        raise Review("Unzulässiges oder zu umfangreiches Protokoll.")
    folder = Path(tempfile.mkdtemp(prefix="mapper-logs-", dir=stage))
    for name, text in logs.items():
        with os.fdopen(
            os.open(folder / name, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600),
            "w",
            encoding="utf-8",
        ) as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
    return dict(folder=folder.name, logs=sorted(logs), counts=export["counts"])


def handle(db, api, ctx, action, p):
    if action == "archive":
        return archive(db, p)
    if action == "settings":
        options = configuration(db, p.get("flags", state(db)["defaults"]))
        rendered = effective(adapter.beet_settings(options), options)
        return dict(
            text=yaml.safe_dump(rendered, sort_keys=False, allow_unicode=True),
            whitelist=options["custom"]["genre_whitelist"],
        )
    if action == "interrupt_ack":
        run = db.get(RUN, {})
        if (
            not run
            or run.get("active")
            or p.get("revision") != run["revision"]
            or p.get("confirm") is not True
        ):
            raise Review("Unterbrochenen Stapel erst bestätigen.")
        changed = False
        for item in run["rows"]:
            if item.get("state") == "running":
                item.update(state="interrupted", reason="Vorheriger Lauf unterbrochen. Nur manuell prüfen.")
                changed = True
        if not changed:
            raise Review("Kein unterbrochenes Album vorhanden.")
        db.put(RUN + ".interrupted:" + run["revision"], run)
        run.update(revision=secrets.token_urlsafe(24), reason="Unterbrochene Alben ausgelassen.")
        db.put(RUN, run)
        return state(db)
    if action == "backup_list":
        return backups(db)
    if action == "restore":
        return restore(db, api, ctx, p)
    if action == "status":
        return state(db)
    if action == "preview":
        return fresh(db, api, ctx, p)
    if action == "resume":
        return resume(db, api, ctx, p)
    if action == "stop":
        run = db.get(RUN, {})
        if not run or p.get("revision") != run.get("revision"):
            raise Review("Aktuellen Plan laden")
        run["active"] = False
        db.put(RUN, run)
        return state(db)
    if action == "logs":
        run = db.get(RUN, {})
        return control.logs(run.get("rows", []) if run.get("scope") == signature(db) else [])
    if action == "template":
        return template(p.get("text"))
    raise Review("Unbekannte Mapper-Anweisung.")


def backups(db):
    import json

    valid = signature(db)
    result = []
    for key, raw in db.db.execute(
        "SELECT k,v FROM meta WHERE k GLOB 'imports25.backup:mapper-backup-*' ORDER BY rowid DESC LIMIT 200"
    ):
        record = json.loads(raw)
        if record.get("scope") == valid:
            result.append(
                dict(
                    id=key.split(":", 1)[1],
                    folder=record["folder"],
                    count=len(record["proofs"]),
                    proof=digest(record),
                    restored=record.get("restored"),
                )
            )
    return dict(items=result)


def restore(db, api, ctx, p):
    """Conservative undo only for a complete and unchanged album receipt."""
    import music_metadata
    from imports25 import permitted, settings

    token = p.get("id", "")
    key = "imports25.backup:" + token
    rec = db.get(key)
    if (
        p.get("confirm") is not True
        or not re.fullmatch(r"mapper-backup-[a-f0-9]{32}", token)
        or not rec
        or rec.get("restored")
        or digest(rec) != p.get("proof")
        or rec["scope"] != signature(db)
        or db.get(RUN, {}).get("active")
        or not permitted(db, settings(db))
    ):
        raise Review("Aktuelle Sicherung und Bestätigung erforderlich.")
    folder = rec["folder"]
    check_window(ctx)
    if guard(db.config, folder) or folder in adapter.known(db, api, True)["paths"]:
        raise Review("Bibliothekseintrag geschützt oder inzwischen zugeordnet.")
    rel = fs.local(db.config, folder, True)
    root = fs.root(library=True, write=True)
    home = music_metadata.stage() / token
    if home.is_symlink() or not home.is_dir():
        raise Review("Sicherungsverzeichnis geändert.")
    api.check_idle()
    with fs.directory(root, rel) as fd:
        for name, proof in rec["proofs"].items():
            path = home / name
            check_window(ctx)
            if (
                not name
                or name.startswith(".")
                or PurePosixPath(name).name != name
                or not path.is_file()
                or path.is_symlink()
                or path.stat().st_nlink != 1
                or sha256_file(path) != proof["old"]
                or stamp(os.stat(name, dir_fd=fd, follow_symlinks=False)) != proof["current"]
            ):
                raise Review("Bibliothek oder Sicherung wurde geändert.")
        rec["restored"] = "running"
        db.put(key, rec)
        for name, proof in rec["proofs"].items():
            check_window(ctx)
            exchange(fd, name, home / name, proof["current"], proof["old"])
        if rec.get("marker"):
            marker = os.stat(".beets_done", dir_fd=fd, follow_symlinks=False)
            if stamp(marker) == rec["marker"] and stat.S_ISREG(marker.st_mode) and not marker.st_size:
                os.unlink(".beets_done", dir_fd=fd)
    rec["restored"] = int(time.time())
    db.put(key, rec)
    return backups(db)
