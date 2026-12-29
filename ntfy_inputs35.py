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


def drydock_projection(rows, since, now):
    """Verified, minimal projections of Drydock update notifications.

    The producer's result hash is order-sensitive. A startup baseline, a
    differently tagged image or a stale history entry is never proof of send.
    """
    from urllib.parse import urlsplit
    from ntfy_host35 import NAME, public_image
    result, conflicts = {}, set()
    for name, image, tag, error, available, status, detail, receipt, at in rows:
        if not isinstance(name, str) or not NAME.fullmatch(name) or name in conflicts:
            continue
        if error or available != 1 or not (image and tag and status and detail):
            continue
        spec, remote, change = map(json.loads, (image, status, detail))
        if spec.get("digest", {}).get("watch") is not True:
            continue
        base = urlsplit(spec["registry"]["url"])
        if base.scheme != "https" or not base.hostname or base.port not in (443, None) or base.username:
            continue
        host = base.hostname
        if host in ("registry-1.docker.io", "index.docker.io"):
            host = "docker.io"
        ref = public_image(host + "/" + spec["name"] + ":" + tag)
        if not ref or ref[2]:
            continue
        kind, target = change.get("kind"), change.get("remoteValue")
        if (kind not in ("tag", "digest") or not isinstance(target, str)
                or not re.fullmatch(r"sha256:[a-f0-9]{64}" if kind=="digest" else r"[A-Za-z0-9_.-]{1,128}",target)
                or remote.get(kind) != target):
            continue
        stable = kind == "tag"
        data = dict(tag=remote.get("tag"), digest=None if stable else remote.get("digest"),
                    created=None if stable or "digest" in remote else remote.get("created"),
                    kind=kind, remoteValue=target)
        expected = digest(json.dumps(data,ensure_ascii=False,separators=(",",":")))
        confirmed = expected == receipt and type(at) is int and since <= at <= now+60
        marker = digest("|".join((ref[0], ref[1], kind, target)))
        if name in result and result[name][0] != marker:
            conflicts.add(name)
            result.pop(name)
            continue
        result[name] = [marker, confirmed or result.get(name, [None,False])[1]]
    check(len(result) <= 512)
    return result


def drydock(now):
    """Optional, fixed read-only local store. No credentials or file over IPC."""
    import sqlite3
    from contextlib import closing
    source = Path("/opt/stacks/drydock/store/dd.sqlite")
    try:
        check(source.resolve(strict=True)==source and source.is_file())
        with closing(sqlite3.connect(source.as_uri()+"?mode=ro",uri=True,timeout=1)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            import time
            deadline = time.monotonic() + 2
            db.set_progress_handler(lambda: int(time.monotonic() > deadline), 5000)
            db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 2**20)
            db.execute("BEGIN")
            if db.execute("SELECT enabled FROM notification_rules WHERE id=?",("update-available",)).fetchone() != (1,):
                return {"state":"disabled"}
            since = now - 90*86400
            cursor = db.execute("""SELECT c.name,c.image,c.image_tag_value,c.error_message,
                c.update_available,c.result,c.update_kind_detail,h.result_hash,unixepoch(h.notified_at)
                FROM containers c LEFT JOIN notification_history h ON h.container_identity_key=c.id
                AND h.trigger_id='ntfy.private' AND h.event_kind='update-available-digest'
                AND unixepoch(h.notified_at) BETWEEN ? AND ?
                WHERE c.update_available=1 LIMIT 4097""",(since,now+60))
            def rows():
                for n,row in enumerate(cursor):
                    check(n<4096)
                    yield row
            return {"state":"ready","receipts":drydock_projection(rows(),since,now)}
    except Exception:
        return {"state":"unavailable"}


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

details = False

def display(value, secret, limit):
    # Do this before the data crosses the container boundary. Never return
    # markup, URLs, paths, email addresses, tokens or access parameters.
    if not isinstance(value, str) or secret.lower() in value.lower():
        return ""
    value = " ".join(value[:2048].split())
    value = re.sub(r"(?i)<[^>]*>|[<>]|&(?:#\d+|#x[\da-f]+|[a-z]+);", " ", value)
    if re.search(r"(?i)\b(?:api[_-]?key|token|key|password|passwort|secret|auth(?:orization)?|bearer|basic|user(?:name)?)\s*[:= ]",value):
        return ""
    value = re.sub(r"\S*[/\\@?=]\S*|[A-Za-z0-9_-]{32,}|\b(?:\d+\.){3}\d+\b", "…", value)
    value = " ".join("".join(c for c in value if c.isprintable()).split())[:limit]
    while len(json.dumps(value)) > limit * 2 + 2:
        value = value[:-1]
    return value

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
        if details and row["status"]!="running":
            row["name"]=display(s.get("name"),secret,180)
            if status=="Failed":
                row["reason"]=display(s.get("fail_message"),secret,280)
        need(rows.setdefault(key,row)==row)
    result=json.dumps(dict(rows=list(rows.values()),limited=len(slots)==200))
    need(secret.lower() not in result.lower())
    return result

try:
    print(fetch())
except Exception:
    sys.exit(1)
'''

SAB_DETAILS = SAB_HISTORY.replace("details = False", "details = True", 1)


def safe_caption(value, limit):
    return (type(value) is str and len(value)<=limit and value.isprintable()
            and not re.search(r"[/\\@?=<>]|[A-Za-z0-9_-]{32,}", value))


def local_sab(cfg, now, run):
    # A host-only preset. The GUI cannot change the image, command, port or path.
    check(cfg.get("container") == "sabnzbd" and cfg.get("port", 8080) == 8080
          and not cfg.get("include_names") and "url" not in cfg and "api_key_file" not in cfg)
    details = cfg.get("include_details", False)
    check(type(details) is bool)
    data = json.loads(run(["docker", "exec", "--user", "1000:1000", "sabnzbd",
                           "/lsiopy/bin/python3", "-ISB", "-c", SAB_DETAILS if details else SAB_HISTORY], 20))
    check(type(data) is dict and set(data) == {"rows", "limited"})
    rows = data["rows"]
    check(type(rows) is list and len(rows) <= 200 and type(data["limited"]) is bool)
    ids = set()
    for r in rows:
        fields = {"id", "status", "category", "end", "name"}
        if details and r.get("status") == "Failed":
            fields.add("reason")
            check(safe_caption(r.get("reason"), 280))
        check(set(r) == fields and (r["name"] == "" or
              details and r["status"] != "running" and safe_caption(r["name"], 180))
              and re.fullmatch("[a-f0-9]{32}", r["id"]) and r["id"] not in ids
              and r["status"] in ("Completed", "Failed", "running")
              and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}", r["category"])
              and type(r["end"]) is int and 0 <= r["end"] <= now + 60)
        ids.add(r["id"])
    return dict(stamp=now, rows=rows, limited=data["limited"])
