"""Lidarr Cleaner apps.seed_goal, seeding_step, TorrentClient.is_lidarrs (GPLv3,
0b93053a, third_party/imports/lidarr-cleaner-LICENSE). Integrated into the
existing scheduler. Never infer seeding time from mere wall-clock time.
"""

import os
from pathlib import PurePosixPath

import imports25_files as fs
from music_audio import Review, digest, inventory, opened, relative
from music_lidarr import Lidarr
from third_party.care.cleanuparr.seeding import number

ACTIVE = ("uploading", "stalledUP", "forcedUP")
PAUSED = ("stoppedUP", "pausedUP")
RATIO = "Zielverhältnis und Mindestzeit erreicht"
TIME = "Maximale Seeddauer erreicht"


def validate(cfg, opts):
    if opts["cleaner_seed"] and not opts["completed"]:
        raise Review("Seedprüfung für die Lidarr-Regel aktivieren.")
    if opts["seed_remove"] and (
        not opts["cleaner_seed"]
        or not opts["purge_completed"]
        or opts["auto_detach"]
        or cfg["kind"] not in ("qbittorrent", "transmission", "deluge")
    ):
        raise Review(
            "Seedprüfung und Entfernung nach Abschluss aktivieren, automatische Trennung deaktivieren. Unterstützt sind qBittorrent, Transmission und Deluge."
        )
    if not 1 <= opts["seed_wait"] <= 43200:
        raise Review("Erneute Prüfung nach 1 bis 43200 Minuten einstellen.")


def profile_rule(cfg):
    """Reuse the client's configured goals when no specific rule is configured."""

    def bound(key):
        value = cfg.get(key)
        return value if number(value) and value > 0 else -1

    return dict(
        name="Clientprofil", maxRatio=bound("seed_ratio"), maxSeedTime=bound("seed_hours"), minSeedTime=0
    )


def goal(item, rule):
    ratio, seconds = item.get("ratio"), item.get("seconds")
    if rule["maxRatio"] > 0 and number(ratio) and ratio >= rule["maxRatio"]:
        return RATIO
    if rule["maxSeedTime"] > 0 and number(seconds) and seconds >= 3600 * rule["maxSeedTime"]:
        return TIME
    return (
        "Kein positives Seedziel"
        if max(rule["maxRatio"], rule["maxSeedTime"]) <= 0
        else "Seedziel noch nicht erreicht"
    )


def admitted(db, ctx, item, cfg, mapping, queue):
    """Read Lidarr once per candidate group, never on a disabled or ambiguous path."""
    import care25_client

    if not db.config.get("enabled") or item["category"] != cfg["category"]:
        return False
    if not ctx["media_allowed"]():
        raise Review("Medienfenster geschlossen.")
    if "active" not in queue:
        queue["active"] = Lidarr(db.config, ctx).queue()
    rel = care25_client.mapped(item["path"], cfg, mapping)
    source = str(PurePosixPath(db.config["inbox"]) / rel)
    fs.safe_path(db, source)
    for row in queue["active"]:
        ident = row.get("downloadId")
        path = row.get("outputPath")
        if not ident or str(ident).casefold() == item["id"].casefold():
            return False
        if path and fs.overlap(str(path).casefold(), source.casefold()):
            return False
    return True


def fully_imported(job, expected):
    """Verified partial albums are playable, but not permission to remove extra files."""
    from imports25_audio import DEMUX

    extensions = fs.AUDIO + tuple(DEMUX)
    if any(not name.lower().endswith(extensions + fs.JUNK) for name in expected):
        return False
    tracks = {name for name in expected if name.lower().endswith(extensions)}
    actions = (job.get("plan") or {}).get("actions", ())
    receipts = job.get("receipt") or {}
    return bool(
        tracks
        and len(actions) == len(tracks) == len(receipts)
        and {act.get("file") for act in actions} == tracks
        and {str(act.get("track")) for act in actions} == set(receipts)
    )


def qualify(db, ctx, name, item, cfg, opts, mapping, rule, current):
    """A target in itself is not authority to delete. Require a still-reproducible
    receipt and target for this download, with no changed or unexplained files.
    """
    import care25_client
    import music22
    from imports25_held import protect_paths

    if not (
        opts["seed_remove"]
        and item.get("private") is False
        and item.get("finished") is True
        and item.get("state") in PAUSED
        and item.get("category") == cfg["category"]
        and current in (TIME, RATIO)
        and (rule["maxSeedTime"] > 0 if current == TIME else rule["maxRatio"] > 0)
        and db.config.get("gate_confirmed")
        and db.config.get("sole_owner")
        and name == db.config.get("client") == db.config.get("source")
        and db.config.get("source_profile") == cfg
    ):
        return None
    ids = db.db.execute(
        """SELECT id FROM jobs WHERE lower(json_extract(data,'$.row.downloadId'))=?
        AND status='verified' LIMIT 2""",
        (item["id"].casefold(),),
    ).fetchall()
    if len(ids) != 1:
        return None
    job = db.job(ids[0][0])
    path = job["row"].get("outputPath")
    folder = care25_client.mapped(item["path"], cfg, mapping)
    if not (
        path
        and fs.safe_path(db, path, protect_paths(db)) == folder
        and job["row"].get("protocol") == "torrent"
        and name == job["row"].get("downloadClient")
        and job.get("config") == digest(db.config)
        and not job.get("undo_for")
        and job.get("receipt")
        and job.get("input_snapshot")
    ):
        return None
    expected = inventory(music22.DOWNLOADS, folder, db.config)
    if (
        digest(expected) != job["input_snapshot"]
        or not fully_imported(job, expected)
        or not ctx["media_allowed"]()
    ):
        return None
    files = fs.manifest(fs.root(), folder, cfg=db.config, ctx=ctx)
    if not files or not Lidarr(db.config, ctx).verify(job):
        return None
    targets = []
    for rec in job["receipt"].values():
        with opened(music22.LIBRARY, relative(rec["path"], db.config["library"])) as fd:
            st = os.fstat(fd)
            if not st.st_size or (st.st_dev, st.st_ino) in {(s[0], s[1]) for _, d, s in files if not d}:
                raise Review("Ziel fehlt oder Nutzdaten überlappen sich.")
            targets.append(fs.stamp(st))
    return digest([job["id"], job["receipt"], files, targets])


def ready(stamps, token, minutes, now):
    """Each promotion requires a second, independent scheduled observation."""
    if token not in stamps or not 0 <= now - stamps[token] <= max(86400 * 60, minutes * 120):
        stamps[token] = now
        return False
    return now - stamps[token] >= minutes * 60


def released(db, ctx, cfg, row, folder):
    """Lidarr Cleaner apps.step7 semantics: keep even a stopped torrent in place
    until the client no longer references it. A changed category is no release.
    """
    import care25_client
    import music_clients

    name = row["downloadClient"]
    profiles = db.get("clients", {})
    if not (
        row.get("downloadId")
        and name in profiles
        and profiles[name]["kind"] in music_clients.TORRENT
        and name == db.config.get("source") == db.config.get("client")
        and profiles[name] == db.config.get("source_profile")
        and cfg["clients"].get(name, {}).get("enabled")
        and ctx["media_allowed"]()
    ):
        return False
    for ident, profile in profiles.items():
        if profile["kind"] not in music_clients.PEER_CLIENTS:
            continue
        if not ctx["media_allowed"]() or not cfg["clients"].get(ident, {}).get("enabled"):
            return False
        rows = music_clients.inspect(profile, ctx)
        if len(rows) >= 500 and profile["kind"] == "qbittorrent":
            return False
        opts = care25_client.profile(db, ident)[2]
        for item in rows:
            if (
                not item.get("id")
                or not item.get("path")
                or item["id"].casefold() == row["downloadId"].casefold()
            ):
                return False
            if care25_client.intersects(folder, {care25_client.mapped(item["path"], profile, opts)}):
                return False
    return True
