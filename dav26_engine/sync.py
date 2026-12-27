"""UID and ETag based plan. No destructive operation is dispatched here."""

import re
from collections import Counter

from . import child, require, sha
from .original import _unfold, mapping_dirconf, parse_item
from .transport import Side, strong

MAX_ITEMS = 5000
MAX_BYTES = 24 * 1024 * 1024
MAX_BATCH = 50


def identity(item, service):
    lines = re.sub(r"\r?\n[ \t]", "", item.raw).strip().splitlines()
    component = "VCALENDAR" if service == "calendar" else "VCARD"
    require(
        lines
        and len(item.raw) <= 2 * 1024 * 1024
        and lines[0].upper() == "BEGIN:" + component
        and lines[-1].upper() == "END:" + component
        and sum(x.upper() == "BEGIN:" + component for x in lines) == 1,
        "Unvollständiger Termin oder Kontakt. Keine Übertragung.",
    )
    uids = {x.split(":", 1)[1].strip() for x in lines if re.match(r"^UID(?:;[^:]*)?:", x, re.IGNORECASE)}
    require(
        item.uid and len(item.uid) <= 512 and uids == {item.uid},
        "Fehlende oder mehrdeutige UID. Quelldaten prüfen.",
    )
    # Don't send meeting invitations or cancellations as a side effect of a copy.
    if service == "calendar":
        require(
            any(line.upper() in ("BEGIN:VEVENT", "BEGIN:VTODO", "BEGIN:VJOURNAL") for line in lines),
            "Kalenderobjekt ohne unterstützten Inhalt.",
        )
    return sha(item.uid)


async def inventory(side, store):
    """Based on CaCs counts._count_side. Only enumerate paths and ETags."""

    etags = {}
    async for href, etag in store.list():
        child(side.collection, href, side.kind)
        require(
            len(etags) < MAX_ITEMS and href not in etags and etag and len(etag) <= 512,
            "Unvollständige oder zu große Sammlung. ETags und Anzahl prüfen.",
        )
        etags[href] = etag
    require(
        len(etags) == getattr(side, "expected_items", len(etags)),
        "Der DAV-Server lieferte eine unvollständige Bestandsliste.",
    )
    return etags


async def read(side, store, check):
    """A missing multiget row or changing ETag invalidates the run."""
    etags = await inventory(side, store)
    result = {}
    size = 0
    keys = list(etags)
    seen = set()
    for start in range(0, len(keys), 24):
        check()
        async for href, item, tag in store.get_multi(keys[start : start + 24]):
            require(
                href in etags and href not in seen and etags[href] == tag,
                "Sammlung hat sich während der Prüfung geändert.",
            )
            seen.add(href)
            size += len(item.raw.encode())
            require(size <= MAX_BYTES, "Sammlung überschreitet das Speicherlimit.")
            identity_key = identity(item, side.service)
            require(identity_key not in result, "Doppelte UID. Sammlung vor der Übertragung prüfen.")
            result[identity_key] = (item.hash, href, tag, item)
    require(len(seen) == len(keys), "Objekte fehlen in der DAV-Antwort.")
    return result


def decide(a, b, base, pair, *, automatic=False):
    """CaCs per-mapping direction plus a three-way check for changed or missing items."""
    direction, conflict = mapping_dirconf(pair["collections"][0], pair)
    changes = []
    counts = Counter()
    examples = []
    blocked = []
    equal = {}

    def note(reason, record):
        counts[reason] += 1
        dest = examples if reason.startswith(("create_", "update_")) else blocked
        if len(dest) < MAX_BATCH:
            title, date = parse_item(record[3].raw)
            dest.append({"action": reason, "title": (title or "Ohne Titel")[:100], "date": (date or "")[:30]})

    for key in sorted(a.keys() | b.keys()):
        left, right = a.get(key), b.get(key)
        old = base.get(key)
        if left and right and left[0] == right[0]:
            equal[key] = left[0]
            counts["equal"] += 1
            continue
        if not (left and right):
            if old:
                note("missing", left or right)
                continue
            origin = "a" if left else "b"
        elif old and old in (left[0], right[0]):
            origin = "b" if old == left[0] else "a"
        elif conflict in ("a wins", "b wins") and not automatic:
            origin = conflict[0]
        else:
            note("conflict", left)
            continue
        src, dest = (left, right) if origin == "a" else (right, left)
        target = "b" if origin == "a" else "a"
        if direction not in ("both", origin + "_to_" + target):
            note("protected", src)
            continue
        if dest and not strong(dest[2]):
            note("etag", src)
            continue
        if pair["service"] == "calendar" and re.search(
            r"(?im)^(?:ATTENDEE|ORGANIZER|METHOD)[:;]",
            _unfold(src[3].raw + (("\n" + dest[3].raw) if dest else "")),
        ):
            note("invitation", src)
            continue
        if automatic and dest and pair["schedule"] != "sync":
            note("manual", src)
            continue
        op = ("update_" if dest else "create_") + target
        note(op, src)
        changes.append((key, origin))
    proof = sha(
        [
            pair["id"],
            direction,
            conflict,
            base,
            changes,
            *[sorted((key, row[:3], sha(row[3].raw)) for key, row in side.items()) for side in (a, b)],
        ]
    )
    result = {
        "a": len(a),
        "b": len(b),
        "counts": dict(counts),
        "planned": len(changes),
        "examples": (examples + blocked)[:MAX_BATCH],
    }
    return proof, changes, equal, result


async def run(http, cfg, pair, base, job, check):
    automatic = job["action"] == "scheduled"
    apply = job["action"] == "apply" or (automatic and pair["schedule"] in ("append", "sync"))
    direction, _ = mapping_dirconf(pair["collections"][0], pair)
    stores = {}
    sides = {}
    rows = {}
    for pos, k in enumerate(("a", "b"), 1):
        check()
        account = cfg["accounts"][pair[k]]
        data = account["found"][pair["service"]][pair["collections"][0][pos]]
        side = await Side.connect(
            http, account, pair["service"], write=apply and direction in ("both", "a_to_" + k, "b_to_" + k)
        )
        sides[k] = side
        stores[k] = side.select(data["url"])
    require(sides["a"].collection != sides["b"].collection, "Die beiden Sammlungen sind identisch.")
    if job["action"] == "count" or automatic and pair["schedule"] == "check":
        a, b = [len(await inventory(sides[k], stores[k])) for k in ("a", "b")]
        return (
            None,
            None,
            {
                "a": a,
                "b": b,
                "counts": {"drift": abs(a - b)} if a != b else {},
                "planned": 0,
                "applied": 0,
                "count_only": True,
            },
        )
    for k in ("a", "b"):
        rows[k] = await read(sides[k], stores[k], check)
    proof, changes, equal, result = decide(rows["a"], rows["b"], base, pair, automatic=automatic)
    result["applied"] = 0
    if not apply:
        return proof, None, result
    if not automatic:
        require(proof == job["proof"], "Stand seit Vorschau geändert. Erneut prüfen.")
    if len(changes) > MAX_BATCH:
        require(not automatic, "Zu viele Änderungen für einen automatischen Lauf. Vorschau prüfen.")
        changes = changes[:MAX_BATCH]
    updated = {**base, **equal}
    for key, origin in changes:
        check()
        target = "b" if origin == "a" else "a"
        src = rows[origin][key]
        dest = rows[target].get(key)
        source, tag = await stores[origin].get(src[1])
        require(source.raw == src[3].raw and tag == src[2], "Quelldaten inzwischen geändert.")
        check()
        if dest:
            current, tag = await stores[target].get(dest[1])
            require(
                current.raw == dest[3].raw and tag == dest[2] and strong(tag),
                "Zieldaten inzwischen geändert.",
            )
            check()
            await stores[target].update(dest[1], source, tag)
            href = dest[1]
        else:
            href, _ = await stores[target].upload(source)
        child(sides[target].collection, href, sides[target].kind)
        copied, _ = await stores[target].get(href)
        require(
            identity(copied, pair["service"]) == key and copied.hash == src[0],
            "Ziel bestätigt abweichende Daten. Vor weiteren Übertragungen prüfen.",
        )
        updated[key] = src[0]
        result["applied"] += 1
    require(len(updated) <= 2 * MAX_ITEMS, "Zu viele frühere Einträge. Gespeicherte Zuordnung prüfen.")
    return proof, updated, result
