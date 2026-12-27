"""Download inventory and authorised list maintenance.
Port of Lidarr Cleaner apps.Nzbget._is_failed, Slskd.downloads, Soularr and
watch_hints (0b93053a GPLv3, see third_party/imports/lidarr-cleaner-LICENSE).
"""

import datetime
import re
from pathlib import PurePosixPath
from urllib.parse import quote

from imports25_files import exists, local, overlap, root
from music_audio import Review, digest, relative
from music_clients import Session, inspect
from music_lidarr import origin, positive, request

FAILED_STATES = ("errored", "cancelled", "timedout", "rejected", "aborted", "failed")
OK = ("SUCCESS", "NONE", "")


def _is_failed(h):
    if str(h.get("Status", "")).upper().startswith("FAILURE"):
        return True
    if h.get("DeleteStatus") == "MANUAL":
        return h.get("MarkStatus") == "BAD"
    if h.get("ParStatus", "") not in OK or h.get("ScriptStatus", "") not in OK:
        return True
    if h.get("UnpackStatus", "") not in OK and h.get("UnpackStatus") != "SPACE":
        return True
    return h.get("DeleteStatus") in ("HEALTH", "DUPE", "SCAN", "COPY")


def _parse_when(text):
    try:
        dt = datetime.datetime.fromisoformat(str(text).replace("Z", "+00:00")[:32])
        return (dt if dt.tzinfo else dt.replace(tzinfo=datetime.timezone.utc)).timestamp()
    except (ValueError, OverflowError, OSError):
        return 0


def slskd(users):
    out = {}
    if not isinstance(users, list):
        raise Review("Ungültige slskd-Antwort")
    for user in users:
        for folder in user.get("directories") or []:
            name = re.split(r"[\\/]", str(folder.get("directory") or "").rstrip("\\/"))[-1]
            if not name or name in (".", "..") or not name.isprintable():
                raise Review("Unklarer slskd-Ordner")
            group = out.setdefault(
                name, dict(files=0, busy=0, done=0, failed=0, ended=0, transfers=[], owners=0)
            )
            group["owners"] += 1
            for f in folder.get("files") or []:
                state = str(f.get("state", "")).lower().replace(" ", "")
                ended = _parse_when(f.get("endedAt"))
                group["files"] += 1
                group["transfers"].append((user.get("username"), f.get("id"), state, ended))
                if not state.startswith("completed") or not ended:
                    group["busy"] += 1
                    continue
                group["done"] += 1
                if any(s in state for s in FAILED_STATES):
                    group["failed"] += 1
                group["ended"] = max(group["ended"], ended)
    for group in out.values():
        group["ready"] = bool(
            group["files"] and group["owners"] == 1 and not group["busy"] and not group["failed"]
        )
    return out


def rpc(session, method, *params):
    result = session.fetch(
        "/jsonrpc", auth=(session.user, session.key), json=dict(method=method, params=list(params), id=1)
    )
    if result.get("error") or result.get("id") not in (1, "1"):
        raise Review("NZBGet-Antwort ohne Bestätigung")
    return result["result"]


def nzbget(db, cfg, name, profile, session, rule, ids, now):
    categories = {s.casefold() for s in [profile["category"], rule["post"]] if s}
    if not categories:
        return [], []
    rows = []
    active = []
    for group in rpc(session, "listgroups"):
        if not group.get("DestDir"):
            active.append(rule["folder"])
        else:
            active.append(translate(profile, rule, group["DestDir"]))
    for h in rpc(session, "history", False):
        if str(h.get("Category", "")).casefold() not in categories or not _is_failed(h):
            continue
        ident = positive(h.get("NZBID") or h.get("ID"))
        drone = next((p.get("Value") for p in h.get("Parameters") or [] if p.get("Name") == "drone"), "")
        born = int(h.get("HistoryTime") or 0)
        jobkey = digest([name, ident, h.get("Name"), drone])
        age = max(0, now - born)
        state = "hold"
        path = translate(profile, rule, h["DestDir"]) if h.get("DestDir") else None
        if born > 0 and not ids.intersection({str(drone).casefold(), str(ident)}):
            previous = db.get("imports25.nzb:" + jobkey, {})
            if cfg["retry_nzb"] and not previous:
                state = "retry_nzb"
            elif (
                cfg["delete_nzb"]
                and path
                and age >= cfg["nzb_age"]
                and (not previous or previous["state"] == "retried" and born > previous["time"])
                and not any(overlap(path, a) for a in active)
            ):
                state = "delete_nzb"
        rows.append(
            dict(
                action=state,
                client=name,
                title=str(h.get("Name", ""))[:160],
                id=ident,
                when=born,
                reason="NZBGet · " + str(h.get("Status", ""))[:100],
                path=path,
                jobkey=jobkey,
            )
        )
    return active, rows


def translate(profile, rule, path):
    return str(PurePosixPath(rule["folder"]) / relative(path, profile["prefix"]))


def is_lidarrs(profile, rule, raw):
    """Lidarr Cleaner apps.TorrentClient.is_lidarrs, incl. Transmission labels."""
    wanted = {x.casefold() for x in (profile.get("category"), rule.get("post")) if x}
    actual = str(raw.get("category") or "")
    labels = actual.split(",") if profile["kind"] == "transmission" else [actual]
    return bool(wanted & {s.strip().casefold() for s in labels})


def collect(db, ctx, cfg, queue, now):
    """Client outage is fail-closed. Never infer a removed path from an API error."""
    from imports24 import guard
    from music_batch import check_window

    profiles = db.get("clients", {})
    ids = {str(i["downloadId"]).casefold() for i in queue if i.get("downloadId")}
    rows = []
    hints = {}
    active = [str(r["outputPath"]) for r in queue if r.get("outputPath")]
    offline = []
    soul = cfg["soularr"]
    if soul:
        try:
            response = request(origin(soul) + "/api/failed-imports", None, {})
            if not isinstance(response, list):
                raise Review("Ungültige Soularr-Liste")
            for f in response:
                check_window(ctx)
                ident = positive(f["album_id"])
                item = dict(
                    action="hold",
                    title=str(f.get("title", ""))[:160],
                    client="Soularr",
                    id=ident,
                    reason="Soularr · Fehlimport",
                )
                sub = relative(f["folder_path"], cfg["soul_remote"])
                path = str(PurePosixPath(cfg["soul_local"]) / sub)
                item.update(path=path, stamp=digest(f))
                if (
                    cfg["soul_clear"]
                    and len(sub.parts) == 1
                    and not guard(db.config, path)
                    and sum(x.get("album_id") == ident for x in response) == 1
                    and all(r.get("albumId") != ident for r in queue)
                ):
                    from imports25_files import ensure

                    ensure(root(), local(db.config, cfg["soul_local"]))
                    if not exists(root(), local(db.config, path)):
                        item["action"] = "soul_clear"
                rows.append(item)
        except Exception:
            offline.append("Soularr")
    for name, rule in cfg["clients"].items():
        if not rule["enabled"]:
            continue
        check_window(ctx)
        try:
            profile = profiles[name]
            session = Session(profile, ctx)
            try:
                if profile["kind"] == "nzbget":
                    paths, report = nzbget(db, cfg, name, profile, session, rule, ids, now)
                    rows.extend(report)
                    active.extend(paths)
                elif profile["kind"] in ("slskd", "soularr"):
                    response = session.fetch(
                        "/api/v0/transfers/downloads", headers={"X-API-Key": session.key}
                    )
                    for folder, result in slskd(response).items():
                        path = str(PurePosixPath(rule["folder"]) / folder)
                        if path in hints:
                            raise Review("Mehr als ein zuständiger slskd-Client.")
                        hints[path] = result
                        if not result["ready"]:
                            active.append(path)
                        if result["failed"]:
                            rows.append(
                                dict(
                                    action="hold",
                                    client=name,
                                    title=folder,
                                    path=path,
                                    reason=f"slskd · {result['failed']} von {result['files']} Dateien fehlgeschlagen",
                                )
                            )
                        if cfg["tidy"] and not soul and profile["kind"] == "slskd" and result["ready"]:
                            from imports25_files import ensure

                            ensure(root(), local(db.config, rule["folder"]))
                            if not exists(root(), local(db.config, path)):
                                for user, tid, state, end in result["transfers"]:
                                    if (
                                        not user
                                        or not tid
                                        or any(str(x) in (".", "..") for x in (user, tid))
                                    ):
                                        continue
                                    rows.append(
                                        dict(
                                            action="tidy",
                                            client=name,
                                            title=folder,
                                            path=path,
                                            reason="slskd · Auftrag erledigt, Ordner bereits entfernt",
                                            username=user,
                                            id=str(tid),
                                            when=end,
                                        )
                                    )
                else:
                    for raw in inspect(profile, ctx):
                        ours = is_lidarrs(profile, rule, raw)
                        if ours and profile["kind"] != "sabnzbd":
                            rows.append(
                                dict(
                                    action="hold",
                                    client=name,
                                    title=str(raw.get("name", ""))[:160],
                                    reason=(
                                        "Zugeordnet nach Import"
                                        if rule["post"]
                                        and is_lidarrs(dict(profile, category=""), rule, raw)
                                        else "Zugeordneter Download"
                                    )
                                    + " · "
                                    + str(raw.get("state", ""))[:60],
                                    id=raw["id"],
                                    post=raw["category"],
                                )
                            )
                        if raw.get("path"):
                            try:
                                path = translate(profile, rule, raw["path"])
                            except ValueError:
                                active.append(rule["folder"])
                                continue
                            # Seeding and active jobs are always protected, even after category changes.
                            if not raw.get("complete") or profile["kind"] != "sabnzbd" or not ours:
                                active.append(path)
                        elif not raw.get("complete"):
                            active.append(rule["folder"])
            finally:
                session.http.close()
        except Exception:
            offline.append(name)
            active.append(rule["folder"])
    if offline:
        raise Review("Clientstatus unvollständig. Keine Bereinigung · " + ", ".join(offline))
    return active, rows, hints


def execute(db, ctx, cfg, item):
    from music_batch import check_window

    check_window(ctx)
    if item["action"] == "soul_clear":
        ident = positive(item["id"])
        response = request(origin(cfg["soularr"]) + "/api/failed-imports", None, {})
        matched = [f for f in response if f.get("album_id") == ident]
        if (
            len(matched) != 1
            or digest(matched[0]) != item["stamp"]
            or exists(root(), local(db.config, item["path"]))
        ):
            raise Review("Soularr-Eintrag hat sich geändert.")
        result = request(
            origin(cfg["soularr"]) + "/api/failed-imports/" + str(ident), None, {}, method="DELETE"
        )
        if not result or result.get("ok") is not True:
            raise Review("Soularr hat das Entfernen nicht bestätigt.")
        return
    profile = db.get("clients", {})[item["client"]]
    if item["action"] == "tidy":
        if cfg["soularr"] or exists(root(), local(db.config, item["path"])):
            raise Review("slskd wird noch benötigt.")
        route = (
            "/api/v0/transfers/downloads/"
            + quote(item["username"], safe="")
            + "/"
            + quote(item["id"], safe="")
        )
        request(
            origin(profile["url"]) + route,
            {"remove": "true"},
            {"X-API-Key": ctx["unseal"](profile["secret"])},
            method="DELETE",
        )
        return
    session = Session(profile, ctx)
    try:
        key = "imports25.nzb:" + item["jobkey"]
        version = int(str(rpc(session, "version")).split(".")[0])
        command = {"retry_nzb": "HistoryRedownload", "delete_nzb": "HistoryDelete"}[item["action"]]
        db.put(key, dict(state="sending", time=item["when"]))
        args = ["", [item["id"]]] if version >= 18 else [0, "", [item["id"]]]
        if rpc(session, "editqueue", command, *args) is not True:
            raise Review("NZBGet-Auftrag unbestätigt.")
        db.put(
            key, dict(state="retried" if item["action"] == "retry_nzb" else "deleted", time=item["when"])
        )
    finally:
        session.http.close()
