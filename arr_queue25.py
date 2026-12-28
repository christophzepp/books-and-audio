"""Expose native cleanup observations to arr-mcp via the in-memory service adapter."""

import pgmodules31
import time
from datetime import datetime, timezone
from pathlib import Path

import care24
import music22
from music_audio import digest, norm


def iso(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat()


def read(ctx, cfg):
    chosen = {k: b for k, b in cfg.get("links", {}).items() if b.get("source", "").startswith("queue/")}
    if not chosen or not pgmodules31.present(Path(ctx["root"]) / "music.sqlite"):
        return []
    rows = []
    with music22.database(ctx, write=False) as db:
        db.db.execute("BEGIN")
        profiles = db.get(care24.PROFILES, {})
        log = db.get(care24.LOG, [])
        clients = db.get("clients", {})
        for kind, b in chosen.items():
            p = profiles.get(b["source"][6:])
            if not p or not p.get("enabled") or p.get("service") != kind or digest(p) != b["signature"]:
                continue
            state = db.get(care24.key(p), {})
            last = state.get("last") or 0
            info = dict(
                service=kind,
                dry=p["dry"],
                counts=state.get("counts", {}),
                confirmed=last,
                pending=bool(state.get("pending")),
                error=bool(state.get("error")),
                awaiting=len(state.get("replacements", {})),
                automatic=bool(p.get("auto")),
                cleanup=p.get("cleanup"),
                replacement=p.get("replace"),
                category=p.get("category", ""),
                thresholds={k: p.get(k) for k in ("failed", "download", "metadata")},
            )
            info["issues"] = [
                {k: v.get(k) for k in ("title", "status", "hits", "votes", "claim", "actionable")}
                for v in state.get("result", {}).get("queue", [])[:100]
            ]
            info["events"] = [
                {k: v.get(k) for k in ("at", "event", "level", "dry", "title", "reason")}
                for v in reversed(log)
                if v.get("profile") == p["id"]
                and v.get("epoch") == p.get("epoch")
                and time.time() - v["at"] < p["retention"] * 86400
            ][:250]
            name = p.get("client_guard")
            c = clients.get(name)
            if c and c.get("kind") in ("qbittorrent", "transmission", "deluge") and c.get("url"):
                rules = db.get("care.seed", {}).get(digest([c, name]), [])
                if rules:
                    info["seeding"] = dict(client=name, url=c["url"], kind=c["kind"], rules=rules)
            rows.append(info)
    return rows


def project(rows, args, tool):
    """Match the supplied filters, including the selected profile and time window."""
    data = []
    start = int(args.get("offset", 0))
    end = start + min(100, int(args.get("limit", 30)))
    service = args.get("service")
    title = norm(str(args.get("query") or args.get("title") or ""))
    for profile in rows:
        kind = profile["service"]
        if service not in (None, kind, "all", "cleanuparr") or args.get("instance") not in (None, kind):
            continue
        if args.get("kind") not in (
            None,
            dict(lidarr="artist", sonarr="series", radarr="movie", readarr="book").get(kind),
        ):
            continue
        if args.get("category") and profile["category"] not in args["category"]:
            continue
        result = {k: v for k, v in profile.items() if k not in ("issues", "events", "seeding")}
        if tool in ("get_queue", "diagnose_media"):

            def matches(i):
                if title and title not in norm(i.get("title") or ""):
                    return False
                if (
                    not str(i.get("status") or "")
                    .casefold()
                    .startswith(str(args.get("status", "")).casefold())
                ):
                    return False
                if "struck" in args and args["struck"] != any(i.get("votes", {}).values()):
                    return False
                return not any(k in args for k in ("due_within_days", "over_limit", "unmatched"))

            issues = [
                {k: v for k, v in item.items() if k != "claim"} for item in profile["issues"] if matches(item)
            ]
            result.update(issues=issues[start:end], total=len(issues))
        if tool in ("get_history", "diagnose_media"):
            if args.get("source") == "webhooks" or args.get("id"):
                continue
            since = 0
            if args.get("since"):
                try:
                    since = datetime.fromisoformat(args["since"]).timestamp()
                except (TypeError, ValueError):
                    continue
            events = [
                e
                for e in profile["events"]
                if e["at"] >= since
                and (not title or title in norm(e["title"] or ""))
                and (not args.get("event_type") or args["event_type"] == e["event"])
            ]
            result.update(events=events[start:end], eventCount=len(events))
        data.append(result)
    return data
