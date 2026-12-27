"""Add-artist options ported from Lidarr-Helper/lidarr-cleaner lidarr_api.py
(add_artist, ensure_tag). All writes are bound to an explicit preview.
"""

import re

from music22 import require_window
from music_audio import Review, relative
from music_lidarr import positive

MONITOR = ("none", "all", "future", "missing", "existing", "first", "latest")


def folders(api):
    rows = []
    for root in api.get("rootfolder"):
        path = root["path"]
        relative(path, "/")
        if root.get("accessible") is not False and path not in rows:
            rows.append(path)
    return rows


def select(api, p, cfg, artist):
    root = p.get("root") or cfg["library"]
    monitor = p.get("monitor", "none")
    search = p.get("search", False)
    label = p.get("tag", "").strip().lower()
    if (
        monitor not in MONITOR
        or type(search) is not bool
        or search
        and monitor == "none"
        or label
        and not re.fullmatch("[a-z0-9][a-z0-9_-]{0,62}", label)
    ):
        raise Review("Überwachung und Suche oder Tag für den neuen Künstler prüfen")
    if root not in folders(api):
        raise Review("Lidarr-Zielordner ist nicht verfügbar")
    artist.update(
        rootFolderPath=root,
        monitored=monitor != "none",
        monitorNewItems="all" if monitor in ("all", "future") else "none",
        addOptions={"monitor": monitor, "searchForMissingAlbums": search},
    )
    if label:
        rows = [t for t in api.get("tag") if t["label"].casefold() == label]
        if len(rows) > 1 or rows and rows[0]["id"] in cfg["protected_tags"]:
            raise Review("Doppelter oder geschützter Künstler-Tag")
        artist["tags"] = [positive(rows[0]["id"])] if rows else []
    return label


def apply(api, ctx, cfg, preview):
    artist = preview["body"]
    label = preview.get("tag")
    if preview["kind"] == "artist" and label and not artist.get("tags"):
        require_window(ctx)
        reply = api.call("tag", data={"label": label})
        if reply.get("label", "").casefold() != label or positive(reply["id"]) in cfg["protected_tags"]:
            raise Review("Tag in Lidarr prüfen. Keine Künstleraufnahme durchgeführt.")
        artist["tags"] = [reply["id"]]
    require_window(ctx)
    return api.call(preview["kind"], data=artist)


def verify(preview, saved):
    body = preview["body"]
    field = "foreignArtistId" if preview["kind"] == "artist" else "foreignAlbumId"
    if (
        saved.get(field) != preview["record"]["id"]
        or saved.get("monitored") is not body["monitored"]
        or not set(body.get("tags", [])) <= set(saved.get("tags", []))
    ):
        raise Review("Ergebnis in Lidarr prüfen. Auftrag nicht wiederholen.")
