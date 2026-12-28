"""Local music studio and device tests. No media or external accounts needed."""

import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import discovery25_samples as clips
import music22
import providers31 as catalog
import test_providers31 as providers
import test_samples31 as samples


class Device(unittest.TestCase):
    setUp = providers.Providers.setUp
    runop = providers.Providers.runop
    state = providers.Providers.state
    change = providers.Providers.change

    def test_account_edit_cannot_erase_newer_credentials_or_unrelated_search(self):
        def match():
            return self.runop("list", {})["sources"]["streamrip"]["profile_revision"]

        uri = "https://library.invalid/tidal31/callback"
        before = match()
        with music22.database(self.ctx) as db:
            db.put("suggestions", {"source": "web", "batch": "keep"})
        self.change("start", client="app", redirect=uri, pair=True)
        self.change("cancel")
        self.assertEqual(match(), before)
        with patch.object(catalog, "read_json", return_value={"id": 38}):
            self.change("deezer", access="fictional")
        after = match()
        self.assertNotEqual(before, after)
        for command in [{"forget": True}, {"forget_access": True}]:
            with self.assertRaisesRegex(ValueError, "inzwischen geändert"):
                self.runop("save", dict(source="streamrip", profile_revision=before, **command))
        self.assertIn("deezer", self.state()["linked"])
        with music22.database(self.ctx) as db:
            self.assertEqual(db.get("suggestions")["batch"], "keep")
            db.put("suggestions", {"source": "streamrip", "batch": "active"})
        self.change("start", client="app", redirect=uri)
        self.change("cancel")
        with music22.database(self.ctx) as db:
            self.assertEqual(db.get("suggestions")["batch"], "active")
        self.change("forget", service="deezer")
        with music22.database(self.ctx) as db:
            self.assertEqual(db.get("suggestions"), {})

    def test_pairing_success_stays_bound_to_the_completed_login_only(self):
        uri = "https://library.invalid/tidal31/callback"
        a = self.change("start", client="app", redirect=uri, pair=True)
        self.assertFalse(a["completed_flow"])
        link = self.change("join", code=a["device_code"])
        self.assertEqual(link["flow"], a["flow"])
        state = parse_qs(urlsplit(link["authorize"]).query)["state"][0]
        with patch.object(
            catalog, "login", return_value=dict(access_token="fake", expires_in=90, refresh_token="x")
        ):
            done = self.change("finish", callback=uri + "?code=ok&state=" + state)
        self.assertEqual(done["completed_flow"], a["flow"])
        self.assertNotIn(state, str(done))
        with (
            music22.database(self.ctx) as db,
            patch.object(catalog.time, "time", return_value=time.time() + 85),
            patch.object(catalog, "login", return_value=dict(access_token="new", expires_in=3600)),
        ):
            catalog.refresh(db, self.ctx)
        self.assertEqual(self.state(), done)
        b = self.change("start", client="app", redirect=uri, pair=True)
        cancelled = self.change("cancel")
        self.assertNotEqual(b["flow"], cancelled["completed_flow"])
        self.assertIn("tidal", cancelled["linked"])
        self.assertFalse(self.change("forget", service="tidal")["completed_flow"])


class Queues(unittest.TestCase):
    def setUp(self):
        self.s = samples.Sampler()
        self.s.setUp()
        self.addCleanup(self.s.doCleanups)
        self.act = self.s.act
        with music22.database(self.s.ctx) as db:
            batch = db.get("radio24")[0]
            db.put("radio24", [batch, dict(batch, batch="c")])
        self.enterContext(patch.object(clips, "query", side_effect=AssertionError))

    def restore(self, batch="b", **kw):
        return self.act("samples", batch=batch, restore=True, **kw)

    def test_archived_lists_survive_worker_note_and_clear_independently(self):
        self.act("samples", **self.s.data)
        self.act("samples", **dict(self.s.data, batch="c", ids=["y"]))
        with music22.database(self.s.ctx) as db:
            db.put("studio24", dict(db.get("studio24"), note="Neuer Durchlauf"))
        info = self.act("state")["sample_queues"]
        self.assertEqual({key: row["count"] for key, row in info.items()}, {"b": 2, "c": 1})
        self.assertEqual([s["id"] for s in self.restore()["samples"]], ["x", "y"])
        self.act("samples", batch="b", clear=True, queue_stamp=info["b"]["stamp"])
        self.assertEqual(self.restore("c")["samples"][0]["id"], "y")
        with self.assertRaises(ValueError):
            self.restore()

    def test_stale_tab_cannot_reorder_clear_replace_or_select_a_different_batch(self):
        old = self.act("samples", **self.s.data)["queue_stamp"]
        new = self.restore(ids=["y", "x"], queue_stamp=old)["queue_stamp"]
        self.assertNotEqual(new, old)
        for kwargs in [
            dict(clear=True),
            dict(restore=True, ids=["x"]),
            self.s.data,
            dict(self.s.data, batch="c"),
        ]:
            with self.assertRaisesRegex(ValueError, "geändert"):
                self.act("samples", **dict({"batch": "b"}, **kwargs, queue_stamp=old))
        self.assertEqual(self.restore()["queue_stamp"], new)

    def test_only_current_profile_may_inherit_a_legacy_queue(self):
        state = self.act("state")
        with music22.database(self.s.ctx) as db:
            db.put(clips.QUEUE, dict(self.s.data, revision=state["revision"]))
        self.assertEqual(self.restore()["providers"], ["local"])
        self.restore(ids=["y"])
        with music22.database(self.s.ctx) as db:
            self.assertIn("b", db.get(clips.QUEUE)["batches"])
            cfg = db.get("discovery")
            db.put("discovery", dict(cfg, spotify=dict(cfg["spotify"], secret="new")))
        self.assertFalse(self.act("state")["sample_queues"])
        with self.assertRaises(ValueError):
            self.restore()

    def test_expired_or_missing_archive_entries_are_not_offered(self):
        self.act("samples", **self.s.data)
        with music22.database(self.s.ctx) as db:
            archive = db.get("radio24")
            archive[0]["at"] = 1
            db.put("radio24", archive)
        self.assertFalse(self.act("state")["sample_queues"])
        with self.assertRaises(ValueError):
            self.restore()
        self.act("samples", **dict(self.s.data, batch="c"))
        with music22.database(self.s.ctx) as db:
            self.assertEqual(list(db.get(clips.QUEUE)["batches"]), ["c"])

    def test_no_rewrites_on_restore_and_bounded_reads_for_257_matching_songs(self):
        with music22.database(self.s.ctx) as db:
            for n in range(256):
                entry = dict(self.s.entry, id=f"{n:032x}")
                db.put("audio-entry:" + entry["id"], entry)
        self.act("samples", **self.s.data)
        with music22.database(self.s.ctx) as db:
            import discovery24

            statements = []
            db.db.set_trace_callback(statements.append)
            result = discovery24.handle(
                db,
                None,
                self.s.ctx,
                "samples",
                dict(batch="b", revision=discovery24.state(db)["revision"], restore=True),
            )
            self.assertEqual(result["samples"][0]["sources"][0]["preview"], "/api/care-audio/" + "0" * 32)
            sql = [s for s in statements if "audio-entry:" in s]
            self.assertEqual(len(sql), 6)  # index query + 5 batches
            self.assertFalse(any(s.startswith(("INSERT", "UPDATE", "DELETE")) for s in statements))

    def test_no_proof_scan_when_remote_metadata_is_expired(self):
        with (
            music22.database(self.s.ctx) as db,
            patch.object(clips, "_matching_records", side_effect=AssertionError),
        ):
            result = clips.previews(
                db,
                self.s.ctx,
                [dict(id="x", artist="X")],
                dict(consent=True, restore=True, providers=["spotify"]),
            )
        self.assertEqual(result["samples"][0]["sources"][0]["status"], "expired")
