"""Only isolated, synthetic metadata and temporary fixture files."""
import copy
import contextlib
import json
import sqlite3
import unittest
from unittest.mock import Mock, patch

import arr31 as arr
import imports25
import music22
import music_blocks32 as blocks
import music_defects
import test_arr31 as fixtures
from lidarr29_engine import indexer, sab_history
from music_audio import Review, digest


class BlockOnly(unittest.TestCase):
    call = fixtures.Queue.call
    go = fixtures.Queue.go
    sample = fixtures.Queue.sample
    age = fixtures.Queue.age
    save = fixtures.Queue.save
    queue = fixtures.Queue.queue

    def setUp(self):
        fixtures.Queue.setUp(self)
        self.row = self.api.queue()[0]
        self.event = self.api.pages("history")[0]
        self.event["data"]["guid"] = "https://private.invalid/?apikey=never-print"
        self.original = copy.deepcopy(self.row)
        self.before = self.file.read_bytes()
        self.api.call.side_effect = AssertionError("Unexpected Lidarr write")
        for target in ("music_defects.delete", "arr31.request", "imports25_clients.execute"):
            trap = patch(target, side_effect=AssertionError("Unexpected remote mutation"))
            trap.start()
            self.addCleanup(trap.stop)

    def prepare(self):
        self.go("settings", confirm=True, options=dict(queue="block", when="always"))
        plan = self.go("prepare", kind="queue")
        self.assertIn("Warteschlange und Client behalten", plan["rows"][0]["detail"])
        self.go("confirm", key=plan["key"], phrase=plan["phrase"], confirm=True)
        return plan

    def commit(self):
        self.prepare()
        self.assertTrue(arr.tick(self.db, self.api, self.ctx))
        locked = self.go("state")["blocks"]
        self.assertEqual(len(locked), 1)
        return locked[0]

    def tearDown(self):
        self.api.call.assert_not_called()
        self.assertFalse(any(c.args[0] == "blocklist" for c in self.api.pages.call_args_list))
        self.assertEqual(self.file.read_bytes(), self.before)

    def test_scheduled_legacy_retry_never_changes_queue_or_starts_search(self):
        opts = dict(arr.OPTIONS, queue="block", when="always", retry=True, auto_clean=True)
        self.db.put(arr.CONFIG, dict(scope=arr.scope(self.db, self.ctx), options=opts))
        self.db.put("arr31.schedule", dict(queue=self.now))
        self.assertFalse(self.go("state")["options"]["retry"])
        self.assertTrue(arr.tick(self.db, self.api, self.ctx))
        self.assertTrue(arr.tick(self.db, self.api, self.ctx))
        self.assertEqual(self.api.queue.return_value, [self.original])
        self.assertEqual(self.db.job(self.job["id"])["status"], "stopped")
        self.assertEqual(len(self.go("state")["blocks"]), 1)
        self.db.put("arr31.schedule", dict(queue=self.now))
        arr.tick(self.db, self.api, self.ctx)
        self.assertEqual(len(self.go("state")["jobs"]), 1)
        self.assertTrue(self.db.get(arr.CONFIG)["options"]["retry"])

    def test_legacy_import_maintenance_and_client_removal_option(self):
        self.save(dry=False, when="always", block_policy="block", scope="queue",
                  replace=True, remove_client=True)
        plan = self.call("preview")
        first = plan["rows"][0]
        self.assertEqual(first["mode"], "block")
        self.assertFalse(first["client_delete"])
        self.call("apply", token=plan["token"], keys=[first["key"]], confirm=True)
        imports25.tick(self.db, self.api, self.ctx, self.now + 1)
        self.assertEqual(self.api.queue.return_value, [self.original])
        self.assertEqual(len(self.go("state")["blocks"]), 1)
        self.save(dry=False, when="always", block_policy="both", scope="queue")
        self.assertEqual(self.call("preview")["rows"], [])

    def test_changed_guid_cancels_even_if_history_id_is_unchanged(self):
        self.prepare()
        self.event["data"]["guid"] = "another"
        self.assertTrue(arr.tick(self.db, self.api, self.ctx))
        self.assertEqual(self.go("state")["blocks"], [])
        self.assertEqual(self.db.job(self.job["id"])["status"], "review")

    def test_ambiguous_grab_and_dry_run_never_reach_commit(self):
        self.save(dry=True)
        self.go("settings", confirm=True, options=dict(queue="block", when="always"))
        plan = self.go("prepare", kind="queue")
        self.assertRaises(Review, self.go, "confirm", key=plan["key"], phrase=plan["phrase"], confirm=True)
        self.api.pages("history").append(dict(self.event, id=126))
        self.assertRaises(Review, self.go, "prepare", kind="queue")
        self.assertEqual(self.go("state")["blocks"], [])

    def test_scope_and_explicit_unlock_are_persistent_and_private(self):
        entry = self.commit()
        self.assertNotIn("never-print", json.dumps(self.go("state")))
        self.assertNotIn("never-print", str(blocks.active(self.db)))
        self.assertNotIn("outputPath", json.dumps(entry))
        self.assertEqual(entry["kind"], "Indexer und GUID")
        self.db.put("config", self.db.config)
        with contextlib.closing(sqlite3.connect(self.root / "music.sqlite", isolation_level=None)) as conn:
            self.db.db.backup(conn)
            self.db = music22.Store(conn)
            self.assertEqual(self.go("state")["blocks"], [entry])
            self.assertEqual(blocks.active(self.db), blocks.read_index(self.root, self.db.config["url"]))
            self.db.config["secret"] = "sealed-new"
            self.assertEqual(self.go("state")["blocks"], [entry])
            self.assertEqual(blocks.active(self.db, "http://other:8686"), {})
            self.assertRaises(Review, self.go, "unblock", id=entry["id"], proof="stale", confirm=True)
            data = dict(id=entry["id"], proof=entry["proof"])
            self.assertRaises(Review, self.go, "unblock", **data)
            self.assertEqual(self.go("unblock", **data, confirm=True)["blocks"], [])
            self.assertRaises(Review, self.go, "unblock", **data, confirm=True)
            self.assertEqual(self.db.job(self.job["id"])["status"], "stopped")
            self.assertEqual(self.api.queue.return_value, [self.original])

    def test_regrab_checks_release_not_artist_album_or_display_title(self):
        self.commit()
        again = dict(self.row, downloadId="new", id=145)
        self.event.update(downloadId="new", id=891)
        self.assertRaisesRegex(Review, "lokal gesperrt", blocks.check, self.db, again, api=self.api)
        self.event["data"]["guid"] = "different"
        blocks.check(self.db, again, api=self.api)
        self.event["data"].pop("guid")
        self.assertRaisesRegex(Review, "nicht eindeutig", blocks.check, self.db, again, api=self.api)
        blocks.check(self.db, dict(again, indexer="other"), api=self.api)
        blocks.check(self.db, dict(again, artistId=17), api=self.api)

    def test_torrent_hash_and_publication_fallback(self):
        torrent = dict(self.row, protocol="torrent", downloadId="A"*40)
        claim = blocks.proof(torrent, dict(self.event, downloadId="A"*40))
        self.assertTrue(blocks.matches({"a":claim}, dict(torrent, downloadId="a"*40, indexer="other")))
        self.assertFalse(blocks.matches({"a":claim}, dict(torrent, downloadId="B"*40)))
        self.event["data"].pop("guid")
        self.event["data"]["publishedDate"] = "2026-03-01T04:05:06Z"
        self.commit()
        candidate = dict(self.row, downloadId="new", publishDate="2026-03-01T05:05:06+01:00")
        self.assertTrue(blocks.matches(blocks.active(self.db), candidate))
        self.assertFalse(blocks.matches(blocks.active(self.db), dict(candidate, size=34)))

    def test_loose_title_is_never_used_as_a_block(self):
        self.event["data"].pop("guid")
        self.assertIn("Einzelner Download", self.commit()["kind"])
        blocks.check(self.db, dict(self.row, downloadId="other"), api=self.api)
        self.assertRaises(Review, blocks.check, self.db, self.row, api=self.api)

    def test_existing_defect_automation_and_direct_import_respect_local_blocks(self):
        self.save(dry=False, when="always", block_policy="block")
        job = dict(self.job, defect={}, plan=dict(history=[123], mbid="test"))
        with self.assertRaisesRegex(Review, "Lokale Sperrregel"):
            music_defects.quarantine(self.db, self.api, self.ctx, job, self.now)
        self.commit()
        self.assertRaisesRegex(Review, "lokal gesperrt", music22.process, self.db, self.api, self.ctx, self.job)
        self.assertRaises(Review, blocks.guard_path, self.db, self.row["outputPath"]+"/test.flac")
        blocks.guard_path(self.db, self.row["outputPath"]+"-another/test.flac")
        self.assertEqual(blocks.reserved(self.db), {2})
        self.assertEqual(blocks.reserved(self.db, "http://other:8686"), set())

    def test_mcp_scope_checks_resolved_target_for_preview_and_handoff(self):
        self.commit()
        def verify(tool, target, service="lidarr", **args):
            blocks.check_tool(self.db, self.ctx, self.db.config,
                              dict(service=service, target=service+":"+target), args, tool)
        self.assertRaises(Review, verify, "trigger_search", "7", albums=["2"])
        verify("trigger_search", "7", albums=["24"])
        verify("trigger_search", "15")
        self.assertRaises(Review, verify, "grab_release", self.event["data"]["guid"])
        verify("grab_release", "different")
        self.assertRaises(Review, verify, "remove_queue_item", "14")
        self.assertRaises(Review, verify, "retry_download", "retry/download", "sabnzbd")
        verify("remove_queue_item", "14", "sonarr")

    def test_native_download_is_stopped_before_any_outbound_request(self):
        row = dict(self.row, downloadId="tidarr_nzo_42")
        proof = blocks.proof(row, dict(self.event, downloadId=row["downloadId"]))
        self.assertTrue(blocks.matches({"a":proof}, {"guid":"42-lossless"}))
        self.assertFalse(blocks.matches({"a":proof}, {"guid":"43-lossless"}))
        guard = indexer.DownloadGuard(Mock(url=self.db.config["url"]), 60)
        guard.music_root = self.root
        body = b'<meta type="title">Tidarr Album 42|hires_lossless</meta>'
        with patch.object(blocks, "read_index", return_value={"a": proof}), patch.object(sab_history,"_native") as out:
            self.assertEqual(guard.local_blocks(), {"42"})
            self.assertEqual(sab_history._submit("/api", body, [], {}, guard)[0], 409)
            out.assert_not_called()

    def test_existing_defect_automation_checks_unabridged_messages(self):
        self.go("settings", confirm=True, options=dict(queue="block", when="missing"))
        self.row["statusMessages"] = [dict(title="Warnung", messages=["Album has missing tracks"])]
        stored = music22.queue_record(self.row)
        self.assertTrue(blocks.local_policy(self.db, self.ctx, stored, api=self.api))
        self.row["title"] = "Stale"
        self.assertRaises(Review, blocks.local_policy, self.db, self.ctx, stored, api=self.api)
