"""Powarr fd876703 backend/app/services/discovery_views.py scorecard.

Adapted to the bounded local listening table and the active account only.
Track each artist once. Use digests rather than duplicating names or titles.
"""

import time
from bisect import bisect_left
from collections import defaultdict
from datetime import UTC, datetime

import discovery24_listening as history
from music_audio import Review, digest, norm

KEY = "artistOutcomes25"
LIMIT = 10000


def source(db):
    import discovery24

    return digest([discovery24.context(db), history.account_key(db, discovery24.state(db)["config"])])


def suggestions(db, now, scope):
    saved = db.get(KEY, {})
    items = saved.get("items", {}) if saved.get("scope") == scope else {}
    cutoff = now - 365 * 86400
    items = {key: item for key, item in items.items() if item["at"] >= cutoff}
    for run in reversed(db.get("radio24", [])):
        if not cutoff <= run["at"] <= now:
            continue
        for row in run["rows"]:
            key = digest(history.norm_artist(row["artist"]))
            items.setdefault(
                key,
                {
                    "at": run["at"],
                    "bucket": row.get("bucket") or "unknown",
                    "sources": sorted(set(row.get("sources") or ["lastfm"])),
                    "vote": digest(norm(row["artist"])),
                },
            )
    import discovery24

    current = discovery24.context(db)
    for record in db.get("artist24", []):
        if record["scope"] != current or record["status"] != "Aufgenommen":
            continue
        item = items.get(digest(history.norm_artist(record["artist"])))
        if item and item["at"] <= int(record["at"]) <= now:
            item["added"] = min(int(record["at"]), item.get("added", now))
    if len(items) > LIMIT:
        items = dict(sorted(items.items(), key=lambda x: -x[1]["at"])[:LIMIT])
    return items


def capture(db):
    scope = source(db)
    db.put(KEY, {"scope": scope, "items": suggestions(db, int(time.time()), scope)})


def play_index(db, cfg, now, since):
    history.table(db)
    plays = defaultdict(list)
    names = history.accounts(cfg)
    key = history.account_key(db, cfg)
    records = db.db.execute(
        """SELECT source,artist,track,at,mbid,duration,played FROM listen24
        WHERE scope=? AND at BETWEEN ? AND ? ORDER BY at DESC LIMIT ?""",
        (key, since, now, history.LIMIT),
    )
    raw = [
        history.RawPlay(
            src,
            artist,
            title,
            datetime.fromtimestamp(at, UTC),
            mbid=mbid,
            duration_s=duration,
            played_s=played,
        )
        for src, artist, title, at, mbid, duration, played in records
        if src in names
        and (
            (played is None and not cfg.get("verified_seconds"))
            or (played is not None and played >= cfg["min_seconds"])
        )
    ]
    for group in history.merge_plays(raw, cfg["tolerance"], names):
        plays[digest(history.norm_artist(group.primary.artist))].append(int(group.primary.ts.timestamp()))
    for values in plays.values():
        values.sort()
    return plays


def aggregate(items, plays, votes, now, days, window_days):
    groups = {"bucket": {}, "source": {}}

    def empty():
        return {"suggested": 0, "added": 0, "rejected": 0, "pending": 0, "hits": 0, "measurable": 0}

    totals = empty()
    for key, item in items.items():
        created = item["at"]
        if not now - days * 86400 <= created <= now:
            continue
        accepted = "added" in item
        status = "added" if accepted else "rejected" if item["vote"] in votes else "pending"
        anchor = item.get("added", created)
        end = anchor + window_days * 86400
        measurable = now >= end or accepted
        events = plays.get(key, [])
        ix = bisect_left(events, anchor)
        hit = ix < len(events) and events[ix] <= min(end, now)
        keys = [("bucket", item["bucket"])] + [("source", s) for s in item["sources"]]
        for values in [totals] + [groups[k].setdefault(label, empty()) for k, label in keys]:
            values["suggested"] += 1
            values[status] += 1
            if measurable:
                values["measurable"] += 1
                if hit:
                    values["hits"] += 1

    def rate(g):
        return round(g["hits"] / g["measurable"], 3) if g["measurable"] else None

    def table(kind):
        return [
            dict(key=k, label=k, **g, recommended=g["suggested"], played=g["hits"], hit_rate=rate(g))
            for k, g in sorted(groups[kind].items(), key=lambda kv: -kv[1]["suggested"])
        ]

    by_bucket, by_source = table("bucket"), table("source")
    ranked = [g for g in by_source + by_bucket if g["measurable"] >= 5]
    insights = []
    if ranked:
        best = max(ranked, key=lambda g: g["hit_rate"])
        worst = min(ranked, key=lambda g: g["hit_rate"])
        insights.append(f"Höchster Anteil · {best['key']} ({round(best['hit_rate'] * 100)} % gehört)")
        if worst["hit_rate"] < best["hit_rate"]:
            insights.append(
                f"Niedrigster Anteil · {worst['key']} ({round(worst['hit_rate'] * 100)} % gehört)"
            )
    return {
        "days": days,
        "window_days": window_days,
        "totals": totals,
        "hit_rate": rate(totals),
        "by_bucket": by_bucket,
        "by_source": by_source,
        "rows": by_source + by_bucket,
        "insights": insights,
    }


def scorecard(db, p):
    import discovery24
    from discovery23_powarr import session_key

    now = int(time.time())
    cfg = discovery24.state(db)["config"]
    days, window = p.get("days", 90), p.get("window_days", 30)
    if type(days) is not int or type(window) is not int or not 7 <= days <= 365 or not 1 <= window <= 365:
        raise Review("Rückblick und Auswertungsfenster prüfen")
    items = suggestions(db, now, source(db))
    votes = {
        digest(k) for k, v in db.get("powVotes23:" + session_key(db), {}).items() if v["value"] == "skip"
    }
    plays = play_index(db, cfg, now, now - days * 86400)
    result = aggregate(items, plays, votes, now, days, window)
    sync = db.get("listen24.sync", {})
    if sync.get("scope") != history.account_key(db, cfg):
        sync = {}
    result["lastSync"] = sync.get("at")
    result["limited"] = bool(
        not sync or sync.get("errors") or sync.get("limit") or cfg["days"] < days or len(items) >= LIMIT
    )
    return result
