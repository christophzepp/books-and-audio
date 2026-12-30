"""Lidarr mapping for import_download, using the existing music admission and copy workflow.

Python adaptation of locateMapped and applyMusicMapping in bardesss/arr-mcp,
src/services/arrManualImport.ts, Copyright (c) 2026 bardesss, MIT.
See third_party/arr-mcp/LICENSE. A mapping requests a fresh verdict only.
"""

from pathlib import PurePosixPath

import arr23
import decision25
import music22
from music_audio import IMPORT_AUDIO as AUDIO, Review, digest, relative
from music_lidarr import Lidarr
from music_recovery import album_open


def locate(raw, mapping, row, entries):
    if not isinstance(mapping, list) or not 1 <= len(mapping) <= 250:
        raise Review("Für jede Zuordnung sind Dateipfad und Album-ID erforderlich.")
    selected = {}
    for pair in mapping:
        if (
            not isinstance(pair, dict)
            or set(pair) != {"path", "album_id"}
            or str(row["albumId"]) != pair["album_id"]
        ):
            raise Review("Die Album-ID muss mit Warteschlange und Downloadhistorie übereinstimmen.")
        name = pair["path"]
        if not isinstance(name, str) or not name:
            raise Review("Dateipfad fehlt.")
        relative(name if name.startswith("/") else "/" + name, "/")
        hits = [r for r in raw if name in (r["path"], r.get("relativePath"), r.get("name"))]
        if not hits and not name.startswith("/"):
            hits = [r for r in raw if r["path"].endswith("/" + name)]
        if len(hits) != 1 or hits[0]["path"] in selected:
            raise Review("Dateipfad fehlt, ist doppelt angegeben oder mehrdeutig.")
        item = hits[0]
        path = item["path"]
        local = str(relative(path, row["outputPath"]))
        if (
            local not in entries
            or PurePosixPath(local).suffix.lower() not in AUDIO
            or entries[local][2] != item.get("size")
            or item.get("additionalFile")
            or item.get("downloadId") != row["downloadId"]
            or not item.get("quality")
            or (item.get("artist") or {}).get("id") not in (None, 0, row["artistId"])
            or (item.get("album") or {}).get("id") not in (None, 0, row["albumId"])
        ):
            raise Review("Quelldatei oder Album widerspricht der Zuordnung.")
        selected[path] = item
    return selected


class MappedLidarr(Lidarr):
    def __init__(self, cfg, ctx, mapping, expected=None, revision=None):
        super().__init__(cfg, ctx)
        self.mapping = mapping
        self.expected = expected
        self.revision = revision

    def plan(self, row, entries, album_info=None):
        self.entries = entries
        plan = super().plan(row, entries, album_info)
        if plan["issues"] or not plan["actions"] or plan.get("rejections24"):
            raise Review("Lidarr oder die Musikprüfung hat die Zuordnung nicht eindeutig bestätigt.")
        if self.expected and plan["revision"] != self.expected:
            raise Review("Album, Titel, Dateien oder Regeln seit der Freigabe geändert.")
        if self.revision is not None:
            current = self.ctx["ops"].get(arr23.CONFIG, arr23.DEFAULT)
            if not current["enabled"] or current["revision"] != self.revision:
                raise Review("Arr-Freigabe während der Prüfung geändert.")
        return plan

    def preview(self, row):
        music22.require_window(self.ctx)
        raw = super().preview(row)
        if (
            not isinstance(raw, list)
            or any(not isinstance(i, dict) or not isinstance(i.get("path"), str) for i in raw)
            or len({i["path"] for i in raw}) != len(raw)
        ):
            raise Review("Keine eindeutige Dateiliste von Lidarr.")
        selected = locate(raw, self.mapping, row, self.entries)
        # Re-evaluate the selected candidates. Omit release and tracks so the
        # service has to identify them. compare() verifies the monitored edition.
        bodies = [
            dict(
                path=path,
                artistId=row["artistId"],
                albumId=row["albumId"],
                quality=item["quality"],
                downloadId=row["downloadId"],
                replaceExistingFiles=False,
                disableReleaseSwitching=False,
                **{k: item[k] for k in ("releaseGroup", "indexerFlags") if item.get(k) is not None},
            )
            for path, item in selected.items()
        ]
        judged = self.call("manualimport", data=bodies)
        if not isinstance(judged, list) or len(judged) != len(selected):
            raise Review("Lidarr hat nicht alle Dateien bewertet.")
        by_path = {}
        for back in judged:
            path = back.get("path") if isinstance(back, dict) else None
            if (
                not isinstance(path, str)
                or path not in selected
                or path in by_path
                or back.get("rejections") != []
                or not back.get("tracks")
                or back.get("additionalFile")
                or back.get("size", selected[path]["size"]) != selected[path]["size"]
                or back.get("downloadId", row["downloadId"]) != row["downloadId"]
                or (back.get("album") or {}).get("id") != row["albumId"]
                or (back.get("artist") or {}).get("id") != row["artistId"]
                or not back.get("albumReleaseId")
            ):
                raise Review("Lidarr bestätigt die Datei oder das gewählte Album nicht.")
            by_path[path] = dict(
                selected[path],
                **{
                    k: back[k]
                    for k in (
                        "artist",
                        "album",
                        "albumReleaseId",
                        "tracks",
                        "quality",
                        "releaseGroup",
                        "rejections",
                    )
                    if back.get(k) is not None
                },
            )
        return [by_path.get(item["path"], item) for item in raw]


def _gate(db, ctx, cfg, service, job):
    music22.require_window(ctx)
    profile = dict(arr23._instances(cfg["services"])).get(service, {})
    rules = db.config
    if (
        not cfg["enabled"]
        or not profile.get("permissions", {}).get("safe_write")
        or profile.get("url") != rules.get("url")
        or not rules.get("secret")
        or ctx["unseal"](rules["secret"]) != profile.get("api_key")
        or not rules["enabled"]
        or db.get("tested") != digest(rules)
        or job.get("config") != digest(rules)
        or job["id"] != music22.identity(rules, job["row"])
        or db.pending()
        or any(job.get(k) for k in ("work", "body", "sent_at", "command", "defect", "prep_error"))
        or not job.get("input_snapshot")
        or job.get("plan", {}).get("triage") == "env"
        or job.get("plan", {}).get("policy_block")
    ):
        raise Review("Geprüfter Eingang, gültige Schreibfreigabe und Testimport erforderlich.")
    import music_blocks32
    music_blocks32.check(db, job["row"], ctx=ctx)
    album_open(db, job["row"]["albumId"])


def prepare(db, ctx, cfg, service, job, mapping, expected=None):
    """Build the same checked plan before display and again before committing approval."""
    if job["status"] not in ("ready", "review") or not job.get("plan", {}).get("revision"):
        raise Review("Den abgeschlossenen Eingang zuerst unter Musik prüfen.")
    _gate(db, ctx, cfg, service, job)
    row = job["row"]
    api = MappedLidarr(db.config, ctx, mapping)
    music22.refresh(api, db.config, row)
    entries = music22.inventory(music22.DOWNLOADS, music22.folder_of(row, db.config), db.config)
    if digest(entries) != job["input_snapshot"]:
        raise Review("Dateien geändert. Zuerst eine neue Musikprüfung ausführen.")
    plan = api.plan(row, entries)
    candidate = dict(job, status="ready", plan=plan)
    local = decision25.lidarr(db, ctx, None, candidate)
    token = dict(service=service, revision=cfg["revision"], mapping=mapping, proof=local["key"])
    local.update(mapped=True, key=digest([token, job]), album=row["albumId"], release=plan["release"])
    if expected is not None:
        if expected != local:
            raise Review("Die bestätigte Albumzuordnung ist nicht mehr aktuell.")
        candidate["arr25_mapping"] = token
        decision25.lidarr(db, ctx, None, candidate, token["proof"], True)
    return local


def transfer(db, ctx, job):
    """The ordinary worker calls this only in the existing approval slot."""
    token = job.pop("arr25_mapping")
    cfg = ctx["ops"].get(arr23.CONFIG, arr23.DEFAULT)
    if (
        job["status"] != "approved"
        or cfg["revision"] != token["revision"]
        or not cfg["enabled"]
        or token["proof"] != digest([job["id"], job["row"], job["config"], job["plan"]])
    ):
        raise Review("Freigabe der Zuordnung nicht mehr gültig.")
    cfg = arr23._resolve(ctx, cfg)
    arr23._media(ctx, cfg)
    _gate(db, ctx, cfg, token["service"], job)
    api = MappedLidarr(db.config, ctx, token["mapping"], job["plan"]["revision"], token["revision"])
    music22.refresh(api, db.config, job["row"])
    music22.process(db, api, ctx, job)
