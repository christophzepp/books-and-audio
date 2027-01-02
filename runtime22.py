"""Independent module workers and supervisor for the consolidated image."""
import argparse
import contextlib
import fcntl
import importlib
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import threading
import time

from operations22 import MODULES, Operations, READS, service_processes, sqlite_busy
from maintenance22 import DEFAULTS, media_allowed, host

STOP = threading.Event()


def pressure(root=Path('/sys/fs/cgroup')):
    try:
        limit=(root/"memory.max").read_text().strip()
        current=int((root/"memory.current").read_text())
        peak=int((root/"memory.peak").read_text()) if (root/"memory.peak").exists() else current
        cache=0
        with contextlib.suppress(OSError,ValueError):
            fields=dict(line.split() for line in (root/"memory.stat").read_text().splitlines())
            cache=max(0,min(current,int(fields.get("inactive_file","0"))))
        return dict(current=current,peak=peak,working=current-cache,limit=None if limit=="max" else int(limit),
                    busy=limit!="max" and current-cache>int(limit)*0.82)
    except (OSError,ValueError):
        return {"busy":False}


def night_summary(ops):
    # Same read model as /api/modules. No labels, individual jobs, paths or private decisions.
    import overview70
    data = overview70.status(ops)
    result = {k:data[k] for k in ("host", "current", "at", "counts", "waiting", "host_jobs") if k in data}
    result["context"] = overview70.describe(result)
    return result


def local_context(ops,task):
    area=task.split(".")[0]
    if area=="maintenance":
        return {"title":"Wartungsplan","context":night_summary(ops)["context"]}
    if area in ("music","series"):
        return {"module":area,"context":str([r["action"]+" "+r["state"] for r in ops.journal(area+"22",limit=12)])}
    try:
        ctl=Path(os.environ.get("ADMIN_STATE_DIR","/admin-state"))/"control"/"status.json"
        if ctl.stat().st_size>8*1024*1024:
            return {}
        status=json.loads(ctl.read_text())
        if area=="podcasts":
            pod=status.get("podcasts") or {}
            count=len(pod.get("blocked") or [])
            if "blocked" not in pod:
                count=int(status["summary"].get("podcasts_blocked",0))
            check = (count or pod.get("fatal") or pod.get("paused") or pod.get("pine_attention")
                     or pod.get("pine_blocked") or not pod.get("at"))
            return {"module":area,"status":"deaktiviert" if pod.get("enabled") is False
                    else "Prüfung" if check else "ok","count":count}
        if area in ("books","audiobooks"):
            ebook=area=="books"
            rows=[r for r in status.get("blocked",[]) if (r.get("type")=="ebook" or
                  r.get("file_id") is not None)==ebook]
            check=rows or status.get("paused") or (status.get("admin") or {}).get("reason")
            return {"module":area,"status":"Prüfung" if check else "ok","count":len(rows)}
        return {"module":area,"status":"ok" if status["summary"].get("healthy") else "Prüfung",
                "count":len(status.get("blocked",[]))}
    except (KeyError,ValueError,OSError,AttributeError,TypeError):
        return {"module":area,"status":"unbekannt"}


def context(ops):
    def unseal(text):
        if isinstance(text, str) and text.startswith('ref74:'):
            from profile_links74 import unseal as reference
            return reference(ops, text)
        return ops.decode(text.encode('ascii'))
    ctx={"root":ops.root,"ops":ops,"notify":ops.notify,
         "seal":lambda text:ops.encode(text).decode("ascii"),"unseal":unseal,
         "ai_context":lambda task:local_context(ops,task),"ai_busy":lambda:pressure()["busy"],
         "mcp_tools":{"module_status":("Lokale Prozessübersicht",lambda:ops.get("processes",{})),
                      "night_status":("Wartungsentscheidungen",lambda:night_summary(ops))}}
    def invoke(task,payload):
        from ai22 import invoke as run
        return run(task,payload,ctx)
    def scoped(task,payload,service):
        from ai22 import invoke as run
        return run(task,payload,ctx,service=service)
    def incident(task,payload,case_scope):
        from ai22 import invoke as run
        return run(task,payload,ctx,case_scope=case_scope)
    ctx['ai_incident']=incident
    ctx['ai_scoped']=scoped
    def allow(night=False):
        if pressure()["busy"] or not media_allowed(ctx,night):
            return False
        if ctx.get('production50') and not ctx.get('checked50',{}).get('ok'):
            return False
        return True
    import managed40
    if managed40.selected():
        def queue_allowed(continuing=False):
            from maintenance22 import music_queue_allowed
            if pressure()["busy"] or (ctx.get('production50') and not ctx.get('checked50',{}).get('ok')):
                return False
            return music_queue_allowed(ctx, continuing=continuing)
        ctx['music_queue_allowed'] = queue_allowed
    def replacement(album_id,release_id,event_id):
        from operations22 import digest
        job=digest(["replacement",album_id,release_id,event_id])
        result=host({"op":"replacement","id":job,"album":album_id,"release":release_id,"event":event_id})
        return {"id":job,"state":result.get("state","unknown")}
    ctx.update(ai=invoke, media_allowed=allow,maintenance=lambda:allow(True),host=host,replacement=replacement,
               import_lock=lambda:heavy(ctx,"music22"))
    return ctx


@contextlib.contextmanager
def heavy(ctx, name):
    """Do not overlap the two importers, even across a container replacement."""
    if name not in ("music22","series22"):
        yield True
        return
    with (ctx["root"]/"import.lock").open("a") as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


def _renew_lease(ops, peer, job, finished):
    delay = 30
    while not finished.wait(delay):
        try:
            ops.extend(job)
        except sqlite3.OperationalError as exc:
            if not sqlite_busy(exc):
                raise
            # Only retry this lease update. The worker still owns the command.
            if delay != 1:
                print(peer, "lease SQLITE_BUSY", file=sys.stderr)
            delay = 1
        else:
            delay = 30


def execute(ops,peer,mod,ctx):
    item=ops.claim(peer)
    if not item:
        return False
    job,action,payload=item
    finished=threading.Event()
    thread=threading.Thread(target=_renew_lease,args=(ops,peer,job,finished),daemon=True)
    thread.start()
    try:
        with heavy(ctx,peer if action not in READS else None) as acquired:
            if not acquired:
                # The command was not forwarded. Leave its original id and payload intact.
                with ops.transaction() as con:
                    con.execute("UPDATE jobs SET state='queued',lease=NULL WHERE id=? AND state='running'",(job,))
                STOP.wait(1)
                return False
            import rationale25
            stream = peer == 'music22' and action in rationale25.ACTIONS
            with rationale25.observe(ops, job) if stream else contextlib.nullcontext():
                request_ctx = dict(ctx,job_id=job)
                response=mod.handle(action,payload,request_ctx)
                if action in ('safety50_check','safety50_confirm_mounts') and peer == 'music22':
                    ctx['checked50'] = request_ctx['checked50']
        ops.finish(job,response)
    except ValueError as exc:
        # Only controlled validation errors cross the boundary.
        message=str(exc)
        if type(exc)!=ValueError or not message or len(message)>230 or any(k in message for k in
                ("http:", "https:", "Bearer ", "key=", "token=", "password", "\n","invalid literal", "decode")):
            message="Angaben oder Verbindungsprofil prüfen."
        ops.finish(job,{"error":message},"error")
    except Exception as exc:
        print(peer,job,type(exc).__name__,file=sys.stderr)
        ops.finish(job,{"error":"Auftrag unterbrochen. Ergebnis vor Wiederholung kontrollieren."},"unknown")
    finally:
        finished.set()
        thread.join(timeout=1)
    return True


def progress_reporter(ops, peer):
    """Report real work at most twice a minute. A stalled worker still fails health."""
    next_at = 0

    def progress():
        nonlocal next_at
        now = time.monotonic()
        if now >= next_at:
            ops.put("heartbeat."+peer, {"pid":os.getpid(),"at":time.time()})
            next_at = now + 30

    return progress


def _report(ops, key, message, level):
    try:
        ops.notify(key, message, level)
    except sqlite3.OperationalError as exc:
        if not sqlite_busy(exc):
            raise
        print(key, level, message, "SQLITE_BUSY", file=sys.stderr)
        return False
    return True


def worker(peer):
    if peer=="music22":
        import beets_runtime25
        beets_runtime25.initialize()
    ops=Operations(busy_timeout=25, stop=STOP)
    ctx=context(ops)
    mod=importlib.import_module(peer)
    if peer=="maintenance22":
        import ntfy35, problems68
        threading.Thread(target=problems68.run, args=(dict(ctx),STOP), daemon=True, name="incident-review").start()
        threading.Thread(target=ntfy35.run, args=(ctx,STOP), daemon=True, name="ntfy-monitor").start()
    deadline=gc=backup=0
    progress=progress_reporter(ops,peer)
    if peer=="series22":
        ctx["catalog_progress"]=progress
    if peer=="music22":
        ctx['progress43']=progress
        ctx['production50']=True
        import safety50
        try:
            with mod.database(ctx) as db:
                safety50.ensure(db, ctx, int(time.time()))
        except Exception:
            _report(ops, 'music-selfcheck50', 'Startprüfung konnte nicht abgeschlossen werden.', 'critical')
    proven=False
    while not STOP.is_set():
        try:
            progress()
            busy=execute(ops,peer,mod,ctx)
        except sqlite3.OperationalError as exc:
            if not sqlite_busy(exc):
                raise
            # Only poll again. An unfinished write keeps its lease and must
            # become unknown on expiry, even if storing its result failed.
            print(peer, "queue SQLITE_BUSY", file=sys.stderr)
            STOP.wait(1)
            continue
        if time.monotonic()>=deadline:
            interval=30
            try:
                if peer=="ai22":
                    import mcp22
                    mcp22.tick(ctx)
                    interval=4
                    if time.monotonic()>=gc:
                        gc=time.monotonic()+60
                        import arr_archive24
                        arr_archive24.tick(ctx)
                elif peer=="maintenance22":
                    if time.monotonic()>=backup:
                        import backup25
                        backup=time.monotonic()+60
                        backup25.tick(ops)
                    interval=ops.get("schedule",DEFAULTS)["interval"]
                    if time.monotonic()>=gc:
                        ops.prune()
                        gc=time.monotonic()+3600
                    mod.tick(ctx)
                    # Observation is never part of a maintenance decision or its lock.
                    import music_limit62
                    try:
                        music_limit62.observe(ops,host)
                    except (ValueError,TypeError,OSError,RuntimeError):
                        pass  # The GUI marks the previous observation stale.
                else:
                    with heavy(ctx,peer) as acquired:
                        if not acquired or pressure()["busy"]:
                            deadline=time.monotonic()+10
                            continue
                        mod.tick(ctx)
                if not proven:
                    proven=_report(ops,peer+".exit",peer+" · Modulprüfung erfolgreich","recovered")
                _report(ops,peer+".cycle",peer+" · Prüfung erfolgreich","recovered")
            except Exception as exc:
                print(peer,"tick",type(exc).__name__,file=sys.stderr)
                _report(ops,peer+".cycle",peer+" · Durchlauf fehlgeschlagen","critical")
            deadline=time.monotonic()+interval
        if not busy:
            STOP.wait(.4)


def commands():
    root=Path(os.environ.get("BA22_CONFIG","/installation/current"))
    cmd={"sync":["sync.py","--state",os.getenv("BA22_STATE","/state"),"--config",str(root/"config.json"),"--credentials",str(root/"credentials.enc"),
                    "--key",str(root/"secret.key"),"--apply","--loop"],
            "web":["admin_web.py"], **{n:["runtime22.py","--worker",n] for n in MODULES}}
    for module in service_processes():
        cmd[module] = [module + ".py"]
    if os.getenv("BA_HEADLESS")=="1":
        cmd.pop("web")
    return cmd


def health():
    for name in ("sync","admin_web"):
        if name=="admin_web" and "web" not in commands():
            continue
        cmd=[sys.executable,name+".py","--health"]
        if name=="sync":
            cmd.extend(["--state",os.getenv("BA22_STATE","/state")])
        if subprocess.run(cmd,timeout=7).returncode:
            return 1
    ops=Operations()
    processes=ops.get("processes",{})
    if time.time()-processes.get("at",0)>60 or set(commands())!=set(processes.get("live",[])):
        return 1
    for name in MODULES:
        beat=ops.get("heartbeat."+name,{})
        if beat.get("pid")!=processes.get("pids",{}).get(name) or not 0<=time.time()-beat.get("at",0)<900:
            return 1
    for module, label in service_processes().items():
        if not importlib.import_module(module).healthy(ops, processes.get("pids", {}).get(module)):
            return 1
        ops.notify(module + ".exit", label + " · Prozessprüfung erfolgreich", "recovered")
    for name in ("sync","web"):
        if name not in commands():
            continue
        ops.notify(name+".exit",name+" · Funktionsprüfung erfolgreich","recovered")
    return 0


def supervise():
    if os.getenv("BA_TRACKING")=="1":
        # Reuse the same ledger for the existing delivery and alias views.
        os.environ.setdefault("TRACKING_DELIVERY_DB","/tracking/state/relay.sqlite")
    # Keep polling children and handling shutdown during a busy database.
    ops=Operations(busy_timeout=0.25, stop=STOP)
    live={}
    retry={}
    failures={}
    pending_exits={}
    next_record=0
    try:
        while not STOP.is_set():
            for name,args in commands().items():
                if name in live and live[name].poll() is not None:
                    code=live.pop(name).returncode
                    failures[name]=failures.get(name,0)+1
                    retry[name]=time.monotonic()+min(120,2**min(7,failures[name]))
                    pending_exits[name]=name+" beendet (Status "+str(code)+")"
                    next_record=0
                if name not in live and time.monotonic()>=retry.get(name,0):
                    extra={}
                    if name=="music22":
                        import beets_runtime25
                        extra=beets_runtime25.identity()
                    live[name]=subprocess.Popen([sys.executable,*args],start_new_session=True,**extra)
                    next_record=0
            for name,message in list(pending_exits.items()):
                # A replacement may already have confirmed its health before
                # the database became writable. Avoid reopening a stale alarm.
                level="info" if name in live else "critical"
                if not _report(ops, name+".exit", message, level):
                    break
                del pending_exits[name]
            if time.monotonic()>=next_record:
                try:
                    ops.put("processes",{"at":time.time(),"live":sorted(live),"pids":{k:p.pid for k,p in live.items()},"restarts":failures,"memory":pressure()})
                except sqlite3.OperationalError as exc:
                    if not sqlite_busy(exc):
                        raise
                    print("supervisor processes SQLITE_BUSY", file=sys.stderr)
                else:
                    next_record=time.monotonic()+20
            STOP.wait(1)
    finally:
        for proc in live.values():
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid,signal.SIGTERM)
        end=time.monotonic()+40
        for proc in live.values():
            try:
                proc.wait(timeout=max(0,end-time.monotonic()))
            except subprocess.TimeoutExpired:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(proc.pid,signal.SIGKILL)
                proc.wait()


if __name__=="__main__":
    os.umask(0o077)
    parser=argparse.ArgumentParser()
    parser.add_argument("--worker",choices=MODULES)
    parser.add_argument("--health",action="store_true")
    args=parser.parse_args()
    signal.signal(signal.SIGTERM,lambda *_:STOP.set())
    signal.signal(signal.SIGINT,lambda *_:STOP.set())
    if args.health:
        sys.exit(health())
    worker(args.worker) if args.worker else supervise()
