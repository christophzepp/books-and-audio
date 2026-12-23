"""Persistent incident routing, summary and delivery receipts (NVMe only)."""
import datetime as dt
import os
import sqlite3
import contextlib
from urllib.parse import urlsplit
import requests
from maintenance22 import clock, ID

LEVELS=("critical","recovered","daily","weekly","info","warning")


def configure(data,old):
    cfg={"daily":data.get("daily","08:00"),"weekly":data.get("weekly",""),"channels":[]}
    for k in ("daily","weekly"):
        if cfg[k]:
            clock(cfg[k])
    allowed={v.strip().lower() for v in os.environ.get("BA22_NOTIFY_HOSTS","ntfy.sh,discord.com").split(",")}
    previous={ch["id"]:ch for ch in old["channels"]}
    ids=set()
    for ch in data.get("channels",[]):
        name=ch["id"]
        kind=ch["kind"]
        if not ID.fullmatch(name) or name in ids or len(ids)>=10 or kind not in ("ntfy","discord","apprise"):
            raise ValueError("Kanal ungültig")
        ids.add(name)
        oldch=previous.get(name,{})
        endpoint=ch.get("endpoint") or oldch.get("endpoint","")
        parsed=urlsplit(endpoint)
        if (parsed.hostname not in allowed or parsed.username or parsed.password or parsed.fragment
                or parsed.scheme not in ("http","https") or len(endpoint)>1024):
            raise ValueError("Ziel über BA22_NOTIFY_HOSTS freigeben")
        if kind=="discord" and (parsed.hostname!="discord.com" or not parsed.path.startswith("/api/webhooks/")):
            raise ValueError("Discord-Webhook ungültig")
        if parsed.scheme!="https" and parsed.hostname in ("ntfy.sh","discord.com"):
            raise ValueError("HTTPS erforderlich")
        secret=ch.get("secret","")
        if not secret and oldch.get("endpoint")==endpoint and oldch.get("kind")==kind:
            secret=oldch.get("secret","")
        levels=ch.get("levels",list(LEVELS[:4]))
        if not isinstance(levels,list) or not set(levels)<=set(LEVELS):
            raise ValueError("Meldungsstufen prüfen")
        cfg["channels"].append(dict(id=name,kind=kind,endpoint=endpoint,secret=secret,levels=levels))
    return cfg


def send(ch,body):
    headers={}
    if ch.get("secret"):
        headers["Authorization"]="Bearer "+ch["secret"]
    kwargs={"data":body.encode("utf-8")}
    if ch["kind"]=="discord":
        kwargs={"json":{"content":body,"allowed_mentions":{"parse":[]}}}
    if ch["kind"]=="apprise":
        kwargs={"json":{"title":"Books & Audio","body":body}}
    with requests.Session() as session:
        session.trust_env=False
        with session.post(ch["endpoint"],headers=headers,timeout=(3,5),allow_redirects=False,stream=True,**kwargs) as result:
            return 200<=result.status_code<300


def indicator(path, query, args=()):
    if path.is_symlink() or not path.is_file():
        return "?"
    try:
        with contextlib.closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=.5)) as db:
            value=db.execute(query,args).fetchone()[0]
            return str(value) if value is not None else "?"
    except (OSError, sqlite3.Error):
        return "?"


def metrics(root,since,until):
    music=root/"music.sqlite"
    ai=root/"ai22.sqlite"
    dates=(int(since),int(until))
    imports=indicator(music,"SELECT count(DISTINCT id) FROM journal WHERE status='verified' AND at>=? AND at<?",dates)
    failures=indicator(ai,"SELECT count(*) FROM ledger WHERE status!='ok' AND at>=? AND at<?",dates)
    cost=indicator(ai,"SELECT round(coalesce(sum(cost),0),4) FROM ledger WHERE at>=? AND at<?",dates)
    checks=indicator(root.parent/"control"/"media-activity.sqlite",
        "SELECT sum(n) FROM totals WHERE name='checks' AND minute>=? AND minute<?",
        (int(since)//60,int(until)//60))
    return f"{imports} Importe, {checks} Dateiprüfungen im Abgleich, {failures} KI-Fehler, KI-Kosten {cost}"


def summary(ops,now,period):
    since=(now-dt.timedelta(days=period)).timestamp()
    with ops.transaction(False) as con:
        counts=dict(con.execute("SELECT state,count(*) FROM journal WHERE created>=? GROUP BY state",(since,)))
        incidents=con.execute("SELECT count(*) FROM incidents WHERE active=1").fetchone()[0]
        events=dict(con.execute("SELECT level,count(*) FROM notices WHERE stamp>=? GROUP BY level",(since,)))
    timeline=ops.get("timeline",{}).get("decisions",{})
    waiting=sum(d.startswith(("wartet","Restzeit","Wiedergabe","Backup","Platten")) for d in timeline.values())
    memory=ops.get("processes",{}).get("memory",{}).get("peak")
    peak=str(round(memory/1048576))+" MiB" if memory else "unbekannt"
    current=metrics(ops.root,since,now.timestamp())
    quarantine=indicator(ops.root/"music.sqlite","SELECT count(*) FROM jobs WHERE status='quarantine'")
    reviews=indicator(ops.root/"music.sqlite","SELECT count(*) FROM jobs WHERE status IN ('review','ready','uncertain','trial')")
    series=indicator(ops.root/"series22.sqlite","SELECT count(*) FROM episodes WHERE json_extract(value,'$.state') IN ('conflict','preview')")
    proposals=indicator(ops.root/"ai22.sqlite","SELECT count(*) FROM proposals WHERE state='pending'")
    previous=" Vorwoche · "+metrics(ops.root,since-7*86400,since) if period==7 else ""
    return (f"{period} Tag(e) · {counts.get('done',0)} abgeschlossene Aufträge, {counts.get('error',0)} Fehler, "
            f"{incidents} offene Vorfälle, {counts.get('unknown',0)} ungeklärte Ausführungen, "
            f"{waiting} wartende Wartungsschritte, {events.get('critical',0)} neue Alarme. Speicherspitze {peak}. "
            f"{current}. Quarantäne {quarantine}. Zur Prüfung · Musik {reviews}, Hörspiele {series}, KI {proposals}."
            f"{previous} · ? bedeutet ohne Messwert.")


def deliver(ctx,cfg,now,sender=send):
    ops=ctx["ops"]
    reports=cfg["reports"]
    for k in ("daily","weekly"):
        if not reports[k] or (k=="weekly" and now.weekday()!=0) or now.strftime("%H:%M")<reports[k]:
            continue
        key=k+str(now.date())
        if ops.get("reported."+k)!=key:
            ops.notify(key,summary(ops,now,1 if k=="daily" else 7),k)
            ops.put("reported."+k,key)
    with ops.transaction(False) as con:
        notices=con.execute("SELECT * FROM notices WHERE sent=0 ORDER BY seq LIMIT 10").fetchall()
    for n in notices:
        for ch in reports["channels"]:
            if n["level"] not in ch["levels"]:
                continue
            with ops.transaction() as con:
                if not con.execute("INSERT OR IGNORE INTO deliveries VALUES(?,?,'sending',?)",
                                   (n["seq"],ch["id"],ops.clock())).rowcount:
                    continue
            try:
                status="sent" if sender(ch,"Books & Audio · "+n["message"]) else "failed"
            except Exception:
                # A lost acknowledgement must not cause duplicate all-clear messages.
                status="unknown"
            with ops.transaction() as con:
                con.execute("UPDATE deliveries SET state=? WHERE seq=? AND channel=?",(status,n["seq"],ch["id"]))
        with ops.transaction() as con:
            con.execute("UPDATE notices SET sent=1 WHERE seq=?",(n["seq"],))
