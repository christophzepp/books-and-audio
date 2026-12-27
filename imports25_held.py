"""Import verified Lidarr Cleaner held_items (GPLv3 held_items.signature_and_size).
Legacy SHA-1 fingerprints are compared only for format compatibility. Every
actual operation revalidates the full local metadata, active jobs and paths.
"""

import hashlib
import time
from datetime import datetime
from pathlib import PurePosixPath

import imports25_files as fs
from helpers23 import reason_group
from music_audio import Review, digest


def key(db):
    from imports25 import scope

    return "imports25.held:" + scope(db)


def fingerprint(rows):
    parts = [f"{name}|{signature[2]}" for name, isdir, signature in rows if not isdir]
    return hashlib.sha1("\n".join(sorted(parts)).encode("utf-8"), usedforsecurity=False).hexdigest()


def active(db):
    return db.get(key(db), {})


def release(db, path):
    current = active(db)
    if current.pop(path, None):
        db.put(key(db), current)


def summary(db):
    values = active(db)
    counts = {}
    for item in values.values():
        group = counts.setdefault(item["group"], dict(label=item["label"], count=0, bytes=0))
        group["count"] += 1
        group["bytes"] += item["bytes"]
    return dict(items=list(values.values()), groups=list(counts.values()), proof=digest(values))


def inspect(db, api, ctx, p, now):
    from imports25 import protect, settings

    cfg = settings(db)
    if not cfg["blackhole"]:
        raise Review("Zuerst einen eigenen Blackhole-Ordner einrichten.")
    _, blocked, _, _ = protect(db, ctx, cfg, api, now)
    source = p.get("items")
    if not isinstance(source, dict) or not 1 <= len(source) <= 100:
        raise Review("1 bis 100 Altordner pro Übernahme angeben.")
    previous = active(db)
    result = []
    unknown = 0
    base = PurePosixPath(cfg["blackhole"])
    for path, entry in source.items():
        try:
            if (
                not isinstance(entry, dict)
                or entry.get("folder", path) != path
                or PurePosixPath(path).parent != base
            ):
                raise Review("Außerhalb des Blackhole-Ordners")
            rel = fs.safe_path(db, path, blocked)
            rows = fs.manifest(fs.root(), rel, cfg=db.config, ctx=ctx)
            if not rows[0][1] or fingerprint(rows) != entry.get("signature"):
                raise Review("Ordnerinhalt geändert.")
            reason = str(entry.get("reason") or "Bisher zurückgestellt")[:180]
            first = round(datetime.fromisoformat(entry["first_held"]).timestamp())
            last = round(datetime.fromisoformat(entry["last_checked"]).timestamp())
            if not 0 < first <= last <= now + 86400:
                raise Review("Zeitangaben prüfen.")
            group, label = reason_group(reason)
            result.append(
                dict(
                    path=path,
                    reason=reason,
                    first=first,
                    last=last,
                    retries=max(0, int(entry.get("retries", 0))),
                    group=group,
                    label=label,
                    title=PurePosixPath(path).name,
                    **fs.measure(rows),
                )
            )
        except (ValueError, OSError, KeyError, OverflowError, TypeError):
            unknown += 1
    proof = digest([result, previous, key(db)])
    if p.get("confirm") is True:
        if p.get("proof") != proof or not result or db.get("imports25.run"):
            raise Review("Freie, unveränderte Ordner erneut prüfen.")
        previous.update({entry["path"]: entry for entry in result})
        if len(previous) > 200:
            raise Review("Zuerst bisherige Altordner prüfen.")
        db.put(key(db), previous)
    return dict(items=result, skipped=unknown, proof=proof)


def protect_paths(db):
    return list(active(db))


def handle(db, api, ctx, action, p):
    from imports25 import permitted, protect, settings

    if action == "inspect":
        return inspect(db, api, ctx, p, int(time.time()))
    if action == "status":
        return summary(db)
    view = summary(db)
    selected = p.get("paths")
    if (
        p.get("proof") != view["proof"]
        or p.get("confirm") is not True
        or not isinstance(selected, list)
        or not 1 <= len(selected) <= 50
        or len(set(selected)) != len(selected)
        or not set(selected) <= set(active(db))
        or db.get("imports25.run")
    ):
        raise Review("Gültige Auswahl aus aktuellem Altbestand bestätigen.")
    if action == "release":
        for path in selected:
            release(db, path)
        return summary(db)
    if action != "trash":
        raise Review("Unbekannte Aktion.")
    cfg = settings(db)
    if not cfg["trash"] or not permitted(db, cfg):
        raise Review("Papierkorb und Importfreigabe erforderlich.")
    records = active(db)
    for path in selected:
        _, blocked, _, _ = protect(db, ctx, cfg, api, int(time.time()), reserve_held=False)
        if not cfg["blackhole"] or PurePosixPath(path).parent != PurePosixPath(cfg["blackhole"]):
            raise Review("Blackhole-Zuordnung geändert.")
        file = records[path]
        if file["newest"] > time.time() - db.config["quiet"]:
            raise Review("Ruhezeit noch nicht erreicht.")
        fs.transfer(db, ctx, cfg, dict(file, action="held"), blocked)
        release(db, path)
    return summary(db)
