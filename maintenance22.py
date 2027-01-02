"""Local time schedules, host-approved templates and side-effect-free comparison."""
import datetime as dt
from contextlib import contextmanager, nullcontext
import fcntl
import json
import math
import os
import re
import socket
from zoneinfo import ZoneInfo
from operations22 import dump, digest
import host38
import managed40
import music_limit62

DEFAULTS = dict(zone="Europe/Berlin", start="22:00", media_end="00:00", heavy_end="02:30",
                latest="03:15", end="03:30", tdarr_queue="23:15", tdarr_encode="23:50",
                tdarr_end="00:00", interval=30, min_free=200, mode="compare", paused=False,
                tasks=[], reports={"daily":"08:00", "weekly":"", "channels":[]})
PROTECTED = {"backup":"01:30", "snapraid":"04:00", "storage":"04:15"}
TEMPLATES = ("neutarr","tdarr","tubearchivist","lidarr","sonarr","radarr","sportarr","readarr",
             "chaptarr","bookorbit","books","janitorr","bazarr","autopulse","jellyfin","audiobookshelf",
             "whisparr","whisparr-v3","bookshelf")
ACTIONS = ("check","scan","run","start","stop","pause","resume","import","api")
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}\Z")


def clock(value):
    if not isinstance(value, str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d",value):
        raise ValueError("Uhrzeit im Format HH:MM erforderlich")
    return int(value[:2])*60 + int(value[3:])


def offset(value):
    # A maintenance day starts at local noon.
    return (clock(value)-720) % 1440


def night(now):
    return now.date() - dt.timedelta(days=int(now.hour < 12))


def when(date, value, zone):
    naive = dt.datetime.combine(date,dt.time(12)) + dt.timedelta(minutes=offset(value))
    local = naive.replace(tzinfo=zone, fold=0)
    # First valid instant after a DST gap. IDs use the local night, even in a fold.
    while dt.datetime.fromtimestamp(local.timestamp(),zone).replace(tzinfo=None) != local.replace(tzinfo=None):
        local += dt.timedelta(minutes=1)
    return local


def template(task):
    return {k:task[k] for k in ("kind","target","action","params","resources")}


def task_definition(row):
    t = dict(kind="app", params={}, resources=[], deps=[], days=list(range(7)), start="22:00",
             latest="03:15", duration=15, priority=50, retries=0, delay=10,
             enabled=False, after_backup=False)
    t.update(row)
    if set(t) - set("kind target action params resources deps days start latest duration priority retries delay enabled after_backup id".split()):
        raise ValueError("Unbekannte Aufgabenfelder")
    if t["kind"] not in ("app","program","container") or t.get("action") not in ACTIONS:
        raise ValueError("Unbekannte Aktion")
    if not ID.fullmatch(t.get("id","")) or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,70}(/[a-zA-Z0-9_.-]{1,70})?", t.get("target","")):
        raise ValueError("Ziel oder Kennung fehlt")
    if t["kind"]=="container" and "/" not in t["target"]:
        raise ValueError("Compose-Projekt/Dienst erforderlich")
    if t["id"] in PROTECTED or any(x in t["target"].lower() for x in ("snapraid","stacks-backup","storage-maintenance")):
        raise ValueError("Geschützter Fremdtermin")
    for k in ("resources","deps"):
        if not isinstance(t[k],list) or len(t[k])>32 or not all(ID.fullmatch(v) for v in t[k]):
            raise ValueError("Ungültige Ressource oder Abhängigkeit")
        t[k]=sorted(set(t[k]))
    if (not isinstance(t["params"],dict) or len(dump(t["params"]))>2048 or
        not all(ID.fullmatch(k) and isinstance(v,(str,int,bool)) for k,v in t["params"].items())):
        raise ValueError("Ungültige Parameter")
    if not t["days"] or not isinstance(t["days"],list) or any(type(i)!=int or i not in range(7) for i in t["days"]):
        raise ValueError("Wochentag fehlt")
    if any(type(t[k]) is not bool for k in ("enabled","after_backup")):
        raise ValueError("Schalter ungültig")
    for k,lo,hi in (("duration",1,720),("priority",0,100),("retries",0,5),("delay",1,360)):
        if type(t[k])!=int or not lo<=t[k]<=hi:
            raise ValueError("Laufzeit, Priorität oder Wiederholung ungültig")
    if offset(t["latest"])<offset(t["start"]):
        raise ValueError("Spätester Start liegt vor Beginn")
    params=t["params"]
    for k in ("min_start_minutes","min_free_gib","min_publish_seconds","finalization_minutes"):
        if k in params and (type(params[k]) is not int or not 0<=params[k]<=dict(
                min_start_minutes=720,min_free_gib=100000,min_publish_seconds=43200,finalization_minutes=720)[k]):
            raise ValueError("Zeit- oder Platzreserve ungültig")
    for key in ("finish_by","latest_dispatch","encoder_end"):
        if key in params and offset(params[key])<=offset(t["start"]):
            raise ValueError("Aufgabengrenze liegt nicht nach dem Beginn")
    if "finish_by" in params and any(offset(params[k])>offset(params["finish_by"])
                                      for k in ("latest_dispatch","encoder_end") if k in params):
        raise ValueError("Annahme oder Codierung endet zu spät")
    if params.get("requires_backup_at_media_end") and not t["after_backup"]:
        raise ValueError("Nachsuche setzt eine bestätigte Sicherung voraus")
    return t


def validate(config):
    if set(config)-{"protection36"}!=set(DEFAULTS) or config["mode"] not in ("compare","active"):
        raise ValueError("Unbekannte Einstellung")
    if "protection36" in config:
        import protection36
        policy=protection36.validate(config["protection36"])
        # A pause or a report edit must not implicitly migrate a previously
        # approved plan. Missing comparison flags inherit their display defaults.
        for key in protection36.SWITCHES:
            if key not in config["protection36"]:
                policy.pop(key)
        config=dict(config,protection36=policy)
    if (type(config["interval"]) is not int or type(config["min_free"]) is not int
            or type(config["paused"]) is not bool or not isinstance(config["tasks"],list)):
        raise ValueError("Ungültige Planeinstellungen")
    ZoneInfo(config["zone"])
    a,b,c,d,e = [offset(config[k]) for k in ("start","media_end","heavy_end","latest","end")]
    if not a<b<=c<=d<=e or not a<=offset(config["tdarr_queue"])<=offset(config["tdarr_encode"])<=offset(config["tdarr_end"])<=e:
        raise ValueError("Zeitgrenzen überschneiden sich")
    if not (10<=config["interval"]<=3600 and 200<=config["min_free"]<=100000):
        raise ValueError("Intervall oder Platzreserve ungültig")
    tasks = [task_definition(t) for t in config["tasks"]]
    pending = {t["id"]:set(t["deps"]) for t in tasks}
    if len(pending)!=len(tasks) or len(tasks)>128:
        raise ValueError("Aufgabe doppelt oder Limit erreicht")
    while pending:
        ready={k for k,deps in pending.items() if not deps}
        if not ready:
            raise ValueError("Zyklische oder fehlende Abhängigkeit")
        pending={k:deps-ready for k,deps in pending.items() if k not in ready}
    return dict(config,tasks=sorted(tasks,key=lambda t:(-t["priority"],offset(t["start"]),t["id"])))


def _socket_request(path,req):
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(3)
            s.connect(path)
            s.sendall(dump(req)+b"\n")
            response=json.loads(s.makefile("rb").readline(262144))
            if isinstance(response,dict):
                return response
    except (OSError,ValueError):
        pass
    return {}


def host(req):
    observer=os.getenv("BA22_HOST_SOCKET","/host-bridge/agent.sock")
    execution=os.getenv("BA38_EXEC_SOCKET","")
    if req["op"] in ("night36","ntfy35","media62"):
        return _socket_request(observer,req)
    if managed40.selected():
        if req!={"op":"status"}:
            return {}
        info=_socket_request(observer,req).get("night36") is True
        if not execution:
            return {"night36":info}
        live=_socket_request(execution,req)
        if live.get("resources40") is not True:
            return {"night36":info}
        return dict(live,night36=info)
    if not execution:
        return _socket_request(observer,req)
    if req["op"]=="status":
        # A legacy observer may establish inventory only. Never merge its safety,
        # ownership or dispatch data into a separate executor's report.
        inventory=_socket_request(observer,req).get("night36") is True
        snap=_socket_request(execution,req)
        cap=snap.get("execution38")
        if not host38.capability(cap):
            return {"night36":inventory}
        if cap["mode"]=="check":
            return {"execution38":cap,"night36":inventory}
        return dict(snap,night36=inventory)
    # Neither a lost receipt nor an explicit rejection may fall back to another host.
    return _socket_request(execution,req)


def _run_probe(ctx,snap,plan):
    cap=snap.get("execution38")
    job=host38.request(cap)
    contact=ctx.get("host",host)
    ops=ctx["ops"]
    # A failed retry must not leave the previous proof usable for activation.
    ops.put("execution38",{})
    ack=contact(job)
    host38.verify(cap,job,ack,ops.clock())
    proof=contact(host38.result_query(job))
    test=host38.verify(cap,job,proof,ops.clock())
    if ack!=proof:
        raise ValueError("Hostantwort und gespeicherter Prüfbeleg weichen voneinander ab.")
    with ops.transaction() as con:
        ops.put("execution38",dict(session=cap["session"],plan=plan,test=test),con)
        ops.log(con,"maintenance22",test["id"],"Hostverbindung geprüft","done")
    return {"ok":True,"test":test}


def _unknown_downloads40(snap):
    if "downloads40" not in snap:
        return []  # Older generic bridges do not expose source-level health.
    states=snap["downloads40"]
    return [label for key,label in (("sabnzbd","SABnzbd"),("tidarr","Tidarr"))
            if type(states) is not dict or states.get(key) not in ("idle","busy")]


def execution_status(cfg,snap,runs,checks,ops):
    cap=snap.get("execution38")
    connected=host38.capability(cap)
    mode=cap["mode"] if connected else "off"
    plan=signature(cfg)
    stamp=ops.clock()
    previous=ops.get("execution38",{})
    test=None
    if (connected and previous.get("session")==cap["session"] and previous.get("plan")==plan
            and 0<=stamp-previous["test"]["at"]<=86400):
        test=previous["test"]
    required={t["id"]:digest(template(t)) for t in cfg["tasks"] if t["enabled"]}
    approved=snap.get("approved_tasks",{})
    approved=approved if isinstance(approved,dict) and mode=="host" else {}
    verified=sum(approved.get(k)==fp for k,fp in required.items())
    gaps=[]
    if not connected:
        gaps.append("Keine Ausführungsbrücke verbunden.")
    elif mode=="check":
        gaps.append("Die Prüfbrücke darf nur den Timerstatus abfragen.")
    elif snap.get("compare_only40") is True:
        gaps.append("Die Serverbrücke darf aktuell nur vergleichen und den Timerstatus prüfen.")
    if mode=="host" and cfg["mode"]=="compare":
        for label in _unknown_downloads40(snap):
            gaps.append(label+" hat keinen verwendbaren Status geliefert. Die Suchaufträge warten.")
    if connected and test is None and cfg["mode"]=="compare":
        gaps.append("Für diesen Plan und diese Verbindung fehlt ein aktueller Prüfbeleg.")
    if not required:
        gaps.append("Es sind keine Aufgaben freigegeben.")
    elif verified!=len(required):
        gaps.append("Für aktive Aufgaben fehlen passende Hostfreigaben.")
    if mode=="host":
        if not safe(snap,stamp):
            gaps.append("Schutzdienste belegt oder aktuelle Messwerte fehlen.")
        if snap.get("inflight") is not False or any(r["state"] in ("sent","unknown","running") for r in runs):
            gaps.append("Laufende oder ungeklärte Aufträge.")
        if snap.get("timer_active") is not False:
            gaps.append("Bisheriger Timer aktiv oder ungeklärt.")
        if snap.get("owner")!=plan:
            gaps.append("Der Host hat diesen Plan noch nicht übernommen.")
        if cfg["mode"]=="compare":
            if snap.get("last_ok") is not True:
                gaps.append("Ein erfolgreicher Nachtlauf ist noch nicht bestätigt.")
            with ops.transaction(False) as con:
                mismatch=con.execute("SELECT 1 FROM comparisons WHERE plan=? AND verdict<>observed LIMIT 1",(plan,)).fetchone()
            if mismatch or not set(required)<={r["task"] for r in checks if r["observed"]=="start"}:
                gaps.append("Der Parallelvergleich ist unvollständig oder abweichend.")
    if cfg["paused"]:
        gaps.append("Die Planung ist pausiert.")
    return dict(connected=connected,mode=mode,approved=len(required.keys() & approved.keys()),verified=verified,
                required=len(required),ready=not gaps,gaps=gaps,test=test)


def safe(snapshot, stamp):
    return (isinstance(snapshot,dict) and isinstance(snapshot.get("timestamp"),(int,float))
            and 0<=stamp-snapshot["timestamp"]<=60 and all(snapshot.get(k) is False for k in PROTECTED))


def _media_idle(snapshot, stamp):
    return (safe(snapshot,stamp) and snapshot.get("heavy_busy") is False
            and snapshot.get("inflight") is False and isinstance(snapshot.get("busy"),list)
            and all(isinstance(item,str) and item not in ("disks","media") for item in snapshot["busy"]))


def media_allowed(ctx, maintenance=False):
    ops=ctx["ops"]
    cfg=ops.get("schedule",DEFAULTS)
    now=dt.datetime.fromtimestamp(ops.clock(),ZoneInfo(cfg["zone"]))
    snapshot=ctx.get("host",host)({"op":"status"})
    if cfg["paused"] or not _media_idle(snapshot,ops.clock()):
        return False
    local=(now.hour*60+now.minute-720)%1440
    return (offset(cfg["start"])<=local<offset(cfg["media_end"]) or
            (not maintenance and snapshot.get("all_drives_running") is True))


def music_queue_allowed(ctx, continuing=False):
    """Extra queue/idle recovery slot only after ordinary access was denied."""
    if not managed40.selected():
        return False
    ops=ctx["ops"]
    cfg=ops.get("schedule",DEFAULTS)
    if cfg["paused"] or cfg["mode"]!="active" or cfg["zone"]!="Europe/Berlin":
        return False
    tz=ZoneInfo(cfg["zone"])
    stamp=ops.clock()
    day=night(dt.datetime.fromtimestamp(stamp,tz))
    # Bind both sides of midnight to the same maintenance night. Compare
    # absolute times, so a repeated local hour cannot reopen a closed slot.
    start=when(day,"00:00",tz).timestamp()
    backup=when(day,PROTECTED["backup"],tz)
    boundary=backup.timestamp()
    end=min(when(day,cfg["end"],tz).timestamp(),when(day,"03:30",tz).timestamp())
    if not continuing:
        end=min(end,when(day,cfg["latest"],tz).timestamp())
    if not start<=stamp<end or boundary-1800<=stamp<boundary:
        return False

    snapshot=ctx.get("host",host)({"op":"status"})
    now=ops.clock()
    if (not stamp<=now<end or boundary-1800<=now<boundary
            or not _media_idle(snapshot,now) or snapshot.get("resources40") is not True
            or snapshot.get("last_ok") is not True or snapshot.get("playback_busy",False) is not False
            or set(snapshot["busy"])-{"downloads"}):
        return False
    proof=managed40.read(now,cfg)
    if not proof["ready"]:
        return False
    jobs=proof["jobs"]
    media=jobs[managed40.MEDIA]
    saved=jobs["stacks-backup"]
    if (media["status"]!="done" or media["last_slot"]!=f"{day}T22:00"
            or media["times"]!=["19:45","22:00"] or saved["times"]!=[PROTECTED["backup"]]
            or any(job["status"] in ("pending","started","running") for job in jobs.values())):
        return False
    if now<boundary:
        # A stale pre-backup report or an early backup cannot grant a retry.
        return saved["next"]==boundary and (not saved["last_slot"] or saved["last_slot"]<backup.strftime("%Y-%m-%dT%H:%M"))
    # A successful service exit alone is insufficient. The resource bridge
    # verifies the independent composite backup receipt against systemd.
    finished=snapshot.get("backup_finished")
    return (saved["status"]=="done" and saved["last_slot"]==backup.strftime("%Y-%m-%dT%H:%M")
            and snapshot.get("backup_ok")==str(day) and type(finished) in (int,float)
            and boundary<=finished<=now)


def span(t, cfg, day, tz):
    limit = cfg["heavy_end"] if "disks" in t["resources"] else cfg["end"]
    params=t["params"]
    def at(value):
        return when(day,value,tz).timestamp()
    latest = at(min(t["latest"],cfg["latest"],key=offset))
    if "tdarr" in t["target"].lower():
        if "encoder_end" in params:
            limit=min(limit,cfg["tdarr_end"],key=offset)
            latest=min(latest,at(cfg["tdarr_queue"])-1,at(cfg["tdarr_encode"])-1,at(params["encoder_end"])-1)
        else:
            limit=min(limit,cfg[{"import":"tdarr_queue","run":"tdarr_encode"}.get(t["action"],"tdarr_end")],key=offset)
    finish = at(min(limit,params.get("finish_by",limit),key=offset))
    # A legacy task requests its full duration. Native media jobs use a separate
    # admission reserve and receive an absolute deadline, also across DST changes.
    reserve=params.get("min_start_minutes",t["duration"])*60
    if "latest_dispatch" in params:
        latest=min(latest,at(params["latest_dispatch"])-reserve-1)
    if "min_start_minutes" in params:
        latest=min(latest,finish-max(params.get("min_publish_seconds",0),params.get("finalization_minutes",0)*60)-1)
    return at(t["start"]), min(latest,finish-reserve), finish


def decide(t,cfg,now,snap,completed,*,forecast_end=False):
    day=night(now)
    ts=now.timestamp()
    start,latest,end=span(t,cfg,day,now.tzinfo)
    if not t["enabled"] or day.weekday() not in t["days"]:
        return "inaktiv"
    if cfg["paused"]:
        return "Planung pausiert"
    if ts<start:
        return "wartet auf Startzeit"
    if t["id"] in snap.get("media36_tasks",[]) and cfg["zone"]!="Europe/Berlin":
        return "Hostzeit muss Europe/Berlin sein"
    expired=ts>latest
    if expired and not can_document(t,cfg,now,snap):
        return "Restzeit zu kurz"
    if not safe(snap,ts):
        return "Backup, SnapRAID oder Speicherwartung aktiv oder ungeklärt"
    fingerprint=digest(template(t))
    if "approved_tasks" in snap:
        if not isinstance(snap["approved_tasks"],dict) or snap["approved_tasks"].get(t["id"])!=fingerprint:
            return "Hostfreigabe fehlt"
    elif fingerprint not in snap.get("approved",[]):
        return "Hostfreigabe fehlt"
    if not set(t["deps"]).issubset(completed):
        return "wartet auf Abhängigkeit"
    if t["after_backup"] and snap.get("backup_ok")!=str(day):
        return "wartet auf bestätigtes Backup"
    params=t["params"]
    pending_end=False
    if params.get("requires_backup_at_media_end"):
        backup,media=snap.get("backup_finished"),snap.get("media_finished")
        if (forecast_end and media is None and type(backup) in (float,int)
                and when(day,"12:00",now.tzinfo).timestamp()<=backup<=ts):
            pending_end=True
        elif (not all(type(v) in (float,int) for v in (backup,media))
                or not when(day,"12:00",now.tzinfo).timestamp()<=backup<=media<=ts):
            return "Sicherung bei Medienabschluss nicht nachgewiesen"
    handoff=(t["id"]=="neutarr_handoff" and t["target"]=="neutarr" and t["action"]=="check"
             and params.get("phase")=="handoff" and t["id"] in snap.get("media36_tasks",[]))
    needs_space=("neutarr" in t["target"].lower() and not handoff) or "min_free_gib" in params
    space=snap.get("free_gib")
    if needs_space and (type(space) not in (int,float) or not math.isfinite(space)
                        or space<max(cfg["min_free"],params.get("min_free_gib",0))):
        return "Platzreserve unterschritten"
    if "disks" in t["resources"]:
        if snap.get("heavy_busy") is not False:
            return "Plattenarbeit läuft oder ungeklärt"
        if ts<when(day,cfg["start"],now.tzinfo).timestamp() and snap.get("all_drives_running") is not True:
            return "Plattenruhe"
    if not isinstance(snap.get("busy"),list) or not all(isinstance(v,str) for v in snap["busy"]):
        return "Ressourcenstatus fehlt"
    if params.get("playback") and (snap.get("playback_busy",False) is not False
            or {"jellyfin","audiobookshelf"} & set(snap["busy"])):
        return "Wiedergabe oder Ressource belegt"
    if (set(t["resources"]) | {t["target"]}) & set(snap["busy"]):
        return "Wiedergabe oder Ressource belegt"
    if pending_end and not expired:
        return "wartet auf bestätigtes Medienende"
    return "Rückstellung prüfen" if expired else "bereit"


def can_document(task,cfg,now,snap):
    # A missed native slot must not stall unrelated phases. Never send a late
    # start to an arbitrary host command. The adapter independently rechecks
    # its signed dispatch cutoff, including a positive Tdarr idle receipt.
    if (cfg["zone"]!="Europe/Berlin" or task["id"] not in snap.get("media36_tasks",[])
            or task["target"]=="neutarr" or "latest_dispatch" not in task["params"]):
        return False
    import media_plan36
    spec=next((x for x in media_plan36.preset()["tasks"] if x["id"]==task["id"]),None)
    if not spec or spec["target"]!=task["target"]:
        return False
    day=night(now)
    p=task["params"]
    cutoff=when(day,p["latest_dispatch"],now.tzinfo).timestamp()-60*p.get("min_start_minutes",0)
    return cutoff<=now.timestamp()<when(day,cfg["end"],now.tzinfo).timestamp()-120


def preview(cfg,now):
    rows=[]
    ancestors={t["id"]:set(t["deps"]) for t in cfg["tasks"]}
    for name,deps in ancestors.items():
        pending=list(deps)
        while pending:
            new=ancestors.get(pending.pop(),set())-deps
            deps.update(new)
            pending.extend(new)
    for days in range(7):
        day=night(now)+dt.timedelta(days=days)
        slots=[]
        for t in cfg["tasks"]:
            if not t["enabled"] or day.weekday() not in t["days"]:
                continue
            start,last,end=span(t,cfg,day,now.tzinfo)
            finish=min(end,start+t["duration"]*60)
            overlap=[r["id"] for r in slots if start<r["finish"] and finish>r["start"]
                     and r["id"] not in ancestors[t["id"]] and t["id"] not in ancestors[r["id"]]
                     and set(r["resources"]) & set(t["resources"])]
            row=dict(id=t["id"],night=str(day),start=start,latest=last,finish=finish,
                     overlap=overlap,resources=t["resources"],budget=last>=start,margin=math.floor((last-start)/60))
            slots.append(row)
            rows.append(row)
    return rows


def signature(cfg):
    return digest({k:v for k,v in cfg.items() if k not in ("paused","reports","mode")})


def inspect(ctx):
    ops=ctx["ops"]
    cfg=ops.get("schedule",DEFAULTS)
    snapshot=ctx.get("host",host)({"op":"status"})
    now=dt.datetime.fromtimestamp(ops.clock(), ZoneInfo(cfg["zone"]))
    day=str(night(now))
    with ops.transaction(False) as con:
        runs=[dict(row) for row in con.execute("SELECT * FROM runs WHERE night=? OR state IN ('sent','running','unknown') ORDER BY stamp,rowid",(day,))]
        checks=[dict(row) for row in con.execute("SELECT * FROM comparisons WHERE plan=? ORDER BY stamp DESC LIMIT 300",(signature(cfg),))]
    done={r["task"] for r in runs if r["state"]=="done"}
    done.update(snapshot.get("completed",{}).get(day,[]))
    deferred=set(snapshot.get("deferred",{}).get(day,[]))
    deferred.update(r["task"] for r in runs if r["state"]=="deferred")
    uncertain={r["task"] for r in runs if r["state"] in ("sent","unknown","running")}
    done.difference_update(uncertain)
    deferred.difference_update(uncertain)
    last={r["task"]:r for r in runs}
    decisions={}
    for task in cfg["tasks"]:
        name=task["id"]
        reason=decide(task,cfg,now,snapshot,done|deferred)
        if name in done:
            reason="done"
        elif name in deferred:
            reason="zurückgestellt"
        elif name in last:
            item=last[name]
            count=sum(r["task"]==name for r in runs)
            if item["state"]=="retry":
                pass
            elif item["state"]=="failed" and count<=task["retries"] and item["stamp"]+task["delay"]*60<=now.timestamp():
                pass
            else:
                reason=item["state"]
        decisions[name]=reason
    return cfg,now,snapshot,runs,checks,decisions



def _forecast40(cfg,now,snap,decisions):
    """Precompute conditional decisions BEFORE the next tick's observed events.

    This is only a comparison forecast. A real request still requires decide(),
    all its live dependencies and a separate, independently approved executor.
    """
    cap=snap.get("execution38")
    if (cfg["mode"]!="compare" or cfg["paused"] or snap.get("timer_active") is not True
            or not host38.capability(cap) or cap["mode"]!="host" or not safe(snap,now.timestamp())):
        return {}
    predictions={}
    day=night(now)
    for task in cfg["tasks"]:
        name=task["id"]
        if (name not in snap.get("media36_tasks",[]) or decisions.get(name) in
                (None,"inaktiv","done","zurückgestellt","sent","unknown","failed","running")):
            continue
        start,latest,_=span(task,cfg,day,now.tzinfo)
        # No extrapolation beyond freshness of the measured resources.
        begin=max(now.timestamp(),start)
        end=snap["timestamp"]+45
        if begin>end:
            continue
        # Evaluate every admission condition other than the pending dependencies.
        # Their real completion times will be checked against the actual start.
        conditional=dict(task,deps=[])
        verdict=decide(conditional,cfg,dt.datetime.fromtimestamp(begin,now.tzinfo),snap,set(),forecast_end=True)
        if verdict not in ("inaktiv","Hostfreigabe fehlt","wartet auf Startzeit"):
            predictions[name]=[begin,end,latest,verdict]
    return {"session":cap["session"],"predictions":predictions,"backup_finished":snap.get("backup_finished")}


def _transition40(task,prior,plan,day,snap,observed):
    """Only proven native completions can satisfy a pre-recorded condition."""
    cap=snap.get("execution38")
    forecast=prior.get("forecast40",{})
    name=task["id"]
    at=observed.get("at")
    if (not host38.capability(cap) or cap["mode"]!="host" or forecast.get("session")!=cap["session"]
            or snap.get("phase_states",{}).get(name) not in ("running","completed")
            or prior.get("plan")!=plan or prior.get("night")!=day or prior.get("connected") is not True
            or observed.get("night")!=day or type(at) not in (int,float)
            or not 0<at-prior.get("at",0)<=60
            or snap.get("approved_tasks",{}).get(name)!=digest(template(task))):
        return None
    prediction=forecast.get("predictions",{}).get(name)
    if not prediction or not prediction[0]<=at<=prediction[1]:
        return None
    for dep in task["deps"]:
        row=snap.get("phase_ends40",{}).get(dep)
        if (not isinstance(row,dict) or row.get("night")!=day or row.get("state") not in ("completed","deferred")
                or snap.get("phase_states",{}).get(dep)!=row["state"]
                or dep not in snap.get(row["state"],{}).get(day,[])
                or type(row.get("at")) not in (int,float) or not 0<row["at"]<=at
                or str(night(dt.datetime.fromtimestamp(row["at"],ZoneInfo("Europe/Berlin"))))!=day):
            return None
    if at>prediction[2]:
        return "Restzeit zu kurz"
    if prediction[3]=="wartet auf bestätigtes Medienende":
        backup=forecast.get("backup_finished")
        media=snap.get("media_finished")
        if (task["id"]!="neutarr_tail" or snap.get("backup_ok")!=day
                or snap.get("backup_finished")!=backup or type(backup) not in (int,float)
                or type(media) not in (int,float) or not 0<backup<=media<=at):
            return None
        return "bereit"
    return prediction[3]


@contextmanager
def _plan40_lock(*, skip_busy=False):
    # Lock the stable directory, not the atomically replaced request file.
    # Overlapping containers must not publish a pre-pause snapshot. Keep the
    # worker's own notification transactions independent of the GUI transaction.
    fd=os.open(managed40.REQUEST.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError as exc:
            if skip_busy:
                yield False
                return
            raise ValueError("Zeitplan wird gerade aktualisiert. Bitte erneut versuchen.") from exc
        yield True
    finally:
        os.close(fd)


def tick(ctx):
    ops=ctx["ops"]
    if managed40.selected():
        with _plan40_lock(skip_busy=True) as acquired:
            if not acquired:
                return
            cfg=ops.get("schedule",DEFAULTS)
            now=dt.datetime.fromtimestamp(ops.clock(),ZoneInfo(cfg["zone"]))
            return managed40.tick(ctx,cfg,now)
    cfg,now,snap,runs,checks,decisions=inspect(ctx)
    day=str(night(now))
    prior=ops.get("timeline",{})
    contact=ctx.get("host",host)
    plan=signature(cfg)
    for r in runs:
        if r["state"] in ("sent","unknown","running"):
            result=contact({"op":"result","id":r["id"]})
            state=result.get("state","unknown")
            if state in ("done","failed","unknown","running","deferred") and state!=r["state"]:
                with ops.transaction() as con:
                    con.execute("UPDATE runs SET state=?,stamp=? WHERE id=?",(state,ops.clock(),r["id"]))
                    ops.log(con,"maintenance22",r["id"],r["task"],state)
                if state in ("failed","unknown"):
                    ops.notify("run."+r["id"],"Auftrag prüfen · "+r["task"],"critical")
                if state=="done":
                    ops.notify("run."+r["id"],"Abschluss bestätigt · "+r["task"],"recovered")
    for task in cfg["tasks"]:
        name=task["id"]
        reason=decisions[name]
        if cfg["mode"]=="compare":
            observed=snap.get("observed",{}).get(name)
            # If the legacy process already occupies the resource, compare its actual
            # start against the immediately preceding independent plan, never itself.
            if (isinstance(observed,dict) and observed.get("decision")=="start"
                    and ("phase_states" in snap or task["deps"])
                    and name in snap.get("media36_tasks",[]) and host38.capability(snap.get("execution38"))):
                reason=_transition40(task,prior,plan,day,snap,observed)
                if reason is None:
                    continue
            elif (isinstance(observed,dict) and prior.get("plan")==plan and prior.get("night")==day
                    and prior.get("connected") and 0<=observed.get("at",0)-prior.get("at",0)<=60
                    and prior.get("decisions",{}).get(name) not in (None,"wartet auf Startzeit","done")):
                reason=prior["decisions"][name]
            elif reason in ("done","zurückgestellt"):
                # Missing the independent prediction cannot establish a match.
                continue
            if (not cfg["paused"] and safe(snap,ops.clock()) and snap.get("timer_active") is True and task["enabled"]
                    and isinstance(observed,dict) and observed.get("night")==day
                    and abs(ops.clock()-observed.get("at",0))<=60 and observed.get("decision") in ("start","wait")
                    and reason not in ("inaktiv","wartet auf Startzeit","Hostfreigabe fehlt","done")):
                with ops.transaction() as c:
                    c.execute("""INSERT INTO comparisons VALUES(?,?,?,?,?,?)
                        ON CONFLICT(night,task,plan) DO UPDATE SET
                        verdict=excluded.verdict,observed=excluded.observed,stamp=excluded.stamp
                        WHERE comparisons.verdict=comparisons.observed AND
                        (excluded.verdict<>excluded.observed OR excluded.observed='start')""",
                              (day,name,plan,"start" if reason=="bereit" else "wait",observed["decision"],ops.clock()))
            continue
        if snap.get("compare_only40") is True:
            continue
        if reason not in ("bereit","Rückstellung prüfen") or snap.get("inflight") is not False or snap.get("timer_active") is not False or snap.get("owner")!=ops.get("owner",plan):
            continue
        if any(r["state"] in ("sent","running","unknown") for r in runs):
            continue
        attempt=1+sum(r["task"]==name for r in runs)
        job=digest([day,name,attempt])
        if name in snap.get("completed",{}).get(day,[]):
            state="done"
        else:
            state="sent"
        # Acquire before reserving an ID. If an importer owns the lock,
        # no host request exists and the next tick can safely retry.
        imports=ctx.get("import_lock") if state=="sent" and {"disks","media"}.intersection(task["resources"]) else None
        with (imports() if imports else nullcontext(True)) as available:
            if not available:
                decisions[name]="Medienimport läuft"
                continue
            with ops.transaction() as con:
                if con.execute("SELECT 1 FROM runs WHERE state IN ('sent','running','unknown')").fetchone():
                    break
                if not con.execute("INSERT OR IGNORE INTO runs VALUES (?,?,?,?,?,?,?)",
                                   (job,day,name,state,ops.clock(),reason,plan)).rowcount:
                    continue
                ops.log(con,"maintenance22",job,name,state)
            if state=="sent":
                _,before,finish=span(task,cfg,night(now),now.tzinfo)
                deadline=min(finish,now.timestamp()+task["duration"]*60)
                if reason=="Rückstellung prüfen":
                    before=now.timestamp()+60
                    deadline=now.timestamp()+min(2,task["duration"])*60
                request={"op":"execute","id":job,"task":name,"night":day,"attempt":attempt,"plan":ops.get("owner",plan),
                         "fingerprint":digest(template(task)), "minutes":max(1,math.ceil((deadline-now.timestamp())/60)),
                         "before":before,"deadline":deadline}
                if host38.capability(snap.get("execution38")):
                    request["authority38"]=snap["execution38"]["session"]
                response=contact(request)
        if state=="sent":
            if response.get("state")=="rejected":
                # Explicit negative acknowledgement before submission. No write can
                # have run, therefore no uncertain receipt and no global deadlock.
                with ops.transaction() as con:
                    con.execute("DELETE FROM runs WHERE id=? AND state='sent'",(job,))
                    ops.log(con,"maintenance22",job,name,"rejected")
                ops.notify("rejected."+name,"Host lehnt Auftrag ab · "+name,"critical")
                decisions[name]="Host hat den Start abgelehnt"
                continue
            if response.get("state") in ("running","done","deferred"):
                ops.notify("rejected."+name,"Host hat Auftrag angenommen · "+name,"recovered")
            break
    forecast=_forecast40(cfg,now,snap,decisions)
    ops.put("timeline", {"at":ops.clock(),"night":day,"plan":plan,"decisions":decisions,
                         "connected":safe(snap,ops.clock()),"forecast40":forecast})
    from reports22 import deliver
    deliver(ctx,cfg,now)

def handle(action,payload,ctx):
    if action.startswith("problems68_"):
        import problems68
        return problems68.handle(action[len('problems68_'):], payload, ctx)
    if action.startswith("ntfy35_"):
        import ntfy35
        return ntfy35.handle(action[7:],payload,ctx)
    ops=ctx["ops"]
    cfg,now,snap,runs,checks,decisions=inspect(ctx)
    if action=="status":
        import notify24
        import night36
        import night65
        import night69
        import overview70
        try:
            observed=ctx.get("host",host)({"op":"night36"}) if snap.get("night36") is True else {}
        except (OSError,ValueError,KeyError):
            observed={}
        status40=managed40.read(ops.clock(),cfg) if managed40.selected() else None
        if status40:
            observed=managed40.inventory(observed,status40)
        # A sample taken during the second host call can be newer than the
        # decisions above. Check its age at receipt without allowing clock skew.
        received=dt.datetime.fromtimestamp(ops.clock(), now.tzinfo)
        data=night36.report(cfg,received,observed)
        native=set(snap.get("media36_tasks",[]))
        if native and not all(snap.get("approved_tasks",{}).get(t["id"])==digest(template(t))
                              for t in cfg["tasks"] if t["id"] in native and t["enabled"]):
            data["gaps"].append("Geänderte Medienvorlagen brauchen eine passende neue Hostfreigabe.")
        if not status40 and any(t["id"]=="neutarr_handoff" and t["enabled"] for t in cfg["tasks"]):
            if not any(r["task"]=="neutarr_handoff" and r["observed"]=="start" for r in checks):
                data["gaps"].append("Ein Startbeleg für die NeutArr-Übergabe fehlt. Eine automatische Übernahme bleibt gesperrt.")
        protected=data["protection"]

        report=dict(cfg["reports"],channels=[notify24.public(ch) for ch in cfg["reports"]["channels"]],
                    schema=notify24.schema())
        view=dict(cfg,reports=report)
        forecast=night65.view(ctx,cfg,snap,status40)
        advice=night69.display(ops,ctx,cfg,snap,status40,forecast,decisions)
        return {"config":view,"revision":digest(cfg),"plan":signature(cfg),"templates":TEMPLATES,
                "channels70":[{k:v for k,v in r.items() if k!="key"} for r in overview70.channels(ops)][:40],
                "fingerprints":{t["id"]:digest(template(t)) for t in cfg["tasks"]},
                "host":{k:snap.get(k) for k in ("timestamp","approved","approved_tasks","containers","owner","timer_active","last_ok",
                         "free_gib","backup","snapraid","storage","busy","heavy_busy","all_drives_running",
                         "downloads40","compare_only40","night62")},
                "night36":data,"managed40":status40,"night65":forecast,"night69":advice,"media62":music_limit62.view(ops),
                "execution38":None if status40 else execution_status(cfg,snap,runs,checks,ops),
                "protected":{"backup":protected["backup_time"],"snapraid":protected["snapraid_time"],
                             "storage":protected["retry_start"]},"today":str(night(now)),"decisions":decisions,"runs":runs,
                "comparison":checks,"preview":preview(cfg,now),"previous":bool(ops.get("previous"))}
    if action in ("suggest","summary69"):
        import night69
        return night69.manual(ctx,cfg,snap,decisions,payload,action=="summary69")
    if payload.get("revision")!=digest(cfg):
        raise ValueError("Zeitplan hat sich geändert. Bitte neu laden.")
    if action=="dependencies65":
        return __import__("night65").save(ctx,cfg,payload)
    if managed40.selected() and action not in ("reports","reports.test","pause","resume"):
        raise ValueError("Für dieses Hostprofil ist nur die Steuerung des gemeinsamen Zeitplans freigegeben.")
    if action=="probe38":
        if set(payload)!={"revision","confirm"} or payload["confirm"] is not True:
            raise ValueError("Ausführungsprüfung ausdrücklich bestätigen.")
        return _run_probe(ctx,snap,signature(cfg))
    new=cfg.copy()
    if action=="configure":
        if not set(payload["settings"]) <= (set(DEFAULTS)|{"protection36"})-{"mode","reports","tasks","paused"}:
            raise ValueError("Unzulässige Einstellung")
        new.update(payload["settings"])
    elif action=="preset36":
        import night36
        new=night36.merge(cfg,payload)
    elif action=="protected37":
        import night36
        if cfg["mode"]!="compare" or snap.get("night36") is not True:
            raise ValueError("Für die Übernahme sind der Vergleichsmodus und aktuelle Serverwerte erforderlich.")
        observed=ctx.get("host",host)({"op":"night36"})
        now=dt.datetime.fromtimestamp(ops.clock(),ZoneInfo(cfg["zone"]))
        new=night36.adopt(cfg,payload,now,observed)
    elif action=="reports":
        from reports22 import configure
        new["reports"]=configure(payload["settings"],cfg["reports"])
    elif action=="reports.test":
        from reports22 import test_channel
        return test_channel(cfg["reports"],payload)
    elif action=="upsert":
        t=task_definition(payload["task"])
        new["tasks"]=[r for r in cfg["tasks"] if r["id"]!=t["id"]]+[t]
        import night36
        if t["id"] in snap.get("media36_tasks",[]) or night36.native_template(t):
            night36.verify_task(t)
    elif action=="remove":
        new["tasks"]=[r for r in cfg["tasks"] if r["id"]!=payload["id"]]
    elif action in ("pause","resume"):
        new["paused"]=action=="pause"
    elif action=="restore":
        new=ops.get("previous")
        if not new:
            raise ValueError("Kein älterer Stand vorhanden")
        new=dict(new,paused=True,mode=cfg["mode"])
    elif action in ("skip","retry"):
        name=payload["id"]
        if name not in decisions:
            raise ValueError("Unbekannte Aufgabe")
        day=str(night(now))
        previous=[r for r in runs if r["task"]==name]
        with ops.transaction() as con:
            if action=="skip" and not previous:
                con.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?)",
                            (digest([day,name,1]),day,name,"skipped",ops.clock(),"heute auslassen",signature(cfg)))
            elif action=="retry" and previous and previous[-1]["state"]=="failed":
                con.execute("UPDATE runs SET state='retry' WHERE id=? AND state='failed'", (previous[-1]["id"],))
            else:
                raise ValueError("Nur bestätigte Fehlschläge dürfen wiederholt werden")
        return {"ok":True}
    elif action=="recompare":
        if cfg["mode"]!="compare" or not cfg["paused"]:
            raise ValueError("Für einen neuen Vergleich zuerst den Vergleichsmodus pausieren")
        with ops.transaction() as con:
            plan=signature(cfg)
            ops.log(con,"maintenance22",plan,"Vergleich neu beginnen","done")
            # Retain evidence using a new archive key. An older match can never
            # approve a launch in the fresh comparison period.
            con.execute("UPDATE comparisons SET plan=? WHERE plan=?",(digest([plan,"archived",ops.clock()]),plan))
            ops.put("timeline",{},con)
        return {"ok":True}
    elif action=="activate":
        plan=signature(cfg)
        if snap.get("compare_only40") is True:
            raise ValueError("Die Serverbrücke erlaubt nur den Vergleich.")
        if _unknown_downloads40(snap):
            raise ValueError("Für die Übernahme fehlt ein aktueller Downloadstatus.")
        if "execution38" in snap or os.getenv("BA38_EXEC_SOCKET"):
            proof=execution_status(cfg,snap,runs,checks,ops)
            if proof["mode"]!="host" or not proof["test"] or proof["required"]!=proof["verified"]:
                raise ValueError("Aktueller Prüfbeleg der Ausführungsbrücke fehlt.")
        # Compare actual decisions, not just elapsed wall time.
        if set(snap.get("media36_tasks",[])) & {t["id"] for t in cfg["tasks"] if t["enabled"]}:
            import night36
            night36.verify_native(cfg,snap["media36_tasks"])
        required={t["id"] for t in cfg["tasks"] if t["enabled"]}
        if "approved_tasks" in snap and (not isinstance(snap["approved_tasks"],dict) or any(
                snap["approved_tasks"].get(t["id"])!=digest(template(t)) for t in cfg["tasks"] if t["enabled"])):
            raise ValueError("Hostfreigaben für alle aktiven Aufgaben prüfen")
        with ops.transaction(False) as con:
            mismatch=con.execute("SELECT 1 FROM comparisons WHERE plan=? AND verdict<>observed LIMIT 1",(plan,)).fetchone()
        if (mismatch or any(r["state"] in ("sent","unknown","running") for r in runs)
                or not required or not required.issubset({r["task"] for r in checks if r["observed"]=="start"})
                or any(r["verdict"]!=r["observed"] for r in checks)
                or not safe(snap,ops.clock()) or snap.get("last_ok") is not True
                or snap.get("timer_active") is not False or snap.get("owner")!=plan or snap.get("inflight") is not False):
            raise ValueError("Parallelvergleich oder bestätigte Hostübergabe fehlt")
        new.update(mode="active",paused=False)
    elif action=="compare":
        if not cfg["paused"] or any(r["state"] in ("sent","unknown","running") for r in runs):
            raise ValueError("Zuerst pausieren und laufende Aufträge klären")
        new["mode"]="compare"
    else:
        raise ValueError("Unbekannte Aktion")
    new=validate(new)
    if cfg["mode"]=="active" and signature(new)!=signature(cfg):
        raise ValueError("Vor einer Planänderung zuerst pausieren und in den Vergleichsmodus wechseln")
    managed=managed40.selected()
    with (_plan40_lock() if managed else nullcontext()), ops.transaction() as con:
        if digest(ops.get("schedule",DEFAULTS,con))!=payload["revision"]:
            raise ValueError("Stand veraltet")
        if action in ("compare","activate","preset36","protected37") and con.execute(
                "SELECT 1 FROM runs WHERE state IN ('sent','unknown','running') LIMIT 1").fetchone():
            raise ValueError("Zuerst laufende Aufträge klären")
        if action=="activate":
            ops.put("owner",plan,con)
        if action in ("configure","upsert","remove","reports","preset36","protected37"):
            ops.put("previous",cfg,con)
        if action in ("reports","restore"):
            import direct25
            ops.put(direct25.STORE,{},con)
        ops.put("schedule",new,con)
        if managed:
            # A failed publication must roll back the GUI change as well.
            managed40.write(new)
    return {"ok":True}
