"""Resume Beets comparisons and queue inspected tracks through the native import pipeline."""

import secrets
import time

from care23_beets import source, _text
import care23_candidates
import music_batch
import music_metadata
from music_audio import Review, digest

KEY = "care24.reviews"


def receipt(db, project):
    jobs = db.get("batch", [])
    rows = []
    for ident, track in project["mapping"].items():
        entry = db.get("audio-entry:" + ident, {})
        job = db.job(digest(["beets", ident])) or {}
        task = next(
            (
                t
                for t in jobs
                if t.get("source") == "submit"
                and t.get("proposal", {}).get("id") == ident
            ),
            {},
        )
        status = (
            job.get("status") or task.get("state") or ("open" if entry else "missing")
        )
        rows.append(
            dict(
                id=ident,
                track=track,
                name=_text(entry.get("name") or project["names"][ident]),
                state=status,
                reason=_text(job.get("reason") or task.get("reason")),
            )
        )
    return dict(
        session=project["session"],
        artist=project["artist"],
        album=project["album"],
        name=project["name"],
        at=project["at"],
        rows=rows,
        verified=bool(rows) and all(t["state"] == "verified" for t in rows),
    )


def remember(db, api, p):
    compare = care23_candidates.compare(db, api, p)[0]
    mapping = p.get("mapping")
    if (
        p.get("reference") != compare["reference"]
        or not isinstance(mapping, dict)
        or not mapping
        or not set(mapping) <= set(p["ids"])
        or any(type(x) is not int for x in mapping.values())
        or len(set(mapping.values())) != len(mapping)
    ):
        raise Review("Zuordnung erneut vergleichen")
    names = {}
    for entry in compare["entries"]:
        if entry["id"] not in mapping:
            continue
        if entry["duplicate"] or mapping[entry["id"]] not in {
            t["track"] for t in entry["choices"]
        }:
            raise Review("Auswahl oder Tonspur nicht eindeutig")
        names[entry["id"]] = entry["name"]
    if set(names) != set(mapping):
        raise Review("Unvollständige Auswahl")
    return dict(
        scope=digest(db.config),
        session=secrets.token_hex(16),
        artist=p["artist"],
        album=p["album"],
        mapping=mapping,
        names=names,
        name=compare["artist"] + " · " + compare["album"],
        at=int(time.time()),
        proof={i: digest([source(db, i)["hash"], t]) for i, t in mapping.items()},
        previews={},
    )


def handle(db, ctx, action, p):
    import music22

    api = music22.Lidarr(db.config, ctx)
    sessions = db.get(KEY, [])
    if action == "list":
        return dict(
            rows=[receipt(db, s) for s in sessions if s["scope"] == digest(db.config)]
        )
    if not db.config["enabled"]:
        raise Review("Musikprofil aktivieren")
    if action == "save":
        music_batch.check_window(ctx)
        if len(sessions) >= 25:
            raise Review("Zuerst eine alte Prüfsitzung entfernen")
        entry = remember(db, api, p)
        sessions.append(entry)
        db.put(KEY, sessions)
        return receipt(db, entry)
    entry = next(
        (
            s
            for s in sessions
            if s["session"] == p.get("session") and s["scope"] == digest(db.config)
        ),
        None,
    )
    if not entry:
        raise Review("Prüfsitzung neu laden")
    if action == "drop" and p.get("confirm") is True:
        sessions.remove(entry)
        db.put(KEY, sessions)
        return {}
    music_batch.check_window(ctx)
    if action == "preview":
        ident = p.get("id")
        track = entry["mapping"].get(ident)
        row = source(db, ident)
        if (
            not track
            or row.get("source") == "library"
            or digest([row["hash"], track]) != entry["proof"][ident]
        ):
            raise Review("Quelle geändert oder gesonderte Neuzuordnung erforderlich")
        selection = dict(
            id=ident, track=track, artist=entry["artist"], album=entry["album"]
        )
        plan = music_metadata.handle(db, api, ctx, "preview", selection)
        item = dict(selection, revision=plan["revision"], at=int(time.time()))
        entry["previews"][ident] = item
        db.put(KEY, sessions)
        tags = plan["actions"][0]["tags"]
        return dict(
            id=ident,
            revision=item["revision"],
            artist=tags["artist"],
            album=tags["album"],
            title=tags["title"],
            track=tags["tracknumber"],
        )
    if action == "submit" and p.get("confirm") is True:
        approved = p.get("approved")
        if (
            not isinstance(approved, dict)
            or not approved
            or not set(approved) <= set(entry["previews"])
        ):
            raise Review("Zuerst alle Ziele prüfen")
        # Insert all approved items in one transaction. Each worker later reads fresh source and target evidence.
        db.db.execute("SAVEPOINT care24_review")
        try:
            for ident, revision in approved.items():
                target = entry["previews"][ident]
                row = source(db, ident)
                if (
                    target["revision"] != revision
                    or row["status"] != "inspected"
                    or not 0 <= time.time() - target["at"] <= 600
                    or db.job(digest(["beets", ident]))
                ):
                    raise Review("Veraltete oder bereits verwendete Vorschau")
                music_batch.submit(db, ctx, row, target)
                del entry["previews"][ident]
            db.put(KEY, sessions)
        except Exception:
            db.db.execute("ROLLBACK TO care24_review")
            raise
        finally:
            db.db.execute("RELEASE care24_review")
        return receipt(db, entry)
    raise Review("Prüfsitzung oder Freigabe prüfen")
