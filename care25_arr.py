"""Port of Cleanuparr ForceImportService.SafeReasons, ManualImportFile.FromMovieCandidate,
SonarrClient.MapCandidate, RadarrClient.GetQualityProfilesAsync, and Seeker format scoring.
GPLv3. Keep the queue identifier and full paths in memory only.
"""

from pathlib import PurePosixPath
from music_audio import Review, digest
from music_care import safe
from care24_seeker import valid_id

SAFE = (
    "matched to series by id",
    "matched to movie by id",
    "unable to determine if file is a sample",
)
MOVING = {
    "refreshmonitoreddownloads",
    "processmonitoreddownloads",
    "downloadedepisodesscan",
    "downloadedmoviesscan",
    "manualimport",
    "rescanseries",
    "rescanmovie",
    "renamefiles",
    "renameseries",
    "renamemovie",
}


def candidate(api, row):
    if api.service not in ("radarr", "sonarr", "whisparr2", "whisparr3") or api.cfg[
        "api"
    ] not in ("auto", "v3"):
        return
    key = row["downloadId"]
    parent = PurePosixPath(row.get("outputPath") or "")
    if not parent.is_absolute() or ".." in parent.parts or parent == PurePosixPath("/"):
        return
    data = api.call("manualimport", dict(downloadId=key, filterExistingFiles="true"))
    if not isinstance(data, list) or not 1 <= len(data) <= 50:
        return
    files = []
    seen = set()
    reasons = []
    for f in data:
        path = PurePosixPath(f.get("path") or "")
        if (
            (f.get("downloadId") or "").casefold() != key.casefold()
            or ".." in path.parts
            or path in seen
            or (parent != path and parent not in path.parents)
            or not f.get("quality")
        ):
            return
        seen.add(path)
        reason = [
            (x.get("reason") or "").strip().casefold()
            for x in f.get("rejections") or []
        ]
        if reason == ["sample"]:
            continue
        if any(not any(s in r for s in SAFE) for r in reason):
            return
        reasons += reason
        target = {
            k: f[k]
            for k in (
                "path",
                "folderName",
                "downloadId",
                "releaseGroup",
                "indexerFlags",
                "quality",
                "languages",
            )
            if k in f
        }
        if api.kind == "movie":
            mid = f.get("movieId") or (f.get("movie") or {}).get("id")
            if not valid_id(mid) or mid != row.get("movieId"):
                return
            target["movieId"] = mid
        else:
            sid = f.get("seriesId") or (f.get("series") or {}).get("id")
            eids = f.get("episodeIds") or [x.get("id") for x in f.get("episodes", [])]
            if (
                not valid_id(sid)
                or sid != row.get("seriesId")
                or not eids
                or not all(map(valid_id, eids))
            ):
                return
            if row.get("episodeId") and eids != [row["episodeId"]]:
                return
            target.update(seriesId=sid, episodeIds=eids)
            if f.get("releaseType"):
                target["releaseType"] = f["releaseType"]
        files.append(target)
    if files and reasons:
        return files


def force(api, action):
    import care23_arr

    rows = [
        r
        for r in care23_arr._queue(api.queue)
        if r.get("id") == action["id"]
        and digest(str(r.get("downloadId")).casefold()) == action["claim"]
    ]
    files = candidate(api, rows[0]) if len(rows) == 1 else None
    if not files or digest(files) != action["proof"]:
        raise Review("Manueller Import hat sich geändert")
    commands = api.call("command")
    if not isinstance(commands, list) or any(
        str(c.get("name", "")).casefold() in MOVING
        and c.get("status") not in ("completed", "failed", "aborted")
        for c in commands
    ):
        raise Review("Dateiänderung in Arr aktiv")
    if not valid_id(
        api.call(
            "command", data=dict(name="ManualImport", importMode="auto", files=files)
        ).get("id")
    ):
        raise Review("Übernahme unbestätigt")


def format_rows(api, state):
    out = []
    if api.kind not in ("movie", "episode"):
        return []
    profiles = {i["id"]: i for i in api.call("qualityprofile") if valid_id(i.get("id"))}
    parent = "movie" if api.kind == "movie" else "series"
    cursor = state.get("score_cursor", 0)
    library = sorted(api.call(parent), key=lambda r: r["id"])
    if len(library) > 5000:
        raise Review("Formatprüfung in kleinere Profile aufteilen")
    window = [r for r in library if r["id"] > cursor]
    batch = window[: 300 if parent == "movie" else 5]
    scores = []
    for src in batch:
        profile = profiles.get(src.get("qualityProfileId"), {})
        target = profile.get("cutoffFormatScore")
        if type(target) is not int or profile.get("upgradeAllowed") is not True:
            continue
        if parent == "movie":
            rows = [src]
        else:
            rows = api.call(
                "episode", dict(seriesId=src["id"], includeEpisodeFile="true")
            )
        for item in rows:
            if not valid_id(item.get("id")):
                continue
            f = item.get(api.kind + "File") or {}
            score = f.get("customFormatScore")
            if type(score) is not int:
                continue
            title = safe(
                (src["title"] + " · " if parent == "series" else "")
                + item.get("title", "")
            )
            scores.append(
                dict(
                    id=item["id"],
                    title=title,
                    score=score,
                    goal=target,
                    profile=safe(profile.get("name", "")),
                )
            )
            if score < target:
                out.append(
                    dict(item, **({"series": src} if parent == "series" else {}))
                )
    state["scores"] = scores[:500]
    state["score_next"] = batch[-1]["id"] if len(window) > len(batch) else 0
    return out


def reconcile(db, api, state, now):
    import care24

    pending = state.get("outstanding", {})
    if not pending or api.cfg["dry"]:
        return
    pending = {k: v for k, v in pending.items() if now - v["at"] < 7 * 86400}
    for typ, code in [("force", 3), ("search", 1)]:
        keys = [k for k, v in pending.items() if v["kind"] == typ]
        if not keys:
            continue
        from datetime import datetime, timezone

        since = datetime.fromtimestamp(
            min(pending[k]["at"] for k in keys), timezone.utc
        ).strftime("%Y-%m-%dT%H:%M:%SZ")
        rows = api.call("history/since", dict(date=since, eventType=code))
        if not isinstance(rows, list):
            continue
        for row in rows:
            k = (
                digest(str(row.get("downloadId")).casefold())
                if typ == "force"
                else "t/" + str(row.get(api.kind + "Id"))
            )
            if k not in keys or k not in pending:
                continue
            try:
                seen = datetime.fromisoformat(
                    row["date"].replace("Z", "+00:00")
                ).timestamp()
            except (TypeError, KeyError, ValueError):
                continue
            if seen < pending[k]["at"] or str(row.get("eventType")).casefold() not in (
                str(code),
                "downloadfolderimported" if typ == "force" else "grabbed",
            ):
                continue
            detail = pending.pop(k)
            care24.log(
                db,
                api.ctx,
                api.cfg,
                now,
                "accepted" if typ == "force" else "grabbed",
                "Import bestätigt" if typ == "force" else "Suchziel geladen",
                detail["title"],
                state.get("cycle", 0),
            )
    state["outstanding"] = pending
