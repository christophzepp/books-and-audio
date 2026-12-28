"""Scoped torrent content, dead torrent and completed-download checks.
Adapted from Cleanuparr DeadTorrentService, QBitServiceCB/DC and QBitSeedingRule
(GPLv3, see third_party/care/cleanuparr/LICENSE). Source removal requires a fresh, explicit approval.
"""

from collections import Counter
import json
from pathlib import Path
import re
import time
from pathlib import PurePosixPath

from ai22 import _clean
import care23
import care23_clients
import care24_rpc as rpc
import care25_client
import imports25_seeding as cleaner
import care23_seeding as seed
from care24_rules import DEFAULT as ARR_DEFAULT, parse, due, quiet, flagged
from music_audio import Review, digest
from music_lidarr import origin

STORE = "care24.clients"
DEFAULT = dict(
    enabled=False,
    minutes=30,
    cron="",
    zone="Europe/Berlin",
    quiet_from=0,
    quiet_to=0,
    link="",
    dry=True,
    categories=[],
    exclude=[],
    tags=[],
    trackers=[],
    skip_private=True,
    dead=False,
    ignore_seeders=False,
    dead_strikes=3,
    tag="dead",
    target="",
    mode="off",
    patterns=[],
    auto_tag=False,
    auto_skip=False,
    completed=False,
    auto_pause=False,
    unlinked=False,
    unlink_mode="tag",
    unlinked_target="unlinked",
    ignored_roots=[],
    stale_minutes=0,
    slow_kib=0,
    ignore_alt=True,
    auto_detach=False,
    auto_reassign=False,
    seed_tag="",
    cleaner_seed=False,
    seed_remove=False,
    seed_wait=60,
    purge_completed=False,
    purge_private=False,
    purge_slow=False,
    purge_stall=False,
    purge_match=False,
    purge_failed=False,
    purge_import=False,
    file_minutes=0,
    sync_list=False,
    notify=True,
)
ACTIVE = ("uploading", "stalledUP", "forcedUP")
LOADING = ("downloading", "stalledDL", "forcedDL", "metaDL", "forcedMetaDL", "queuedDL")
FINISHED = ("Zielverhältnis und Mindestzeit erreicht", "Maximale Seeddauer erreicht")


def validate(name, cfg, raw):
    if not isinstance(raw, dict) or set(raw) != set(DEFAULT):
        raise Review("Client-Einstellungen unvollständig")
    for k, v in raw.items():
        if type(v) is not type(DEFAULT[k]):
            raise Review("Einstellungen prüfen · " + k)
    result = dict(raw)
    cleaner.validate(cfg, result)
    arr = parse(
        dict(
            {k: v for k, v in raw.items() if k in ARR_DEFAULT},
            name=name,
            category=cfg["category"],
        )
    )
    for k in set(arr) & set(raw):
        result[k] = arr[k]
    if result["link"]:
        result["link"] = origin(result["link"])
    for k in ("tag", "target", "unlinked_target","seed_tag"):
        if result[k] and not re.fullmatch(r"[\w .-]{1,60}", result[k]):
            raise Review("Zielname prüfen")
    if not 0<=raw["file_minutes"]<=10080 or not 0 <= raw["stale_minutes"] <= 10080 or not 0 <= raw["slow_kib"] <= 1048576:
        raise Review("Zulässige Dauer und Geschwindigkeit prüfen")
    if raw["unlink_mode"] not in ("tag", "category") or (
        raw["unlinked"] and not raw["unlinked_target"]
    ):
        raise Review("Ziel für fehlende Hardlinks prüfen")
    if len(raw["ignored_roots"]) > 30 or any(
        type(v) is not str
        or not v
        or len(v) > 128
        or not v.isprintable()
        or "/" in v
        or chr(92) in v
        or v in (".", "..")
        for v in raw["ignored_roots"]
    ):
        raise Review("Nur einzelne Eingangsordner ausschließen")
    if raw["unlinked"] and (
        raw["unlink_mode"] == "tag"
        and cfg["kind"] not in ("qbittorrent", "transmission", "rtorrent")
        or raw["unlink_mode"] == "category"
        and cfg["kind"] not in ("qbittorrent", "deluge", "utorrent")
    ):
        raise Review("Der gewählte Client unterstützt diesen Verweis nicht")
    if raw["auto_detach"] and not raw["completed"]:
        raise Review("Vor automatischer Trennung die Seedprüfung aktivieren")
    if raw["sync_list"] and (
        cfg["kind"] != "qbittorrent"
        or raw["mode"] not in ("deny", "blacklist", "blacklist_permissive")
    ):
        raise Review("Zur Übertragung eine Sperrliste für qBittorrent auswählen")
    if not 1 <= raw["dead_strikes"] <= 100:
        raise Review("Treffergrenze von 1 bis 100 wählen")
    if result["auto_tag"] and not result["tag"]:
        raise Review("Tag fehlt")
    if result["auto_skip"] and (
        result["mode"] in ("off", "allow") or result["mode"].startswith("whitelist")
    ):
        raise Review("Automatisches Abwählen nur mit expliziter Sperrliste")
    return result


def profile(db, name):
    cfg = db.get("clients", {}).get(name)
    if not cfg or cfg["kind"] not in rpc.SUPPORTED or not cfg["category"]:
        raise Review("Torrent-Profil mit Kategorie erforderlich")
    prefix = digest([name, cfg])
    options = DEFAULT | db.get(STORE, {}).get(prefix, {})
    seedrules = db.get("care.seed", {}).get(digest([cfg, name]), [])
    return (
        cfg,
        prefix,
        options,
        seedrules,
        digest([prefix, options, seedrules, db.get("care.rules", care23.RULES),db.get("care25.clients."+prefix,{})]),
    )


def tracker_match(row,rules):
    """Evaluate every advertised tracker, preserving precedence and ambiguity checks."""
    domains=row.get('all_trackers',[])
    if not domains or not row.get('completeTrackers'):return seed.match(row,rules)
    selected=[]
    for rule in rules:
        masks=rule.get('trackerPatterns')
        if not masks or any(h.casefold()==mask.casefold().lstrip('.') or h.casefold().endswith('.'+mask.casefold().lstrip('.')) for h in domains for mask in masks):
            selected.append(dict(rule,trackerPatterns=[]))
    result=seed.match(row,selected)
    if not result:return None
    return next(rule for rule in rules if dict(rule,trackerPatterns=[])==result)

def health(session, row, previous, opts, now):
    """Only explicit tracker failure or a proven absence of seeders can raise a strike."""
    if row.get("state") not in LOADING or row.get("finished") or not opts["dead"]:
        return 0
    age = now - (row.get("added") or now)
    if age < 3600 or (row.get("linked") or 0) > 0:
        return 0
    bad = False
    if isinstance(session, rpc.Client):
        hits = row.get("failure") or []
        bad = bool(hits) and all(
            any(
                s in str(t).casefold()
                for s in (
                    "unregistered torrent",
                    "torrent not registered",
                    "torrent not found",
                    "unknown torrent",
                )
            )
            for t in hits
        )
    elif opts["ignore_seeders"] or (row.get("seeders") or 0) > 0:
        raw = session.fetch("/api/v2/torrents/trackers", params={"hash": row["id"]})
        if not isinstance(raw, list) or len(raw) > 250:
            return 0
        trackers = [
            t
            for t in raw
            if str(t.get("url", "")).startswith(("http://", "https://", "udp://"))
        ]
        bad = bool(trackers) and all(
            t.get("status") == 4
            and any(
                s in str(t.get("msg", "")).casefold()
                for s in (
                    "unregistered torrent",
                    "torrent not registered",
                    "torrent not found",
                    "unknown torrent",
                )
            )
            for t in trackers
        )
    if not bad and (opts["ignore_seeders"] or row.get("seeders") != 0):
        return 0
    if row.get("received") is not None and row.get("received") != previous.get(
        "received", row["received"]
    ):
        return 0
    return previous.get("count", 0) + int(
        not previous or now - previous.get("at", now) >= opts["minutes"] * 60
    )


def links(ctx, cfg, item, opts,mapping=None):
    """Unlinked checks refer only to real regular files inside the mapped, read-only download mount."""
    import care23_cross

    path = care25_client.mapped(item["path"],cfg,mapping or {})
    if path.parts[0].casefold() in {v.casefold() for v in opts["ignored_roots"]}:
        raise Review("Ausgeschlossener Ordner")
    proof = []
    owners, partial, _ = care23_cross._physical(ctx, {path: [0]}, proof)
    if (
        partial
        or not proof
        or any(not i or count < 1 for _, _, i, _, _, count in proof)
    ):
        raise Review("Dateien oder Verknüpfungen nicht vollständig prüfbar")
    if owners or any(count > 1 for *_, count in proof):
        return None
    return digest(sorted(proof))


def alternative(session, cfg):
    if cfg["kind"] == "qbittorrent":
        return (
            session.fetch("/api/v2/transfer/speedLimitsMode", raw=True).strip() != b"0"
        )
    if cfg["kind"] == "transmission":
        return session.transmission("session-get").get("alt-speed-enabled") is not False
    return False


def manifest(session, row, options):
    parts = (
        session.files(row["id"])
        if isinstance(session, rpc.Client)
        else care23_clients.files(session, "qbittorrent", row["id"])
    )
    if (
        not parts
        or any(
            not isinstance(f.get("name"), str)
            or not f.get("name")
            or type(f.get("index")) is not int
            or f["index"] < 0
            or type(f.get("priority")) is not int
            for f in parts
        )
        or len({f["index"] for f in parts}) != len(parts)
    ):
        raise Review("Dateiliste mehrdeutig")
    active = [f for f in parts if f["priority"] > 0]
    blocked = []
    for f in active:
        name = PurePosixPath(f["name"].replace("\\", "/")).name
        if flagged(name, options):
            blocked.append(f)
    # No blanket deselection. Never deselect content already present or known music/cover extensions.
    can_skip = (
        0 < len(blocked) < len(active)
        and len(blocked) <= 64
        and all(
            f.get("progress") == 0 and not f["name"].casefold().endswith(care23.AUDIO)
            for f in blocked
        )
    )
    return dict(
        count=len(parts),
        active=len(active),
        hits=len(blocked),
        names=[_clean(f["name"])[:180] for f in blocked[:20]],
        skip=sorted(f["index"] for f in blocked) if can_skip else [],
        signature=digest(
            [(f["index"], f["name"], f["priority"], f.get("size")) for f in parts]
        ),
    )


def preferences(session):
    pref = session.fetch("/api/v2/app/preferences")
    names = pref.get("excluded_file_names")
    if type(names) is not str or len(names) > 131072:
        raise Review("Ausgeschlossene Dateinamen nicht lesbar")
    return names


def blacklist(session, options):
    # Cleanuparr BlacklistSynchronizer. Union protects local patterns during repeated synchronisation.
    before = preferences(session)
    if options["mode"] == "deny":
        extra = options["patterns"]
    elif options["mode"] in ("blacklist", "blacklist_permissive"):
        from third_party.care.cleanuparr import evaluator

        extra = (
            Path(evaluator.__file__)
            .with_name(options["mode"])
            .read_text(encoding="utf-8-sig")
            .splitlines()
        )
    else:
        raise Review("Sperrliste auswählen")
    present = {s.casefold() for s in before.splitlines()}
    additions = []
    for raw in extra:
        word = raw.strip()
        if word and word.casefold() not in present:
            additions.append(word)
            present.add(word.casefold())
    return before, additions


def mutation(session, action):
    if action["op"] == "sync_list":
        before = preferences(session)
        if digest(before) != action["expected"]:
            raise Review("Client-Sperrliste wurde zwischenzeitlich geändert")
        after = (
            before
            + ("\n" if before and not before.endswith("\n") else "")
            + "\n".join(action["add"])
        )
        payload = json.dumps(dict(excluded_file_names=after))
        session.fetch("/api/v2/app/setPreferences", data={"json": payload}, raw=True)
        if preferences(session).splitlines() != after.splitlines():
            raise Review("Sperrliste nach Übertragung nicht bestätigt")
        return
    ident = action["hash"]
    if not re.fullmatch("[a-fA-F0-9]{40}", ident):
        raise Review("Ungültige Torrent-Kennung")
    if isinstance(session, rpc.Client):
        return session.issue(action)
    op = action["op"]
    if op == "pause":
        seed._pause(session, "qbittorrent", ident)
        return
    if op == "tag":
        route, data = "addTags", dict(hashes=ident, tags=action["target"])
    elif op == "category":
        if action["target"] not in session.fetch("/api/v2/torrents/categories"):
            raise Review("Zielkategorie zuerst im Client konfigurieren")
        route, data = "setCategory", dict(hashes=ident, category=action["target"])
    elif op == "skip":
        route, data = (
            "filePrio",
            dict(hash=ident, id="|".join(map(str, action["indices"])), priority=0),
        )
    elif op in ("detach","purge"):
        route, data = "delete", dict(hashes=ident, deleteFiles="true" if op=="purge" else "false")
    else:
        raise Review("Aktion nicht unterstützt")
    if session.fetch("/api/v2/torrents/" + route, raw=True, data=data).strip() not in (
        b"",
        b"Ok.",
    ):
        raise Review("Client-Bestätigung unklar")


def review(db, ctx, name, operation, p, now):
    cfg, prefix, options, seedrules, revision = profile(db, name)
    if care25_client.paused(db,name):raise Review("Client in der Bereinigung pausiert")
    if p.get("revision") != revision:
        raise Review("Regeln oder Profil geändert")
    if (
        not options["enabled"]
        or not ctx["media_allowed"]()
        or quiet(options, now)
        or db.pending()
    ):
        raise Review("Erst im freien Medienfenster bei aktiver Prüfung möglich")
    slot = STORE + "." + prefix + (".test" if options["dry"] else ".live")
    state = db.get(slot, {})
    if state.get("pending"):
        raise Review("Vorherigen Befehl im Client kontrollieren und quittieren")
    prev = state.get("votes", {}) if state.get("revision") == revision else {}
    prefs = db.get("care.rules", care23.RULES)
    filters = dict(
        prefs,
        hashes=prefs["hashes"] + options["exclude"],
        tags=prefs["tags"] + options["tags"],
        trackers=prefs["trackers"] + options["trackers"],
        private=prefs["private"] or options["skip_private"],
    )
    cats = options["categories"] or [cfg["category"].casefold()]
    mapping=db.get("care25.clients."+prefix,{})

    def assess(items, session):
        import care24_lazy

        reserved = care24_lazy.reservations(db, ctx)
        alt = bool(
            options["stale_minutes"]
            and options["slow_kib"]
            and options["ignore_alt"]
            and alternative(session, cfg)
        )
        counts = Counter(r["id"].casefold() for r in items)
        paths = Counter(str(r.get("path")).rstrip("/").casefold() for r in items)
        eligible = [
            r
            for r in items
            if r["category"].casefold() in cats
            and r["id"].casefold() not in reserved
            and r.get("path")
            and re.fullmatch("[a-fA-F0-9]{40}", r["id"])
            and counts[r["id"].casefold()] == 1
            and paths[r["path"].rstrip("/").casefold()] == 1
            and not care23.muted(
                dict(r, downloadId=r["id"], isPrivate=r.get("private")), filters
            )
        ]
        eligible.sort(key=lambda r: r["id"])
        # Bound tracker and manifest lookups. Rotate fairly, preserving votes for other rows.
        cursor = (
            p.get("cursor", state.get("cursor", ""))
            if operation == "apply"
            else state.get("cursor", "")
        )
        offset = next((i for i, r in enumerate(eligible) if r["id"] > cursor), 0)
        batch = eligible[offset : offset + 5]
        actions, automatic, result = {}, [], []
        lidarr_queue = {}
        pending_seed = state.get("seed_hold", {}) if state.get("revision") == revision else {}
        if options["sync_list"]:
            before, add = blacklist(session, options)
            if add:
                token = digest([revision, before, add])
                title = "qBittorrent · " + str(len(add)) + " zusätzliche Dateimuster"
                result.append(
                    dict(
                        name=title,
                        state="Sperrliste",
                        category="Alle Kategorien",
                        actions={"sync_list": token},
                    )
                )
                actions[token] = dict(
                    op="sync_list",
                    expected=digest(before),
                    add=add,
                    title=title,
                    reason="blacklist",
                )
                if token not in state.get("acted", {}):
                    automatic.append(token)
        votes = {
            k: v
            for k, v in prev.items()
            if 0 <= now - v["at"] <= max(86400, 60 * options["minutes"] * len(eligible))
        }
        movement = {
            k: v
            for k, v in state.get("movement", {}).items()
            if 0 <= now - v["at"] < 8 * 86400
        }
        import music_blocks32
        locally_blocked = music_blocks32.downloads(db)
        for item in batch:
            if not ctx["media_allowed"]():
                raise Review("Medienfenster geschlossen")
            ident = item["id"]
            if digest(str(ident).casefold()) in locally_blocked:
                continue
            need_trackers=bool(filters['trackers'] or options['completed'] and any(rule.get('trackerPatterns') for rule in seedrules))
            if isinstance(session, rpc.Client):
                session.enrich(item,need_trackers)
            elif need_trackers:
                details=session.fetch("/api/v2/torrents/trackers",params={"hash":ident})
                if not isinstance(details,list) or len(details)>250:raise Review("Trackerangaben unklar")
                hosts=rpc.domains(t['url'] for t in details if t.get('url','').startswith(('https://','http://','udp://')))
                item.update(all_trackers=hosts,tracker=hosts[0] if hosts else None,completeTrackers=bool(hosts))
            if isinstance(session, rpc.Client) or need_trackers:
                if care23.muted(
                    dict(item, downloadId=ident, isPrivate=item.get("private")), filters
                ):
                    continue
                if any(
                    care23.muted(dict(item, downloadId=ident, tracker=h), filters)
                    for h in item.get("all_trackers", [])
                ):
                    continue
            signature = digest(
                [
                    revision,
                    ident,
                    item["name"],
                    item["path"],
                    item["category"],
                    item.get("added"),
                    item.get("private"),
                    item.get("raw_label"),
                    item.get("tags"),
                ]
            )
            summary = dict(
                name=_clean(item["name"])[:200],
                category=item["category"],
                state=item["state"],
                actions={},
            )
            error=care25_client.fault(item)
            if error:summary['clientError']=error
            result.append(summary)
            previous = prev.get(signature, {})
            strikes = health(session, item, previous, options, now)
            if strikes:
                votes[signature] = dict(
                    count=strikes,
                    received=item.get("received"),
                    at=previous["at"] if previous.get("count") == strikes else now,
                )
                summary["strikes"] = strikes
            else:
                votes.pop(signature, None)

            def offer(op, auto=False, target="", indices=None, scope=None, reason=None):
                if filters["private"] and item.get("private") is not False:
                    return
                if (
                    item.get("tracker") is None
                    and filters["trackers"]
                    or item.get("tags") is None
                    and filters["tags"]
                ):
                    return
                stamp = digest([signature, op, target, indices, scope])
                actions[stamp] = dict(
                    op=op,
                    hash=ident,
                    target=target,
                    indices=indices,
                    title=summary["name"],
                    reason=reason
                    or (
                        "completed"
                        if item.get("finished")
                        else "files"
                        if op in ("skip", "detach")
                        else "dead"
                    ),
                )
                summary["actions"][op] = stamp
                if auto and stamp not in state.get("acted", {}):
                    automatic.append(stamp)

            def purge(reason,evidence):
                if (cfg["kind"]=="rtorrent" or type(item.get('private')) is not bool
                    or item["private"] and not options['purge_private'] or not options["purge_"+reason]):return
                try:
                    path=care25_client.mapped(item['path'],cfg,mapping)
                    files=care25_client.unlinked(path,ctx)
                except (Review,OSError):
                    summary['links']='Verknüpft oder keine vollständige Dateiprüfung'
                    return
                offer("purge",scope=[reason,evidence,item["state"],files],reason=reason)
                if 'purge' in summary['actions']:actions[summary['actions']['purge']]['files']=files

            if options['purge_failed'] or options['purge_import']:
                failure=care25_client.failure(db,ctx,ident)
                if failure:
                    summary['reason']='Von Arr bestätigter Fehler'
                    purge(failure,ident)

            delta = item.get("received")
            if (
                options["stale_minutes"]
                and item["state"] in LOADING
                and type(delta) is int
                and delta >= 0
            ):
                start = movement.get(signature)
                if not start or start["bytes"] > delta:
                    movement[signature] = dict(at=now, bytes=delta)
                else:
                    age = now - start["at"]
                    elapsed = delta - start["bytes"]
                    if age >= options["stale_minutes"] * 60:
                        reason = (
                            "stall"
                            if elapsed == 0
                            else "slow"
                            if not alt and elapsed < age * 1024 * options["slow_kib"]
                            else ""
                        )
                        if reason:
                            purge(reason,[start['at'],delta])
                            summary["reason"] = (
                                "Stillstand"
                                if reason == "stall"
                                else "Geschwindigkeit zu gering"
                            )
                            if (
                                options["target"]
                                and options["target"] != item["category"]
                                and cfg["kind"] in ("qbittorrent", "deluge", "utorrent")
                            ):
                                offer(
                                    "category",
                                    options["auto_reassign"],
                                    options["target"],
                                    scope=[reason, start],
                                    reason=reason,
                                )
                        else:
                            movement[signature] = dict(at=now, bytes=delta)
            else:
                movement.pop(signature, None)
            if strikes >= options["dead_strikes"]:
                if (
                    options["tag"]
                    and cfg["kind"] in ("qbittorrent", "transmission")
                    and item.get("tags") is not None
                    and options["tag"].casefold()
                    not in {s.casefold() for s in item["tags"]}
                ):
                    offer("tag", options["auto_tag"], options["tag"])
                if (
                    options["target"]
                    and options["target"] != item["category"]
                    and cfg["kind"] in ("qbittorrent", "deluge", "utorrent")
                ):
                    offer("category", False, options["target"])
            checks=state.setdefault('checks',{})
            if len(checks)>1500:checks.clear()
            check_files=operation!='auto' or now-checks.get(signature,0)>=60*options['file_minutes']
            if options["mode"] != "off" and item["state"] in LOADING and check_files:
                data = manifest(session, item, options)
                checks[signature]=now
                if data['hits']:
                    purge('match',data['signature'])
                summary.update(
                    files=data["count"], blocked=data["hits"], matches=data["names"]
                )
                if data["skip"]:
                    offer(
                        "skip",
                        options["auto_skip"],
                        indices=data["skip"],
                        scope=data["signature"],
                    )
                if data["active"] == 0:
                    summary["reason"] = "Alle Dateien abgewählt"
                    offer("detach", scope=data["signature"])
            if options["completed"] and item.get("finished"):
                try:
                    rule = tracker_match(item, seedrules)
                    if options["cleaner_seed"]:
                        if not cleaner.admitted(db, ctx, item, cfg, mapping, lidarr_queue):
                            summary["reason"] = "Lidarr verwaltet diesen Download noch oder Zuordnung fehlt"
                            continue
                        if not seedrules:
                            rule = cleaner.profile_rule(cfg)
                    if rule:
                        summary["reason"] = cleaner.goal(item, rule) if options["cleaner_seed"] and not seedrules else seed.evaluate(item, rule)
                        summary["goal"]=dict(seconds=item.get('seconds'),ratio=item.get('ratio'),hours=rule['maxSeedTime'],minimum=rule['minSeedTime'],target=rule['maxRatio'],seeders=item.get('seeders'),inactive=item.get('inactive'),inactivityDays=rule.get('maxInactiveDays',-1))
                        if (options["seed_tag"] and item['state'] in ACTIVE and item.get("tags") is not None
                            and cfg["kind"] in ("qbittorrent","transmission","rtorrent")
                            and options["seed_tag"].casefold() not in {x.casefold() for x in item['tags']}
                            and not (summary["reason"] in FINISHED and (options["seed_remove"] or options["auto_pause"]))):
                            offer("tag",True,options['seed_tag'],scope=rule,reason="seeding")
                        if summary["reason"] in FINISHED:
                            if item["state"] in ACTIVE:
                                offer("pause", options["auto_pause"], scope=rule)
                            elif item["state"] in ("stoppedUP", "pausedUP"):
                                purge("completed",rule)
                                if (operation == "auto" and options["seed_remove"]
                                    and "purge" in summary["actions"]):
                                    proposed = summary["actions"]["purge"]
                                    evidence = cleaner.qualify(db, ctx, name, item, cfg, options,
                                                               mapping, rule, summary["reason"])
                                    if evidence:
                                        stamp25 = digest([proposed, evidence])
                                        if cleaner.ready(pending_seed, stamp25, options["seed_wait"], now):
                                            if proposed not in state.get("acted", {}):
                                                actions[proposed].update(receipt=evidence, rule=rule, goal=summary["reason"])
                                                automatic.append(proposed)
                                        else:
                                            summary["reason"] += " · Zweitprüfung ausstehend"
                                    else:
                                        summary["reason"] += " · Zielbeleg fehlt, keine automatische Löschung"
                                offer(
                                    "detach",
                                    options["auto_detach"]
                                    and item.get("private") is False,
                                    scope=rule,
                                )
                except ValueError:
                    summary["reason"] = "Zuordnung unklar"
            if (
                options["unlinked"]
                and item.get("finished")
                and item["state"] in (*ACTIVE, "stoppedUP", "pausedUP")
            ):
                try:
                    evidence = links(ctx, cfg, item, options,mapping)
                except (Review, OSError, KeyError):
                    summary["links"] = "Hardlinks nicht vollständig geprüft"
                else:
                    summary["links"] = (
                        "Keine Hardlinks" if evidence else "Hardlinks vorhanden"
                    )
                    label = options["unlinked_target"]
                    if evidence and label.casefold() not in {
                        v.casefold()
                        for v in (item.get("tags") or []) + [item["category"]]
                    }:
                        offer(
                            options["unlink_mode"],
                            False,
                            label,
                            scope=evidence,
                            reason="unlinked",
                        )
        state.update(
            votes=votes,
            seed_hold=dict(list(pending_seed.items())[-2000:]),
            movement=movement,
            revision=revision,
            last=now,
            cursor=batch[-1]["id"]
            if batch and offset + len(batch) < len(eligible)
            else "",
            report=dict(total=len(eligible), rows=result, from_cursor=cursor),
        )
        stamp = None
        if operation == "apply":
            stamp = p.get("stamp")
            if not (
                p.get("confirm") is True
                and stamp in actions
                and stamp in state.get("offers", [])
                and 0 <= now - state.get("offer_at", 0) <= 90
            ):
                raise Review("Status geändert oder Vorschau abgelaufen")
        elif operation == "auto" and automatic:
            stamp = automatic[0]
        state.update(
            offers=list(actions) if operation == "preview" else [], offer_at=now
        )
        if stamp:
            command = actions[stamp]
            state["report"]["executed"] = command["op"]
            if not options["dry"]:
                if not ctx["media_allowed"]():
                    raise Review("Medienfenster geschlossen")
                if command['op']=='purge':
                    chosen=next(x for x in items if x['id']==command['hash'])
                    if command.get("receipt"):
                        if (not cleaner.admitted(db, ctx, chosen, cfg, mapping, {})
                            or cleaner.qualify(db, ctx, name, chosen, cfg, options, mapping,
                                               command["rule"], command["goal"]) != command["receipt"]):
                            raise Review("Lidarr-Zielbeleg oder Quelldateien geändert")
                    path=care25_client.assert_unclaimed(db,ctx,name,chosen,items,command["reason"])
                    if care25_client.unlinked(path,ctx)!=command['files']:raise Review("Dateien geändert")
                    if not ctx['media_allowed']():raise Review("Medienfenster geschlossen")
                state["pending"] = stamp
                db.put(slot, state)
                mutation(session, command)
                state.pop("pending", None)
            state["acted"] = {
                k: t for k, t in state.get("acted", {}).items() if now - t < 86400
            }
            state["acted"][stamp] = now
            db.put(slot, state)
            import care24

            label = {
                "sync_list": "Sperrliste um fehlende Muster ergänzt",
                "pause": "Seeding pausiert",
                "tag": "Torrent markiert",
                "category": "Kategorie geändert",
                "skip": "Ungewollte Dateien abgewählt",
                "detach": "Clienteintrag entfernt",
                "purge":"Auftrag und Quelldateien entfernt",
            }[command["op"]]
            descriptor = dict(
                id=("qbit" if cfg["kind"] == "qbittorrent" else cfg["kind"])
                + "-"
                + prefix,
                name=name,
                dry=options["dry"],
                retention=30,
                events=[command["op"]] if options["notify"] else [],
            )
            care24.log(
                db,
                ctx,
                descriptor,
                now,
                command["op"],
                ("Test · " if options["dry"] else "") + label,
                command["title"],
                reason=command["reason"],
            )
        db.put(slot, state)
        return state["report"]

    if cfg["kind"] == "qbittorrent":
        return seed._samples(cfg, ctx, assess)
    return rpc.Client(cfg, ctx).inspect(cfg, assess)


def tick(db, ctx, now):
    if not db.get(STORE) or not ctx["media_allowed"]() or db.pending():
        return
    candidates = []
    for name, cfg in db.get("clients", {}).items():
        if cfg["kind"] not in rpc.SUPPORTED or not cfg["category"]:
            continue
        if care25_client.paused(db,name):continue
        _, prefix, opts, _, revision = profile(db, name)
        slot = STORE + "." + prefix + (".test" if opts["dry"] else ".live")
        state = db.get(slot, {})
        if (
            opts["enabled"]
            and not state.get("pending")
            and due(opts, state.get("last", 0), now)
        ):
            candidates.append(
                (
                    state.get("last", 0),
                    name,
                    slot,
                    revision,
                    opts["notify"],
                    cfg["kind"],
                )
            )
    if candidates:
        _, name, slot, revision, notify, client_kind = min(candidates)
        try:
            import care26_jobs
            with care26_jobs.track(*care26_jobs.client_jobs(profile(db,name)[2])):
                review(db, ctx, name, "auto", dict(revision=revision), now)
        except Exception:
            state = db.get(slot, {})
            state.update(last=now, error=True)
            db.put(slot, state)
            if notify and ctx.get("notify"):
                ctx["notify"](
                    client_kind + "-client-" + slot,
                    name + " · Clientprüfung fehlgeschlagen",
                    "critical",
                )
        else:
            state = db.get(slot, {})
            if state.pop("error", False):
                db.put(slot, state)
                if notify and ctx.get("notify"):
                    ctx["notify"](
                        client_kind + "-client-" + slot,
                        name + " · Client wieder erreichbar",
                        "recovered",
                    )


def handle(db, ctx, operation, p):
    if operation == "list":
        return dict(
            names=[
                n
                for n, c in db.get("clients", {}).items()
                if c["kind"] in rpc.SUPPORTED and c["category"]
            ]
        )
    name = p.get("name")
    cfg, prefix, opts, _, revision = profile(db, name)
    if operation != "load" and revision != p.get("revision"):
        raise Review("Einstellungen neu laden")
    if operation == "save":
        opts = validate(name, cfg, p.get("options"))
        if not opts["dry"] and p.get("confirm") is not True:
            raise Review("Live-Regeln vorab bestätigen")
        if not opts["dry"] and opts["seed_remove"] and p.get("delete_confirm") is not True:
            raise Review("Automatisches Löschen nach bestätigtem Import ausdrücklich erlauben.")
        settings = db.get(STORE, {})
        settings[prefix] = opts
        db.put(STORE, settings)
        revision = profile(db, name)[4]
    slot = STORE + "." + prefix + (".test" if opts["dry"] else ".live")
    state = db.get(slot, {})
    if operation == "ack" and p.get("confirm") is True:
        pending = state.pop("pending", None)
        if pending:
            state.setdefault("acted", {})[pending] = int(time.time())
            db.put(slot, state)
    elif operation in ("preview", "apply"):
        return review(db, ctx, name, operation, p, int(time.time()))
    elif operation not in ("save", "load"):
        raise Review("Unbekannte Aktion")
    return dict(
        name=name,
        kind=cfg["kind"],
        options=opts,
        revision=revision,
        report=state.get("report", {}),
        blocked=bool(state.get("pending")),
        error=bool(state.get("error")),
    )
