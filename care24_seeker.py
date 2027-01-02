"""SeekerUnitEvaluator and ArrClient command builders adapted from Cleanuparr.
Copyright Cleanuparr contributors, GPLv3, see third_party/care/cleanuparr/LICENSE.
Books & Audio uses fresh wanted lists, an isolated dry-run cycle and bounded work per tick.
"""

from collections import Counter
from datetime import datetime, timezone

from care24_rules import APPS
from care26_events import artwork
from music_audio import Review, digest, norm
from music_care import safe
from music_lidarr import origin, request

ACTIVE = {"downloading", "importing", "importpending", "importblocked"}
TYPES = {
    "movie": ("MoviesSearch", "movieIds"),
    "book": ("BookSearch", "bookIds"),
    "episode": ("EpisodeSearch", "episodeIds"),
    "album": ("AlbumSearch", "albumIds"),
}


def valid_id(i):
    return type(i) is int and 0 < i < 2**63


class Api:
    def __init__(self, cfg, ctx):
        self.cfg = cfg
        self.ctx = ctx
        self.service = cfg["service"]
        api, self.kind, self.base = APPS[self.service]
        self.address = origin(cfg["url"])
        from music_lidarr import bound_secret
        self.key = bound_secret(ctx, cfg['secret'], 'queue', self.service, self.address)
        self._reference = cfg['secret'] if str(cfg['secret']).startswith('ref74:') else None
        self.prefix = "/api/" + (api if cfg["api"] == "auto" else cfg["api"]) + "/"

    def call(self, route, params=None, data=None, method=None):
        if not self.ctx["media_allowed"]():
            raise Review("Medienfenster geschlossen")
        if self._reference:
            from music_lidarr import bound_secret
            if bound_secret(self.ctx, self._reference, 'queue', self.service, self.address) != self.key:
                raise Review('Zugang der Warteschlangenprüfung geändert.')
        if self.cfg["dry"] and (data is not None or method):
            raise Review("Testmodus")
        path = route if route.startswith("/api/") else self.prefix + route
        return request(
            self.address + path,
            params or {},
            {"X-Api-Key": self.key},
            data=data,
            method=method,
        )

    def verify(self):
        info = self.call("system/status")
        app = self.service
        version = str(info.get("version") or "")
        if app.startswith("whisparr"):
            if version.split(".")[0] != app[-1]:
                raise Review("Whisparr-Hauptversion passt nicht zum Profil")
            app = "whisparr"
        if norm(info.get("appName")) != app or not version:
            raise Review("Dienst und Zugriff prüfen")
        return safe(version)

    def queue(self, route, **params):
        extras = {
            "sonarr": dict(includeEpisode="true", includeSeries="true"),
            "radarr": dict(includeMovie="true"),
            "readarr": dict(includeAuthor="true"),
            "lidarr": dict(includeArtist="true"),
        }
        return self.call(
            route, dict(params, **extras[self.base]) if route == "queue" else params
        )

    def wanted(self, kind):
        sport = self.kind == "event"
        if sport and kind != "missing":
            return
        seen, size = set(), None
        for page in range(1, 11):
            obj = self.call(
                "/api/wanted/missing" if sport else "wanted/" + kind,
                dict(page=page, pageSize=100, monitored="true"),
            )
            records = obj["events" if sport else "records"]
            total = obj["totalRecords"]
            if (
                not isinstance(records, list)
                or len(records) > 100
                or type(total) is not int
                or not 0 <= total <= 1000
                or size is not None
                and total != size
                or obj.get("page", page) != page
            ):
                raise Review("Suchliste zu groß oder während der Prüfung geändert")
            size = total
            for row in records:
                if not valid_id(row.get("id")) or row["id"] in seen:
                    raise Review("Instabile Suchliste")
                seen.add(row["id"])
                yield row
            if len(seen) == total:
                return
            if not records or len(seen) > total:
                break
        raise Review("Unvollständige Suchliste")

    def recent(self, now):
        since = self.cfg["recent"]
        if not since:
            return set()
        date = datetime.fromtimestamp(now - since * 3600, timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        items = self.call("history/since", dict(date=date, eventType=1))
        if not isinstance(items, list) or len(items) > 5000:
            raise Review("Ladeverlauf nicht eindeutig")
        return {
            r.get(self.kind + "Id") for r in items if valid_id(r.get(self.kind + "Id"))
        }

    def command(self, goal):
        if self.kind == "event":
            return self.call("/api/search/queue", data={"eventId": goal["target"]})[
                "taskId"
            ]
        if goal.get("season") is not None:
            data = dict(
                name="SeasonSearch",
                seriesId=goal["series"],
                seasonNumber=goal["season"],
            )
        else:
            name, key = TYPES[self.kind]
            data = {"name": name, key: [goal["target"]]}
        return self.call("command", data=data)["id"]

    def remove(self, ident):
        if not valid_id(ident):
            raise Review("Eintrag nicht eindeutig")
        self.call(
            "queue/" + str(ident),
            dict(
                blocklist="true",
                skipRedownload="true",
                removeFromClient="false",
                changeCategory="true" if self.cfg["reassign"] else "false",
            ),
            method="DELETE",
        )


def timestamp(row, kind):
    for k in (
        "airDateUtc",
        "releaseDate",
        "digitalRelease",
        "physicalRelease",
        "inCinemas",
        "eventDate",
        "airDate",
    ):
        if not row.get(k):
            continue
        try:
            date = datetime.fromisoformat(str(row[k]).replace("Z", "+00:00"))
            return (
                date if date.tzinfo else date.replace(tzinfo=timezone.utc)
            ).timestamp()
        except (ValueError, TypeError, OverflowError, OSError):
            continue
    return 0


def eligible(cfg, row, kind, now, queue, recent):
    if row["id"] in queue:
        return "Warteschlange"
    if row["id"] in recent:
        return "Kürzlich geladen"
    if row.get("monitored") is not True or any(
        x.get("monitored") is False
        for x in (row.get(k) or {} for k in ("series", "artist", "author"))
    ):
        return "Nicht überwacht"
    series = row.get("series") or {}
    if kind == "episode":
        if row.get("seasonNumber") == 0 and not cfg["specials"]:
            return "Sonderfolge"
        if series.get("seriesType") == "anime" and not cfg["anime"]:
            return "Anime"
    if kind == "movie" and cfg["available"] and row.get("isAvailable") is not True:
        return "Nicht freigegeben"
    tag_sets = [
        e["tags"]
        for e in [row, series, row.get("artist") or {}, row.get("author") or {}]
        if isinstance(e.get("tags"), list)
    ]
    tags = {str(t).casefold() for ts in tag_sets for t in ts}
    if (
        not tag_sets
        and (cfg["tags"] or cfg["include"])
        or tags.intersection(cfg["tags"])
        or cfg["include"]
        and not tags.intersection(cfg["include"])
    ):
        return "Tags"
    released = timestamp(row, kind)
    if kind=='movie' and cfg['available']:
        which={'released':('digitalRelease','physicalRelease'),'inCinemas':('inCinemas',),'announced':('added',)}.get(row.get('minimumAvailability'),())
        dated=[timestamp({'releaseDate':row[k]},kind) for k in which if row.get(k)]
        if dated:released=min(dated)
    if (not released and cfg["delay"]) or released > now - cfg["delay"] * 86400:
        return "Veröffentlichung"
    return ""


def select(api, rows, state, now):
    cfg = api.cfg
    stage = Counter()
    replacements = state.get("replacements", {})
    if not cfg["search"] and not replacements:
        return [], stage
    if (
        sum(
            not cfg["ignore_bad"]
            or norm(r.get("trackedDownloadState")) not in ("failed", "importfailed")
            for r in rows
        )
        >= cfg["queue_limit"]
    ):
        return [], {"Warteschlange voll": len(rows)}
    queued = set()
    queued_series = set()
    for row in rows:
        key = row.get(api.kind + "Id") or (row.get(api.kind) or {}).get("id")
        if valid_id(key):
            queued.add(key)
            queued_series.add(row.get("seriesId"))
        elif norm(row.get("trackedDownloadState")) in ACTIVE:
            return [], {"Unbekannter laufender Auftrag": 1}
    recent = api.recent(now)
    import care25_seeker
    details={}
    found, items = set(), []
    for source in ("missing", "cutoff","format"):
        if source=="format" and (not cfg.get("format") or not cfg["search"]):continue
        if not replacements and not cfg[source]:
            continue
        from care25_arr import format_rows
        if source=="format":
            import care26_jobs
            with care26_jobs.track("CustomFormatScoreSyncer"):
                entries=format_rows(api,state)
                care25_seeker.scores(state,state['scores'],now)
        else:entries=api.wanted(source)
        for row in entries:
            ident = row["id"]
            if ident in found:
                continue
            found.add(ident)
            stage["Geprüft"] += 1
            replacement = str(ident) in replacements
            if not replacement and (not cfg["search"] or not cfg[source]):
                continue
            reason = eligible(cfg, row, api.kind, now, queued, recent)
            if reason:
                stage[reason] += 1
                continue
            use_season,recent_member,episode_ids=(care25_seeker.season(api,row,details,recent,now) if api.kind=="episode" and not replacement else (False,False,[]))
            if recent_member:
                stage['Staffel kürzlich geladen']+=1
                continue
            if use_season and row["seriesId"] in queued_series:
                stage["Staffel belegt"] += 1
                continue
            key = (
                ("s/%s/%s" % (row["seriesId"], row["seasonNumber"]))
                if use_season
                else str(ident)
            )
            if not replacement and care25_seeker.resting(state,cfg,key,now):
                stage['Suchpause']+=1
                continue
            if cfg.get('miss_rest') and key in state.get('commands',{}):
                stage['Bestätigung ausstehend']+=1
                continue
            if not replacement and state.get("rests", {}).get(key, {}).get("until", 0) > now:
                stage["Ruhezeit"] += 1
                continue
            title = row.get("title") or row.get("name") or "(ohne Titel)"
            if row.get("series"):
                title = (row["series"].get("title") or "") + " · " + title
            if use_season:
                title = (
                    ((row.get("series") or {}).get("title") or "Serie")
                    + " · Staffel "
                    + str(row["seasonNumber"])
                )
            goal = dict(
                poster=artwork(row),
                key=key,
                target=ident,
                title=safe(str(title).replace(api.key, "[entfernt]")),
                source="replace" if replacement else source,
                released=timestamp(row, api.kind),
                series=row.get("seriesId"),
                season=row["seasonNumber"] if use_season else None,
                episodes=episode_ids,
                signature=digest(
                    [
                        ident,
                        row.get("title"),
                        row.get("seriesId"),
                        row.get("foreignAlbumId"),
                        row.get("foreignBookId"),
                        row.get("tvdbId"),
                        row.get("tmdbId"),
                    ]
                ),
            )
            items.append(goal)
    unique = {}
    for goal in items:
        unique.setdefault(goal["key"], goal)
    stage["Verbleibend"] = len(unique)
    order = cfg["order"]

    def rank(g):
        return (
            g["source"] != "replace",
            g["title"].casefold()
            if order == "title"
            else digest([g["key"], state.get("cycle", 0)])
            if order == "random"
            else g["released"] * (-1 if order == "latest" else 1),
            g["key"],
        )

    return sorted(unique.values(), key=rank), stage


def rest(state, cfg, goal, now):
    # SeekerUnitEvaluator.MissesBeforeRest=3, MaxRestCycles=8.
    rests = state.setdefault("rests", {})
    count = rests.get(goal["key"], {}).get("tries", 0) + 1
    hours = min(cfg["max_rest"], cfg["cooldown"] * (1 if cfg.get('miss_rest') else 2 ** min(3, count // 3)))
    rests[goal["key"]] = {"tries": count, "until": now + hours * 3600}
    state.setdefault("replacements", {}).pop(str(goal["target"]), None)
    if len(rests) > 2050:
        state["rests"] = {k: v for k, v in rests.items() if v["until"] > now}
