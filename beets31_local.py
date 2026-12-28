"""Host-only Beets companion. No HTTP, browser commands, host mounts or shell API.

Run "terminal" locally on a TTY, or "bridge" to expose a tiny typed Unix socket.
Port of lidarr-cleaner beets_step.py command construction and Beets-Flask's
per-session PTY lifecycle. See PARITY31-BEETS.md for original code and licenses.
"""
import argparse
import json
import os
from pathlib import Path
import re
import socket
import socketserver
import stat
import subprocess
import sys
import tempfile

NAME = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}"
IMAGE = r"sha256:[a-f0-9]{64}"
PART = r"(/[a-zA-Z0-9_][a-zA-Z0-9_.-]*)+"
WORD = r"[A-Za-z0-9][A-Za-z0-9 .&'()/+\-]{0,39}"


def require(ok):
    if not ok:
        raise ValueError("Lokale Beets-Freigabe prüfen")


def overlay(opts):
    # beets_step.overlay_settings: percentage is the inverse of Beets' distance.
    require(opts["duplicate"] in ("skip","keep") and type(opts["match"]) is int
            and 50 <= opts["match"] <= 100)
    match = dict(strong_rec_thresh=round((100-opts["match"])/100,4))
    for key in ("countries","media","ignored"):
        items = opts[key]
        require(type(items) is list and len(items)<=30 and all(re.fullmatch(WORD,x) for x in items))
        if items:
            if key=="ignored":
                match["ignored_media"]=items
            else:
                match.setdefault("preferred",{})[key]=items
    return {"import":{"duplicate_action":opts["duplicate"]},"match":match}


def isolated(image, terminal):
    require(re.fullmatch(IMAGE,image))
    return ["docker","run","--rm","--pull=never","--network=none","--read-only",
            "--cap-drop=ALL","--security-opt=no-new-privileges","--pids-limit=32",
            "--memory=160m","--memory-swap=160m","--cpus=0.5","--user=65534:65534",
            "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=24m,mode=1777","--workdir=/tmp",
            "--env=HOME=/tmp","--log-driver=none","--entrypoint=/bin/sh" if terminal else
            "--entrypoint=python3", "-it" if terminal else "-i",image]


def template(policy, req):
    # Only host-provisioned expressions. The client can select a name, never code.
    name = req["name"]
    require(re.fullmatch(NAME,name) and name in policy["templates"])
    vals=req["tags"]
    require(isinstance(vals,dict) and len(vals)<=32 and all(
        re.fullmatch("[a-z][a-z0-9_]{0,49}",k) and type(v) is str and len(v)<=512 for k,v in vals.items()))
    # JSON values never participate in constructing the source text.
    src=policy["templates"][name]
    require(isinstance(src,str) and 1<=len(src)<=4096)
    program=("import json,sys\nfields=json.load(sys.stdin)\nglobals().update(fields)\n"
             "result=str((\n"+src+"\n))\nassert 1<=len(result)<=500 and result.isprintable()\n"
             "print(json.dumps(result))")
    # Docker timeout also inside the container (the client exiting alone need not stop it).
    program="import signal\nsignal.alarm(5)\n"+program
    result=execute(isolated(policy["image"],False)+["-I","-S","-B","-c",program],10,vals,read=True)
    value=json.loads(result)
    require(type(value) is str and value.isprintable() and 1<=len(value)<=500)
    return dict(rc=0,value=value)


def execute(cmd,timeout,data=None,read=False):
    with tempfile.TemporaryFile() as output:
        subprocess.run(cmd,check=True,timeout=timeout,input=json.dumps(data).encode() if data else b"",
                       stdout=output if read else subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        if read:
            require(output.tell()<=8192)
            output.seek(0)
            return output.read()


def dispatch(policy,req):
    op=req["operation"]
    if op=="template":
        return template(policy,req)
    name=policy["container"]
    target=policy["target"]
    require(re.fullmatch(NAME,name) and re.fullmatch(PART,target))
    base=["docker","exec",name]
    if op=="status":
        execute(base+["beet","version"],10)
        execute(base+["test","-d",target],10)
        return dict(rc=0,inbox=target,inbox_ok=True,busy=False)
    require(op in ("config","import","update"))
    timeout=req["timeout"]
    require(type(timeout) is int and 30<=timeout<=180)
    if op=="update":
        library=policy.get("library","")
        require(re.fullmatch(PART,library) and library.endswith((".blb",".sqlite",".db")))
        # Online, consistent backup. Never overwrite an earlier recovery point.
        backup=('import sqlite3,sys,secrets,os;p=sys.argv[1];t=p+"."+secrets.token_hex(8)+".bak";'
                'os.close(os.open(t,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600));'
                's=sqlite3.connect("file:"+p+"?mode=ro",uri=True);d=sqlite3.connect(t);'
                's.backup(d);assert d.execute("pragma quick_check").fetchone()==("ok",);d.close()')
        execute(base+["python3","-I","-c",backup,library],30)
        execute(base+["beet","update","-M"],timeout)
    else:
        opts=overlay(req["options"])
        cmd=["docker","exec","-i",name,"beet","-c","/dev/stdin"]
        if op=="import":
            require(re.fullmatch("[a-f0-9]{32}",req["folder"]))
            cmd+=["import","-q","-m","-P",target+"/"+req["folder"]]
        else:
            cmd+=["config"]
        execute(cmd,timeout,opts)
    return dict(rc=0)


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(4)
        try:
            request=self.rfile.readline(32769)
            require(len(request)<=32768 and request.endswith(b"\n"))
            response=dispatch(self.server.policy,json.loads(request))
        except Exception:
            response=dict(rc=1)
        self.wfile.write(json.dumps(response).encode()+b"\n")


def call(req,timeout):
    path=Path(os.environ["BA_BEETS31_SOCKET"])
    require(path.is_absolute() and not path.is_symlink() and path.is_socket()
            and not path.stat().st_mode & 0o077 and path.stat().st_uid==os.geteuid())
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(timeout+40)
        s.connect(str(path))
        s.sendall(json.dumps(req).encode()+b"\n")
        with s.makefile("rb") as f:
            data=json.loads(f.readline(8192))
        require(data.get("rc")==0)
        return data


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("action",choices=("terminal","bridge"))
    parser.add_argument("setting",help="Lokale Image-ID oder Pfad zur Richtliniendatei")
    args=parser.parse_args()
    require(os.geteuid()!=0)
    if args.action=="terminal":
        require(sys.stdin.isatty() and sys.stdout.isatty() and sys.stderr.isatty())
        return subprocess.call(isolated(args.setting,True))
    source=Path(args.setting)
    require(source.is_file() and not source.is_symlink() and source.stat().st_uid==os.geteuid()
            and not source.stat().st_mode & 0o077)
    policy=json.loads(source.read_text())
    path=Path(policy["socket"])
    require(path.is_absolute() and path.parent.resolve()==path.parent and path.parent.stat().st_uid==os.geteuid()
            and not path.parent.stat().st_mode & 0o077)
    os.umask(0o177)
    with socketserver.UnixStreamServer(str(path),Handler) as server:
        server.policy=policy
        try:
            server.serve_forever()
        finally:
            if stat.S_ISSOCK(path.lstat().st_mode):
                path.unlink()


if __name__=="__main__":
    sys.exit(main())
