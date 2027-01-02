"""Lidarr sources. The supervisor owns listeners; the UI only changes profiles."""
import contextlib
import ipaddress
import socket
import sys
import subprocess
import json
import os
from pathlib import Path
import re
import signal
import sqlite3
import threading
import time
from urllib.parse import urlsplit

from operations22 import Operations, digest
import service_checks72 as checks

PROFILE = "lidarr29.config"
REPORT = "lidarr29.comparison"
BEAT = "heartbeat.lidarr29"
PORTS = dict(indexer=8980, sab=8981, tidarr=8982)
DEFAULT = dict(enabled=False, lidarr_url="http://lidarr:8686", tidarr_url="http://tidarr:8484",
               sab_url="http://sabnzbd:8080", country="DE", cooldown_hours=24, workers=2, interval=1800)
KEYS = ("lidarr_key", "tidarr_key", "sab_key")
IDLE = dict(revision=0, config=DEFAULT, secrets={})


def available():
    return os.getenv("BA_LIDARR29") == "1"


def origin(value):
    try:
        parts = urlsplit(value)
        host = parts.hostname or ''
        valid = (parts.scheme in ('http','https') and 0 < (parts.port or 0) <= 65535
                 and parts.netloc == f"{host}:{parts.port}" and not parts.path
                 and re.fullmatch(r'[a-z0-9][a-z0-9.-]{0,251}',host)
                 and value == f"{parts.scheme}://{parts.netloc}")
    except (ValueError,TypeError,AttributeError):
        valid = False
    if not valid:
        raise ValueError("Bitte eine interne Basisadresse mit Port ohne Pfad oder Zugangsdaten eingeben.")
    return value


def allowed(name):
    service = name.split('_')[0].upper()
    return {origin(v.strip()) for v in os.environ.get(
        "BA_LIDARR29_" + service + "_ORIGINS", DEFAULT[name]).split(',') if v.strip()}


def secret(value):
    if not isinstance(value,str) or not re.fullmatch(r'[!-~]{8,512}',value):
        raise ValueError("Den API-Schlüssel prüfen.")
    return value


def validate(data):
    if (not isinstance(data,dict) or set(data)!=set(DEFAULT)
            or any(type(data[k]) is not type(v) for k,v in DEFAULT.items())):
        raise ValueError("Ungültiges Quellenprofil.")
    data = dict(data)
    if not re.fullmatch('[a-zA-Z]{2}',data['country']):
        raise ValueError("Für das Land bitte zwei Buchstaben angeben.")
    data['country'] = data['country'].upper()
    if not 1<=data['workers']<=4 or not 0<=data['cooldown_hours']<=168:
        raise ValueError("Zwischen 1 und 4 Prüfprozesse und 0 bis 168 Stunden Wartezeit wählen.")
    if data['interval'] != 0 and not 300<=data['interval']<=86400:
        raise ValueError("Für den Vergleich 300 bis 86400 Sekunden oder 0 für manuell wählen.")
    for name in ('lidarr_url','tidarr_url','sab_url'):
        if origin(data[name]) not in allowed(name):
            raise ValueError("Diese Basisadresse ist im Hostprofil nicht freigegeben.")
    if len({data[n] for n in ('lidarr_url','tidarr_url','sab_url')}) != 3:
        raise ValueError("Drei getrennte Dienstadressen angeben.")
    return data


def keys(profile):
    """Host-provided secrets are pinned to their configured origins."""
    result = {}
    for key in KEYS:
        value = profile['secrets'].get(key)
        if value:
            result[key] = secret(value)
            continue
        name = key.split('_')[0] + '_url'
        fn = os.environ.get('BA_LIDARR29_'+key.upper()+'_FILE')
        if not fn or profile['config'][name]!=os.environ.get('BA_LIDARR29_'+name.upper(), DEFAULT[name]):
            continue
        try:
            with Path(fn).open('rb') as f:
                result[key]=secret(f.read(515).decode('ascii').strip())
        except (OSError,ValueError):
            continue
    return result


def mode(profile):
    if not available() or not profile['config']['enabled']:
        return 'off'
    return 'live' if os.getenv('BA_LIDARR29_LIVE')=='1' and approved(profile) else 'shadow'


def healthy(ops, pid):
    beat=ops.get(BEAT,{})
    return bool(pid and beat.get("pid")==pid and 0<=ops.clock()-beat.get("at",0)<90 and beat.get('ok'))


def counts(root):
    path=root/'lidarr29'/'checks.sqlite'
    if not path.is_file() or path.is_symlink():
        return {}
    try:
        with contextlib.closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=.25)) as db:
            return {k:v for k,v in db.execute("SELECT verdict,count(*) FROM checks GROUP BY verdict")
                    if k in ('ok','defekt','unklar','changed')}
    except sqlite3.Error:
        return {}


TUNE="lidarr29.tuning"
ACTIVE="lidarr29.active"
PARAMS=("country","workers","cooldown_hours")


def tuning(profile, saved):
    if not saved or saved.get('identity')!=identity(profile):
        return dict(revision=0,**{k:profile['config'][k] for k in PARAMS})
    return {k:saved[k] for k in (*PARAMS,'revision')}


def effective(profile, active):
    settings=tuning(profile, active)
    return validate(dict(profile["config"],**{k:settings[k] for k in PARAMS}))


def state(ops):
    with ops.transaction(False) as db:
        profile=ops.get(PROFILE,IDLE,db)
        report=ops.get(REPORT,None,db)
        beat=ops.get(BEAT,{},db)
        proc=ops.get("processes",{},db)
        saved=ops.get(TUNE,None,db)
        active=ops.get(ACTIVE,None,db)
    secrets=keys(profile)
    pid=proc.get('pids',{}).get('lidarr29')
    running=available() and healthy(ops,pid) and beat.get('revision')==profile['revision']
    live=mode(profile)=="live"
    extra=None
    if live:
        desired=tuning(profile,saved)
        extra=dict(desired,pending=desired!=tuning(profile,active))
    return dict(revision=profile['revision'],config=effective(profile,active) if live else profile['config'],tuning=extra,
                credentials={k:k in secrets for k in KEYS},available=available(),
                search72=checks.status(ops,checks.MUSIC) if live else {},
                mode=mode(profile),healthy=running,ports=PORTS,counts=counts(ops.root),
                comparison={k:report[k] for k in ('at','state','checks')} if report and report['revision']==profile['revision'] else None)


def handle(action,payload,ops):
    if action=='state' and payload=={}:
        return state(ops)
    if action not in ('compare','save','tune') or not isinstance(payload,dict) or type(payload.get('revision')) is not int:
        raise ValueError("Ungültige Quellenaktion.")
    with ops.transaction() as db:
        before=ops.get(PROFILE,IDLE,db)
        revision=before['revision']
        if payload['revision']!=revision:
            raise ValueError("Das Profil hat sich geändert. Bitte neu laden.")
        if action=='tune':
            raw=payload.get("tuning")
            if (mode(before)!="live" or set(payload)!={"revision","tuning"} or not isinstance(raw,dict)
                    or set(raw)!={*PARAMS,"revision"} or type(raw.get("revision")) is not int):
                raise ValueError("Ungültige Parameter.")
            previous=tuning(before,ops.get(TUNE,None,db))
            if previous["revision"]!=raw["revision"]:
                raise ValueError("Die Einstellungen haben sich geändert. Bitte neu laden.")
            checked=validate(dict(before["config"],**{k:raw[k] for k in PARAMS}))
            ops.put(TUNE,dict(identity=identity(before),revision=raw["revision"]+1,
                              **{k:checked[k] for k in PARAMS}),db)
        elif os.getenv('BA_LIDARR29_LIVE')=='1':
            raise ValueError("Vor Änderungen oder Vergleich zuerst auf dem Host in den Vergleichsbetrieb wechseln.")
        elif action=='save':
            supplied=payload.get('secrets',{})
            if (set(payload)-{'revision','config','secrets'} or not isinstance(supplied,dict)
                    or set(supplied)-set(KEYS)):
                raise ValueError("Ungültige Angaben zum Quellenprofil.")
            config=validate(payload.get('config'))
            values=dict(before['secrets'])
            for key in KEYS:
                name=key.split('_')[0]+'_url'
                value=supplied.get(key,'')
                if value!='':
                    values[key]=secret(value)
                elif before['config'][name]!=config[name] and key in keys(before):
                    raise ValueError("Bei geänderter Basisadresse den zugehörigen Schlüssel neu eingeben.")
            profile=dict(revision=revision+1,config=config,secrets=values)
            if config['enabled'] and (not available() or not set(KEYS[:2]).issubset(keys(profile))):
                raise ValueError("Zuerst das Hostprofil und beide Schlüssel einrichten.")
            checks.retire(ops, db, checks.MUSIC)
            ops.put(PROFILE,profile,db)
            ops.put(REPORT,None,db)
        else:
            if set(payload)!={'revision'} or mode(before)!='shadow':
                raise ValueError("Zuerst den Vergleichsbetrieb einschalten.")
            old=ops.get(REPORT,None,db)
            if not old or old['state'] not in ('queued','running'):
                ops.put(REPORT,dict(revision=revision,state='queued',at=ops.clock(),checks=[]),db)
        ops.log(db,'lidarr29',str(revision),action,'done')
    return state(ops)


def due(profile,report,now):
    if mode(profile)!='shadow':
        return False
    if not report or report.get('revision')!=profile['revision']:
        return profile['config']['interval']>0
    if report['state'] in ('queued','running'):
        return True
    period=profile['config']['interval']
    return period>0 and now-report['at']>=period


def compare(ops,profile,run):
    rev=profile['revision']
    with ops.transaction() as db:
        if ops.get(PROFILE,IDLE,db)!=profile or not due(profile,ops.get(REPORT,None,db),ops.clock()):
            return
        ops.put(REPORT,dict(revision=rev,at=ops.clock(),state='running',checks=[]),db)
    try:
        validate(profile['config'])
        previous=identity(profile)
        result=run(ops,profile,keys(profile))
        if identity(profile)!=previous:
            raise ValueError
        result['identity']=previous
    except Exception:
        result=dict(state='error',checks=[dict(name='Vergleich',passed=False,
                    detail='Quellen nicht vergleichbar. Verbindungen und Leserechte prüfen.')])
    with ops.transaction() as db:
        if ops.get(PROFILE,IDLE,db)==profile:
            ops.put(REPORT,dict(result,revision=rev,at=ops.clock()),db)



def identity(profile):
    # The host approval is scoped to the exact profile, destinations and effective credentials.
    return digest([profile["revision"],profile["config"],keys(profile),PORTS,
                   os.environ.get("BA_LIDARR29_STUDIO_DIR","")])


def approved(profile):
    return os.environ.get("BA_LIDARR29_APPROVAL") == identity(profile)


def permit(ops):
    """Host only, absent from the GUI API. Requires a recent completed comparison."""
    with ops.transaction(False) as db:
        profile=ops.get(PROFILE,IDLE,db)
        report=ops.get(REPORT,None,db)
    if (mode(profile)!="shadow" or not report or report.get("state")!="match"
            or report["revision"]!=profile["revision"] or report.get("identity")!=identity(profile)
            or not 0<=ops.clock()-report["at"]<=600 or len(report.get("checks",[]))<7
            or not all(c["passed"] is True for c in report["checks"])):
        raise ValueError("Ein aktueller vollständiger Parallelvergleich fehlt.")
    return identity(profile)


def binding(live):
    if not live:
        return "127.0.0.1"
    host=os.environ.get("BA_LIDARR29_BIND","books-audio-quellen")
    addrs={ipaddress.IPv4Address(x[4][0]) for x in socket.getaddrinfo(host,None,socket.AF_INET)}
    if len(addrs)!=1:
        raise ValueError("Mediennetz nicht eindeutig.")
    addr=addrs.pop()
    if not addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_unspecified:
        raise ValueError("Mediennetz prüfen.")
    return str(addr)


def worker(role,revision,parent):
    from lidarr29_engine import gate167, indexer
    ops=Operations()
    profile=ops.get(PROFILE,IDLE)
    current=mode(profile)
    if current=="off" or revision!=profile["revision"] or (current=="shadow" and os.getenv("BA_LIDARR29_LIVE")=="1"):
        raise ValueError("Profil prüfen.")
    config=effective(profile,ops.get(ACTIVE,None)) if current=="live" else validate(profile["config"])
    root=ops.root/"lidarr29"
    if root.is_symlink():
        raise ValueError("Zustandspfad prüfen.")
    root.mkdir(exist_ok=True,mode=0o700)
    def watch_parent():
        while os.getppid()==parent:
            time.sleep(2)
        os._exit(1)
    threading.Thread(target=watch_parent,daemon=True).start()
    shadow=current=="shadow"
    bind=binding(not shadow)
    if role=="indexer":
        api_keys=keys(profile)
        config.update({k:api_keys[k] for k in KEYS[:2]})
        config["studio_dir"]=os.environ.get("BA_LIDARR29_STUDIO_DIR",str(root/"studio"))
        config["music_root"]=ops.root
        if not shadow:
            config["observe72"] = lambda start, code, retry: checks.record(
                ops, checks.MUSIC, revision, start, code, retry)
        indexer.serve(config,bind,PORTS["indexer"],root,shadow)
    else:
        gate167.serve(config,bind,PORTS["sab"],PORTS["tidarr"],root,shadow)


def stop_children(children):
    for proc in children:
        if proc.poll() is None:
            proc.terminate()
    for proc in children:
        try:
            proc.wait(timeout=6)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
    children.clear()


def ports_ready(host):
    try:
        for port in PORTS.values():
            with socket.create_connection((host,port),timeout=.5):
                pass
        return True
    except OSError:
        return False


def supervise():
    import lidarr29_probe
    ops=Operations()
    stop=threading.Event()
    for sig in (signal.SIGTERM,signal.SIGINT):
        signal.signal(sig,lambda *_:stop.set())
    children=[]
    job=None
    last=None
    heartbeat=0
    try:
        while not stop.is_set():
            profile=ops.get(PROFILE,IDLE)
            current=mode(profile)
            if current!="live" and os.getenv("BA_LIDARR29_LIVE")=="1":
                raise ValueError("Die Serverfreigabe passt nicht zum geprüften Profil.")
            rev=profile['revision']
            changed=(rev,current)!=last
            if changed:
                stop_children(children)
                if current=="live":
                    with ops.transaction() as con:
                        ops.put(ACTIVE,ops.get(TUNE,None,con),con)
                if current!="off":
                    for role in ("indexer","audio"):
                        children.append(subprocess.Popen([sys.executable,__file__,role,str(rev),str(os.getpid())]))
                last=(rev,current)
                heartbeat=0
            if any(p.poll() is not None for p in children):
                raise RuntimeError("Quellenprozess beendet.")
            now=time.monotonic()
            if now>=heartbeat:
                ready=current=="off" or ports_ready(binding(current=="live"))
                ops.put(BEAT,dict(pid=os.getpid(),at=ops.clock(),ok=ready,revision=rev))
                heartbeat=now+(20 if ready else 2)
            if (ready and current=="shadow" and (job is None or not job.is_alive())
                    and due(profile,ops.get(REPORT,None),ops.clock())):
                job=threading.Thread(target=compare,args=(ops,profile,lidarr29_probe.check),daemon=True)
                job.start()
            stop.wait(2)
    finally:
        stop_children(children)


if __name__=="__main__":
    os.umask(0o077)
    if len(sys.argv)==4 and sys.argv[1] in ("indexer","audio"):
        worker(sys.argv[1],int(sys.argv[2]),int(sys.argv[3]))
    elif sys.argv[1:]==["--permit"]:
        print(permit(Operations()))
    elif not sys.argv[1:]:
        supervise()
    else:
        sys.exit(2)
