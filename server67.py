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


def overview(o,reply):
    data=dict(connected=bool(reply),version=reply.get("version",""),components=reply.get("components",[]),
              jobs=reply.get("jobs",[]),last=reply.get("last",{}),backups=[],checks=o.get("checks67",[]))
    try:
        import ntfy35
        snap=ntfy35.snapshot(o)
        for w in snap["config"]["watches"]:
            if w["kind"]!="kopia":continue
            observation=snap["status"].get(w["id"],{})
            for entry in observation.get("backups",[]):
                valid=bool(observation.get("available") and not observation.get("error")
                           and entry.get("last") and not entry.get("overdue"))
                stamp=entry.get("last")
                when=time.strftime("%d.%m.%Y %H:%M UTC",time.gmtime(stamp)) if isinstance(stamp,(float,int)) else "unbekannt"
                data["backups"].append(dict(name=entry["name"],verified=valid,
                    detail=("Sicherungsbeleg aktuell" if valid else "Sicherungsbeleg prüfen")+" · "+when+" · Einzeldatei separat prüfen"))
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
    if not answer.get("accepted"):
        raise ValueError("Keine bestätigte Übergabe. Vor erneutem Versuch den Hoststatus prüfen.")
    return {"ok":True,"message":"Auftrag angenommen. Abschluss im Hostbericht prüfen."}


def scan(db,ctx,opts):
    db.put("checks67",endpoints())
    s=status(db)
    rows=[]
    def add(key,title,reason,proposal,ok,details):
        rows.append(dict(key=key,title=title,reason=reason if not ok else "Erfolg bestätigt",
                         proposal=proposal,details={},action="review",risk="read",cost="lokal",duration="Sekunden",
                         state="resolved" if ok else "open",evidence=details))
    if os.getenv("BA_SERVER67_SOCKET"):
        add(digest(["host67"]),"Verbindung zur Hostbrücke","Keine gültige Antwort vom Host",
            "Socket und Systemdienst prüfen",s["connected"],{})
    for label,group in (("Hostversion",s["components"]),("Zugriff",s["checks"]),("Kopia",s["backups"])):
        for r in group:
            add(digest([label,r["name"]]),label+" · "+r["name"],r.get("detail","Version oder Prüfsumme abweichend"),
                "Hostfreigabe prüfen" if label=="Hostversion" else "Dienst und letzten Erfolgsbeleg prüfen",
                r.get("ok",r.get("verified",False)),{k:r[k] for k in ("detail","version") if k in r})
    with db.transaction(False) as con:
        for key,active,stamp,message in con.execute("SELECT k,active,stamp,message FROM incidents ORDER BY stamp DESC LIMIT 300"):
            if key.startswith(("repair68.","found68.","repaired68.")):continue
            add(digest(["monitor",key]),"Dienstmeldung",message,"Quelle unter Handlungsbedarf und ntfy prüfen",not active,
                {"at":int(stamp)})
    return rows
