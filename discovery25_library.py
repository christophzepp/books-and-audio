"""Powarr library policy and play history. Adapted from services/plex_sync.py,
integrations/tautulli.py and services/deletion_preview.py at fd876703.

Use profile-bound snapshots and fail closed on partial responses. These functions
never delete or change playback. Selection is distinct from approval.
"""

import re
import time
from pathlib import PurePosixPath

import music_care as care
from music22 import require_window
from music_audio import Review, digest
from music_lidarr import origin, request

POLICY = "sections25"
STATS = "receipt25"
DEFAULT = {
    "excluded": False,
    "minimum": 0,
    "primary": "",
    "history": False,
    "others": 30,
    "started": 90,
    "lower": 1,
    "upper": 95,
    "protect_torrents": False,
    "torrent_paths": "",
    "auto_reason": False,
    "pending_advice": False,
    "explain_model": "",
}
RANGES = {"minimum": (0, 100), "lower": (0, 99), "upper": (1, 100), "others": (1, 3650), "started": (1, 3650)}


def translations(spec):
    if not isinstance(spec, str) or len(spec) > 2048:
        raise Review("Torrent-Pfade prüfen")
    if not spec:
        return {}
    mapping = {}
    for pair in spec.split(";"):
        parts = pair.split("=>")
        if len(parts) != 2 or not all(v.strip().isprintable() for v in parts):
            raise Review("Torrent-Zuordnung als /client => /bibliothek angeben")
        src, dest = (PurePosixPath(part.strip()) for part in parts)
        if src in mapping or any(
            not v.is_absolute() or v.root != "/" or ".." in v.parts or len(v.parts) < 2 for v in (src, dest)
        ):
            raise Review("Eindeutige absolute Unterordner für Torrent-Zuordnung wählen")
        mapping[src] = dest
    return mapping


def settings(p):
    cfg = {k: p.get(k, default) for k, default in DEFAULT.items()}
    for k, v in cfg.items():
        if type(v) != type(DEFAULT[k]) or k in RANGES and not RANGES[k][0] <= v <= RANGES[k][1]:
            raise Review("Bereichsprofil prüfen · " + k)
    if cfg["lower"] >= cfg["upper"] or len(cfg["primary"]) > 90 or not cfg["primary"].isprintable():
        raise Review("Hauptkonto und Prozentsätze prüfen")
    if cfg["explain_model"] == "off" and (cfg["pending_advice"] or cfg["auto_reason"]):
        raise Review("Automatische KI-Hinweise zuerst für diese Bibliothek ausschalten")
    translations(cfg["torrent_paths"])
    return cfg


def sections(ctx, service):
    cfg, rev = care._profile(ctx, service)
    require_window(ctx)
    if service == "jellyfin":
        if cfg["scope"] in cfg["users"]:
            raise Review("Konto ist geschützt")
        views = care.api(cfg, service, "/Users/" + cfg["scope"] + "/Views")["Items"]
        items = [{"id": str(item["Id"]), "title": care.safe(item["Name"])} for item in views]
    elif service == "plex":
        views = care.api(cfg, service, "/library/sections")["MediaContainer"]["Directory"]
        items = [{"id": str(item["key"]), "title": care.safe(item["title"])} for item in views]
    else:
        raise Review("Medienserver prüfen")
    if (
        len(items) > 200
        or len({r["id"] for r in items}) != len(items)
        or any(not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", r["id"]) for r in items)
    ):
        raise Review("Bibliothekskennung prüfen")
    return {"sections": items, "revision": rev}


def source(db, ctx, p, auth=False):
    svc, kind = p.get("service"), p.get("kind")
    from discovery23_index import scope_of

    cfg, rev = scope_of(ctx, svc, kind)
    ident = p.get("section", "")
    if ident:
        if not isinstance(ident, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", ident):
            raise Review("Bibliothekskennung prüfen")
        if auth and ident not in {i["id"] for i in sections(ctx, svc)["sections"]}:
            raise Review("Unbekannte Bibliothek")
    elif svc == "plex":
        ident = cfg["scope"]
    return digest([svc, kind, ident, rev]), ident, rev


def bind(db, cfg):
    import music_clients

    providers = db.get("clients", {})
    links = {name: profile for name, profile in providers.items() if profile["kind"] in music_clients.TORRENT}
    history = db.get("discovery", {}).get("tautulli")
    return digest([history if cfg["history"] else None, links if cfg["protect_torrents"] else None])


def summary(db, ctx, p):
    key, section, _rev = source(db, ctx, p)
    profile = db.get(POLICY + key, {})
    cfg = DEFAULT | profile.get("config", {})
    binding = bind(db, cfg)
    return {
        "config": cfg,
        "revision": digest([profile, key, binding]),
        "changed": bool(profile and profile["scope"] != binding),
        "section": section,
        "service": p["service"],
        "kind": p["kind"],
    }


def model_options(ctx, kind):
    import ai22
    from discovery24_cleanup import LEAVES

    return ai22.explanation_routes(ctx, LEAVES.get(kind, ("",))[0])


def save(db, ctx, p):
    key, _, _ = source(db, ctx, p, True)
    cur = summary(db, ctx, p)
    if cur["revision"] != p.get("revision") or p.get("confirm") is not True:
        raise Review("Bibliotheksprofil erneut laden")
    cfg = settings(p.get("config", {}))
    if cfg["explain_model"] not in ("", "off") and cfg["explain_model"] not in model_options(ctx, p["kind"]):
        raise Review("KI-Modell nicht mehr freigegeben. Bibliotheksprofil neu laden.")
    if cfg["history"] and (p["service"] != "plex" or not db.get("discovery", {}).get("tautulli")):
        raise Review("Für Plex zuerst Tautulli als Musikquelle einrichten")
    if cfg["protect_torrents"]:
        import music_clients

        if not any(row["kind"] in music_clients.TORRENT for row in db.get("clients", {}).values()):
            raise Review("Zuerst einen Torrent-Client einrichten")
    db.put(POLICY + key, {"config": cfg, "scope": bind(db, cfg)})
    return summary(db, ctx, p)


def past(db, ctx, cfg):
    profile = db.get("discovery", {}).get("tautulli")
    if not profile:
        raise Review("Tautulli-Profil fehlt")
    after = int(time.time()) - 86400 * max(cfg["others"], cfg["started"])
    token = ctx["unseal"](profile["secret"])
    params = {"apikey": token, "cmd": "get_history", "after": after, "length": 500}
    endpoint = origin(profile["url"]) + "/api/v2"
    for pos in range(0, 10000, 500):
        require_window(ctx)
        reply = request(endpoint, dict(params, start=pos), {"Accept": "application/json"})["response"]
        page = reply["data"]
        rows = page["data"]
        if reply.get("result") != "success" or not isinstance(rows, list) or len(rows) > 500:
            raise Review("Unvollständige Wiedergabehistorie")
        total = page.get("recordsFiltered")
        if total is not None and (
            type(total) is not int or total < pos + len(rows) or total > pos + len(rows) and len(rows) < 500
        ):
            raise Review("Wiedergabehistorie hat sich geändert")
        yield from rows
        if len(rows) < 500 or total == pos + len(rows):
            return
    raise Review("Wiedergabehistorie zu groß. Kürzeren Zeitraum auswählen.")


def protection(history, cfg, now):
    primary = cfg["primary"].strip().casefold()
    most = {}
    excluded = set()
    families = {}
    for h in history:
        name = (h.get("friendly_name") or h.get("user") or "").strip().casefold()
        stamp = int(h["date"])
        key = str(h.get("rating_key") or "")
        if not key or stamp < 1:
            raise Review("Unvollständiger Wiedergabebeleg")
        if stamp >= now - 86400 * cfg["others"] and not (primary and primary == name):
            excluded.add(key)
        if stamp >= now - 86400 * cfg["started"]:
            pct = float(h["percent_complete"])
            if not 0 <= pct <= 100:
                raise Review("Ungültiger Wiedergabestand")
            most[key] = max(most.get(key, 0), pct)
        parent = h.get("grandparent_rating_key")
        if parent:
            families[str(parent)] = max(stamp, families.get(str(parent), 0))
    excluded.update(k for k, pct in most.items() if cfg["lower"] <= pct < cfg["upper"])
    return excluded, families


def torrents(db, ctx, cfg):
    if not cfg["protect_torrents"]:
        return set()
    import music_clients

    mapping = translations(cfg.get("torrent_paths", ""))
    paths = set()
    total = 0
    for client in db.get("clients", {}).values():
        if client["kind"] not in music_clients.TORRENT:
            continue
        total += 1
        require_window(ctx)
        rows = music_clients.inspect(client, ctx)
        if not isinstance(rows, list) or len(rows) >= 500:
            raise Review("Keine eindeutige Torrent-Liste")
        for r in rows:
            path = PurePosixPath(r.get("path") or "")
            if not path.is_absolute() or path == PurePosixPath("/") or ".." in path.parts:
                raise Review("Torrent-Pfad unklar")
            paths.add(path)
            # Never weaken protection on the original path. Overlapping aliases
            # protect all possible translations, including entire subtrees.
            for src, dest in mapping.items():
                if path.is_relative_to(src):
                    paths.add(dest / path.relative_to(src))
                elif src.is_relative_to(path):
                    paths.add(dest)
    if not total:
        raise Review("Keine Torrent-Profile aktiv")
    return paths


def assess(db, ctx, p):
    current = summary(db, ctx, p)
    cfg = current["config"]
    if current["changed"] or cfg["excluded"]:
        raise Review("Bibliotheksprofil geschützt oder geändert")
    skipped, families = protection(past(db, ctx, cfg), cfg, time.time()) if cfg["history"] else (set(), {})
    paths = torrents(db, ctx, cfg)
    return current, skipped, families, paths


def held(files, paths):
    if not paths:
        return False
    for item in files:
        name = item.get("file") or item.get("Path") or ""
        path = PurePosixPath(name)
        if not path.is_absolute():
            return True
        if any(
            path.is_relative_to(t)
            or t.name.casefold() == path.name.casefold()
            or t.name.casefold() == path.parent.name.casefold()
            for t in paths
        ):
            return True
    return False


def ignored(ctx, service, kind):
    from discovery23_index import schema

    with care.database(ctx) as sql:
        schema(sql)
        return {
            r[0]
            for r in sql.execute(
                "SELECT id FROM mark23 WHERE service=? AND kind=? AND "
                "(action IN ('keep', 'ignore') OR (action='later' AND until>?))",
                (service, kind, int(time.time())),
            )
        }


def link(db, item):
    return "section-link:" + digest([item["scope"], item["proof"]["stamp"], item["id"], item["rev"]])


def account(db, report):
    day = time.strftime("%Y-%m-%d", time.gmtime(report["at"]))
    scoped = STATS + report["scope"]
    saved = db.get(scoped)
    if not saved:
        saved = {"bytes": 0, "count": 0, "daily": {}}
        for entry in db.get("disposal24log", []):
            if entry["scope"] == report["scope"] and entry["status"] == "Bestätigt":
                credit(saved, entry, time.strftime("%Y-%m-%d", time.gmtime(entry["at"])))
    credit(saved, report, day)
    saved["daily"] = dict(sorted(saved["daily"].items())[-1095:])
    db.put(scoped, saved)


def credit(data, item, day):
    data["bytes"] += item["size"]
    data["count"] += 1
    data["daily"][day] = data["daily"].get(day, 0) + item["size"]


def handle(db, ctx, action, p):
    if action == "sections":
        return sections(ctx, p["service"])
    if action in ("profile", "save"):
        result = save(db, ctx, p) if action == "save" else summary(db, ctx, p)
        return dict(result, explain_models=model_options(ctx, p["kind"]))
    raise Review("Bibliotheksfunktion unbekannt")
