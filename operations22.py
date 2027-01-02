"""NVMe-backed, bounded, authenticated module dispatch. No automatic replay of ambiguous writes."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import time
import uuid
from cryptography.fernet import Fernet

MODULES = ("series22", "music22", "maintenance22", "ai22")

# These processes have individual admission checks and state machines. They
# must never be addressable by the generic command queue.
def service_processes():
    return {
        module: label
        for flag, module, label in (
            ("BA_TRACKING", "tracking26", "Tracking"),
            ("BA_CARDCAL26", "cardcal26", "Aufgaben"),
            ("BA_DAV26", "dav26", "Kalender und Kontakte"),
            ("BA_BOOK30", "booksources30", "Buchquellen"),
            ("BA_LIDARR29", "lidarr29", "Lidarr-Quellen"),
            ("BA_LIVETV", "livetv26", "LiveTV-HD"),
        )
        if os.getenv(flag) == "1"
    }

READS = {"audio66_status","problems68_status","recognition52_status","pipeline46_status","library47_status","library47_catalog","library47_detail","library47_findings",
         "attention49_list","attention49_history","recovery50_status","ntfy35_state", "status", "overview", "list", "state", "history", "logs", "health",
         "discovery_provider31_state", "discovery_arr31_state", "cleanup_care_plus_beets25_work31_status"}
SCHEMA_DDL = """
CREATE TABLE IF NOT EXISTS jobs(
 id TEXT PRIMARY KEY, peer TEXT NOT NULL, action TEXT NOT NULL,
 fingerprint TEXT NOT NULL, payload BLOB, state TEXT NOT NULL,
 created REAL NOT NULL, updated REAL NOT NULL, lease REAL, result BLOB);
CREATE INDEX IF NOT EXISTS waiting ON jobs(peer,state,created);
CREATE TABLE IF NOT EXISTS journal(
 seq INTEGER PRIMARY KEY, created REAL NOT NULL, peer TEXT NOT NULL, job TEXT NOT NULL,
 action TEXT NOT NULL, state TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY,v BLOB);
CREATE TABLE IF NOT EXISTS media_log24(seq INTEGER PRIMARY KEY AUTOINCREMENT, payload BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS media_audit24(seq INTEGER PRIMARY KEY, payload BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS incidents(k TEXT PRIMARY KEY, active INTEGER, stamp REAL, message TEXT);
CREATE TABLE IF NOT EXISTS notices(
 seq INTEGER PRIMARY KEY, k TEXT, stamp REAL, level TEXT, message TEXT, sent INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS deliveries(
 seq INTEGER, channel TEXT, state TEXT, stamp REAL, PRIMARY KEY(seq,channel));
CREATE TABLE IF NOT EXISTS runs(
 id TEXT PRIMARY KEY, night TEXT, task TEXT, state TEXT, stamp REAL, reason TEXT, token TEXT);
CREATE TABLE IF NOT EXISTS comparisons(
 night TEXT, task TEXT, plan TEXT, verdict TEXT, observed TEXT, stamp REAL,
 PRIMARY KEY(night,task,plan));
"""
SCHEMA = SCHEMA_DDL + "PRAGMA user_version=1;\n"


def sqlite_busy(exc):
    """Only contention with another SQLite connection, including extended BUSY codes."""
    if not isinstance(exc, sqlite3.OperationalError):
        return False
    code = getattr(exc, "sqlite_errorcode", None)
    if code is None:
        return exc.args == ("database is locked",)
    return (code & 0xff) == sqlite3.SQLITE_BUSY


def dump(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def digest(obj):
    return hashlib.sha256(dump(obj)).hexdigest()


def notice_floor(con, decode):
    """Include pre-upgrade watch cursors, even if all old notices have been pruned."""
    high = con.execute("SELECT COALESCE(MAX(seq),0) FROM notices").fetchone()[0]
    saved = con.execute("SELECT v FROM kv WHERE k='notices73.high'").fetchone()
    if saved:
        return max(high, decode(saved[0]))
    for row in con.execute("SELECT v FROM kv WHERE k LIKE ?",("ntfy35.source.%",)):
        state = decode(row[0])
        if isinstance(state,dict) and type(state.get("seq")) is int:
            high = max(high,state["seq"])
    targets = con.execute("SELECT v FROM kv WHERE k='reports70.targets'").fetchone()
    if targets:
        for meta in decode(targets[0]).values():
            high = max(high,meta.get("seq",0))
    return high


class Operations:
    def __init__(self, root=None, key=None, clock=time.time, *, busy_timeout=12, stop=None):
        self.root = Path(root or os.environ.get("BA22_ROOT", "/admin-state/automation22"))
        self.clock = clock
        self.busy_timeout = busy_timeout
        self.stop = stop
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.db = self.root / "operations.sqlite"
        if self.root.is_symlink() or self.db.is_symlink():
            raise ValueError("Ungültiges Zustandsverzeichnis")
        self.cipher = Fernet(key or Path(os.environ.get("ADMIN_KEY_FILE", "/keys/secret.key")).read_bytes())
        import postgres25
        import pgmodules31
        marker=self.root/postgres25.MARKER
        if pgmodules31.active(self.root/'music.sqlite') and not marker.exists():
            raise ValueError('Zentrale PostgreSQL-Zuordnung fehlt.')
        self.pg_id=None
        if marker.is_symlink() or marker.exists() != bool(os.environ.get(postgres25.ENV)):
            raise ValueError('PostgreSQL-Zuordnung prüfen. Ein automatischer Datenbankwechsel ist gesperrt.')
        if marker.exists():
            self.pg_id=marker.read_text().strip()
            if not re.fullmatch('[a-f0-9]{64}',self.pg_id):raise ValueError('Datenbankkennung prüfen.')
            with self.transaction(False) as session:
                pgmodules31.verify_modules(self.root, session)
            return
        with self.transaction(False) as con:
            version = con.execute("PRAGMA user_version").fetchone()[0]
            if version > 1:
                raise RuntimeError("Neuere Version der Aufträge erkannt")
            con.execute("PRAGMA journal_mode=WAL")
            # Keep additive migrations, but a normal health check must not
            # acquire a write lock just to store the same schema version.
            con.executescript(SCHEMA_DDL if version else SCHEMA)

    def _begin(self, con):
        # Bound only lock acquisition. Never replay a caller's work or COMMIT.
        deadline = time.monotonic() + self.busy_timeout
        while True:
            remaining = max(0, deadline - time.monotonic())
            con.execute(f"PRAGMA busy_timeout={int(1000 * min(remaining, 0.25))}")
            try:
                con.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as exc:
                remaining = deadline - time.monotonic()
                if not sqlite_busy(exc) or remaining <= 0:
                    raise
                # Some BUSY variants return without invoking SQLite's busy handler.
                pause = min(remaining, 0.025)
                if self.stop is None:
                    time.sleep(pause)
                elif self.stop.wait(pause):
                    raise
                if time.monotonic() >= deadline:
                    raise
            else:
                con.execute("PRAGMA busy_timeout=8000")
                return

    @contextmanager
    def transaction(self, write=True):
        if self.pg_id:
            import postgres25
            with postgres25.transaction(self,write) as session:
                yield session
            return
        con = sqlite3.connect(self.db, timeout=8, isolation_level=None)
        con.row_factory = sqlite3.Row
        try:
            if write:
                self._begin(con)
            yield con
            con.commit()
        except BaseException:
            con.rollback()
            raise
        finally:
            con.close()

    def encode(self, obj):
        return self.cipher.encrypt(dump(obj))

    def decode(self, value):
        return json.loads(self.cipher.decrypt(value))

    def get(self, key, default=None, con=None):
        if con is None:
            with self.transaction(False) as c:
                return self.get(key, default, c)
        row = con.execute("SELECT v FROM kv WHERE k=?", (key,)).fetchone()
        return self.decode(row[0]) if row else default

    def put(self, key, value, con=None):
        if con is None:
            with self.transaction() as c:
                return self.put(key, value, c)
        con.execute("INSERT OR REPLACE INTO kv VALUES (?,?)", (key, self.encode(value)))

    def log(self, con, peer, job, action, state):
        if action not in READS or state in ("unknown", "error"):
            con.execute("INSERT INTO journal(created,peer,job,action,state) VALUES (?,?,?,?,?)",
                        (self.clock(), peer, job, action, state))

    def submit(self, peer, action, payload, job=None):
        job = job or uuid.uuid4().hex
        if (peer not in MODULES or not isinstance(action, str) or not re.fullmatch(r"[a-z][a-zA-Z0-9._-]{0,62}", action)
                or not isinstance(payload, dict) or not isinstance(job, str)
                or not re.fullmatch("[a-f0-9]{32,64}", job) or len(dump(payload)) > 65536):
            raise ValueError("Ungültiger Auftrag")
        now = self.clock()
        fp = digest([peer, action, payload])
        with self.transaction() as con:
            if (peer=='music22' and action=='webhook' and
                    str(payload.get('eventType','')).lower() in ('importfailure','importfailed')):
                recent=con.execute("SELECT id FROM jobs WHERE fingerprint=? AND peer=? AND action=? AND created>? ORDER BY created DESC LIMIT 1",
                                   (fp,peer,action,now-3600)).fetchone()
                if recent:
                    return recent['id']
            old = con.execute("SELECT fingerprint FROM jobs WHERE id=?", (job,)).fetchone()
            if old:
                if old[0] != fp:
                    raise ValueError("Auftragskennung bereits verwendet")
                return job
            if con.execute("SELECT COUNT(*) FROM jobs WHERE state='queued'").fetchone()[0] >= 128:
                raise ValueError("Warteschlange voll")
            con.execute("INSERT INTO jobs VALUES (?,?,?,?,?,'queued',?,?,NULL,NULL)",
                        (job, peer, action, fp, self.encode(payload), now, now))
            self.log(con, peer, job, action, "queued")
        return job

    def claim(self, peer):
        if not self.pg_id:
            # Empty polls are frequent. Recheck all candidates under the write lock below.
            with self.transaction(False) as c:
                if not c.execute("""SELECT 1 FROM jobs WHERE peer=? AND state IN ('queued','running')
                        AND (state='queued' OR lease<?) LIMIT 1""", (peer, self.clock())).fetchone():
                    return
        with self.transaction() as c:
            now = self.clock()
            for row in c.execute("SELECT * FROM jobs WHERE peer=? AND state='running' AND lease<?", (peer,now)).fetchall():
                # No retry of an interrupted command until evidence is checked.
                state = "queued" if row["action"] in READS else "unknown"
                c.execute("UPDATE jobs SET state=?,updated=?,result=NULL WHERE id=?", (state,now,row["id"]))
                self.log(c, peer, row["id"], row["action"], state)
            row = c.execute("SELECT * FROM jobs WHERE peer=? AND state='queued' ORDER BY created,rowid LIMIT 1", (peer,)).fetchone()
            if row:
                c.execute("UPDATE jobs SET state='running',updated=?,lease=? WHERE id=?", (now, now+120, row["id"]))
                self.log(c, peer, row["id"], row["action"], "running")
                return row["id"], row["action"], self.decode(row["payload"])

    def extend(self, job):
        with self.transaction() as c:
            c.execute("UPDATE jobs SET lease=? WHERE id=? AND state='running'", (self.clock()+120,job))

    def finish(self, job, result, state="done"):
        if not isinstance(result, dict) or len(dump(result)) > 4*1024*1024:
            state, result = "error", {"error":"Antwort zu groß oder ungültig. Bitte den Auftrag prüfen."}
        with self.transaction() as c:
            row = c.execute("SELECT * FROM jobs WHERE id=? AND state='running'", (job,)).fetchone()
            if row:
                c.execute("UPDATE jobs SET state=?,updated=?,payload=NULL,result=? WHERE id=?",
                          (state,self.clock(),self.encode(result),job))
                self.log(c, row["peer"], job, row["action"], state)

    def poll(self, job):
        with self.transaction(False) as c:
            row = c.execute("SELECT state,result,peer,action,updated FROM jobs WHERE id=?", (job,)).fetchone()
        if not row:
            return {"id":job, "state":"expired"}
        if row["state"]=="running" and row["result"] and row["peer"]=="music22":
            return {"id":job, "state":"running", "result":None, "draft":self.decode(row["result"]).get("draft")}
        replay = row["peer"]=="music22" and row["action"]=="discovery_plus_pow_policy_replay"
        if (replay or row["peer"]=="ai22" and row["action"]=="mcp.add") and row["state"]=="done":
            # Only the winner of the atomic claim may decrypt the new bearer token.
            # Keep the fingerprint so a duplicate submission cannot provision another account.
            with self.transaction() as c:
                claimed=c.execute("UPDATE jobs SET result=NULL WHERE id=? AND result=?",
                                  (job,row["result"])).rowcount
            if not claimed or self.clock()-row["updated"]>120:
                if replay:
                    return {"id":job,"state":"error","result":{"error":"Export abgelaufen. Bitte erneut anfordern."}}
                return {"id":job,"state":"error","result":{
                    "error":"Token bereits abgerufen oder abgelaufen. Bei Verlust den Zugang widerrufen und neu anlegen."}}
        return {"id":job, "state":row["state"], "result":self.decode(row["result"]) if row["result"] else None}

    def journal(self, peer=None, state=None, limit=80):
        with self.transaction(False) as c:
            return [dict(row) for row in c.execute("""SELECT * FROM journal
                WHERE (? IS NULL OR peer=?) AND (? IS NULL OR state=?) ORDER BY seq DESC LIMIT ?""",
                (peer,peer,state,state,min(200,limit)))]

    def prune(self):
        now = self.clock()
        with self.transaction() as c:
            # Keep fingerprints of mutating actions. Old webhook duplicates stay suppressed.
            lookup = ",".join("?" for _ in READS)
            c.execute("DELETE FROM jobs WHERE action IN (" + lookup + ") AND updated<? AND state IN ('error','done')",
                      (*sorted(READS), now-3600))
            c.execute("UPDATE jobs SET result=NULL WHERE updated<? AND result IS NOT NULL AND state='done'", (now-86400,))
            c.execute("DELETE FROM journal WHERE created<? AND state!='unknown'", (now-90*86400,))
            # Keep the high-water mark with portable backups. SQLite can reuse
            # INTEGER PRIMARY KEY after a purge. PostgreSQL has its own sequence.
            if c.execute("SELECT 1 FROM notices WHERE stamp<? AND sent=1 LIMIT 1",(now-90*86400,)).fetchone():
                self.put("notices73.high",notice_floor(c,self.decode),c)
            c.execute("DELETE FROM kv WHERE k IN (SELECT 'notify72.' || CAST(seq AS TEXT) FROM notices "
                      "WHERE stamp<? AND sent=1)", (now-90*86400,))
            c.execute("DELETE FROM notices WHERE stamp<? AND sent=1", (now-90*86400,))
            c.execute("DELETE FROM deliveries WHERE seq NOT IN (SELECT seq FROM notices)")
            accepted = self.get("ntfy73.accepted",{},c)
            if accepted:
                # Do not let housekeeping expire acceptance while an open or
                # capacity-deferred finding still needs it for reconciliation.
                book = self.get("problems68.ledger",{},c)
                waiting = book.get("backlog72",{}).get("server",{})
                for ident,stamp in list(accepted.items()):
                    rid = digest(["server",digest(["delivery",ident])])
                    row = book.get("items",{}).get(rid)
                    if rid not in waiting and (row and row["state"]=="resolved" or not row and stamp<now-90*86400):
                        del accepted[ident]
                self.put("ntfy73.accepted",accepted,c)

    def notify(self, key, message, level="info", *, event_image=None):
        now = self.clock()
        key, message = str(key)[:180], str(message)[:1400]
        if level == "recovered" and not self.pg_id:
            with self.transaction(False) as c:
                if not c.execute("SELECT 1 FROM incidents WHERE k=? AND active=1", (key,)).fetchone():
                    return
        with self.transaction() as c:
            self.notice_in(c, key, message, level, event_image=event_image)

    def retire(self, c, key, reason):
        """Keep the original notification history. Retirement is not a successful check."""
        c.execute("UPDATE incidents SET active=0,stamp=?,message=? WHERE k=? AND active=1",
                  (self.clock(),reason,key))

    def notice_in(self, c, key, message, level, *, event_image=None):
        """Record a state transition and its notice in the caller's write transaction."""
        now = self.clock()
        key, message = str(key)[:180], str(message)[:1400]
        previous = c.execute("SELECT active,message,stamp FROM incidents WHERE k=?", (key,)).fetchone()
        active = bool(previous and previous[0])
        if level in ("critical", "error"):
            if active:
                return
            active, level = True, "critical"
        elif level == "recovered":
            if not active:
                return
            active = False
        elif active or (previous and previous[1] == message and previous[2] > now-86400):
            return
        c.execute("INSERT OR REPLACE INTO incidents VALUES (?,?,?,?)",(key,int(active),now,message))
        if self.pg_id:
            c.execute("INSERT INTO notices(k,stamp,level,message) VALUES (?,?,?,?)",(key,now,level,message))
        else:
            # Existing databases need no table rewrite. All writers already
            # hold BEGIN IMMEDIATE and the cursor commits alongside its notice.
            seq = notice_floor(c,self.decode) + 1
            self.put("notices73.high",seq,c)
            c.execute("INSERT INTO notices(seq,k,stamp,level,message) VALUES (?,?,?,?,?)",
                      (seq,key,now,level,message))
        if event_image:
            from care26_events import clean
            image=clean(event_image)
            if image:
                seq=c.execute("SELECT seq FROM notices WHERE k=? AND stamp=? ORDER BY seq DESC LIMIT 1",(key,now)).fetchone()[0]
                self.put("poster26."+str(seq),image,c)
