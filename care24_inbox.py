"""Managed inboxes based on Beets-Flask file_upload.py, inbox.py and config_bf_example.yaml.
MIT, see third_party/care/beets/LICENSE. Logical folders keep the existing random NVMe file identities.
"""

from fnmatch import fnmatchcase
from pathlib import PurePosixPath

import care23_beets
import imports23
import imports23_mapper
import music_batch
import music_metadata
from music_audio import Review, digest, norm
from music_lidarr import positive

STORE = "care24.inboxes"
DEFAULT = dict(
    mode="off", hide=[], delay=300, threshold=None, separator="; ", ignore=True
)
IGNORE = [".*", "*~", "system volume information", "lost+found", "__macosx"]


def folder(value):
    if (
        type(value) is not str
        or len(value) > 180
        or not value.isprintable()
        or "\\" in value
        or ":" in value
        or len(value.split("/")) > 6
        or any(
            t != t.strip() or not t or t.startswith(".") or len(t) > 80
            for t in value.split("/")
        )
    ):
        raise Review(
            "Ordner innerhalb des Upload-Eingangs wählen. Maximal sechs Ebenen."
        )
    return value


def profile(db, name):
    cfg = db.get(STORE, {}).get(name, {})
    return (
        cfg.get("rules", DEFAULT) if cfg.get("scope") == digest(db.config) else DEFAULT
    )


def hidden(name, options):
    return any(
        fnmatchcase(name.casefold(), s.casefold())
        for s in options["hide"] + (IGNORE if options["ignore"] else [])
    )


def threshold(db, options):
    if options["threshold"] is not None:
        return options["threshold"]
    cfg = imports23_mapper.beet_settings(
        imports23.OPTIONS | db.get("imports23_options", {})
    )
    return round(100 * (1 - cfg["match"]["strong_rec_thresh"]))


def snapshot(db):
    result = {name: [] for name in db.get(STORE, {})}
    result.setdefault("Uploads", [])
    for item in care23_beets.rows(db):
        source = care23_beets.source(db, item["id"])
        if (
            source.get("source", "upload") != "upload"
            or source.get("batch")
            or source.get("parent")
        ):
            continue
        name = source.get("inbox24", "Uploads")
        entry = source.get("auto24", {})
        state = entry.get("state")
        if source.get("job"):
            job = db.job(source["job"])
            state = job.get("status") if job else "unknown"
        result.setdefault(name, []).append(
            dict(
                id=item["id"],
                file=item["name"],
                bytes=item["size"],
                artist=item["artist"],
                title=item["title"],
                album=item["album"],
                status=state or item["status"],
                score=entry.get("score"),
                reason=entry.get("reason"),
                revision=digest(source),
                editable=item["editable"],
                tagged=bool(item["artist"] and item["album"] and item["title"]),
            )
        )
    profiles = {}
    for name, rows in result.items():
        opts = profile(db, name)
        for row in rows:
            row["artist"] = opts["separator"].join(
                s.strip() for s in row["artist"].split(";") if s.strip()
            )
        profiles[name] = dict(
            options=opts,
            revision=digest([name, db.config, opts]),
            threshold=threshold(db, opts),
            rows=[r for r in rows if not hidden(r["file"], opts)],
            count=len(rows),
            size=sum(r["bytes"] for r in rows),
            tagged=sum(r["tagged"] for r in rows),
            imported=sum(r["status"] == "verified" for r in rows),
        )
    return dict(folders=profiles)


def handle(db, ctx, op, p):
    import music22

    if op == "list":
        return snapshot(db)
    if not db.config.get("enabled"):
        raise Review("Musikprofil aktivieren")
    name = folder(p.get("folder"))
    options = profile(db, name)
    rules = db.get(STORE, {})
    if name not in rules and len(rules) >= 50:
        raise Review("Maximal 50 Eingangsordner")
    if op == "save":
        if p.get("revision") != digest([name, db.config, options]):
            raise Review("Ordner neu laden")
        opts = p.get("options")
        if (
            type(opts) is not dict
            or set(opts) != set(DEFAULT)
            or opts["mode"] not in ("off", "preview", "auto")
            or type(opts["ignore"]) is not bool
            or type(opts["hide"]) is not list
            or len(opts["hide"]) > 30
            or any(
                type(v) is not str or not 1 <= len(v) <= 120 or not v.isprintable()
                for v in opts["hide"]
            )
            or type(opts["delay"]) is not int
            or not 0 <= opts["delay"] <= 604800
            or opts["threshold"] is not None
            and (
                type(opts["threshold"]) is not int or not 1 <= opts["threshold"] <= 100
            )
            or type(opts["separator"]) is not str
            or not opts["separator"].isprintable()
            or not 1 <= len(opts["separator"]) <= 12
        ):
            raise Review("Ordnerregeln prüfen")
        if opts["mode"] == "auto" and p.get("confirm") is not True:
            raise Review("Automatischen Import bestätigen")
        rules[name] = dict(rules=opts, scope=digest(db.config))
        db.put(STORE, rules)
        return snapshot(db)
    if op == "start":
        filename = p.get("name")
        if type(filename) is not str or "/" in filename or "\\" in filename:
            raise Review("Nur einzelne Dateinamen zulässig")
        if hidden(filename, options):
            raise Review("Die gewählte Datei wird von der Ordnerregel ausgeschlossen")
        item = music_metadata.handle(
            db,
            music22.Lidarr(db.config, ctx),
            ctx,
            "start",
            dict(name=filename, size=p.get("size")),
        )
        row = care23_beets.source(db, item["id"])
        row["inbox24"] = name
        if options["mode"] != "off":
            row["auto24"] = dict(
                state="waiting",
                revision=digest([db.config, options, threshold(db, options)]),
            )
            db.put("care24.inbox.pending", True)
        music_metadata.store(db, row)
        if name not in rules:
            rules[name] = dict(rules=options, scope=digest(db.config))
            db.put(STORE, rules)
        return item
    if op == "resume":
        rows = []
        for (k,) in db.db.execute(
            "SELECT k FROM meta WHERE k LIKE 'audio-entry:%' LIMIT 250"
        ):
            item = db.get(k)
            if (
                item.get("status") in ("upload", "ready")
                and item.get("inbox24", "Uploads") == name
                and item.get("source", "upload") == "upload"
                and not any(item.get(k) for k in ("batch", "derived", "parent"))
                and item["name"] == p.get("name")
                and item["size"] == p.get("size")
            ):
                rows.append({k: item[k] for k in ("id", "bytes")})
        if len(rows) > 1:
            raise Review("Mehrere passende Uploads. Arbeitskopien prüfen.")
        return rows[0] if rows else {}
    raise Review("Ordneraktion prüfen")


def preview(db, ctx, row, options):
    import music22

    api = music22.Lidarr(db.config, ctx)
    music_batch.verify_row(db, api, ctx, row)
    directory = str(PurePosixPath(db.config["stage"]) / music_metadata.relative_entry(row))
    candidates = api.get(
        "manualimport",
        folder=directory,
        filterExistingFiles="true",
        replaceExistingFiles="false",
    )
    exact = [
        item
        for item in candidates
        if item.get("path") == directory + "/" + music_metadata.path_of(row).name
        and item.get("size") == row["size"]
        and not item.get("rejections")
        and len(item.get("tracks") or []) == 1
    ]
    if len(exact) != 1:
        raise Review("Keine eindeutige Ausgabe, bitte manuell vergleichen")
    item = exact[0]
    target = dict(
        id=row["id"],
        artist=positive(item["artist"]["id"]),
        album=positive(item["album"]["id"]),
        track=positive(item["tracks"][0]["id"]),
    )
    plan = music_metadata.handle(db, api, ctx, "preview", target)
    tags = plan["actions"][0]["tags"]
    before = row["proof"]["tags"]
    ids = ("musicbrainz_albumid", "musicbrainz_releasetrackid", "musicbrainz_trackid")
    if any(before.get(k) and before[k] != tags[k] for k in ids):
        raise Review("Abweichende MusicBrainz-Kennung")
    score = sum(
        w
        for k, w in dict(
            artist=20,
            album=20,
            title=20,
            tracknumber=10,
            musicbrainz_albumid=15,
            musicbrainz_releasetrackid=15,
        ).items()
        if norm(before.get(k)) == norm(tags[k])
    )
    status = dict(
        state="preview",
        score=score,
        reason=f"{tags['artist']} · {tags['album']} · {tags['title']}",
    )
    if options["mode"] == "auto":
        if (
            db.get("auto")
            and db.get("tested") == digest(db.config)
            and db.config["sole_owner"]
            and db.config["gate_confirmed"]
            and score >= threshold(db, options)
            and all(before.get(k) == tags[k] for k in ids)
        ):
            music_batch.submit(
                db,
                ctx,
                care23_beets.source(db, row["id"]),
                dict(target, revision=plan["revision"]),
            )
            status.update(state="queued")
        else:
            status.update(
                state="review", reason="Freigaben, Identitäten oder Schwelle prüfen"
            )
    return status


def tick(db, ctx, now):
    if not db.get("care24.inbox.pending") or not ctx["media_allowed"]() or db.pending():
        return
    waiting = False
    for (key,) in db.db.execute(
        "SELECT k FROM meta WHERE k LIKE 'audio-entry:%' AND json_extract(v,'$.auto24.state')='waiting' LIMIT 250"
    ):
        waiting = True
        row = db.get(key)
        name = row["inbox24"]
        opts = profile(db, name)
        if (
            row.get("status") != "inspected"
            or now - row.get("inspected24", row["created"]) < opts["delay"]
        ):
            continue
        auto = row["auto24"]
        if (
            auto["revision"] != digest([db.config, opts, threshold(db, opts)])
            or opts["mode"] == "off"
            or row.get("preview")
            or row.get("derived")
            or row.get("batch")
            or row.get("parent")
            or hidden(row["name"], opts)
            or row.get("source", "upload") != "upload"
        ):
            auto.update(state="review", reason="Regeln oder Kopie geändert")
            music_metadata.store(db, row)
            continue
        auto.update(state="checking")
        music_metadata.store(db, row)
        try:
            status = preview(db, ctx, row, opts)
        except Exception as exc:
            status = dict(
                state="review",
                reason=str(exc)[:160]
                if isinstance(exc, Review)
                else "Vorschau nicht bestätigt",
            )
        row = care23_beets.source(db, row["id"])
        row["auto24"].update(status)
        music_metadata.store(db, row)
        return
    if not waiting:
        db.put("care24.inbox.pending", False)
