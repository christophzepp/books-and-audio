"""Port of arr-mcp src/api/reads.ts and src/core/{logs,audit}.ts to the encrypted operations store."""

import re
from care24_stats import iso
from operations22 import digest

LEVELS = ("trace", "debug", "info", "warn", "error", "fatal")
RING = 5000


def record(ops, con, row, write):
    minimal = {k: v for k, v in row.items() if k not in ("arguments", "target")}
    ident = con.execute("INSERT INTO media_log24(payload) VALUES (?)", (ops.encode(minimal),)).lastrowid
    if ident > RING:
        con.execute("DELETE FROM media_log24 WHERE seq<=?", (ident - RING,))
    if write:
        con.execute("INSERT INTO media_audit24(seq,payload) VALUES (?,?)", (ident, ops.encode(row)))
    return ident


def parameters(args, services):
    import arr23

    # Keep actor and useful structured parameters, never credentials, arbitrary paths or links.
    def scrub(v):
        if isinstance(v, dict):
            return {
                k: scrub(x)
                for k, x in v.items()
                if re.fullmatch("[a-zA-Z0-9_]{1,60}", k)
                and not re.search(
                    "cookie|token|key|secret|password|url|username|authorization|path|header|credential",
                    k,
                    re.I,
                )
            }
        if isinstance(v, list):
            return [scrub(x) for x in v[:20]]
        if isinstance(v, str):
            if re.search(r"://|[/\\]|Bearer |Basic ", v, re.I):
                return "[entfernt]"
            return v[:120]
        return v

    result = scrub(arr23._redact(args, services))
    return dict(values=result if len(str(result)) < 1536 else {}, fingerprint=digest(args))


def recent(ops, q, audit=False):
    import arr23

    level = q.get("level", "trace")
    limit = int(q.get("limit", 100))
    before = int(q.get("before", 2**63 - 1))
    after = int(q.get("afterId", 0))
    if (
        level not in LEVELS
        or not 1 <= limit <= 300
        or not 0 <= after < before <= 2**63 - 1
        or set(q) - {"app", "level", "afterId", "limit", "before", "filter"}
    ):
        raise ValueError
    app = q.get("app")
    needle = str(q.get("filter", "")).strip().casefold()
    rows = []
    table = "media_audit24" if audit else "media_log24"
    with ops.transaction(False) as con:
        known = app is None or app in dict(
            arr23._instances(ops.get(arr23.CONFIG, {}, con).get("services", {}))
        )
        # Bound each page even when scanning a large write journal.
        cursor = con.execute(
            "SELECT seq,payload FROM " + table + " WHERE seq>? AND seq<? ORDER BY seq DESC LIMIT ?",
            (after, before, 1000 if audit else RING),
        )
        last = None
        for seq, raw in cursor:
            last = seq
            item = ops.decode(raw)
            if app is not None and item.get("service") != app:
                continue
            known = True
            if LEVELS.index(item["level"]) < LEVELS.index(level) or needle not in str(item).casefold():
                continue
            if audit:
                rows.append(dict(item, id=seq))
            else:
                rows.append(
                    dict(
                        id=seq,
                        at=iso(item["at"]),
                        level=item["level"],
                        app=item.get("service"),
                        message=item["status"],
                        fields=dict(tool=item["tool"], actor=item.get("actor", "GUI")),
                    )
                )
            if len(rows) >= limit:
                break
        else:
            if (
                not audit
                or not last
                or not con.execute("SELECT 1 FROM media_audit24 WHERE seq<? LIMIT 1", (last,)).fetchone()
            ):
                last = None
        if not known:
            raise ValueError
    return dict(records=rows, before=last) if audit else dict(records=rows)
