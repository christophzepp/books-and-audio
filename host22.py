"""Host-only executor. Local root owns configuration, authority and outcome ledger.
The Unix socket accepts template fingerprints, never program names or arguments.
Uses the standard library only. Run outside the application container.
"""
import argparse
import contextlib
import datetime as dt
import fcntl
import json
import hashlib
import math
import os
from pathlib import Path
import re
import shutil
import signal
import socketserver
import sqlite3
import stat
import subprocess
import threading
import time
from zoneinfo import ZoneInfo

import host38


def digest(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,ensure_ascii=False,allow_nan=False,
                                     separators=(",",":")).encode()).hexdigest()


def read_config(path):
    if path.is_symlink() or path.stat().st_uid or path.stat().st_mode & 0o022:
        raise ValueError("Hostkonfiguration muss root gehören und schreibgeschützt sein")
    return json.loads(path.read_text())


def call(args,timeout=4):
    return subprocess.run(args,capture_output=True,timeout=timeout,check=True,text=True,
                          stdin=subprocess.DEVNULL).stdout.strip()


def active(unit):
    result=call(["systemctl","show",unit,"-p","ActiveState","-p","LoadState","--value"]).splitlines()
    if "loaded" not in result:
        raise ValueError("Dienst fehlt")
    if "failed" in result:
        raise ValueError("Fehlgeschlagener Dienst")
    return "inactive" not in result


def container(target):
    project,service=target.split("/")
    ids=call(["docker","ps","-aq","--no-trunc","--filter","label=com.docker.compose.project="+project,
              "--filter","label=com.docker.compose.service="+service]).splitlines()
    if len(ids)!=1 or not re.fullmatch("[a-f0-9]{64}",ids[0]):
        raise ValueError("Container uneindeutig")
    return ids[0],call(["docker","inspect","--format","{{.State.Status}}",ids[0]])


@contextlib.contextmanager
def guards(paths,*,trusted=False):
    if len(set(paths))<2:
        raise ValueError("Schutzsperren fehlen")
    with contextlib.ExitStack() as stack:
        identities=set()
        for path in sorted(set(paths)):
            fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
            stack.callback(os.close,fd)
            info=os.fstat(fd)
            identity=(info.st_dev,info.st_ino)
            if not stat.S_ISREG(info.st_mode) or identity in identities:
                raise ValueError("Sperrdatei ungültig")
            identities.add(identity)
            fcntl.flock(fd,fcntl.LOCK_SH|fcntl.LOCK_NB)
            if trusted:
                # The native profile may only rely on root-owned server gates.
                # Correlate the name with the descriptor after taking the lock.
                current=Path(path).lstat()
                if (Path(path).resolve(strict=True)!=Path(path)
                        or identity!=(current.st_dev,current.st_ino)
                        or current.st_uid!=0 or current.st_nlink!=1 or current.st_mode&0o022):
                    raise ValueError("Sperrdatei nicht geschützt")
        yield


def status(cfg):
    """The local probe supplies policy-specific playback, disk, backup and comparison evidence."""
    state={}
    try:
        with guards(cfg["locks"]):
            probe=json.loads(call(cfg["probe"],timeout=2))
            if not 0<=time.time()-float(probe["timestamp"])<=45:
                return {}
            state={key:probe[key] for key in ("busy","heavy_busy","playback_busy","backup_ok","last_ok","observed","completed",
                                              "all_drives_running","inflight","legacy_active","deferred",
                                              "phase_states","phase_ends40","media_finished","backup_finished",
                                              "downloads40") if key in probe}
            if not isinstance(state.get("busy"),list):
                return {}
            for name in ("storage","backup","snapraid"):
                state[name]=active(cfg["guards"][name])
            state.update(timestamp=probe["timestamp"],timer_active=active("media-nightly.timer"),
                         free_gib=shutil.disk_usage(cfg.get("stack_root","/opt/stacks")).free//2**30)
            state["containers"]=[line for line in call(["docker","ps","-a","--format",
                '{{.Label "com.docker.compose.project"}}/{{.Label "com.docker.compose.service"}}']).splitlines()
                if re.fullmatch(r"[\w.-]+/[\w.-]+",line)][:300]
            return state
    except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError):
        return {}


def approved_templates(cfg):
    """Two tasks may use the same template, but each task ID has exactly one authority."""
    templates={}
    for task in cfg.get("approved",[]):
        name=task.get("id")
        if not isinstance(name,str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}",name):
            raise ValueError("Ungültige Kennung in Hostfreigaben")
        if name in templates:
            raise ValueError("Doppelte Hostfreigabe für "+name)
        templates[name]=task
    return templates


def _finite_number(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


def _media_ready(req, task, snap, now):
    if not (_finite_number(req.get("deadline")) and now < req["deadline"]
            and _finite_number(req.get("before")) and now <= req["before"]
            and type(task.get("after_backup", False)) is bool):
        return False
    template = task["template"]
    params = template.get("params", {})
    if params.get("playback") and (snap.get("playback_busy", False) is not False
                                   or {"jellyfin", "audiobookshelf"}.intersection(snap["busy"])):
        return False
    handoff = (task["id"] == "neutarr_handoff" and template["target"] == "neutarr"
               and template["action"] == "check" and params.get("phase") == "handoff")
    if ("neutarr" in template["target"].lower() and not handoff) or "min_free_gib" in params:
        minimum = params.get("min_free_gib", 0)
        free = snap.get("free_gib")
        if type(minimum) is not int or not _finite_number(free) or free < max(minimum, 200):
            return False
    needed = params.get("requires_backup_at_media_end", False)
    if needed is False:
        return True
    backup, media = snap.get("backup_finished"), snap.get("media_finished")
    return (needed is True and snap.get("backup_ok") == req["night"] and _finite_number(backup)
            and _finite_number(media) and 0 < backup <= media <= now)


def _run_media(payload):
    """The adapter takes its own locks and returns one receipt for this exact job."""
    remaining = payload["deadline"] - time.time()
    if remaining <= 0:
        return "failed"  # No process started.
    # The adapter enforces the deadline itself. Allow it to verify idleness and persist the receipt.
    # RefreshLibrary may need the full confirmed cancellation interval after
    # its original deadline. Do not lose the native receipt at second 90.
    grace = 330 if payload.get("task") == "jellyfin_library" else 90
    proc = subprocess.run(
        ["/usr/bin/python3", "-ISB", "/usr/local/lib/books-audio/media_adapter36.py"],
        input=json.dumps(payload, allow_nan=False).encode(), timeout=remaining + grace, shell=False,
        stderr=subprocess.DEVNULL, stdout=subprocess.PIPE, check=False)
    if proc.returncode != 0 or len(proc.stdout) > 8192:
        return "unknown"
    # Check the number of fields before constructing a dict so duplicates cannot hide a result.
    proof = json.loads(proc.stdout, object_pairs_hook=lambda pairs: dict(pairs) if len(pairs) == 2 else None)
    if (type(proof) is dict and set(proof) == {"id", "state"} and proof["id"] == payload["id"]
            and proof["state"] in ("done", "deferred", "unknown", "failed")):
        return proof["state"]
    return "unknown"


class Bridge:
    def __init__(self,cfg,db,probe=status,*,check_only=False):
        if check_only and cfg:
            raise ValueError("Reiner Prüfbetrieb lädt keine Hostkonfiguration")
        self.check_only=check_only
        self.authority=None
        if check_only or cfg.get("execution38") is True:
            self.authority=dict(mode="check" if check_only else "host",session=os.urandom(16).hex(),
                                fingerprint=host38.FINGERPRINT)
        self.cfg,self.db,self.probe=cfg,db,probe
        self.lock=threading.Lock()
        self.observer=None
        if cfg.get("ntfy35",{}).get("enabled"):
            from ntfy_host35 import Observer
            self.observer=Observer(cfg,self.paused_targets)
        self.templates=approved_templates(cfg)
        self.approved={name:digest(t["template"]) for name,t in self.templates.items()}
        with self.connect() as c:
            c.executescript("""
              CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,phase TEXT,state TEXT);
              CREATE TABLE IF NOT EXISTS stopped(target TEXT PRIMARY KEY,identity TEXT,action TEXT);
              UPDATE jobs SET state='unknown' WHERE state='running';
            """)
            if self.observer:
                c.execute("CREATE TABLE IF NOT EXISTS pause_times(identity TEXT PRIMARY KEY,stamp INTEGER NOT NULL)")
            if self.authority:
                c.execute("CREATE TABLE IF NOT EXISTS probes38(id TEXT PRIMARY KEY,session TEXT,stamp INTEGER,active INTEGER)")

    @contextlib.contextmanager
    def connect(self):
        with contextlib.closing(sqlite3.connect(self.db,timeout=5)) as c:
            with c:
                yield c

    def snapshot(self):
        if self.check_only:
            return {"execution38":dict(self.authority)}
        try:
            state=self.probe(self.cfg)
        except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError):
            state={}
        if not isinstance(state,dict):
            state={}
        with self.connect() as c:
            if c.execute("SELECT id FROM jobs WHERE state IN ('running','unknown')").fetchone():
                state["inflight"]=True
                state["heavy_busy"]=True
        if self.authority:
            state["execution38"]=dict(self.authority)
            state["compare_only40"]=self.check_only or self.cfg.get("compare_only40") is True
        return dict(state,approved=list(dict.fromkeys(self.approved.values())),
                    approved_tasks=dict(self.approved),owner=self.cfg.get("owner",""),
                    night36=self.cfg.get("night36") is True,
                    media36_tasks=[name for name,t in self.templates.items() if t.get("adapter")=="media36"])

    def paused_targets(self):
        # Match the exact container ID. A recreated service is never muted by an old stop.
        if not self.observer:
            return {}
        with self.connect() as c:
            return {identity: (target,stamp) for identity,target,stamp in c.execute(
                "SELECT identity,target,stamp FROM stopped JOIN pause_times USING(identity)")}

    def dispatch(self,req):
        op=req.get("op")
        if op=="status":
            return self.snapshot() if set(req)=={"op"} else {}
        if self.authority and req.get("task")==host38.TASK and op in ("execute","result"):
            if type(req.get("id")) is not str or not re.fullmatch("[0-9a-f]{64}",req["id"]):
                return {}
            with self.lock,self.connect() as c:
                return host38.dispatch(c,self.authority,req)
        if self.check_only or self.cfg.get("compare_only40") is True:
            return {}
        if op=="execute" and self.authority and req.get("authority38")!=self.authority["session"]:
            return {}
        if op=="night36":
            if self.cfg.get("night36") is not True or set(req)!={"op"}:
                return {}
            import night_host36
            return night_host36.snapshot()
        if op=="ntfy35":
            return self.observer.request(req) if self.observer else {"state":"disabled"}
        job=req.get("id","")
        if not re.fullmatch("[0-9a-f]{64}",job):
            return {}
        with self.lock:
            with self.connect() as c:
                row=c.execute("SELECT state FROM jobs WHERE id=?",(job,)).fetchone()
                if row or op=="result":
                    return {"state":row[0] if row else "unknown"}
                if op=="replacement":
                    album,release,event=req.get("album"),req.get("release"),req.get("event")
                    helper=self.cfg.get("replacement")
                    if (not helper or not os.path.isabs(helper[0]) or type(album)!=int or album<=0
                            or not all(isinstance(v,str) and re.fullmatch(r"[a-zA-Z0-9._:-]{1,140}",v) for v in (release,event))
                            or job!=digest(["replacement",album,release,event])):
                        return {"state":"blocked"}
                    if c.execute("SELECT 1 FROM jobs WHERE state IN ('running','unknown')").fetchone():
                        return {"state":"blocked"}
                    phase="replacement/"+str(album)+"/"+release
                    if c.execute("SELECT COUNT(*) FROM jobs WHERE phase=?",(phase,)).fetchone()[0]>=self.cfg.get("max_replacements",1):
                        return {"state":"blocked"}
                    c.execute("INSERT INTO jobs VALUES (?,?,'running')",(job,phase))
                    c.commit()
                    threading.Thread(target=self.replace,args=(req,helper),daemon=True).start()
                    return {"state":"running"}
                if op!="execute":
                    return {}
                name=req.get("task")
                t=self.templates.get(name) if isinstance(name,str) else None
                plan=self.cfg.get("owner","")
                if not t or not plan or req.get("plan")!=plan or req.get("fingerprint")!=self.approved[name]:
                    return {}
                if (type(req.get("minutes"))!=int or not 1<=req["minutes"]<=t["max_minutes"]
                        or type(req.get("attempt"))!=int or not 1<=req["attempt"]<=6):
                    return {}
                if t.get("adapter")=="media36" and not all(_finite_number(req.get(k)) for k in ("before","deadline")):
                    return {}
                day=req["night"]
                now=dt.datetime.now(ZoneInfo(self.cfg.get("zone","Europe/Berlin")))
                if day!=str(now.date()-dt.timedelta(days=int(now.hour<12))) or job!=digest([day,t["id"],req["attempt"]]):
                    return {}
                phase=day+"/"+t["id"]
                if c.execute("SELECT 1 FROM jobs WHERE (phase=? AND state='done') OR state IN ('running','unknown')",
                             (phase,)).fetchone():
                    return {}
                if req["attempt"]!=1+c.execute("SELECT count(*) FROM jobs WHERE phase=? AND state='failed'",(phase,)).fetchone()[0]:
                    return {}
                c.execute("INSERT INTO jobs VALUES (?,?,'running')",(job,phase))
            threading.Thread(target=self.execute,args=(req,t),daemon=True).start()
            return {"state":"running"}

    def replace(self,req,argv):
        state="unknown"
        try:
            with guards(self.cfg["locks"]):
                snap=self.probe(self.cfg)
                now=dt.datetime.now(ZoneInfo(self.cfg.get("zone","Europe/Berlin")))
                if (any(snap.get(x) is not False for x in ("backup","storage","snapraid","inflight","heavy_busy"))
                        or not 0<=time.time()-snap.get("timestamp",0)<=45
                        or not isinstance(snap.get("busy"),list)
                        or {"disks","media","neutarr","downloads"}.intersection(snap["busy"])
                        or (now.hour<22 and snap.get("all_drives_running") is not True)
                        or snap.get("free_gib",0)<200):
                    state="failed"
                else:
                    # No path or command is supplied by the client. Pass typed identifiers on stdin.
                    args={k:req[k] for k in ("id","album","release","event")}
                    p=subprocess.run(argv,input=json.dumps(args).encode(),timeout=60,stderr=subprocess.DEVNULL,
                                     stdout=subprocess.PIPE,check=True)
                    proof=json.loads(p.stdout[:8192])
                    if proof.get("id")==req["id"] and proof.get("verified") is True:
                        state="done"
        except Exception:
            pass
        with self.connect() as c:
            c.execute("UPDATE jobs SET state=? WHERE id=?",(state,req["id"]))

    def execute(self,req,t):
        outcome="unknown"
        media_job=None
        try:
            with guards(self.cfg["locks"]):
                snap=self.probe(self.cfg)
                now=time.time()
                template=t["template"]
                target=template["target"]
                conflict=set(template["resources"])|{target}
                media=t.get("adapter")=="media36"
                if (snap.get("timer_active") is not False or any(snap.get(x) is not False for x in
                        ("backup","storage","snapraid","inflight")) or conflict.intersection(snap.get("busy",[]))
                        or not isinstance(snap.get("busy"),list) or not 0<=now-snap.get("timestamp",0)<=60
                        or (media and not _media_ready(req,t,snap,now))
                        or req["before"]<now or ("disks" in conflict and snap.get("heavy_busy") is not False)
                        or (not media and "neutarr" in target.lower() and snap.get("free_gib",0)<200)
                        or (t.get("after_backup") and snap.get("backup_ok")!=req["night"])):
                    outcome="failed"  # No process was started.
                elif t["id"] in snap.get("completed",{}).get(req["night"],[]):
                    outcome="done"
                elif media:
                    media_job=dict(id=req["id"],night=req["night"],task=t["id"],template=template,
                                   minutes=req["minutes"],deadline=min(req["deadline"],now+req["minutes"]*60),
                                   after_backup=t.get("after_backup",False),
                                   backup_ok=req["night"] if snap.get("backup_ok")==req["night"] else "")
                elif template["kind"]=="container":
                    outcome=self.docker(template,req["minutes"]*60)
                else:
                    # No string interpolation, shell or client-controlled argv.
                    if not Path(t["argv"][0]).is_absolute() or not Path(t["verify"][0]).is_absolute():
                        raise ValueError("Absolute Hostprogramme erforderlich")
                    run=subprocess.run(t["argv"],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL,timeout=req["minutes"]*60)
                    if run.returncode==0:
                        call(t["verify"],timeout=10)
                        outcome="done"
                    elif run.returncode in t.get("no_effect_codes",[]):
                        outcome="failed"
            if media_job is not None:
                outcome=_run_media(media_job)
        except Exception:
            pass  # Lost process evidence is never a retryable failure.
        with self.connect() as c:
            c.execute("UPDATE jobs SET state=? WHERE id=?",(outcome,req["id"]))

    def docker(self,t,timeout):
        target,action=t["target"],t["action"]
        identity,initial=container(target)
        if action=="check":
            return "done" if initial=="running" else "failed"
        transitions={"pause":("running","paused"),"stop":("running","exited"),
                     "resume":("paused","running"),"start":("exited","running")}
        if action not in transitions or initial!=transitions[action][0]:
            return "failed"
        restore=action in ("resume","start")
        with self.connect() as c:
            row=c.execute("SELECT identity,action FROM stopped WHERE target=?",(target,)).fetchone()
            if restore:
                if row!=(identity,"pause" if action=="resume" else "stop"):
                    return "failed"
            elif row:
                return "failed"
            else:
                c.execute("INSERT INTO stopped VALUES(?,?,?)",(target,identity,action))
                if self.observer:
                    c.execute("INSERT OR REPLACE INTO pause_times VALUES(?,?)",(identity,int(time.time())))
        call(["docker","unpause" if action=="resume" else action,identity],timeout=timeout)
        if container(target)!=(identity,transitions[action][1]):
            return "unknown"
        if restore:
            with self.connect() as c:
                c.execute("DELETE FROM stopped WHERE target=?",(target,))
                if self.observer:
                    c.execute("DELETE FROM pause_times WHERE identity=?",(identity,))
        return "done"


class Request(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(4)
        try:
            def unique(pairs):
                if len(dict(pairs))!=len(pairs):
                    raise ValueError("Doppelte Felder")
                return dict(pairs)
            data=self.rfile.readline(16384)
            if not data.endswith(b"\n"):
                return
            obj=json.loads(data,object_pairs_hook=unique)
            result=self.server.bridge.dispatch(obj)
            if not result and obj.get("op")=="execute":
                result={"state":"rejected"}
        except Exception:
            result={}
        self.wfile.write(json.dumps(result,allow_nan=False).encode()+b"\n")


def resolve(db, job, outcome, evidence):
    """Offline host-only recovery. Inconclusive evidence never authorizes a retry."""
    if not re.fullmatch(r"[a-f0-9]{64}",job or "") or outcome not in ("done","failed"):
        raise ValueError("Gültige Auftragskennung und Ergebnis erforderlich")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{4,80}",evidence or ""):
        raise ValueError("Lokale Belegkennung erforderlich")
    if not db.is_file() or db.is_symlink():
        raise ValueError("Hostjournal fehlt")
    with contextlib.closing(sqlite3.connect(db)) as c, c:
        c.execute("BEGIN IMMEDIATE")
        row=c.execute("SELECT phase,state FROM jobs WHERE id=?",(job,)).fetchone()
        if not row or row[1]!="unknown":
            raise ValueError("Nur ungeklärte Hostaufträge mit Beleg auflösen")
        c.execute("""CREATE TABLE IF NOT EXISTS reconciled
                  (id TEXT PRIMARY KEY,phase TEXT,state TEXT,receipt TEXT,stamp INTEGER)""")
        c.execute("INSERT INTO reconciled VALUES (?,?,?,?,?)",(job,row[0],outcome,evidence,int(time.time())))
        c.execute("UPDATE jobs SET state=? WHERE id=? AND state='unknown'",(outcome,job))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--config",type=Path,default=Path("/etc/books-audio/host22.json"))
    parser.add_argument("--state",type=Path,default=Path("/var/lib/books-audio-host"))
    parser.add_argument("--socket",type=Path,default=Path("/run/books-audio-host/agent.sock"))
    parser.add_argument("--check",action="store_true")
    parser.add_argument("--resolve",nargs=3,metavar=("JOB","OUTCOME","RECEIPT"))
    args=parser.parse_args()
    cfg=read_config(args.config)
    if args.check:
        print(json.dumps({"approved":{name:digest(x["template"]) for name,x in approved_templates(cfg).items()},
                          "probe_ok":bool(status(cfg))}))
        return
    os.umask(0o077)
    args.state.mkdir(mode=0o700,parents=True,exist_ok=True)
    args.socket.parent.mkdir(mode=0o755,parents=True,exist_ok=True)
    os.chmod(args.socket.parent,0o755)
    with (args.state/"lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if args.resolve:
            resolve(args.state/"jobs.sqlite",*args.resolve)
            return
        if args.socket.is_socket():
            args.socket.unlink()
        with socketserver.UnixStreamServer(str(args.socket),Request) as server:
            server.bridge=Bridge(cfg,args.state/"jobs.sqlite")
            os.chown(args.socket,0,cfg.get("gid",1000))
            os.chmod(args.socket,0o660)
            server.serve_forever()


if __name__=="__main__":
    main()
