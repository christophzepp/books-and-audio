"""Local time schedules, host-approved templates and side-effect-free comparison."""
import datetime as dt
from contextlib import nullcontext
import json
import os
import re
import socket
from zoneinfo import ZoneInfo
from operations22 import dump, digest

DEFAULTS = dict(zone="Europe/Berlin", start="22:00", media_end="00:00", heavy_end="02:30",
                latest="03:15", end="03:30", tdarr_queue="23:15", tdarr_encode="23:50",
                tdarr_end="00:00", interval=30, min_free=200, mode="compare", paused=False,
                tasks=[], reports={"daily":"08:00", "weekly":"", "channels":[]})
PROTECTED = {"backup":"01:30", "snapraid":"04:00", "storage":"04:15"}
TEMPLATES = ("neutarr","tdarr","tubearchivist","lidarr","sonarr","radarr","sportarr","readarr",
             "chaptarr","bookorbit","books","janitorr","bazarr","autopulse","jellyfin","audiobookshelf")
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
    return t


def validate(config):
    if set(config)!=set(DEFAULTS) or config["mode"] not in ("compare","active"):
        raise ValueError("Unbekannte Einstellung")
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


def host(req):
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(3)
            s.connect(os.getenv("BA22_HOST_SOCKET","/host-bridge/agent.sock"))
            s.sendall(dump(req)+b"\n")
            response=json.loads(s.makefile("rb").readline(262144))
            if isinstance(response,dict):
                return response
    except (OSError,ValueError):
        pass
    return {}


def safe(snapshot, stamp):
    return (isinstance(snapshot,dict) and isinstance(snapshot.get("timestamp"),(int,float))
            and 0<=stamp-snapshot["timestamp"]<=60 and all(snapshot.get(k) is False for k in PROTECTED))


def media_allowed(ctx, maintenance=False):
    ops=ctx["ops"]
    cfg=ops.get("schedule",DEFAULTS)
    now=dt.datetime.fromtimestamp(ops.clock(),ZoneInfo(cfg["zone"]))
    snapshot=ctx.get("host",host)({"op":"status"})
    if not safe(snapshot,ops.clock()) or cfg["paused"] or snapshot.get("heavy_busy") is not False or snapshot.get("inflight") is not False:
        return False
    if not isinstance(snapshot.get("busy"),list) or set(snapshot["busy"]) & {"disks","media"}:
        return False
    local=(now.hour*60+now.minute-720)%1440
    return (offset(cfg["start"])<=local<offset(cfg["media_end"]) or
            (not maintenance and snapshot.get("all_drives_running") is True))


def span(t, cfg, day, tz):
    limit = cfg["heavy_end"] if "disks" in t["resources"] else cfg["end"]
    if "tdarr" in t["target"].lower():
        limit = min(limit, cfg[{"import":"tdarr_queue","run":"tdarr_encode"}.get(t["action"],"tdarr_end")],key=offset)
    finish = when(day,limit,tz).timestamp()
    latest = when(day,min(t["latest"],cfg["latest"],key=offset),tz).timestamp()
    return when(day,t["start"],tz).timestamp(), min(latest, finish-t["duration"]*60), finish


def decide(t,cfg,now,snap,completed):
    day=night(now)
    ts=now.timestamp()
    start,latest,end=span(t,cfg,day,now.tzinfo)
    if not t["enabled"] or day.weekday() not in t["days"]:
        return "inaktiv"
    if cfg["paused"]:
        return "Planung pausiert"
    if ts<start:
        return "wartet auf Startzeit"
    if ts>latest:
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
    if "neutarr" in t["target"].lower() and snap.get("free_gib",0)<cfg["min_free"]:
        return "Platzreserve unterschritten"
    if "disks" in t["resources"]:
        if snap.get("heavy_busy") is not False:
            return "Plattenarbeit läuft oder ungeklärt"
        if ts<when(day,cfg["start"],now.tzinfo).timestamp() and snap.get("all_drives_running") is not True:
            return "Plattenruhe"
    if not isinstance(snap.get("busy"),list):
        return "Ressourcenstatus fehlt"
    if (set(t["resources"]) | {t["target"]}) & set(snap["busy"]):
        return "Wiedergabe oder Ressource belegt"
    return "bereit"


def preview(cfg,now):
    rows=[]
    for days in range(7):
        day=night(now)+dt.timedelta(days=days)
        slots=[]
        for t in cfg["tasks"]:
            if not t["enabled"] or day.weekday() not in t["days"]:
                continue
            start,last,end=span(t,cfg,day,now.tzinfo)
            overlap=[r["id"] for r in slots if start<r["finish"] and start+t["duration"]*60>r["start"]
                     and set(r["resources"]) & set(t["resources"])]
            row=dict(id=t["id"],night=str(day),start=start,latest=last,finish=start+t["duration"]*60,
                     overlap=overlap,resources=t["resources"],budget=last>=start,margin=int((end-start)/60)-t["duration"])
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
    last={r["task"]:r for r in runs}
    decisions={}
    for task in cfg["tasks"]:
        name=task["id"]
        reason=decide(task,cfg,now,snapshot,done)
        if name in done:
            reason="done"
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


def tick(ctx):
    ops=ctx["ops"]
    cfg,now,snap,runs,checks,decisions=inspect(ctx)
    day=str(night(now))
    prior=ops.get("timeline",{})
    contact=ctx.get("host",host)
    plan=signature(cfg)
    for r in runs:
        if r["state"] in ("sent","unknown","running"):
            result=contact({"op":"result","id":r["id"]})
            state=result.get("state","unknown")
            if state in ("done","failed","unknown","running") and state!=r["state"]:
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
            if (isinstance(observed,dict) and prior.get("plan")==plan and prior.get("night")==day
                    and prior.get("connected") and 0<=observed.get("at",0)-prior.get("at",0)<=60
                    and prior.get("decisions",{}).get(name) not in (None,"wartet auf Startzeit","done")):
                reason=prior["decisions"][name]
            elif name in snap.get("completed",{}).get(day,[]):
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
        if reason!="bereit" or snap.get("inflight") is not False or snap.get("timer_active") is not False or snap.get("owner")!=ops.get("owner",plan):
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
                response=contact({"op":"execute","id":job,"task":name,"night":day,"attempt":attempt,"plan":ops.get("owner",plan),
                         "fingerprint":digest(template(task)), "minutes":task["duration"],
                         "before":span(task,cfg,night(now),now.tzinfo)[1]})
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
            if response.get("state") in ("running","done"):
                ops.notify("rejected."+name,"Host hat Auftrag angenommen · "+name,"recovered")
            break
    ops.put("timeline", {"at":ops.clock(),"night":day,"plan":plan,"decisions":decisions,"connected":safe(snap,ops.clock())})
    from reports22 import deliver
    deliver(ctx,cfg,now)

def handle(action,payload,ctx):
    if action.startswith("ntfy35_"):
        import ntfy35
        return ntfy35.handle(action[7:],payload,ctx)
    ops=ctx["ops"]
    cfg,now,snap,runs,checks,decisions=inspect(ctx)
    if action=="status":
        import notify24

        report=dict(cfg["reports"],channels=[notify24.public(ch) for ch in cfg["reports"]["channels"]],
                    schema=notify24.schema())
        view=dict(cfg,reports=report)
        return {"config":view,"revision":digest(cfg),"plan":signature(cfg),"templates":TEMPLATES,
                "fingerprints":{t["id"]:digest(template(t)) for t in cfg["tasks"]},
                "host":{k:snap.get(k) for k in ("timestamp","approved","approved_tasks","containers","owner","timer_active","last_ok",
                         "free_gib","backup","snapraid","storage","busy","heavy_busy","all_drives_running")},
                "protected":PROTECTED,"today":str(night(now)),"decisions":decisions,"runs":runs,
                "comparison":checks,"preview":preview(cfg,now),"previous":bool(ops.get("previous"))}
    if action=="suggest":
        return ctx["ai"]("maintenance.schedule",{"title":"Nachtlauf","context":str(decisions)[:1500]})
    if payload.get("revision")!=digest(cfg):
        raise ValueError("Zeitplan hat sich geändert. Bitte neu laden.")
    new=cfg.copy()
    if action=="configure":
        if not set(payload["settings"]) <= set(DEFAULTS)-{"mode","reports","tasks","paused"}:
            raise ValueError("Unzulässige Einstellung")
        new.update(payload["settings"])
    elif action=="reports":
        from reports22 import configure
        new["reports"]=configure(payload["settings"],cfg["reports"])
    elif action=="reports.test":
        from reports22 import test_channel
        return test_channel(cfg["reports"],payload)
    elif action=="upsert":
        t=task_definition(payload["task"])
        new["tasks"]=[r for r in cfg["tasks"] if r["id"]!=t["id"]]+[t]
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
        # Compare actual decisions, not just elapsed wall time.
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
    with ops.transaction() as con:
        if digest(ops.get("schedule",DEFAULTS,con))!=payload["revision"]:
            raise ValueError("Stand veraltet")
        if action in ("compare","activate") and con.execute(
                "SELECT 1 FROM runs WHERE state IN ('sent','unknown','running') LIMIT 1").fetchone():
            raise ValueError("Zuerst laufende Aufträge klären")
        if action=="activate":
            ops.put("owner",plan,con)
        if action in ("configure","upsert","remove","reports"):
            ops.put("previous",cfg,con)
        if action in ("reports","restore"):
            import direct25
            ops.put(direct25.STORE,{},con)
        ops.put("schedule",new,con)
    return {"ok":True}
