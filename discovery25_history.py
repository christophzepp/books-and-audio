"""Paged extension of Powarr's malformed_audit.run_malformed_import_audit.

FI-10 grouping is local and keyed by service + downloadId. Retain all claims
until the last page, then compare bounded batches. Never inspect media paths.
"""

import json
import secrets
import sqlite3

import discovery24_packs as packs
import music_care as care
from discovery23_index import check
from discovery23_manual import protected_item
from music_audio import Review, digest

TABLES = (
    "history25state",
    "history25seen",
    "history25groups",
    "history25claims",
    "history25packs",
    "history25findings",
)
CHILD = {"lidarr": "albumId", "readarr": "bookId", "sonarr": "episodeId"}


def schema(sql):
    sql.executescript("""
    CREATE TABLE IF NOT EXISTS history25state(service TEXT PRIMARY KEY, payload TEXT);
    CREATE TABLE IF NOT EXISTS history25seen(service TEXT, id TEXT, PRIMARY KEY(service,id)) WITHOUT ROWID;
    CREATE TABLE IF NOT EXISTS history25groups(service TEXT, dl TEXT, blocked INTEGER, title TEXT,
        PRIMARY KEY(service,dl)) WITHOUT ROWID;
    CREATE TABLE IF NOT EXISTS history25claims(service TEXT, dl TEXT, original INTEGER, parent INTEGER, child INTEGER,
        PRIMARY KEY(service,dl,original,parent,child)) WITHOUT ROWID;
    CREATE TABLE IF NOT EXISTS history25packs(service TEXT, dl TEXT, meta TEXT, PRIMARY KEY(service,dl)) WITHOUT ROWID;
    CREATE TABLE IF NOT EXISTS history25findings(service TEXT, seq INTEGER, secret TEXT, PRIMARY KEY(service,seq));
    """)


def load(sql, service, scope):
    row = sql.execute("SELECT payload FROM history25state WHERE service=?", (service,)).fetchone()
    if row:
        state = json.loads(row[0])
        if state["scope"] == scope:
            return state
    return {
        "scope": scope,
        "phase": "idle",
        "read": 0,
        "expected": None,
        "page": 1,
        "cursor": "",
        "total": 0,
        "packs": 0,
        "checked": 0,
        "skipped": 0,
        "unpaired": 0,
    }


def report(sql, ctx, service, state, page):
    if type(page) is not int or not 1 <= page <= max(1, (state["total"] + 24) // 25):
        raise Review("Ergebnisseite prüfen")
    rows = (
        []
        if state["phase"] == "idle"
        else [
            json.loads(ctx["unseal"](entry[0]))
            for entry in sql.execute(
                "SELECT secret FROM history25findings WHERE service=? AND seq>? ORDER BY seq LIMIT 25",
                (service, (page - 1) * 25),
            )
        ]
    )
    return dict(
        {k: v for k, v in state.items() if k not in ("scope", "cursor", "nonce", "rules", "last_date")},
        rows=rows,
        revision=digest(state),
        result_page=page,
    )


def valid_id(value):
    return type(value) is int and 0 < value < 2**63


def consume(sql, ctx, cfg, service, state, page):
    n = state["page"]
    if isinstance(page, list):  # Flat response from nonpaged adapters
        page = {"records": page, "totalRecords": len(page)}
    rows = page.get("records")
    expected = page.get("totalRecords")
    limit = page.get("pageSize", 100)
    if (
        page.get("page", n) != n
        or type(limit) is not int
        or not 1 <= limit <= 100
        or not isinstance(rows, list)
        or len(rows) > limit
        or (n > 1 and (expected != state["expected"] or limit != state["limit"]))
        or expected is not None
        and (type(expected) is not int or expected < 0 or len(rows) != min(limit, expected - state["read"]))
    ):
        raise Review("Verlauf unvollständig oder geändert. Prüfung neu starten.")
    if str(page.get("sortDirection", "ascending")).casefold() not in ("ascending", "asc"):
        raise Review("Reihenfolge der Historie prüfen")
    state.update(expected=expected, page=n + 1, limit=limit, read=state["read"] + len(rows))
    for row in rows:
        if row.get("date"):
            date = packs.instant(row["date"])
            if state.get("last_date", date) > date:
                raise Review("Reihenfolge der Historie geändert. Neu starten.")
            state["last_date"] = date
        try:
            sql.execute("INSERT INTO history25seen VALUES (?,?)", (service, digest(row.get("id") or row)))
        except sqlite3.IntegrityError:
            raise Review("Verlauf verschoben oder doppelt geliefert. Neu starten.") from None
        raw = row.get("downloadId")
        kind = row.get("eventType")
        if not isinstance(raw, str) or not raw.strip() or len(raw) > 1024:
            state["skipped"] += 1
            continue
        dl = digest([state["scope"], raw.casefold()])
        blocked = protected_item(row, cfg) or any(
            protected_item(row.get(k) or {}, cfg)
            for k in ("artist", "album", "book", "movie", "series", "episode", "author")
        )
        grab = kind == "grabbed"
        eligible = kind in packs.EVENTS and (grab or kind.endswith("Imported"))
        if not blocked and not eligible:
            continue
        parent = row.get(care.ARR[service][1] + "Id")
        if not valid_id(parent):
            blocked = True
        title = ctx["seal"](care.title(row)) if grab and not blocked else None
        sql.execute(
            """INSERT INTO history25groups VALUES (?,?,?,?) ON CONFLICT(service,dl) DO UPDATE SET
          blocked=MAX(blocked,excluded.blocked),title=CASE WHEN blocked OR excluded.blocked THEN NULL
          ELSE COALESCE(title,excluded.title) END""",
            (service, dl, int(bool(blocked)), title),
        )
        if not blocked:
            source = row.get("sourceTitle")
            if (
                service == "sonarr"
                and grab
                and isinstance(source, str)
                and 1 <= len(source) <= 512
                and care.safe(source) != "Ausgeblendet"
            ):
                parsed = packs._parse_release_numbers(source)
                if parsed["episode"] is None and (
                    parsed["pack_seasons"] or parsed["complete"] or parsed["absolute_range"]
                ):
                    sql.execute(
                        "INSERT OR IGNORE INTO history25packs VALUES (?,?,?)",
                        (service, dl, ctx["seal"](json.dumps([source, parent, raw.casefold()]))),
                    )
            child = row.get(CHILD.get(service))
            sql.execute(
                "INSERT OR IGNORE INTO history25claims VALUES (?,?,?,?,?)",
                (service, dl, int(grab), parent, child if valid_id(child) else 0),
            )
    if state["read"] == expected if expected is not None else len(rows) < limit:
        state["phase"] = "packs" if service == "sonarr" else "compare"


def check_pack(sql, db, ctx, cfg, state):
    """Powarr FI-10. One unprotected historical release per request, metadata only."""
    from discovery25_triage import get_arr, pages

    row = sql.execute(
        """SELECT p.dl,p.meta FROM history25packs p
        JOIN history25groups g ON g.service=p.service AND g.dl=p.dl
        WHERE p.service='sonarr' AND p.dl>? AND NOT g.blocked ORDER BY p.dl LIMIT 1""",
        (state["cursor"],),
    ).fetchone()
    if not row:
        return None
    cursor, meta = row
    title, parent, dl = json.loads(ctx["unseal"](meta))
    parsed = packs._parse_release_numbers(title)
    absolute = parsed["absolute_range"]
    saved = packs.read_saved(db, state["scope"])
    opts = saved["config"]
    # Full history mode explicitly extends the rolling lookback. Keep the
    # established scope, thresholds, queue and dismissal rules.
    if state["rules"] != digest([opts, saved["dismissed"]]):
        raise Review("Sonarr-Prüfregeln geändert. Neu starten.")
    if absolute and not opts["anime"]:
        return cursor, False, None
    get = get_arr(ctx, "sonarr", cfg)
    queue = pages(get)
    if queue.get("totalRecords") != len(queue["records"]):
        raise Review("Warteschlange unvollständig")
    if any(str(x.get("downloadId") or "").casefold() == dl for x in queue["records"]):
        return cursor, False, None
    series = get("series/" + str(parent))
    if (
        series.get("id") != parent
        or protected_item(series, cfg)
        or absolute
        and series.get("seriesType") != "anime"
    ):
        return cursor, False, None
    eps = get("episode", seriesId=parent, includeEpisodeFile="false")
    if (
        not isinstance(eps, list)
        or len(eps) > 5000
        or any(
            e.get("seriesId") != parent
            or type(e.get("hasFile")) is not bool
            or not valid_id(e.get("id"))
            or protected_item(e, cfg)
            for e in eps
        )
        or len({e["id"] for e in eps}) != len(eps)
    ):
        return cursor, False, None
    scoped = packs.pack_scope_episodes(eps, parsed["pack_seasons"], absolute)
    if not scoped:
        return cursor, False, None
    total = len(scoped)
    mapped = sum(1 for e in scoped if e["hasFile"])
    key = digest(
        [state["scope"], parent, dl, title, sorted(str(e["id"]) for e in scoped if not e["hasFile"])]
    )
    if key in saved["dismissed"] or 100 * mapped >= total * opts["anime_minimum" if absolute else "minimum"]:
        return cursor, True, None
    labels = [
        str(e["absoluteEpisodeNumber"])
        if absolute
        else f"S{int(e['seasonNumber']):02d}E{int(e['episodeNumber']):02d}"
        for e in scoped
        if not e["hasFile"]
    ][:60]
    return (
        cursor,
        True,
        {
            "title": care.safe(title),
            "original": [parent],
            "imported": [],
            "reason": f"{packs._pack_label(parsed)} · {mapped} von {total} vorhanden · Fehlend "
            + ", ".join(labels),
            "limited": total - mapped > 60,
            "package": True,
        },
    )


def flag(sql, ctx, service, state, result):
    state["total"] += 1
    sql.execute(
        "INSERT INTO history25findings VALUES (?,?,?)",
        (service, state["total"], ctx["seal"](json.dumps(result))),
    )


def compare(sql, ctx, service, state):
    batch = sql.execute(
        "SELECT dl,blocked,title FROM history25groups WHERE service=? AND dl>? ORDER BY dl LIMIT 101",
        (service, state["cursor"]),
    ).fetchall()
    for dl, blocked, title in batch[:100]:
        state["cursor"] = dl
        if blocked:
            state["skipped"] += 1
            continue
        keys = (service, dl)

        def parents(grab, keys=keys):
            return [
                r[0]
                for r in sql.execute(
                    "SELECT DISTINCT parent FROM history25claims WHERE service=? AND dl=? AND original=? ORDER BY parent LIMIT 33",
                    keys + (grab,),
                )
            ]

        original, imported = parents(1), parents(0)
        if not original or not imported:
            state["unpaired"] += 1
            continue
        state["checked"] += 1
        # Exact parent-child lookup. An unspecified child is not evidence of a mismatch.
        mismatch = sql.execute(
            """SELECT i.parent,i.child FROM history25claims i
          WHERE service=? AND dl=? AND original=0 AND NOT EXISTS (
            SELECT 1 FROM history25claims g WHERE g.service=i.service AND g.dl=i.dl AND g.original=1
            AND g.parent=i.parent AND g.child IN (0,i.child))
            AND (i.child<>0 OR NOT EXISTS (
              SELECT 1 FROM history25claims a WHERE a.service=i.service AND a.dl=i.dl AND a.original=1
              AND a.parent=i.parent)) LIMIT 1""",
            keys,
        ).fetchone()
        if mismatch:
            parent, child = mismatch
            known = sql.execute(
                "SELECT 1 FROM history25claims WHERE service=? AND dl=? AND original=1 AND parent=? LIMIT 1",
                keys + (parent,),
            ).fetchone()
            reason = f"Abweichende Zuordnung · {parent}"
            if known:
                reason = f"{CHILD[service]} {child} fehlt in der Anforderung für {parent}"
            result = {
                "title": ctx["unseal"](title),
                "original": original[:32],
                "imported": imported[:32],
                "reason": reason,
                "limited": max(len(original), len(imported)) > 32,
            }
            flag(sql, ctx, service, state, result)
    if len(batch) <= 100:
        state["phase"] = "done"
        for table in TABLES[1:-1]:
            sql.execute("DELETE FROM " + table + " WHERE service=?", (service,))


def audit(db, ctx, cfg, service, scope, p):
    mode = p.get("mode", "start")
    with care.database(ctx) as sql:
        schema(sql)
        state = load(sql, service, scope)
        if mode == "status":
            check(sql, service, scope)
            state = load(sql, service, scope)
            if p.get("result_page", 1) > 1 and p.get("revision") not in (None, digest(state)):
                raise Review("Bericht wurde geändert")
            return report(sql, ctx, service, state, p.get("result_page", 1))
        rev = digest(state)
        if (
            mode not in ("start", "next")
            or (mode == "next" and state["phase"] not in ("read", "packs", "compare"))
            or (state["phase"] != "idle" or "revision" in p)
            and p.get("revision") != rev
        ):
            raise Review("Prüfstand neu laden")
        page = None
        pack = None
        if mode == "next" and state["phase"] == "packs":
            pack = check_pack(sql, db, ctx, cfg, state)
        if mode == "start" or state["phase"] == "read":
            page = packs.read_history(ctx, cfg, service, page_number=1 if mode == "start" else state["page"])
        check(sql, service, scope)
        if digest(load(sql, service, scope)) != rev:
            raise Review("Prüfstand wurde inzwischen geändert")
        if mode == "start":
            for table in TABLES:
                sql.execute("DELETE FROM " + table + " WHERE service=?", (service,))
            state = load(sql, service, scope)
            state.update(nonce=secrets.token_hex(16), phase="read")
            if service == "sonarr":
                saved = packs.read_saved(db, scope)
                state["rules"] = digest([saved["config"], saved["dismissed"]])
        if state["phase"] == "read":
            consume(sql, ctx, cfg, service, state, page)
            if (
                state["phase"] == "packs"
                and not sql.execute(
                    "SELECT 1 FROM history25packs WHERE service=? LIMIT 1", (service,)
                ).fetchone()
            ):
                state["phase"] = "compare"
        elif state["phase"] == "packs":
            if pack is None:
                state.update(phase="compare", cursor="")
            else:
                state["cursor"], checked, result = pack
                state["packs" if checked else "skipped"] += 1
                if result:
                    flag(sql, ctx, service, state, result)
        if state["phase"] == "compare":
            compare(sql, ctx, service, state)
        sql.execute("INSERT OR REPLACE INTO history25state VALUES (?,?)", (service, json.dumps(state)))
        result = report(sql, ctx, service, state, 1)
        sql.commit()
        return result
