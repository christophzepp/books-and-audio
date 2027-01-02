"""Private, authenticated web shell for queued sync administration.

Only AdminStore submits commands. This service never opens the synchronization
SQLite database, edits connection credentials itself, or calls media services.
"""
import argparse
import admin_account24
import base64
import collections
import hashlib
import hmac
import http.cookies
import http.server
import json
import os
from pathlib import Path
import re
import secrets
import signal
import socketserver
import stat
import threading
import time
from urllib.parse import urlsplit

BODY_LIMIT = 64 * 1024
SESSION_SECONDS = 8 * 3600
CSRF_SECONDS = 15 * 60
COOKIE = "sync_admin"
CSRF_COOKIE = "sync_admin_csrf"
UUID_RE = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\Z")
from admin_store import KINDS
CSP = "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; media-src 'self'; frame-src https://www.youtube-nocookie.com; font-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'; object-src 'none'"


class WebError(Exception):
    def __init__(self, code, message):
        self.code, self.message = code, message
        super().__init__(message)


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


def parse_json(raw):
    def pairs(items):
        value = {}
        for key, item in items:
            if key in value:
                raise ValueError()
            value[key] = item
        return value
    try:
        value = json.loads(raw, object_pairs_hook=pairs, parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
        if not isinstance(value, dict):
            raise ValueError()
        return value
    except (ValueError, TypeError, UnicodeError):
        raise WebError(400, "Die Anfrage ist ungültig.") from None


def atomic_private(path, raw):
    temporary = path.with_name("." + path.name + "." + secrets.token_hex(12))
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(raw)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
        fsync_dir(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def fsync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def private_read(path, limit):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.geteuid() or not 0 < info.st_size <= limit:
            raise ValueError("private file permissions")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            raw = stream.read(limit + 1)
        if len(raw) != info.st_size:
            raise ValueError("private file changed")
        return raw
    finally:
        os.close(fd)


class Auth:
    seconds25=SESSION_SECONDS
    def __init__(self, root, clock=time.time):
        self.directory = Path(root) / "web-auth"
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = self.directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.geteuid():
            raise ValueError("private auth directory required")
        fsync_dir(self.directory.parent)
        self.credentials = self.directory / "credentials.json"
        self.setup_file = self.directory / "setup-token"
        self.lock = threading.RLock()
        self.clock = clock
        self.sessions, self.preauth, self.attempts = {}, {}, {}
        self.record = None
        if self.credentials.exists():
            self.record = parse_json(private_read(self.credentials, 4096))
            if not admin_account24.valid(self.record) or self.record["version"] != 1 or not isinstance(self.record["username"], str) or not re.fullmatch(r"[0-9a-f]{128}", self.record["hash"]) or len(base64.b64decode(self.record["salt"], validate=True)) != 16:
                raise ValueError("invalid auth record")
            self.setup_file.unlink(missing_ok=True)
            fsync_dir(self.directory)
        elif not self.setup_file.exists():
            atomic_private(self.setup_file, (secrets.token_urlsafe(32) + "\n").encode())
        if not self.record:
            token = private_read(self.setup_file, 256).decode().strip()
            if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
                raise ValueError("invalid bootstrap token")
            bootstrap=os.environ.get('BA_BOOTSTRAP_PASSWORD_FILE')
            if bootstrap:
                # Only first start. Never log the supplied secret, create a browser
                # session or replace an existing password on subsequent restarts.
                password=private_read(Path(bootstrap),4096).decode().rstrip('\r\n')
                self.setup(dict(token=token,username=os.getenv('BA_BOOTSTRAP_USERNAME'),
                                password=password,confirmation=password),'bootstrap',None)
                self.sessions.clear()
        self.dummy_salt = secrets.token_bytes(16)

    @property
    def initialized(self):
        return self.record is not None

    @staticmethod
    def password_hash(password, salt):
        return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=32768, r=8, p=1, maxmem=128 * 1024**2, dklen=64).hex()

    def prune(self):
        now = self.clock()
        self.sessions = {k: v for k, v in self.sessions.items() if v["expires"] > now}
        self.preauth = {k: expiry for k, expiry in self.preauth.items() if expiry > now}
        self.attempts = {key: [t for t in times if t > now - 600] for key, times in self.attempts.items() if any(t > now - 600 for t in times)}

    def nonce(self):
        with self.lock:
            self.prune()
            if len(self.preauth) >= 2048:
                del self.preauth[min(self.preauth, key=self.preauth.get)]
            token = secrets.token_urlsafe(32)
            self.preauth[token] = self.clock() + CSRF_SECONDS
            return token

    def session(self, token):
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            return None
        with self.lock:
            self.prune()
            return self.sessions.get(hashlib.sha256(token.encode()).hexdigest())

    def check_csrf(self, session, cookie, header):
        if not isinstance(cookie, str) or not isinstance(header, str) or not hmac.compare_digest(cookie, header):
            raise WebError(403, "Die Sicherheitsprüfung ist fehlgeschlagen. Bitte lade die Seite neu.")
        with self.lock:
            self.prune()
            expected = session["csrf"] if session else cookie if cookie in self.preauth else None
            if not expected or not hmac.compare_digest(expected, header):
                raise WebError(403, "Die Sicherheitsprüfung ist abgelaufen. Bitte lade die Seite neu.")

    def limit(self, client):
        self.prune()
        attempts = self.attempts.setdefault(client, [])
        if len(attempts) >= 5:
            raise WebError(429, "Zu viele Anmeldeversuche. Bitte warte zehn Minuten.")
        attempts.append(self.clock())

    def new_session(self, nonce):
        self.preauth.pop(nonce, None)
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        self.sessions[hashlib.sha256(token.encode()).hexdigest()] = {"csrf": csrf, "expires": self.clock() + self.seconds25}
        return token, csrf

    def setup(self, payload, client, nonce):
        with self.lock:
            self.limit(client)
            if self.initialized:
                raise WebError(409, "Die Einrichtung ist bereits abgeschlossen.")
            if set(payload) != {"token", "username", "password", "confirmation"}:
                raise WebError(400, "Bitte fülle alle Felder aus.")
            token = private_read(self.setup_file, 256).decode().strip()
            if not isinstance(payload["token"], str) or not hmac.compare_digest(payload["token"], token):
                raise WebError(401, "Der Einrichtungscode ist ungültig.")
            username, password = payload["username"], payload["password"]
            if not isinstance(username, str) or not 3 <= len(username.strip()) <= 80 or any(ord(c) < 32 for c in username):
                raise WebError(400, "Der Benutzername muss 3 bis 80 Zeichen lang sein.")
            if not isinstance(password, str) or not 12 <= len(password) <= 1024 or password != payload["confirmation"]:
                raise WebError(400, "Das Passwort muss mindestens 12 Zeichen lang sein; beide Eingaben müssen übereinstimmen.")
            salt = secrets.token_bytes(16)
            record = {"version": 1, "username": username.strip().casefold(), "salt": base64.b64encode(salt).decode(), "hash": self.password_hash(password, salt)}
            atomic_private(self.credentials, json_bytes(record) + b"\n")
            self.record = record
            self.setup_file.unlink(missing_ok=True)
            fsync_dir(self.directory)
            self.attempts.pop(client, None)
            return self.new_session(nonce)

    def login(self, payload, client, nonce):
        with self.lock:
            self.limit(client)
            username, password = payload.get("username"), payload.get("password")
            if set(payload) not in ({"username", "password"},{"username","password","code"}) or not isinstance(username, str) or not isinstance(password, str) or len(username) > 80 or not 1 <= len(password) <= 1024:
                raise WebError(401, "Benutzername oder Passwort ist falsch.")
            salt = base64.b64decode(self.record["salt"]) if self.record else self.dummy_salt
            actual = self.password_hash(password, salt)
            correct = bool(self.record and hmac.compare_digest(actual, self.record["hash"]) and hmac.compare_digest(username.strip().casefold().encode(), self.record["username"].encode()))
            if not correct or not admin_account24.check(self,payload.get("code")):
                raise WebError(401, "Benutzername, Passwort oder zweiter Faktor ist falsch.")
            self.attempts.pop(client, None)
            return self.new_session(nonce)

    def logout(self, token):
        with self.lock:
            self.sessions.pop(hashlib.sha256(token.encode()).hexdigest(), None)


def allowed_hosts(value):
    hosts = set()
    for item in value.split(","):
        item = item.strip().lower()
        parsed = urlsplit("http://" + item)
        if not item or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment or not parsed.hostname:
            raise ValueError("invalid allowed host")
        hosts.add((parsed.hostname, parsed.port))
    return hosts


class AdminHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "SyncAdmin"
    sys_version = ""

    def setup(self):
        super().setup()
        self.connection.settimeout(20)

    def log_message(self, *_):
        pass  # URLs, headers, bodies and credentials must not enter HTTP logs.

    def host(self):
        headers = self.headers.get_all("Host", [])
        if len(headers) != 1 or not re.fullmatch(r"[A-Za-z0-9.\-:\[\]]+", headers[0]):
            raise WebError(403, "Dieser Servername ist nicht freigegeben.")
        parsed = urlsplit("http://" + headers[0])
        try:
            host, port = parsed.hostname, parsed.port
        except ValueError:
            raise WebError(403, "Dieser Servername ist nicht freigegeben.") from None
        if not any(host == item[0] and (item[1] is None or port == item[1]) for item in self.server.allowed):
            raise WebError(403, "Dieser Servername ist nicht freigegeben.")
        return headers[0]

    def origin(self, host):
        origins = self.headers.get_all("Origin", [])
        expected = ("https://" if self.server.cookie_secure else "http://") + host
        if len(origins) != 1 or not hmac.compare_digest(origins[0].encode(), expected.encode()):
            raise WebError(403, "Die Anfrage muss von dieser Verwaltungsseite kommen.")
        if self.headers.get("Sec-Fetch-Site") not in {None, "same-origin"}:
            raise WebError(403, "Eine fremde Seite darf keine Änderungen auslösen.")

    def cookies(self):
        headers = self.headers.get_all("Cookie", [])
        if len(headers) > 1:
            raise WebError(400, "Ungültige Sitzung.")
        result = http.cookies.SimpleCookie()
        try:
            result.load(headers[0] if headers else "")
        except http.cookies.CookieError:
            raise WebError(400, "Ungültige Sitzung.") from None
        return {key: item.value for key, item in result.items()}

    def set_cookie(self, name, value, *, http_only=False, clear=False, max_age=None):
        cookie = name + "=" + value + "; Path=/; SameSite=Strict; Max-Age=" + ("0" if clear else str(max_age if max_age is not None else SESSION_SECONDS if name == COOKIE else CSRF_SECONDS))
        if http_only:
            cookie += "; HttpOnly"
        if self.server.cookie_secure:
            cookie += "; Secure"
        return cookie

    def respond(self, code, value, *, content_type="application/json; charset=utf-8", cookies=(),etag=None):
        raw = value if isinstance(value, bytes) else json_bytes(value)
        self.send_response(code)
        for key, header in (("Content-Type", content_type), ("Content-Length", str(len(raw))), ("Cache-Control", "no-store"), ("Content-Security-Policy", CSP), ("X-Content-Type-Options", "nosniff"), ("X-Frame-Options", "DENY"), ("Referrer-Policy", "no-referrer"), ("Permissions-Policy", "camera=(), microphone=(), geolocation=()"), ("Connection", "close")):
            self.send_header(key, header)
        if etag:
            self.send_header("ETag",etag)
        for cookie in cookies:
            self.send_header("Set-Cookie", cookie)
        if code == 429:
            self.send_header("Retry-After", "600")
        self.end_headers()
        if self.command!="HEAD": self.wfile.write(raw)
        self.close_connection = True

    def body(self):
        lengths = self.headers.get_all("Content-Length", [])
        if self.headers.get("Transfer-Encoding") or len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,8}", lengths[0]) or not 0 < int(lengths[0]) <= BODY_LIMIT:
            raise WebError(413, "Die Anfrage ist zu groß oder unvollständig.")
        if self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower() != "application/json":
            raise WebError(415, "Es werden nur JSON-Anfragen akzeptiert.")
        raw = self.rfile.read(int(lengths[0]))
        if len(raw) != int(lengths[0]):
            raise WebError(400, "Die Anfrage ist unvollständig.")
        return parse_json(raw)

    def require_session(self, session):
        if not session:
            raise WebError(401, "Bitte melde dich an.")

    def handle_api(self):
        if getattr(self.server,'webhook_only25',False) is True and self.path!='/api/music/webhook':
            raise WebError(404,'Nur für Musik-Webhooks.')
        import identity25
        host = self.host()
        parsed = urlsplit(self.path)
        ops=getattr(self.server,"operations",None)
        cfg25=identity25.read(ops)
        self.server.auth.seconds25=cfg25["minutes"]*60
        self.addr25,self.trusted25=identity25.peer(self,cfg25)
        if self.command=="GET" and parsed.path in ("/tidal31/callback","/youtube32/callback","/deezer33/callback") and not parsed.scheme and not parsed.netloc:
            return self.respond(200,b'<!DOCTYPE html><html lang="de"><meta charset="utf-8"><meta name="referrer" content="no-referrer"><title>Books &amp; Audio</title><script src="/catalogue33.js" defer></script><body>Bitte die vollst&auml;ndige Adresse dieses Fensters in Books &amp; Audio unter Musik und Katalogzug&auml;nge einf&uuml;gen. Die Adresse nicht weitergeben. Danach dieses Fenster schlie&szlig;en.</body></html>',content_type="text/html; charset=utf-8")
        if self.command=="GET" and parsed.path==identity25.CALLBACK and not parsed.scheme and not parsed.netloc:
            return self.respond(200,b'<!DOCTYPE html><html lang="de"><meta charset="utf-8"><title>Anmeldung</title><script src="/callback25.js" defer></script><body>Anmeldung wird gepr&uuml;ft.</body></html>',content_type="text/html; charset=utf-8")
        base=os.getenv("BA_HEALTH_BASE_PATH",os.getenv("BASE_PATH","")).rstrip("/")
        if base and self.command=="GET" and self.path in {base+"/health"+s for s in ("","/ready","/detailed")}:
            parsed=urlsplit(self.path[len(base):])
        if self.command=="GET" and self.path=="/api/v1/system/health":
            import health24
            return self.respond(*health24.report(ops)) if ops else self.respond(200,{"status":"ready"})
        if (not parsed.scheme and not parsed.netloc and not parsed.fragment and '%' not in parsed.path
                and parsed.path.startswith(('/api/v1/','/api/v2/stats'))):
            import media_api24
            return media_api24.handle(self,parsed)
        delivery_route = self.command == "GET" and parsed.path in {"/api/podcast-delivery", "/api/podcast-delivery/search", "/api/podcast-delivery/open"}
        if parsed.scheme or parsed.netloc or parsed.fragment or "%" in parsed.path or (parsed.query and not delivery_route):
            raise WebError(404, "Die Seite wurde nicht gefunden.")
        path = parsed.path
        if ops and path in ("/api/import-decision/ntfy","/api/import-decision/discord"):
            if self.command!="POST":
                raise WebError(405,"Nur POST erlaubt.")
            import direct25
            return direct25.receive(self,path.split("/")[-1],host)
        if self.command == "GET" and path == "/health":
            return self.respond(200, {"ok": True})
        if self.command=="GET" and path in ("/health/ready","/health/detailed"):
            import media_api24,health24
            ops=getattr(self.server,'operations',None)
            if not ops:
                raise WebError(503,'Modulbetrieb deaktiviert.')
            if path=="/health/detailed":
                media_api24.authorize(self,ops)
            return self.respond(*health24.report(ops,path=="/health/detailed"))
        cookies = self.cookies()
        token = cookies.get(COOKIE, "")
        session = self.server.auth.session(token)
        local32 = identity25.loopback_enabled(cfg25,self)
        if session and session.get("loopback32") and (
                not local32 or host.lower() != session["loopback32"]):
            raise WebError(403, "Diese Sitzung ist an den lokalen Anschluss gebunden.")
        exclusive = cfg25["only"] or local32
        if path=="/api/integrity" and self.command=="GET":
            import versions25
            self.require_session(session)
            try:result=versions25.check()
            except (OSError,ValueError,TypeError):
                raise WebError(409,"Prüfliste oder Programmdateien nicht lesbar. Bitte das vollständige Paket prüfen.") from None
            return self.respond(200,result)
        if ops and path=="/api/activity25/events" and self.command=="GET":
            import activity25
            self.require_session(session)
            if self.headers.get("Origin"): self.origin(host)
            if self.headers.get("Sec-Fetch-Site") not in (None,"same-origin"):
                raise WebError(403,"Ungültige Herkunft.")
            return activity25.stream(self,session,token)
        if ops and path=="/media" and self.command in ("GET","POST"):
            import forms25
            self.policy25=dict(cfg25,only=exclusive)
            return forms25.render(self,session,cookies)
        if self.command == "GET" and path == "/api/session":
            nonce = session["csrf"] if session else self.server.auth.nonce()
            result = {"initialized": self.server.auth.initialized, "authenticated": bool(session)}
            if result["initialized"] and ops:
                options=identity25.offers(cfg25,self)
                if options: result["providers"]=options
                if exclusive: result["exclusive"]=True
                if session and cfg25["banner"]: result["support"]=True
            if session:
                result["csrf"] = nonce
            return self.respond(200, result, cookies=[self.set_cookie(CSRF_COOKIE, nonce, max_age=self.server.auth.seconds25 if session else CSRF_SECONDS)])
        static = {"/": ("index.html", "text/html; charset=utf-8"), "/index.html": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript; charset=utf-8"), "/style.css": ("style.css", "text/css; charset=utf-8")}
        for name in ("connection_hub74","roles74","minusabs74","problems68","night65","audio66","attention49","pipeline46","library47","recovery50","ntfy35","catalogue33","ownmedia31","mcp31","arr31","beets31","providers31","bookgui30","lidarr29","podcast27","services26","livetv26","dav26","callback25","account25","imports25","account24","series22","music22","cleanup22","music_discovery","maintenance22","ai22","modules22",
                     "media_context22","admin_context22","context22","arr23","care23","imports23","discovery23","helpers23"):
            static["/"+name+".js"]=(name+".js","text/javascript; charset=utf-8")
        if self.command == "GET" and path in static:
            filename, content_type = static[path]
            return self.respond(200, (self.server.static / filename).read_bytes(), content_type=content_type)
        if self.command == "GET":
            self.require_session(session)
            if path == "/api/book-sources30":
                if not ops:
                    raise WebError(503,"Gemeinsamer Modulbetrieb ist deaktiviert.")
                import booksources30
                return self.respond(200,booksources30.state(ops))
            if path.startswith('/api/care-audio/'):
                import care24_media
                return care24_media.stream(self, path, getattr(self.server, 'operations', None))
            if path == "/api/modules" or re.fullmatch(r"/api/modules/[a-f0-9]{32,64}",path):
                ops=getattr(self.server,"operations",None)
                if ops is None:
                    raise WebError(503,"Gemeinsamer Modulbetrieb ist deaktiviert.")
                if path!="/api/modules":
                    return self.respond(200,ops.poll(path.split("/")[-1]))
                with ops.transaction(False) as c:
                    notices=[dict(r) for r in c.execute("SELECT stamp,level,message FROM notices ORDER BY seq DESC LIMIT 40")]
                    errors=[dict(r) for r in c.execute("SELECT channel,state,stamp FROM deliveries WHERE state!='sent' ORDER BY seq DESC LIMIT 10")]
                import overview70
                for error in errors:
                    error["channel"]=overview70.channel_label(error["channel"])
                overview=overview70.dashboard(overview70.status(ops))
                return self.respond(200,{"timeline":overview if overview["host"] else ops.get("timeline",{}),
                                         "overview70":overview,"events":ops.journal(), "notices":notices,
                                         "errors":errors,"processes":ops.get("processes",{})})
            if delivery_route:
                import admin_delivery
                if path.endswith("/open"):
                    from delivery_monitor import report
                    match = re.fullmatch(r"offset=([0-9]{1,7})", parsed.query) if parsed.query else None
                    if parsed.query and (not match or int(match[1]) > 1_000_000):
                        raise WebError(400, "Ungültige Seitenauswahl.")
                    return self.respond(200, report(self.server.store, int(match[1]) if match else 0))
                search = path.endswith("/search")
                try:
                    args = admin_delivery.parameters(parsed.query, search=search)
                except ValueError:
                    raise WebError(400, "Ungültige Anfrage zur Podcast-Zustellung.") from None
                return self.respond(200, admin_delivery.report(self.server.store, args, search=search))
            getters = {"/api/status": self.server.store.status, "/api/connections": self.server.store.list_connections, "/api/folders": self.server.store.list_folders, "/api/events": self.server.store.events}
            activity = re.fullmatch(r"/api/media-activity/(1|7)(?:/([0-9]{1,11})-([1-9][0-9]{0,17}))?", path)
            if activity:
                from media_activity import Journal
                before = (int(activity[2]), int(activity[3])) if activity[2] else None
                return self.respond(200, Journal(self.server.store.control).report(int(activity[1]), before))
            if path in getters:
                return self.respond(200, getters[path]())
            match = re.fullmatch(r"/api/commands/([0-9a-f-]+)", path)
            if match and UUID_RE.fullmatch(match[1]):
                value = self.server.store.command(match[1])
                if value is None:
                    raise WebError(404, "Der Auftrag wurde nicht gefunden.")
                return self.respond(200, value)
            raise WebError(404, "Die Seite wurde nicht gefunden.")
        if self.command != "POST":
            raise WebError(405, "Diese Anfrageart ist nicht erlaubt.")
        if path.startswith('/api/media-events/'):
            import arr_archive24
            return arr_archive24.receive(self,path)
        if path=="/api/music/webhook" and self.command=="POST":
            key_file=os.environ.get("MUSIC_WEBHOOK_KEY_FILE")
            if not key_file or not getattr(self.server,"operations",None) or self.headers.get("Origin"):
                raise WebError(403,"Webhook deaktiviert.")
            key=private_read(Path(key_file),4096).strip()
            supplied=self.headers.get_all("Authorization",[])
            if len(key)<32 or len(supplied)!=1 or not hmac.compare_digest(supplied[0].encode(),b"Bearer "+key):
                raise WebError(403,"Zugang abgelehnt.")
            data=self.body()
            if data.get("eventType")=="Test":
                return self.respond(200,{"ok":True})
            from operations22 import digest
            failure=str(data.get("eventType","")).lower() in ("importfailure","importfailed")
            job=self.server.operations.submit("music22","webhook",data,None if failure else digest(["lidarr",data]))
            return self.respond(202,{"id":job})
        self.origin(host)
        csrf_headers = self.headers.get_all("X-CSRF-Token", [])
        self.server.auth.check_csrf(session, cookies.get(CSRF_COOKIE), csrf_headers[0] if len(csrf_headers) == 1 else None)
        payload = self.body()
        if ops and path in ("/api/identity/start","/api/identity/finish","/api/identity/link"):
            return identity25.dispatch(self,path,payload,session)
        if path in {"/api/setup", "/api/login"}:
            if exclusive and path=="/api/login": raise WebError(403,"Bitte den freigegebenen Anmeldeweg verwenden.")
            method = self.server.auth.setup if path == "/api/setup" else self.server.auth.login
            try:
                token, csrf = method(payload, self.addr25, cookies.get(CSRF_COOKIE))
            except WebError as err:
                if err.code==401:
                    print(f"WEBUI LOGIN FAILED ip={self.addr25}",flush=True)
                raise
            seconds=self.server.auth.seconds25
            return self.respond(200, {"ok": True}, cookies=[self.set_cookie(COOKIE,token,http_only=True,max_age=seconds),self.set_cookie(CSRF_COOKIE,csrf,max_age=seconds)])
        self.require_session(session)
        hub = re.fullmatch(r"/api/(connections74|minusabs74)/([a-z]{3,16})", path)
        if hub:
            if not ops:
                raise WebError(503, "Bitte den gemeinsamen Books & Audio-Stack verwenden.")
            import connection_hub74, minusabs74
            try:
                if hub[1] == "minusabs74":
                    if hub[2] not in ("state","test","preview","apply","refresh","sync"):
                        raise WebError(404, "Unbekannte Aktion.")
                    result = minusabs74.handle(hub[2], payload, self.server.store)
                else:
                    result = connection_hub74.handle(hub[2], payload, self.server.store, ops)
            except minusabs74.Notice as exc:
                raise WebError(409, str(exc)) from None
            except ValueError:
                raise WebError(409, "Auswahl, Freigabe und Profilstand prüfen. Bitte die Verbindungen neu laden.") from None
            return self.respond(200, result)
        companion = re.fullmatch(r"/api/podcast27/(state|test|save|disable|preview|approve|refresh)",path)
        if companion:
            if not ops:
                raise WebError(503, "Bitte den gemeinsamen Books & Audio-Stack verwenden.")
            import podcast27
            try:
                result = podcast27.handle(companion[1],payload,self.server.store)
            except ValueError as exc:
                raise WebError(409,str(exc)) from None
            return self.respond(200,result)
        service = re.fullmatch(r"/api/(tracking26|cardcal26|dav26|livetv26|lidarr29|book-sources30)/([a-z][a-z0-9_-]{0,40})", path)
        if service:
            if not ops:
                raise WebError(503, "Für diesen Dienst ist der gemeinsame Books & Audio-Prozess erforderlich.")
            name, action = service.groups()
            try:
                if name == "tracking26":
                    import tracking26
                    result = tracking26.handle(action, payload, ops, self.server.store)
                elif name == "book-sources30":
                    import booksources30
                    result = booksources30.handle(action, payload, ops)
                elif name == "lidarr29":
                    import lidarr29
                    result = lidarr29.handle(action, payload, ops)
                elif name == "cardcal26":
                    import cardcal26
                    result = cardcal26.handle(action, payload, ops)
                elif name == "dav26":
                    import dav26
                    result = dav26.handle(action, payload, ops)
                else:
                    import livetv26
                    result = livetv26.handle(action, payload, ops)
            except ValueError as exc:
                # The service entry points expose only sanitized user-facing errors.
                raise WebError(400, str(exc)) from None
            return self.respond(200, result)
        if path=="/api/activity25" and ops:
            import activity25
            try: return self.respond(200,activity25.overview(ops,payload))
            except (ValueError,TypeError):
                raise WebError(400,"Zeitraum oder Aktivitätsdaten prüfen.") from None
        if path=="/api/backup" and ops:
            import backup25
            if payload.get("action") in ("run","save"):
                admin_account24.manage(self.server.auth,session,self.addr25,{**payload,"action":"reauth25"},ops)
            try: result=backup25.handle(ops,payload)
            except (OSError,ValueError) as err:
                raise WebError(400,"Sicherungsauftrag prüfen. Die letzte erfolgreiche Sicherung bleibt erhalten.") from err
            return self.respond(200,result)
        if path=="/api/account":
            return self.respond(200,admin_account24.manage(self.server.auth,session,self.addr25,payload,
                                ops,loopback_available=identity25.isolated(self)))
        if path=="/api/modules":
            if not getattr(self.server,"operations",None):
                raise WebError(503,"Gemeinsamer Modulbetrieb ist deaktiviert.")
            if set(payload)!={"module","action","payload","id"} or payload["action"] in ("webhook","arr.hook","notification25.direct"):
                raise WebError(400,"Ungültiger Auftrag.")
            try:
                job=self.server.operations.submit(payload["module"],payload["action"],payload["payload"],payload["id"])
            except (TypeError,ValueError):
                raise WebError(409,"Auftrag ungültig, geändert oder Warteschlange voll.")
            return self.respond(202,{"id":job})
        if path in {"/api/podcast-delivery/alias/preview", "/api/podcast-delivery/alias/approve"}:
            from admin_delivery import alias_review
            try:
                result = alias_review(self.server.store, payload, apply=path.endswith("/approve"))
            except ValueError:
                raise WebError(400, "Die Anfrage zur Audio-Adresse ist ungültig.") from None
            return self.respond(200, result)
        if path == "/api/podcast-delivery/alerts":
            from delivery_monitor import configure
            try:
                result = configure(self.server.store, payload)
            except ValueError:
                raise WebError(400, "Ungültige Benachrichtigungseinstellung.") from None
            except RuntimeError:
                raise WebError(409, "Die Verbindung hat sich geändert. Bitte die Zustellungen aktualisieren.") from None
            return self.respond(200, result)
        if path == "/api/logout":
            self.server.auth.logout(token)
            return self.respond(200, {"ok": True}, cookies=[self.set_cookie(COOKIE, "", http_only=True, clear=True), self.set_cookie(CSRF_COOKIE, "", clear=True)])
        if path == "/api/commands":
            if set(payload) != {"kind", "payload"} or payload["kind"] not in KINDS or not isinstance(payload["payload"], dict):
                raise WebError(400, "Dieser Auftrag ist nicht gültig.")
            data = payload["payload"]
            if payload["kind"].startswith("bookstart."):
                from bookstart_review import valid
                if not valid(payload["kind"], data):
                    raise WebError(400, "Bitte eine gültige Ausgabe und ihren Ausgangsstand wählen.")
            if payload["kind"] == "conflict.retry":
                from structural_conflicts import valid_retry
                if not valid_retry(data):
                    raise WebError(400, "Bitte einen gültigen Konflikt auswählen.")
            if payload["kind"] == "library.preview_missing" and (set(data)!={"media"} or data["media"] not in ("audio","ebook")):
                raise WebError(400, "Bitte eine Buchbibliothek auswählen.")
            if payload["kind"] == "library.retire_missing":
                selected = data.get("selected")
                if (set(data)!={"review_id","selected","confirm"} or data["confirm"] is not True
                        or not isinstance(data["review_id"],str) or not UUID_RE.fullmatch(data["review_id"])
                        or not isinstance(selected,list) or not 1<=len(selected)<=1000
                        or any(not isinstance(key,str) or not re.fullmatch("[a-f0-9]{32}",key) for key in selected)
                        or len(set(selected))!=len(selected)):
                    raise WebError(400, "Bitte die geprüften Titel auswählen und die Entfernung bestätigen.")
            if payload["kind"] == "ebook.retry" and (set(data) not in (set(), {"file_id"})
                    or "file_id" in data and (type(data["file_id"]) is not int or data["file_id"] <= 0)):
                raise WebError(400, "Bitte eine gültige E-Book-Datei auswählen.")
            if payload["kind"] == "events.clear" and (set(data) != {"confirm"} or data["confirm"] is not True):
                raise WebError(400, "Bitte bestätige das Leeren des gesamten Protokolls.")
            if payload["kind"].startswith(("connection.", "folder.", "provider.")) and (type(data.get("expected_revision")) is not int or data["expected_revision"] < 0):
                raise WebError(400, "Der Verbindungsstand fehlt. Bitte aktualisiere die Seite.")
            if payload["kind"] in {"episode.approve", "episode.status_apply", "review.approve"} and (data.get("confirm") is not True or not isinstance(data.get("digest"), str) or not re.fullmatch(r"[0-9a-f]{64}", data["digest"]) or not isinstance(data.get("review_id"), str)):
                raise WebError(400, "Bitte bestätige genau die angezeigte Prüfung.")
            result = self.server.store.submit(payload["kind"], data)
            # No input or arbitrary store fields may be echoed by this endpoint.
            command_id = result.get("id") if isinstance(result, dict) else result
            if not isinstance(command_id, str) or not UUID_RE.fullmatch(command_id):
                raise RuntimeError("invalid queued id")
            return self.respond(202, {"id": command_id, "status": "queued"})
        raise WebError(404, "Die Seite wurde nicht gefunden.")

    def handle_request(self):
        try:
            return self.handle_api()
        except WebError as exc:
            return self.respond(exc.code, {"error": exc.message})
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception:
            # Store errors may include secrets; only its sanitized command()
            # result is allowed to expose a business error to the frontend.
            return self.respond(503, {"error": "Die Verwaltung ist gerade nicht verfügbar. Bitte versuche es erneut."})

    do_GET = do_HEAD = do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = handle_request


class LocalAdminServer(http.server.ThreadingHTTPServer):
    """A fixed loopback endpoint does not need a reverse DNS lookup to start."""

    def server_bind(self):
        if self.server_address[0] != "127.0.0.1":
            return super().server_bind()
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def main():
    parser = argparse.ArgumentParser(description="Private synchronization administration")
    parser.add_argument("--health", action="store_true")
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--set-password", action="store_true")
    parser.add_argument("--host",default=os.getenv("ADMIN_HOST","0.0.0.0"))
    parser.add_argument("--port",type=int)
    args = parser.parse_args()
    port = args.port or int(os.environ.get("ADMIN_PORT", os.getenv("PORT","8790")))
    if args.health:
        from http.client import HTTPConnection
        try:
            connection = HTTPConnection("127.0.0.1", port, timeout=5)
            connection.request("GET", "/health")
            response = connection.getresponse()
            ok = response.status == 200 and response.read(128) == b'{"ok":true}'
            connection.close()
            return 0 if ok else 1
        except Exception:
            return 1
    from admin_store import AdminStore
    root = os.environ.get("ADMIN_STATE_DIR", "/admin-state")
    auth = Auth(root)
    if args.set_password:
        import getpass
        if not auth.initialized: parser.error("Bitte zunächst die Ersteinrichtung abschließen.")
        password=getpass.getpass("Aktuelles Passwort: ")
        code=getpass.getpass("Zweiter Faktor: ") if auth.record.get("factor") else ""
        new=getpass.getpass("Neues Passwort: ")
        confirmation=getpass.getpass("Wiederholen: ")
        session=auth.session(auth.new_session(None)[0])
        admin_account24.manage(auth,session,"cli",dict(action="credentials",password=password,code=code,new=new,confirmation=confirmation))
        return 0
    server = LocalAdminServer((args.host, port), AdminHandler)
    server.auth = auth
    if os.environ.get("BA22_ROOT"):
        from operations22 import Operations
        server.operations=Operations()
    server.store = AdminStore(root, os.environ.get("ADMIN_KEY_FILE", "/config/secret.key"))
    server.static = Path(__file__).parent / "admin_static"
    server.cookie_secure = os.environ.get("ADMIN_COOKIE_SECURE", "0") == "1"
    server.allowed = allowed_hosts(os.environ.get("ADMIN_ALLOWED_HOSTS", "127.0.0.1,localhost"))
    hook=None
    hookport=int(os.getenv("MUSIC_WEBHOOK_PORT","0"))
    if hookport and hookport!=port:
        if not os.getenv("MUSIC_WEBHOOK_KEY_FILE") or not hasattr(server,"operations"):
            parser.error("Webhook-Schlüssel und Modulbetrieb erforderlich.")
        hook=LocalAdminServer((args.host,hookport),AdminHandler)
        hook.webhook_only25=True
        hook.operations,hook.auth,hook.allowed,hook.cookie_secure=server.operations,auth,server.allowed,server.cookie_secure
        threading.Thread(target=hook.serve_forever,daemon=True).start()
    def stop(*_):
        threading.Thread(target=server.shutdown, daemon=True).start()
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    from delivery_monitor import watch
    stop_monitor = threading.Event()
    monitor = threading.Thread(target=watch, args=(server.store, stop_monitor), daemon=True)
    monitor.start()
    print("Private sync administration listening", flush=True)
    try:
        server.serve_forever()
    finally:
        stop_monitor.set()
        if hook:
            hook.shutdown()
            hook.server_close()
        server.server_close()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        print("Sync administration could not start; check configured files and permissions", flush=True)
        raise SystemExit(1) from None
