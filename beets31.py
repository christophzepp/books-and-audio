"""Beets paths, controls and durable jobs. Adapted from Lidarr Cleaner beets_step.py
and beets_helper.py (GPL-3.0, third_party/imports/lidarr-cleaner-LICENSE).
The only remote output exposed to a browser is a small allow-list of status values.
"""
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import time
from urllib.parse import urlsplit

import beets31_local as local
from music_audio import Review, digest, sha256_file

DEFAULT = dict(enabled=False, mode="internal", root="", retag=False, lyrics=False,
               hours=0, days=7, replace=False, embed=False, timeout=60, wait=5,
               match=96, duplicate="skip", countries=[], media=[], ignored=[])
CONFIG = "beets31.config"
QUEUE = "beets31.queue"


def check(ok, error="Einstellungen prüfen"):
    if not ok:
        raise Review(error)


def roots():
    data=json.loads(os.getenv("BA_BEETS31_ROOTS","{}"))
    check(type(data) is dict and len(data)<=32)
    for k,v in data.items():
        check(re.fullmatch(local.NAME,k) and type(v) is str and Path(v).is_absolute()
              and ".." not in Path(v).parts and len(Path(v).parts)>1 and v.isprintable())
    return data


def mapped(value, *, touch=False):
    base,_,suffix=value[1:].partition("/")
    configured=roots()
    check(base in configured, "Ziel ist auf diesem Host nicht freigegeben")
    p=Path(configured[base])
    if touch:
        check(p.resolve(strict=True)==p and p.is_dir(), "Bibliotheksordner oder Mount prüfen")
        if os.name=="posix" and Path("/proc/self/mountinfo").exists():
            # A missing Docker bind must not create data in the writable layer.
            with open("/proc/self/mountinfo", encoding="utf-8") as f:
                check(any(line.split()[4].replace(r"\040"," ")==str(p) for line in f),
                      "Ziel als eigenen Mount freigeben")
    if suffix or "/" in value:
        for name in suffix.split("/"):
            check(1<=len(name)<=120 and name==name.strip() and name.isprintable()
                  and not name.startswith(".") and "\\" not in name and not name.endswith("."),
                  "Pfadkomponente prüfen")
            p/=name
            if touch:
                p.mkdir(mode=0o700,exist_ok=True)
                check(p.is_dir() and not p.is_symlink(),"Verknüpftes Ziel")
    return p


def mapping_id(value):
    return digest([value,str(mapped(value))]) if value.startswith("@") else ""


def profile(db):
    return DEFAULT | db.get(CONFIG,{})


def revision(cfg):
    return digest([cfg,roots(),os.getenv("BA_BEETS31_TARGET"),os.getenv("BA_BEETS31_URL"),
                   os.getenv("BA_BEETS31_INBOX"),os.getenv("BA_BEETS31_SOCKET")])


def validate(cfg):
    check(type(cfg) is dict and set(cfg)==set(DEFAULT)
          and all(type(cfg[k]) is type(v) for k,v in DEFAULT.items()))
    check(cfg["mode"] in ("internal","docker","helper") and 0<=cfg["hours"]<=720
          and 7<=cfg["days"]<=365 and 30<=cfg["timeout"]<=180 and 0<=cfg["wait"]<=60)
    if cfg["enabled"] and (cfg["retag"] or cfg["lyrics"]):
        check(cfg["root"] in roots(),"Bestand vom Betreiber freigeben lassen")
    try:
        local.overlay(cfg)
    except (ValueError,TypeError):
        raise Review("Beets-Abgleichsregeln prüfen") from None
    return cfg


def named(name,tags):
    check(name in templates(), "Python-Vorlage lokal freigeben")
    try:
        data=local.call(dict(operation="template",name=name,tags=tags),10)
        value=data["value"]
        check(type(value) is str and 0<len(value)<=500 and value.isprintable())
        return value
    except (KeyError,ValueError,OSError):
        raise Review("Python-Vorlage im lokalen Prozess prüfen") from None


def templates():
    return [v for v in os.getenv("BA_BEETS31_TEMPLATES","").split(",")
            if re.fullmatch(local.NAME,v)]


def external(cfg,op,folder=None):
    target=os.getenv("BA_BEETS31_TARGET","/downloads")
    check(re.fullmatch(local.PART,target) and cfg["mode"] in ("docker","helper"))
    options={k:cfg[k] for k in ("duplicate","match","countries","media","ignored")}
    timeout=cfg["timeout"]
    if cfg["mode"]=="docker":
        out=local.call(dict(operation=op,options=options,timeout=timeout,folder=folder),timeout)
    else:
        import requests
        url=os.getenv("BA_BEETS31_URL","").rstrip("/")
        host=urlsplit(url)
        key=os.getenv("BA_BEETS31_KEY","")
        check(host.hostname and not (host.username or host.password or host.path or host.query or host.fragment)
              and (host.scheme=="https" or (host.scheme=="http" and os.getenv("BA_BEETS31_PRIVATE_HTTP")=="1"))
              and 12<=len(key)<=256 and key.isascii() and key.isprintable(),
              "Adresse und Schlüssel am Host prüfen")
        body = {"status":None,"update":{"timeout":timeout},"config":{"overlay":local.overlay(cfg)},
                "import":{"path":target+"/"+(folder or ""),"overlay":local.overlay(cfg),"timeout":timeout}}[op]
        with requests.Session() as session:
            session.trust_env=False
            with session.request("GET" if op=="status" else "POST",url+"/"+op,
                                 headers={"X-Helper-Key":key},json=body,timeout=(4,timeout+10),
                                 stream=True,allow_redirects=False) as response:
                if response.status_code==409:
                    return dict(busy=True)
                check(response.status_code==200,"Beets-Helfer meldet einen Fehler")
                raw=bytearray()
                for part in response.iter_content(16384):
                    raw.extend(part)
                    check(len(raw)<=524288)
                out=json.loads(raw)
    check(type(out) is dict and type(out.get("rc")) is int and out["rc"]==0,"Beets-Aufruf fehlgeschlagen")
    if op=="status":
        check(out.get("inbox_ok") is True and out.get("inbox","").rstrip("/")==target,
              "Gemeinsamen Eingang und Pfad im Beets-Container prüfen")
    return dict(busy=bool(out.get("busy")))


def stage(db,ctx,job):
    import care25_library as lib
    import care24_media
    folder=Path(os.environ["BA_BEETS31_INBOX"])
    check(folder.is_absolute() and folder!=Path("/") and folder.resolve(strict=True)==folder
          and folder.is_dir() and not folder.stat().st_mode & 0o002, "Privaten Datenaustausch einrichten")
    rows=lib.entries(db,job)
    check(job["proof"]==digest(rows),"Eingang hat sich verändert")
    dest=folder/job["id"]
    dest.mkdir(mode=0o700)
    try:
        for number,row in enumerate(rows,1):
            check(ctx["media_allowed"]() and row["ext"] in (".mp3",".flac"))
            target=dest / (f"{number:03d}"+row["ext"])
            with care24_media.audio(row) as (src,identity),target.open("xb") as out:
                shutil.copyfileobj(src,out,262144)
                check(care24_media.stamp(src.fileno())==identity)
            check(sha256_file(target)==row["hash"])
    except Exception:
        shutil.rmtree(dest)
        raise


def work(db,ctx,cfg,now):
    jobs=db.get(QUEUE,[])
    for job in jobs:
        if job["state"]!="queued":
            continue
        if job["revision"]!=revision(cfg):
            job["state"]="stale"
            db.put(QUEUE,jobs)
            return
        try:
            if external(cfg,"status")["busy"]:
                start=job.setdefault("wait",now)
                if now-start>=60*cfg["wait"]:
                    job["state"]="busy"
                return
            # A crashed dispatch must never cause a duplicate import or cleanup.
            job["state"]="uncertain"
            db.put(QUEUE,jobs)
            if job["op"]=="import":
                stage(db,ctx,job)
            check(ctx["media_allowed"]())
            if not external(cfg,job["op"],job["id"])["busy"]:
                job["state"]="accepted"
        except Exception:
            job["state"]="uncertain" if job["state"]=="uncertain" else "failed"
        finally:
            job["at"]=now
            db.put(QUEUE,jobs)
        return


def handle(db,ctx,op,p):
    import care25_library as lib
    import beets31_media as media
    c=profile(db)
    rev=revision(c)
    jobs=db.get(QUEUE,[])
    if op=="status":
        return dict(config=c,revision=rev,roots=list(roots()),templates=templates(),
                    system=bool(os.getenv("BA_BEETS31_SYSTEM")),python=os.getenv("BA_BEETS_PLUGINS")=="1",
                    queue=[{k:j[k] for k in ("id","op","state","at")} for j in jobs[-30:]][::-1],
                    scans=media.status(db),receipts=media.receipts(db))
    check(p.get("revision")==rev and p.get("confirm") is True, "Ansicht neu laden und bestätigen")
    if op=="save":
        new=validate(p["config"])
        db.put(CONFIG,new)
        db.put(CONFIG+".approval",revision(new))
        return dict(saved=True)
    if op=="undo":
        return media.undo(db,ctx,p["id"])
    if op=="cancel":
        job=next((x for x in jobs if x["id"]==p["id"] and x["state"]=="queued"),None)
        check(job is not None)
        job["state"]="cancelled"
        db.put(QUEUE,jobs)
        return dict(cancelled=True)
    check(c["enabled"] and rev==db.get(CONFIG+".approval"), "Modul und Hostfreigaben bestätigen")
    if op in ("retag","lyrics"):
        check(c[op],"Bestandspflege zuerst aktivieren")
        return media.start(db,c,op,int(time.time()))
    check(c["mode"] in ("docker","helper"))
    if op=="probe":
        try:
            st=external(c,"status")
            if not st["busy"]:
                external(c,"config")
            return st
        except Exception:
            raise Review("Beets-Verbindung oder freigegebenen Pfad prüfen") from None
    check(op in ("import","update") and len([j for j in jobs if j["state"]=="queued"])<16)
    job=dict(id=secrets.token_hex(16),op=op,at=int(time.time()),state="queued",revision=rev)
    if op=="import":
        rows=lib.entries(db,p)
        check(all(r["ext"] in (".mp3",".flac") for r in rows))
        job.update(ids=p["ids"],proof=digest(rows))
    check(not any(j["state"] in ("queued","uncertain") and j["op"]==op
                  and j.get("proof")==job.get("proof") for j in jobs),
          "Auftrag läuft bereits oder sein Ergebnis ist ungeklärt")
    history=[j for j in jobs if j["state"] not in ("queued","uncertain")][-50:]
    db.put(QUEUE,history+[j for j in jobs if j["state"] in ("queued","uncertain")]+[job])
    return dict(queued=job["id"])


def tick(db,ctx,now):
    c=profile(db)
    if not c["enabled"] or db.pending() or not ctx["media_allowed"]():
        return
    if revision(c)!=db.get(CONFIG+".approval"):
        return
    import beets31_media as media
    work(db,ctx,c,now)
    media.tick(db,ctx,c,now)
