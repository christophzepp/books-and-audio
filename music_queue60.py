"""Reconcile failed, completed downloads by recording, never by the grab label.

Only original tags/recording evidence can corroborate an active official slot.
A child command is journalled separately and cannot retire the parent download.
"""

import contextlib
import json
import os
import re
import sqlite3
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from mutagen import MutagenError

import music22 as music
import music_blocks32
import music_pipeline46 as pipeline
import music_routes52 as routes
import music_watch45 as watch
from music_activation53 import intake_formats
from music_archive44 import _source
from music_archive52 import QUERY, versions
from music_audio import (
    IMPORT_AUDIO,
    Review,
    copy_checked,
    digest,
    inventory,
    mounted,
    norm,
    verify_copy,
)
from music_orphans40 import need
from music_recognition52 import normalize


def _artists(value):
    # Keep the entire name as well as a leading co-credit. No substring matches.
    text = norm(value)
    return {
        normalize(text),
        normalize(re.split(r", | feat[.]? | featuring | x ", text, 1)[0]),
    } - {""}


def mapping_only(preview, result, row, entries, files):
    """Allow only documented mismatches. Other or mixed objections stop intake."""
    if (
        result.get("policy_block")
        or result.get("actions")
        or not result.get("incoming")
    ):
        return False
    expected = {str(Path(row["outputPath"]) / n) for n in result["incoming"]}
    if expected != {
        str(Path(row["outputPath"]) / n)
        for n in entries
        if Path(n).suffix.lower() in IMPORT_AUDIO
    }:
        return False
    known = {v["path"] for v in files if v.get("path")}
    sizes = {str(Path(row["outputPath"]) / n): sig[2] for n, sig in entries.items()}
    paths = []
    for p in preview:
        if p.get("additionalFile") or p.get("path") in known:
            continue
        if p.get("downloadId") != row["downloadId"] or p.get("size") != sizes.get(
            p.get("path")
        ):
            return False
        paths.append(p.get("path"))
        for rejection in p.get("rejections") or []:
            if not isinstance(rejection, dict):
                return False
            why = norm(rejection.get("reason"))
            if why not in (
                "has missing tracks",
                "has unmatched tracks",
                "track not recognized",
            ) and not why.startswith(
                (
                    "couldn't find similar album for [",
                    "album match is not close enough:",
                    "track match is not close enough:",
                )
            ):
                return False
    return len(paths) == len(expected) and set(paths) == expected


def number(value):
    m = re.fullmatch(r"0*([1-9][0-9]*)(?:/[0-9]+)?", str(value))
    return int(m[1]) if m else None


def offset(entry, pairs):
    # A previous *identical* track may be listed twice in the download. Only
    # compact a complete contiguous sequence, within a single tagged disc.
    tags = entry["tags"]
    pos = number(tags.get("tracknumber"))
    if not pos or not entry.get("pcm"):
        return 0
    tracks = {}
    for e, _ in pairs:
        t = e["tags"]
        if any(
            norm(tags.get(k)) != norm(t.get(k))
            for k in ("artist", "album", "discnumber")
        ):
            continue
        n = number(t.get("tracknumber"))
        if not n or n in tracks or not e.get("pcm"):
            return 0
        tracks[n] = (e["pcm"], norm(t.get("title")), e["ms"])
    if pos > len(tracks) or not all(i in tracks for i in range(1, pos + 1)):
        return 0
    return pos - len(set(tracks[i] for i in range(1, pos + 1)))


def _choice(entry, hint, candidates, exclude, tolerance, shift=0):
    tags = entry["tags"]
    if entry.get("ambiguous") or entry.get("error"):
        return "unclear", None
    original = tags.get("musicbrainz_trackid")
    sounds = set((hint.get("acoustic") or {}).get("recordings") or ())
    labels = [tags.get("title"), tags.get("album"), Path(entry["path"]).stem]
    if any(
        normalize(e) and any(normalize(e) in normalize(v) for v in labels)
        for e in exclude
    ):
        return "excluded", None
    if len(sounds) > 1 or (original and sounds and original not in sounds):
        return "conflict", None
    local = hint.get("local66", {})
    fix = local.get("fix") or {}
    if fix:
        labels.append(fix.get("title"))
    artists = _artists(fix.get("artist") or tags.get("artist") or tags.get("albumartist"))
    if not fix:
        artists.update(normalize(v) for v in local.get("aliases", ()))
    if not artists:
        artists.update(normalize(x) for x in hint.get("confirmed_aliases", ()) if x)
    viable = {}
    for t in candidates:
        title = normalize(t["title"])
        artist = normalize(t["tart"] or t["artist"])
        if (
            not title
            or not artist
            or artist in ("variousartists", "unknown", "anonymous")
        ):
            continue
        if original and original != t["rec"] or sounds and t["rec"] not in sounds:
            continue
        if any(
            tags.get(k) and tags[k] != t[v]
            for k, v in (
                ("musicbrainz_albumid", "rel"),
                ("musicbrainz_releasetrackid", "ft"),
            )
        ):
            continue
        if versions(*labels) != versions(t["title"], t["edition"]):
            continue
        if any(
            normalize(e)
            and any(
                normalize(e) in normalize(v)
                for v in (t["title"], t["album"], t["edition"])
            )
            for e in exclude
        ):
            continue
        # Preserve version suffixes, punctuation-normalised only for tag matching.
        direct = title == normalize(fix.get("title") or tags.get("title")) and artist in artists
        by_id = bool(t["rec"] and (original == t["rec"] or sounds == {t["rec"]}))
        model = (
            hint.get("status") == "ok"
            and hint.get("confidence", 0) >= 75
            and normalize(hint.get("title")) == title
            and artist in _artists(hint.get("artist"))
        )
        exact = bool(
            normalize(tags.get("album"))
            and normalize(tags["album"]) == normalize(t["edition"])
        )
        delta = abs(t["ms"] - entry["ms"]) if t.get("ms") else 10**8
        if delta > min(tolerance, 2000):
            continue
        disc = number(tags.get("discnumber") or "1")
        pos = number(tags.get("tracknumber"))
        if not disc or disc != number(t["disc"]) or (tags.get("album") and not exact):
            continue
        if tags.get("tracknumber") and (not pos or pos != number(t["pos"])):
            if not (
                shift
                and pos
                and pos - shift == number(t["pos"])
                and exact
                and delta == 0
                and direct
            ):
                continue
        if not (
            direct
            and (by_id or exact and pos and delta <= 500)
            or by_id
            and model
            and not tags.get("title")
            and not artists
        ):
            continue
        if t["file"] or t.get("occupied"):
            return "present", None
        if (
            not t["active"]
            or t["state"] != "Official"
            or not t["am"]
            or not t.get("artist_active")
            or not all(
                t.get(k)
                for k in (
                    "tid",
                    "ft",
                    "rec",
                    "rel",
                    "arid",
                    "aid",
                    "rid",
                    "gid",
                    "artid",
                )
            )
        ):
            continue
        viable[t["tid"]] = (exact, t)
    if any(flag for flag, _ in viable.values()):
        viable = {k: v for k, v in viable.items() if v[0]}
    if len(viable) != 1:
        return ("ambiguous" if viable else "no_slot"), None
    return "candidate", next(iter(viable.values()))[1]


def resolve(pairs, catalog, exclude, tolerance):
    """One local catalog read transaction per download, including global occupancy."""
    decisions = []
    with contextlib.closing(
        sqlite3.connect(catalog.as_uri() + "?mode=ro", uri=True, timeout=4)
    ) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        ids = set()
        titles = set()
        for e, h in pairs:
            titles.update(
                normalize(v) for v in (e["tags"].get("title"), h.get("title")) if v
            )
            local = h.get("local66", {})
            if local.get("fix"):
                titles.add(normalize(local["fix"]["title"]))
            ids.update((h.get("acoustic") or {}).get("recordings") or ())
            if e["tags"].get("musicbrainz_trackid"):
                ids.add(e["tags"]["musicbrainz_trackid"])
        query = QUERY.replace(
            "SELECT ", "SELECT r.Title edition,ar.Monitored artist_active,", 1
        )
        # Restrict expensive joins to the requested titles. Shortlist on duration first.
        durations = {round(e["ms"] / 1000) + d for e, h in pairs for d in range(-3, 4)}
        need(0 < len(durations) <= 1750, "Ungültige Spieldauern")
        marks = ",".join("?" * len(durations))
        candidates = []
        for row in db.execute(
            f"SELECT Id,Title,ForeignRecordingId FROM Tracks WHERE Duration/1000 IN ({marks})",
            tuple(durations),
        ):
            if row[2] in ids or normalize(row[1]) in titles:
                candidates.append(row[0])
                need(len(candidates) <= 5000, "Zu viele gleichnamige Titel")
        tracks = []
        for start in range(0, len(candidates), 400):
            page = candidates[start : start + 400]
            sql = (
                query
                + " WHERE t.Id IN ("
                + ",".join("?" * len(page))
                + ") AND (r.Monitored=1 OR t.TrackFileId>0)"
            )
            tracks.extend(dict(r) for r in db.execute(sql, page))
        occupied = {
            x[0]
            for x in db.execute(
                "SELECT DISTINCT ForeignRecordingId FROM Tracks WHERE TrackFileId>0"
            )
        }
        for row in tracks:
            row["occupied"] = row["rec"] in occupied
        for e, h in pairs:
            status, target = _choice(e, h, tracks, exclude, tolerance, offset(e, pairs))
            decisions.append(
                dict(
                    entry=e, status=status, target=target, recognition=routes.display(h), local=h.get("local66", {})
                )
            )
    return consolidate(decisions)


def consolidate(decisions):
    groups = defaultdict(list)
    for d in decisions:
        if d["status"] == "candidate":
            groups[d["target"]["rec"]].append(d)
    for group in groups.values():
        if len(group) < 2:
            continue
        if len({(d["entry"]["pcm"], d["target"]["tid"]) for d in group}) != 1:
            for d in group:
                d["status"] = "collision"
        else:
            for d in sorted(group, key=lambda d: d["entry"]["path"])[1:]:
                d["status"] = "duplicate"
    return decisions


def eligible(db, job, *, review=False):
    r = job["row"]
    return (
        (
            job.get("status") == "new"
            or (review and job.get("status") == "review")
            or (job.get("status") == "retry" and 0 < job.get("next", 0) <= time.time())
        )
        and job.get("config") == digest(db.config)
        and job["id"] == music.identity(db.config, r)
        and music.ready(db.config, r)
        and not any(
            job.get(k)
            for k in (
                "work",
                "prep",
                "prep_error",
                "command",
                "body",
                "receipt",
                "sent_at",
                "undo_for",
                "arr25_mapping",
                "manifest40",
                "monitor45",
                "defect",
                "block_requested",
            )
        )
        and not (job.get("plan") or {}).get("policy_block")
        and (job.get("plan") or {}).get("triage") != "env"
    )


def checkpoint(db, api, ctx, job):
    music.require_window(ctx)
    cfg = db.config
    need(
        eligible(db, job, review=ctx.get("audio66_review") == digest(job))
        and db.get("auto")
        and db.get("tested") == digest(cfg)
        and not db.get("error")
        and not db.pending()
        and not db.get("halt50")
        and (pipeline.active(db) or {}).get("catalogue")
        and pipeline.allowed(db, "import")
        and pipeline.allowed(db, "rename"),
        "Freigaben, Quelle oder Warteschlange erneut prüfen",
    )
    watch._armed(db)
    music_blocks32.check(db, job["row"], api=api)
    music.refresh(api, cfg, job["row"])
    folder = music.folder_of(job["row"], cfg)
    watch._safe(db, job["row"]["outputPath"])
    need(
        folder.parts
        and norm(folder.parts[0]) == norm(cfg["category"])
        and len(folder.parts) > 1
        and ".books-audio-trash50" not in folder.parts,
        "Unzulässiger Musikordner",
    )
    return folder


def _plan(db, api, job, entries):
    from music_recovery import album_open

    row = job["row"]
    album_open(db, row["albumId"])
    api.check_idle()
    _free(api.queue(), row, None)
    plan = api.plan(row, entries)
    need(
        plan.get("independent60") is True
        and not plan.get("policy_block")
        and not plan.get("actions")
        and plan.get("triage") == "mapping"
        and len(plan.get("history", [])) == 1,
        "Quellzuordnung, Profil oder Downloadhistorie prüfen",
    )
    return digest(plan["history"])


def _catalog(api, row):
    from music_lookup54 import _source

    for attempt in range(3):
        try:
            path = _source()
            need(path, "Lidarr-Katalog für die Zweitprüfung erforderlich")
            with contextlib.closing(
                sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
            ) as db:
                db.execute("PRAGMA schema_version").fetchone()
            return path
        except sqlite3.OperationalError:
            if attempt == 2:
                raise Review("Lidarr-Katalog vorübergehend nicht lesbar") from None
            api.get("artist/" + str(music.positive(row["artistId"])))
            time.sleep(0.3)


def _inspect(db, ctx, folder, entries, cfg):
    import tempfile

    from music_batch43 import policy
    from music_pool44 import _metadata

    root = mounted(music.DOWNLOADS)
    need(os.statvfs(root).f_flag & os.ST_RDONLY, "Eingang schreibgeschützt einbinden")
    for name, sig in sorted(entries.items()):
        ext = Path(name).suffix.lower()
        if ext not in IMPORT_AUDIO:
            continue
        music.require_window(ctx)
        rel = Path(folder) / name
        e = dict(path=str(rel), stamp=sig, size=sig[2], tags={}, ms=0)
        try:
            watch._safe(db, str(Path(cfg["inbox"]) / rel))
            need(
                ext[1:] in intake_formats(cfg) and sig[-1] == 1,
                "Format oder Verknüpfung prüfen",
            )
            with (
                _source(root, rel, sig),
                tempfile.TemporaryDirectory(dir=mounted(music.STAGE)) as temp,
            ):
                copy = Path(temp) / ("probe" + ext)
                e["sha256"] = copy_checked(root, rel, copy, sig)
                with copy.open("rb") as f:
                    e.update(_metadata(f, ext))
                need(
                    not e.get("legacy_wave53")
                    or policy(db)["repairs"]
                    and pipeline.allowed(db, "repair"),
                    "WAV-Reparatur nicht freigegeben",
                )
                audio = verify_copy(copy)
                need(
                    audio["pcm"]
                    and abs(e["ms"] - round(1000 * audio["samples"] / audio["rate"]))
                    <= 100,
                    "Abweichende Tonspur",
                )
                e["pcm"] = audio["pcm"]
        except (OSError, ValueError, RuntimeError, MutagenError) as exc:
            e["error"] = type(exc).__name__
        yield e


def analyze(db, api, ctx, job, *, openai_only=False):
    folder = checkpoint(db, api, ctx, job)
    entries = inventory(music.DOWNLOADS, folder, db.config)
    origin = _plan(db, api, job, entries)
    rows = list(_inspect(db, ctx, folder, entries, db.config))
    need(rows, "Keine unterstützten Aufnahmen")
    valid = [e for e in rows if not e.get("error") and not e["ambiguous"]]
    invalid = [
        dict(entry=e, status="unreadable", target=None, recognition={})
        for e in rows
        if e not in valid
    ]
    prefs = routes.consent(db)
    items = [
        routes.item(
            prefs,
            str(i),
            e["tags"],
            e["ms"],
            root=music.DOWNLOADS,
            rel=Path(e["path"]),
            signature=e["stamp"],
            filename=e["path"], sha256=e["sha256"], pcm=e["pcm"],
            folder=folder.name,
        )
        for i, e in enumerate(valid)
    ]
    hints = (
        routes.recognize(
            ctx,
            items,
            openai_only=openai_only,
            checkpoint=lambda: music.require_window(ctx),
        )
        if pipeline.active(db)["ai"]
        else {}
    )
    path = _catalog(api, job["row"])
    need(path, "Lidarr-Katalog für die Zweitprüfung erforderlich")
    from audio66 import local_matches

    pairs = [(e, dict(hints.get(str(i), {}), local66=local))
             for i, (e, local) in enumerate(zip(valid, local_matches(db, valid)))]
    decisions = (
        resolve(pairs, path, db.config["exclude"], db.config["tolerance_ms"])
        if pairs
        else []
    )
    need(
        inventory(music.DOWNLOADS, folder, db.config) == entries,
        "Quelle während der Analyse geändert",
    )
    return entries, decisions + invalid, origin


def _free(queue, row, target):
    """Only our own completed failed grab may occupy this album in the queue."""
    seen = 0
    source = Path(row["outputPath"])
    for other in queue:
        if other.get("downloadId") == row["downloadId"]:
            need(music.queue_record(other) == row, "Download geändert")
            seen += 1
            continue
        need(
            type(other.get("albumId")) is int
            and other["albumId"] > 0
            and (target is None or other["albumId"] != target["aid"]),
            "Ziel durch anderen Auftrag reserviert",
        )
        if other.get("outputPath"):
            need(
                not watch.overlap(source, other["outputPath"]),
                "Anderer Auftrag nutzt diesen Ordner",
            )
    need(seen == 1, "Keine eindeutige Downloadhistorie")


@dataclass(frozen=True)
class Intake:
    parent: str
    source: str
    snapshot: str
    row_hash: str
    origin: str

    def check(self, db, api, ctx, z):
        job = db.job(self.parent)
        need(job and digest(job["row"]) == self.row_hash, "Übernahmequelle geändert")
        folder = checkpoint(db, api, ctx, job)
        entries = inventory(music.DOWNLOADS, folder, db.config)
        need(
            digest(entries) == self.snapshot
            and _plan(db, api, job, entries) == self.origin,
            "Ordnerinhalt geändert",
        )
        _free(api.queue(), job["row"], z)
        target = dict(job["row"], artistId=z["arid"], albumId=z["aid"])
        music_blocks32.check(db, target, api=api)
        with contextlib.closing(
            sqlite3.connect(_catalog(api, job["row"]).as_uri() + "?mode=ro", uri=True)
        ) as c:
            c.execute("PRAGMA query_only=ON")
            c.execute("PRAGMA trusted_schema=OFF")
            need(
                not c.execute(
                    "SELECT 1 FROM Tracks WHERE ForeignRecordingId=? AND TrackFileId>0 LIMIT 1",
                    (z["rec"],),
                ).fetchone(),
                "Aufnahme inzwischen vorhanden",
            )
            hit = c.execute(
                """SELECT t.ForeignRecordingId, r.Title FROM Tracks t
                    JOIN AlbumReleases r ON r.Id=t.AlbumReleaseId JOIN Albums a ON a.Id=r.AlbumId
                    JOIN Artists ar ON ar.ArtistMetadataId=a.ArtistMetadataId
                    WHERE t.Id=? AND r.Id=? AND a.Id=? AND ar.Id=? AND r.Monitored=1
                    AND ar.Monitored=1 AND a.Monitored=1 AND r.Status='Official' AND coalesce(t.TrackFileId,0)=0""",
                (z["tid"], z["rid"], z["aid"], z["arid"]),
            ).fetchall()
            need(
                hit == [(z["rec"], z["edition"])], "Katalogplatz oder Ausgabe geändert"
            )


LABELS = {
    "no_slot": "kein passender Katalogplatz",
    "duplicate": "doppelte Tonspur",
    "present": "bereits vorhanden",
    "excluded": "Profilfilter",
    "unclear": "Metadaten unklar",
    "conflict": "Kennungen widersprechen sich",
    "collision": "unterschiedliche Tonspuren",
    "ambiguous": "mehrere passende Ziele",
    "unreadable": "Datei oder Format prüfen",
    "verified": "bestätigt",
    "previously_verified": "bereits bestätigt",
    "held": "Prüfung nötig",
    "candidate": "passend",
    "ready": "bereit",
}


def execute(db, api, ctx, job, *, apply=False, openai_only=False, inspect_plan=None):
    """Run inside both worker locks. Never use operator input as a path or a target."""
    import music_import52

    prior = db.get(pipeline.CASES + job["id"], {})
    need(
        prior.get("state") not in ("hold", "manual", "pending")
        and pipeline._rule(db, prior) != "hold",
        "Bewusste Rückstellung oder früheren Versand prüfen",
    )
    entries, items, origin = analyze(db, api, ctx, job, openai_only=openai_only)
    if inspect_plan:
        inspect_plan(entries, items, origin)
    for d in items:
        if d["status"] != "candidate":
            continue
        e, z = d["entry"], d["target"]
        b = Intake(
            job["id"], digest([e, z]), digest(entries), digest(job["row"]), origin
        )
        try:
            result = music_import52.import_one(
                ctx,
                db,
                api,
                e,
                dict(state="candidate", target=z),
                confirm=apply,
                intake=b,
            )
            d["status"] = result["state"]
            d["receipt"] = {
                k: result[k] for k in ("tid", "fid", "command") if k in result
            }
        except Review as exc:
            if db.pending():
                raise
            d.update(status="held", reason=str(exc)[:155])
    result = [
        dict(
            title=(d["entry"]["tags"].get("title") or "")[:128],
            artist=(d["entry"]["tags"].get("artist") or "")[:128],
            delta=abs(d["entry"]["ms"] - d["target"]["ms"]) if d["target"] else None,
            state=d["status"],
            recognition=d["recognition"],
            receipt=d.get("receipt"),
            reason=d.get("reason", ""),
        )
        for d in items
    ]
    if apply:
        counts = Counter(x["state"] for x in result)
        complete = all(
            s in ("present", "previously_verified", "verified", "duplicate")
            for s in counts
        )
        job["queueResult60"] = result
        job["input_snapshot"] = digest(entries)
        job["input_files"] = sorted(
            k for k in entries if Path(k).suffix.lower() in IMPORT_AUDIO
        )
        summary = " · ".join(f"{v} {LABELS[k]}" for k, v in counts.items())
        db.save(job, "finished" if complete else "review", summary)
        record = pipeline._new(
            db, job["id"], "queue", job["row"]["title"], int(time.time())
        )
        proofs = [item["recognition"] for item in result if item.get("recognition")]
        record.update(
            artist=result[0]["artist"], title=result[0]["title"], issue=summary, tracks=len(result),
            recognition=dict(requested=len(proofs), processed=sum(
                x.get("status") in ("ok", "unknown") for x in proofs
            ), identified=sum(x.get("status") == "ok" for x in proofs), examples=proofs[:10]),
        )
        pipeline._store(
            db,
            record,
            "verified" if complete else "check",
            int(time.time()),
            "" if complete else summary,
        )
    return result


def fallback(db, api, ctx, job):
    """Optional second opinion for a rejected package. A normal import always has priority."""
    import music_lookup54

    opts = pipeline.active(db)
    if not (
        opts
        and opts.get("catalogue")
        and db.get("auto")
        and eligible(db, job)
        and db.get("tested") == digest(db.config)
        and music_lookup54._source()
    ):
        return False
    execute(db, api, ctx, job, apply=True)
    return True


def manual_allowed(ctx):
    """A single explicit, local batch can wake media only while the host is idle."""
    import datetime as dt
    from zoneinfo import ZoneInfo

    import maintenance22 as m
    import managed40
    import runtime22

    o = ctx["ops"]
    cfg = o.get("schedule", {})
    snap = ctx["host"]({"op": "status"})
    now = o.clock()
    if not managed40.selected() or not (
        cfg.get("mode") == "active"
        and cfg.get("paused") is False
        and cfg.get("zone") == "Europe/Berlin"
        and m._media_idle(snap, now)
        and snap.get("last_ok") is True
        and snap.get("resources40") is True
        and snap.get("playback_busy", False) is False
        and not snap.get("busy")
        and not runtime22.pressure()["busy"]
        and ctx.get("checked50", {}).get("ok")
    ):
        return False
    proof = managed40.read(now, cfg)
    local = dt.datetime.fromtimestamp(now, ZoneInfo(cfg["zone"]))
    return (
        proof["ready"]
        and 7 <= local.hour < 19
        and all(
            j["status"] == "done" and j["next"] > now + 900
            for j in proof["jobs"].values()
        )
    )


def main():
    import argparse

    import operations22
    import runtime22
    import safety50

    parser = argparse.ArgumentParser(
        description="Abgeschlossene Lidarr-Fehlimporte nach einzelnen Aufnahmen prüfen"
    )
    parser.add_argument("ids", nargs="+", help="vollständige Auftragskennungen")
    parser.add_argument(
        "--apply", action="store_true", help="Freie Positionen einzeln kopieren"
    )
    parser.add_argument(
        "--manual-window",
        action="store_true",
        help="Einmaliger Tageslauf mit allen Schutzprüfungen",
    )
    parser.add_argument("--openai-only", action="store_true")
    args = parser.parse_args()
    need(
        len(set(args.ids)) == len(args.ids)
        and all(re.fullmatch("[a-f0-9]{64}", k) for k in args.ids),
        "Auftragskennungen prüfen",
    )
    ctx = runtime22.context(operations22.Operations())
    ctx["production50"] = True
    if args.manual_window:
        ctx["media_allowed"] = lambda: manual_allowed(ctx)
    problems = 0
    for key in args.ids:
        with ctx["import_lock"]() as acquired:
            need(acquired, "Importprozess belegt")
            with music.database(ctx) as db:
                ctx["checked50"] = db.get(safety50.KEY, {})
                need(safety50.ensure(db, ctx, int(time.time())), "Startprüfung fehlt")
                job = db.job(key)
                need(
                    job and eligible(db, job),
                    "Auftrag verändert oder bereits bearbeitet",
                )
                try:
                    result = execute(
                        db,
                        music.Lidarr(db.config, ctx),
                        ctx,
                        job,
                        apply=args.apply,
                        openai_only=args.openai_only,
                    )
                    print(
                        json.dumps(dict(id=key, tracks=result), ensure_ascii=False),
                        flush=True,
                    )
                except Review as exc:
                    print(
                        json.dumps(
                            dict(id=key, error=str(exc)[:155]), ensure_ascii=False
                        ),
                        flush=True,
                    )
                    if db.pending():
                        raise
                    problems += 1
    return int(bool(problems))


if __name__ == "__main__":
    raise SystemExit(main())
