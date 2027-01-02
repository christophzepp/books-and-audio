"""Local systemd socket service. A client can name one immutable, admin-staged operation."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import stat
import struct
import subprocess as sp
import tempfile
import time

ROOT=Path("/etc/books-audio/approved67")
STATE=Path("/var/lib/books-audio-ops67")
LIBRARIES=(Path("/usr/local/lib/books-audio"),Path("/usr/local/lib/media-nightly"))
TOKEN=re.compile(r'[a-z0-9-]{1,48}')
RESTART={"books-audio-plan40.service","books-audio-host.service","books-audio-ntfy35.service"}


def require(ok):
    if not ok:raise ValueError("Hostbedingung nicht erfüllt")


def trusted(path,directory=False):
    require(path.is_absolute() and path.resolve(strict=True)==path)
    for p in (path,*path.parents):
        st=p.lstat()
        require(st.st_uid==0 and not st.st_mode&0o022)
        if p!=path or directory:require(stat.S_ISDIR(st.st_mode))
        else:require(stat.S_ISREG(st.st_mode) and st.st_nlink==1)


def read(path):
    trusted(path)
    require(path.stat().st_size<=2**21)
    return path.read_bytes()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def write(path,content,mode=0o600):
    trusted(path.parent,True)
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as out:
        os.fchmod(out.fileno(),mode)
        out.write(content)
        out.flush()
        os.fsync(out.fileno())
    os.replace(out.name,path)
    fd=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY)
    try:os.fsync(fd)
    finally:os.close(fd)


def path_of(name):
    p=Path(name)
    require(p.parent in LIBRARIES and re.fullmatch(r'[A-Za-z0-9_-]+\.py',p.name))
    return p


def proposals():
    jobs={}
    for path in sorted(ROOT.glob("*.job.json"))[:40]:
        raw=read(path)
        doc=json.loads(raw)
        key=doc['id']
        require(TOKEN.fullmatch(key) and key+'.job.json'==path.name and
                doc["kind"] in ("update","restore") and isinstance(doc["label"],str))
        if (STATE/key).exists() or doc["until"]<time.time():continue
        jobs[key]=(doc,sha(raw))
    return jobs


def inspect():
    profile=json.loads(read(ROOT/'inventory.json'))
    rows=[]
    for name,pin in profile["files"].items():
        p=path_of(name)
        try:actual=sha(read(p))
        except (OSError,ValueError):actual=""
        rows.append(dict(name=p.name,sha=actual,version=pin["version"],ok=pin["sha"]==actual))
    path=STATE/'last.json'
    last=json.loads(read(path)) if path.exists() else {}
    history=last.pop("history",[])[:32]
    # The exclusive lock outlives every operation. A running receipt with no
    # holder indicates an interrupted process, never an invitation to retry.
    if last.get("state")=="running":
        try:
            with (STATE/"lock").open("rb") as lock:
                fcntl.flock(lock,fcntl.LOCK_SH|fcntl.LOCK_NB)
                last=json.loads(read(path))
                history=last.pop("history",[])[:32]
        except BlockingIOError:
            pass  # The worker is still running.
        except FileNotFoundError:
            last.update(state="uncertain",message="Auftragsstatus ohne Sperre. Abschluss prüfen.")
            if history:history[0]=last
        else:
            if last.get("state")=="running":
                last.update(state="uncertain",message="Hostauftrag unterbrochen. Abschluss prüfen.")
                if history:history[0]=last
    return dict(schema=1,version=profile["version"],components=rows,
        jobs=[dict(id=k,kind=v["kind"],label=v["label"][:120],hash=h) for k,(v,h) in proposals().items()],
        last=last,history=history)


def idle():
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(4)
        s.connect("/run/books-audio-host/agent.sock")
        s.sendall(b'{"op":"status"}\n')
        snap=json.loads(s.makefile('rb').readline(262144))
    require(0<=time.time()-snap["timestamp"]<=60 and snap["busy"]==[] and snap.get("last_ok") is True
            and all(snap[k] is False for k in ("backup","snapraid","storage","heavy_busy","inflight")))
    for name in ('media-nightly','stacks-backup','snapraid-guard','storage-maintenance-retry'):
        state=sp.check_output(['/usr/bin/systemctl','show',name+'.service','--value','-p','ActiveState'],timeout=5)
        require(state.strip()==b'inactive')
    require(sp.run(['/usr/bin/pgrep','-x','snapraid'],capture_output=True,timeout=4).returncode==1)


def save_state(doc,state,message):
    path=STATE/"last.json"
    previous=json.loads(read(path)) if path.exists() else {}
    history=previous.pop("history",None) or ([previous] if previous else [])
    ident=doc.get("_proof") or sha(json.dumps(doc,sort_keys=True).encode())
    item=dict(id=doc["id"],kind=doc["kind"],hash=ident,at=int(time.time()),state=state,
              message=doc["label"][:90]+" · "+message)
    # One atomic file preserves the legacy top-level fields on upgrade.
    history=[item]+[r for r in history if (r.get("id"),r.get("hash"))!=(item["id"],ident)][:31]
    write(path,json.dumps(dict(item,history=history),ensure_ascii=False).encode())

def recover(doc,folder):
    # A specific pre-approved Kopia file object, never a tree or a user-supplied path.
    require(re.fullmatch(r'[a-zA-Z0-9._-]{1,90}',doc['container']) and
            re.fullmatch(r'[a-zA-Z0-9]{16,160}',doc["object"]))
    size=doc["bytes"]
    require(type(size) is int and 0<size<=2**31)
    path=folder/"recovery.part"
    with path.open("xb") as f:
        sp.run(["/usr/bin/docker","exec",doc["container"],"kopia","--no-progress",
                "--disable-file-logging","show",doc["object"]],check=True,
               stdout=f,stderr=sp.DEVNULL,timeout=420)
        f.flush()
        os.fsync(f.fileno())
    require(path.stat().st_size==size)
    with path.open("rb") as f:require(hashlib.file_digest(f,"sha256").hexdigest()==doc["sha"])
    os.replace(path,folder/"recovered")
    save_state(doc,"resolved","Wiederherstellung im geschützten Ordner "+doc["id"]+" bestätigt")


def restart(units):
    for unit in units:
        sp.run(['/usr/bin/systemctl','restart',unit],check=True,timeout=45)
    time.sleep(2)
    for unit in units:
        sp.run(['/usr/bin/systemctl','is-active','--quiet',unit],check=True,timeout=6)


def apply(doc,folder):
    inventory=ROOT/"inventory.json"
    previous=read(inventory)
    profile=json.loads(previous)
    units=doc["units"]
    require(type(units)==list and 0<len(units)<=3 and set(units)<=RESTART)
    require(1<=len(doc["files"])<=20)
    changes=[]
    for name,pin in doc["files"].items():
        path=path_of(name)
        mode=stat.S_IMODE(path.stat().st_mode)
        original=read(path)
        require(sha(original)==profile["files"][name]["sha"]==pin["before"])
        require(re.fullmatch("[a-f0-9]{64}",pin["after"]))
        after=read(ROOT/pin["after"])
        require(sha(after)==pin["after"])
        compile(after,str(path),"exec")
        backup=folder/(str(len(changes))+".old")
        write(backup,original)
        require(read(backup)==original)
        changes.append((path,mode,original,after))
        profile["files"][name]=dict(version=doc["version"],sha=pin["after"])
    write(folder/"inventory.json",previous)
    idle()
    written=[]
    try:
        for path,mode,original,after in changes:
            require(read(path)==original)
            written.append((path,mode,original))
            write(path,after,mode)
            require(read(path)==after)
        restart(units)
        idle()
        profile["version"]=doc["version"]
        write(inventory,json.dumps(profile).encode())
        require(all(r["ok"] for r in inspect()["components"]))
        save_state(doc,"resolved","Version und Dienstzustand bestätigt")
    except BaseException:
        for path,mode,original in reversed(written):write(path,original,mode)
        write(inventory,previous)
        restart(units)
        require(all(read(p)==raw for p,_,raw in written))
        save_state(doc,"failed","Aktualisierung zurückgenommen, alte Dateien geprüft")


def send(conn,value):
    conn.sendall(json.dumps(value).encode()+b"\n")


def serve(conn):
    conn.settimeout(4)
    _,uid,_=struct.unpack("3i",conn.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
    require(uid in (0,int(os.environ.get("BA67_UID","1000"))))
    trusted(ROOT,True)
    trusted(STATE,True)
    with conn.makefile("rb") as r:payload=json.loads(r.readline(1025))
    if payload=={"op":"status"}:
        send(conn,inspect())
        return
    require(set(payload)=={"op","id","hash"} and payload["op"]=="apply")
    with (STATE/"lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        doc,h=proposals()[payload["id"]]
        require(h==payload["hash"])
        idle()
        folder=STATE/doc["id"]
        folder.mkdir(mode=0o700)
        doc=dict(doc,_proof=h)
        save_state(doc,"running","Einmalauftrag reserviert")
        try:
            send(conn,dict(schema=1,accepted=True,id=doc["id"],hash=h))
            if doc["kind"]=="restore":recover(doc,folder)
            else:apply(doc,folder)
        except Exception:
            save_state(doc,"uncertain","Ausführung unterbrochen. Hostzustand manuell prüfen.")
            raise


if __name__=="__main__":
    os.umask(0o077)
    require(os.geteuid()==0)
    with socket.socket(fileno=0) as conn:serve(conn)

