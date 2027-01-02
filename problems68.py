"""Evidence-bound repair queue. An interrupted write needs reconciliation."""
import contextlib
import fcntl
import json
import os
import re
import threading
from operations22 import digest, dump

MODES = ("off", "observe", "review", "auto")
CONFIG = "problems68.policy"
LEDGER = "problems68.ledger"
DEFAULT = dict(media="observe", catalog="off", server="observe", ai="off",
               interval=60, limit=12, audio="de", subtitles="en", master="arr", master_episode="inherit", master_movie="inherit",
               allow_remux=False, allow_replace=False, allow_bazarr=False, allow_refresh=False)
AREAS = ("media", "catalog", "server")
RULES = {"remux":"allow_remux","replace":"allow_replace","bazarr":"allow_bazarr",
         "refresh":"allow_refresh", "metadata":"allow_refresh"}
WAKE = threading.Event()


def validate(d):
    if not isinstance(d,dict) or set(d)!=set(DEFAULT):
        raise ValueError("Unvollständige Reparaturregeln")
    for k,v in DEFAULT.items():
        if type(d[k])!=type(v) or (k in (*AREAS,"ai") and d[k] not in MODES):
            raise ValueError("Ungültige Reparaturregel")
    if not (5<=d["interval"]<=1440 and 1<=d["limit"]<=100):
        raise ValueError("Intervall oder Auftragsgrenze außerhalb des zulässigen Bereichs")
    if any(d[k] not in ("inherit","arr","jellyfin","nfo") for k in ("master_episode","master_movie")):
        raise ValueError("Katalogquelle für Serien oder Filme prüfen")
    if d["master"] not in ("arr","jellyfin","nfo") or not all(
        re.fullmatch("[a-z]{2,3}",d[k]) for k in ("audio","subtitles")):
        raise ValueError("Sprache oder führenden Katalog prüfen")
    return d.copy()


def clean(text,n=400):
    value=re.sub(r'(?i)https?://\S+|\b(?:api.?key|password|token|secret|bearer|passwort)[\s:= ]+\S+', '…', str(text))
    return ' '.join(value.split())[:n]


def public(row):
    item=row["item"]
    obj={k:row.get(k) for k in ("id","area","first","at","seen","state","attempts","note","history","ai","rev")}
    obj.update({k:clean(item.get(k,"")) for k in ("title","reason","proposal","action","risk","duration","cost")})
    obj["evidence"]=clean(json.dumps(item.get("evidence",{}),ensure_ascii=False),900)
    return obj


def read(o,c=None):
    return o.get(LEDGER,{"items":{},"scans":{},"due":{}},c)


def record(row,state,note,now):
    row.update(at=now,state=state,note=clean(note),rev=digest([row.get("rev"),now,state,note]))
    row["history"]=(row.get("history",[])+[{"at":now,"state":state,"message":clean(note)}])[-16:]

def observe(o,area,findings,policy):
    changed=[]
    now=int(o.clock())
    with o.transaction() as con:
        if o.get(CONFIG,DEFAULT,con)!=policy:return
        book=read(o,con)
        recs=book["items"]
        for item in findings:
            if not isinstance(item,dict) or not item.get("key") or len(dump(item))>48000:
                raise ValueError("Prüfergebnis ohne eindeutige Kennung oder zu groß")
            rid=digest([area,item["key"]])
            row=recs.get(rid)
            good=item.get("state")=="resolved"
            if good and not row:continue
            if row and row["state"]=="running":continue
            if not row:
                if len(recs)>=1500:
                    closed=[x for x in recs.values() if x["state"]=="resolved"]
                    if not closed:raise ValueError("Zu viele offene Reparaturen")
                    recs.pop(min(closed,key=lambda x:x["at"])["id"])
                row=recs[rid]=dict(id=rid,first=now,area=area,attempts=0,state="new")
            row["seen"]=now
            proof=digest([item.get(k) for k in ("action","reason","risk","details","evidence")])
            if good:
                if row["state"]!="resolved":
                    record(row,"resolved",item.get("reason") or "Durch erneute Prüfung bestätigt",now)
                    row["checked"]=proof
                    row["item"]=item
                    changed.append((rid,"resolved",item.get("title","")))
                continue
            if row.get("proof")==proof and row["state"]!="resolved":continue
            if row["state"]=="uncertain":continue
            row.update(item=item,proof=proof,attempts=0,ai=None,retry=0)
            record(row,"review",item.get("reason","Befund prüfen"),now)
            changed.append((rid,"review",item.get("title","")))
        o.put(LEDGER,book,con)
    for rid,state,title in changed:
        if state=="resolved":
            o.notify("repaired68."+rid, "Erneut geprüft und behoben · "+clean(title,130))
        elif policy[area]!="off" and area!="server":
            o.notify("found68."+rid, "Zur Prüfung · "+clean(title,130))


def allowed(item,cfg):
    if item.get("action") in ("review","none","manual",None,""):return False
    if item.get("risk")=="read":return True
    key=RULES.get(item.get("action"))
    return bool(key and cfg[key] and item.get("risk") in ("write","replace","delete"))


def options(cfg):
    roots=[v for v in os.environ.get("BA_VIDEO_ROOTS63","/data/tv:/data/movies").split(":") if v]
    return dict(cfg,roots=roots,mappings=json.loads(os.environ.get("BA_VIDEO_MAPPINGS63","{}")))


def adapter(area):
    import importlib
    return importlib.import_module({"media":"media63","catalog":"catalog64","server":"server67"}[area])


def diagnose(ctx,row):
    item=row["item"]
    payload={"title":"Medienprüfung · "+row["area"],"issue":clean(item.get("reason",""),260),
             "action":clean(item.get("action",""),50),"status":row["state"],
             "context":clean(item.get("proposal",""),200)}
    ans=ctx["ai"]("maintenance.repair",payload)
    return dict(ok=bool(ans.get("ok")),text=clean(ans.get("reason","Keine Bewertung"),800),
                model=clean(ans.get("model",""),80),confidence=ans.get("confidence"))

def decide(ctx,cfg,selected,ai=False):
    o=ctx["ops"]
    rid=selected["id"]
    now=int(o.clock())
    with o.transaction() as c:
        book=read(o,c)
        row=book["items"].get(rid)
        if not row or selected["rev"]!=row["rev"] or cfg!=o.get(CONFIG,DEFAULT,c):return
        area=row["area"]
        item=row["item"]
        if ai:
            if cfg["ai"] not in ("review","auto") or cfg[area]=="off":return
        else:
            if cfg[area] not in ("review","auto") or not allowed(item,cfg):return
            if row["state"] not in ("approved","review","waiting") or row.get("retry",0)>now:return
            if row["state"]=="review" and cfg[area]!="auto":return
            if row["state"] in ("approved","waiting") and row.get("grant")!=digest([row["proof"],cfg]):return
            if row["attempts"]>=4:
                record(row,"failed","Vier Versuche erreicht. Erneute Entscheidung erforderlich.",now)
                o.put(LEDGER,book,c)
                return
            row["attempts"]+=1
            row["grant"]=digest([row["proof"],cfg])
            record(row,"running","Prüfung der Freigabe und des aktuellen Bestands",now)
            o.put(LEDGER,book,c)
        rev=row["rev"]
    try:
        if ai:result=diagnose(ctx,row)
        else:
            result=adapter(area).execute(o,ctx,options(cfg),item)
            if result.get("state") not in ("resolved","review","failed","waiting"):
                raise ValueError("Kein Abschlussbeleg")
    except Exception as exc:
        result=(dict(ok=False,text="Bewertung nicht verfügbar") if ai else
                dict(state="uncertain",message="Ausführung unterbrochen. Vor erneutem Start prüfen. "+type(exc).__name__))
    with o.transaction() as c:
        book=read(o,c)
        row=book["items"].get(rid)
        if not row or row.get("rev")!=rev:return
        if ai:row["ai"]=result
        else:
            status=result["state"]
            if status=="review":status="manual"
            now=int(o.clock())
            row["retry"]=now+min(3600,120*2**row["attempts"])
            if status=="waiting":book["due"][area]=min(book["due"].get(area,now+90),now+90)
            record(row,status,result.get("message","Abschluss ohne Meldung"),now)
        o.put(LEDGER,book,c)
    if not ai and status in ("resolved","failed","uncertain"):
        o.notify("repair68."+rid+"."+status,("Reparatur bestätigt" if status=="resolved" else
            "Reparatur prüfen")+" · "+clean(item.get("title",""),120))


def scan_result(o,area,message,count=0,delay=None):
    with o.transaction() as con:
        b=read(o,con)
        b["scans"][area]=dict(message=message,count=count,at=int(o.clock()))
        if delay is not None:b["due"][area]=int(o.clock())+delay
        o.put(LEDGER,b,con)

def tick(ctx,stop):
    o=ctx["ops"]
    cfg=validate(o.get(CONFIG,DEFAULT))
    for area in AREAS:
        if stop.is_set():return
        if cfg[area]=="off":continue
        ledger=read(o)
        now=int(o.clock())
        if ledger["due"].get(area,0)>now:continue
        if area!="server" and not ctx["media_allowed"]():
            scan_result(o,area,"Wartet auf freigegebenes Medienfenster und Leerlauf",delay=300)
            continue
        with (ctx["import_lock"]() if area!="server" else contextlib.nullcontext(True)) as acquired:
            if not acquired:continue
            try:
                findings=list(adapter(area).scan(o,ctx,options(cfg)))
                observe(o,area,findings,cfg)
                scan_result(o,area,"Prüfung abgeschlossen",len(findings),cfg["interval"]*60)
            except Exception as exc:
                scan_result(o,area,"Prüfung nicht vollständig · "+type(exc).__name__,delay=300)
                continue
            pending=sorted((r for r in read(o)["items"].values() if r["area"]==area and
                            r["state"] in ("review","waiting","approved") and r.get("retry",0)<=now),
                           key=lambda r:(r["state"]!="approved",r["at"]))
            n=0
            for row in pending:
                if stop.is_set() or n>=cfg["limit"]:break
                if area!="server" and not ctx["media_allowed"]():break
                if cfg["ai"]=="auto" and row.get("ai") is None:
                    decide(ctx,cfg,row,True)
                    n+=1
                    if n>=cfg["limit"] or stop.is_set():break
                if allowed(row["item"],cfg) and cfg[area] in ("auto","review"):
                    if cfg[area]=="review" and row["state"]=="review":continue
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
    cfg=o.get(CONFIG,DEFAULT)
    book=read(o)
    which=p.get("filter","open")
    skip=p.get("offset",0)
    if type(skip)!=int or skip<0 or which not in ("open","resolved","all",*AREAS):
        raise ValueError("Auswahl prüfen")
    rows=list(book["items"].values())
    rows.sort(key=lambda r:r["at"],reverse=True)
    visible=[r for r in rows if which in ("all",r["area"]) or
             which=="open" and r["state"]!="resolved" or which=="resolved" and r["state"]=="resolved"]
    return dict(config=cfg,revision=digest(cfg),total=len(visible),
                open=sum(r["state"]!="resolved" for r in rows),scans=book["scans"],
                entries=[dict(public(r),allowed=allowed(r["item"],cfg) and cfg[r["area"]] in ("review","auto"))
                         for r in visible[skip:skip+40]],server=adapter("server").status(o))

def handle(action,p,ctx):
    o=ctx["ops"]
    if action=="status":return view(o,p)
    if p.get("confirm") is not True:raise ValueError("Aktion ausdrücklich bestätigen")
    if action=="host":
        if p.get('revision')!=digest(o.get(CONFIG,DEFAULT)) or o.get(CONFIG,DEFAULT)["server"] not in ("review","auto"):
            raise ValueError("Hostaktion nicht freigegeben")
        return adapter("server").submit(ctx,p)
    with o.transaction() as con:
        cfg=o.get(CONFIG,DEFAULT,con)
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
        elif action=="scan":
            b["due"]={}
        else:
            row=b["items"].get(p.get("id",""))
            if not row or row["rev"]!=p.get("rev") or row["state"] in ("running","resolved"):
                raise ValueError("Befund hat sich geändert. Bitte neu laden.")
            if action=="approve":
                if cfg[row["area"]] not in ("review","auto") or not allowed(row["item"],cfg):
                    raise ValueError("Modus und Schreibrechte prüfen")
                if row["state"]=="uncertain" and p.get("checked") is not True:
                    raise ValueError("Ungeklärte Ausführung zuerst am Dienst prüfen")
                row.update(attempts=0,retry=0,grant=digest([row["proof"],cfg]))
                record(row,"approved","Für genau diesen Befund freigegeben",int(o.clock()))
                b["due"][row["area"]]=0
            elif action=="hold":
                if row["state"]=="uncertain":raise ValueError("Ungeklärte Ausführung zuerst am Dienst prüfen")
                record(row,"held","Manuell zurückgestellt",int(o.clock()))
            elif action!="ai" or cfg["ai"] not in ("review","auto") or cfg[row["area"]]=="off":
                raise ValueError("Aktion nicht freigegeben")
        o.put(LEDGER,b,con)
    if action=="ai":decide(ctx,cfg,row,True)
    else:WAKE.set()
    return {"ok":True}
