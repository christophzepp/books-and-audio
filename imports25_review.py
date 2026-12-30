"""Import queue inspector and explicit read-only tag roots.

Adapted from Lidarr Cleaner queue_check.py, Lidarr AI Import resolver.py and
Importarr config.py/takeout.py. A queue ID is not a permanent source identity.
Action requests include both profile/row and file snapshots.
"""

import hashlib
import os
import re
import time
from pathlib import Path, PurePosixPath

from music_activation53 import intake_formats
from imports24 import guard
from music_audio import Review, digest, inventory, mounted, opened, relative, stamp
from music_batch import check_window, queue
from music_lidarr import positive
from third_party.imports.lidarr_api import artist_key, split_candidates

BASE = Path("/music-tag-roots")


def roots():
    """Only direct read-only bind mounts can be profiled as independent tag inputs."""
    try:
        with open("/proc/self/mountinfo", encoding="utf-8") as f:
            names = []
            children = set()
            for line in f:
                chunks = line.split()
                if len(chunks) < 6:
                    continue
                target = PurePosixPath(chunks[4])
                if not target.is_relative_to(BASE) or target == BASE:
                    continue
                if target.parent != BASE or "ro" not in chunks[5].split(","):
                    children.add(target.relative_to(BASE).parts[0])
                elif re.fullmatch(r"[a-zA-Z0-9_-]{1,48}", target.name):
                    names.append(target.name)
            return sorted(k for k in set(names) - children if names.count(k) == 1)
    except OSError:
        return []


def tag_file(db, ctx, alias, name):
    check_window(ctx)
    if not db.config.get("enabled") or alias not in roots() or BASE.is_symlink() or BASE.resolve() != BASE:
        raise Review("Nur die einzeln schreibgeschützt eingebundenen Medienwurzeln auswählen.")
    if not isinstance(name, str):
        raise Review("Relativen Dateinamen angeben.")
    from imports25_audio import allowed

    root = mounted(BASE / alias)
    rel = relative("/" + name, "/")
    if guard(db.config, root / rel) or rel.suffix.lower() not in (
        {"." + x for x in intake_formats(db.config)} | allowed(db)
    ):
        raise Review("Datei geschützt oder Format nicht freigegeben.")
    with opened(root, rel) as fd:
        st = os.fstat(fd)
        if (
            st.st_nlink != 1
            or st.st_dev != root.stat().st_dev
            or st.st_mtime > time.time() - db.config["quiet"]
        ):
            raise Review("Keine ruhende, unabhängig gespeicherte Mediendatei.")
    return dict(
        alias=alias, name=name, path=str(root / rel), stamp=stamp(st), folder=str((root / rel).parent)
    )


def list_rows(db, api, ctx, p):
    from music22 import identity, queue_record
    from third_party.imports.rules import quality_rank

    check_window(ctx)
    pno = positive(p.get("page", 1))
    records = []
    scores = {}
    for entry in api.queue():
        row = queue_record(entry)
        # Keep all status messages, even when an artist or download is unknown.
        messages = entry.get("statusMessages") or []
        reasons = []
        for item in messages:
            for reason in [item.get("title"), *(item.get("messages") or [])]:
                if isinstance(reason, str) and reason:
                    reasons.append(reason[:300])
        unknown = not row["artistId"] or not row["albumId"]
        comparable = not unknown and row["status"] == "completed" and not row["sizeleft"]
        target = (row["artistId"], row["albumId"])
        name = str(((entry.get("quality") or {}).get("quality") or {}).get("name") or "")[:64]
        if comparable:
            scores.setdefault(target, []).append((quality_rank(name), name, row["id"]))
        job = (
            identity(db.config, row)
            if row["downloadClient"] == db.config["client"] and row["downloadId"]
            else None
        )
        records.append(
            dict(
                row=row,
                job=job,
                proof=digest([db.config, row]),
                id=row["id"],
                unknown=unknown,
                title=str(row["title"] or "Ohne Titel")[:200],
                artist=row["artistId"],
                album=row["albumId"],
                issues=list(dict.fromkeys(reasons))[:16],
                client=row["downloadClient"],
                state=row["trackedDownloadState"] or row["status"],
                quality=name,
                target=target,
            )
        )
    available = []
    for item in records:
        row = item.pop("row")
        values = scores.get(item.pop("target"), [])
        if len(values) > 1:
            item["comparison"] = [
                dict(rank=rank, quality=name, queue_id=key)
                for rank, name, key in sorted(values, key=lambda x: -x[0])[:16]
            ]
        if not (
            item["unknown"] or item["issues"] or item.get("comparison") or item["state"] == "importFailed"
        ):
            continue
        if p.get("unknown") is True and not item["unknown"]:
            continue
        if (
            p.get("query")
            and str(p.get("query")).casefold()
            not in (item["title"] + " " + " ".join(item["issues"])).casefold()
        ):
            continue
        item["can_stage"] = bool(
            item["job"]
            and row["status"] == "completed"
            and row["sizeleft"] == 0
            and row["trackedDownloadState"] == "importFailed"
            and row.get("outputPath")
        )
        available.append(item)
    return dict(rows=available[20 * (pno - 1) : 20 * pno], page=pno, total=len(available))


def exact(db, api, ctx, p):
    from music22 import identity, queue_record

    check_window(ctx)
    key = positive(p.get("id"))
    queue_rows = api.queue()
    matching = [r for r in queue_rows if r.get("id") == key]
    if len(matching) != 1:
        raise Review("Warteschlangeneintrag geändert oder nicht eindeutig.")
    row = queue_record(matching[0])
    if p.get("proof") != digest([db.config, row]):
        raise Review("Warteschlange oder Profil geändert.")
    job = db.job(identity(db.config, row)) if row.get("downloadId") else None
    return row, job, queue_rows


def suggestions(db, api, ctx, p):
    from library47_services import artist_rows
    row, job, _ = exact(db, api, ctx, p)
    title = row["title"] or ""
    query = p.get("query") or ""
    if not isinstance(query, str) or len(query) > 120:
        raise Review("Künstlernamen mit bis zu 120 Zeichen angeben.")
    names = {artist_key(n) for n, _ in split_candidates(title)} - {""}
    token = artist_key(query)
    possible = []
    for a in artist_rows(api):
        name = str(a.get("artistName") or "")
        key = artist_key(name)
        if key and (token in key if token else key in names or a.get("id") == row["artistId"]):
            possible.append(
                dict(
                    id=positive(a["id"]),
                    name=name[:180],
                    exact=key in names or key == token,
                    protected=bool(set(a.get("tags", [])) & set(db.config["protected_tags"])),
                )
            )
    result = {}
    if not possible and not query and title and (
        row.get("status") == "completed" and row.get("trackedDownloadState") == "importFailed"
        and row.get("sizeleft") == 0 and not guard(db.config, row.get("outputPath"))
        and not (job or {}).get("defect")
        and not ((job or {}).get("plan") or {}).get("policy_block")
    ):
        import music_routes52 as routes
        from music_pipeline46 import active

        if (active(db) or {}).get("ai") and routes.consent(db)["names"]:
            # Metadata-only fallback. Only local, unprotected catalogue IDs are offered.
            hint = routes.single(db, ctx, {}, 0, title, "")
            result["recognition"] = routes.description(hint)
            for artist in routes.artists(api, db.config, [hint], monitored=False):
                possible.append(dict(id=artist["id"], name=str(artist["artistName"])[:180],
                                     exact=False, protected=False))
    possible.sort(key=lambda i: (i["protected"], not i["exact"], i["name"], i["id"]))
    return dict(count=len(possible), artists=possible[:50], **result)


def files(db, api, ctx, p):
    import music22
    from imports23_inventory import inspect

    row, job, records = exact(db, api, ctx, p)
    if (
        not job
        or job.get("row") != row
        or job.get("config") != digest(db.config)
        or job.get("status") not in ("waiting", "review")
        or job.get("defect")
        or (job.get("plan") or {}).get("policy_block")
        or (job.get("plan") or {}).get("triage") == "env"
        or row["trackedDownloadState"] != "importFailed"
        or not row["outputPath"]
        or sum(r.get("downloadId") == row["downloadId"] for r in records) != 1
    ):
        raise Review("Eintrag nicht mehr aktuell oder von der Verarbeitung ausgeschlossen.")
    if row["artistId"]:
        artist = api.get("artist/" + str(positive(row["artistId"])))
        if artist.get("id") != row["artistId"] or set(artist.get("tags", [])) & set(
            db.config["protected_tags"]
        ):
            raise Review("Geschützter Künstler.")
    if any(
        r.get("id") != row["id"]
        and r.get("outputPath")
        and (
            PurePosixPath(r["outputPath"]).is_relative_to(row["outputPath"])
            or PurePosixPath(row["outputPath"]).is_relative_to(r["outputPath"])
        )
        for r in records
    ):
        raise Review("Gemeinsamer Downloadpfad. Keine Übernahme möglich.")
    inspected = inspect(db, api, ctx, dict(job=job["id"]))
    if inspected.get("missing") or inspected.get("warnings"):
        raise Review("Ordner nicht eindeutig abgeschlossen. Dateidiagnose prüfen.")
    check_window(ctx)
    api.check_idle()
    cfg = db.config
    entries = inventory(music22.DOWNLOADS, music22.folder_of(row, cfg), cfg)
    selected = []
    for name, value in sorted(entries.items()):
        path = str(PurePosixPath(row["outputPath"]) / name)
        if guard(cfg, path) or Path(name).suffix[1:].lower() not in intake_formats(cfg):
            continue
        selected.append(
            dict(
                id=row["id"],
                proof=p["proof"],
                path=path,
                stamp=value,
                folder=row["outputPath"],
                inventory=digest(entries),
                job=job["id"],
            )
        )
    if not selected:
        raise Review("Keine zugelassene Musikdatei.")
    return selected


def source_sha256(ctx, root, rel, expected):
    """Pin only the chosen queue file. Never read every candidate during listing."""
    check_window(ctx)
    sha = hashlib.sha256()
    with opened(root, rel) as fd:
        if stamp(os.fstat(fd)) != expected or not 0 < expected[2] <= 2**30:
            raise Review("Quelldatei geändert, leer oder zu groß.")
        remaining = expected[2]
        while remaining:
            block = os.read(fd, min(remaining, 512 * 1024))
            if not block:
                raise Review("Quelldatei während der Prüfung verkürzt.")
            sha.update(block)
            remaining -= len(block)
        if os.read(fd, 1) or stamp(os.fstat(fd)) != expected:
            raise Review("Quelldatei während der Prüfung geändert.")
    # The descriptor may still refer to the old inode after a replacement.
    with opened(root, rel) as fd:
        if stamp(os.fstat(fd)) != expected:
            raise Review("Quelldatei während der Prüfung ersetzt.")
    check_window(ctx)
    return sha.hexdigest()


def handle(db, api, ctx, action, p):
    if action == "roots":
        return dict(roots=roots())
    if action == "read":
        item = tag_file(db, ctx, p.get("alias"), p.get("name"))
        if p.get("confirm") is not True:
            return dict(size=item["stamp"][2], proof=digest(item))
        if p.get("proof") != digest(item):
            raise Review("Prüfdatei geändert.")
        return queue(db, [item], "Tagprüfung", digest(db.config), "tagroot")
    if action == "rows":
        return list_rows(db, api, ctx, p)
    if action == "suggest":
        return suggestions(db, api, ctx, p)
    if action == "files":
        return dict(items=[dict(key=digest(file), path=file["path"]) for file in files(db, api, ctx, p)])
    if action == "stage":
        item = next((x for x in files(db, api, ctx, p) if digest(x) == p.get("key")), None)
        if p.get("confirm") is not True or not item:
            raise Review("Aktuelle Quelldatei auswählen.")
        from music22 import DOWNLOADS

        rel = relative(item["path"], db.config["inbox"])
        item["source_sha256"] = source_sha256(ctx, DOWNLOADS, rel, item["stamp"])
        return queue(db, [item], "Warteschlangenprüfung", digest(db.config), "reassign")
    raise Review("Unbekannte Kataloganfrage.")
