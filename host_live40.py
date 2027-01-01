"""Read-only Books & Audio playback and resource evidence, without execution or comparison."""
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
import subprocess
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
MODULES=("host22","host38","host_probe22","host_activity40","host_live40",
         "media_adapter36","media_plan36")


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
            and sys.dont_write_bytecode and not sys.argv[1:]
            and Path(__file__).absolute()==LIB/"host_live40.py")
    check_files()
    sys.path.append(str(LIB))

import host22
import host_activity40
import host_probe22
import media_adapter36
import media_plan36


def profile(config):
    require(config["compare_only40"] is True and config["owner"]=="")
    require(config.get("zone")=="Europe/Berlin" and config["execution38"] is True
            and config["watch36"] is True and config["night36"] is True
            and config.get("ntfy35") is None and config.get("replacement") is None
            and type(config["gid"]) is int and config["gid"]>0)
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


# systemd sd-messages.h. Read only structured manager metadata, never MESSAGE
# or the service's stdout. A second attempt or a partial record is ambiguous.
BACKUP_UNIT = "stacks-backup.service"
STARTING = "7d4958e842da4a758f6c1cdc7b36dcc5"
SUCCESS = "7ad2d189f7e94e70a38c781354912448"
STARTED = "39f53479d3a045ac8e11786248231fbf"
RESOURCES = "ae8f7b866b0347b9af31fe1c80b127c0"


def journal_times(lines, boot, midnight, now):
    rows = [json.loads(line, object_pairs_hook=host_probe22._unique) for line in lines]
    require(3 <= len(rows) <= 32 and re.fullmatch("[a-f0-9]{32}", boot))
    invocation = rows[0]["INVOCATION_ID"]
    require(re.fullmatch("[a-f0-9]{32}", invocation) and invocation != "0"*32)
    times, monotonic, events = [], [], []
    for row in rows:
        require(row["_UID"] == "0" and row["_PID"] == "1" and row["_COMM"] == "systemd"
                and row["_TRANSPORT"] == "journal" and row["_BOOT_ID"] == boot
                and row["UNIT"] == BACKUP_UNIT and row["INVOCATION_ID"] == invocation)
        for field in ("__REALTIME_TIMESTAMP", "__MONOTONIC_TIMESTAMP"):
            require(re.fullmatch("[1-9][0-9]{0,18}", row[field]))
        times.append(int(row["__REALTIME_TIMESTAMP"]) / 1_000_000)
        monotonic.append(int(row["__MONOTONIC_TIMESTAMP"]))
        if row["MESSAGE_ID"] != RESOURCES:
            events.append(row)
        if row["MESSAGE_ID"] not in (STARTING, STARTED):
            require(not {"JOB_ID", "JOB_TYPE", "JOB_RESULT"}.intersection(row))
    require([row["MESSAGE_ID"] for row in events] == [STARTING, SUCCESS, STARTED]
            and rows[0] == events[0] and times == sorted(times) and monotonic == sorted(monotonic)
            and midnight <= times[0] < times[-1] <= now and monotonic[0] < monotonic[-1])
    start, _, done = events
    require(start["JOB_ID"] == done["JOB_ID"] and re.fullmatch("[1-9][0-9]{0,9}", start["JOB_ID"])
            and start["JOB_TYPE"] == done["JOB_TYPE"] == "start" and "JOB_RESULT" not in start
            and done["JOB_RESULT"] == "done")
    return times[0], int(done["__REALTIME_TIMESTAMP"]) / 1_000_000


def backup_journal(unit, now):
    require(host_probe22._successful(unit) and unit["Id"] == BACKUP_UNIT and unit["Type"] == "oneshot"
            and unit["Job"] == unit["InvocationID"] == "" and unit["MainPID"] == "0"
            and unit["NeedDaemonReload"] == "no"
            and unit["ExecMainStartTimestamp"] == unit["ExecMainExitTimestamp"] == "")
    local = dt.datetime.fromtimestamp(now, ZONE)
    require(local.hour < 12)
    midnight = int(dt.datetime.combine(local.date(), dt.time(), ZONE).timestamp())
    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip().replace("-", "")
    try:
        data = host22.call([
            "/usr/bin/journalctl", "--system", "--boot=0", "--no-pager", "--quiet",
            "--since=@" + str(midnight), "--lines=33", "--output=json",
            "--output-fields=_UID,_PID,_COMM,_TRANSPORT,_BOOT_ID,UNIT,INVOCATION_ID,MESSAGE_ID,"
            "JOB_ID,JOB_TYPE,JOB_RESULT", "_UID=0", "_PID=1", "UNIT=" + BACKUP_UNIT
        ], timeout=1)
        require(len(data) <= 65536 and host_probe22.service(BACKUP_UNIT) == unit)
    except subprocess.SubprocessError as exc:
        raise ValueError("Keine eindeutige Sicherungsbestätigung") from exc
    return journal_times(data.splitlines(), boot, midnight, now)


class Monitoring:
    """No media walk. A missing resource never yields a permission."""
    def __init__(self,players,downloads,mounts=None):
        self.players=players
        self.downloads=downloads
        self.mounts=mounts or {}
        self.sample=None

    def update(self,now):
        busy=set()
        jobs=host_activity40.download_state(self.downloads)
        if not host_activity40.idle(jobs):
            busy.add("downloads")
        for name in PLAYBACK:
            try:
                sessions=self.players[name].read_sessions()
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
            # The next 30-second app check may use a sample up to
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
        def unit(name):
            if name==TIMER and not (Path("/etc/systemd/system")/TIMER).exists():
                return {"LoadState":"not-found"}
            return host_probe22.service(name)
        with host22.guards(cfg["locks"], trusted=True):
            pass
        native(cfg)
        state=host_probe22.snapshot(dict(cfg,watch36=False),time.time(),read=self.read,unit=unit,
                                    backup_journal=backup_journal)
        for key,name in cfg["guards"].items():
            state[key]=host22.active(name)
        with host22.guards(cfg["locks"], trusted=True):
            pass
        tasks=host22.approved_templates(cfg)
        approved={n:host22.digest(t["template"]) for n,t in tasks.items()}
        state.update(free_gib=shutil.disk_usage(cfg["stack_root"]).free//2**30,resources40=True,
                     approved_tasks=approved,approved=sorted(set(approved.values())),media36_tasks=list(tasks))
        for key in ("legacy_active","observed"):
            state.pop(key,None)
        return state


class ReadOnly:
    def __init__(self,cfg,current):
        self.cfg=cfg
        self.current=current

    def dispatch(self,req):
        return self.current.snapshot(self.cfg) if req=={"op":"status"} else {}


class Peer(socketserver.UnixStreamServer):
    def verify_request(self,request,address):
        pid,uid,gid=struct.unpack("3i",request.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
        return pid>0 and uid in (0,self.bridge.cfg["gid"])


def main():
    os.umask(0o077)
    cfg=profile(json.loads(trusted(CONFIG,True)))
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
    with (STATE/"resource.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        bridge=ReadOnly(cfg,current)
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
    main()
