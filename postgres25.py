"""Opt-in operations database. Based on Powarr's database.py session lifecycle
and Cleanuparr's distinct PostgreSQL migration path. No conversion on startup.
The dedicated schema is owned by a non-superuser for this installation only.
"""

import hashlib
import os
import secrets
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

TABLES = (
    "jobs",
    "journal",
    "kv",
    "media_log24",
    "media_audit24",
    "incidents",
    "notices",
    "deliveries",
    "runs",
    "comparisons",
)
SERIAL = ("journal", "notices", "media_log24")
MARKER = "operations-postgres25"
ENV = "BA_POSTGRES_DSN_FILE"


class Record(tuple):
    """Match SQLite's tuple unpacking, index and name access."""

    def __new__(cls, names, values):
        value = tuple.__new__(cls, values)
        value.fields = names
        return value

    def keys(self):
        return self.fields

    def __getitem__(self, k):
        if isinstance(k, str):
            k = self.fields.index(k)
        return tuple.__getitem__(self, k)


def record(cursor):
    names = tuple(c.name for c in cursor.description or ())
    return lambda values: Record(names, values)


class Session:
    def __init__(self, db):
        self.db = db

    def execute(self, sql, args=()):
        # Only internal SQL of operations22 and its consumers. No user-supplied SQL.
        sql = sql.strip().replace("? IS NULL", "CAST(? AS text) IS NULL").replace("?", "%s")
        sql = sql.replace("ORDER BY stamp,rowid", "ORDER BY stamp,id").replace(
            "ORDER BY created,rowid", "ORDER BY created,id"
        )
        if sql == "PRAGMA user_version":
            sql = "SELECT version FROM installation"
        if sql.startswith("INSERT OR IGNORE INTO "):
            sql = sql.replace("INSERT OR IGNORE", "INSERT", 1) + " ON CONFLICT DO NOTHING"
        if sql.startswith("INSERT OR REPLACE INTO "):
            key = sql.split()[4]
            keys = {
                "kv": "v=excluded.v",
                "incidents": "active=excluded.active,stamp=excluded.stamp,message=excluded.message",
            }
            sql = sql.replace("INSERT OR REPLACE", "INSERT", 1) + " ON CONFLICT(k) DO UPDATE SET " + keys[key]
        if sql.startswith("INSERT INTO media_log24(payload)"):
            from types import SimpleNamespace

            return SimpleNamespace(lastrowid=self.db.execute(sql + " RETURNING seq", args).fetchone()[0])
        return self.db.execute(sql, args)


def connect():
    import psycopg

    path = Path(os.environ[ENV])
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 8192:
        raise ValueError("PostgreSQL-Zugang prüfen.")
    dsn = path.read_text().strip()
    try:
        config = psycopg.conninfo.conninfo_to_dict(dsn)
        # TCP connections must verify their server. Unix sockets are useful for single-host setups.
        host = config.get("host", "")
        if not host.startswith("/") and config.get("sslmode") != "verify-full":
            raise ValueError
        if not host or "," in host or "service" in config or not config.get("dbname"):
            raise ValueError
        con = psycopg.connect(
            dsn,
            connect_timeout=6,
            row_factory=record,
            application_name="Books & Audio",
            options="-c search_path=pg_catalog,books_audio -c lock_timeout=8000 -c statement_timeout=60000",
        )
    except (psycopg.Error, ValueError):
        raise ValueError("PostgreSQL nicht erreichbar. Datenbank, Zugang und TLS prüfen.") from None
    return con


def create(ops, from_sqlite=False):
    """Explicit, one-time conversion to an empty schema, with source untouched."""
    from operations22 import SCHEMA, notice_floor

    path = ops.root / MARKER
    if path.exists() or path.is_symlink() or ops.db.exists() != from_sqlite:
        raise ValueError("Ausgangszustand passt nicht zum gewählten Modus.")
    token = secrets.token_hex(32)
    schema = SCHEMA.split("PRAGMA")[0].replace(" BLOB", " BYTEA").replace(" REAL", " DOUBLE PRECISION")
    schema = schema.replace("seq INTEGER PRIMARY KEY AUTOINCREMENT", "seq BIGSERIAL PRIMARY KEY")
    schema = schema.replace("seq INTEGER PRIMARY KEY", "seq BIGSERIAL PRIMARY KEY").replace(
        "media_audit24(seq BIGSERIAL", "media_audit24(seq BIGINT"
    )
    schema = schema.replace("deliveries(\n seq INTEGER", "deliveries(\n seq BIGINT")
    proof = ops.encode({"installation": token})
    with connect() as db:
        # Atomic CREATE SCHEMA refuses existing data and any concurrent migration.
        db.execute("CREATE SCHEMA books_audio")
        db.execute("SET LOCAL search_path TO books_audio,pg_catalog")
        db.execute("CREATE TABLE installation(version INTEGER NOT NULL,proof BYTEA NOT NULL)")
        db.execute("INSERT INTO installation VALUES(1,%s)", (proof,))
        for stmt in schema.split(";"):
            if stmt.strip():
                db.execute(stmt)
        if from_sqlite:
            with closing(sqlite3.connect(ops.db.resolve().as_uri() + "?mode=ro", uri=True)) as old:
                old.execute("BEGIN")
                if (
                    old.execute("pragma user_version").fetchone()[0] != 1
                    or old.execute("pragma quick_check").fetchone()[0] != "ok"
                ):
                    raise ValueError("Ausgangsdatenbank prüfen.")
                if old.execute("SELECT COUNT(*) FROM jobs WHERE state='running'").fetchone()[0]:
                    raise ValueError("Vor dem Wechsel laufende Aufträge beenden.")
                for table in TABLES:
                    original = hashlib.sha256()
                    with db.cursor().copy("COPY " + table + " FROM STDIN") as cp:
                        for row in old.execute("SELECT * FROM " + table + " ORDER BY rowid"):
                            if table == "kv":
                                ops.decode(row[1])
                            cp.write_row(row)
                            original.update(repr(row).encode())
                    copied = hashlib.sha256()
                    with db.cursor(name="verify_" + table) as cur:
                        cur.execute("SELECT * FROM " + table + " ORDER BY ctid")
                        for row in cur:
                            copied.update(repr(tuple(row)).encode())
                    if copied.digest() != original.digest():
                        raise ValueError("Datenvergleich fehlgeschlagen · " + table)
                    if table == "notices":
                        db.execute("SELECT setval(pg_get_serial_sequence('notices','seq'),%s,false)",
                                   (notice_floor(old,ops.decode)+1,))
                    elif table in SERIAL:
                        db.execute(
                            "SELECT setval(pg_get_serial_sequence(%s,'seq'),coalesce(max(seq),0)+1,false) FROM "
                            + table,
                            (table,),
                        )
    # The marker is not a credential. It pins the source instance and prevents stale SQLite fallback.
    with path.open("x") as out:
        out.write(token)
        out.flush()
        os.fsync(out.fileno())
    return token


@contextmanager
def transaction(ops, write=True):
    with connect() as con:
        if write:
            con.execute("SELECT pg_advisory_xact_lock(795124013)")
        else:
            con.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        version, proof = con.execute("SELECT version,proof FROM installation").fetchone()
        if version != 1 or ops.decode(proof) != {"installation": ops.pg_id}:
            raise ValueError("Falscher Datenbankstand oder Schlüssel.")
        yield Session(con)


def export(ops, target):
    """Portable point-in-time SQLite backup readable with the standard recovery tools."""
    from operations22 import SCHEMA

    with transaction(ops, False) as session, closing(sqlite3.connect(target)) as dst:
        dst.executescript(SCHEMA)
        for table in TABLES:
            with session.db.cursor(name="ba_export_" + table) as cur:
                cur.execute("SELECT * FROM " + table)
                n = len(cur.description)
                dst.executemany("INSERT INTO " + table + " VALUES(" + ",".join(["?"] * n) + ")", cur)
        dst.commit()
        if dst.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise ValueError("Export inkonsistent.")


if __name__ == "__main__":
    import argparse
    from types import SimpleNamespace

    from cryptography.fernet import Fernet

    from operations22 import Operations

    parser = argparse.ArgumentParser(
        description="Books & Audio mit gestoppten Workern auf PostgreSQL vorbereiten"
    )
    parser.add_argument("mode", choices=["new", "from-sqlite", "check"])
    args = parser.parse_args()
    if args.mode == "check":
        if not Operations().pg_id:
            raise SystemExit("PostgreSQL nicht aktiv.")
    else:
        root = Path(os.environ.get("BA22_ROOT", "/admin-state/automation22"))
        root.mkdir(exist_ok=True, mode=0o700, parents=True)
        if root.is_symlink() or (root / "operations.sqlite").is_symlink():
            raise SystemExit("Pfad prüfen.")
        cipher = Fernet(Path(os.environ.get("ADMIN_KEY_FILE", "/keys/secret.key")).read_bytes())
        temp = SimpleNamespace(root=root, db=root / "operations.sqlite", cipher=cipher)
        temp.encode = lambda v: Operations.encode(temp, v)
        temp.decode = lambda v: Operations.decode(temp, v)
        create(temp, from_sqlite=args.mode == "from-sqlite")
    print("PostgreSQL · Prüfung erfolgreich.")
