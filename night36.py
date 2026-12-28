"""Compare the effective host schedule with the GUI. No commands or secrets in a preset."""
import datetime as dt
import json
from decimal import Decimal
from night_host36 import public_last, tdarr_summary, MAX_AGE
from zoneinfo import ZoneInfo

import media_plan36 as media
import protection36 as protection
from night_host36 import SERVICES, CLOCK, NAME, selector, WATCHES

BERLIN=ZoneInfo("Europe/Berlin")


def draft(cfg):
    plan=media.preset()
    plan["min_free"]=max(plan["min_free"],cfg["min_free"])
    return plan


def merge(cfg,payload):
    if (cfg["mode"]!="compare" or payload.get("confirm") is not True or
            set(payload)-{"revision","confirm","replace_ids"}):
        raise ValueError("Übernahme nur als bestätigter Entwurf im Vergleichsmodus")
    plan=draft(cfg)
    existing={t["id"]:t for t in cfg["tasks"]}
    allowed=set(existing) & {t["id"] for t in plan["tasks"]}
    change=payload.get("replace_ids",[])
    if (not isinstance(change,list) or not all(type(k) is str and k in allowed for k in change)
            or len(set(change))!=len(change)):
        raise ValueError("Nur vorhandene gleichnamige Aufgaben lassen sich ersetzen")
    for t in plan["tasks"]:
        if t["id"] not in existing or t["id"] in change:
            existing[t["id"]]=t
    return {**cfg,**plan,"tasks":list(existing.values())}


def approvals():
    """Review aid only. No owner, no deployment, no actual grant."""
    return [dict(id=t["id"],adapter="media36",max_minutes=t["duration"],after_backup=t["after_backup"],
                 template={k:t[k] for k in ("kind","action","target","params","resources")})
            for t in media.preset()["tasks"]]


def verify_task(task):
    """Apply the same immutable parts of the native contract before host review."""
    import maintenance22 as m
    from media_adapter36 import check_template
    ref=next((x for x in media.preset()["tasks"] if x["id"]==task["id"]),None)
    try:
        if (not ref or task["duration"]>ref["duration"] or task["after_backup"]!=ref["after_backup"]
                or not set(ref["deps"])<=set(task["deps"]) or m.offset(task["start"])<m.offset(ref["start"])):
            raise ValueError()
        check_template(ref,m.template(task),dt.date(2026,1,1))
        if ref["action"]=="run" and ref["target"]=="neutarr" and (
                ref["duration"]!=task["duration"] or ref["start"]!=task["start"]):
            raise ValueError()
    except (ValueError,TypeError,KeyError):
        raise ValueError("Die Aufgabe "+task["id"]+" widerspricht den Grenzen der Hostvorlage.") from None


def verify_native(cfg,names):
    if cfg["zone"]!="Europe/Berlin":
        raise ValueError("Native Medienaufgaben erfordern die Berliner Zeitzone.")
    active={t["id"]:t for t in cfg["tasks"] if t["id"] in names and t["enabled"]}
    for task in active.values():
        verify_task(task)
        if task["target"]=="tdarr":
            # Never let the original encoder admit work beyond the global GUI limit.
            import maintenance22 as m
            if (m.offset(task["params"]["encoder_end"])>m.offset(cfg["tdarr_encode"])
                    or m.offset(task["params"]["latest_dispatch"])>m.offset(cfg["tdarr_queue"])):
                raise ValueError("Die Tdarr-Aufgabengrenzen an das globale Fenster anpassen.")
        for ref in media.preset()["tasks"]:
            if ref["id"]==task["id"] and any(
                    dep not in active or not set(task["days"]) <= set(active[dep]["days"]) for dep in ref["deps"]):
                raise ValueError("Native Vorgänger und gemeinsame Wochentage für "+task["id"]+" prüfen.")
    ids=[t["params"]["library_id"] for t in active.values() if t["target"]=="bookorbit"]
    if len(set(ids))!=len(ids):
        raise ValueError("BookOrbit-Bibliotheken dürfen nicht doppelt laufen.")


def obj(value):
    return value if type(value) is dict else {}


def row(identifier,label,expected,actual=None,state=None):
    if not state:
        state="unavailable" if actual is None else "match" if actual==expected else "different"
    return dict(id=identifier,label=label,expected=expected,actual="–" if actual is None else actual,state=state)


def timer(key,label,times,timers,berlin=True):
    info=obj(timers.get(key))
    persistent=key=="backup"
    def display(values,catch_up,enabled):
        return ", ".join(sorted(set(values)))+(" · nachholen" if catch_up else "")+("" if enabled else " · inaktiv")
    expected=display(times,persistent,True)
    observed=info.get("times")
    if (not berlin or not isinstance(observed,list) or not 1<=len(observed)<=96
            or not all(type(t) is str and CLOCK.fullmatch(t) for t in observed)
            or not all(type(info.get(k)) is bool for k in ("active","persistent"))):
        return row(key,label,expected)
    return row(key,label,expected,display(observed,info["persistent"],info["active"]))


# Exact conversions for the only settings accepted from the privileged projection.
# A value smaller by even one byte must never round to a matching policy.
_FIELDS = (
    ("maintenance","weekly_scrub_day","Teilprüfung · Wochentag ab Montag (0)","weekly_scrub_day",1),
    ("maintenance","enabled","Speicherwartung freigegeben","expect_storage_enabled",1),
    ("guard","sync_enabled","SnapRAID-Abgleich freigegeben","expect_sync_enabled",1),
    ("tdarr","enabled","Tdarr freigegeben","expect_tdarr_enabled",1),
    ("tdarr","max_files","Tdarr · Höchstzahl","max_files",1),
    ("tdarr","max_source_bytes","Tdarr · Quelle (GiB)","max_source_gib",2**30),
    ("tdarr","cache_limit_bytes","Tdarr · Cache (GiB)","cache_limit_gib",2**30),
    ("tdarr","free_reserve_bytes","Tdarr · Reserve (GiB)","min_free_gib",2**30),
    ("tdarr","minimum_age_seconds","Tdarr · Mindestalter (Stunden)","min_age_hours",3600),
    ("tdarr","minimum_saving_ratio","Tdarr · Mindestersparnis (%)","min_saving_percent",.01),
)


def native_template(task):
    return any(all(task[k]==t[k] for k in ("id","target","kind","action")) for t in media.preset()["tasks"])


def _convert(value, key, scale):
    if key in protection.SWITCHES:
        return value if type(value) is bool else None
    if key=="min_saving_percent":
        if type(value) not in (int,float) or not 0 <= value < 1:
            return None
    elif type(value) is not int or not 0 <= value <= 2**53:
        return None
    if scale >= 1:
        whole, remainder = divmod(value,scale)
        if not remainder:
            return whole
        return str(value) + (" Sekunden" if scale==3600 else " Bytes")
    actual=Decimal(str(value))*100
    return int(actual) if actual==int(actual) else str(actual)+" %"


def _project(cfg,host,now):
    import maintenance22 as m
    options=protection.validate(cfg.get("protection36",{}))
    current=next((t for t in cfg["tasks"] if t["id"]=="tdarr_video"),None)
    standard=next(t for t in media.preset()["tasks"] if t["id"]=="tdarr_video")
    video=current if current and native_template(current) else standard
    stamp=host.get("settings_at",host.get("timestamp"))
    fresh=(type(host.get("version")) is int and host["version"]==1
           and all(type(t) in (float,int) and 0<=now.timestamp()-t<=MAX_AGE
            for t in (stamp,host.get("timestamp"))))
    source=host.get("settings_source","direct")
    if not fresh or source not in ("direct","collector") or (source=="collector" and "settings_at" not in host):
        source="unknown"
    actuals=obj(host.get("settings")) if source!="unknown" else {}
    rows=[]
    values={}
    for section,key,label,dest,scale in _FIELDS:
        expected=(options if dest in options else video["params"]).get(dest)
        actual=_convert(obj(actuals.get(section)).get(key),dest,scale)
        if type(actual) in (bool,int):
            values[dest]=actual
        rows.append(row(section+"."+key,label,expected,actual))
    count=sum(r["state"]=="different" for r in rows)
    view=dict(rows=rows,changes=count,source=source,timestamp=stamp if source!="unknown" else None,
              fingerprint=None,reason="",last=public_last(host.get("last")) if fresh else None)
    if len(values)!=len(_FIELDS):
        view["reason"]="Für die Übernahme müssen alle zehn Werte aktuell und ohne Rundung darstellbar sein."
    elif "settings_at" not in host or "settings_source" not in host:
        view["reason"]="Die Hostanbindung meldet noch keine eigene Messzeit und Herkunft für die Übernahme."
    elif cfg["mode"]!="compare":
        view["reason"]="Die Übernahme ist nur im Vergleichsmodus möglich."
    elif current is None:
        view["reason"]="Zuerst die Nachtlaufvorlage mit der Tdarr-Aufgabe als Entwurf übernehmen."
    elif video is not current:
        view["reason"]="Die gleichnamige eigene Aufgabe bleibt unverändert. Die native Tdarr-Vorlage fehlt."
    else:
        changes={k:v for k,v in values.items() if k in options}
        params={k:v for k,v in values.items() if k not in options}
        replacement=dict(video,params={**video["params"],**params})
        try:
            projection=protection.validate({**options,**changes})
            verify_task(replacement)
        except ValueError:
            view["reason"]="Die Serverwerte liegen außerhalb der erlaubten Vorlage. Freigaben separat prüfen."
        else:
            if count:
                view["fingerprint"]=m.digest([source,values])
                return view,dict(cfg,protection36=projection,tasks=[
                    replacement if t["id"]=="tdarr_video" else t for t in cfg["tasks"]])
    return view,None


def adopt(cfg, payload, now, host):
    if (set(payload)!={"revision","confirm","fingerprint"} or payload["confirm"] is not True
            or type(payload["fingerprint"]) is not str):
        raise ValueError("Übernahme der Serverwerte ausdrücklich bestätigen.")
    view, updated=_project(cfg,obj(host),now)
    if updated is None or view["fingerprint"]!=payload["fingerprint"]:
        raise ValueError("Die Serverwerte sind nicht vollständig, nicht mehr aktuell oder geändert. Bitte neu laden.")
    return updated


def _full_scrub(items,host,options,day):
    s=obj(host.get("settings"))
    full=obj(s.get("full"))
    try:
        date=dt.date.fromisoformat(full.get("date"))
        clock=full.get("not_before")
        if type(clock) is str and CLOCK.fullmatch(clock) and date>day:
            items.append(row("full","Einmalige Vollprüfung",
                (options["full_scrub_date"]+" "+options["full_scrub_time"]) if options["full_scrub_date"] else "kein Termin",
                date.isoformat()+" "+clock))
            return
    except (TypeError,ValueError):
        pass
    if options["full_scrub_date"]:
        items.append(row("full","Einmalige Vollprüfung",options["full_scrub_date"]+" "+options["full_scrub_time"]))


def _phases(items,host,main):
    from media_adapter36 import phase_selector
    raw=obj(host.get("phases"))
    if not raw:
        items.append(row("phases","Reihenfolge der Hauptphasen",len(main)))
        return
    for order,t in enumerate(main):
        name=t["id"]
        data=obj(raw.get(name))
        def display(index,duration,heavy):
            return f"{index+1}. · {duration} Min."+(" · intensiv" if heavy else "")
        expected=display(order,t["duration"],"disks" in t["resources"] and name!="tdarr_video")
        proof=None
        if (type(data.get("order")) is int and type(data.get("duration")) is int
                and type(data.get("heavy")) is bool):
            proof=display(data["order"],data["duration"],data["heavy"])
        if proof and data.get("selector")!=selector(*phase_selector(t,t["params"])):
            if data.get("selector") is None:
                proof=None
            else:
                proof+=" · andere Aktion"
        items.append(row("phase."+name,name,expected,proof))
    known={t["id"] for t in main}
    for key in list(raw)[:128]:
        if type(key) is str and NAME.fullmatch(key) and key not in known:
            items.append(row("phase."+key,key,"–","Zusätzliche Hostphase","extra"))


def report(cfg,now,evidence):
    import maintenance22 as m
    plan=draft(cfg)
    options=protection.validate(cfg.get("protection36",{}))
    day=m.night(now.astimezone(BERLIN))
    calendar=protection.calendar(options,day)
    stored={t["id"]:t for t in cfg["tasks"]}
    standard={t["id"]:t for t in plan["tasks"]}
    stamp=obj(evidence).get("timestamp")
    live=(type(stamp) in (int,float) and 0<=now.timestamp()-stamp<=MAX_AGE and
          type(evidence.get("version")) is int and evidence["version"]==1)
    host=evidence if live else {}
    gaps=[]
    if not live:
        gaps.append("Aktueller Hostvergleich fehlt. Die Vorlage zeigt die erwartete Konfiguration.")
    if not cfg["tasks"]:
        gaps.append("Der Medienplan ist leer. Die Vorlage kann als Entwurf übernommen werden.")
    if cfg["zone"]!="Europe/Berlin":
        gaps.append("Die Medienzeitzone weicht von der Berliner Hostzeit ab. Medienzeiten separat prüfen.")
    timers=obj(host.get("timers"))
    evening=stored.get("neutarr_evening",standard["neutarr_evening"])["start"]
    main=stored.get("neutarr_handoff",standard["neutarr_handoff"])["start"]
    items=[timer("media","Medienlauf",[evening,main],timers,cfg["zone"]=="Europe/Berlin"),
           timer("backup","Kopia",[options["backup_time"]],timers),
           timer("snapraid","SnapRAID",[options["snapraid_time"]],timers),
           timer("storage","Nachholprüfungen",[r["time"] for r in calendar
              if r["id"].startswith("storage") and r["id"]!="storage-end"],timers)]
    for key,(_,boot,persistent) in WATCHES.items():
        spec=obj(timers.get(key))
        actual=None
        if (all(type(spec.get(k)) is int for k in ("interval","boot"))
                and all(type(spec.get(k)) is bool for k in ("active","persistent"))):
            actual=f'{spec["interval"]} s · Boot +{spec["boot"]} s'
            if not spec["active"]:
                actual+=" · inaktiv"
            if persistent!=spec["persistent"]:
                actual+=" · Nachholen abweichend"
        items.append(row("timer."+key,protection.WATCHES[key][0],f"{options[key]} s · Boot +{boot} s",actual))
    for key in SERVICES:
        info=obj(obj(host.get("units")).get(key))
        actual=None
        if type(info.get("failed")) is bool:
            actual="Fehlgeschlagen" if info["failed"] else "Kein Dienstfehler"
            if info["failed"]:
                gaps.append("Der Host meldet einen Fehler bei "+key+".")
        items.append(row("unit."+key,key,"Kein Dienstfehler",actual))
    blocked=obj(host.get("blocked"))
    if (type(blocked.get("id")) is str and blocked["id"] in standard
            and type(blocked.get("inflight")) is bool):
        gaps.append("Zuletzt blockierte Phase · "+blocked["id"]+
                    (". Laufende Arbeit ist weiterhin möglich." if blocked["inflight"] else "."))
    info,_=_project(cfg,host,now)
    items.extend(info["rows"])
    _full_scrub(items,host,options,day)
    video=stored.get("tdarr_video")
    if video and native_template(video) and (video["params"].get("cache_limit_gib")!=150
            or video["params"].get("min_free_gib")!=200):
        gaps.append("Der aktuelle Controller setzt 150 GiB Cache und 200 GiB Reserve voraus. Abweichende Vorgaben sperren den Start.")

    _phases(items,host,[t for t in plan["tasks"] if t["target"]!="neutarr"])
    if live and any(r["state"]=="unavailable" for r in items):
        gaps.append("Einzelne Hostwerte sind nicht belegt. Fehlende Daten gelten als ungeprüft.")
    if any(r["state"] in ("different","extra") for r in items):
        gaps.append("Abweichende Hostwerte prüfen. Der Entwurf ändert keine Hosttimer.")
    result=[]
    def summary(t):
        return f'{t["start"]} – {t["latest"]} · {t["duration"]} Min.'
    for name,template in standard.items():
        current=stored.get(name)
        state="missing" if not current else "disabled" if not current["enabled"] else (
            "match" if m.digest(template)==m.digest(current) else "different")
        detail=summary(current) if current else "–"
        if current and state=="different":
            differing=[k for k in template if m.digest(current.get(k))!=m.digest(template[k])]
            detail+=" · "+", ".join(differing)
        result.append(row(name,name,summary(template),detail,state))
    for name in sorted(stored.keys()-standard.keys()):
        result.append(row(name,name,"–",summary(stored[name]),"extra"))
    if cfg["zone"]=="Europe/Berlin":
        for key,label in (("neutarr_evening","NeutArr-Abendsuche"),("neutarr_handoff","Medienkette"),
                          ("neutarr_tail","Nachsuche nur bei rechtzeitiger Sicherung")):
            t=stored.get(key,standard[key])
            if t["enabled"] and day.weekday() in t["days"]:
                calendar.append(dict(id=key,time=t["start"],label=label+(" · Vorlage" if key not in stored else "")))
        calendar.sort(key=lambda t:m.offset(t["time"]))
    return dict(preset=plan,protected37=info,tdarr39=tdarr_summary(host.get("tdarr39"), now.timestamp()),
                descriptions=media.DESCRIPTIONS,protection=options,fields=protection.FIELDS,
                help=protection.HELP,policies=protection.POLICIES,calendar=calendar,actual=items,media=result,
                gaps=gaps,timestamp=stamp if live else None)


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("--templates",action="store_true",required=True)
    parser.parse_args()
    print(json.dumps({"approved":approvals()},ensure_ascii=False,indent=2))
