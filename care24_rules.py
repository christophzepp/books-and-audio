"""Queue filters and independent strike windows adapted from Cleanuparr.
Copyright Cleanuparr contributors, GPLv3 (third_party/care/cleanuparr/LICENSE).
Python changes by Books & Audio. All decisions operate on snapshots.
"""

from datetime import datetime
from fnmatch import fnmatchcase
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from music_audio import Review, norm
from third_party.care.cleanuparr.evaluator import blocked, LISTS

APPS = {
    # ArrClient and derived queue/search APIs, including the two different Whisparr models.
    "sonarr": ("v3", "episode", "sonarr"),
    "whisparr2": ("v3", "episode", "sonarr"),
    "sportarr": ("v3", "event", "sonarr"),
    "whisparr3": ("v3", "movie", "radarr"),
    "radarr": ("v3", "movie", "radarr"),
    "readarr": ("v1", "book", "readarr"),
    "chaptarr": ("v1", "book", "readarr"),
    "lidarr": ("v1", "album", "lidarr"),
}
RULE = dict(
    name="Langsam",
    enabled=True,
    kind="speed",
    privacy="any",
    acquisition="any",
    lower=0,
    upper=100,
    threshold=3,
    kib=100,
    minutes=30,
    maxmib=0,
    reset=False,
    minchange=0,
    ignore_alt=False,
)
DEFAULT = dict(
    name="",
    service="sonarr",
    url="",
    link="",
    category="",
    api="auto",
    enabled=False,
    dry=True,
    auto=False,
    minutes=15,
    cron="",
    zone="Europe/Berlin",
    quiet_from=0,
    quiet_to=0,
    download=3,
    failed=3,
    metadata=3,
    exclude=[],
    categories=[],
    tags=[],
    include=[],
    trackers=[],
    skip_private=True,
    monitored_queue=False,
    unassigned=False,
    client_guard="",
    client_filter=False,
    pattern="deny",
    messages=[],
    rules=[],
    mode="off",
    patterns=[],
    queue_limit=10,
    ignore_bad=False,
    cleanup=False,
    reassign=False,
    replace=False,
    watch_removed=False,
    miss_rest=False,
    search=False,
    missing=True,
    cutoff=False,
    format=False,
    force_limit=0,
    minimum_hours=0,
    protect_private_failure=True,
    protect_private_import=True,
    specials=False,
    anime=False,
    season=False,
    available=True,
    delay=0,
    order="oldest",
    cooldown=24,
    recent=0,
    max_rest=168,
    retention=30,
    expiry=48,
    events=["error", "remove", "search"],
)
RANGES = dict(
    force_limit=(0,5),
    minimum_hours=(0,720),
    minutes=(1, 10080),
    quiet_from=(0, 23),
    quiet_to=(0, 23),
    failed=(1, 100),
    download=(1, 100),
    metadata=(1, 100),
    lower=(0, 99),
    upper=(1, 100),
    threshold=(1, 100),
    kib=(1, 1048576),
    maxmib=(0, 10000000),
    minchange=(0, 100),
    queue_limit=(1, 500),
    delay=(0, 365),
    cooldown=(1, 720),
    max_rest=(1, 8760),
    recent=(0, 168),
    retention=(1, 365),
    expiry=(1, 720),
)
CHOICES = dict(
    service=list(APPS),
    api=["auto", "v1", "v3"],
    pattern=["allow", "deny"],
    mode=["off", "allow", "deny", *LISTS],
    order=["oldest", "latest", "title", "random"],
    privacy=["any", "private", "public"],
    acquisition=["any", "new", "upgrade"],
    kind=["stall", "speed"],
)
EVENTS = [
    "force","grabbed","accepted",
    "error",
    "recovered",
    "import",
    "download",
    "metadata",
    "stall",
    "speed",
    "filter",
    "remove",
    "category",
    "search",
    "cycle",
    "uncertain",
]


def parse(data, defaults=DEFAULT):
    if not isinstance(data, dict):
        raise Review("Einstellungen prüfen")
    values = {}
    for key, default in defaults.items():
        v = data.get(key, default)
        if type(v) is not type(default):
            raise Review("Datentyp prüfen · " + key)
        if key in CHOICES and v not in CHOICES[key]:
            raise Review("Auswahl prüfen · " + key)
        if key in RANGES and not RANGES[key][0] <= v <= RANGES[key][1]:
            raise Review("Grenzwert prüfen · " + key)
        if isinstance(v, str) and (
            len(v) > (400 if key in ("url", "link") else 100)
            or not v.isprintable()
            or v != v.strip()
        ):
            raise Review("Ungültiger Text · " + key)
        if key == "rules":
            if len(v) > 15:
                raise Review("Maximal 15 Regeln pro Instanz")
            v = [parse(r, RULE) for r in v]
            if len(set(r["name"].casefold() for r in v)) != len(v):
                raise Review("Regeln eindeutig benennen")
        elif isinstance(v, list):
            if len(v) > 50 or any(
                type(s) is not str
                or not s.strip()
                or not s.isprintable()
                or len(s) > 128
                for s in v
            ):
                raise Review("Liste prüfen · " + key)
            v = sorted(set(s.strip().casefold() for s in v))
        values[key] = v
    if not values["name"]:
        raise Review("Name fehlt")
    if defaults is RULE:
        if values["lower"] >= values["upper"]:
            raise Review("Fortschrittsbereich prüfen")
        return values
    if not values["category"] or values["max_rest"] < values["cooldown"]:
        raise Review("Kategorie und maximale Ruhezeit prüfen")
    if values["mode"] in ("allow", "deny") and not values["patterns"]:
        raise Review("Mindestens ein eigenes Dateimuster angeben")
    if values["client_filter"] and (not values["client_guard"] or values["mode"]=="off"):
        raise Review("Für die Inhaltsprüfung einen Downloadclient und ein Dateimuster auswählen")
    if set(values["events"]) - set(EVENTS):
        raise Review("Ereignisse prüfen")
    try:
        ZoneInfo(values["zone"])
        cron(values["cron"], datetime.now())
    except (ValueError, ZoneInfoNotFoundError, OverflowError):
        raise Review("Zeitzone oder Cron-Ausdruck prüfen") from None
    return values


def cron(expr, when):
    """Five numeric cron fields, wildcard, list, range, step and standard DOM/DOW disjunction."""
    if not expr:
        return True
    parts = expr.split()
    if len(parts) != 5:
        raise ValueError()
    matches = []
    for field, lo, hi, value in zip(
        parts,
        (0, 0, 1, 1, 0),
        (59, 23, 31, 12, 7),
        (when.minute, when.hour, when.day, when.month, when.isoweekday() % 7),
    ):
        hits = set()
        for term in field.split(","):
            m = re.fullmatch(r"(\*|\d{1,2})(?:-(\d{1,2}))?(?:/(\d{1,2}))?", term)
            if not m or (m[1] == "*" and m[2]):
                raise ValueError()
            start = lo if m[1] == "*" else int(m[1])
            end = int(m[2]) if m[2] else hi if m[1] == "*" or m[3] else start
            if not lo <= start <= end <= hi:
                raise ValueError()
            hits.update(range(start, end + 1, int(m[3] or 1)))
        matches.append(value in hits or (hi == 7 and value == 0 and 7 in hits))
    dom, dow = matches[2], matches[4]
    return (
        matches[0]
        and matches[1]
        and matches[3]
        and ((dom and dow) if "*" in (parts[2], parts[4]) else (dom or dow))
    )


def quiet(cfg, now):
    hour = datetime.fromtimestamp(now, ZoneInfo(cfg["zone"])).hour
    start, end = cfg["quiet_from"], cfg["quiet_to"]
    return start <= hour < end if start <= end else hour >= start or hour < end


def due(cfg, last, now):
    if quiet(cfg, now):
        return False
    if not cfg["cron"]:
        return now - last >= cfg["minutes"] * 60
    # Catch a missed minute when the worker polls at a slower cadence, never catch up outside the window.
    for i in range(5):
        stamp = now - now % 60 - 60 * i
        if stamp <= last:
            break
        if not quiet(cfg, stamp) and cron(
            cfg["cron"], datetime.fromtimestamp(stamp, ZoneInfo(cfg["zone"]))
        ):
            return True
    return False


def allow_error(row, cfg):
    lines = [row.get("errorMessage") or ""]
    for group in (row.get("statusMessages") or [])[:25]:
        if isinstance(group, dict):
            lines.append(group.get("title"))
            lines.extend((group.get("messages") or [])[:25])
    hits = any(
        fnmatchcase(str(line)[:512].casefold(), pat)
        for line in lines
        if line
        for pat in cfg["messages"]
    )
    return not cfg["messages"] or hits == (cfg["pattern"] == "allow")


def flagged(name, cfg):
    mode = cfg["mode"]
    if mode == "off":
        return False
    if mode in LISTS:
        return blocked(name, mode)
    return any(fnmatchcase(name.casefold(), pat) for pat in cfg["patterns"]) == (
        mode == "deny"
    )


def matches(rule, row, progress):
    if not rule["enabled"] or not rule["lower"] <= progress < rule["upper"]:
        return False
    privacy, acquisition = rule["privacy"], rule["acquisition"]
    if privacy != "any" and row.get("isPrivate") is not (privacy == "private"):
        return False
    if acquisition != "any" and row.get("isUpgrade") is not (acquisition == "upgrade"):
        return False
    if rule["ignore_alt"] and row.get("alternativeSpeedLimitsEnabled") is not False:
        return False
    return not rule["maxmib"] or row["size"] <= rule["maxmib"] * 1048576


def evaluate(row, item, cfg, previous, now):
    """Independent count per reason. A change to ID, title or output path invalidates all prior votes."""
    if (
        item["identity"] != previous.get("identity")
        or now - previous.get("last", 0) >= cfg["expiry"] * 3600
    ):
        previous = {}
    age = now - previous.get("last", now)
    fresh = not previous or age >= cfg["minutes"] * 60
    tracked = norm(row.get("trackedDownloadState"))
    data = item["data"]
    status = data["status"]
    conditions = {}
    if tracked in ("importfailed", "importfailedpending") and allow_error(row, cfg):
        conditions["import"] = cfg["failed"]
    elif tracked in ("failedpending", "failed") or (
        status == "failed" and tracked not in ("importing", "importblocked")
    ):
        conditions["download"] = cfg["download"]
    if data["trackedDownloadState"] or status in ("downloadingmetadata", "metadl"):
        conditions["metadata"] = cfg["metadata"]
    if flagged(data["title"], cfg):
        conditions["filter"] = 1
    pos = data.get("sizeleft")
    sample = dict(
        identity=item["identity"], last=now, left=pos, votes={}, rules={}, status=status
    )
    progress = None
    if status in ("downloading", "queued") and pos:
        progress = (data["size"] - pos) * 100 / data["size"]
        for rule in cfg["rules"]:
            name = rule["name"]
            if not matches(rule, row, progress):
                continue
            key = rule["kind"] + "/" + name
            prev = previous.get("rules", {}).get(key, {})
            new = dict(start=now, pos=progress)
            if prev and previous.get("status") == status and progress >= prev["pos"]:
                delta = progress - prev["pos"]
                reset = delta > 0 and delta >= rule["minchange"]
                if rule["kind"] == "stall":
                    if not reset:
                        new = prev
                        if now - prev["start"] >= rule["minutes"] * 60:
                            conditions[key] = rule["threshold"]
                elif (
                    age > 0
                    and status == "downloading"
                    and previous["left"] >= pos
                    and previous["left"] - pos < rule["kib"] * 1024 * age
                    and not (reset and rule["reset"])
                ):
                    conditions[key] = rule["threshold"]
            sample["rules"][key] = new
    prior = previous.get("votes", {})
    sample["votes"] = {k: prior.get(k, 0) + int(fresh) for k in conditions}
    if not fresh:
        # Never count manual refreshes as additional observations.
        sample = dict(
            previous,
            votes={
                **{k: v for k, v in prior.items() if "/" in k},
                **{k: prior.get(k, 0) for k in conditions if "/" not in k},
            },
        )
    hits = [k for k, n in conditions.items() if sample["votes"].get(k, 0) >= n]
    # An Arr blocklist can only follow a proven failure. A timeout is a warning, not proof.
    return sample, dict(
        title=data["title"],
        status=status,
        progress=progress,
        hits=hits,
        votes=sample["votes"],
        actionable=any(k in hits for k in ("import", "download")),
    )
