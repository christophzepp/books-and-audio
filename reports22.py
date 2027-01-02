"""Persistent incident routing, summary and delivery receipts (NVMe only)."""
import pgmodules31
import overview70
import report_details60 as details
import datetime as dt
import sqlite3
import contextlib
import notify24
from urllib.parse import urlsplit
from operations22 import digest
from notify24 import send
from maintenance22 import clock, ID

LEVELS=("critical","recovered","daily","weekly","info","warning")


def configure(data,old):
    cfg={"daily":data.get("daily","08:00"),"weekly":data.get("weekly",""),"channels":[]}
    for k in ("daily","weekly"):
        if cfg[k]:
            clock(cfg[k])
    if not isinstance(data.get("channels",[]),list):
        raise ValueError("Kanäle prüfen")
    previous={ch["id"]:ch for ch in old["channels"]}
    ids=set()
    for ch in data.get("channels",[]):
        if not isinstance(ch,dict) or not isinstance(ch.get("kind"),str):
            raise ValueError("Kanal ungültig")
        name=ch.get("id")
        if not isinstance(name,str) or not ID.fullmatch(name) or name in ids or len(ids)>=10:
            raise ValueError("Kanal ungültig")
        ids.add(name)
        levels=ch.get("levels",list(LEVELS[:4]))
        if not isinstance(levels,list) or not all(v in LEVELS for v in levels):
            raise ValueError("Meldungsstufen prüfen")
        cfg["channels"].append(notify24.configure(ch,previous.get(name,{}),levels))
    import decision25
    return decision25.settings(data,cfg)


def test_channel(cfg,payload):
    channel=next((ch for ch in cfg["channels"] if ch["id"]==payload.get("id")),None)
    if not channel or not channel.get("enabled",True) or payload.get("confirm") is not True:
        raise ValueError("Aktiven Kanal wählen und Testversand bestätigen")
    try:
        ok=send(channel,"Books & Audio · Testnachricht")
    except Exception:
        raise ValueError("Testversand nicht bestätigt. Freigegebenes Ziel und Zugang prüfen.") from None
    if not ok:
        raise ValueError("Dienst hat die Testnachricht abgelehnt")
    return {"ok":True}


def _read(path, reader, default=None):
    """An unavailable optional module must not suppress the other reports."""
    try:
        if path.is_symlink() or not pgmodules31.present(path):
            return default
        with contextlib.closing(pgmodules31.open_db(path, read=True, timeout=.5)) as db:
            return reader(db)
    except (OSError, sqlite3.Error, ValueError, TypeError, LookupError):
        return default


def indicator(path, query, args=()):
    value = _read(path, lambda db: db.execute(query, args).fetchone()[0])
    return str(value) if value is not None else "?"


def usage_summary(db, dates):
    import costs46
    values=costs46.usage(db,*dates)
    if not values["attempts"]:
        return "keine Anfragen"
    parts=[]
    for field,label in (("provider","belegt"),("estimate","geschätzt"),
                        ("reserved","reserviert"),("legacy","ohne Preisnachweis")):
        if values[field]:
            parts.append(f"{values[field]:.6g} {label}")
    if values["unknown"]:
        parts.append(f"{values['unknown']} ohne Preis")
    if values["cache"]:
        label=f"{values['cache']} Cachetreffer"
        if values["avoided"]:
            label+=f" (ca. {values['avoided']:.6g} gespart)"
        parts.append(label)
    if values["blocked"]:
        parts.append(f"{values['blocked']} vor Versand blockiert")
    return ", ".join(parts) or "0 laut Anbieter"


def metrics(root, since, until, *, imports=True):
    ai = root / "ai22.sqlite"
    dates = (int(since), int(until))
    prefix = ""
    if imports:
        total = indicator(root / "music.sqlite",
            "SELECT count(DISTINCT id) FROM journal WHERE status='verified' AND at>=? AND at<?", dates)
        prefix = f"{total} Importe, "
    failures = indicator(ai,
        "SELECT count(*) FROM ledger WHERE status NOT IN ('ok','cache','running') AND at>=? AND at<?", dates)
    cost = _read(ai, lambda db: usage_summary(db, dates), "unbekannt")
    checks = indicator(root.parent / "control" / "media-activity.sqlite",
        "SELECT sum(n) FROM totals WHERE name='checks' AND minute>=? AND minute<?",
        (int(since)//60, int(until)//60))
    return f"{prefix}{checks} Dateiprüfungen im Abgleich, {failures} KI-Fehler, KI-Kosten {cost}"


def summary(ops, now, period, sections=None):
    since = (now - dt.timedelta(days=period)).timestamp()
    until = now.timestamp()
    with ops.transaction(False) as con:
        counts = dict(con.execute(
            "SELECT state,count(*) FROM journal WHERE created>=? AND created<? GROUP BY state", (since, until)))
        incidents = con.execute("SELECT count(*) FROM incidents WHERE active=1").fetchone()[0]
        alarms = con.execute("SELECT count(*) FROM notices WHERE level='critical' AND stamp>=? AND stamp<?",
                             (since, until)).fetchone()[0]
    overview = overview70.status(ops)
    memory = ops.get("processes", {}).get("memory", {}).get("peak")
    peak = str(round(memory/1048576)) + " MiB" if memory else "unbekannt"
    music = ops.root / 'music.sqlite'
    ai = ops.root / 'ai22.sqlite'
    weekly = period == 7
    imports = not weekly or sections is None or 'imports' in sections
    current = metrics(ops.root, since, until, imports=imports)
    previous = ""
    if weekly:
        previous = "Vorwoche · " + metrics(ops.root, (now-dt.timedelta(days=14)).timestamp(), since, imports=imports)
    if weekly and sections is not None:
        import decision25
        for topic,key,condition in (('artists','artist24',"json_extract(t.value,'$.status')='Aufgenommen'"),
            ('playlists','createdPlaylists25','1'),('cleanup','disposal24log',"json_extract(t.value,'$.status')='Bestätigt'")):
            if topic in sections:
                stamp='t.value' if topic=='playlists' else "json_extract(t.value,'$.at')"
                count=indicator(music,f"SELECT count(*) FROM meta,json_each(meta.v) t WHERE meta.k=? AND {condition} AND {stamp}>=? AND {stamp}<?",(key,since,until))
                current+=' · '+decision25.FIELDS[topic]+' '+count

    quarantine = indicator(music, "SELECT count(*) FROM jobs WHERE status='quarantine'")
    reviews = indicator(music, "SELECT count(*) FROM jobs WHERE status IN ('review','ready','uncertain','trial')")
    queue = _read(music, lambda db: details.Music(details.MusicSnapshot(db), int(until))) if imports else None
    series = _read(ops.root / "series22.sqlite", details.series, 'Hörspiele ? zur Prüfung.')
    proposals = indicator(ai, "SELECT count(*) FROM proposals WHERE state='pending'")
    errors = _read(ai, lambda db: details.ai(db, since, until))
    failed = counts.get('error', 0) + counts.get('failed', 0)
    lines = [
        f"{'Wochenbericht' if weekly else 'Tagesbericht'} · {now:%d.%m.%Y %H:%M}",
        f"Aufträge · {counts.get('done',0)} abgeschlossen, {failed} Fehler, "
        f"{counts.get('unknown',0)} ungeklärt, {counts.get('deferred',0)} zurückgestellt.",
        overview70.describe(overview),
        f"{incidents} aktive Alarme, {alarms} neue Alarme. Speicherspitze {peak}.",
        current,
        f"Aktuell · Musik {reviews} zur Prüfung, Quarantäne {quarantine}. KI {proposals} offene Vorschläge.",
        series,
        errors,
        previous,
    ]
    if any('?' in line for line in lines if line):
        lines.append('? bedeutet ohne Messwert.')
    if queue:
        lines.extend(queue.lines())
    return details.compact(lines)


def ntfy_target(endpoint,topic=""):
    """Same destination for a direct topic URL and a base URL plus topics."""
    url=urlsplit(endpoint)
    path=url.path.rstrip("/")+("/"+topic if topic else "")
    return digest([url.scheme,url.hostname,url.port or (443 if url.scheme=="https" else 80),path])


def _ntfy_routes(ch):
    topics=notify24._as_list(ch.get("options",{}).get("topics","")) or [""]
    return {ntfy_target(ch["endpoint"],topic):topic for topic in topics}


def covers_ntfy(ops,con,target):
    return {level for ch in ops.get("schedule",{},con).get("reports",{}).get("channels",[])
            if ch.get("kind")=="ntfy" and ch.get("enabled",True) and target in _ntfy_routes(ch)
            for level in ch.get("levels",LEVELS)}


def _destinations(ch):
    if ch.get("kind")!="ntfy":
        yield ch,None,ch["id"]
        return
    for target,topic in _ntfy_routes(ch).items():
        single=dict(ch,options=dict(ch["options"],topics=topic)) if topic else ch
        # '#' cannot occur in a configured channel id. Keep the public name
        # intact, but give each receiver its own durable in-flight record.
        yield single,target,ch["id"]+"#"+target


def _reserve_ntfy(ops,con,seq,ch,target):
    # Pre-73 in-flight sends had one record for an entire group. Any of its
    # topics might already have accepted the message. Do not replay them.
    if con.execute("SELECT 1 FROM deliveries WHERE seq=? AND channel=?",(seq,ch["id"])).fetchone():
        return False
    key="notify72."+str(seq)
    owners=ops.get(key,{},con)
    if target in owners:
        return False
    owners[target]=dict(via="reports",id=ch["id"])
    ops.put(key,owners,con)
    return True


def deliver(ctx,cfg,now,sender=send):
    ops=ctx["ops"]
    reports=cfg["reports"]
    for k in ("daily","weekly"):
        if not reports[k] or (k=="weekly" and now.weekday()!=reports.get('day',0)) or now.strftime("%H:%M")<reports[k]:
            continue
        key=k+str(now.date())
        if ops.get("reported."+k)!=key:
            ops.notify(key,summary(ops,now,1 if k=="daily" else 7,reports.get("sections")),k)
            ops.put("reported."+k,key)
    with ops.transaction(False) as con:
        notices=con.execute("SELECT * FROM notices WHERE sent=0 ORDER BY seq LIMIT 10").fetchall()
    for n in notices:
        routes=(route for ch in reports["channels"]
                if ch.get("enabled",True) and n["level"] in ch["levels"]
                for route in _destinations(ch))
        for ch,target,channel_id in routes:
            with ops.transaction() as con:
                if target and not _reserve_ntfy(ops,con,n["seq"],ch,target):
                    continue
                if not con.execute("INSERT OR IGNORE INTO deliveries VALUES(?,?,'sending',?)",
                                   (n["seq"],channel_id,ops.clock())).rowcount:
                    continue
                if not target:
                    overview70.remember_target(ops, con, ch, n["seq"])
            try:
                artwork=ops.get("poster26."+str(n["seq"])) if ch.get("options",{}).get("poster") else None
                status="sent" if sender(ch,"Books & Audio · "+n["message"],**({"event_image":artwork} if artwork else {})) else "failed"
            except Exception:
                # A lost acknowledgement must not cause duplicate all-clear messages.
                status="unknown"
            with ops.transaction() as con:
                con.execute("UPDATE deliveries SET state=?,stamp=? WHERE seq=? AND channel=?",
                            (status,ops.clock(),n["seq"],channel_id))
        with ops.transaction() as con:
            con.execute("UPDATE notices SET sent=1 WHERE seq=?",(n["seq"],))
            con.execute("DELETE FROM kv WHERE k=?",("poster26."+str(n["seq"]),))
    if notices and reports["channels"]:
        try:
            overview70.observe_reports(ops)
        except (ValueError, KeyError, TypeError):
            # The delivery record is authoritative. A broken policy must
            # never prevent the next channel or cause a replay.
            ops.put("reports70.scanError", int(ops.clock()))
        else:
            if ops.get("reports70.scanError"):
                ops.put("reports70.scanError", 0)
