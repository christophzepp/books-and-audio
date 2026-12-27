"""Personal listening history and artist seeds, on NVMe only.

Normalization, RawPlay, Group, place, merge_plays and seed_summary adapted from
ConniptionFit/powarr fd876703 backend/app/services/listening.py (see DISCOVERY24.md).
The collectors use the same project's integrations/{plex,tautulli,listenbrainz}.py.
"""

import re
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime

from music22 import require_window
from music_audio import Review, digest
from music_discovery import MBID, SAFE, SOURCES, text
from music_lidarr import origin, request

MAX_TOLERANCE_S = 600
_CURSOR_KEY = "listening_cursor"
_TRACK_NOISE = re.compile(
    r"\s*[\(\[][^)\]]*(remaster|remastered|deluxe|live|mono|stereo|version|edit|bonus)[^)\]]*[\)\]]"
    r"|\s*-\s*(\d{4}\s+)?(remaster(ed)?|mono|stereo|live).*$",
    re.IGNORECASE,
)


def norm_artist(name: str) -> str:
    t = (name or "").lower().strip()
    t = re.sub(r"[^\w\s]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def norm_track(title: str) -> str:
    t = _TRACK_NOISE.sub("", title or "")
    t = re.sub(r"\b(feat|ft|featuring)\b.*$", "", t, flags=re.IGNORECASE)
    return norm_artist(t)


@dataclass
class RawPlay:
    source: str
    artist: str
    track: str
    ts: datetime
    user: str = ""
    album: str = ""
    mbid: str | None = None
    duration_s: int | None = None
    played_s: int | None = None  # how long was actually played, when the source knows
    event_id: str = ""
    db_id: int | None = None

    @property
    def key(self) -> tuple[str, str]:
        return norm_artist(self.artist), norm_track(self.track)


@dataclass
class Group:
    """One real play: the winning report plus the others that were the same play."""

    primary: RawPlay
    members: list[RawPlay] = field(default_factory=list)

    @property
    def sources(self) -> set[str]:
        return {m.source for m in self.members}


def _rank(source: str, priority: list[str]) -> int:
    return priority.index(source) if source in priority else len(priority)


def _tolerance(play: RawPlay, other: RawPlay, base_s: int) -> float:
    dur = play.duration_s or other.duration_s or 0
    return min(max(base_s, dur / 2), MAX_TOLERANCE_S)


def place(
    groups: dict[tuple[str, str], list[Group]], play: RawPlay, base_tolerance_s: int, priority: list[str]
) -> tuple[Group, bool]:
    """Attach `play` to the existing play it duplicates, or start a new one.
    Returns (group, created). Mutates `groups`."""
    cands = groups.setdefault(play.key, [])
    best: Group | None = None
    best_gap = None
    for g in cands:
        if play.source in g.sources:
            continue  # same source twice = a replay, not a duplicate
        gap = min(abs((play.ts - m.ts).total_seconds()) for m in g.members)
        if gap <= _tolerance(play, g.primary, base_tolerance_s) and (best_gap is None or gap < best_gap):
            best, best_gap = g, gap
    if best is None:
        g = Group(primary=play, members=[play])
        cands.append(g)
        return g, True
    best.members.append(play)
    if _rank(play.source, priority) < _rank(best.primary.source, priority):
        best.primary = play
    return best, False


def merge_plays(
    plays: list[RawPlay], base_tolerance_s: int = 180, priority: list[str] | None = None
) -> list[Group]:
    """Pure merge of a batch of reports into real plays (used by tests and previews)."""
    priority = priority or ["plex", "tautulli", "lastfm", "listenbrainz"]
    groups: dict[tuple[str, str], list[Group]] = {}
    done = []
    for p in sorted(plays, key=lambda x: x.ts):
        active = []
        for g in groups.get(p.key, ()):
            if (p.ts - g.members[-1].ts).total_seconds() > MAX_TOLERANCE_S:
                done.append(g)
            else:
                active.append(g)
        groups[p.key] = active
        place(groups, p, base_tolerance_s, priority)
    return done + [g for gs in groups.values() for g in gs]


def _event_id(source: str, artist: str, track: str, ts: int, given: str = "") -> str:
    return f"{source}:{given}" if given else f"{source}:{ts}:{norm_artist(artist)}:{norm_track(track)}"


def seed_summary(groups, now, half_life_days):
    agg = {}
    for g in groups:
        r = g.primary
        a = agg.setdefault(norm_artist(r.artist), {"names": {}, "mbid": None, "plays": 0, "weighted": 0.0})
        a["names"][r.artist] = a["names"].get(r.artist, 0) + 1
        a["mbid"] = a["mbid"] or r.mbid
        a["plays"] += 1
        age = max((now - r.ts).total_seconds() / 86400.0, 0.0)
        a["weighted"] += 0.5 ** (age / half_life_days) if half_life_days > 0 else 1.0
    out = [
        {
            "name": max(v["names"], key=v["names"].get),
            "mbid": v["mbid"],
            "plays": v["plays"],
            "weighted": v["weighted"],
        }
        for v in agg.values()
    ]
    out.sort(key=lambda x: -x["weighted"])
    return out


HISTORY = ("lastfm", "listenbrainz", "plex", "tautulli")
PAGE = 200
MAX_PAGES = 10
LIMIT = 10000


def accounts(cfg):
    names = [s.strip().lower() for s in cfg["order"].split(",") if s.strip()]
    if not names or not set(names) <= set(HISTORY) or len(names) != len(set(names)):
        raise Review("Reihenfolge der Hörquellen prüfen")
    return [k for k in names if cfg[k]]


def account_key(db, cfg):
    profiles = db.get("discovery", {})
    return digest(
        [
            db.config.get("url"),
            db.config.get("secret"),
            [(k, profiles.get(k), cfg[k]) for k in sorted(accounts(cfg))],
        ]
    )


def collect(ctx, source, profile, user, after, now):
    token = ctx["unseal"](profile["secret"]) if profile.get("secret") else ""
    base = SOURCES[source][1] or origin(profile["url"])
    headers = {"Accept": "application/json"}
    before = now
    for page in range(MAX_PAGES):
        require_window(ctx)
        if source == "lastfm":
            args = {
                "user": user,
                "api_key": token,
                "method": "user.getrecenttracks",
                "limit": PAGE,
                "page": page + 1,
                "format": "json",
                "from": after,
                "to": now,
            }
            payload = request(base + "/2.0/", args, headers)["recenttracks"]
            if str(payload.get("@attr", {}).get("user", user)).casefold() != user.casefold():
                raise Review("Last.fm-Konto geändert")
            rows = payload["track"]
        elif source == "listenbrainz":
            if token:
                headers["Authorization"] = "Token " + token
            payload = request(
                base + "/1/user/" + user + "/listens", {"max_ts": before, "count": PAGE}, headers
            )["payload"]
            if str(payload.get("user_id", user)).casefold() != user.casefold():
                raise Review("ListenBrainz-Konto geändert")
            rows = payload["listens"]
        elif source == "plex":
            headers["X-Plex-Token"] = token
            args = {
                "sort": "viewedAt:desc",
                "X-Plex-Container-Start": page * PAGE,
                "X-Plex-Container-Size": PAGE,
            }
            rows = request(base + "/status/sessions/history/all", args, headers)["MediaContainer"].get(
                "Metadata", []
            )
        else:
            args = {
                "apikey": token,
                "cmd": "get_history",
                "user_id": user,
                "media_type": "track",
                "start": page * PAGE,
                "length": PAGE,
            }
            rows = request(base + "/api/v2", args, headers)["response"]["data"]["data"]
        if not isinstance(rows, list) or len(rows) > PAGE + 1:
            raise Review("Unerwartete Größe der Verlaufsseite")
        stop = False
        for row in rows:
            key = mbid = ""
            duration = played = None
            if source == "lastfm":
                if (row.get("@attr") or {}).get("nowplaying"):
                    continue
                tag = row.get("artist") or {}
                artist = (tag.get("#text") or tag.get("name")) if isinstance(tag, dict) else tag
                mbid = tag.get("mbid") if isinstance(tag, dict) else None
                title, when = row["name"], int(row["date"]["uts"])
            elif source == "listenbrainz":
                tag = row["track_metadata"]
                extra = tag.get("additional_info") or {}
                ids = (tag.get("mbid_mapping") or {}).get("artist_mbids") or []
                mbid = ids[0] if len(ids) == 1 else None
                artist, title, when = tag["artist_name"], tag["track_name"], int(row["listened_at"])
                duration = int(extra.get("duration_ms") or 0) // 1000 or None
                before = min(before, when)
            elif source == "plex":
                when = int(row.get("viewedAt") or 0)
                if (
                    row.get("type") != "track"
                    or str(row.get("accountID")) != user
                    or str(row.get("librarySectionID", profile["scope"])) != profile["scope"]
                ):
                    continue
                artist, title = row.get("grandparentTitle"), row.get("title")
                key = str(row.get("historyKey") or "")
                duration = int(row.get("duration") or 0) // 1000 or None
            else:
                if row.get("media_type") != "track" or str(row.get("user_id")) != user:
                    continue
                when = int(row.get("started") or row.get("date") or 0)
                artist, title = row.get("grandparent_title"), row.get("title")
                played = (
                    int(row.get("play_duration") or row.get("duration") or 0)
                    if (row.get("play_duration") is not None or row.get("duration") is not None)
                    else None
                )
                key = str(row.get("row_id") or "")
            if when and when < after:
                stop = True
                continue
            if not (after <= when <= now and title and artist):
                continue
            title = text(" ".join(str(title).split())[:220], 220)
            artist = text(" ".join(str(artist).split())[:120], 120)
            if not norm_artist(artist) or not norm_track(title):
                continue
            yield (
                source,
                digest(_event_id(source, artist, title, when, key)),
                when,
                artist,
                title,
                mbid if mbid and MBID.fullmatch(str(mbid)) else "",
                duration,
                played,
            )
        if stop or len(rows) < PAGE:
            return
    raise Review("Verlauf umfasst mehr als 2.000 Meldungen. Kürzeren Rückblick wählen.")


def table(db):
    db.db.execute("""CREATE TABLE IF NOT EXISTS listen24(scope TEXT,source TEXT,id TEXT,at INTEGER,
       artist TEXT,track TEXT,mbid TEXT,duration INTEGER,played INTEGER,PRIMARY KEY(scope,id))""")
    db.db.execute("CREATE INDEX IF NOT EXISTS listen24_at ON listen24(scope,at)")


def build(db, api, ctx, cfg, mode):
    names = accounts(cfg)
    if not names:
        raise Review("Zuerst mindestens ein Hörkonto wählen")
    profiles = db.get("discovery", {})
    key = account_key(db, cfg)
    table(db)
    now = int(time.time())
    cutoff = now - cfg["days"] * 86400
    prior = db.get("listen24.sync", {})
    if prior.get("scope") != key:
        prior = {}
    new = {}
    errors = []
    cursor = prior.get("cursor", {}).copy()
    if mode != "report":
        for name in names:
            start = max(cutoff, now - cfg["history_days"] * 86400)
            if mode != "backfill" and cursor.get(name):
                start = max(start, cursor[name] - 21600)
            if name == "tautulli" and profiles.get(name, {}).get("scope") != cfg[name]:
                raise Review("Nutzer-ID im Tautulli-Profil prüfen")
            if name not in profiles or not SAFE.fullmatch(cfg[name]):
                raise Review("Hörquelle oder Benutzerkennung fehlt")
            try:
                block = list(collect(ctx, name, profiles[name], cfg[name], start, now))
                new.update({x[1]: x for x in block})
                cursor[name] = now
            except (TypeError, KeyError, OSError, RuntimeError, ValueError, AttributeError) as exc:
                errors.append(
                    name + " – " + (str(exc) if isinstance(exc, Review) else "Abruf fehlgeschlagen")
                )
    entries = {
        r[1]: r
        for r in db.db.execute(
            "SELECT source,id,at,artist,track,mbid,duration,played FROM listen24 WHERE scope=? AND at>=? ORDER BY at DESC LIMIT ?",
            (key, cutoff, LIMIT),
        )
    }
    added = len(set(new) - set(entries))
    entries.update(new)
    data = sorted(entries.values(), key=lambda r: -r[2])[:LIMIT]
    raw = [
        RawPlay(
            src,
            artist,
            title,
            datetime.fromtimestamp(at, UTC),
            mbid=mbid,
            duration_s=duration,
            played_s=played,
        )
        for src, _, at, artist, title, mbid, duration, played in data
        if (played is None and not cfg.get("verified_seconds")) or (played is not None and played >= cfg["min_seconds"])
    ]
    groups = merge_plays(raw, cfg["tolerance"], names)
    moment = datetime.fromtimestamp(now, UTC)
    seeds = seed_summary(groups, moment, cfg["half_life"])
    recent = seed_summary(
        [g for g in groups if now - g.primary.ts.timestamp() <= cfg["recent_days"] * 86400],
        moment,
        cfg["half_life"],
    )
    trend = {norm_artist(x["name"]): x["weighted"] for x in recent}
    blocked = {norm_artist(n) for n in cfg["exclude"].split(",") if n.strip()}
    library = None
    if cfg["library_only"] or cfg["blocked_tags"]:
        require_window(ctx)
        muted = set(db.config["protected_tags"]) | {
            int(n) for n in cfg["blocked_tags"].split(",") if n.strip()
        }
        catalogue = api.get("artist")
        library = {norm_artist(x["artistName"]) for x in catalogue}
        blocked.update(norm_artist(x["artistName"]) for x in catalogue if muted & set(x.get("tags") or []))
    chosen = []
    for seed in seeds:
        name = norm_artist(seed["name"])
        if (
            name in blocked
            or seed["plays"] < cfg["min_plays"]
            or (cfg["library_only"] and name not in library)
        ):
            continue
        seed["current"] = round(trend.get(name, 0), 3)
        seed["weighted"] = round(seed["weighted"] + cfg["recent_factor"] * seed["current"], 3)
        chosen.append(seed)
    chosen.sort(key=lambda x: -x["weighted"])
    result = {
        "plays": len(groups),
        "reports": len(raw),
        "added": added,
        "duplicates": len(raw) - len(groups),
        "sources": dict(Counter(p.source for p in raw)),
        "artists": chosen[:50],
        "errors": errors,
        "examples": [
            {
                "artist": g.primary.artist,
                "title": g.primary.track,
                "primary": g.primary.source,
                "sources": sorted(g.sources),
            }
            for g in groups
            if len(g.members) > 1
        ][:8],
        "at": now,
        "limit": len(data) == LIMIT,
        "cursor": cursor,
    }
    if mode in ("sync", "backfill"):
        require_window(ctx)
        with db.db:
            db.db.execute("BEGIN IMMEDIATE")
            db.db.execute("DELETE FROM listen24 WHERE scope<>? OR at<?", (key, cutoff))
            db.db.executemany(
                "INSERT OR IGNORE INTO listen24 VALUES (?,?,?,?,?,?,?,?,?)", ((key, *x) for x in new.values())
            )
            db.db.execute(
                "DELETE FROM listen24 WHERE rowid IN (SELECT rowid FROM listen24 ORDER BY at DESC LIMIT -1 OFFSET ?)",
                (LIMIT,),
            )
            db.put("listen24.sync", dict(scope=key, **result))
    return result
