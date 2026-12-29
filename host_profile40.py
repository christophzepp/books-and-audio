"""Opt-in native media profile. No owner, general shell jobs or extra timers by default.

Run as a protected systemd service. The observer never accepts an execution
request. The executor additionally requires a host-approved plan fingerprint,
a separate service option and the original media/backup protections.
"""
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import socketserver
import stat
import struct
import sys
import threading
import time
from zoneinfo import ZoneInfo

LIB=Path("/usr/local/lib/books-audio")
NATIVE=Path("/usr/local/lib/media-nightly")
ETC=Path("/etc/books-audio")
STATE=Path("/var/lib/books-audio-host")
RUNTIME=Path("/run/books-audio-host")
SOCKET=RUNTIME/"agent.sock"
CONFIG=ETC/"host22.json"
TIMER="media-nightly.timer"
PLAYBACK=("jellyfin","audiobookshelf")
ZONE=ZoneInfo("Europe/Berlin")
MODULES=("host22","host38","host_probe22","host_activity40","host_profile40",
         "media_adapter36","media_plan36","host_watch36")


def require(ok):
    if not ok:
        raise ValueError("Hostprofil oder Nachweis ungültig")


def directory(path):
    info=path.lstat()
    require(path.resolve(strict=True)==path and stat.S_ISDIR(info.st_mode) and info.st_uid==0
            and not info.st_mode&0o022)


def trusted(path, private=False):
    fd=os.open(path, os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as stream:
        info=os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_uid==0 and info.st_nlink==1
                and not info.st_mode & (0o077 if private else 0o022) and 0<info.st_size<=2**20)
        data=stream.read(info.st_size+1)
        require(len(data)==info.st_size and os.fstat(fd).st_ctime_ns==info.st_ctime_ns)
    return data


def pinned(path,digest):
    require(hashlib.sha256(trusted(path,path==CONFIG)).hexdigest()==digest)


def check_files():
    for path in (LIB,ETC,STATE,RUNTIME,NATIVE):
        directory(path)
    manifest=json.loads(trusted(ETC/"manifest.json",True))
    require(set(manifest)=={str(LIB/(name+".py")) for name in MODULES}|{str(CONFIG)})
    for name,value in manifest.items():
        pinned(Path(name),value)


if __name__=="__main__":
    require(os.getuid()==os.geteuid()==0 and sys.flags.isolated and sys.flags.no_site
            and sys.dont_write_bytecode and sys.argv[1:] in ([],["--execute"])
            and Path(__file__).absolute()==LIB/"host_profile40.py")
    check_files()
    sys.path.append(str(LIB))

import host22
import host38
import host_activity40
import host_probe22
import media_adapter36
import media_plan36


def profile(config,execute):
    require(type(execute) is bool and config["compare_only40"] is (not execute))
    require(config.get("zone")=="Europe/Berlin" and config["execution38"] is True
            and config["watch36"] is True and config["night36"] is True
            and config.get("ntfy35") is None and config.get("replacement") is None
            and type(config["gid"]) is int and config["gid"]>0)
    require((execute and re.fullmatch("[0-9a-f]{64}",config["owner"]))
            or (not execute and config["owner"]==""))
    require(config["guards"]==dict(backup="stacks-backup.service",snapraid="snapraid-guard.service",
                                 storage="storage-maintenance-retry.service"))
    require(config["night_report"]=="/var/lib/media-nightly/active.json"
            and config["backup_receipt"]=="/var/lib/stacks-backup/last-success.json"
            and config["resources"]=="live40" and config["stack_root"]=="/opt/stacks")
    require(set(config["locks"])=={"/run/stacks-backup.lock","/run/lock/storage-maintenance.lock",
                                  "/run/lock/snapraid-guard.lock","/run/docker-layout-migration.lock"})
    hashes=config["native_hashes40"]
    require({"runner.py","night_host.py","jellyfin_adapter.py","jellyfin_playback.py",
             "audiobookshelf_playback.py"}<=set(hashes))
    require(all(re.fullmatch(r"[a-zA-Z0-9_]+\.py",k) and re.fullmatch("[a-f0-9]{64}",v)
                for k,v in hashes.items()))
    tasks=host22.approved_templates(config)
    expected=media_plan36.preset()["tasks"]
    require(len(tasks)==len(expected)==28)
    for spec in expected:
        grant=tasks[spec["id"]]
        require(set(grant)=={"id","adapter","template","max_minutes","after_backup"}
                and grant["adapter"]=="media36" and grant["after_backup"] is spec["after_backup"]
                and type(grant["max_minutes"]) is int and 0<grant["max_minutes"]<=spec["duration"])
        media_adapter36.check_template(spec,grant["template"],dt.date(2026,1,1))
    require(set(config["download_ports40"])==set(host_activity40.SOURCES))
    return config


def native(config):
    directory(NATIVE)
    for name,digest in config["native_hashes40"].items():
        pinned(NATIVE/name,digest)


class Monitoring:
    """No media walk. A missing resource never yields a permission."""
    def __init__(self,players,downloads,mounts=None):
        self.players=players
        self.downloads=downloads
        self.mounts=mounts or {}
        self.sample=None

    def update(self,now):
        local=dt.datetime.fromtimestamp(now,ZONE)
        minute=local.hour*60+local.minute
        # The evening search only depends on the queue, not playback.
        monitor=minute>=21*60+59 or minute<3*60+30
        busy=set()
        jobs=host_activity40.download_state(self.downloads)
        if not host_activity40.idle(jobs):
            busy.add("downloads")
        for name in PLAYBACK:
            try:
                sessions=self.players[name].read_sessions() if monitor else None
                if type(sessions) is list and not sessions:
                    continue
            except Exception:
                pass
            busy.update((name,"media","gpu","disks"))
        drives={}
        if self.mounts:
            try:
                before=host_activity40.sectors(self.mounts)
                time.sleep(1)
                drives=host_activity40.activity(self.mounts,before,host_activity40.sectors(self.mounts))
            except Exception:
                pass  # Unknown activity always blocks the daytime exemption.
        self.sample=dict(timestamp=now,busy=sorted(busy),heavy_busy="disks" in busy,
                         drives=drives,downloads40=jobs)

    def loop(self):
        while True:
            start=time.monotonic()
            self.update(time.time())
            # The next 30-second app comparison may use a sample up to
            # 45 seconds old. Poll more slowly outside the scheduling window.
            local=dt.datetime.now(ZONE)
            interval=10 if local.hour>=19 or local.hour<4 else 30
            time.sleep(max(1,interval-(time.monotonic()-start)))

    def read(self,name):
        if name=="live40":
            require(self.sample)
            return self.sample
        return host_probe22.document(name)

    def snapshot(self,cfg):
        # Do not keep host locks during systemd or playback lookups.
        with host22.guards(cfg["locks"],trusted=True):
            pass
        native(cfg)
        state=host_probe22.snapshot(cfg,time.time(),read=self.read)
        for name,unit in cfg["guards"].items():
            state[name]=host22.active(unit)
        state.update(timer_active=host38.timer_active(),free_gib=shutil.disk_usage(cfg["stack_root"]).free//2**30)
        with host22.guards(cfg["locks"],trusted=True):
            pass
        if cfg["compare_only40"] and state.get("inflight") is False:
            state.pop("inflight")
        return state


class NativeBridge(host22.Bridge):
    def dispatch(self,req):
        if type(req) is not dict:
            return {}
        op=req.get("op")
        if req=={"op":"status"} or (op in ("execute","result") and req.get("task")==host38.TASK):
            return super().dispatch(req)
        if self.cfg["compare_only40"] is not False or op not in ("execute","result"):
            return {}
        if op=="execute":
            check_files()
            native(self.cfg)
            if set(req)!={"op","task","id","plan","attempt","fingerprint","authority38","night",
                          "minutes","before","deadline"}:
                return {}
        elif set(req)!={"op","id"}:
            return {}
        return super().dispatch(req)


class Peer(socketserver.UnixStreamServer):
    def verify_request(self,request,address):
        pid,uid,gid=struct.unpack("3i",request.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
        return pid>0 and uid in (0,self.bridge.cfg["gid"])


def main(execute):
    os.umask(0o077)
    cfg=profile(json.loads(trusted(CONFIG,True)),execute)
    native(cfg)
    # Credentials supplied by systemd, never through an app request.
    base=Path(os.environ["CREDENTIALS_DIRECTORY"])
    directory(base)
    downloads={name:dict(port=port,key_file=base/name) for name,port in cfg["download_ports40"].items()}
    sys.path.append(str(NATIVE))
    import jellyfin_playback,audiobookshelf_playback
    players=dict(jellyfin=jellyfin_playback,audiobookshelf=audiobookshelf_playback)
    for name,module in players.items():
        require(Path(module.__file__)==NATIVE/(name+"_playback.py"))
    current=Monitoring(players,downloads,cfg.get("drive_mounts40"))
    with (STATE/"compare.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        bridge=NativeBridge(cfg,STATE/"compare.sqlite",current.snapshot)
        if os.path.lexists(SOCKET):
            info=SOCKET.lstat()
            require(stat.S_ISSOCK(info.st_mode) and info.st_uid==0)
            with socket.socket(socket.AF_UNIX) as sock:
                sock.settimeout(.3)
                try:
                    sock.connect(str(SOCKET))
                except ConnectionRefusedError:
                    SOCKET.unlink()
                else:
                    raise ValueError("Hostverbindung bereits aktiv")
        with Peer(str(SOCKET),host22.Request) as server:
            server.bridge=bridge
            os.chown(SOCKET,0,cfg["gid"])
            os.chmod(SOCKET,0o660)
            threading.Thread(target=current.loop,daemon=True).start()
            server.serve_forever()


if __name__=="__main__":
    try:
        main(sys.argv[1:]==["--execute"])
    except Exception:
        sys.exit("Books & Audio · Hostprofil konnte nicht starten")
