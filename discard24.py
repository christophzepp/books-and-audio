"""Optional AI-assisted removal of byte-identical, detached NVMe music copies."""

import pgmodules31
import json
import re
import time
from pathlib import Path

import ai22
import music_trash23 as trash
from music_audio import Review, digest

TASK = "music.discard"
KEY = "discard24"
DEFAULT = dict(mode="off", revision=0, interval=1440, limit=1)
PERMISSION = {"trash": "PAPIERKORB", "purge": "ENDGÜLTIG LÖSCHEN"}


def binding(conn):
    opts = ai22._task(conn, TASK)
    if (
        opts["mode"] != "auto"
        or not opts["effective"]
        or not {"metadata", "diagnosis"} <= set(opts["fields"])
    ):
        return None
    profiles = ai22._profiles(conn)
    refs = []
    for entry in [opts["effective"], *opts["fallback"], opts["second"]]:
        if entry:
            if entry["profile"] not in profiles:
                return None
            ref = ai22._ref(profiles[entry["profile"]], entry["model"])
            if ref not in opts["grants"]:
                return None
            refs.append(ref)
    return digest([opts, refs])


def visible(conn):
    policy = ai22.load(conn, KEY, DEFAULT)
    identity = binding(conn)
    return {k: policy[k] for k in DEFAULT} | dict(
        ready=bool(identity),
        stale=policy["mode"] != "off" and policy.get("binding") != identity,
        history=ai22.load(conn, KEY + "-audit", [])[:15],
    )


def configure(p, ctx):
    with ai22.database(ctx) as conn:
        conn.execute("BEGIN IMMEDIATE")
        old = ai22.load(conn, KEY, DEFAULT)
        if p.get("revision") != old["revision"]:
            raise Review("Einstellungen geändert. Bitte neu laden.")
        mode = p.get("mode")
        new = dict(DEFAULT, revision=old["revision"] + 1)
        if mode != "off":
            if mode not in PERMISSION or p.get("confirmation") != PERMISSION[mode]:
                raise Review("Berechtigung ausdrücklich bestätigen.")
            identity = binding(conn)
            if not identity:
                raise Review(
                    "Zuerst die Aufgabe für doppelte Arbeitskopien mit Modell, Metadaten, Diagnose und begrenzter Automatik freigeben."
                )
            limit, interval = p.get("limit"), p.get("interval")
            if (
                type(limit) != int
                or not 1 <= limit <= 25
                or type(interval) != int
                or not 15 <= interval <= 43200
            ):
                raise Review("Pro Tag 1 bis 25 Aktionen und ein Intervall von 15 bis 43.200 Minuten wählen.")
            new.update(mode=mode, limit=limit, interval=interval, binding=identity)
        ai22.save(conn, KEY, new)
        event(conn, mode, "Berechtigung geändert")
        return visible(conn)


def event(conn, action, result, key=""):
    entries = ai22.load(conn, KEY + "-audit", [])
    ai22.save(
        conn,
        KEY + "-audit",
        [dict(at=int(time.time()), action=action, status=result, id=key), *entries[:199]],
    )


def candidates(db, mode, now):
    # No media traversal. The retained entry is always the oldest complete active copy.
    copies = {}
    for (v,) in db.db.execute(
        "SELECT v FROM meta WHERE k LIKE 'audio-entry:%' OR k LIKE 'trash23:%' ORDER BY rowid LIMIT 5001"
    ):
        row = json.loads(v)
        if (
            row.get("status") != "inspected"
            or not re.fullmatch("[a-f0-9]{32}", str(row.get("id", "")))
            or row.get("ext") not in (".flac", ".mp3")
            or not row.get("hash")
            or any(row.get(k) for k in ("derived", "parent", "batch"))
        ):
            continue
        copies.setdefault((row["hash"], row["bytes"], row["ext"]), []).append(row)
    for rows in copies.values():
        live = sorted((r for r in rows if "removed23" not in r), key=lambda r: (r.get("created", 0), r["id"]))
        if not live:
            continue
        if mode == "purge":
            for row in rows:
                if row.get("removed23") and row.get("until23", now + 1) <= now:
                    yield "purge_trash", row, live[0]
        for row in live[1:]:
            yield "trash", row, live[0]


def check_pair(db, action, row, retained):
    src = trash.TRASH if action == "purge_trash" else trash.ACTIVE
    if (
        row["id"] == retained["id"]
        or db.pending()
        or db.get(trash.ACTIVE + retained["id"]) != retained
        or db.get(src + row["id"]) != row
        or row["hash"] != retained["hash"]
        or db.get(trash.TRASH + retained["id"])
        or any(k in json.dumps(db.get("batch", [])) for k in (row["id"], retained["id"]))
    ):
        raise Review("Zuordnung geändert oder in Benutzung.")
    if trash._check(row).samefile(trash._check(retained)):
        raise Review("Keine unabhängige Kopie.")


def tick(db, ctx, now):
    if not pgmodules31.present(Path(ctx["root"]) / "ai22.sqlite"):
        return
    with ai22.database(ctx) as conn:
        policy = ai22.load(conn, KEY, DEFAULT)
        if (
            policy["mode"] not in PERMISSION
            or not policy.get("binding")
            or policy["binding"] != binding(conn)
        ):
            return
    marker = db.get("discard24_clock", {})
    if marker.get("at", 0) + policy["interval"] * 60 > now or not ctx["maintenance"]():
        return
    used = [ts for ts in marker.get("actions", []) if ts > now - 86400]
    declined = {k: v for k, v in marker.get("declined", {}).items() if v > now - 86400}
    marker = {"at": now, "actions": used, "declined": declined}
    db.put("discard24_clock", marker)
    if len(used) >= policy["limit"]:
        return
    for action, row, retained in candidates(db, policy["mode"], now):
        fingerprint = digest([action, row, retained, policy["revision"]])
        if fingerprint in declined:
            continue
        try:
            check_pair(db, action, row, retained)
        except Review:
            continue
        answer = ctx["ai"](
            TASK,
            dict(
                title=row["name"],
                format=row["ext"],
                status="Doppelte Arbeitskopie",
                evidence="Byteidentische weitere Arbeitskopie separat geprüft. Älteste Kopie bleibt erhalten.",
                issue="Endgültig aus Papierkorb entfernen"
                if action == "purge_trash"
                else "In Papierkorb verschieben",
                operation=action,
                candidates=[dict(id=fingerprint, title=row["name"], status="Ungebunden und geprüft")],
            ),
        )
        with ai22.database(ctx) as conn:
            conn.execute("BEGIN IMMEDIATE")
            if policy != ai22.load(conn, KEY, DEFAULT) or binding(conn) != policy["binding"]:
                return
            if (
                not answer.get("ok")
                or answer.get("mode") != "auto"
                or answer.get("warning")
                or answer.get("candidate_id") != fingerprint
                or not 0.99 <= answer.get("confidence", 0) <= 1
            ):
                event(conn, action, "Keine eindeutige Zustimmung", row["id"])
                declined[fingerprint] = now
                db.put("discard24_clock", marker)
                return
            if not ctx["maintenance"]():
                return
            check_pair(db, action, row, retained)
            # Charge before changing files. On interrupted calls the slot is not reused.
            used.append(now)
            db.put("discard24_clock", marker)
            event(conn, action, "Ausführung begonnen", row["id"])
            conn.commit()
            conn.execute("BEGIN IMMEDIATE")
            if policy != ai22.load(conn, KEY, DEFAULT) or binding(conn) != policy["binding"]:
                return
            trash.handle(db, action, dict(id=row["id"], signature=digest(row), confirm=True))
            event(conn, action, "Ausgeführt", row["id"])
        return
