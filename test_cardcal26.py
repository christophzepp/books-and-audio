"""Offline adoption, DAV contract and the four scenarios of the fork's acceptance runner."""

import importlib.util
import json
import os
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from cryptography.fernet import Fernet

import cardcal26 as c
from operations22 import Operations

HAS_ICAL = bool(importlib.util.find_spec("icalendar"))
if HAS_ICAL:
    from cardcal26_engine import davio as dav
    from cardcal26_engine import worker as w
    from cardcal26_engine.engine import apply_patch, new_task, project


class Peer:
    """Strict in-memory resource. The engine is real and must present current revisions."""

    username = "test-user"

    def __init__(self, key):
        self.key = key
        self.collection = dav.Collection(key, "private-title", "http://test/" + key + "/")
        self.created = key == "hub"
        self.rows = {}
        self.serial = 0
        self.mutations = []

    def discover(self):
        return [self.collection]

    def ensure(self, source, mapped_key, read_only=False, old_source_name=None):
        if not self.created:
            if read_only:
                return None
            self.created = True
        return self.collection

    def items(self, coll):
        return self.rows.copy()

    def fresh(self, coll, previous):
        if self.rows.get(previous.uid) != previous:
            raise dav.ConcurrentChange("dav-precondition", 412)
        return previous

    def put(self, coll, uid, ics, previous):
        if self.rows.get(uid) != previous:
            raise dav.ConcurrentChange("dav-precondition", 412)
        self.serial += 1
        self.mutations.append("PUT")
        item = dav.Item(uid, self.collection.url + uid + ".ics", f'"{self.serial}"', ics)
        self.rows[uid] = item
        return item

    def add(self, uid):
        raw = new_task(uid, {"title": "private-A"})
        raw = raw.replace(
            b"END:VTODO", b"PERCENT-COMPLETE:35\r\nX-VDIRSYNCER-ACCEPTANCE:preserve\r\nEND:VTODO"
        )
        self.put(self.collection, uid, raw, None)

    def edit(self, **change):
        current = next(iter(self.rows.values()))
        return self.put(self.collection, current.uid, apply_patch(current.ics, change), current)

    def confirm_absent(self, coll, uid, href):
        if uid in self.rows:
            raise dav.SyncError("dav-uid-reappeared")

    def remove_task(self, coll, current):
        self.fresh(coll, current)
        self.rows.pop(current.uid)
        self.mutations.append("DELETE")


@unittest.skipUnless(HAS_ICAL, "icalendar dependency missing")
class PrivateTasks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.state = self.root / "tasks"
        self.state.mkdir(mode=0o700)
        self.db = self.state / "state.sqlite"
        self.store = w.Store(self.db)
        self.addCleanup(self.store.db.close)
        self.db.chmod(0o600)
        self.hub = Peer("hub")
        self.a = Peer("opentodo")
        self.b = Peer("vikunja")
        self.targets = {"opentodo": self.a, "vikunja": self.b}
        self.enterContext(patch.object(w, "clients", return_value=(self.hub, self.targets)))
        self.enterContext(
            patch.object(
                w,
                "mirror",
                side_effect=lambda source, *args: {k: project(v.ics) for k, v in source.rows.items()},
            )
        )
        self.now = 20000000
        self.ops = Operations(self.root / "ops", Fernet.generate_key(), clock=lambda: self.now)
        folder = self.root / "keys"
        folder.mkdir(mode=0o700)
        self.config = self.root / "sync.json"
        self.cfg = {}
        for name in c.PEERS:
            self.cfg[name] = {"url": "http://" + name, "username": "private-user"}
            for key in ("password_file", "api_token_file"):
                if key == "api_token_file" and name == "nextcloud":
                    continue
                path = folder / (name + key)
                path.write_text("private-credential")
                path.chmod(0o400)
                self.cfg[name][key] = str(path)
        self.cfg["opentodo"]["workspace_id"] = "private-workspace"
        self.cfg["vikunja"]["parent_id"] = 1
        self.config.write_text(json.dumps(self.cfg))
        self.config.chmod(0o600)
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "BA_CARDCAL26": "1",
                    "SYNC_CONFIG": str(self.config),
                    "SYNC_STATE_DIR": str(self.state),
                    "TASK_SYNC_INTERVAL": "300",
                    "VIKUNJA_SERVICE_TIMEZONE": "GMT",
                },
            )
        )
        self.enterContext(patch.object(c, "SECRETS", folder))
        self.mounts = {self.config: {"ro"}, self.state: {"rw"}, folder: {"ro"}}
        self.enterContext(patch.object(c, "_mounts", return_value=self.mounts))
        self.enterContext(patch.object(c.shutil, "which", return_value="vdirsyncer"))

    def flow(self, check=False, limit=0, approved=""):
        job = w.Run(
            self.store,
            self.state,
            check,
            config={},
            delete_limit=limit,
            approved_set=approved,
            permit=lambda _: True,
        )
        job.execute()
        return job

    def success(self, **kwargs):
        job = self.flow(**kwargs)
        self.assertEqual(job.issues, [])
        return job

    def status(self):
        view = c.handle("state", {}, self.ops)
        self.assertNotIn("private-", json.dumps(view))
        return view

    def api(self, action, **kw):
        return c.handle(action, {"confirm": True, "revision": self.status()["revision"], **kw}, self.ops)

    def activate(self, **kw):
        return self.api("settings", enabled=True, **{"backup": True, "exclusive": True, **kw})

    def perform(self, action):
        self.api(action)
        return c.tick(self.ops)

    def verify_hub(self, title, description=""):
        raw = self.hub.rows["uid"].ics
        self.assertIn(b"PERCENT-COMPLETE:35", raw)
        self.assertIn(b"X-VDIRSYNCER-ACCEPTANCE:preserve", raw)
        self.assertEqual(project(raw)["title"], title)
        self.assertEqual(project(raw)["description"], description)

    def populate(self, n=1):
        for i in range(n):
            self.hub.add("uid" if i == 0 else f"id{i}")
        self.success()
        self.success()

    def test_new_empty_lists(self):
        self.assertEqual(self.success(check=True).counts["would_create_peer_lists"], 2)
        self.assertFalse(self.a.created or self.b.created)
        self.success()
        self.assertTrue(self.a.created and self.b.created)
        self.assertEqual(self.a.rows, self.b.rows)
        self.assertFalse(self.b.rows)
        self.assertEqual(self.status()["mappings"], 2)

    def test_opentodo_title_preserves_original_progress(self):
        self.populate()
        self.a.edit(title="private-B")
        self.success()
        self.verify_hub("private-B")
        self.assertEqual(project(next(iter(self.b.rows.values())).ics)["title"], "private-B")

    def test_vikunja_note_and_conditional_writes(self):
        self.populate()
        self.b.edit(description="private-note")
        self.success()
        self.verify_hub("private-A", "private-note")
        client = dav.Vikunja(self.cfg["vikunja"])
        coll = client.issue(dav.Collection("task", "T", "http://vikunja/tasks/"))
        previous = dav.Item("uid", "http://vikunja/tasks/uid.ics", '"7-1"', self.hub.rows["uid"].ics)
        with (
            patch.object(client, "confirm_revision"),
            patch.object(client.session, "request", return_value=Mock(status_code=412)) as send,
        ):
            with self.assertRaises(dav.SyncError):
                client.put(coll, "uid", previous.ics, None)
            send.assert_not_called()
            client.allow_write = lambda _: True
            for old, header, value in ((None, "If-None-Match", "*"), (previous, "If-Match", '"7-1"')):
                with self.assertRaises(dav.ConcurrentChange):
                    client.put(coll, "uid", previous.ics, old)
                self.assertEqual(send.call_args.kwargs["headers"][header], value)
                self.assertFalse(send.call_args.kwargs["allow_redirects"])
            with self.assertRaises(dav.SyncError):
                client.request("GET", "http://elsewhere/tasks/")

    def test_conflict_and_manual_resolution(self):
        self.populate()
        self.a.edit(title="private-C")
        self.b.edit(title="private-D")
        self.activate()
        report = self.perform("check")
        self.assertEqual(report["status"], "review")
        self.assertEqual(self.status()["conflicts"], 1)
        self.assertTrue(self.status()["detailsAvailable"])
        self.assertEqual(
            self.api("details")["items"],
            [
                dict(
                    kind="conflict",
                    title="private-A",
                    list="private-title",
                    targets=["nextcloud", "opentodo", "vikunja"],
                    fields=["title"],
                )
            ],
        )
        self.assertFalse(self.status()["checked"])
        self.verify_hub("private-A")
        self.a.edit(title="private-E")
        self.b.edit(title="private-E")
        self.assertEqual(self.perform("check")["status"], "ok")
        self.assertEqual(self.perform("once")["status"], "ok")
        self.verify_hub("private-E")

    def test_check_does_not_change_live_state_or_maps(self):
        self.populate()
        (self.state / "schedule-enabled").write_text("legacy")
        before = self.db.read_bytes()
        self.a.edit(title="private-changed")
        self.assertTrue(self.status()["legacyAutomatic"])
        self.assertIsNone(c.tick(self.ops))
        self.assertFalse(self.status()["enabled"])
        with self.assertRaises(ValueError):
            self.activate(exclusive=False)
        with self.assertRaises(ValueError):
            self.activate(backup=False)
        self.activate()
        with self.assertRaises(ValueError):
            self.activate(automatic=True)
        with self.assertRaises(ValueError):
            self.api("once")
        self.assertEqual(self.perform("check")["counts"]["would_update_hub"], 1)
        self.assertEqual(self.db.read_bytes(), before)
        self.verify_hub("private-A")
        self.assertTrue(self.status()["checked"])
        self.assertEqual(self.status()["links"], 2)
        self.activate(automatic=True, interval=60)
        self.now += 59
        self.assertIsNone(c.tick(self.ops))
        self.now += 1
        self.assertEqual(c.tick(self.ops)["status"], "ok")
        self.verify_hub("private-changed")
        self.assertEqual(self.status()["next"], self.now + 60)
        self.api("settings", enabled=False)
        self.now += 90
        self.assertIsNone(c.tick(self.ops))
        self.assertTrue(self.status()["legacyAutomatic"])

    def test_stale_revisions_and_replaced_profiles(self):
        self.populate()
        revision = self.status()["revision"]
        self.activate()
        with self.assertRaises(ValueError):
            self.api("check", revision=revision)
        self.perform("check")
        self.now += 86400
        self.assertFalse(self.status()["checked"])
        with self.assertRaises(ValueError):
            self.api("once")
        self.perform("check")
        self.api("once")
        self.cfg["vikunja"]["parent_id"] = "2"
        self.config.write_text(json.dumps(self.cfg))
        self.assertEqual(c.tick(self.ops)["status"], "error")
        self.assertFalse(self.status()["ready"])
        self.api("settings", enabled=False)
        self.assertFalse(self.status()["ready"])

    def test_reject_insecure_mounts_and_blank_state(self):
        self.assertFalse(self.status()["ready"])
        self.populate()
        self.assertTrue(self.status()["ready"])
        self.mounts[self.config] = {"rw"}
        self.assertFalse(self.status()["ready"])
        self.mounts[self.config] = {"ro"}
        self.state.chmod(0o755)
        self.assertFalse(self.status()["ready"])
        self.state.chmod(0o700)
        path = Path(self.cfg["vikunja"]["password_file"])
        path.unlink()
        path.symlink_to(self.cfg["nextcloud"]["password_file"])
        self.assertFalse(self.status()["ready"])
        with patch.dict(os.environ, {"BA_CARDCAL26": "0"}):
            self.assertFalse(self.status()["ready"])

    def test_lock_and_failed_job_no_replay(self):
        self.populate()
        self.activate()
        self.perform("check")
        with c._lock(self.state / "run.lock"):
            self.assertEqual(self.perform("once")["issues"][0]["code"], "already-running")
        self.assertFalse(self.status()["checked"])
        self.assertIsNone(c.tick(self.ops))
        self.api("check")
        self.now += 601
        self.assertEqual(c.tick(self.ops)["status"], "error")

    def test_holds_unapproved_and_bulk_or_empty(self):
        self.populate(5)
        del self.hub.rows["uid"]
        self.activate()
        with patch.dict(os.environ, {"SYNC_CONFIRMED_HUB_DELETIONS": '["bad"]'}):
            self.assertEqual(self.perform("check")["counts"]["held_deletions"], 1)
            self.assertTrue(self.status()["deleteReady"])
            with self.assertRaises(ValueError):
                self.activate(deletions=True)
            self.assertEqual(self.perform("once")["counts"]["held_deletions"], 1)
        self.assertNotIn("DELETE", self.a.mutations)
        self.hub.rows.clear()
        self.assertEqual(self.perform("check")["counts"]["held_deletions"], 5)
        self.assertFalse(self.status()["deleteReady"])
        self.perform("once")
        self.assertNotIn("DELETE", self.a.mutations)

    def test_last_task_never_auto_deleted(self):
        self.populate()
        self.hub.rows.clear()
        self.assertFalse(self.success(check=True).review_set)

    def test_bound_delete_needs_two_observations(self):
        self.populate(2)
        del self.hub.rows["uid"]
        self.activate()
        self.perform("check")
        with self.assertRaises(ValueError):
            self.activate(deletions=True, deletePhrase=c.DELETE_PHRASE)
        self.assertEqual(
            self.api("details")["items"],
            [
                dict(
                    kind="deletion",
                    list="private-title",
                    title="private-A",
                    targets=["opentodo", "vikunja"],
                    fields=[],
                )
            ],
        )
        self.activate(deletions=True, deletePhrase=c.DELETE_PHRASE)
        with patch.object(w.time, "time", side_effect=lambda: self.now):
            self.assertEqual(self.perform("once")["counts"]["pending_deletions"], 1)
            self.assertEqual(self.status()["pending"], 1)
            self.assertNotIn("DELETE", self.a.mutations)
            self.now += 16
            self.assertEqual(self.perform("once")["counts"]["deleted_tasks"], 1)
        self.assertFalse(self.status()["deletions"])
        self.assertEqual(self.status()["pending"], 0)
        self.assertEqual(self.status()["links"], 2)
        self.assertEqual(self.a.mutations.count("DELETE"), 1)
        self.assertEqual(self.b.mutations.count("DELETE"), 1)

    def test_different_deletion_set_requires_fresh_approval(self):
        self.populate(3)
        del self.hub.rows["uid"]
        self.activate()
        self.perform("check")
        self.api("details")
        self.activate(deletions=True, deletePhrase=c.DELETE_PHRASE, deleteLimit=3)
        del self.hub.rows["id1"]
        self.assertEqual(self.perform("once")["counts"]["held_deletions"], 2)
        self.assertFalse(self.status()["deletions"])
        self.assertNotIn("DELETE", self.a.mutations)

    def test_private_preview_expires_is_encrypted_and_ignores_notes(self):
        self.populate(2)
        self.hub.edit(description="never reveal body")
        self.success()
        del self.hub.rows["uid"]
        self.activate()
        self.perform("check")
        revision = self.status()["revision"]
        self.assertTrue(self.status()["detailsAvailable"])
        self.assertFalse(self.status()["detailsViewed"])
        with self.assertRaises(ValueError):
            self.api("details", confirm=False)
        detail = self.api("details")
        self.assertEqual(revision, detail["revision"])
        self.assertTrue(self.status()["detailsViewed"])
        self.assertNotIn("never reveal body", json.dumps(detail))
        self.assertNotIn("uid", json.dumps(detail))
        with self.ops.transaction(False) as con:
            contents = con.execute("SELECT v FROM kv WHERE k=?", (c.DETAILS,)).fetchone()[0]
            self.assertNotIn(b"private-A", contents)
        self.now += 901
        self.assertFalse(self.status()["detailsAvailable"])
        with self.assertRaises(ValueError):
            self.api("details")
        with self.assertRaises(ValueError):
            self.activate(deletions=True, deletePhrase=c.DELETE_PHRASE)
        c.tick(self.ops)
        self.assertEqual(self.ops.get(c.DETAILS), [])
        self.perform("check")
        self.api("details")
        self.api("check")
        self.assertEqual(self.ops.get(c.DETAILS), [])
        self.assertFalse(self.status()["detailsViewed"])

    def test_lost_write_readback_is_blocked(self):
        self.populate()
        self.a.edit(title="new")
        original = self.hub.put

        def wrong(*args):
            original(*args)
            return self.hub.edit(title="unexpected")

        with patch.object(self.hub, "put", side_effect=wrong):
            self.assertTrue(self.flow().issues)
        self.assertEqual(self.status()["pending"], 1)
        self.assertTrue(self.flow(check=True).issues)
        self.assertEqual(self.status()["pending"], 1)

    def test_daily_run_renews_check_without_silently_replaying_outage(self):
        self.populate()
        self.activate()
        self.perform("check")
        self.activate(interval=86400, automatic=True)
        self.now += 86401
        self.assertEqual(c.tick(self.ops)["action"], "check")
        self.assertEqual(c.tick(self.ops)["action"], "once")
        self.now += 90000
        self.assertEqual(c.tick(self.ops)["status"], "error")
        self.assertFalse(self.status()["automatic"])

    def test_no_reset_of_links_or_legacy_deletion_approval(self):
        self.populate(2)
        self.activate()
        del self.hub.rows["uid"]
        self.perform("check")
        self.api("details")
        self.activate(deletions=True, deletePhrase=c.DELETE_PHRASE)
        self.perform("once")
        self.store.db.execute("UPDATE delete_log SET observed=0")
        self.perform("check")
        self.api("details")
        self.activate(deletions=True, deletePhrase=c.DELETE_PHRASE)
        self.assertEqual(self.perform("once")["counts"]["pending_deletions"], 1)
        self.assertNotIn("DELETE", self.a.mutations)
        self.store.db.execute("DELETE FROM pairs WHERE src_uid='uid'")
        self.assertFalse(self.status()["ready"])

    def test_mirror_symlink_rejected_before_sync(self):
        self.populate()
        self.activate()
        self.perform("check")
        (self.state / "mirrors").symlink_to(self.root)
        self.assertEqual(self.perform("once")["status"], "error")
        self.assertFalse(self.status()["checked"])

    def test_approval_is_rechecked_before_network_writes(self):
        self.populate()
        self.activate()
        self.perform("check")

        def verify(job):
            self.assertTrue(job.may_write("PUT"))
            self.assertFalse(job.may_write("DELETE"))
            self.api("settings", enabled=False)
            self.assertFalse(job.may_write("PUT"))

        with patch.object(w.Run, "execute", verify):
            self.assertEqual(self.perform("once")["issues"][0]["code"], "approval-withdrawn")
        self.assertFalse(self.status()["enabled"])

    def test_health_is_local(self):
        self.ops.put(c.HEART, {"pid": 17, "at": self.now})
        self.assertTrue(c.healthy(self.ops, 17))
        self.assertFalse(c.healthy(self.ops, 18))
        self.now += 65
        self.assertFalse(c.healthy(self.ops, 17))

    def test_discovery_only_owned_writable_vtodo(self):
        source = dav.Nextcloud(self.cfg["nextcloud"])

        def entry(name, owner="private-user", rights="write", kind="VTODO"):
            return f"""<d:response><d:href>/remote.php/dav/calendars/private-user/{name}/</d:href>
            <d:propstat><d:status>HTTP/1.1 200 OK</d:status><d:prop>
            <d:resourcetype><d:collection/><c:calendar/></d:resourcetype>
            <d:owner><d:href>/remote.php/dav/principals/users/{owner}/</d:href></d:owner>
            <d:displayname>List</d:displayname>
            <d:current-user-privilege-set><d:privilege><d:{rights}/></d:privilege></d:current-user-privilege-set>
            <c:supported-calendar-component-set><c:comp name="{kind}"/></c:supported-calendar-component-set>
            </d:prop></d:propstat></d:response>"""

        xml = (
            '<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
            + entry("mine")
            + entry("event", kind="VEVENT")
            + entry("readonly", rights="read")
            + entry("foreign", owner="other")
            + "</d:multistatus>"
        )
        with patch.object(source, "xml", return_value=Mock(content=xml.encode())):
            self.assertEqual([x.key for x in source.discover()], ["mine"])

    def test_shared_project_and_ambiguous_permissions_are_rejected(self):
        client = dav.Vikunja(self.cfg["vikunja"])
        client.link_sharing = True
        member = Mock()
        member.json.side_effect = [[], [], [{"id": 1}]]
        with patch.object(client, "api", return_value=member), self.assertRaises(dav.SyncError):
            client.private({"id": 123, "owner": {"username": "private-user"}})
        with self.assertRaises(dav.SyncError):
            dav.private_members(
                {"ownerId": 1, "role": "owner", "members": [{"userId": 1}, {"userId": 2}]}, 1
            )
        with self.assertRaises(dav.SyncError):
            dav.empty_list({}, "invites")

    def test_remote_deleted_vs_edited(self):
        self.populate(2)
        self.a.edit(title="unexpected")
        del self.hub.rows["uid"]
        self.activate()
        self.assertEqual(self.perform("check")["status"], "review")
        self.assertFalse(self.status()["deleteReady"])
        self.assertEqual(self.api("details")["items"][0]["kind"], "conflict")
        self.assertNotIn("DELETE", self.a.mutations)


@unittest.skipUnless(
    HAS_ICAL and importlib.util.find_spec("vdirsyncer"), "vdirsyncer CLI dependency missing"
)
class MirrorCLI(unittest.TestCase):
    def test_real_vdirsyncer_readonly_without_remote_access(self):
        # Only the transport is replaced. Perform discovery and synchronization
        # through vdirsyncer's actual CLI, configuration reader and file backend.
        from subprocess import PIPE, run

        with tempfile.TemporaryDirectory() as name:
            path = Path(name).resolve()
            password = path / "test-password"
            password.write_text("fixture-password")
            source = dav.Nextcloud(
                {"url": "http://hub", "username": "fixture", "password_file": str(password)}
            )
            collection = dav.Collection("list", "test", "http://hub/list/")
            raw = new_task("task", {"title": "Test"})
            xml = (
                '<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:response><d:href>/list/test.ics</d:href><d:propstat><d:prop><d:getcontenttype>text/calendar</d:getcontenttype><d:getetag>"1"</d:getetag><c:calendar-data>'
                + raw.decode()
                + "</c:calendar-data></d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response></d:multistatus>"
            )
            script = textwrap.dedent(f"""
                import socket
                def offline(*a,**kw):
                    raise AssertionError('No real connections in this test')
                socket.socket.connect = socket.getaddrinfo = offline
                from types import SimpleNamespace
                from vdirsyncer.storage.dav import DAVSession
                from vdirsyncer.cli import app
                async def read():
                    return {xml.encode()!r}
                async def report(self,method,path,**options):
                    assert method=='REPORT'
                    assert self.url=='http://hub/list/'
                    if b'calendar-query' in options['data']:
                        assert b'VTODO' in options['data']
                    return SimpleNamespace(content=SimpleNamespace(read=read))
                DAVSession.request=report
                app(prog_name='vdirsyncer')
            """)
            calls = []

            def real(args, **kw):
                self.assertEqual(args[0], "vdirsyncer")
                calls.append(args[3])
                kw.update(stderr=PIPE, stdout=PIPE, timeout=25)
                proc = run([sys.executable, "-c", script, *args[1:]], **kw)
                self.assertEqual(proc.returncode, 0, proc.stderr.decode()[-1500:])
                return proc

            with patch.object(w.subprocess, "run", side_effect=real):
                items = w.mirror(source, collection, path)
            self.assertEqual(calls, ["discover", "sync"])
            self.assertEqual(items, {"task": project(raw)})
            conf = next(path.rglob("vdirsyncer.conf")).read_text()
            self.assertIn("read_only = true", conf)
            self.assertNotIn("fixture-password", conf)
