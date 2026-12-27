"""Adapted from Cleanuparr SeekerUnitEvaluator.GetRest, GetFinishedAnimeSeasonsAsync
and the grab-history evaluators. GPL-3.0, attribution in CARE25.md.
"""

from datetime import datetime, timezone
from music_audio import Review, digest
from music_care import safe
from care24_seeker import valid_id, timestamp


def replacements(cfg, kind, state, queue, now):
    """Only act on a vanished, previously observed item if it is still wanted.
    Never treat a completed import or a partial queue response as a failed item.
    """
    if not cfg.get("watch_removed") or not cfg["replace"]:
        state.pop("seen_queue", None)
        return
    old = state.get("seen_queue", {})
    current = {}
    for row in queue:
        target = row.get(kind + "Id") or (row.get(kind) or {}).get("id")
        download = row.get("downloadId")
        if (
            not valid_id(target)
            or not download
            or (cfg.get("category") and row.get("category") != cfg["category"])
        ):
            continue
        if str(download).casefold() in cfg.get("exclude", []):
            continue
        if (
            cfg.get("skip_private", True)
            and row.get("protocol") == "torrent"
            and row.get("isPrivate") is not False
        ):
            continue
        current[str(target)] = dict(at=now, claim=digest(str(download).casefold()))
    for key in old.keys() - current.keys():
        if 0 <= now - old[key]["at"] <= max(cfg["minutes"] * 180, 3600):
            state.setdefault("replacements", {})[key] = now
    state["seen_queue"] = current


def season(api, row, cache, recent, now):
    """Returns (search whole, recently grabbed member, candidate episode ids)."""
    cfg = api.cfg
    series = row.get("seriesId")
    number = row.get("seasonNumber")
    if not valid_id(series) or type(number) is not int or number < 1:
        return False, False, []
    anime = (row.get("series") or {}).get("seriesType") == "anime"
    if not cfg["season"] and not anime:
        return False, False, []
    if not anime and not recent and not cfg.get("miss_rest"):
        return True, False, []
    if series not in cache:
        if len(cache) >= 20:
            return False, False, []
        try:
            episodes = api.call("episode", dict(seriesId=series))
            if not isinstance(episodes, list) or len(episodes) > 2000:
                raise ValueError
            cache[series] = [x for x in episodes if x.get("seriesId", series) == series]
        except (ValueError, TypeError, KeyError, OSError):
            cache[series] = []
    rows = [r for r in cache[series] if r.get("seasonNumber") == number]
    ids = [r.get("id") for r in rows]
    if (
        not rows
        or row["id"] not in ids
        or not all(valid_id(x) for x in ids)
        or len(ids) > 500
    ):
        return False, False, []
    if anime and not all(0 < timestamp(e, "episode") <= now + 86400 for e in rows):
        return False, False, []
    return True, bool(recent.intersection(ids)), sorted(ids)


def resting(state, cfg, key, now):
    missed = state.get("misses", {}).get(key)
    if not cfg.get("miss_rest") or not missed or missed["n"] < 3:
        return 0
    if now - missed["at"] >= cfg["max_rest"] * 3600:
        return 0
    cycles = 1 << min(3, missed["n"] - 3)
    return max(0, cycles + 1 + missed["cycle"] - state.get("cycle", 0))


def outcome(state, key, success, now):
    history = state.setdefault("misses", {})
    if success:
        history.pop(key, None)
    else:
        n = history.get(key, {}).get("n", 0) + 1
        history[key] = dict(n=n, at=now, cycle=state.get("cycle", 0))
    if len(history) > 3000:
        state["misses"] = dict(
            sorted(history.items(), key=lambda x: -x[1]["at"])[:3000]
        )


def register(state, api, goal, command, now):
    if api.cfg.get("miss_rest") and api.kind != "event":
        state.setdefault("commands", {})[goal["key"]] = dict(
            id=command, at=now, targets=goal.get("episodes") or [goal["target"]]
        )


def check_commands(api, state, now):
    """Count only independently confirmed completions. No miss for timeout, API failure or cancellation."""
    if api.cfg["dry"] or not api.cfg.get("miss_rest") or not state.get("commands"):
        return
    commands = {
        key: r for key, r in state["commands"].items() if 0 <= now - r["at"] < 24 * 3600
    }
    state["commands"] = commands
    batch = [(key, r) for key, r in commands.items() if now - r["at"] >= 60][:5]
    if not batch:
        return
    since = min(r["at"] for _, r in batch)
    when = datetime.fromtimestamp(since, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    history = api.call("history/since", dict(date=when, eventType=1))
    if not isinstance(history, list) or len(history) > 5000:
        raise Review("Ladeverlauf vor Suchauswertung prüfen")
    for key, req in batch:
        record = api.call("command/" + str(req["id"]))
        if not isinstance(record, dict) or record.get("id") != req["id"]:
            continue
        status = str(record.get("status", "")).casefold()
        if status in (
            "cancelled",
            "canceled",
            "failed",
            "aborted",
            "terminated",
            "orphaned",
        ):
            del commands[key]
            continue
        if status != "completed":
            continue
        result = str(record.get("result", "successful")).casefold()
        if result not in ("successful", "success"):
            del commands[key]
            continue
        grabbed = False
        for row in history:
            if row.get(api.kind + "Id") not in req["targets"]:
                continue
            if str(row.get("eventType")).casefold() not in ("1", "grabbed"):
                continue
            try:
                at = datetime.fromisoformat(
                    row["date"].replace("Z", "+00:00")
                ).timestamp()
            except (TypeError, ValueError, KeyError):
                raise Review("Zeit der Übernahme unklar") from None
            if at >= req["at"]:
                grabbed = True
                break
        outcome(state, key, grabbed, now)
        del commands[key]


def scores(state, rows, now):
    old = state.get("grade", {})
    trail = state.get("improvements", [])
    for score in rows:
        key = str(score["id"])
        current = {k: score[k] for k in ("score", "profile", "goal")}
        before = old.get(key)
        if (
            before
            and before["profile"] == score["profile"]
            and before["title"] == score["title"]
            and before["score"] != score["score"]
        ):
            trail.insert(0, dict(score, previous=before["score"], at=now))
        old[key] = dict(current, title=safe(score["title"]), at=now)
    state["grade"] = dict(sorted(old.items(), key=lambda p: -p[1]["at"])[:5000])
    state["improvements"] = trail[:250]
