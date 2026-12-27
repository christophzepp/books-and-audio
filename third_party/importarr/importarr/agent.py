"""Selected functions from depau/importarr agent.py. Books & Audio permits read and dry-run only."""
def _slim_candidate(c: dict) -> dict:
    keep = {
        "id": c.get("id"),
        "path": c.get("path"),
        "name": c.get("name"),
        "size": c.get("size"),
        "albumReleaseId": c.get("albumReleaseId"),
        "downloadId": c.get("downloadId"),
        "quality": c.get("quality"),
        "releaseGroup": c.get("releaseGroup"),
        "indexerFlags": c.get("indexerFlags"),
        "rejections": c.get("rejections") or [],
        "additionalFile": c.get("additionalFile"),
        "replaceExistingFiles": c.get("replaceExistingFiles"),
        "disableReleaseSwitching": c.get("disableReleaseSwitching"),
        "audioTags": c.get("audioTags"),
    }
    art, alb = c.get("artist"), c.get("album")
    keep["artist"] = {"id": art.get("id"), "name": art.get("name")} if art else None
    keep["album"] = {"id": alb.get("id"), "title": alb.get("title")} if alb else None
    keep["tracks"] = [
        {"id": t.get("id"), "number": t.get("trackNumber"),
         "title": t.get("title")}
        for t in c.get("tracks") or []
    ]
    return keep


def _dry(msg: str, actions: list[dict]) -> dict:
    return {"dry_run": True, "message": msg, "actions": actions[-3:]}


async def _execute(app, event, name, args, state, actions, dry_run):
    if not dry_run:
        raise ValueError('Only a preview is allowed')
    lidarr = app.state.lidarr
    try:
        if name == "manualimport_get":
            items = await lidarr.manualimport(event.folder, event.artist_id or 0,
                                              event.downloadId)
            state["candidates"] = [_slim_candidate(c) for c in items]
            return state["candidates"]
        if name == "update_manual_import":
            actions.append({"tool": name, "args": args})
            return _dry("recorded, not executed", actions)
        if name == "artist_albums":
            return await lidarr.artist_albums(args["artistId"])
        if name == "get_album":
            return await lidarr.get_album(args["albumId"])
        return {"error": f"unknown tool {name}"}
    except (IndexError, KeyError, TypeError) as e:
        return {"error": str(e)}
