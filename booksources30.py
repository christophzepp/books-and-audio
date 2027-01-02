"""Per-client spoken-word Newznab and SAB interfaces, separate from music.
HTTP and the provider cooldown are based on the private Listenarr adapter.
"""
import contextlib
import service_checks72 as checks
import email.utils
import hmac
import http.client
import json
import math
import os
import re
import secrets
import signal
import socket
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

import bookindex30
import booksab30
import lidarr29
from operations22 import Operations, digest

PROFILE = "book30.config"
BEAT = "heartbeat.booksources30"
CLIENTS = ("listenarr", "chaptarr", "readarr", "bookshelf", "prowlarr", "shelfmark", "readmeabook", "bookorbit")
PORT = 8983
IDLE = dict(revision=0, profiles={}, secrets={})
LOCK = threading.RLock()
SOURCES = {}


def default(client):
    root = {"readarr": "/ssd_downloads/complete", "bookorbit": "/ssd_downloads/complete",
            "bookshelf": "/data/downloads", "chaptarr": "/data/downloads"}
    return dict(enabled=False, live=False, language="de", quality="lossless", unabridged=True,
                audiobooks=True, dramas=True, approved_series=[], interval=300, cooldown_hours=24,
                category=client+"-tidarr", tidarr_path=root.get(client, "/downloads") + "/tidarr",
                sab_category=client, sab_enabled=client == "listenarr")


def validate(client, obj):
    expected = default(client)
    if not isinstance(obj, dict) or set(obj) != set(expected) or any(
            type(obj[k]) is not type(v) for k,v in expected.items()):
        raise ValueError("Ungültiges Buchquellenprofil.")
    if (not re.fullmatch(r"[a-z]{2}|", obj["language"]) or obj["quality"] not in ("best","lossless")
            or not 0 <= obj["interval"] <= 86400 or not 0 <= obj["cooldown_hours"] <= 168
            or obj["live"] and not obj["enabled"] or not (obj["audiobooks"] or obj["dramas"])
            or not all(re.fullmatch(r"[a-z0-9_-]{1,48}", obj[k]) for k in ("category","sab_category"))):
        raise ValueError("Sprache, Qualität, Kategorien, Betriebsart und Zeiten prüfen.")
    path = obj["tidarr_path"]
    if (len(path) > 256 or not re.fullmatch(r"(/[A-Za-z0-9_.-]+)+", path)
            or set(path.split("/")) & {".",".."}):
        raise ValueError("Der Client benötigt einen absoluten, eindeutigen Downloadpfad.")
    series = obj["approved_series"]
    if len(series)>128 or any(not isinstance(s,str) or not s.strip() or not s.isprintable()
                              or len(s)>128 for s in series):
        raise ValueError("Höchstens 128 Reihennamen mit jeweils bis zu 128 Zeichen eingeben.")
    return obj


def available():
    return os.getenv("BA_BOOK30") == "1"


def live_allowed():
    return available() and os.getenv("BA_BOOK30_LIVE") == "1"


def endpoint(client):
    host = os.getenv("BA_BOOK30_HOST", "books-audio-quellen")
    if not re.fullmatch("[a-z0-9][a-z0-9.-]{0,150}",host):
        raise ValueError("Den internen Hostnamen prüfen.")
    return f"http://{host}:{PORT}/{client}"


def state(ops):
    row = ops.get(PROFILE, IDLE)
    processes = ops.get("processes", {})
    pid = processes.get("pids",{}).get("booksources30") if processes else ops.get(BEAT,{}).get("pid")
    with ops.transaction(False) as con:
        searches = {k: checks.status(ops,checks.BOOK+k,con) for k in CLIENTS if row["profiles"].get(k,{}).get("enabled")}
    return dict(revision=row["revision"],available=available(),live_allowed=live_allowed(),
                healthy72=healthy(ops,pid),search72=searches,
                profiles={k:row["profiles"].get(k,default(k)) for k in CLIENTS},
                credentials={k:bool(row["secrets"].get(k)) for k in CLIENTS},
                endpoints={k:dict(indexer=endpoint(k),sab=endpoint(k)+"/sab") for k in CLIENTS})


def save(ops, data):
    client = data["service"]
    if set(data) != {"service","revision","key","profile"}:
        raise ValueError("Ungültige Profileingabe.")
    profile = validate(client,data["profile"])
    with ops.transaction() as con:
        old = ops.get(PROFILE,IDLE,con)
        if old["revision"] != data["revision"]:
            raise ValueError("Profil wurde geändert. Bitte neu laden.")
        new = dict(revision=old["revision"]+1, profiles=dict(old["profiles"]), secrets=dict(old["secrets"]))
        key = data["key"]
        if key != "":
            if not isinstance(key,str) or not re.fullmatch("[a-zA-Z0-9_-]{20,128}",key):
                raise ValueError("Bitte einen eigenen API-Schlüssel mit 20 bis 128 Zeichen verwenden.")
            if any(k != client and key == v for k,v in old["secrets"].items()) or key in lidarr29.keys(
                    ops.get(lidarr29.PROFILE,lidarr29.IDLE,con)).values():
                raise ValueError("Für jeden Dienst einen getrennten API-Schlüssel verwenden.")
            new["secrets"][client] = key
        if profile["enabled"] and not new["secrets"].get(client):
            raise ValueError("Zuerst einen eigenen Client-Schlüssel vergeben.")
        if profile["enabled"] and profile["sab_enabled"] and any(
                n != client and p["enabled"] and p["sab_enabled"] and p["sab_category"] == profile["sab_category"]
                for n,p in old["profiles"].items()):
            raise ValueError("Diese SABnzbd-Kategorie wird schon verwendet.")
        new["profiles"][client] = profile
        if profile != old["profiles"].get(client) or new["secrets"].get(client) != old["secrets"].get(client):
            checks.retire(ops,con,checks.BOOK+client)
        ops.put(PROFILE,new,con)
        ops.log(con,"book30",client,"save","done")
    return state(ops)


def folder(ops):
    target = ops.root/"book30"
    target.mkdir(mode=0o700,exist_ok=True)
    if target.is_symlink() or any((target/n).is_symlink() for n in ("jobs.sqlite3","links.sqlite")):
        raise ValueError("Ungültiger Ordner für Buchquellen.")
    return target


@contextlib.contextmanager
def database(root):
    with contextlib.closing(sqlite3.connect(root/"links.sqlite",timeout=8)) as db, db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("""CREATE TABLE IF NOT EXISTS links(
           token TEXT PRIMARY KEY, client TEXT NOT NULL, scope TEXT NOT NULL, album_id TEXT NOT NULL,
           quality TEXT NOT NULL, title TEXT NOT NULL, artist TEXT NOT NULL, album TEXT NOT NULL,
           tracks INTEGER NOT NULL, expires INTEGER NOT NULL, UNIQUE(client,scope,album_id))""")
        db.execute("CREATE TABLE IF NOT EXISTS throttle(id INTEGER PRIMARY KEY, until REAL NOT NULL)")
        yield db


def remember(root, profile, rel, quality):
    now = int(time.time())
    key = profile["client"],profile["scope"],rel.album_id
    values = quality,rel.title,rel.artist,rel.album,rel.tracks
    with database(root) as db:
        db.execute("DELETE FROM links WHERE expires<=?",(now,))
        db.execute("INSERT OR IGNORE INTO links VALUES(?,?,?,?,?,?,?,?,?,?)",
                   (secrets.token_hex(32),*key,*values,now+14*86400))
        row = db.execute("""SELECT token,quality,title,artist,album,tracks FROM links
            WHERE client=? AND scope=? AND album_id=?""",key).fetchone()
        if row is None or row[1:] != values:
            return None
        db.execute("UPDATE links SET expires=? WHERE token=?",(now+14*86400,row[0]))
    if profile["client"]=="readmeabook":
        return profile["base_url"]+"/api?t=get&id="+row[0]
    return profile["base_url"]+"/nzb/"+row[0]+".nzb"


def resolve(root, profile, token):
    with database(root) as db:
        row = db.execute("""SELECT album_id,quality,title,artist,album,tracks FROM links
          WHERE token=? AND client=? AND scope=? AND expires>?""",
          (token,profile["client"],profile["scope"],time.time())).fetchone()
    if not row:
        raise booksab30.Fault(404,"Unknown release")
    return row


class RateLimit(OSError):
    status = 429
    def __init__(self, wait):
        self.retry_after = max(1,math.ceil(wait))
        super().__init__("Rate limit")


class Backend:
    def __init__(self, root, cfg, keys):
        self.root, self.cfg, self.keys = root, cfg, keys
        self.native_lock = threading.Lock()
        self.page = None
        self.page_until = 0

    def request(self,service,path,params,body=b"",mime="",missing=False):
        if service not in ("tidarr","sab") or service+"_key" not in self.keys:
            raise OSError("Unconfigured upstream")
        host = urlsplit(self.cfg[service+"_url"])
        token = self.keys[service+"_key"]
        query = dict(params)
        if service == "sab":
            query["apikey"] = token
        elif path != "/api/queue/list":
            with database(self.root) as db:
                row = db.execute("SELECT until FROM throttle WHERE id=1").fetchone()
            if row and row[0] > time.time():
                raise RateLimit(row[0]-time.time())
        headers = {"Accept-Encoding":"identity"}
        if service == "tidarr":
            headers["X-Api-Key"] = token
        if body:
            headers["Content-Type"] = mime
        cls = http.client.HTTPSConnection if host.scheme=="https" else http.client.HTTPConnection
        conn = cls(host.hostname,host.port,timeout=25)
        try:
            conn.request("POST" if body else "GET",path+("?"+urlencode(query) if query else ""),
                         body=body or None,headers=headers)
            res = conn.getresponse()
            if res.status == 429:
                now = time.time()
                raw = res.getheader("Retry-After") or "60"
                try:
                    wait = int(raw) if raw.isdecimal() else email.utils.parsedate_to_datetime(raw).timestamp()-now
                    if not 0 < wait <= 7*86400:
                        wait = 60
                except (TypeError,OSError,OverflowError,ValueError):
                    wait = 60
                if service == "tidarr":
                    with database(self.root) as db:
                        db.execute("""INSERT INTO throttle VALUES(1,?) ON CONFLICT(id)
                                      DO UPDATE SET until=max(until,excluded.until)""",(now+wait,))
                raise RateLimit(wait)
            if missing and res.status == 404:
                return None
            if res.status != 200 or res.getheader("Content-Encoding","identity") != "identity":
                raise OSError("Upstream rejected request")
            raw = res.read(16*1024*1024+1)
            if len(raw)>16*1024*1024 or res.length not in (0,None):
                raise OSError("Upstream response incomplete")
            return raw
        finally:
            conn.close()

    def search(self, query):
        return self.request("tidarr","/proxy/tidal/v2/search",
                            dict(query=query,countryCode=self.cfg["country"],limit=20,offset=0))

    def album(self, ident):
        if not re.fullmatch("[1-9][0-9]{0,15}",ident):
            raise ValueError("Albumkennung")
        return self.request("tidarr","/proxy/tidal/v1/albums/"+ident,dict(countryCode=self.cfg["country"]),missing=True)

    def jobs(self, fresh=False):
        with self.native_lock:
            if not fresh and time.monotonic()<self.page_until:
                return self.page
            rows = []
            total = None
            while True:
                page = json.loads(self.request("tidarr","/api/queue/list",dict(limit=200,offset=len(rows))))
                batch = page["queue"]
                if total is None:
                    total = int(page["total"])
                if (not isinstance(batch,list) or not 0<=total<=100000 or int(page["total"])!=total
                        or int(page.get("offset",len(rows)))!=len(rows) or len(batch)>200
                        or len(batch)+len(rows)>total or not batch and len(rows)<total):
                    raise OSError("Incomplete queue")
                rows.extend({k:r.get(k) for k in ("id","source","artist","title","quality","type","status")} for r in batch)
                if len(rows)==total:
                    break
            self.page = dict(queue=rows,offset=0,total=total)
            self.page_until = time.monotonic()+3
            return self.page

    def __call__(self,service,params,body,mime):
        if service=="native":
            return self.jobs(fresh=True)
        if service=="descriptor":
            if not re.fullmatch(r"[1-9][0-9]{0,15}",params["id"]) or params["quality"]!="lossless":
                raise ValueError("Albumkennung oder Qualität")
            return self.request("tidarr","/api/lidarr/download/"+params["id"]+"/lossless",{})
        path = "/api" if service=="sab" else "/api/sabnzbd/api"
        if params.get("mode") not in {"version","history","queue","addfile"} or "name" in params:
            raise ValueError("Ungültige SAB-Anfrage")
        if body:
            self.page_until=0
        return json.loads(self.request(service,path,params,body,mime))



def source(ops, interval):
    record = ops.get(lidarr29.PROFILE,lidarr29.IDLE)
    cfg = lidarr29.effective(record,ops.get(lidarr29.ACTIVE,None))
    keys = lidarr29.keys(record)
    if not keys.get("tidarr_key"):
        raise ValueError("Bitte bei den Lidarr-Quellen den Tidarr-Zugang einrichten.")
    root = folder(ops)
    key = digest([str(root),cfg,keys])
    with LOCK:
        if SOURCES.get("identity") != key:
            SOURCES.clear()
            SOURCES.update(identity=key, backend=Backend(root,cfg,keys), catalogs={})
        instance = SOURCES["backend"]
        catalogs = SOURCES["catalogs"]
        if interval not in catalogs:
            if len(catalogs) >= len(CLIENTS):
                catalogs.clear()
            catalogs[interval] = bookindex30.Catalog(instance,root/"jobs.sqlite3",interval=interval)
        return instance, catalogs[interval].lookup, key


def library():
    """Only keep the metadata needed to reconstruct a series search in the stock client."""
    origin = os.environ.get("LISTENARR_ORIGIN")
    if not origin or not (os.getenv("LISTENARR_KEY_FILE") or os.getenv("LISTENARR_CONFIG_FILE")):
        return []
    with LOCK:
        if SOURCES.get("until",0) > time.monotonic() and SOURCES.get("listenarr")==origin:
            return SOURCES["library"]
        import series_listenarr
        client = series_listenarr.Client(origin)
        client.login()
        rows = client.call("library")
        if not isinstance(rows,list) or len(rows)>100000:
            raise OSError("Unusable library")
        keep = ("id","title","authors","narrators","series","seriesNumber","seriesMemberships",
                "subtitle","genres","language","basePath","season","seasonNumber","version","abridged")
        items = [{k:row[k] for k in keep if k in row} for row in rows]
        SOURCES.update(until=time.monotonic()+300,listenarr=origin,library=items)
        return items


def handle(action, data, ops):
    if not isinstance(data,dict) or not isinstance(data.get("service"),str) or data["service"] not in CLIENTS or (
            type(data.get("revision")) is not int):
        raise ValueError("Bitte das Dienstprofil neu laden.")
    if action == "save":
        return save(ops,data)
    if action not in ("test","search") or set(data) != ({"service","revision","query"} if action=="search"
                                                       else {"service","revision"}):
        raise ValueError("Ungültige Quellenaktion.")
    client = data["service"]
    row = ops.get(PROFILE,IDLE)
    if row["revision"]!=data["revision"]:
        raise ValueError("Bitte das Dienstprofil neu laden.")
    if not available():
        raise ValueError("Buchquellen auf dem Host aktivieren.")
    p = row["profiles"].get(client,default(client))
    q = data.get("query","")
    if action=="search" and (not isinstance(q,str) or not q.strip() or len(q)>256):
        raise ValueError("Bitte einen Suchbegriff mit höchstens 256 Zeichen eingeben.")
    try:
        provider, fetch, _ = source(ops,p["interval"])
        if action == "test":
            for svc in (["tidarr","sab"] if p["sab_enabled"] else ["tidarr"]):
                if not provider(svc,dict(mode="version",output="json"),b"","").get("version"):
                    raise OSError
            check = "Tidarr und SABnzbd" if p["sab_enabled"] else "Tidarr"
            return dict(ok=True,message=check+" antworten. Für den Import auch im Buchdienst die Verbindung testen.")
        if p["enabled"]:
            p,provider,fetch=client_profile(ops,row,client)
        if client=="listenarr":
            p = dict(p,library=library())
        with search_observation(ops,row,client,p):
            return dict(results=bookindex30.preview(dict(t="search",q=q.strip()),p,fetch))
    except RateLimit as exc:
        raise ValueError(f"Tidarr begrenzt die Abfragen. Bitte in {exc.retry_after} Sekunden erneut versuchen.") from None
    except Exception:
        raise ValueError("Quellenprüfung fehlgeschlagen. Dienst, Verbindung und Zugangsprofil prüfen.") from None


@contextlib.contextmanager
def search_observation(ops, row, name, profile):
    # A capabilities probe, empty RSS response or version request proves no recovery.
    started = time.time()
    queried = False
    def mark():
        nonlocal queried, started
        started = time.time()
        queried = True
    if profile.get("enabled") and "revision" in row:
        profile["_observed72"] = mark
    try:
        yield
    except Exception as exc:
        if queried:
            code = exc.status if isinstance(exc, (RateLimit, booksab30.Fault)) else (
                400 if isinstance(exc, ValueError) else 503)
            checks.record(ops, checks.BOOK+name, row["revision"], started, code, getattr(exc,"retry_after",0))
        raise
    else:
        if queried:
            checks.record(ops, checks.BOOK+name, row["revision"], started, 200)
    finally:
        profile.pop("_observed72", None)


def authorize(record,requested,key):
    if not key or not key.isascii():
        raise booksab30.Fault(401,"Key required")
    found = [k for k,secret in record["secrets"].items() if hmac.compare_digest(secret,key)]
    if len(found)!=1 or requested and found[0]!=requested:
        raise booksab30.Fault(401,"Invalid key")
    return found[0]


def client_profile(ops,record,client):
    if client not in CLIENTS or not record["profiles"].get(client,{}).get("enabled"):
        raise booksab30.Fault(403,"Disabled client")
    cfg = validate(client,record["profiles"][client])
    upstream,fetch,identity = source(ops,cfg["interval"])
    url = endpoint(client)
    p = dict(cfg,client=client,base_url=url,origin=url,live=cfg["live"] and live_allowed(),
             scope=digest([identity,client,cfg,record["secrets"][client]]),
             staging=os.getenv("BA_BOOK30_STAGING","/ssd_downloads/complete/tidarr"))
    if client=="listenarr":
        p["legacy_url"]="http://listenarr-tidarr:8080"
    return p,upstream,fetch


def parse_request(target,headers):
    url = urlsplit(target)
    if (url.scheme or url.netloc or url.fragment or not target.startswith("/") or target.startswith("//")
            or len(target)>16384 or "%" in url.path):
        raise ValueError("Invalid path")
    path = url.path.strip("/")
    parts = path.split("/")
    requested = parts.pop(0) if parts[0] in CLIENTS else ""
    route = "/".join(parts)
    params = parse_qsl(url.query,keep_blank_values=True,errors="strict",max_num_fields=64)
    if len(dict(params)) != len(params):
        raise ValueError("Duplicate parameter")
    params = dict(params)
    key = params.pop("apikey","")
    if headers.get("X-Api-Key"):
        if key and key != headers["X-Api-Key"]:
            raise ValueError("Conflicting keys")
        key = headers["X-Api-Key"]
    return requested,route,params,key


def dispatch(ops,method,target,headers,body,gate):
    name,route,params,key = parse_request(target,headers)
    content_type=headers.get("Content-Type","")
    if (method=="POST" and name=="readmeabook" and not params and not key and route in ("api","sab/api")):
        params,body,content_type=booksab30.normalize_upload(content_type,body)
        key=params.pop("apikey","")
    record = ops.get(PROFILE,IDLE)
    descriptor = re.fullmatch(r"nzb/([a-f0-9]{64})\.nzb",route)
    if not (descriptor and name and not key):
        name = authorize(record,name,key)
    p,provider,fetch = client_profile(ops,record,name)
    root = folder(ops)
    if method=="GET" and descriptor and not params:
        release = resolve(root,p,descriptor[1])
        return booksab30.nzb(descriptor[1],release[2]), "application/x-nzb"
    legacy = re.fullmatch(r"grab/([a-f0-9]{32})\.nzb",route)
    if method=="GET" and legacy and not params and name=="listenarr":
        return booksab30.legacy_nzb(root,legacy[1]),"application/x-nzb"
    if route not in ("api","sab/api") or ("t" in params)==("mode" in params):
        raise ValueError("API operation required")
    if (name=="readmeabook" and method=="GET" and route=="api" and params.get("t")=="get"
            and set(params)=={"t","id"} and re.fullmatch(r"[a-f0-9]{64}",params["id"])):
        release=resolve(root,p,params["id"])
        return booksab30.nzb(params["id"],release[2]), "application/x-nzb"
    if "t" in params:
        if route!="api" or method!="GET":
            raise ValueError("Invalid search")
        if name=="listenarr" and params["t"]!="caps" and any(params.get(k) for k in ("q","author","title")):
            p["library"]=library()
        with search_observation(ops,record,name,p):
            return bookindex30.respond(params,p,fetch,lambda rel,qty:remember(root,p,rel,qty)), "application/xml; charset=utf-8"
    if (method=="POST") != (params["mode"]=="addfile"):
        raise ValueError("Invalid submission method")
    if gate is not None and p["live"]:
        p["gate_status"]=gate.status
    answer = booksab30.handle(params,body,content_type,p,root,
                              provider,lambda token:resolve(root,p,token))
    return json.dumps(answer,allow_nan=False).encode(), "application/json"


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(35)

    def serve_api(self):
        retry = None
        try:
            if self.headers.get("Transfer-Encoding") or any(len(self.headers.get_all(k) or [])>1
                    for k in ("Content-Length","Content-Type","X-Api-Key")):
                raise ValueError("Headers")
            n=int(self.headers.get("Content-Length","0"))
            if not 0<=n<=8*1024*1024 or (self.command=="POST")!=bool(n):
                raise ValueError("Length")
            body=self.rfile.read(n) if n else b""
            if len(body)!=n:
                raise ValueError("Truncated")
            data,kind=dispatch(self.server.ops,self.command,self.path,self.headers,body,self.server.gate)
            status=200
        except Exception as exc:
            status=exc.status if isinstance(exc,(RateLimit,booksab30.Fault)) else (
                400 if isinstance(exc,ValueError) else 503)
            if isinstance(exc,RateLimit):
                retry=exc.retry_after
            kind="application/json"
            data=b'{"status":false,"error":"Books & Audio request rejected"}'
        self.send_response(status)
        self.send_header("Content-Type",kind)
        self.send_header("Content-Length",str(len(data)))
        if kind=="application/x-nzb":
            self.send_header("Content-Disposition",'attachment; filename="spoken.nzb"')
        if retry:
            self.send_header("Retry-After",str(retry))
        self.send_header("Cache-Control","no-store")
        self.end_headers()
        self.wfile.write(data)

    do_GET=do_POST=serve_api


class LimitedServer(ThreadingHTTPServer):
    slots=threading.BoundedSemaphore(6)

    def process_request(self,request,address):
        if not self.slots.acquire(False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request,address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self,*args):
        try:
            super().process_request_thread(*args)
        finally:
            self.slots.release()

    def handle_error(self,*args):
        pass


def healthy(ops,pid):
    beat=ops.get(BEAT,{})
    return bool(pid and beat.get("pid")==pid and 0<=ops.clock()-beat.get("at",0)<90 and beat.get("ok"))


def bindings():
    import ipaddress
    result={"127.0.0.1"}
    for host in os.environ.get("BA_BOOK30_BIND","").split(","):
        if not host:
            continue
        addresses={ipaddress.IPv4Address(x[4][0]) for x in socket.getaddrinfo(host,None,socket.AF_INET)}
        if not addresses or any(not ip.is_private or ip.is_loopback or ip.is_link_local
                                or ip.is_multicast or ip.is_unspecified for ip in addresses):
            raise ValueError("Bitte nur interne Docker-Netze anbinden.")
        result.update(map(str,addresses))
    return result


def supervise():
    from lidarr29_engine.gate167 import Gate
    ops=Operations()
    root=folder(ops)
    booksab30.import_legacy(root)
    gate=Gate(root,workers=1)
    stop=threading.Event()
    for sig in (signal.SIGTERM,signal.SIGINT):
        signal.signal(sig,lambda *_:stop.set())
    servers=[]
    threads=[]
    try:
        for host in sorted(bindings()):
            web=LimitedServer((host,PORT),Handler)
            web.ops=ops
            web.gate=gate
            worker=threading.Thread(target=web.serve_forever,daemon=True)
            servers.append(web)
            threads.append(worker)
            worker.start()
        while not stop.is_set():
            if not all(t.is_alive() for t in threads):
                raise RuntimeError("Listener ausgefallen.")
            ops.put(BEAT,dict(pid=os.getpid(),at=ops.clock(),ok=True))
            stop.wait(25)
    finally:
        for web in servers:
            web.shutdown()
            web.server_close()
        gate.close()


if __name__=="__main__":
    os.umask(0o077)
    supervise()
