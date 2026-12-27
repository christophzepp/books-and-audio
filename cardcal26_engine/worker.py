"""Private, task-only Nextcloud hub. See --help for operational modes."""

import hashlib
import json
import os
import re
import sqlite3
import subprocess
import tempfile
import time
import uuid
from collections import Counter
from datetime import datetime
from zoneinfo import ZoneInfo

from .davio import SyncError, clients
from .engine import (
    FIELDS,
    GUARD,
    apply_patch,
    merge,
    metadata_guard,
    new_task,
    project,
    task_uid,
)


def packed(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"))


def metadata_hash(ics):
    return hashlib.sha256(packed(metadata_guard(ics)).encode()).hexdigest()


def tag(value):
    return hashlib.sha256(value.encode()).hexdigest()[:16]


class Issue(Exception):
    """Contains a fixed operational error code, never remote data."""


class ReadbackConflict(Issue):
    def __init__(self, side, fields):
        super().__init__(f"{side}-write-readback-mismatch")
        self.fields = sorted(fields)


def error_code(exc):
    if isinstance(exc, Issue):
        return str(exc)
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None) or getattr(exc, "status", None)
    code = getattr(exc, "code", None)
    if not (
        isinstance(exc, SyncError) and isinstance(code, str) and re.fullmatch(r"dav-[a-z0-9-]{1,90}", code)
    ):
        code = type(exc).__name__
    return code + (f"-{status}" if isinstance(status, int) else "")


def private_file(path, data):
    if path.exists() and path.read_bytes() == data:
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        temp.write(data)
    os.replace(temp.name, path)


def mirror(source, collection, state_dir):
    """vdirsyncer only reads the hub. Its mirror is never a write-back candidate."""
    root = state_dir / "mirrors" / tag(collection.key)
    local = root / "items"
    local.mkdir(mode=0o700, parents=True, exist_ok=True)
    sections = {
        "general": {"status_path": str(root / "status")},
        "pair tasks": {"a": "hub", "b": "files", "collections": None, "partial_sync": "revert"},
        "storage hub": {
            "type": "caldav",
            "url": collection.url,
            "read_only": True,
            "item_types": ["VTODO"],
            "username": source.username,
            "password.fetch": ["command", "cat", str(source.password_file)],
        },
        "storage files": {"type": "filesystem", "path": str(local), "fileext": ".ics"},
    }
    if isinstance(source.verify, str):
        sections["storage hub"]["verify"] = source.verify
    config = root / "vdirsyncer.conf"
    config_text = "".join(
        f"[{section}]\n" + "".join(f"{key} = {packed(val)}\n" for key, val in values.items())
        for section, values in sections.items()
    )
    private_file(config, config_text.encode())
    executable = "vdirsyncer"
    for action in ("discover", "sync"):
        proc = subprocess.run(
            [executable, "-c", str(config), action, "tasks"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=300,
            check=False,
            env={"PATH": os.environ["PATH"], "HOME": str(root), "LANG": "C.UTF-8"},
        )
        if proc.returncode:
            raise Issue(f"vdirsyncer-{action}-{proc.returncode}")
    result = {}
    for path in local.glob("*.ics"):
        ics = path.read_bytes()
        try:
            uid, fields = task_uid(ics), project(ics)
        except (ValueError, KeyError, TypeError):
            # The live DAV inventory below flags every item absent in this cache.
            continue
        if uid in result:
            raise Issue("duplicate-mirror-uid")
        result[uid] = fields
    return result


class Store:
    def __init__(self, path):
        # Each write is a complete intention or acknowledgement, durable across restarts.
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        PRAGMA synchronous=FULL;
        CREATE TABLE IF NOT EXISTS maps (
            source_list TEXT, peer TEXT, remote_list TEXT NOT NULL, source_name TEXT NOT NULL,
            PRIMARY KEY(source_list, peer), UNIQUE(peer, remote_list));
        CREATE TABLE IF NOT EXISTS pairs (
            source_list TEXT, peer TEXT, src_uid TEXT, dst_uid TEXT NOT NULL,
            stage TEXT NOT NULL, hub_base TEXT, peer_base TEXT,
            PRIMARY KEY(source_list, peer, src_uid), UNIQUE(source_list,peer,dst_uid));
        CREATE TABLE IF NOT EXISTS receipts (
            source_list TEXT, peer TEXT, src_uid TEXT, side TEXT, expect TEXT NOT NULL,
            before_etag TEXT, original_ics BLOB NOT NULL, mismatch INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(source_list,peer,src_uid,side));
        CREATE TABLE IF NOT EXISTS delete_seen (
            source_list TEXT, src_uid TEXT, side TEXT, uid TEXT, href TEXT, etag TEXT,
            metadata_hash TEXT NOT NULL, PRIMARY KEY(source_list,src_uid,side));
        CREATE TABLE IF NOT EXISTS delete_log (
            id INTEGER PRIMARY KEY, source_list TEXT, src_uid TEXT, stage TEXT NOT NULL,
            missing TEXT NOT NULL, revisions TEXT NOT NULL, observed INTEGER NOT NULL,
            finished INTEGER);
        CREATE UNIQUE INDEX IF NOT EXISTS active_deletion ON delete_log(source_list,src_uid)
            WHERE stage IN ('pending','applying');
        """)

    @classmethod
    def existing(cls, path, *, check):
        """Use exactly the supplied database. Never bootstrap replacement mappings."""
        store = cls.__new__(cls)
        mode = "ro" if check else "rw"
        store.db = sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True, isolation_level=None)
        store.db.row_factory = sqlite3.Row
        store.db.execute("PRAGMA trusted_schema=OFF")
        store.db.execute("PRAGMA query_only=ON" if check else "PRAGMA synchronous=FULL")
        return store

    def bind(self, list_id, peer, src_uid, dst_uid, stage, hub_base, peer_base):
        self.db.execute(
            "INSERT INTO pairs VALUES (?,?,?,?,?,?,?)",
            (
                list_id,
                peer,
                src_uid,
                dst_uid,
                stage,
                packed(hub_base),
                packed(peer_base),
            ),
        )

    def acknowledge(self, list_id, peer, src_uid, hub_base, peer_base):
        self.db.execute(
            "UPDATE pairs SET stage='linked',hub_base=?,peer_base=? WHERE source_list=? AND peer=? AND src_uid=?",
            (packed(hub_base), packed(peer_base), list_id, peer, src_uid),
        )


def transport_uid(source_list, peer, src_uid):
    # Both servers search across projects by UID. OpenTodo may interpret a PUT
    # with an existing UID under another project's new href as a task move.
    return str(uuid.uuid5(uuid.NAMESPACE_URL, packed([source_list, peer, src_uid])))


def incoming_uid(source_list, peer, uid):
    # A peer's UID need not be unique outside that app or safe as a DAV filename.
    return str(
        uuid.uuid5(uuid.NAMESPACE_URL, packed(["private-task-sync/incoming", source_list, peer, uid]))
    )


def native_value(side, field, requested):
    if field == "priority" and requested is not None:
        # OpenTodo 1.5 caldav.md and Vikunja 2.4 pkg/caldav/priority.go.
        maps = {"opentodo": (1, 1, 1, 5, 5, 5, 9, 9, 9), "vikunja": (1, 2, 3, 3, 5, 9, 9, 9, 9)}
        if side in maps:
            return maps[side][requested - 1]
    if field == "due" and requested:
        if side == "opentodo" and "T" in requested:
            return datetime.fromisoformat(requested).replace(second=0, microsecond=0).isoformat()
        if side == "vikunja":
            # Vikunja interprets unzoned and all-day dates in its service timezone.
            date = datetime.fromisoformat(requested)
            if date.tzinfo is None:
                date = date.replace(tzinfo=ZoneInfo(os.environ.get("VIKUNJA_SERVICE_TIMEZONE", "GMT")))
                return date.astimezone(ZoneInfo("UTC")).isoformat()
    return requested


def expectation(side, planned, changed, creation=False):
    fields = project(planned)
    allow = {field: [fields[field]] for field in FIELDS}
    for field in changed:
        alternate = native_value(side, field, fields[field])
        if alternate != fields[field]:
            allow[field].append(alternate)
    if not creation and (side == "nextcloud" or "completed" not in changed):
        allow[GUARD] = [fields[GUARD]]
    return {"allow": allow, "metadata": metadata_guard(planned) if side == "nextcloud" else {}}


def mismatches(expect, actual):
    current = project(actual.ics)
    errors = {
        k if k != GUARD else "progress"
        for k, permitted in expect["allow"].items()
        if current[k] not in permitted
    }
    if expect["metadata"] and Counter(expect["metadata"]) - Counter(metadata_guard(actual.ics)):
        errors.add("additional-properties")
    return errors


class Run:
    def __init__(
        self, store, state_dir, check, *, config, permit=None, delete_limit=0, approved_set="", observed=0
    ):
        self.permit = permit
        self.config = config
        self.delete_limit = delete_limit if type(delete_limit) is int and 1 <= delete_limit <= 3 else 0
        self.approved_set = approved_set
        self.observed = observed
        self.review_set = ""
        self.store = store
        self.state_dir = state_dir
        self.check = check
        self.counts = Counter()
        self.issues = []
        self.conflicts = []
        self.deletion_details = []
        self.partial = False
        self.snapshots = []

    def issue(self, code, collection="", peer="", uid="", fields=()):
        entry = {
            "error": code,
            "collection": tag(collection) if collection else "",
            "peer": peer,
            "item": tag(uid) if uid else "",
            "fields": sorted(fields),
        }
        self.issues.append(entry)

    def report_conflict(self, code, collection, peer, uid, item, fields):
        self.issue(code, collection.key, peer, uid, fields)
        targets = ["nextcloud", "opentodo", "vikunja"] if peer == "all" else ["nextcloud", peer]
        self.conflicts.append(self._detail("conflict", collection, item, targets, fields))

    @staticmethod
    def _detail(kind, collection, item, targets, fields=()):
        # Kept apart from public telemetry. Do not copy iCalendar, identifiers,
        # description fields, or DAV responses into the optional preview.
        try:
            title = project(item.ics)["title"] if item else ""
        except (ValueError, TypeError, KeyError):
            title = ""

        def display(text):
            return re.sub(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]", " ", str(text or ""))[:512]

        return dict(
            kind=kind,
            title=display(title),
            list=display(collection.name),
            fields=sorted(fields),
            targets=sorted(targets),
        )

    def guarded_update(self, api, dest, item, patch, collection, peer, su, side):
        planned = apply_patch(item.ics, patch)
        expect = expectation(side, planned, patch)
        key = (collection.key, peer, su, side)
        db = self.store.db
        # A process killed between PUT and GET must recheck the same intention
        # before this task is eligible for either peer or a new baseline.
        db.execute(
            "INSERT INTO receipts VALUES (?,?,?,?,?,?,?,0)", (*key, packed(expect), item.etag, item.ics)
        )
        changed = api.put(dest, item.uid, planned, item)
        try:
            fields = mismatches(expect, changed)
        except (TypeError, ValueError, KeyError):
            fields = {"projection"}
        where = " WHERE source_list=? AND peer=? AND src_uid=? AND side=?"
        if fields:
            db.execute("UPDATE receipts SET mismatch=1" + where, key)
            raise ReadbackConflict(side, fields)
        db.execute("DELETE FROM receipts" + where, key)
        return changed

    def prior_writes(self, source, targets, collection, hub, prepared):
        blocked = set()
        db = self.store.db
        rows = db.execute(
            """SELECT r.*, p.dst_uid FROM receipts r JOIN pairs p
                           USING(source_list,peer,src_uid) WHERE r.source_list=?""",
            (collection.key,),
        ).fetchall()
        for row in rows:
            su, peer, side = row["src_uid"], row["peer"], row["side"]
            detail = prepared.get(peer)
            other = detail[1] if detail else {}
            item = hub.get(su) if side == "nextcloud" else other.get(row["dst_uid"])
            fields = {"missing-task"}
            if item:
                # REPORT may normalise details. Compare the same GET
                # representation originally used when constructing a receipt.
                api, dest = (source, collection) if side == "nextcloud" else (targets[peer], detail[0])
                try:
                    item = api.fresh(dest, item)
                    fields = mismatches(json.loads(row["expect"]), item)
                except (TypeError, ValueError, KeyError):
                    fields = {"projection"}
                except Exception as exc:
                    self.issue(error_code(exc), collection.key, peer, su)
                    blocked.add(su)
                    continue
                if (
                    fields
                    and not row["mismatch"]
                    and item.etag == row["before_etag"]
                    and item.ics == row["original_ics"]
                ):
                    # The old revision is still current after a failed request.
                    # The normal merge will reconsider the write using fresh ETags.
                    fields = set()
            if fields:
                self.report_conflict(f"{side}-write-readback-mismatch", collection, peer, su, item, fields)
                blocked.add(su)
            elif not self.check:
                db.execute(
                    "DELETE FROM receipts WHERE source_list=? AND peer=? AND src_uid=? AND side=?",
                    (collection.key, peer, su, side),
                )
        return blocked

    def complete_creation(self, row, source, target, collection, destination, hub, other):
        su, tu, peer = row["src_uid"], row["dst_uid"], row["peer"]
        outbound = row["stage"] == "creating-target"
        origin, receiver = (hub.get(su), other.get(tu)) if outbound else (other.get(tu), hub.get(su))
        expected = json.loads(row["hub_base"] if outbound else row["peer_base"])
        if origin is None or project(origin.ics) != expected:
            raise Issue("creation-origin-changed")
        side = peer if outbound else "nextcloud"
        api, dest, new_uid = (target, destination, tu) if outbound else (source, collection, su)
        planned = new_task(new_uid, expected)
        if receiver is not None:
            receiver = api.fresh(dest, receiver)
        elif self.check:
            self.counts["would_create_peer_task" if outbound else "would_create_hub_task"] += 1
            return
        else:
            origin_api, origin_dest = (source, collection) if outbound else (target, destination)
            if project(origin_api.fresh(origin_dest, origin).ics) != expected:
                raise Issue("creation-origin-changed")
            receiver = api.put(dest, new_uid, planned, None)
            self.counts["created_peer_tasks" if outbound else "created_hub_tasks"] += 1
        fields = mismatches(expectation(side, planned, FIELDS, creation=True), receiver)
        if fields:
            raise ReadbackConflict(side, fields)
        (other if outbound else hub)[new_uid] = receiver
        if not self.check:
            self.store.acknowledge(collection.key, peer, su, project(hub[su].ics), project(other[tu].ics))

    def linked(self, row, source, target, collection, destination, hub, other):
        su, tu, peer = row["src_uid"], row["dst_uid"], row["peer"]
        a, b = hub.get(su), other.get(tu)
        if not a and not b:
            # Leave UID reserved. Absence does not imply a cross-system delete.
            self.counts["absent_both"] += 1
            return
        if not a or not b:
            raise Issue("linked-task-missing-on-one-side")
        base_a, base_b = json.loads(row["hub_base"]), json.loads(row["peer_base"])
        now_a, now_b = project(a.ics), project(b.ics)
        if now_a == base_a and now_b == base_b:
            self.counts["up_to_date"] += 1
            return
        to_a, conflicts_a = merge(base_a, now_a, base_b, now_b)
        to_b, conflicts_b = merge(base_b, now_b, base_a, now_a)
        conflicts = set(conflicts_a) | set(conflicts_b)
        if conflicts:
            self.report_conflict("simultaneous-change", collection, peer, su, a, conflicts)
            return
        if self.check:
            self.counts["would_update_hub"] += bool(to_a)
            self.counts["would_update_peer"] += bool(to_b)
            return
        if to_a or to_b:
            # GET preserves the original resource bytes, including properties a
            # REPORT response has XML-normalised. Reject a changed snapshot.
            a = source.fresh(collection, a)
            b = target.fresh(destination, b)
            if project(a.ics) != now_a or project(b.ics) != now_b:
                raise Issue("revision-changed-before-patch")
        if to_a:
            a = self.guarded_update(source, collection, a, to_a, collection, peer, su, "nextcloud")
            hub[su] = a
            self.counts["updated_hub"] += 1
        if to_b:
            b = self.guarded_update(target, destination, b, to_b, collection, peer, su, peer)
            other[tu] = b
            self.counts["updated_peer"] += 1
        self.store.acknowledge(collection.key, peer, su, project(a.ics), project(b.ics))

    def prepare_peer(self, target, peer, collection):
        key = collection.key
        mapping = self.store.db.execute(
            "SELECT remote_list,source_name FROM maps WHERE source_list=? AND peer=?", (key, peer)
        ).fetchone()
        destination = target.ensure(
            collection,
            mapping[0] if mapping else None,
            read_only=self.check,
            old_source_name=mapping[1] if mapping else None,
        )
        if destination is None:
            if mapping:
                raise Issue("linked-list-missing")
            self.counts["would_create_peer_lists"] += 1
            return None
        if mapping and destination.key != mapping[0]:
            raise Issue("linked-list-identity-changed")
        if not self.check:
            self.store.db.execute(
                """INSERT INTO maps VALUES (?,?,?,?)
                                  ON CONFLICT(source_list,peer) DO UPDATE SET source_name=excluded.source_name""",
                (key, peer, destination.key, collection.name),
            )
        other = target.items(destination)
        rows = list(
            self.store.db.execute("SELECT * FROM pairs WHERE source_list=? AND peer=?", (key, peer))
        )
        return destination, other, rows

    def blocked_items(self, collection, hub, prepared, skip=()):
        """Check concurrent changes in *both* apps before touching the hub."""
        proposals, errors = {}, {}
        for peer, item in prepared.items():
            if item is None:
                continue
            _, remote, rows = item
            for row in rows:
                su, tu = row["src_uid"], row["dst_uid"]
                if su in skip or su not in hub or tu not in remote:
                    continue
                try:
                    upstream = project(hub[su].ics)
                    dst = project(remote[tu].ics)
                    base_s, base_t = json.loads(row["hub_base"]), json.loads(row["peer_base"])
                    if row["stage"] != "linked":
                        outbound = row["stage"] == "creating-target"
                        side, new_uid = (peer, tu) if outbound else ("nextcloud", su)
                        origin, expected = (upstream, base_s) if outbound else (dst, base_t)
                        if origin != expected:
                            errors.setdefault(su, set()).add("creation-origin")
                        else:
                            plan = new_task(new_uid, expected)
                            item = remote[tu] if outbound else hub[su]
                            bad = mismatches(expectation(side, plan, FIELDS, creation=True), item)
                            if bad:
                                errors.setdefault(su, set()).update(bad)
                        continue
                    patch, conflicts = merge(base_s, upstream, base_t, dst)
                    _, outbound_conflicts = merge(base_t, dst, base_s, upstream)
                    if conflicts or outbound_conflicts:
                        errors.setdefault(su, set()).update(conflicts + outbound_conflicts)
                    for field, value in patch.items():
                        seen = proposals.setdefault(su, {})
                        if field in seen and seen[field] != value:
                            errors.setdefault(su, set()).add(field)
                        seen[field] = value
                except (TypeError, ValueError, KeyError):
                    errors.setdefault(su, set()).add("projection")
        for su, fields in errors.items():
            self.report_conflict("conflicting-task-changes", collection, "all", su, hub.get(su), fields)
        return set(errors)

    def sync_peer(self, source, target, peer, collection, hub, eligible, prepared, blocked):
        key = collection.key
        destination, other, rows = prepared
        reserved_s = {r["src_uid"] for r in rows}
        reserved_t = {r["dst_uid"] for r in rows}

        # Reserve both sides before running either create path (even in check mode).
        for su in sorted(set(hub) - reserved_s):
            tu = transport_uid(key, peer, su)
            if tu in other or tu in reserved_t:
                self.issue("unmanaged-target-uid-collision", key, peer, su)
                reserved_t.add(tu)
                continue
            reserved_t.add(tu)
            if su not in eligible or su in blocked:
                continue
            if self.check:
                self.counts["would_create_peer_task"] += 1
            else:
                self.store.bind(key, peer, su, tu, "creating-target", project(hub[su].ics), None)
        for tu in sorted(set(other) - reserved_t):
            su = incoming_uid(key, peer, tu)
            if su in hub or su in reserved_s:
                self.issue("unmanaged-hub-uid-collision", key, peer, tu)
                continue
            if self.check:
                self.counts["would_create_hub_task"] += 1
            else:
                try:
                    origin = project(other[tu].ics)
                except (ValueError, TypeError, KeyError) as exc:
                    self.issue(error_code(exc), key, peer, tu)
                    continue
                self.store.bind(key, peer, su, tu, "creating-hub", None, origin)
        for row in self.store.db.execute(
            "SELECT * FROM pairs WHERE source_list=? AND peer=?", (key, peer)
        ).fetchall():
            su = row["src_uid"]
            if su in blocked or (su in hub and su not in eligible):
                continue
            try:
                if row["stage"] == "linked":
                    self.linked(row, source, target, collection, destination, hub, other)
                else:
                    self.complete_creation(row, source, target, collection, destination, hub, other)
                    if row["stage"] == "creating-hub" and su in hub:
                        # An acknowledged returned hub item is safe for the second
                        # peer, even though its cache snapshot preceded this write.
                        eligible.add(su)
            except Exception as exc:
                blocked.add(su)
                if isinstance(exc, ReadbackConflict):
                    self.report_conflict(error_code(exc), collection, peer, su, hub.get(su), exc.fields)
                else:
                    self.issue(error_code(exc), key, peer, su)

    def reserve_deletions(self, coll, hub, prepared, blocked):
        """Keep edits and task creation away from a possible three-way deletion."""
        groups = set()
        for peer, detail in prepared.items():
            if detail is None:
                continue
            for row in detail[2]:
                if row["stage"] != "linked":
                    continue
                su = row["src_uid"]
                if su not in hub or row["dst_uid"] not in detail[1]:
                    blocked.add(su)
                    groups.add(su)
        if self.partial and groups:
            self.issue("deletion-requires-full-run", coll.key)
        if all(prepared.values()):
            self.snapshots.append((coll, hub, prepared))
        elif groups:
            self.issue("deletion-requires-complete-maps", coll.key)

    def deletion_inventory(self):
        """Only full links on all three services can authorize a delete."""
        db = self.store.db
        candidates, seen, locations = [], [], {}
        for coll, hub, prepared in self.snapshots:
            key = coll.key
            all_items = {"nextcloud": hub, **{p: info[1] for p, info in prepared.items()}}
            for side, listing in all_items.items():
                for uid in listing:
                    locations.setdefault((side, uid), set()).add(key)
            rows = {}
            for row in db.execute("SELECT * FROM pairs WHERE source_list=?", (key,)):
                rows.setdefault(row["src_uid"], {})[row["peer"]] = row
            for su, group in rows.items():
                missing = su not in hub or any(r["dst_uid"] not in all_items[p] for p, r in group.items())
                if set(group) != set(prepared) or any(r["stage"] != "linked" for r in group.values()):
                    if missing:
                        self.issue("delete-incomplete-link", key, "all", su)
                    continue
                ids = {"nextcloud": su, **{p: r["dst_uid"] for p, r in group.items()}}
                live = {s: all_items[s][uid] for s, uid in ids.items() if uid in all_items[s]}
                if missing:
                    candidates.append((coll, su, group, ids, live, prepared))
                else:
                    for side, item in live.items():
                        seen.append(
                            (key, su, side, item.uid, item.href, item.etag, metadata_hash(item.ics))
                        )
        if not self.check and not self.issues:
            db.execute("BEGIN IMMEDIATE")
            try:
                db.executemany(
                    """INSERT INTO delete_seen VALUES(?,?,?,?,?,?,?)
                    ON CONFLICT(source_list,src_uid,side) DO UPDATE SET
                    uid=excluded.uid,href=excluded.href,etag=excluded.etag,metadata_hash=excluded.metadata_hash
                    WHERE delete_seen.uid!=excluded.uid OR delete_seen.etag!=excluded.etag
                        OR delete_seen.href!=excluded.href""",
                    seen,
                )
                db.executemany(
                    """UPDATE delete_log SET stage='cancelled',finished=?
                              WHERE source_list=? AND src_uid=? AND stage IN ('pending','applying')""",
                    ((int(time.time()), k, u) for k, u, s, *_ in seen if s == "nextcloud"),
                )
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        return candidates, locations

    def check_deletion(self, source, targets, candidate, locations):
        coll, su, group, ids, live, prepared = candidate
        key = coll.key
        db = self.store.db
        absent = sorted(set(ids) - set(live))
        previous = {
            r["side"]: r
            for r in db.execute("SELECT * FROM delete_seen WHERE source_list=? AND src_uid=?", (key, su))
        }
        op = db.execute(
            """SELECT * FROM delete_log WHERE source_list=? AND src_uid=?
                           AND stage IN ('pending','applying')""",
            (key, su),
        ).fetchone()
        applying = op and op["stage"] == "applying"
        if applying:
            if not set(json.loads(op["missing"])) <= set(absent):
                raise Issue("delete-origin-restored")
        if db.execute("SELECT 1 FROM receipts WHERE source_list=? AND src_uid=?", (key, su)).fetchone():
            raise Issue("delete-pending-write")
        endpoints = {"nextcloud": (source, coll)}
        for peer, target in targets.items():
            dest = prepared[peer][0]
            actual = target.ensure(coll, dest.key, read_only=True)
            if actual != dest:
                raise Issue("delete-destination-changed")
            endpoints[peer] = (target, dest)
        for side, uid in ids.items():
            if locations.get((side, uid), set()) - {key}:
                raise Issue("delete-move-or-duplicate")
            if side in previous and previous[side]["uid"] != uid:
                raise Issue("delete-uid-changed")
        gaps = {}
        for side in absent:
            if side in previous:
                gaps[side] = previous[side]["href"]
            elif applying and side in json.loads(op["revisions"]):
                revision = json.loads(op["revisions"])[side]
                if revision[0] != ids[side]:
                    raise Issue("delete-retry-uid")
                gaps[side] = revision[1]
            else:
                raise Issue("delete-unconfirmed-old-gap")
            api, dest = endpoints[side]
            api.confirm_absent(dest, ids[side], gaps[side])
        revisions = {}
        for side, item in live.items():
            api, dest = endpoints[side]
            current = api.fresh(dest, item)
            baseline = (
                [json.loads(r["hub_base"]) for r in group.values()]
                if side == "nextcloud"
                else [json.loads(group[side]["peer_base"])]
            )
            if any(project(current.ics) != base for base in baseline):
                raise Issue("delete-versus-edit")
            if side in previous:
                p = previous[side]
                if (
                    p["etag"] != current.etag
                    or p["href"] != current.href
                    or p["metadata_hash"] != metadata_hash(item.ics)
                ):
                    raise Issue("delete-versus-revision")
            else:
                raise Issue("delete-unconfirmed-old-gap")
            revisions[side] = [
                current.uid,
                current.href,
                current.etag,
                hashlib.sha256(current.ics).hexdigest(),
            ]
        if applying and any(json.loads(op["revisions"]).get(s) != rev for s, rev in revisions.items()):
            raise Issue("delete-retry-revision")
        return (candidate, endpoints, gaps, revisions, op)

    def apply_deletion(self, plan):
        candidate, endpoints, gaps, revisions, op = plan
        coll, su, group, ids, live, prepared = candidate
        key = coll.key
        db = self.store.db
        now = int(time.time())
        missing = packed(sorted(gaps))
        if (
            self.check
            or not self.delete_limit
            or not self.review_set
            or self.approved_set != self.review_set
        ):
            self.counts["would_delete_tasks"] += 1
            for side in revisions:
                self.counts["would_delete_" + side] += 1
            return
        if (
            op
            and op["stage"] == "pending"
            and (op["missing"] != missing or op["revisions"] != packed(revisions))
        ):
            db.execute("UPDATE delete_log SET stage='cancelled',finished=? WHERE id=?", (now, op["id"]))
            op = None
        if not op:
            oid = db.execute(
                """INSERT INTO delete_log(source_list,src_uid,stage,missing,revisions,observed)
                               VALUES(?,?,'pending',?,?,?)""",
                (key, su, missing, packed(revisions), now),
            ).lastrowid
            op = db.execute("SELECT * FROM delete_log WHERE id=?", (oid,)).fetchone()
        oid = op["id"]
        # A legacy pending/applying intent cannot substitute for a fresh observation
        # under this particular Books & Audio approval.
        if not self.observed or now - self.observed < 15:
            self.counts["pending_deletions"] += 1
            return
        if op["stage"] == "pending":
            if now - op["observed"] < 15:
                self.counts["pending_deletions"] += 1
                return
            # Commit only the operation state and revision identifiers. No
            # task body is saved for DELETE or for retries.
            if (
                db.execute(
                    "UPDATE delete_log SET stage='applying' WHERE id=? AND stage='pending'", (oid,)
                ).rowcount
                != 1
            ):
                raise Issue("delete-retry-state")
        for side in ("vikunja", "opentodo", "nextcloud"):
            if side not in revisions:
                continue
            for missing_side, href in gaps.items():
                api, dest = endpoints[missing_side]
                api.confirm_absent(dest, ids[missing_side], href)
            api, dest = endpoints[side]
            current = api.fresh(dest, live[side])
            if [
                current.uid,
                current.href,
                current.etag,
                hashlib.sha256(current.ics).hexdigest(),
            ] != revisions[side]:
                raise Issue("delete-current-revision")
            api.remove_task(dest, current)
            gaps[side] = current.href
            self.counts["deleted_" + side] += 1
        for side, href in gaps.items():
            api, dest = endpoints[side]
            api.confirm_absent(dest, ids[side], href)
        # Releasing both UID mappings only after all three absences are verified
        # allows a later user-initiated restore to sync as a fresh creation.
        db.execute("BEGIN IMMEDIATE")
        try:
            if (
                db.execute(
                    "DELETE FROM pairs WHERE source_list=? AND src_uid=? AND stage='linked'", (key, su)
                ).rowcount
                != 2
            ):
                raise Issue("delete-binding-count")
            db.execute("DELETE FROM delete_seen WHERE source_list=? AND src_uid=?", (key, su))
            db.execute("UPDATE delete_log SET stage='done',finished=? WHERE id=?", (int(time.time()), oid))
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise
        self.counts["deleted_tasks"] += 1

    def finish_deletions(self, source, targets, collections):
        if self.issues:
            return
        candidates, locations = self.deletion_inventory()
        if not candidates or self.issues:
            return
        self.counts["held_deletions"] = len(candidates)
        if len(candidates) > 3:
            return
        # A collection that went empty may be an unavailable or incorrectly
        # scoped account. Never propagate even the last task automatically.
        affected = {c[0].key for c in candidates}
        if any(
            not hub or any(not detail[1] for detail in peers.values())
            for coll, hub, peers in self.snapshots
            if coll.key in affected
        ):
            return
        if len(self.snapshots) != len(collections) or sorted(
            source.discover(), key=lambda x: x.key
        ) != sorted(collections, key=lambda x: x.key):
            raise Issue("delete-list-set-changed")
        plans = []
        for candidate in candidates:
            try:
                plans.append(self.check_deletion(source, targets, candidate, locations))
            except Exception as exc:
                coll, su, _, _, live, _ = candidate
                self.report_conflict(
                    error_code(exc), coll, "all", su, next(iter(live.values()), None), ["deletion"]
                )
        if self.issues:
            return
        # Authorise only the exact, revision-bound batch that was checked.
        evidence = sorted(
            [candidate[0].key, candidate[1], candidate[0].name, gaps, revisions]
            for candidate, _, gaps, revisions, _ in plans
        )
        self.review_set = hashlib.sha256(packed(evidence).encode()).hexdigest()
        if self.check:
            for candidate, _, _, revisions, _ in plans:
                collection, _, group, _, live, _ = candidate
                detail = self._detail("deletion", collection, next(iter(live.values()), None), revisions)
                if not live:
                    prior = json.loads(next(iter(group.values()))["hub_base"])
                    detail["title"] = re.sub(
                        r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]", " ", str(prior.get("title") or "")
                    )[:512]
                self.deletion_details.append(detail)
        if not self.check:
            if len(plans) > self.delete_limit or self.approved_set != self.review_set:
                return
            self.counts["held_deletions"] = 0
        for plan in plans:
            try:
                self.apply_deletion(plan)
            except Exception as exc:
                coll, su, _, _, live, _ = plan[0]
                self.issue(error_code(exc), coll.key, "all", su, ["deletion"])
                return

    def execute(self, only_list=None):
        self.partial = bool(only_list)
        source, targets = clients(self.config)
        for api in (source, *targets.values()):
            api.allow_write = self.may_write
        if not source.username or set(targets) != {"opentodo", "vikunja"}:
            raise Issue("unexpected-private-sync-topology")
        collections = source.discover()
        keys = [c.key for c in collections]
        if len(set(keys)) != len(keys):
            raise Issue("ambiguous-private-list-identity")
        if only_list:
            collections = [c for c in collections if c.key == only_list]
            if not collections:
                raise Issue("unknown-private-list-key")
        else:
            mapped_keys = {r[0] for r in self.store.db.execute("SELECT DISTINCT source_list FROM maps")}
            for key in sorted(mapped_keys - set(keys)):
                self.issue("linked-source-list-not-returned", key)
        for collection in collections:
            try:
                hub = source.items(collection)
                if self.check:
                    eligible = set(hub)
                else:
                    cached = mirror(source, collection, self.state_dir)
                    eligible = set()
                    for uid, item in hub.items():
                        try:
                            if uid in cached and cached[uid] == project(item.ics):
                                eligible.add(uid)
                        except (ValueError, TypeError, KeyError):
                            pass
                    for uid in set(hub) - eligible:
                        self.issue("mirror-changed-during-scan-retry", collection.key, uid=uid)
                    # If the DAV listing raced a source deletion, never interpret
                    # the stale or absent cache event as permission to delete.
                    for uid in set(cached) - set(hub):
                        self.issue("hub-changed-during-scan-retry", collection.key, uid=uid)
                self.counts["hub_lists"] += 1
                self.counts["hub_tasks"] += len(hub)
                prepared = {}
                for peer, target in targets.items():
                    try:
                        prepared[peer] = self.prepare_peer(target, peer, collection)
                    except Exception as exc:
                        self.issue(error_code(exc), collection.key, peer)
                if len(prepared) != len(targets):
                    # An unknown peer may contain an edit to the very same field.
                    # Resume this list when all peers can establish their snapshot.
                    continue
                blocked = self.prior_writes(source, targets, collection, hub, prepared)
                self.reserve_deletions(collection, hub, prepared, blocked)
                blocked.update(self.blocked_items(collection, hub, prepared, blocked))
                for peer, details in prepared.items():
                    if details is None:
                        continue
                    try:
                        self.sync_peer(
                            source, targets[peer], peer, collection, hub, eligible, details, blocked
                        )
                    except Exception as exc:
                        self.issue(error_code(exc), collection.key, peer)
            except Exception as exc:
                self.issue(error_code(exc), collection.key)
        if not only_list:
            self.finish_deletions(source, targets, collections)

    def may_write(self, method):
        if self.check or self.permit is None:
            return False
        if method == "DELETE" and (
            not self.review_set or self.approved_set != self.review_set or not self.delete_limit
        ):
            return False
        return self.permit(method)
