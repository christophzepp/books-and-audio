"""Narrow optional Linux data sources for the ntfy host observer. No HTTP listener."""
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import stat


def check(ok):
    if not ok:
        raise ValueError("Keine verifizierten Prüfdaten.")


def report(kind, now):
    check(kind in ("meta", "kernel"))
    uid = pwd.getpwnam("books-kernel35").pw_uid if kind == "kernel" else 0
    base = Path("/var/lib/books-" + kind + "35")
    limit = 131072 if kind == "kernel" else 1048576
    folder = os.open(base, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        st = os.fstat(folder)
        check(st.st_uid == uid and stat.S_IMODE(st.st_mode) == 0o750)
        fd = os.open("summary.json", os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=folder)
    finally:
        os.close(folder)
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(fd)
        check(st.st_uid == uid and stat.S_ISREG(st.st_mode) and st.st_nlink == 1
              and stat.S_IMODE(st.st_mode) == 0o640 and 0 < st.st_size <= limit)
        raw = f.read(limit + 1)
        check(len(raw) == st.st_size and os.fstat(fd).st_ctime_ns == st.st_ctime_ns)
    doc = json.loads(raw)
    check(type(doc) is dict and type(doc.get("v")) is int and doc["v"] == 1)
    stamp = doc["end" if kind == "kernel" else "time"]
    check(type(stamp) is int and 0 <= now - stamp <= 90)
    return doc


def kernel(since, now):
    data = report("kernel", now)
    start, end, rows = data["start"], data["end"], data["rows"]
    check(type(start) is int and 0 < end - start <= 86400 and 0 <= since <= end)
    check(type(rows) is list and len(rows) <= 4096)
    lower = since or end - 300
    previous, critical, usb = start - 1, 0, 0
    for stamp, errors, warnings in rows:
        check(all(type(n) is int for n in (stamp, errors, warnings)) and previous < stamp < end
              and errors >= 0 and warnings >= 0 and 0 < errors + warnings <= 4096)
        previous = stamp
        if stamp >= lower:
            critical += errors
            usb += warnings
    return dict(critical=critical, usb=usb, gap=lower < start, journal_end=end)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def kopia_meta(now):
    data = report("meta", now)
    check(not data.get("unverified"))
    retired, receipts, active = data["retired"], data["receipts"], data["running"]
    check(type(retired) is list and type(receipts) is dict and type(active) is dict)
    check(all(re.fullmatch(r"[a-f0-9]{64}", k) for k in (*retired, *receipts)))
    check(all(type(v) is int and 0 <= v <= now + 60 for v in receipts.values()))
    return set(retired), receipts, active


# Run as the service UID, in the existing SABnzbd container. Only the history
# projection leaves its loopback interface. No key in environment, argv or IPC.
SAB_HISTORY = r'''
import hashlib, http.client, json, os, re, stat, sys, time
from urllib.parse import urlencode

def need(ok):
    if not ok:
        raise ValueError

def fingerprint(*parts):
    return hashlib.sha256(json.dumps(parts, separators=(",",":")).encode()).hexdigest()[:32]

def fetch():
    fd = os.open("/config/sabnzbd.ini", os.O_NOFOLLOW | os.O_RDONLY | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(fd)
        need(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid == os.geteuid()
             and not st.st_mode & 0o077 and 0 < st.st_size <= 2**20)
        raw = f.read(st.st_size + 1)
        need(len(raw) == st.st_size and os.fstat(fd).st_ctime_ns == st.st_ctime_ns)
    keys = re.findall(rb'(?m)^api_key[ \t]*=[ \t]*"?([A-Za-z0-9_-]{16,128})"?[ \t]*\r?$', raw)
    need(len(keys)==1)
    secret = keys[0].decode("ascii")
    body = urlencode(dict(mode="history", output="json", start=0, limit=200, apikey=secret))
    conn = http.client.HTTPConnection("127.0.0.1", 8080, timeout=7)
    try:
        conn.request("POST","/api",body=body,headers={"Content-Type":"application/x-www-form-urlencoded","Connection":"close"})
        with conn.getresponse() as res:
            need(res.status == 200)
            wire=res.read(4194305)
            need(len(wire)<=4194304)
            data=json.loads(wire)
    finally:
        conn.close()
    need(not data.get("error"))
    slots=data["history"]["slots"]
    need(type(slots) is list and len(slots)<=200)
    rows={}
    for s in slots:
        ident,status=s["nzo_id"],s["status"]
        need(type(ident) is str and 0<len(ident)<=256 and type(status) is str and status)
        key=fingerprint("sabnzbd",ident)
        category=s.get("category") or s.get("cat") or "default"
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}",category) or secret.lower() in category.lower():
            category="Kategorie-"+fingerprint(category)[:10]
        row=dict(id=key,status=status if status in ("Completed","Failed") else "running",
                 category=category,name="",end=int(s.get("completed") or 0))
        need(rows.setdefault(key,row)==row)
    result=json.dumps(dict(rows=list(rows.values()),limited=len(slots)==200))
    need(secret.lower() not in result.lower())
    return result

try:
    print(fetch())
except Exception:
    sys.exit(1)
'''


def local_sab(cfg, now, run):
    # A host-only preset. The GUI cannot change the image, command, port or path.
    check(cfg.get("container") == "sabnzbd" and cfg.get("port", 8080) == 8080
          and not cfg.get("include_names") and "url" not in cfg and "api_key_file" not in cfg)
    data = json.loads(run(["docker", "exec", "--user", "1000:1000", "sabnzbd",
                           "/lsiopy/bin/python3", "-ISB", "-c", SAB_HISTORY], 20))
    check(type(data) is dict and set(data) == {"rows", "limited"})
    rows = data["rows"]
    check(type(rows) is list and len(rows) <= 200 and type(data["limited"]) is bool)
    ids = set()
    for r in rows:
        check(set(r) == {"id", "status", "category", "end", "name"} and r["name"] == ""
              and re.fullmatch("[a-f0-9]{32}", r["id"]) and r["id"] not in ids
              and r["status"] in ("Completed", "Failed", "running")
              and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}", r["category"])
              and type(r["end"]) is int and 0 <= r["end"] <= now + 60)
        ids.add(r["id"])
    return dict(stamp=now, rows=rows, limited=data["limited"])
