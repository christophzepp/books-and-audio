"""Client for the optional, locally approved maintenance bridge. No Docker access required."""
import http.client
import json
import os
import re
import socket
import time
from pathlib import Path
from urllib.parse import urlsplit
from operations22 import digest, dump


def host(payload):
    name=os.getenv("BA_SERVER67_SOCKET","/exec-bridge/ops67.sock")
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(4)
            s.connect(name)
            s.sendall(dump(payload)+b"\n")
            with s.makefile('rb') as f:raw=f.readline(131073)
            if len(raw)>131072:raise ValueError()
            value=json.loads(raw)
            if value.get("schema")!=1:raise ValueError()
            return value
    except (OSError,ValueError,TypeError,AttributeError):
        return {}


def endpoints():
    # The administrator supplies a fixed set of destinations at deployment.
    # No credentials, redirects, proxy inheritance, arbitrary submitted URLs or response bodies.
    results=[]
    for label,url in list(json.loads(os.getenv("BA_SERVER67_CHECKS","{}")).items())[:12]:
        client=None
        ok=False
        detail="Verbindung fehlgeschlagen"
        try:
            t=urlsplit(url)
            if t.scheme not in ("https","http") or not t.hostname or t.username is not None or t.password is not None or t.query or t.fragment:
                raise ValueError()
            cls=http.client.HTTPSConnection if t.scheme=="https" else http.client.HTTPConnection
            client=cls(t.hostname,t.port,timeout=4)
            client.request("GET",t.path or "/",headers={"Connection":"close"})
            with client.getresponse() as r:
                detail="HTTP "+str(r.status)
                ok=200<=r.status<300
        except (OSError,ValueError,http.client.HTTPException):
            pass
        finally:
            if client:client.close()
        results.append(dict(name=str(label)[:70],ok=ok,detail=detail))
    return results


def _fresh(watch, record, now):
    last=record.get("last")
    return (not record.get("pending") and not record.get("error")
            and type(last) in (float,int) and 0<=now-last<=max(180,120*watch["minutes"]))


def _history(reply,now):
    rows, seen = [], set()
    history=reply.get("history")
    for record in [reply.get("last")]+(history[:32] if isinstance(history,list) else []):
        if not isinstance(record,dict) or not record:
            continue
        state=record.get("state")
        if state not in ("running","failed","uncertain","resolved"):
            continue
        stamp=record.get("at")
        if type(stamp) not in (int,float) or not 0<stamp<=now:
            if state=="resolved":
                continue
            stamp=0
        message=str(record.get("message",""))[:240]
        uid,kind,proof=record.get("id"),record.get("kind"),record.get("hash","")
        if not (isinstance(uid,str) and re.fullmatch(r"[a-z0-9-]{1,48}",uid)
                and kind in ("restore","update") and isinstance(proof,str)
                and re.fullmatch(r"[a-f0-9]{64}",proof)):
            # An old installation could report a failed job without an id.
            # A different successful job must never clear this failure.
            proof=digest(["legacy",stamp,message,state])
            uid,kind="alt-"+proof[:12],"legacy"
        key=digest(["host70",uid,kind,proof])
        if key in seen:continue
        seen.add(key)
        rows.append(dict(id=uid,kind=kind,key=key,at=stamp,state=state,message=message))
    return rows[:32]


def overview(o,reply):
    history=_history(reply,o.clock())
    data=dict(connected=bool(reply),version=reply.get("version",""),
              components=[dict(c) for c in reply.get("components",[])],
              jobs=reply.get("jobs",[]),last=history[0] if history else {},history=history,
              backups=[],checks=o.get("checks67",[]))
    try:
        import ntfy35
        with o.transaction(False) as con:
            cfg,_=ntfy35.load(o,con)
            runtime=ntfy35.runtime(o,con)
        now=o.clock()
        for w in cfg["watches"]:
            if w["kind"]!="kopia" or not ntfy35.active(cfg,w):continue
            # A manual preview can mask a failed scheduled poll in the GUI snapshot.
            observation=runtime["status"].get(w["id"],{})
            for entry in observation.get("backups",[])[:500-len(data["backups"])]:
                stamp=entry.get("last")
                seen=type(stamp) in (float,int) and 0<stamp<=now
                valid=bool(seen and _fresh(w,observation,now) and observation.get("available")
                           and entry.get("overdue") is False and now-stamp<=3600*w["minimum"])
                when=time.strftime("%d.%m.%Y %H:%M UTC",time.gmtime(stamp)) if seen else "unbekannt"
                data["backups"].append(dict(name=entry["name"],watch=w["id"],verified=valid,limit=w["minimum"],
                    pending=bool(observation.get("pending")),
                    detail=f"Prüfung {w['id']} · Frist {w['minimum']} h · "+("Sicherungsbeleg aktuell" if valid else "Sicherungsbeleg prüfen")+" · "+when+" · Einzeldatei separat prüfen"))
    except (KeyError,ValueError,OSError,TypeError,AttributeError):
        data["backups"]=[]
    try:
        source=Path(__file__).with_name("versions25.json")
        hashes=json.loads(source.read_text())
        for entry in data["components"]:
            expected=hashes.get(entry["name"])
            if expected and expected!=entry.get("sha"):entry["ok"]=False
        current=Path(__file__).with_name("VERSION").read_text().strip()
        if reply:data["components"].insert(0,{"name":"Hostprofil / Anwendung","version":current,"ok":reply["version"]==current})
    except (OSError,ValueError,KeyError):
        data["connected"]=False
    return data


def status(o):
    return overview(o,host({"op":"status"}))

def submit(ctx,p):
    from maintenance22 import _media_idle
    if not re.fullmatch('[a-z0-9-]{1,48}',str(p.get("id",""))) or not re.fullmatch('[0-9a-f]{64}',str(p.get("hash",""))):
        raise ValueError("Keine gültige Hostfreigabe")
    if not _media_idle(ctx["host"]({"op":"status"}),ctx["ops"].clock()):
        raise ValueError("Host belegt oder Wartungssperre aktiv")
    answer=host(dict(op="apply",id=p["id"],hash=p["hash"]))
    if (answer.get("accepted") is not True or answer.get("id",p["id"])!=p["id"]
            or answer.get("hash",p["hash"])!=p["hash"]):
        raise ValueError("Keine bestätigte Übergabe. Vor erneutem Versuch den Hoststatus prüfen.")
    return {"ok":True,"id":p["id"],"message":"Auftrag angenommen. Abschluss im Hostbericht prüfen."}


def _https73(add,watch,status,fresh,source):
    # Keep one incident across connection failure, HTTP and certificate errors.
    # A new URL reusing a watch id must not clear its predecessor.
    p=urlsplit(watch["target"])
    key=digest(["https73",watch["id"],p.hostname,p.port or 443,p.path or "/"])
    reason="Keine aktuelle, erfolgreiche HTTPS-Prüfung."
    problem="error" if status.get("error") else "stale"
    evidence=dict(kind="https",poll="ok" if fresh else problem)
    if fresh:
        problem=source.get("problem","unknown")
        for field in ("http","days"):
            if type(source.get(field)) is int:
                evidence[field]=source[field]
        if "http" in evidence and not 200<=evidence["http"]<400:
            problem="http"
        elif "days" in evidence and evidence["days"]<watch["minimum"]:
            problem="tls"
        if problem=="http":
            reason="HTTPS erreichbar, aber die Antwort meldet einen HTTP-Fehler."
        elif problem=="tls":
            reason="Die Restlaufzeit des Zertifikats unterschreitet die Vorgabe."
        elif problem!="":
            problem="unknown"
    evidence["status"]=problem or "ok"
    add(key,"HTTPS und Zertifikat · "+watch["id"],reason,
        "Ziel, HTTP-Antwort und Zertifikat in ntfy prüfen.",problem=="",evidence,"ntfy")


def _host_objects73(add,watch,source,now):
    kind,wid=watch["kind"],watch["id"]
    stamp=source.get("since")
    current=type(stamp) in (float,int) and 0<=now-stamp<=max(180,120*watch["minutes"])
    if kind=="systemd":
        rows=source.get("units",{})
        title="Systemdienst"
        reason="Der überwachte Dienst ist ausgefallen oder unerwartet beendet."
        allowed=("failed","stopped","running")
    elif kind=="storage":
        rows=source.get("mounts",{})
        title="Einhängepunkt"
        reason="Der überwachte Datenträger fehlt oder entspricht nicht der Vorgabe."
        allowed=("missing","filesystem","unknown","uuid","mode","ok")
    else:
        total,free=source.get("total"),source.get("free")
        if (type(total) is not int or type(free) is not int or not 0<=free<=total or not total
                or "system" in watch.get("exclude",[])
                or watch.get("include") and "system" not in watch["include"]):
            return
        rows={"system":"low" if free*100 < total*watch["minimum"] else "ok"}
        title="Systemlaufwerk"
        reason="Auf dem Systemlaufwerk ist weniger Speicher frei als vorgegeben."
        allowed=("low","ok")
    for name,state in rows.items():
        if state not in allowed or name in watch.get("exclude",[]) or (
                watch.get("include") and name not in watch["include"]):
            continue
        ok=state in ("running","ok")
        if ok and (not current or name in source.get("candidates61",{})):
            continue
        # Local labels stay out of the evidence sent for AI diagnosis.
        key=digest(["watch73",kind,wid,name])
        label=name if re.fullmatch(r"[a-zA-Z0-9_@.:-]{1,128}",name) else key[:10]
        evidence=dict(kind=kind,status="ok" if ok else "failed",cause=state)
        if kind=="disk":
            evidence.update(percent=round(free*100/total,1),minimum=watch["minimum"])
        add(key,title+" · "+label,reason,"Automatische Messung und Dienststatus in ntfy prüfen.",
            ok,evidence,"ntfy")


def _monitoring(db,add):
    """Only committed observations. No probes, test messages or raw logs."""
    import ntfy35
    with db.transaction(False) as con:
        cfg,_=ntfy35.load(db,con)
        if cfg["mode"]=="off":
            return
        runtime=ntfy35.runtime(db,con)
        now=db.clock()
        for watch in cfg["watches"][:256]:
            if not ntfy35.active(cfg,watch):
                continue
            wid,kind=watch["id"],watch["kind"]
            status=runtime["status"].get(wid)
            if not status or status.get("pending"):
                continue
            fresh=_fresh(watch,status,now)
            if kind=="https":
                _https73(add,watch,status,fresh,db.get("ntfy35.source."+wid,{},con))
                continue
            scope={"docker":"docker","inventory":"docker","image":"docker","kopia":"kopia"}.get(kind,"ntfy")
            add(digest(["poll",wid]),"Überwachung · "+ntfy35.KINDS[kind],
                "Keine aktuelle, erfolgreiche Prüfung.","Letzte automatische Prüfung in ntfy öffnen.",fresh,
                dict(kind=kind,status="ok" if fresh else "error" if status.get("error") else "stale"),scope)
            if not fresh or kind not in ("docker","kopia","systemd","storage","disk"):
                continue
            source=db.get("ntfy35.source."+wid,{},con)
            if kind in ("systemd","storage","disk"):
                _host_objects73(add,watch,source,now)
                continue
            if kind=="kopia":
                if source.get("empty") or status.get("backups"):
                    add(digest(["inventory",wid]),"Kopia-Bestand","Kein Sicherungsbestand nachweisbar.",
                        "Quellen und Belegsammler prüfen.",bool(status.get("backups")) and not source.get("empty"),
                        dict(count=len(status.get("backups",[]))),"kopia")
                continue
            stamp=source.get("verified_at")
            current=(type(stamp) in (float,int) and stamp==source.get("since")
                     and 0<=now-stamp<=max(180,watch["minutes"]*120))
            containers=source.get("containers",{})
            if len(containers)>2000:
                add(digest(["docker",wid]),"Docker und Compose","Die Auswertung überschreitet die Prüfgrenze.",
                    "Überwachte Gruppen und Bestandsgröße prüfen.",False,
                    dict(status="incomplete",count=len(containers)),"docker")
                continue
            metrics=dict(errors=len(source.get("issues",{})),down=0,oom=0,restarts=0,planned=0,missing=0)
            for row in containers.values():
                metrics["oom"]+=bool(row.get("oom"))
                metrics["restarts"]+=bool(row.get("just_restarted"))
                metrics["planned"]+=bool(row.get("planned"))
                metrics["down"]+=bool((row.get("down") and not row.get("planned")) or row.get("seen_error"))
                metrics["missing"]+=bool(row.get("missing"))
            bad=any(metrics[k] for k in ("errors","down","oom","restarts"))
            if bad or current and containers and not metrics["planned"] and not metrics["missing"]:
                add(digest(["docker",wid]),"Docker und Compose",
                    "Ungeplanter Neustart, Ausfall oder Lücke im Ereignisverlauf.",
                    "Containerstatus und Docker-Ereignisse in ntfy prüfen.",not bad,metrics,"docker")
        if cfg["mode"] not in ("live","selective"):
            return
        if runtime.get("overflow") or runtime.get("backlog72"):
            backlog=runtime.get("backlog72",0)
            congested=bool(backlog or len(runtime["queue"])>=ntfy35.MAX_QUEUE)
            add(digest(["ntfy","backlog72"]),"ntfy-Versandrückstau",
                "Warteschlange voll oder weitere Meldungen für den Versand vorgemerkt.",
                "ntfy-Versand und Verlauf prüfen. Vorgemerkte Meldungen rücken automatisch nach.",
                not congested,
                dict(check="backlog",status="blocked" if congested else "ok",queued=len(runtime["queue"]),backlog=backlog,
                     overflow=runtime.get("overflow",0)),"ntfy")
        # A retry is resolved only by a matching receipt. Discarding an item,
        # a successful test or an unrelated delivery cannot close the case.
        outstanding={r["id"] for r in runtime["queue"]}
        for row in runtime["queue"][:256]:
            if row["state"] in ("failed","unknown"):
                add(digest(["delivery",row["id"]]),"ntfy-Versand","Zustellung fehlgeschlagen oder ungeklärt.",
                    "Versandverlauf prüfen und Doppelversand vermeiden.",False,
                    dict(status=row["state"],attempts=row["attempts"]),"ntfy")
        accepted = {k:False for k in db.get("ntfy73.accepted",{},con)}
        for row in runtime["history"][:100]:
            key=row.get("delivery_id")
            if key and row["state"]=="sent":
                accepted[key]=bool(row.get("receipt",{}).get("device_at"))
        for key,confirmed in accepted.items():
            if key not in outstanding:
                add(digest(["delivery",key]),"ntfy-Versand","","Annahme durch ntfy bestätigt.",True,
                    dict(status="accepted",device_confirmed=confirmed),"ntfy")


def scan(db,ctx,opts):
    db.put("checks67",endpoints())
    s=status(db)
    rows=[]
    def add(key,title,reason,proposal,ok,details,task="server"):
        rows.append(dict(key=key,task="maintenance."+task,title=title,reason=reason if not ok else "Erfolg bestätigt",
                         proposal=proposal,details={},action="review",risk="read",cost="lokal",duration="Sekunden",
                         state="resolved" if ok else "open",evidence=details))
        if task=="ntfy":
            rows[-1]["page71"]="ntfy35"
    if os.getenv("BA_SERVER67_SOCKET"):
        add(digest(["host67"]),"Verbindung zur Hostbrücke","Keine gültige Antwort vom Host",
            "Socket und Systemdienst prüfen",s["connected"],dict(check="bridge",connected=s["connected"]))
    for label,group in (("Hostversion",s["components"]),("Zugriff",s["checks"]),("Kopia",s["backups"])):
        for r in group[:500]:
            if label=="Kopia" and r.get("pending"):
                continue
            check,reason={"Hostversion":("component","Version oder Prüfsumme abweichend."),
                          "Zugriff":("access","Dienst nicht erfolgreich erreichbar."),
                          "Kopia":("backup","Aktueller Sicherungsbeleg fehlt.")}[label]
            facts=dict(check=check)
            if check=="access" and re.fullmatch(r"HTTP [1-5][0-9]{2}",r.get("detail","")):
                facts["code"]=int(r["detail"][-3:])
            if check=="backup" and "limit" in r:
                facts["max_hours"]=r["limit"]
            identity=[label,r["name"]]
            title=label+" · "+r["name"]
            if check=="backup" and r.get("watch"):
                # Different watches may require different freshness for the same source.
                identity=[label,r["watch"],r["name"]]
                title+=f" · {r['watch']} ({r['limit']} h)"
            add(digest(identity),title,reason,
                "Hostfreigabe prüfen" if check=="component" else "Dienst und letzten Erfolgsbeleg prüfen",
                r.get("ok",r.get("verified",False)) is True,facts,"kopia" if check=="backup" else "server")
    history=s.get("history",[]) or _history(s,db.clock())
    previous=db.get("problems68.ledger",{}).get("items",{}) if history else {}
    for item in history:
        state=item["state"]
        if state=="running":continue
        prior=previous.get(digest(["server",item["key"]]),{})
        original=prior.get("item",{}).get("evidence",{}).get("at",0)
        if item["at"]<original:continue
        add(item["key"],"Hostauftrag · "+item["id"],
            "Auftrag fehlgeschlagen." if state=="failed" else "Abschluss des Auftrags unklar.",
            "Ergebnis im Verlauf der Hostaufträge prüfen.",state=="resolved",
            dict(check="host_job",kind=item["kind"],status=state,at=item["at"]))
        rows[-1].update(category="host",job=item["id"])
    _monitoring(db,add)
    import overview70
    rows.extend(overview70.delivery_findings(db))
    import links71, problems68
    ledger = problems68.read(db)
    known = {r["item"]["key"] for r in ledger["items"].values()
             if r["area"]=="server" and (r["item"].get("category")=="incident"
             or r["item"].get("evidence",{}).get("check")=="incident")}
    rows.extend(item for _,item in links71.incident_rows(db, night=opts.get("night")=="observe",
                known=known, pending=ledger.get("backlog72",{}).get("server",{})))
    return rows
