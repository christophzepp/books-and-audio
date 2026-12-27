"""Lidarr Cleaner beets_step.overlay_settings(remove), plus Beets-Flask
duplicate resolution, for an independent, local Books & Audio library.
GPLv3 0b93053a and MIT, see third_party/imports and third_party/care.

Use the same bounded playback proof, backup and undo as the Beets workspace.
No source paths, database identifiers or replacement files come from the GUI.
"""

import os
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

import care24_media
import care25_library as lib
from music_audio import Review, digest
from third_party.imports import beets_step


def snapshot(db, ctx, c, ids):
    albums = lib.run(ctx, c, "group")["rows"]
    group = next((x for x in albums if x["ids"] == ids), None)
    if not group or len(ids) > 20 or any(type(i) is not int for i in ids):
        raise Review("Aktuelle Dublettengruppe mit höchstens 20 Alben auswählen.")
    history = db.get(lib.STORE + ".receipts." + lib.scope(c), [])
    database, base, _ = lib.paths(ctx, c)
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=c["wait"])) as con:
        con.execute("BEGIN")
        data, revision = lib.affected(con, ids)
        contents = {n: [] for n in ids}
        cols = data["items"]["cols"]
        for values in data["items"]["rows"]:
            row = dict(zip(cols, values))
            path = base / Path(os.fsdecode(row["path"]))
            if not path.is_relative_to(base) or ".." in path.parts:
                raise Review("Katalogdatei liegt außerhalb des gewählten Profils.")
            aliases = (os.fsencode(path), os.fsencode(path.relative_to(base)))
            if con.execute("SELECT COUNT(*) FROM items WHERE path IN (?,?)", aliases).fetchone()[0] != 1:
                raise Review("Eine Datei wird mehrfach verwendet.")
            contents[row["album_id"]].append(lib.keyfile(path))
    proof = []
    candidates = []
    newest = None
    for album in ids:
        receipts = [r for r in history if not r.get("undone") and r["id"] == album]
        if len(receipts) != 1:
            raise Review("Nur Kopien aus dem aktuellen Books-&-Audio-Profil dürfen entfernt werden.")
        receipt = receipts[0]
        if (
            receipt.get("replaced")
            or not contents[album]
            or len(contents[album]) > 500
            or sorted(receipt["managed"]) != sorted(receipt["keys"])
            or sorted(receipt["keys"]) != sorted(contents[album])
        ):
            raise Review("Gemischter, ersetzter oder nachträglich veränderter Bestand.")
        identities = Counter()
        size = 0
        for key in sorted(receipt["keys"]):
            if db.pending() or not ctx["media_allowed"]():
                raise Review("Nur bei freiem Medienfenster.")
            ref = db.get(lib.STORE + ".media." + key)
            if not ref or ref.get("scope") != lib.scope(c):
                raise Review("Keine unabhängige Kopie im aktuellen Profil.")
            item = lib.media(db, ctx, ref["id"])
            if item.get("folder") != receipt["folder"] or lib.keyfile(lib.managed_file(ctx, item)) != key:
                raise Review("Zieldatei nicht eindeutig.")
            with care24_media.audio(item, True) as (_, identity):
                proof.append([album, key, item["hash"], identity])
                identities[(item["hash"], item["proof"]["pcm"], item["size"])] += 1
                size += item["size"]
        if newest is None:
            newest = identities
        elif identities - newest:
            raise Review(
                "Die ältere Ausgabe enthält eigene Titel oder abweichende Dateien. Zusammenführung prüfen."
            )
        else:
            candidates.append(
                dict(album=album, folder=receipt["folder"], tracks=sum(identities.values()), size=size)
            )
    return dict(
        newest=ids[0],
        title=group["album"]["album"],
        candidates=candidates,
        proof=digest([c, group, revision, proof]),
    )


def handle(db, ctx, c, p):
    from time import time

    if not ctx["media_allowed"]() or db.pending():
        raise Review("Wartungsfenster oder ausstehende Bestätigung prüfen.")
    ids = p.get("ids")
    if type(ids) is not list or not 2 <= len(ids) <= 20:
        raise Review("Zwei bis zwanzig Alben auswählen.")
    key = lib.STORE + ".duplicates." + lib.scope(c)
    plan = snapshot(db, ctx, c, ids)
    now = int(time())
    if p.get("confirm") is not True:
        db.put(key, dict(proof=plan["proof"], at=now))
        return {
            **plan,
            "candidates": [{k: v for k, v in x.items() if k != "folder"} for x in plan["candidates"]],
        }
    grant = db.get(key, {})
    if (
        p.get("proof") != plan["proof"]
        or grant.get("proof") != plan["proof"]
        or not 0 <= now - grant["at"] <= 300
        or p.get("delete_confirm") is not True
    ):
        raise Review("Vor endgültiger Entfernung aktuelle Prüfung freigeben.")
    # Use the same action vocabulary as the overlay and bind an approval to one
    # exact old copy. The other albums will need a fresh preview.
    action = beets_step.overlay_settings(dict(BEETS_DUPLICATE_ACTION="remove"))["import"][
        "duplicate_action"
    ]
    choice = next(
        (x for x in plan["candidates"] if type(p.get("album")) is int and x["album"] == p["album"]), None
    )
    if not choice or action != "remove":
        raise Review("Eine ältere, unverändert vorhandene Kopie auswählen.")
    db.put(key, {})
    done = lib.undo(db, ctx, c, dict(folder=choice["folder"], files=True, confirm=True))
    return dict(
        album=choice["album"], retained=plan["newest"], removed=choice["tracks"], backup=done["backup"]
    )
