"""Evidence-bound repair queue. An interrupted write needs reconciliation."""
import contextlib
import diagnosis69
import fcntl
import json
import os
import re
import threading
import uuid
from operations22 import digest, dump

MODES = ("off", "observe", "review", "auto")
CONFIG = "problems68.policy"
LEDGER = "problems68.ledger"
DEFAULT = dict(media="observe", catalog="off", server="observe", library="off", night="off", ai="off",
               interval=60, limit=12, audio="de", subtitles="en", master="arr", master_episode="inherit", master_movie="inherit",
               allow_remux=False, allow_replace=False, allow_bazarr=False, allow_refresh=False)
VIDEO = ("media", "catalog")
AREAS = (*VIDEO, "server", "library", "night")
RULES = {"remux":"allow_remux","replace":"allow_replace","bazarr":"allow_bazarr",
         "refresh":"allow_refresh", "metadata":"allow_refresh"}
WAKE = threading.Event()


def validate(d):
    if not isinstance(d,dict) or set(d)!=set(DEFAULT):
        raise ValueError("Unvollständige Reparaturregeln")
    for k,v in DEFAULT.items():
        if type(d[k])!=type(v) or (k in (*AREAS,"ai") and d[k] not in MODES):
            raise ValueError("Ungültige Reparaturregel")
    if any(d[k] not in ("off","observe") for k in ("library","night")):
        raise ValueError("Für Nachtlauf und Bibliotheken ist nur Beobachtung möglich")
    if not (5<=d["interval"]<=1440 and 1<=d["limit"]<=100):
        raise ValueError("Intervall oder Auftragsgrenze außerhalb des zulässigen Bereichs")
    if any(d[k] not in ("inherit","arr","jellyfin","nfo") for k in ("master_episode","master_movie")):
        raise ValueError("Katalogquelle für Serien oder Filme prüfen")
    if d["master"] not in ("arr","jellyfin","nfo") or not all(
        re.fullmatch("[a-z]{2,3}",d[k]) for k in ("audio","subtitles")):
        raise ValueError("Sprache oder führenden Katalog prüfen")
    return d.copy()


def policy(o,con=None):
    raw=o.get(CONFIG,DEFAULT,con)
    if isinstance(raw,dict) and set(raw)==set(DEFAULT)-{"library","night"}:
        raw=dict(raw,library="off",night="off")
    return validate(raw)


def grant_valid(row,cfg):
    if row.get("grant")==digest([row["proof"],cfg]):
        return True
    if cfg["library"]=="off" and cfg["night"]=="off" and row["area"] in VIDEO:
        legacy={k:v for k,v in cfg.items() if k not in ("library","night")}
        return row.get("grant")==digest([row["proof"],legacy])
    return False


def clean(text,n=400):
    value=re.sub(r'(?i)https?://\S+|\b(?:api.?key|password|token|secret|bearer|passwort)[\s:= ]+\S+', '…', str(text))
    return ' '.join(value.split())[:n]


def example(book,row):
    return book.get("examples",{}).get(diagnosis69.similarity(row["item"],row["area"]))


def remember(book,row,now):
    if row["state"]!="resolved" or not (row.get("receipt") or {}).get("verified"):
        raise ValueError("Für Lernhinweise ist ein bestätigtes Ergebnis erforderlich")
    key=diagnosis69.similarity(row["item"],row["area"])
    saved=book.setdefault("examples",{})
    if key in saved:
        raise ValueError("Es gibt bereits einen bestätigten Lernhinweis")
    if len(saved)>=256:
        raise ValueError("Zuerst einen Lernhinweis entfernen")
    if not row["receipt"].get("performed") or not row["item"].get("proposal"):
        raise ValueError("Keine ausgeführte Korrektur belegt")
    saved[key]=dict(at=now,source=row["id"],reason=diagnosis69.safe(row["item"]["reason"],160),
                    proposal=diagnosis69.safe(row["item"]["proposal"],180),rev=row["rev"])
    note="Geprüfte Korrektur als Hinweis für vergleichbare Befunde bestätigt"
    record(row,"resolved",note,now)


def public(row,book=None):
    item=row["item"]
    obj={k:row.get(k) for k in ("id","area","first","at","seen","state","attempts","note","history","ai","rev","receipt","outcome","evaluations")}
    obj.update({k:clean(item.get(k,"")) for k in ("title","reason","proposal","action","risk","duration","cost")})
    if row.get("transient"):obj["transient"]=True
    obj["evidence"]=clean(json.dumps(item.get("evidence",{}),ensure_ascii=False),900)
    if row["area"]=="library":
        if row["state"] not in ("resolved","running") and item.get("task")=="podcasts.match":
            obj["canRetire71"]=True
        job=(item.get("details") or {}).get("job70")
        if (row["state"]!="resolved" and item.get("task")=="music.import" and
                isinstance(job,str) and re.fullmatch(r"[a-zA-Z0-9._:-]{1,128}",job)):
            obj["job70"]=job
        meta=item.get("metadata") or {}
        obj["metadata"]={k:diagnosis69.safe(meta[k],120) for k in ("artist","series","title") if meta.get(k)}
    import links71
    obj["page71"]=links71.page(item)
    obj.update(links71.inbox(item))
    if row["area"]=="server" and item.get("category")=="report":
        obj["reports70"]=True
    saved=example(book or {},row)
    obj.update(task=diagnosis69.task_for(item,row["area"]),learned=saved,
               canLearn=bool(row["state"]=="resolved" and (row.get("receipt") or {}).get("verified")
                             and row["receipt"].get("performed") and item.get("proposal") and not saved))
    return obj


def read(o,c=None):
    return o.get(LEDGER,{"items":{},"scans":{},"due":{}},c)


def record(row,state,note,now):
    row.update(at=now,state=state,note=clean(note),rev=digest([row.get("rev"),now,state,note]))
    row["history"]=(row.get("history",[])+[{"at":now,"state":state,"message":clean(note)}])[-16:]

def enrich_legacy_video(row,item,proof,cfg):
    """Beta 68 already covered all streams and duration via details.proof."""
    additions={"check","duration_seconds","audio_tracks"}
    if (row["area"]!="media" or not item["key"].startswith("video63.") or
            not item.get("details",{}).get("proof") or row["state"] not in ("approved","waiting") or
            not grant_valid(row,cfg) or not additions.issubset(item["evidence"])):
        return False
    old=dict(item,evidence={k:v for k,v in item["evidence"].items() if k not in additions})
    if old!=row.get("item") or row["proof"]!=digest([old[k] for k in ("action","reason","risk","details","evidence")]):
        return False
    row.update(item=item,proof=proof,grant=digest([proof,cfg]),ai=None,ai_retry=0,ai_attempts=0,
               rev=digest([row["rev"],proof]))
    return True


CAPACITY = 1500
WAITING = "problems72.waiting."


def _limited(book, area):
    # The scanner itself and the capacity message always have dedicated slots.
    pinned = {v["source"] for v in book.get("examples",{}).values()}
    ordinary = [r for r in book["items"].values()
                if not r["item"]["key"].startswith(("scanner69.","capacity72."))]
    closed = sorted((r for r in ordinary if r["state"]=="resolved" and r["id"] not in pinned),
                    key=lambda r:r["at"], reverse=True)
    return max(0,CAPACITY-len(ordinary)), closed


def _capacity(area,count):
    item = scanner_case(area)
    item.update(key="capacity72."+area, title=item["title"]+" · Rückstau",
                reason=f"{count} weitere Befunde warten auf freie Plätze." if count else "Rückstau abgearbeitet.",
                proposal="Offene Fälle prüfen. Vorgemerkte Befunde bleiben bis zur erneuten Prüfung geschützt.",
                evidence=dict(code="capacity",count=count),state="open" if count else "resolved")
    return item


def observe(o,area,findings,cfg):
    changed=[]
    now=int(o.clock())
    with o.transaction() as con:
        if policy(o,con)!=cfg:return
        book=read(o,con)
        recs=book["items"]
        waiting = book.setdefault("backlog72",{}).setdefault(area,{})
        remaining, closed = _limited(book,area)
        findings = list(findings)
        # Revisit queued observations in arrival order. Never replay a write from
        # stale evidence. A current scan must first replace the read-only placeholder.
        current = {digest([area,x["key"]]) for x in findings if isinstance(x,dict) and x.get("key")}
        candidates = sorted(waiting, key=waiting.get)[:min(64, remaining+len(closed))]
        queued = []
        for rid in candidates:
            if rid not in current:
                saved = o.get(WAITING+rid,None,con)
                if saved:
                    queued.append(dict(saved,action="review",risk="read",
                        reason="Vorgemerkter Befund. Erneute Prüfung erforderlich.",
                        proposal="Aktuelle Prüfung abwarten.",details={},evidence={"code":"waiting72"}))
        # A fresh resolution in this batch can free a slot for a new finding.
        batch = queued + findings
        for index in range(len(batch)+1):
            item = batch[index] if index<len(batch) else _capacity(area,len(waiting))
            if not isinstance(item,dict) or not item.get("key") or len(dump(item))>48000:
                raise ValueError("Prüfergebnis ohne eindeutige Kennung oder zu groß")
            rid=digest([area,item["key"]])
            row=recs.get(rid)
            good=item.get("state")=="resolved"
            reserved=item["key"] in ("capacity72."+area, "scanner69."+area)
            if good and not row:
                if rid in waiting:
                    del waiting[rid]
                    con.execute("DELETE FROM kv WHERE k=?", (WAITING+rid,))
                continue
            if row and row["state"]=="running":continue
            if row and item.get("category")=="report":
                # A concurrent scan may still hold the previous channel result.
                last=max(row["item"].get("evidence",{}).get("seq",0),
                         ((row.get("receipt") or {}).get("evidence") or {}).get("seq",0))
                if item["evidence"]["seq"] < last:continue
            if not row:
                if not reserved:
                    while closed and closed[-1]["state"]!="resolved":
                        closed.pop()
                    if remaining:
                        remaining -= 1
                    elif closed:
                        recs.pop(closed.pop()["id"])
                    else:
                        waiting.setdefault(rid,now)
                        o.put(WAITING+rid,item,con)
                        continue
                if rid in waiting:
                    del waiting[rid]
                    con.execute("DELETE FROM kv WHERE k=?", (WAITING+rid,))
                row=recs[rid]=dict(id=rid,first=now,area=area,attempts=0,state="new")
            row["seen"]=now
            proof=digest([item.get(k) for k in ("action","reason","risk","details","evidence")])
            if item.get("task") or item.get("metadata"):
                proof=digest([proof,item.get("task"),item.get("metadata")])
            if good:
                if row["state"]!="resolved":
                    if item.get("category")=="incident":
                        row["item"]["notices71"]=item.get("notices71",[])
                        if not item.get("dav71"):
                            row["item"].pop("dav71",None)
                    record(row,"resolved",item.get("reason") or "Durch erneute Prüfung bestätigt",now)
                    row["checked"]=proof
                    row["receipt"]=dict(at=now,state="resolved",source="scan",verified=True,
                                        message=row["note"],proof=proof,evidence=item.get("evidence",{}),
                                        decision=row.get("decision"),performed=bool((row.get("receipt") or {}).get("performed")))
                    row.pop("outcome",None)
                    if not reserved and rid not in {v["source"] for v in book.get("examples",{}).values()}:
                        closed.insert(0,row)
                    changed.append((rid,"resolved",item.get("title","")))
                continue
            if row.get("proof")==proof and row["state"]!="resolved":
                for link in ("monitor71","ref71","page71","notices71","dav71"):
                    if link in item:
                        row["item"][link]=item[link]
                continue
            if row["state"]=="uncertain":continue
            if enrich_legacy_video(row,item,proof,cfg):continue
            previous=row["state"]
            row.update(item=item,proof=proof,attempts=0,ai=None,retry=0,receipt=None,outcome=None)
            for field in ("grant","decision","ai_busy","ai_lease","ai_attempts","ai_retry"):
                row.pop(field,None)
            # No escalation from an expired approval to an automatic write.
            state={"held":"held","manual":"manual","approved":"manual","failed":"manual"}.get(previous,"review")
            if previous=="approved" and cfg[area]!="auto":
                state="review"
            record(row,state,item.get("reason","Befund prüfen"),now)
            changed.append((rid,"review",item.get("title","")))
        o.put(LEDGER,book,con)
    if area not in VIDEO:return len(waiting)
    for rid,state,title in changed:
        if state=="resolved":
            o.notify("repaired68."+rid, "Erneut geprüft und behoben · "+clean(title,130))
        elif cfg[area]!="off" and area!="server":
            o.notify("found68."+rid, "Zur Prüfung · "+clean(title,130))


    return len(waiting)


def allowed(item,cfg):
    if item.get("action") in ("review","none","manual",None,""):return False
    if item.get("risk")=="read":return item.get("action")=="probe"
    key=RULES.get(item.get("action"))
    return bool(key and cfg[key] and item.get("risk") in ("write","replace","delete"))


def options(cfg):
    roots=[v for v in os.environ.get("BA_VIDEO_ROOTS63","/data/tv:/data/movies").split(":") if v]
    return dict(cfg,roots=roots,mappings=json.loads(os.environ.get("BA_VIDEO_MAPPINGS63","{}")))


def adapter(area):
    import importlib
    return importlib.import_module({"media":"media63","catalog":"catalog64","server":"server67",
                                    "night":"night69","library":"media69"}[area])


def diagnose(ctx,row,learned=None,outcome=False):
    return diagnosis69.advise(ctx,row["item"],row["area"],row["state"],row.get("history"),
                              revision=[row["proof"],row["rev"]],learned=learned,
                              receipt=row.get("receipt"),outcome=outcome)


def _ai_policy(ctx,row,cache=None):
    task=diagnosis69.task_for(row["item"],row["area"])
    if "ai_incident" not in ctx or "root" not in ctx:
        return digest([task,"local","ai_incident" in ctx])
    if cache is not None and task in cache:return cache[task]
    try:
        import ai22
        token=ai22.diagnosis_policy(ctx,task,include_limits=True)
    except Exception:
        # An inaccessible policy is not proof of a change and must not stop
        # the independent scanner or authorize another automatic evaluation.
        token=None
    if cache is not None:cache[task]=token
    return token


def _route_policy(policy, result=None):
    if not isinstance(policy,dict):
        return policy
    code=(result or {}).get("code")
    return policy[code if code in ("budget","price") else "route"]


def due(row,now,token=None):
    token=_route_policy(token,row.get("ai"))
    if row.get("ai_busy",0)>now:return False
    if row.get("ai") is None:return True
    if token and token!=row.get("ai_policy72"):
        # Migrate old blocked cases once. Do not spend money re-evaluating
        # successful pre-upgrade decisions with no stored route identity.
        if row.get("ai_policy72") or row["ai"].get("code") in ("off","denied","probe","stream","profile","stale","price","budget"):
            return True
    return 0<row.get("ai_retry",0)<=now


def assess(ctx,cfg,selected,*,automatic=False,outcome=False):
    o=ctx["ops"]
    rid=selected["id"]
    now=int(o.clock())
    token=None if outcome else _ai_policy(ctx,selected)
    if automatic and token is None:return
    with o.transaction() as con:
        book=read(o,con)
        row=book["items"].get(rid)
        if not row or selected["rev"]!=row["rev"] or cfg!=policy(o,con):return
        if cfg["ai"] not in ("review","auto") or cfg[row["area"]]=="off":return
        if row["state"]=="running" or row.get("ai_busy",0)>now:return
        if outcome:
            if not row.get("receipt"):return
        elif row["state"]=="resolved":return
        if automatic and (cfg["ai"]!="auto" or not due(row,now,token)):return
        learned=example(book,row)
        lease=uuid.uuid4().hex
        row.update(ai_busy=now+900,ai_lease=lease)
        o.put(LEDGER,book,con)
    try:
        result=diagnose(ctx,row,learned,outcome)
    except Exception:
        result=dict(ok=False,code="failed",text="Diagnose konnte nicht überprüft werden.",at=now)
    token=_route_policy(token,result)
    unchanged=outcome or token==_route_policy(_ai_policy(ctx,row),result)
    with o.transaction() as con:
        book=read(o,con)
        current=book["items"].get(rid)
        if not current or current.get("ai_lease")!=lease:return
        current.pop("ai_busy")
        current.pop("ai_lease")
        if (unchanged and row["rev"]==current["rev"] and cfg==policy(o,con) and example(book,current)==learned):
            key="outcome" if outcome else "ai"
            if not outcome:
                tries=current.get("ai_attempts",0)+1 if automatic and current.get("ai_policy72")==token else 1
                code=result.get("code","")
                transient=code in diagnosis69.RETRYABLE or code.startswith("http_5")
                retry=int(o.clock())+300*2**(tries-1) if transient and tries<3 else 0
                current.update(ai_attempts=tries,ai_retry=retry,ai_policy72=token)
                if retry:result["retry"]=retry
            current[key]=result
            audit={k:v for k,v in result.items() if k in ("at","code","task","model","cached","basis","cost")}
            current["evaluations"]=(current.get("evaluations",[])+[audit])[-8:]
            o.put(LEDGER,book,con)
            return True
        o.put(LEDGER,book,con)


def decide(ctx,cfg,selected,ai=False):
    if ai:return assess(ctx,cfg,selected)
    o=ctx["ops"]
    rid=selected["id"]
    now=int(o.clock())
    with o.transaction() as c:
        book=read(o,c)
        row=book["items"].get(rid)
        if not row or selected["rev"]!=row["rev"] or cfg!=policy(o,c):return
        area=row["area"]
        item=row["item"]
        if area not in VIDEO or cfg[area] not in ("review","auto") or not allowed(item,cfg):return
        if row["state"] not in ("approved","review","waiting") or row.get("retry",0)>now:return
        if row["state"]=="review" and cfg[area]!="auto":return
        if row["state"] in ("approved","waiting") and not grant_valid(row,cfg):return
        if row["attempts"]>=4:
            record(row,"failed","Vier Versuche erreicht. Erneute Entscheidung erforderlich.",now)
            o.put(LEDGER,book,c)
            return
        row["attempts"]+=1
        row["grant"]=digest([row["proof"],cfg])
        if row["state"]!="waiting":
            row["decision"]="approved" if row["state"]=="approved" else "automatic"
        record(row,"running","Prüfung der Freigabe und des aktuellen Bestands",now)
        o.put(LEDGER,book,c)
        rev=row["rev"]
    try:
        # Both adapters read the actual destination before returning resolved.
        result=adapter(area).execute(o,ctx,options(cfg),item)
        if result.get("state") not in ("resolved","review","failed","waiting") or not result.get("message"):
            raise ValueError("Kein Abschlussbeleg")
    except Exception as exc:
        result=dict(state="uncertain",message="Ausführung unterbrochen. Vor erneutem Start prüfen. "+type(exc).__name__)
    with o.transaction() as c:
        book=read(o,c)
        row=book["items"].get(rid)
        if not row or row.get("rev")!=rev:return
        status=result["state"]
        if status=="review":status="manual"
        now=int(o.clock())
        row["retry"]=now+min(3600,120*2**row["attempts"])
        if status=="waiting":book["due"][area]=min(book["due"].get(area,now+90),now+90)
        record(row,status,result["message"],now)
        row["receipt"]=dict(at=now,state=status,source="adapter",verified=status=="resolved",
                            message=row["note"],proof=row["proof"],decision=row.get("decision"),
                            evidence=result.get("evidence",{}),performed=bool(result.get("performed") is True
                            or (row.get("receipt") or {}).get("performed")))
        row.pop("outcome",None)
        if status in ("failed","manual","uncertain"):
            row.update(ai=None,ai_attempts=0,ai_retry=0)
        o.put(LEDGER,book,c)
    if status in ("resolved","failed","uncertain"):
        o.notify("repair68."+rid+"."+status,("Reparatur bestätigt" if status=="resolved" else
            "Reparatur prüfen")+" · "+clean(item.get("title",""),120))


def scan_result(o,area,message,count=0,delay=None):
    with o.transaction() as con:
        b=read(o,con)
        b["scans"][area]=dict(message=message,count=count,at=int(o.clock()))
        if delay is not None:b["due"][area]=int(o.clock())+delay
        o.put(LEDGER,b,con)

def scanner_case(area,error=None):
    labels={"server":"Server", "night":"Nachtlauf", "media":"Video", "catalog":"Katalog", "library":"Bibliothek"}
    issue="ok" if not error else ("access" if isinstance(error,PermissionError) else
          "timeout" if isinstance(error,TimeoutError) else "io" if isinstance(error,OSError) else
          "invalid" if isinstance(error,(TypeError,KeyError,ValueError)) else "failed")
    return dict(key="scanner69."+area, task="maintenance.repair", title="Prüfung · "+labels[area],
                reason="Prüfung wieder verfügbar" if not error else "Keine vollständige Prüfung · "+labels[area],
                details={},evidence=dict(code=issue,check="scanner"), action="review", risk="read",
                state="resolved" if not error else "open",
                proposal="Verfügbarkeit, Zugriff und Format der Prüfberichte kontrollieren.")


def tick(ctx,stop):
    o=ctx["ops"]
    cfg=policy(o)
    ai_policies={}
    for area in AREAS:
        if stop.is_set():return
        if cfg[area]=="off":continue
        ledger=read(o)
        now=int(o.clock())
        if ledger["due"].get(area,0)>now:continue
        if area in VIDEO and not ctx["media_allowed"]():
            scan_result(o,area,"Wartet auf freigegebenes Medienfenster und Leerlauf",delay=300)
            continue
        try:
            with (ctx["import_lock"]() if area in VIDEO else contextlib.nullcontext(True)) as acquired:
                if not acquired:continue
                opts=options(cfg) if area in VIDEO else cfg.copy()
                source=adapter(area)
                scan_ctx=ctx
                if area=="library":
                    scan_ctx=dict(ctx,series_progress72=lambda n:scan_result(o,"library","Teilprüfung · Hörspielfolgen",n))
                findings=list(source.scan(o,scan_ctx,opts))
                backlog=observe(o,area,findings+[scanner_case(area)],cfg)
                message=f"Teilprüfung · {backlog} Befunde vorgemerkt" if backlog else "Prüfung abgeschlossen"
                scan_result(o,area,message,len(findings),cfg["interval"]*60)
        except Exception as exc:
            scan_result(o,area,"Prüfung nicht vollständig · "+type(exc).__name__,delay=300)
            problem=scanner_case(area,exc)
            observe(o,area,[problem],cfg)
            row=read(o)["items"].get(digest([area,problem["key"]]))
            if cfg["ai"]=="auto" and row and row["state"]=="review" and due(row,now,_ai_policy(ctx,row,ai_policies)):
                assess(ctx,cfg,row,automatic=True)
            continue
        n=0
        if area=="night" and cfg["ai"]=="auto" and not stop.is_set():
            try:n=source.daily(o,ctx,opts)
            except Exception as exc:
                scan_result(o,area,"Tagesanalyse unvollständig · "+type(exc).__name__,len(findings))
        pending=sorted((r for r in read(o)["items"].values() if r["area"]==area and
                        r["state"] in ("review","waiting","approved","manual","failed","uncertain")
                        and r.get("retry",0)<=now),
                       key=lambda r:(r["state"]!="approved",r["at"]))
        for row in pending:
            if stop.is_set() or n>=cfg["limit"]:break
            if cfg["ai"]=="auto" and due(row,now,_ai_policy(ctx,row,ai_policies)):
                if assess(ctx,cfg,row,automatic=True):n+=1
                if n>=cfg["limit"] or stop.is_set():break
            if (area in VIDEO and row["state"] in ("review","approved","waiting")
                    and allowed(row["item"],cfg) and cfg[area] in ("auto","review")):
                if cfg[area]=="review" and row["state"]=="review":continue
                if not ctx["media_allowed"]():break
                with ctx["import_lock"]() as acquired:
                    if not acquired:break
                    decide(ctx,cfg,row)
                    n+=1


def run(ctx,stop):
    o=ctx["ops"]
    with (o.root/"review68.lock").open("a") as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return
        with o.transaction() as c:
            b=read(o,c)
            for row in b["items"].values():
                if row["state"]=="running":
                    record(row,"uncertain","Abbruch während der Ausführung. Ergebnis prüfen.",int(o.clock()))
            o.put(LEDGER,b,c)
        while not stop.is_set():
            try:tick(ctx,stop)
            except Exception as exc:print("Reparaturprüfung",type(exc).__name__,flush=True)
            WAKE.wait(30)
            WAKE.clear()


def view(o,p):
    cfg=policy(o)
    book=read(o)
    which=p.get("filter","open")
    skip=p.get("offset",0)
    if type(skip)!=int or skip<0 or which not in ("open","resolved","all",*AREAS):
        raise ValueError("Auswahl prüfen")
    import overview70
    rows=list(overview70.records(o,book))
    rows.sort(key=lambda r:r["at"],reverse=True)
    visible=[r for r in rows if which in ("all",r["area"]) or
             which=="open" and r["state"]!="resolved" or which=="resolved" and r["state"]=="resolved"]
    focus=p.get("focus70")
    if focus:
        pos=next((i for i,r in enumerate(visible) if r["id"]==focus),None)
        if pos is not None:skip=pos//40*40
    return dict(config=cfg,revision=digest(cfg),total=len(visible),offset=skip,
                open=sum(r["state"]!="resolved" for r in rows),scans=book["scans"],
                examples=[dict(v,key=k) for k,v in book.get("examples",{}).items()],
                entries=[dict(public(r,book),allowed=r["area"] in VIDEO and allowed(r["item"],cfg) and cfg[r["area"]] in ("review","auto"))
                         for r in visible[skip:skip+40]],server=adapter("server").status(o))

def handle(action,p,ctx):
    o=ctx["ops"]
    if action=="status":return view(o,p)
    if p.get("confirm") is not True:raise ValueError("Aktion ausdrücklich bestätigen")
    if action=="host":
        if p.get('revision')!=digest(policy(o)) or policy(o)["server"] not in ("review","auto"):
            raise ValueError("Hostaktion nicht freigegeben")
        return adapter("server").submit(ctx,p)
    with o.transaction() as con:
        cfg=policy(o,con)
        if p.get("revision")!=digest(cfg):raise ValueError("Regeln haben sich geändert. Bitte neu laden.")
        b=read(o,con)
        if action=="settings":
            updated=validate(p.get("settings"))
            if any(r["state"]=="running" for r in b["items"].values()):
                raise ValueError("Laufende Reparatur zuerst abschließen")
            if updated!=cfg:
                for r in b["items"].values():
                    if r["state"] in ("approved","waiting"):
                        record(r,"manual","Regeln geändert. Bitte erneut prüfen.",int(o.clock()))
                o.put(CONFIG,updated,con)
            b["due"]={}
        elif action=="forget":
            key=p.get("id","")
            saved=b.get("examples",{}).get(key)
            if not saved or saved["rev"]!=p.get("rev"):
                raise ValueError("Lernhinweis bereits geändert")
            del b["examples"][key]
            row=b["items"].get(saved["source"])
            if row and row["state"]=="resolved":
                record(row,"resolved","Lernhinweis entfernt",int(o.clock()))
        elif action=="scan":
            b["due"]={}
        else:
            row=b["items"].get(p.get("id",""))
            if not row or row["rev"]!=p.get("rev") or row["state"]=="running" or (
                    row["state"]=="resolved" and action not in ("learn","outcome")):
                raise ValueError("Befund hat sich geändert. Bitte neu laden.")
            if action=="learn":
                remember(b,row,int(o.clock()))
            elif action=="retire71":
                if (row["area"]!="library" or row["item"].get("task")!="podcasts.match"
                        or p.get("removed") is not True):
                    raise ValueError("Dauerhafte Entfernung des Podcastteilnehmers oder der Folge bestätigen")
                now=int(o.clock())
                record(row,"resolved","Dauerhafte Entfernung manuell bestätigt. Kein neuer Abgleich belegt.",now)
                row["receipt"]=dict(at=now,state="resolved",source="retired71",decision="retired71",
                                    verified=False,performed=False,message=row["note"])
                row.pop("outcome",None)
            elif action=="approve":
                if row["area"] not in VIDEO or cfg[row["area"]] not in ("review","auto") or not allowed(row["item"],cfg):
                    raise ValueError("Modus und Schreibrechte prüfen")
                if row["state"]=="uncertain" and p.get("checked") is not True:
                    raise ValueError("Ungeklärte Ausführung zuerst am Dienst prüfen")
                row.update(attempts=0,retry=0,grant=digest([row["proof"],cfg]))
                record(row,"approved","Für genau diesen Befund freigegeben",int(o.clock()))
                b["due"][row["area"]]=0
            elif action=="hold":
                if row["state"]=="uncertain":raise ValueError("Ungeklärte Ausführung zuerst am Dienst prüfen")
                record(row,"held","Manuell zurückgestellt",int(o.clock()))
            elif action=="outcome" and not row.get("receipt"):
                raise ValueError("Ergebnisnachweis fehlt")
            elif action not in ("ai","outcome") or cfg["ai"] not in ("review","auto") or cfg[row["area"]]=="off":
                raise ValueError("Aktion nicht freigegeben")
        o.put(LEDGER,b,con)
    if action in ("ai","outcome"):
        if not assess(ctx,cfg,row,outcome=action=="outcome"):
            raise ValueError("Bewertung läuft oder Fall wurde geändert. Bitte neu laden.")
    else:WAKE.set()
    return {"ok":True}
