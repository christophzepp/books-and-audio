"""Books & Audio queue guard and Seeker. See CARE24.md for upstream provenance."""

from collections import Counter
import secrets
import time

import care23
import care24_logs
import care25_arr
import care25_seeker
import care25_transport
import care26_jobs
from care26_events import artwork
import care23_arr as arr
import care24_rules as rules
import care24_seeker as seeker
import cleanup22
from music_audio import Review, digest
from music_lidarr import origin

PROFILES = "care24.profiles"
LOG = "care24.log"


def key(cfg):
    return "care24." + cfg["id"] + (".test" if cfg["dry"] else ".live")


def notify(ctx, cfg, kind, message, poster=''):
    if kind not in cfg["events"] or not ctx.get("notify"):
        return
    try:
        event = "error" if kind == "recovered" else kind
        ctx["notify"](
            "arr-" + cfg["id"] + "-" + event,
            cfg["name"] + " · " + message,
            "critical"
            if kind in ("uncertain", "error")
            else "recovered"
            if kind == "recovered"
            else "info",
            **({"event_image":poster} if poster else {})
        )
    except Exception:
        pass  # The journal remains authoritative. Never replay a command because alert delivery failed.


def log(db, ctx, cfg, at, event, msg, title="", cycle=0, reason="", poster=""):
    client_days=db.get(care25_transport.STORE,{}).get("history",30)
    retention=cfg['retention'] if cfg.get('epoch') else client_days
    history = db.get(LOG, [])
    history.append(
        dict(
            at=at,
            profile=cfg["id"],
            epoch=cfg.get("epoch"),
            name=cfg["name"],
            dry=cfg["dry"],
            event=event,
            level="error" if event in ("error", "uncertain") else "info",
            message=msg,
            title=title,
            cycle=cycle,
            reason=reason or event,
        )
    )
    db.put(
        LOG,
        [
            e
            for e in history
            if e["profile"] != cfg["id"] or at - e["at"] < retention * 86400
        ][-1000:],
    )
    care24_logs.append(db,history[-1])
    notify(ctx, cfg, event, msg, poster)


def public(db, cfg):
    state = db.get(key(cfg), {})
    return dict(
        **{k: cfg.get(k,default) for k,default in rules.DEFAULT.items()},
        id=cfg["id"],
        revision=digest(cfg),
        last=state.get("last"),
        error=state.get("error"),
        blocked=bool(state.get("pending")),
        queued=len(state.get("replacements", {})),
        cycle=state.get("cycle", 0),
        counts=state.get("counts", {}),
        result=state.get("result", {}),
        scores=state.get("scores", []),
        improvements=state.get("improvements", []),
    )


def save(db, ctx, profiles, old, p):
    cfg = rules.parse(p)
    cfg["url"] = origin(cfg["url"])
    if cfg["link"]:
        cfg["link"] = origin(cfg["link"])
    if not old and len(profiles) >= 12:
        raise Review("Maximal zwölf Instanzen")
    changed = old and any(
        cfg[k] != old[k] for k in ("url", "api", "service", "category")
    )
    if changed:
        raise Review(
            "Für ein anderes Ziel oder eine andere Kategorie eine neue Instanz anlegen"
        )
    for item in profiles.values():
        if item is not old and (
            item["name"].casefold() == cfg["name"].casefold()
            or item["url"].casefold() == cfg["url"].casefold()
        ):
            raise Review("Instanzname oder Endpunkt schon vorhanden")
    secret = p.get("key")
    if secret:
        if (
            type(secret) is not str
            or len(secret) > 1024
            or not secret.isascii()
            or not secret.isprintable()
            or " " in secret
        ):
            raise Review("API-Schlüssel prüfen")
        cfg["secret"] = ctx["seal"](secret)
    elif old:
        cfg["secret"] = old["secret"]
    else:
        raise Review("API-Schlüssel fehlt")
    if (
        not cfg["dry"]
        and (cfg["search"] or cfg["cleanup"] or cfg["replace"])
        and p.get("confirm") is not True
    ):
        raise Review(
            "Live-Zugriff auf die ausgewählten Aktionen ausdrücklich bestätigen"
        )
    cfg["id"] = old["id"] if old else secrets.token_hex(12)
    cfg["epoch"] = secrets.token_hex(8)
    profiles[cfg["id"]] = cfg
    db.put(PROFILES, profiles)
    return public(db, cfg)


def preview_config(db, cfg, api):
    options = db.get("cleanup.config", cleanup22.DEFAULT)
    prefs = db.get("care.rules", care23.RULES)
    muted = dict(
        prefs,
        hashes=prefs["hashes"] + cfg["exclude"],
        tags=prefs["tags"] + cfg["tags"],
        trackers=prefs["trackers"] + cfg["trackers"],
        private=prefs["private"] or cfg["skip_private"],
    )
    scope = dict(key=api.key, tags=cfg["tags"], users=[])
    if (
        api.service == "lidarr"
        and cfg["url"].casefold() == db.config.get("url", "").rstrip("/").casefold()
    ):
        scope["tags"] = scope["tags"] + [
            str(s) for s in db.config.get("protected_tags", [])
        ]
    return options, muted, scope


def inspect(db, api, rows, state, now):
    cfg = api.cfg
    import care25_client
    import music_blocks32
    locks = music_blocks32.active(db, cfg["url"]) if api.service == "lidarr" else {}
    client_rows=care25_client.guarded(db,api.ctx,cfg,rows)
    options, muted, scope = preview_config(db, cfg, api)
    revision = digest([cfg["epoch"], scope["tags"], options, muted])
    previous = state.get("samples", {}) if state.get("revision") == revision else {}
    samples, queue, actions = {}, [], []
    counts = Counter(total=len(rows))
    fallback = {}
    if any(not r.get("category") for r in rows):
        fallback = arr._categories(api.queue, api.base, read_only=cfg["dry"] is True)
    ids = Counter(str(r.get("downloadId")).casefold() for r in rows)
    paths = Counter(
        str(r.get("outputPath")).rstrip("/").casefold()
        for r in rows
        if r.get("outputPath")
    )
    for raw in rows:
        row = dict(raw)
        if cfg["monitored_queue"]:
            row.pop("monitored", None)
            for k in (
                "movie",
                "series",
                "episode",
                "book",
                "album",
                "artist",
                "author",
            ):
                if isinstance(row.get(k), dict):
                    row[k] = dict(row[k], monitored=False)
        item = arr._sample(row, scope, cfg["category"], fallback, muted, options)
        skip = item.get("skip")
        observed=None
        if client_rows is not None and not skip:
            observed=client_rows.get(row["downloadId"].casefold())
            if not observed:skip="missingClient"
            elif observed.get('private') is True:row['isPrivate']=True
            elif observed.get('private') is False and row.get('isPrivate') is None:row['isPrivate']=False
        target = row.get(api.kind + "Id") or (row.get(api.kind) or {}).get("id")
        if not skip:
            if cfg["category"].casefold() in cfg["categories"]:
                skip = "excluded"
            elif ids[row["downloadId"].casefold()] != 1 or (
                row.get("outputPath")
                and paths[row["outputPath"].rstrip("/").casefold()] != 1
            ):
                skip = "ambiguous"
            elif not seeker.valid_id(target) and not cfg["unassigned"]:
                skip = "unknown"
        if skip:
            counts[skip] += 1
            continue
        claim = item["claim"]
        sample, detail = rules.evaluate(row, item, cfg, previous.get(claim, {}), now)
        if observed:
            detail['client']=observed['status']
            if observed.get('error'):
                counts['clientError']+=1
                detail['clientError']=observed['error']
                if previous.get(claim,{}).get('clientError')!=observed['error']:
                    log(db,api.ctx,cfg,now,'error',observed['error'],detail['title'],poster=artwork(row))
                sample['clientError']=observed['error']
            if observed.get('blocked'):
                detail['hits']=sorted(set(detail['hits'])|{'filter'})
                sample['votes']['filter']=observed['blocked']
                detail['blocked']=observed['blocked']
        samples[claim] = sample
        detail["claim"] = claim
        queue.append(detail)
        counts["evaluated"] += 1
        if detail["hits"]:
            counts["violations"] += 1
            for hit in detail["hits"]:
                before = previous.get(claim, {}).get("votes", {}).get(hit, 0)
                if sample["votes"][hit] > before and hit not in previous.get(
                    claim, {}
                ).get("hits", []):
                    log(
                        db,
                        api.ctx,
                        cfg,
                        now,
                        hit.split("/")[0],
                        "Regel erreicht · " + hit,
                        detail["title"],
                        poster=artwork(row),
                    )
            sample["hits"] = detail["hits"]
        if not (cfg["cleanup"] and detail["actionable"] and (seeker.valid_id(target) or cfg["unassigned"])):
            continue
        if row.get("isPrivate") is True and cfg.get("protect_private_import" if "import" in detail["hits"] else "protect_private_failure",True):
            continue
        # A category or blocklist change must never affect an unverified private torrent.
        if (
            cfg["skip_private"]
            and str(row.get("protocol", "")).casefold() != "usenet"
            and row.get("isPrivate") is not False
        ):
            counts["unknownPrivacy"] += 1
            continue
        # A job still owned by the native music importer has its own recovery protocol.
        if locks:
            try:
                music_blocks32.check(db, row, get=api.queue, records=locks)
            except Review:
                counts["music"] += 1
                continue
        if (
            api.service == "lidarr"
            and db.db.execute(
                "SELECT 1 FROM jobs WHERE lower(json_extract(data,'$.row.downloadId'))=? "
                "AND status NOT IN ('verified','rejected','cancelled') LIMIT 1",
                (row["downloadId"].lower(),),
            ).fetchone()
        ):
            counts["music"] += 1
            continue
        kind="remove"
        proof=""
        if cfg.get("force_limit") and detail["hits"]==["import"] and seeker.valid_id(target):
            attempt=state.get("force",{}).get(claim,{})
            if attempt.get("count",0)>=cfg["force_limit"] or (attempt and now-attempt["at"]<max(300,cfg["minutes"]*60)):
                counts["forceLimit"]+=1
                continue
            files=care25_arr.candidate(api,row)
            if files:
                proof=digest(files)
                kind="force"
        actions.append(
            dict(
                kind=kind, proof=proof,poster=artwork(row),
                claim=claim,
                target=target,
                id=row["id"],
                title=detail["title"],
                reason="import" if "import" in detail["hits"] else "download",
                signature=digest(
                    [
                        item["identity"],
                        row.get("trackedDownloadState"),
                        row.get("status"),
                        row.get("errorMessage"),
                        row.get("statusMessages"),
                    ]
                ),
            )
        )
    state.update(samples=samples, counts=dict(counts), revision=revision)
    return queue, actions


def conflict(db, api, profiles, action):
    import care24_lazy
    if any(digest(k)==action["claim"] for k in care24_lazy.reservations(db,api.ctx)):
        raise Review("LazyLibrarian hat diesen Auftrag reserviert")
    # Re-read all other opted-in Arr queues and the chosen queue immediately before the mutation.
    for cfg in profiles.values():
        if not cfg["enabled"] or cfg["id"] == api.cfg["id"]:
            continue
        other = seeker.Api(cfg, api.ctx)
        other.verify()
        for row in arr._queue(other.queue):
            if digest(str(row.get("downloadId")).casefold()) == action["claim"]:
                raise Review(
                    "Der Download wird auch von einer anderen Instanz verwendet"
                )
    api.verify()
    fresh = list(arr._queue(api.queue))
    copy = db.get(key(api.cfg), {})
    if action not in inspect(db, api, fresh, copy, int(time.time()))[1]:
        raise Review("Auftrag geändert, bitte erneut prüfen")


def perform(db, api, profiles, action, state, now):
    cfg = api.cfg
    dry = cfg["dry"]
    if not dry and action["kind"] in ("remove","force"):
        conflict(db, api, profiles, action)
    if not dry:
        if not api.ctx["media_allowed"]() or rules.quiet(cfg, int(time.time())):
            raise Review("Außerhalb des Arbeitsfensters")
        # SQLite autocommit. A lost HTTP response or worker crash cannot replay a write.
        state["pending"] = dict(action, at=now)
        db.put(key(cfg), state)
    try:
        if action["kind"]=="force":
            if not dry:care25_arr.force(api,action)
            attempts=state.setdefault("force",{})
            attempts[action["claim"]]=dict(at=now,count=attempts.get(action["claim"],{}).get("count",0)+1)
            state["force"]={k:v for k,v in attempts.items() if now-v["at"]<30*86400}
            event,msg="force","Manueller Import angefordert"
        elif action["kind"] == "remove":
            if not dry:
                api.remove(action["id"])
            if cfg["replace"] and seeker.valid_id(action["target"]):
                state.setdefault("replacements", {})[str(action["target"])] = now
            state.setdefault("removed", {})[action["claim"]] = now
            event, msg = "remove", "Warteschlangeneintrag gesperrt"
            if cfg["reassign"]:
                log(
                    db,
                    api.ctx,
                    cfg,
                    now,
                    "category",
                    "Kategoriewechsel angefordert",
                    action["title"],
                )
        else:
            if not dry:
                cmd=api.command(action)
                if not seeker.valid_id(cmd):raise Review("Bestätigung der Suche fehlt")
                care25_seeker.register(state,api,action,cmd,now)
            seeker.rest(state, cfg, action, now)
            event, msg = "search", "Suche ausgelöst · " + action["source"]
            if state["result"]["filters"].get("Verbleibend") == 1:
                state["cycle"] = state.get("cycle", 0) + 1
                log(
                    db,
                    api.ctx,
                    cfg,
                    now,
                    "cycle",
                    "Suchzyklus abgeschlossen",
                    cycle=state["cycle"],
                )
                state["next_cycle"] = max(now + cfg["cooldown"] * 3600,state.get("cycle_start",now)+cfg.get("minimum_hours",0)*3600)
                state["cycle_start"]=state["next_cycle"]
    except Exception:
        log(
            db,
            api.ctx,
            cfg,
            now,
            "uncertain",
            "Antwort unbestätigt. Instanz bis zur Prüfung gesperrt.",
            action["title"],
        )
        raise Review(
            "Status unklar. Vor erneuter Freigabe den tatsächlichen Stand prüfen."
        ) from None
    if not dry and event in ('force','search') and ('accepted' if event=='force' else 'grabbed') in cfg['events']:
        state.setdefault('outstanding',{})[action["claim"] if event=='force' else 't/'+str(action['target'])]=dict(kind=event,at=now,title=action['title'])
    state.pop("pending", None)
    state.pop("ticket", None)
    state["last_action"] = now
    db.put(key(cfg), state)
    log(
        db,
        api.ctx,
        cfg,
        now,
        event,
        ("Test · " if dry else "") + msg,
        action["title"],
        state.get("cycle", 0),
        action.get("reason") or action.get("source") or event,
        poster=action.get("poster",""),
    )


def run(db, ctx, profiles, cfg, p, mode, now):
    if not cfg["enabled"]:
        raise Review("Instanz deaktiviert")
    if not ctx["media_allowed"]() or rules.quiet(cfg, now):
        raise Review("Medienfenster geschlossen oder Ruhezeit aktiv")
    state = db.get(key(cfg), {})
    if state.get("pending"):
        raise Review(
            "Voriger Befehl unbestätigt. Stand prüfen und den Hinweis quittieren."
        )
    ticket = state.get("ticket", {})
    if mode == "apply" and (
        not ticket
        or p.get("ticket") != ticket["id"]
        or not 0 <= now - ticket["at"] <= 300
        or ticket["revision"] != digest(cfg)
    ):
        raise Review("Vorschau fehlt oder abgelaufen")
    api = seeker.Api(cfg, ctx)
    version = api.verify()
    if state.get("outstanding"):
        care25_arr.reconcile(db,api,state,now)
    state.setdefault("cycle_start",now)
    rows = list(arr._queue(api.queue))
    care25_seeker.check_commands(api,state,now)
    care25_seeker.replacements(cfg,api.kind,state,rows,now)
    with care26_jobs.track(*(['MalwareBlocker'] if 'MalwareBlocker' in care26_jobs.arr_jobs(cfg) else [])):
        queue, actions = inspect(db, api, rows, state, now)
    state["removed"] = {
        k: v for k, v in state.get("removed", {}).items() if now - v < 7 * 86400
    }
    state["replacements"] = {
        k: v
        for k, v in state.get("replacements", {}).items()
        if cfg["replace"] and now - v < 7 * 86400
    }
    actions = [a for a in actions if a["claim"] not in state["removed"]]
    with care26_jobs.track(*(['Seeker'] if 'Seeker' in care26_jobs.arr_jobs(cfg) else [])):
        goals, filters = seeker.select(api, rows, state, now)
    if api.service == "lidarr":
        import music_blocks32
        blocked = music_blocks32.reserved(db, cfg["url"])
        goals = [g for g in goals if g["target"] not in blocked]
    if mode=='auto' and not goals and filters.get('Suchpause') and state.get('next_cycle',0)<=now:
        state['cycle']=state.get('cycle',0)+1
        state['next_cycle']=now+max(cfg["cooldown"],cfg.get("minimum_hours",0))*3600
    if mode!="preview" and "score_next" in state:state["score_cursor"]=state.pop("score_next")
    goals = [
        dict(g, kind="search")
        for g in goals
        if g["source"] == "replace" or state.get("next_cycle", 0) <= now
    ]
    next_action = next((g for g in goals if g["source"] == "replace"), None)
    if not next_action:
        next_action = (actions + goals + [None])[0]
    state["result"] = dict(
        version=version,
        filters=dict(filters),
        queue=queue[:100],
        targets=goals[:20],
        action=next_action,
    )
    if state.pop("error", None):
        log(db, ctx, cfg, now, "recovered", "Instanz wieder erreichbar")
    state["last"] = now
    state.pop("ticket", None)
    if next_action and mode == "preview":
        state["ticket"] = dict(
            id=secrets.token_hex(16), at=now, revision=digest(cfg), action=next_action
        )
    db.put(key(cfg), state)
    if mode == "apply" and next_action != ticket["action"]:
        raise Review("Ziel oder Zustand geändert. Eine neue Vorschau ist erforderlich.")
    apply = next_action and (mode == "apply" or mode == "auto" and cfg["auto"])
    if apply:
        if mode == "apply" and not cfg["dry"] and p.get("confirm") is not True:
            raise Review("Befehl bestätigen")
        perform(db, api, profiles, next_action, state, now)
    return dict(
        public(db, cfg), ticket=state.get("ticket", {}).get("id"), applied=bool(apply)
    )


def tick(db, ctx, now):
    import care25_library
    import care24_inbox

    care25_library.tick(db,ctx,now)
    care24_inbox.tick(db,ctx,now)
    with care25_transport.scoped(db), care26_jobs.scheduled(db,now):
        if ctx["media_allowed"]() and not db.pending():
            try:care25_transport.tick(db,ctx,now)
            except Exception:pass
            try:care25_transport.probe(db.get(care25_transport.STORE,{}))
            except Review:return
            import care25_client
            care25_client.tick(db,ctx,now)
        return _tick(db,ctx,now)

def _tick(db, ctx, now):
    """One enabled instance per idle music tick. Rotate through due instances fairly."""
    import care24_clients
    if db.pending():
        return
    care24_clients.tick(db, ctx, now)
    profiles = db.get(PROFILES, {})
    if not profiles or not ctx["media_allowed"]():
        return
    candidates = []
    for cfg in profiles.values():
        if not cfg["enabled"]:
            continue
        import care25_client
        if care25_client.paused(db,cfg.get('client_guard')):continue
        state = db.get(key(cfg), {})
        if not state.get("pending") and rules.due(cfg, state.get("last", 0), now):
            candidates.append(
                (not bool(state.get("replacements")), state.get("last", 0), cfg["id"])
            )
    if not candidates:
        return
    cfg = profiles[min(candidates)[2]]
    try:
        with care26_jobs.track("QueueCleaner"):
            run(db, ctx, profiles, cfg, {}, "auto", now)
    except Exception:
        state = db.get(key(cfg), {})
        if not state.get("error"):
            log(
                db,
                ctx,
                cfg,
                now,
                "error",
                "Arr-Prüfung fehlgeschlagen. Dienst und Einstellungen prüfen.",
            )
        state.update(error=True, last=now)
        db.put(key(cfg), state)


def handle(db, ctx, action, p):
    if action=='dashboard26':return care26_jobs.dashboard(db,time.time(),p)
    if action=='hash':
        import re
        if not re.fullmatch('[a-fA-F0-9]{32,64}',p.get('value','')):raise Review('Download-Hash prüfen')
        return dict(claim=digest(p['value'].casefold()))
    if action=='lists':
        import care25_client
        with care25_transport.scoped(db):
            return care25_client.filters(ctx,p)
    if action=='transport':return care25_transport.status(db)
    if action=='transport_save':return care25_transport.save(db,p)
    if action.startswith('beets25_'):
        import care25_library
        return care25_library.handle(db,ctx,action[8:],p)
    with care25_transport.scoped(db,action in ('apply','client_apply','client_preview','preview','service25_apply','service25_preview')):
        if action.startswith('service25_'):
            import care25_client
            return care25_client.handle(db,ctx,action[10:],p)
        return _handle(db,ctx,action,p)

def _handle(db, ctx, action, p):
    now = int(time.time())
    if action.startswith("lazy_"):
        import care24_lazy
        return care24_lazy.handle(db,ctx,action[5:],p)
    if action in ("logging","logging_save","logging_read"):
        return care24_logs.handle(db,action,p)
    if action.startswith("inbox_"):
        import care24_inbox

        return care24_inbox.handle(db, ctx, action[6:], p)
    if action.startswith("mapper_"):
        import care24_mapper

        return care24_mapper.handle(db, ctx, action[7:], p)
    if action.startswith("lyrics_"):
        import care24_lyrics

        return care24_lyrics.handle(db, ctx, action[7:], p)
    if action.startswith("review_"):
        import care24_review

        return care24_review.handle(db, ctx, action[7:], p)
    if action.startswith("client_"):
        import care24_clients

        return care24_clients.handle(db, ctx, action[7:], p)
    profiles = db.get(PROFILES, {})
    if action == "list":
        return dict(
            profiles=[public(db, cfg) for cfg in profiles.values()],
            defaults=rules.DEFAULT,
            rule=rules.RULE,
            events=rules.EVENTS,
            choices=rules.CHOICES,
            schedule=bool(db.config.get("enabled")),
            services=list(rules.APPS),
            clients=list(db.get('clients',{})),
        )
    if action == "journal":
        days=db.get(care25_transport.STORE,{}).get("history",30)
        rows = [
            e
            for e in db.get(LOG, [])
            if (e["profile"] in profiles or e["profile"].startswith(("qbit-","transmission-","sabnzbd-","utorrent-","rtorrent-","deluge-","update-","orphans-")))
            and now - e["at"]
            <= profiles.get(e["profile"], {}).get("retention", days) * 86400
        ]
        return dict(rows=rows[::-1])
    cfg = profiles.get(p.get("id"))
    if p.get("id") and (not cfg or p.get("revision") != digest(cfg)):
        raise Review("Instanz geändert, bitte neu laden")
    if action == "save":
        return save(db, ctx, profiles, cfg, p)
    if not cfg:
        raise Review("Instanz auswählen")
    state = db.get(key(cfg), {})
    if action == "test":
        return dict(version=seeker.Api(cfg, ctx).verify())
    if action=="clear_claim" and p.get('confirm') is True:
        claim=p.get("claim")
        if claim not in state.get("samples",{}) or state.get("pending"):raise Review("Treffer veraltet oder Befehl ausstehend")
        del state["samples"][claim]
        state.pop("ticket",None)
        state["result"]={}
        db.put(key(cfg),state)
        return public(db,cfg)
    if action == "delete":
        if p.get("confirm") is not True or any(
            db.get(key(dict(cfg, dry=d)), {}).get("pending") for d in (True, False)
        ):
            raise Review("Unbestätigten Befehl prüfen und Entfernung bestätigen")
        profiles.pop(cfg["id"])
        db.put(PROFILES, profiles)
        for dry in (True, False):
            db.put(key(dict(cfg, dry=dry)), {})
        care24_logs.forget(db,cfg["id"])
        db.put(LOG, [r for r in db.get(LOG, []) if r["profile"] != cfg["id"]])
        return {}
    if action in ("preview", "apply"):
        return run(db, ctx, profiles, cfg, p, action, now)
    if action in ("reset", "ack", "clear"):
        if p.get("confirm") is not True:
            raise Review("Bestätigung fehlt")
        if action == "ack":
            pending = state.pop("pending", {})
            if pending.get("kind") == "remove":
                state.setdefault("removed", {})[pending["claim"]] = now
            elif pending.get("kind") == "search":
                seeker.rest(state, cfg, pending, now)
        elif action == "reset":
            for entry in state.get('misses',{}).values():
                entry['cycle']-=state.get('cycle',0)+1
            for field in (
                "cycle",
                "next_cycle",
                "rests",
                "samples",
                "counts",
                "result",
            ):
                state.pop(field, None)
        else:
            care24_logs.forget(db,cfg["id"],cfg["dry"])
            db.put(
                LOG,
                [
                    r
                    for r in db.get(LOG, [])
                    if r["profile"] != cfg["id"] or r["dry"] != cfg["dry"]
                ],
            )
        state.pop("ticket", None)
        db.put(key(cfg), state)
        return public(db, cfg)
    raise Review("Unbekannter Pflegeauftrag")
