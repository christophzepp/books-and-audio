"""Importarr tool rounds on verified, read-only Lidarr snapshots.

The caller supplies neither tool arguments nor paths. A returned candidate
can select only one of the currently offered operations. Re-evaluate the
server media window and fields/budget of the selected AI profile every turn.
"""

import time

from imports24 import guard, options
from imports24_upstream import read_tool
from music_audio import Review, norm
from music_batch import check_window

LABELS = {
    "get_artist": "Künstlerdetails lesen",
    "history": "Download- und Importverlauf lesen",
    "tags": "Dateitags und Laufzeiten prüfen",
    "find_library_artists": "Künstlernamen im Katalog überprüfen",
    "finish": "Abschließen",
    "remove_release": "Unbrauchbare Fehlveröffentlichung zur Sperre und Listenentfernung vorschlagen. Nur nach Einzelbestätigung.",
}


async def investigate(db, ctx, job, library, event, payload, result):
    prefs = options(db)
    from imports25 import settings as care_settings
    from imports25_ai import identity,source_name
    care=care_settings(db)
    if care['names_ai'] and job.get('input_files'):
        payload=dict(payload,name=[source_name(job['row']['outputPath'],name) for name in job['input_files'][:20]])
    if not prefs["tools"]:
        return ctx["ai"]("music.importarr", payload)
    row = job["row"]
    allowed = {"get_artist", "history", "finish"}
    from imports25_release import allowed as can_block, marker
    if job is not None and can_block(db,job):
        allowed.add("remove_release")
    if payload.get("artist"):
        allowed.add("find_library_artists")
    if prefs["tags"] and job.get("input_snapshot") and 0 < len(job.get("input_files", [])) <= 20:
        allowed.add("tags")
    deadline = time.monotonic() + 120
    result["rounds"] = []
    material = dict(payload)
    for turn in range(prefs["tools"] + 1):
        check_window(ctx)
        if time.monotonic() >= deadline:
            raise Review("Zeitlimit für die gemeinsame KI-Auswertung erreicht.")
        remaining = allowed if turn < prefs["tools"] else {"finish"}
        candidates = [
            dict(id="tool." + k, title=label, type="Werkzeug")
            for k, label in LABELS.items()
            if k in remaining
        ]
        request = dict(material, candidates=payload["candidates"] + candidates)
        reply = ctx["ai"]("music.importarr", request)
        name = reply.get("candidate_id")
        if not reply.get("ok") or not isinstance(name, str) or not name.startswith("tool."):
            return reply
        name = name[5:]
        if name not in remaining:
            raise Review("Das angeforderte Werkzeug ist unzulässig oder bereits ausgeführt.")
        allowed.discard(name)
        check_window(ctx)
        if time.monotonic() >= deadline:
            raise Review("Zeitlimit für die gemeinsame KI-Auswertung erreicht.")
        if name == "remove_release":
            result["_remove"]=marker(job,reply.get("reason"))
            result["rounds"].append(dict(tool=name,label=LABELS[name],reason=result["_remove"]["args"]["reason"]))
            return dict(reply,candidate_id=None)
        if name == "tags":
            from music_evidence22 import evidence

            if guard(db.config, row["outputPath"]) or (job.get("plan") or {}).get("policy_block"):
                raise Review("Datei ist geschützt.")
            material["tracks"] = evidence(db, library.api, ctx, job, None,include_ids=True)["tracks"]
            for record in material["tracks"]:
                exported=identity(record)
                for key in list(record):
                    if key.startswith("musicbrainz_"):
                        record.pop(key)
                if exported:
                    record["edition"]=exported
        else:
            data = await read_tool(
                library, event, name, dict(artistId=event.artist_id, name=material.get("artist"))
            )
            if isinstance(data, dict) and "error" in data:
                raise Review("Die Metadaten konnten nicht gelesen werden.")
            if name == "find_library_artists":
                if (
                    len(data) != 1
                    or data[0].get("id") != event.artist_id
                    or set(data[0].get("tags") or []) & set(db.config["protected_tags"])
                ):
                    raise Review("Kein eindeutiger, freigegebener Künstler im Katalog.")
                material.update(status="Eindeutiger Name des Bibliothekskünstlers bestätigt")
            elif name == "get_artist":
                if (
                    data.get("id") != event.artist_id
                    or not data.get("artistName")
                    or set(data.get("tags") or []) & set(db.config["protected_tags"])
                ):
                    raise Review("Künstler geändert oder geschützt.")
                if material["artist"] and norm(data["artistName"]) != norm(material["artist"]):
                    raise Review("Der Künstlername weicht von der vorherigen Zuordnung ab.")
                material.update(
                    artist=data["artistName"][:180],
                    genre=[str(g)[:60] for g in (data.get("genres") or [])[:8]],
                )
            elif name == "history":
                events = [
                    dict(
                        status=str(e.get("eventType", ""))[:60],
                        year=str(e.get("date", ""))[:4],
                        quality=str(((e.get("quality") or {}).get("quality") or {}).get("name", ""))[:40],
                    )
                    for e in data
                    if e.get("artistId") == event.artist_id
                    and e.get("albumId") == row.get("albumId")
                    and e.get("downloadId") == event.downloadId
                ]
                material["evidence"] = events[:12]
                material["count"] = len(events)
        result["rounds"].append(
            dict(tool=name, label=LABELS[name], reason=str(reply.get("reason") or "")[:320])
        )
        if name == "finish":
            result["finished"] = True
            return dict(reply, candidate_id=None)
    raise Review("Werkzeuglimit erreicht.")
