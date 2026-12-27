"""Metadata browsing, cache and album ranking derived from Tubifarry's proxy
settings and MixedMetadataProxy. See DISCOVERY24.md for changes and provenance.
"""

import re
import time
from collections import Counter, OrderedDict
from itertools import islice

import discovery25_cache as files
import discovery25_proxy as proxy
from music22 import require_window
from music_audio import Review, digest, norm

CATALOGUES = {"deezer": "album", "discogs": "default", "lastfm": "albums"}
FIELDS = ("user_agent", "first_page", "page_size", "storage", "cache_dir", "cache_hours", "priority")
CACHE = "discovery24_meta_"
MEMORY = OrderedDict()


def options(p):
    def number(field, default, lo, hi):
        val = p.get(field, default)
        if type(val) is not int or not lo <= val <= hi:
            raise Review("Metadatenoption außerhalb des Bereichs – " + field)
        return val

    agent = p.get("user_agent", "Books-and-Audio/0.1")
    if not isinstance(agent, str) or not re.fullmatch(
        r"[A-Za-z0-9._-]{1,60}/[0-9][A-Za-z0-9._-]{0,20}", agent
    ):
        raise Review("Client-Kennung als Name/Version eintragen")
    storage = p.get("storage", "off")
    if storage not in ("off", "memory", "nvme"):
        raise Review("Art des Metadatencaches prüfen")
    return {
        "user_agent": agent,
        "first_page": number("first_page", 1, 1, 1000),
        "page_size": number("page_size", 50, 1, 50),
        "storage": storage,
        "cache_dir": files.directory(p.get("cache_dir","")),
        "cache_hours": number("cache_hours", 12, 1, 720),
        "priority": number("priority", 25, 0, 50),
    }


def page(source, cfg, params):
    params = dict(params)
    page = cfg.get("first_page", 1)
    if source == "deezer":
        params["index"] = (page - 1) * params["limit"]
    else:
        params["page"] = page
    return params


def flush(db, source, ctx=None, cfg=None):
    if ctx and cfg and cfg.get("storage")=="nvme" and cfg.get("cache_dir"):
        files.content(ctx,cfg["cache_dir"],source,{})
    db.put(CACHE + source, {})
    for k in list(MEMORY):
        if k[0] == source:
            del MEMORY[k]


def browse(db, source, cfg, ctx, query, limit, mode, period):
    import music_discovery

    if source not in CATALOGUES:
        return music_discovery.feed(source, cfg, ctx, query, limit, mode, period)
    bound = min(limit, cfg.get("page_size", 50))
    storage = cfg.get("storage", "off")
    key = digest([source, query, bound, mode, period, cfg, str(ctx.get("root", ""))])
    now = time.time()
    folder=cfg.get("cache_dir")
    persisted=(files.content(ctx,folder,source) if folder else db.get(CACHE+source,{})) if storage=="nvme" else {}
    record = MEMORY.get((source, key)) if storage == "memory" else persisted.get(key)
    if record and 0 <= now - record["at"] < cfg.get("cache_hours", 12) * 3600:
        return record["rows"]
    rows = list(islice(music_discovery.feed(source, cfg, ctx, query, bound, mode, period), bound))
    record = {"at": now, "rows": rows}
    if storage == "memory":
        MEMORY[source, key] = record
        while len(MEMORY) > 32:
            MEMORY.popitem(last=False)
    if storage == "nvme":
        persisted[key] = record
        # The store serializes dicts using sorted keys. Evict by time, not insertion order.
        limited=dict(sorted(persisted.items(), key=lambda x: -x[1]["at"])[:32])
        if folder:files.content(ctx,folder,source,limited)
        else:db.put(CACHE+source,limited)
    return rows


def compare(db, ctx, p):
    from music_discovery import text
    from music_transfer24 import denied

    name = text(p.get("artist"))
    limit = p.get("limit", 15)
    dynamic = p.get("dynamic") is True
    minimum = p.get("minimum", 1)
    sources = p.get("sources")
    profiles = db.get("discovery", {})
    if (
        p.get("consent") is not True
        or not isinstance(sources, list)
        or not 1 <= len(sources) <= 3
        or not all(isinstance(s, str) and s in CATALOGUES and s in profiles for s in sources)
        or len(set(sources)) != len(sources)
        or type(limit) is not int
        or not 1 <= limit <= 25
        or type(minimum) is not int
        or not 1 <= minimum <= len(sources)
    ):
        raise Review("Quellen, Freigabe und Grenzen des Albumvergleichs prüfen")
    deny = db.get("transfer-settings", {})
    order = sorted(sources, key=lambda s: profiles[s].get("priority", 25))
    notes = []
    groups = {}
    for source in order:
        gap=profiles[source].get("priority",25)-profiles[order[0]].get("priority",25)
        if len(groups)>=minimum and order.index(source)>=minimum and not proxy.allow(db,source,len(groups),gap):
            notes.append(source+" · außerhalb der dynamischen Prioritätsgrenze")
            break
        require_window(ctx)
        started=time.monotonic()
        count=len(groups)
        try:
            rows = browse(db, source, profiles[source], ctx, name, 50, CATALOGUES[source], "overall")
        except (ValueError, TypeError, KeyError, OSError, RuntimeError, AttributeError):
            proxy.update(db,source,time.monotonic()-started,0)
            notes.append(source + " · Quelle nicht verfügbar")
            continue
        for row in rows:
            if denied(row, source, deny) or norm(row["artist"]) != norm(name) or not norm(row["album"]):
                continue
            key = norm(row["album"])
            result = groups.setdefault(key, dict(row, providers=[], refs=[], ambiguous=False))
            result["providers"].append(source)
            result["refs"].append(row["ref"])
        proxy.update(db,source,time.monotonic()-started,len(groups)-count)
    # Multiple releases from one source do not increase the number of votes.
    for row in groups.values():
        votes = Counter(row["providers"])
        row.update(ambiguous=any(n > 1 for n in votes.values()), support=len(votes))
    actual = max(minimum, max((x["support"] - 1 for x in groups.values()), default=1)) if dynamic else minimum
    result = [x for x in groups.values() if x["support"] >= actual]
    result.sort(key=lambda x: (-x["support"], order.index(x["providers"][0]), norm(x["album"])))
    return {"rows": result[:limit], "total": len(result), "sources": order, "notes": notes, "minimum": actual}
