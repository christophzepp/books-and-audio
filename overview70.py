"""Shared NVMe-only read model. No host calls, media probes or message replays."""
import managed40
import links71
from operations22 import digest

REPORTS = "reports70.targets"


def channel_label(value):
    """Keep distinct routes visible without publishing topic names or URLs."""
    name,sep,target = value.partition("#")
    return name+" · Ziel "+target[:8] if sep else name


def remember_target(db, con, channel, seq):
    """Distinguish a replacement endpoint from the same channel after password rotation."""
    targets = db.get(REPORTS, {}, con)
    opts = channel.get("options", {})
    kind = channel.get("kind", "")
    keys = ("topics", "topic", "chat", "to", "recipients", "urls", "host", "user", "devices",
            "channel", "port", "method")
    if kind == "apprise":
        keys += ("mode", "key", "tags")
    routing = {k: opts[k] for k in keys if k in opts}
    target = digest([kind, channel.get("endpoint", ""), routing])
    previous = targets.get(channel["id"], {})
    if previous.get("seq", -1) >= seq:
        return
    # While the new send is in flight, channels() still shows the last result.
    targets[channel["id"]] = dict(seq=seq, target=target, kind=kind,
                                  previous={k:previous[k] for k in ("seq","target","kind") if k in previous})
    if len(targets) > 256:
        targets.pop(min(targets, key=lambda k: targets[k]["seq"]))
    db.put(REPORTS, targets, con)


def channels(db):
    with db.transaction(False) as con:
        targets = db.get(REPORTS, {}, con)
        rows = con.execute("""
            SELECT channel,state,stamp,seq FROM (
                SELECT channel,state,stamp,seq,row_number() OVER
                    (PARTITION BY channel ORDER BY seq DESC,stamp DESC) AS rn
                FROM deliveries WHERE state!='sending' OR stamp<=?
            ) recent WHERE rn=1 ORDER BY stamp DESC,seq DESC,channel""", (db.clock()-300,)).fetchall()
        # A previous aggregate failure can only be cleared when *each*
        # original topic has a newer successful attempt on that channel.
        delivered = {name:(at,num) for name,result,at,num in rows
                     if "#" in name and result in ("sent","done")}
        legacy = {}
        for name,result,_,num in rows:
            if "#" in name or result in ("sent","done") or targets.get(name,{}).get("kind")!="ntfy":
                continue
            owners = db.get("notify72."+str(num),{},con)
            newer = [delivered.get(name+"#"+key) for key,owner in owners.items()
                     if owner.get("via")=="reports" and owner.get("id")==name]
            if newer and all(step and step[1]>num for step in newer):
                legacy[name]=max(newer,key=lambda step:step[1])
    for channel, state, stamp, seq in rows:
        label = channel_label(channel)
        channel, sep, target = channel.partition("#")
        if sep:
            # The report queue stores the same per-topic digest used by
            # ntfy35, independently of topic order and direct URL notation.
            meta = dict(kind="ntfy",target=target)
        else:
            meta = targets.get(channel, {})
            if meta.get("seq") != seq:
                meta = meta.get("previous", {})
            if meta.get("seq") != seq:
                meta = {}
            if channel in legacy:
                stamp,seq=legacy[channel]
                state="sent"
        # No destination URLs, credentials or message text in the read model.
        yield dict(channel=label, state="timeout" if state=="sending" else state,
                   stamp=int(stamp), seq=seq, kind=meta.get("kind", ""),
                   key=digest(["report70", channel, meta.get("target")]))


def delivery_findings(db):
    for ch in channels(db):
        state = ch["state"]
        success = state in ("sent", "done")
        if not success and state not in ("failed", "error", "unknown", "timeout"):
            continue
        reason = ("Der Dienst hat eine neuere Meldung angenommen." if success else
                  "Annahme des Berichts unklar. Vor erneutem Versand den Verlauf prüfen."
                  if state in ("unknown", "timeout") else
                  "Bericht abgelehnt. Ziel und Anmeldung des Kanals prüfen.")
        yield dict(key=ch["key"], task="maintenance.ntfy" if ch["kind"]=="ntfy" else "maintenance.server",
                   category="report", title=ch["channel"], reason=reason,
                   state="resolved" if success else "open",
                   action="review", risk="read", proposal="Wartung öffnen und unter Meldungen den Berichtskanal prüfen.",
                   evidence=dict(status=state, check="delivery", seq=ch["seq"], at=ch["stamp"]),
                   details={})


def observe_reports(db):
    import problems68
    policy = problems68.policy(db)
    if policy["server"] != "off":
        findings = list(delivery_findings(db))
        if findings:
            problems68.observe(db, "server", findings, policy)


def _group(item, state):
    status = item.get("evidence", {}).get("status")
    if state in ("failed", "uncertain"):
        return "critical"
    if state in ("approved", "running") or status=="running":
        return "running"
    if item.get("category") == "forecast":
        return "decision"
    if item.get("category") in ("report","incident") or status in ("failed", "blocked", "skipped", "uncertain", "error"):
        return "critical"
    return "window" if status=="deferred" else "decision"


def records(db,book,snapshot=None):
    """Overlay only newer, read-only observations, including between diagnostic scans.

    No disabled analyzer is started. Transient findings carry no authorization
    and cannot be submitted as persistent repair commands.
    """
    import night69
    if snapshot is None:
        snapshot = night69.overview(db) if managed40.selected() else {}
    rows = dict(book["items"])
    def merge(area, item, at):
        rid = digest([area,item["key"]])
        old = rows.get(rid)
        if old:
            if old["state"]=="running":
                return
            observed = old["item"].get("evidence",{})
            evidence = item.get("evidence",{})
            if item.get("category")=="report":
                previous = max(observed.get("seq",0), ((old.get("receipt") or {}).get("evidence") or {}).get("seq",0))
                if previous > evidence.get("seq",0):
                    return
            elif old["at"] > at:
                return
            if old["state"]!="resolved" and item["state"]!="resolved" and observed==evidence:
                return
            if old["state"]=="resolved" and item["state"]=="resolved":
                return
        if item["state"]=="resolved":
            if old:
                rows.pop(rid)
            return
        rows[rid] = dict(id=rid,area=area,item=item,first=int(at),at=int(at),seen=int(at),
                         state="review",attempts=0,transient=True)

    if snapshot.get("current"):
        for finding in snapshot.get("rows", []):
            merge("night",finding,snapshot["at"])
    for item in delivery_findings(db):
        merge("server",item,item["evidence"]["at"])
    # Incident state is authoritative between scans. Preserve the durable entry
    # and its history, but project only one link to the affected service.
    known = {r["item"]["key"] for r in rows.values() if r["area"]=="server"
             and (r["item"].get("category")=="incident" or r["item"].get("evidence",{}).get("check")=="incident")}
    specific = {r["item"]["monitor71"]:r for r in rows.values()
                if r["state"]!="resolved" and r["item"].get("monitor71")}
    for _,item in links71.incident_rows(db, current=True, known=known):
        rid = digest(["server",item["key"]])
        old = rows.get(rid)
        case = specific.get(item["key"])
        if case and item["state"]=="open":
            rows[case["id"]]=dict(case,item=dict(case["item"],notices71=item["notices71"]))
            if old and old["state"]!="resolved":
                rows.pop(rid)
        elif item["state"]=="resolved":
            if old and old["state"]!="resolved" and old["state"]!="running":
                rows.pop(rid)
        elif old and old["state"]!="resolved":
            rows[rid]=dict(old,item=item)
        else:
            merge("server",item,max(item["evidence"]["at"],(old or {}).get("at",0)))
    # Older server scans recorded the same active plan alarm as a second
    # diagnostic. Keep its durable history but show the specific case once.
    jobs = {"plan40."+r["item"]["job"] for r in rows.values()
            if r["area"]=="night" and r["state"]!="resolved" and r["item"].get("job")}
    if any(r["area"]=="night" and r["state"]!="resolved" and r["item"].get("title")=="Wartungsplan"
           for r in rows.values()):
        jobs.add("plan40.connection")
    for key in jobs:
        rid=digest(["server",digest(["monitor",key])])
        if rid in rows and rows[rid]["state"]!="resolved":
            rows.pop(rid)
    return rows.values()


def status(db):
    import night69
    import problems68
    import os
    from pathlib import Path
    import sync70
    host = managed40.selected()
    snapshot = night69.overview(db) if host else {}
    local = {} if host else db.get("timeline", {})
    stamp=local.get("at")
    if host:
        current = bool(snapshot.get("current") and snapshot.get("ready"))
    else:
        import maintenance22
        schedule = db.get("schedule", maintenance22.DEFAULTS)
        current = (type(stamp) in (float,int) and
                   0 <= db.clock()-stamp <= max(180, 3*schedule.get("interval",30)) and
                   ("plan" not in local or local["plan"] == maintenance22.signature(schedule)))
    cases = {}
    jobs = set()
    labels = {}
    review_keys = None
    for record in records(db,problems68.read(db),snapshot):
        if record["state"]=="resolved":
            continue
        item = record["item"]
        category = item.get("category") or record["area"]
        cases[record["id"]] = dict(area=record["area"],category=category,
                          title=problems68.clean((item.get("metadata") or {}).get("title") if item.get("ref71") and
                          (item.get("metadata") or {}).get("title") else item.get("title",""),120),
                          reason=problems68.clean(item.get("reason",""),170),at=int(record["at"]),
                          page=links71.page(item),monitor71=item.get("monitor71") or (item["key"] if category=="incident" else None),
                          **links71.inbox(item),
                          group=_group(item,record["state"]),job=item.get("job",""),
                          status=item.get("evidence",{}).get("status",""),id=record["id"])
        code = item.get('evidence',{}).get('code')
        if code in ('audiobook_review','ebook_review','podcast_review'):
            # Use the stable, fully scoped key for pre-upgrade records too.
            entry = cases[record["id"]]
            entry['ref71'] = item['key']
            if review_keys is None:
                try:
                    groups = sync70.review_keys(Path(os.environ.get('ADMIN_STATE_DIR','/admin-state')) / 'control')
                    review_keys = {name:set(keys.values()) for name, keys in groups.items()}
                except (OSError,ValueError,TypeError,AttributeError,KeyError):
                    review_keys = {}
            scoped = review_keys.get('podcasts' if code == 'podcast_review' else 'books')
            if scoped is not None and item['key'] not in scoped:
                entry.update(reason='Früheres Konto oder frühere Zuordnung. Der ursprüngliche Fall bleibt offen.',
                             page='problems68')
    entries = sorted(cases.values(), key=lambda r: (r["group"]!="critical", -r["at"], r["id"]))
    for r in entries:
        if r["area"] == "night":
            if r["job"]:
                jobs.add("plan40."+r["job"])
            if r["title"]=="Wartungsplan":
                jobs.add("plan40.connection")
            if r["category"] in ("job","phase"):
                labels[r["title"]] = r["reason"]
    decisions = labels if host else (local.get("decisions", {}) if current else {})
    counts = dict(problems_open=len(entries),
                  maintenance_open=sum(r["category"] in ("job","phase") for r in entries),
                  forecasts=sum(r["category"]=="forecast" for r in entries),
                  unverified=sum(r["area"]=="night" and r["status"] in
                                 ("unverified","uncertain","unknown") for r in entries),
                  delivery_open=sum(r["category"]=="report" for r in entries))
    host_jobs = None
    if host:
        # Unstarted reservations have no problem record. Deduplicate them with
        # active deferred/blocked records by job, never by their display text.
        waiting_for = {r["job"] or r["id"] for r in entries if r["category"] in ("job","phase")
                       and r["status"] in ("pending","deferred","blocked")}
        if current:
            facts = snapshot.get("facts", {})
            states = {job: facts.get(key) for job,key in managed40.KEYS.items()}
            states["lidarr_tail"] = facts.get("lidarr_tail")
            if facts.get("neutarr_tail")=="running":
                states[managed40.MEDIA]="running"
            waiting_for.update(job for job,value in states.items() if value == "pending")
            host_jobs = dict(pending=sum(v=="pending" for v in states.values()),
                             running=sum(v in ("started","running") for v in states.values()),
                             planned=sum(v=="idle" for v in states.values()),
                             confirmed=sum(v in ("verified","archived","synchronized","unchanged") for v in states.values()))
        waiting = len(waiting_for)
    else:
        waiting = sum(d.startswith(("wartet","Restzeit","Wiedergabe","Backup","Platten")) for d in decisions.values())
    return dict(host=host, current=current, at=snapshot.get("at") if host else local.get("at"),
                counts=counts, waiting=waiting if current else None, host_jobs=host_jobs, decisions=decisions,
                entries=entries, covered=sorted(jobs))


def dashboard(summary):
    return {k:v for k,v in summary.items() if k not in ("entries","covered")}


def describe(summary):
    c = summary["counts"]
    waiting = summary["waiting"]
    jobs = summary.get("host_jobs")
    progress = (f" Serveraufträge · {jobs['pending']} vorgemerkt, {jobs['running']} laufend, "
                f"{jobs['planned']} eingeplant, {jobs['confirmed']} bestätigt." if jobs else "")
    return (("Serverzeitplan" if summary["host"] else "Lokaler Zeitplan") +
            (" · Stand fehlt oder ist veraltet" if not summary["current"] else " · aktueller Stand") +
            f" · {c['problems_open']} offene Befunde, {c['maintenance_open']} offene Wartungsaufgaben, " +
            f"{c['unverified']} unbestätigt. Prognosehinweise · {c['forecasts']}. " +
            f"Berichtskanäle mit Fehler · {c['delivery_open']}. Wartende Schritte · {waiting if waiting is not None else '?'}.{progress}")
