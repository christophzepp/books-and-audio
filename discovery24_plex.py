"""Opt-in maintenance of new, non-smart audio playlists owned by this app.
Adapted from Powarr backend/app/integrations/plex.py (see DISCOVERY24.md).
A playlistItemID refers to list membership. A media ratingKey is never deleted.
"""

import time
from urllib.parse import urlsplit

from music22 import require_window
from music_audio import Review, digest
from music_discovery import plex_preview
from music_lidarr import origin, request

PENDING = "updating"
LIMIT = 500


def inspect(db, ctx, item):
    cfg = db.get("discovery", {})["plex"]
    name = item["config"]["name"]
    linked = item.get("linked")
    if not item["rows"]:
        raise Review("Keine eindeutigen neuen Titel")
    require_window(ctx)
    params = plex_preview(cfg, ctx, item["rows"], name, True, linked)
    headers = {"Accept": "application/json", "X-Plex-Token": ctx["unseal"](cfg["secret"])}
    base = origin(cfg["url"]) + "/playlists"
    current = {}
    if linked:
        base += "/" + linked["key"]
        current = membership(ctx, base, headers)
        if current != linked["tracks"]:
            raise Review("Die Liste wurde außerhalb von Books & Audio verändert")
    return params, headers, base, current


def membership(ctx, base, headers):
    require_window(ctx)
    data = request(base + "/items", {"X-Plex-Container-Size": LIMIT}, headers)["MediaContainer"]
    songs = data.get("Metadata", [])
    if len(songs) > LIMIT or data.get("totalSize", len(songs)) != len(songs):
        raise Review("Plex-Liste unvollständig oder zu lang")
    seen = set()
    items = {}
    for row in songs:
        ref, member = str(row["ratingKey"]), str(row["playlistItemID"])
        if (
            row["type"] != "track"
            or not ref.isdigit()
            or not member.isdigit()
            or member in seen
            or ref in items
        ):
            raise Review("Plex-Mitgliedschaft uneindeutig")
        seen.add(member)
        items[ref] = member
    return items


def dispatch(db, ctx, key, item, forget=False):
    mode = item.get("publication")
    if not forget and mode not in ("append", "refresh"):
        raise Review("Automatik für diese Liste fehlt")
    params, headers, base, current = inspect(db, ctx, item)
    wanted = [r["ref"] for r in item["rows"]]
    missing = [r for r in wanted if r not in current]
    old = [k for k in current if mode == "refresh" and k not in wanted]
    receipt = "managed24:" + key
    if db.get(receipt) == PENDING:
        raise Review("Unbestätigte Änderung zuerst in Plex prüfen")
    require_window(ctx)
    if forget:
        if not item.get("linked"):
            raise Review("Keine eigene Plex-Liste")
        db.put(receipt, PENDING)
        if request(base, {}, headers, method="DELETE", status_only=True) not in (200, 204):
            raise Review("Entfernung in Plex prüfen")
        item.pop("linked")
        item["publication"] = "off"
        item["note"] = "Eigene Wiedergabeliste aus Plex entfernt"
    else:
        if len(current) + len(missing) > LIMIT:
            raise Review("Listenlimit von 500 Titeln erreicht")
        db.put(receipt, PENDING)
        if not item.get("linked"):
            rows = request(base, params, headers, method="POST")["MediaContainer"]["Metadata"]
            if (
                len(rows) != 1
                or rows[0]["title"] != params["title"]
                or not str(rows[0]["ratingKey"]).isdigit()
                or rows[0].get("smart")
                or rows[0]["playlistType"] != "audio"
            ):
                raise Review("Anlage in Plex prüfen")
            ident = str(rows[0]["ratingKey"])
            item["linked"] = {"server": urlsplit(params["uri"]).netloc, "key": ident}
            base += "/" + ident
        else:
            if missing:
                uri = params["uri"].rsplit("/", 1)[0] + "/" + ",".join(missing)
                require_window(ctx)
                if request(base + "/items", {"uri": uri}, headers, method="PUT", status_only=True) not in (
                    200,
                    204,
                ):
                    raise Review("Plex hat die Ergänzung nicht bestätigt")
            if old:
                intermediate = membership(ctx, base, headers)
                if set(intermediate) != set(current) | set(missing) or any(
                    intermediate[k] != v for k, v in current.items()
                ):
                    raise Review("Plex-Liste während der Ergänzung verändert")
            for ref in old:
                require_window(ctx)
                endpoint = base + "/items/" + current[ref]
                if request(endpoint, {}, headers, method="DELETE", status_only=True) not in (200, 204):
                    raise Review("Veraltete Verknüpfungen in Plex prüfen")
        result = membership(ctx, base, headers)
        if set(result) != (set(current) - set(old)) | set(wanted):
            raise Review("Neue Titelauswahl in Plex prüfen")
        item["linked"]["tracks"] = result
        item["note"] = (
            f"Plex bestätigt {len(result)} Titel · {len(missing)} neu · {len(old)} aus der Liste entfernt"
        )
    db.put(receipt, digest(item))


def manage(db, ctx, key, item, action, p):
    mode = p.get("mode")
    unlink = action in ("unlink", "unlink_preview")
    if action == "stop":
        item["publication"] = "off"
        return
    if (unlink and not item.get("linked")) or (
        not unlink and (mode not in ("append", "refresh") or not item["config"]["scheduled"])
    ):
        raise Review("Geplante Vorlage und Modus prüfen")
    if not db.config["enabled"]:
        raise Review("Musikprofil zuerst aktivieren")
    params, _, _, current = inspect(db, ctx, item)
    proof = digest([item, params, current, mode, unlink])
    if action in ("preview", "unlink_preview"):
        db.put("mix24preview", {"key": proof, "at": time.time()})
        return {"key": proof, "title": params["title"], "count": len(item["rows"]), "current": len(current)}
    prior = db.get("mix24preview", {})
    if (
        p.get("confirm") is not True
        or p.get("key") != proof
        or prior.get("key") != proof
        or not 0 <= time.time() - prior["at"] < 600
    ):
        raise Review("Plex-Vorschau erneuern und bestätigen")
    db.put("mix24preview", {})
    if action == "enable":
        item["publication"] = mode
    dispatch(db, ctx, key, item, forget=action == "unlink")
