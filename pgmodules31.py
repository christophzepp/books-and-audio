"""PostgreSQL for the four automation databases, opt-in and offline only.

Ports Cleanuparr.Persistence/Providers/PostgresDatabaseProvider.cs (one schema
per context) and Powarr backend/app/database.py (session lifecycle). DDL is
read exclusively from the packaged module source. No SQL from backups is run.
"""

import ast
import functools
import hashlib
import os
import re
import sqlite3
from contextlib import closing
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import postgres25

SOURCES = {
    "music": (
        "music22",
        "care24_logs",
        "care26_jobs",
        "imports23_matches",
        "imports24",
        "imports24_journal",
        "discovery24_listening",
        "discovery25_qdrant",
    ),
    "care22": ("music_care", "discovery23_index", "discovery25_history", "discovery25_health"),
    "ai22": ("ai22",),
    "series22": ("series22",),
}
MARKER = "modules-postgres31"
AUTO = {"music": ("imports24_decisions", "queue_segments24", "queue_lines24")}
ORDERED = {"music": ("meta", "journal", "listen24", "care26_runs"), "series22": ("history",)}


@functools.lru_cache(maxsize=4)
def model(kind):
    statements = []
    for src in SOURCES[kind]:
        tree = ast.parse(Path(__file__).with_name(src + ".py").read_text("utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                for part in node.value.split(";"):
                    if re.match(r"^\s*CREATE (?:TABLE|INDEX) IF NOT EXISTS \w+", part):
                        statements.append(part.strip())
    statements.sort(key=lambda stmt: stmt.startswith("CREATE INDEX"))
    with closing(sqlite3.connect(":memory:")) as ref:
        ref.executescript(";\n".join(statements))
        tables = {}
        for (name,) in ref.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ):
            cols = list(ref.execute("PRAGMA table_info(" + name + ")"))
            names = [c[1] for c in cols]
            keys = [c[1] for c in cols if c[5]]
            serial = next((c[1] for c in cols if c[5] and c[2] == "INTEGER" and len(keys) == 1), None)
            tables[name] = (names, keys, serial)
    return statements, tables


def pg_ddl(kind, stmt):
    sql = stmt.replace(" WITHOUT ROWID", "")
    sql = re.sub(r"INTEGER PRIMARY KEY(?: AUTOINCREMENT)?", "BIGSERIAL PRIMARY KEY", sql)
    sql = re.sub(r"\bINTEGER\b", "BIGINT", sql)
    sql = re.sub(r"\bTEXT\b", 'TEXT COLLATE "C"', sql)
    sql = re.sub(r"\bREAL\b", "DOUBLE PRECISION", sql)
    if sql.startswith("CREATE TABLE") and sql.split()[5].split("(")[0] in ORDERED.get(kind, ()):
        sql = sql[:-1] + ",rowid BIGSERIAL UNIQUE)"
    return sql


def conversion(sql, kind):
    """Translate only statements from the four internal repositories."""
    sql = sql.strip()
    if "FROM sqlite_master" in sql:
        sql = sql.replace(
            "FROM sqlite_master",
            "FROM (SELECT tablename AS name,'table' AS type FROM pg_tables "
            "WHERE schemaname='ba31_" + kind + "') AS registry",
        )
    sql = sql.replace("CAST(substr(k,instr(k,':')+1) AS INTEGER)", "CAST(split_part(k,':',2) AS BIGINT)")
    sql = sql.replace("LIMIT -1 OFFSET", "OFFSET").replace("instr(k,':')", "strpos(k,':')")
    sql = sql.replace(" WHERE 1 ORDER", " WHERE TRUE ORDER").replace(" WHERE 1 ", " WHERE TRUE ")
    sql = re.sub(r"\bWHERE 1$", "WHERE TRUE", sql)
    sql = sql.replace(
        "SELECT * FROM journal ORDER BY rowid", "SELECT id,at,status,reason FROM journal ORDER BY rowid"
    )
    sql = (
        sql.replace("GROUP BY family", "GROUP BY service,kind,generation,family")
        if "INSERT INTO watched25" in sql
        else sql
    )
    sql = sql.replace("NOT g.blocked", "g.blocked=0")
    sql = sql.replace("MAX(blocked,excluded.blocked)", "GREATEST(history25groups.blocked,excluded.blocked)")
    sql = sql.replace(
        "WHEN blocked OR excluded.blocked", "WHEN history25groups.blocked<>0 OR excluded.blocked<>0"
    )
    sql = sql.replace("COALESCE(title,excluded.title)", "COALESCE(history25groups.title,excluded.title)")
    sql = sql.replace("round(coalesce(sum(cost),0),4)", "round(coalesce(sum(cost),0)::numeric,4)")
    for expr in ("problem IS NOT NULL", "plays=0", "status NOT IN ('ok','cache','running')"):
        sql = re.sub("sum\\(" + re.escape(expr) + "\\)", "SUM((" + expr + ")::int)", sql, flags=re.IGNORECASE)
    sql = sql.replace(
        "json_each(j.data, '$.plan.actions') AS a",
        "jsonb_array_elements(j.data::jsonb #> '{plan,actions}') AS a(value)",
    )
    sql = sql.replace(
        "json_each(meta.v) t",
        "jsonb_array_elements(CASE WHEN jsonb_typeof(meta.v::jsonb)='array' "
        "THEN meta.v::jsonb ELSE '[]'::jsonb END) t(value)",
    )
    sql = sql.replace(
        "AND 1 AND t.value>=? AND t.value<?", "AND (t.value::text)::numeric>=? AND (t.value::text)::numeric<?"
    )

    def extract(m):
        key = m[2]
        expr = "(" + m[1] + "::jsonb #>> '{" + key.replace(".", ",") + "}')"
        if key == "plan.policy_block":
            return "(" + expr + "::boolean)::int"
        return expr + ("::numeric" if key in ("after", "size", "at", "command") else "")

    sql = re.sub(r"json_extract\(([\w.]+),\s*'\$\.([\w.]+)'\)", extract, sql)
    sql = re.sub(r"GLOB '([\w.:-]+)\*'", lambda m: "LIKE '" + m[1].replace("_", r"\_") + "%'", sql)
    sql = sql.replace("? IS NULL", "CAST(? AS text) IS NULL")
    if sql.startswith("INSERT OR REPLACE INTO "):
        name = re.match(r"INSERT OR REPLACE INTO (\w+)", sql)[1]
        cols, keys, _ = model(kind)[1][name]
        change = [c + "=EXCLUDED." + c for c in cols if c not in keys]
        if name in ORDERED.get(kind, ()):
            change.append("rowid=EXCLUDED.rowid")
        sql = (
            sql.replace("INSERT OR REPLACE", "INSERT", 1)
            + " ON CONFLICT ("
            + ",".join(keys)
            + ") DO UPDATE SET "
            + ",".join(change)
        )
    if sql.startswith("INSERT OR IGNORE INTO "):
        sql = sql.replace("INSERT OR IGNORE", "INSERT", 1) + " ON CONFLICT DO NOTHING"
    return sql.replace("%", "%%").replace("?", "%s")


def schema(kind):
    if kind not in SOURCES:
        raise ValueError("Unbekannter Datenspeicher.")
    return "ba31_" + kind


def active(path):
    if path.name not in {k + ".sqlite" for k in SOURCES}:
        return False
    marker = path.parent / MARKER
    if marker.is_symlink() or marker.exists() and not os.getenv(postgres25.ENV):
        raise ValueError("PostgreSQL-Modulzuordnung prüfen.")
    return marker.exists()


def verify_modules(root, session):
    """Refuse an incomplete restore even when only the module marker is absent."""
    expected = {schema(kind) for kind in SOURCES}
    rows = session.db.execute(
        "SELECT nspname FROM pg_catalog.pg_namespace WHERE nspname::text = ANY(%s)",
        (sorted(expected),),
    )
    found = {row[0] for row in rows}
    if found != (expected if active(root / "music.sqlite") else set()):
        raise ValueError("Modulschemata und PostgreSQL-Zuordnung stimmen nicht überein.")
    if found:
        digest = hashlib.sha256(
            session.db.execute("SELECT proof FROM books_audio.installation WHERE version=1").fetchone()[0]
        ).hexdigest()
        if (root / MARKER).read_text().strip() != digest:
            raise ValueError("PostgreSQL-Modulzuordnung gehört zu einer anderen Instanz.")


def present(path):
    return active(path) or path.is_file()


def factory(cur):
    fn = postgres25.record(cur)
    return lambda vals: fn(
        [
            int(x) if isinstance(x, Decimal) and x == int(x) else float(x) if isinstance(x, Decimal) else x
            for x in vals
        ]
    )


def translate_integrity(method):
    @functools.wraps(method)
    def wrapped(*args, **kwargs):
        import psycopg

        try:
            return method(*args, **kwargs)
        except psycopg.IntegrityError:
            # The caller owns its savepoint or transaction and handles duplicate rows.
            raise sqlite3.IntegrityError("Datenbankbedingung verletzt.") from None

    return wrapped


class Database:
    row_factory = None

    def __init__(self, path, read=False):
        self.path = path
        self.kind = path.stem
        self.outer_save = None
        self._begin_on_use = False
        self.con = postgres25.connect()
        try:
            self.con.row_factory = factory
            proof = self.con.execute("SELECT proof FROM books_audio.installation WHERE version=1").fetchone()
            expected = (path.parent / MARKER).read_text().strip()
            if not proof or hashlib.sha256(proof[0]).hexdigest() != expected:
                raise ValueError("Falsche PostgreSQL-Instanz.")
            self.con.execute("SET search_path TO pg_catalog," + schema(self.kind))
            if not self.con.execute(
                "SELECT 1 FROM " + schema(self.kind) + ".migration WHERE version=1"
            ).fetchone():
                raise ValueError("Datenbankmigration fehlt.")
            if read:
                self.con.execute("SET default_transaction_read_only TO on")
            self.con.commit()
            self.con.autocommit = True
        except BaseException:
            self.con.close()
            raise

    @property
    def in_transaction(self):
        return bool(self.con.info.transaction_status)

    def commit(self):
        self._begin_on_use = False
        self.outer_save = None
        if self.in_transaction:
            self.con.execute("COMMIT")

    def rollback(self):
        self._begin_on_use = False
        self.outer_save = None
        if self.in_transaction:
            self.con.execute("ROLLBACK")

    def close(self):
        self.con.close()

    def __enter__(self):
        # SQLite callers often use "with db: db.execute('BEGIN IMMEDIATE')".
        # Wait for the first statement so these and implicit writers acquire
        # exactly one advisory lock. Later explicit BEGINs remain errors.
        self._begin_on_use = not self.in_transaction
        return self

    def _begin(self):
        if self.in_transaction:
            raise ValueError("Verschachtelte Schreibsperre.")
        self.con.execute("BEGIN")
        return self.con.execute(
            "SELECT pg_advisory_xact_lock(%s)", (795124020 + list(SOURCES).index(self.kind),)
        )

    def _ensure_context(self):
        if self._begin_on_use:
            self._begin_on_use = False
            self._begin()

    def __exit__(self, exc, *_):
        self.rollback() if exc else self.commit()

    def executescript(self, script):
        for sql in script.split(";"):
            if sql.strip():
                self.execute(sql)

    @translate_integrity
    def execute(self, stmt, args=()):
        raw = stmt.strip()
        if raw.startswith(("CREATE TABLE IF NOT EXISTS", "CREATE INDEX IF NOT EXISTS")):
            if raw not in model(self.kind)[0]:
                raise ValueError("Unbekannte Tabelle. Migration prüfen.")
            return
        if raw == "BEGIN IMMEDIATE":
            self._begin_on_use = False
            return self._begin()
        self._ensure_context()
        if raw.startswith("SAVEPOINT ") and not self.in_transaction:
            self.execute("BEGIN IMMEDIATE")
            self.outer_save = raw.split()[-1]
        if (
            self.kind == "ai22"
            and not self.in_transaction
            and raw.startswith(("INSERT ", "UPDATE ", "DELETE "))
        ):
            self.execute("BEGIN IMMEDIATE")
        sql = conversion(raw, self.kind)
        values = [int(a) if type(a) is bool else a for a in args]
        if sql.endswith("LIMIT %s OFFSET %s") and values[-2] == -1:
            values[-2] = None
        if re.match(r"INSERT INTO (ledger|queue_segments24)\(", raw):
            row = self.con.execute(sql + " RETURNING id", values).fetchone()
            return SimpleNamespace(lastrowid=row[0], rowcount=1)
        result = self.con.execute(sql, values)
        if raw.startswith("RELEASE ") and raw.split()[-1] == self.outer_save:
            self.outer_save = None
            self.commit()
        return result

    @translate_integrity
    def executemany(self, stmt, rows):
        self._ensure_context()
        with self.con.cursor() as cur:
            cur.executemany(
                conversion(stmt, self.kind), ([int(x) if type(x) is bool else x for x in row] for row in rows)
            )
            return SimpleNamespace(rowcount=cur.rowcount)


def open_db(path, *, read=False, **kwargs):
    if active(path):
        return Database(path, read)
    if read:
        return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, **kwargs)
    return sqlite3.connect(path, **kwargs)


def fingerprint(rows):
    h = hashlib.sha256()
    for r in rows:
        h.update(repr(tuple(r)).encode("utf-8") + b"\n")
    return h.hexdigest()


def migrate(ops):
    """Workers must be stopped. One atomic migration, no rewrite of the source."""
    marker = ops.root / MARKER
    if not ops.pg_id or marker.exists() or marker.is_symlink():
        raise ValueError("Zuerst zentrale Datenbank vorbereiten. Keine automatische Wiederholung.")
    with postgres25.transaction(ops) as session:
        con = session.db
        proof = con.execute("SELECT proof FROM installation").fetchone()[0]
        for kind in SOURCES:
            path = ops.root / (kind + ".sqlite")
            if path.is_symlink():
                raise ValueError("Ungültige Quelldatei.")
            target = schema(kind)
            con.execute("CREATE SCHEMA " + target)
            con.execute("SET LOCAL search_path TO " + target + ",pg_catalog")
            con.execute("CREATE TABLE migration(version INTEGER PRIMARY KEY)")
            con.execute("INSERT INTO migration VALUES(1)")
            ddl, tables = model(kind)
            for sql in ddl:
                con.execute(pg_ddl(kind, sql))
            if not path.exists():
                continue
            with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as old:
                old.execute("BEGIN")
                if old.execute("pragma quick_check").fetchone() != ("ok",):
                    raise ValueError("Quelldatenbank prüfen.")
                actual = {
                    r[0]
                    for r in old.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                    )
                }
                if actual - set(tables):
                    raise ValueError("Unbekannte Tabellen in " + kind)
                for name in sorted(actual):
                    names, keys, serial = tables[name]
                    if [r[1] for r in old.execute("PRAGMA table_info(" + name + ")")] != names:
                        raise ValueError("Abweichende Spalten in " + name)
                    columns = ",".join(names)
                    order = ",".join(keys) if keys and name not in ORDERED.get(kind, ()) else "rowid"
                    query = "SELECT " + columns + " FROM " + name + " ORDER BY " + order
                    with con.cursor().copy("COPY " + name + "(" + columns + ") FROM STDIN") as cp:
                        for row in old.execute(query):
                            cp.write_row(row)
                    with con.cursor(name="compare_" + name) as cur:
                        cur.execute(query)
                        if fingerprint(cur) != fingerprint(old.execute(query)):
                            raise ValueError("Vergleich fehlgeschlagen · " + name)
                    if serial:
                        # Keep SQLite AUTOINCREMENT watermarks even after journal pruning.
                        high = 0
                        if name in AUTO.get(kind, ()):
                            row = old.execute(
                                "SELECT seq FROM sqlite_sequence WHERE name=?", (name,)
                            ).fetchone()
                            high = row[0] if row else 0
                        con.execute(
                            "SELECT setval(pg_get_serial_sequence(%s,%s),"
                            "greatest(coalesce(max(" + serial + "),0),%s,0)+1,false) FROM " + name,
                            (name, serial, high),
                        )
    with marker.open("x") as f:
        f.write(hashlib.sha256(proof).hexdigest())
        f.flush()
        os.fsync(f.fileno())


def export(path, dest):
    if not active(path) or dest.exists() or dest.is_symlink():
        raise ValueError("Neues Sicherungsziel wählen.")
    kind = path.stem
    with closing(Database(path, True)) as db, closing(sqlite3.connect(dest)) as target:
        db.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
        ddl, tables = model(kind)
        target.executescript(";\n".join(ddl))
        for name, (names, keys, _) in tables.items():
            cols = ",".join(names)
            order = "rowid" if name in ORDERED.get(kind, ()) else ",".join(keys)
            query = "SELECT " + cols + " FROM " + name + (" ORDER BY " + order if order else "")
            with db.con.cursor(name="export_" + name) as cur:
                cur.execute(query)
                target.executemany(
                    "INSERT INTO " + name + " VALUES(" + ",".join("?" for _ in names) + ")", cur
                )
            with db.con.cursor(name="verify_" + name) as cur:
                cur.execute(query)
                if fingerprint(cur) != fingerprint(target.execute(query)):
                    raise ValueError("Rückvergleich fehlgeschlagen · " + name)
        for name in AUTO.get(kind, ()):
            # Sequence identifiers are derived exclusively from the packaged model.
            serial = tables[name][2]
            seq = schema(kind) + "." + name + "_" + serial + "_seq"
            last, called = db.con.execute("SELECT last_value, is_called FROM " + seq).fetchone()
            high = last if called else last - 1
            if high:
                target.execute("DELETE FROM sqlite_sequence WHERE name=?", (name,))
                target.execute("INSERT INTO sqlite_sequence(name,seq) VALUES (?,?)", (name, high))
        target.commit()
        if target.execute("pragma quick_check").fetchone() != ("ok",):
            raise ValueError("Ungültiges Ergebnis.")


if __name__ == "__main__":
    import argparse

    from operations22 import Operations

    parser = argparse.ArgumentParser(
        description="Vier Fachmodule bei gestoppten Workern migrieren oder exportieren"
    )
    parser.add_argument("command", choices=["migrate", "check", "export"])
    parser.add_argument("--output", type=Path)
    opt = parser.parse_args()
    ops = Operations()
    if opt.command == "migrate":
        migrate(ops)
    if opt.command == "export":
        opt.output.mkdir(mode=0o700, parents=True, exist_ok=False)
        postgres25.export(ops, opt.output / "operations.sqlite")
    for item in SOURCES:
        path = ops.root / (item + ".sqlite")
        if not active(path):
            raise SystemExit("Keine Zuordnung.")
        if opt.command == "export":
            export(path, opt.output / path.name)
        with closing(Database(path, True)) as db:
            for name in model(item)[1]:
                db.execute("SELECT 1 FROM " + name + " LIMIT 1")
    print("Alle vier Modulschemata geprüft.")
