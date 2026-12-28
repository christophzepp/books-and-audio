"""Own originals only. All audio is short synthetic noise-free local fixture data."""
import os
import time
import unittest
from unittest.mock import patch

import care25_library as lib
import music_audio
import music_metadata
import music_transfer25 as delivery
import ownmedia31 as own
import test_care25


class OwnMedia(unittest.TestCase):
    def setUp(self):
        c = self.c = test_care25.Care25()
        c.setUp()
        self.addCleanup(c.doCleanups)
        self.db = c.db
        self.ctx = c.ctx
        self.db.config["recommendations"] = True
        self.db.put("transfer-settings", dict(enabled=list(own.SOURCES), count=5, seconds=300, mb=2))
        self.db.put("discovery", {src: {"url": "https://catalog.invalid"} for src in own.SOURCES})
        self.key = c.fill(1)
        self.input = self.db.get(own.UPLOAD + self.key)
        for func in ("resolve", "download", "request"):
            self.enterContext(patch.object(delivery, func, side_effect=AssertionError("network forbidden")))

    def call(self, action, **opts):
        return delivery.handle(self.db, self.ctx, action, dict(self.params, **opts))

    def configure(self, src, activate=True, album=False, **row):
        hit = dict(id="selection", kind="album" if album else "track", ref="123456",
                   title="Garden" if album else "Bird 1", artist="The Birds")
        if src in ("lucida", "streamrip"):
            hit["provider"] = "tidal"
        hit.update(row)
        self.params = dict(source=src, batch="fixture", ids=[hit["id"]])
        account = self.db.get("discovery")[src]
        self.db.put("suggestions", dict(source=src, batch="fixture", rows=[hit], stamp=time.time(),
                                         config=music_audio.digest([account, self.db.config])))
        if activate:
            self.call("save", confirm=True, revision=self.call("get")["revision"], own_active=True)

    def selected(self):
        return [r["token"] for r in self.call("own_list")["rows"]]

    def submit(self):
        tokens = self.selected()
        preview = self.call("preview", own=tokens)
        result = self.call("confirm", own=tokens, key=preview["key"], authorized=True)
        return result["rows"][0]["id"]

    def run_job(self, job):
        self.assertTrue(delivery.tick(self.db, self.ctx))
        return self.db.get(delivery.STORE + "job:" + job)

    def test_all_three_catalogues_use_local_copies(self):
        for i, src in enumerate(own.SOURCES, start=1):
            if i != 1:
                self.c.fill(i)
            with self.subTest(source=src):
                self.configure(src, title=f"Bird {i}")
                self.assertFalse(self.call("get")["config"]["active"])
                job = self.run_job(self.submit())
                self.assertEqual(job["status"], "ready", job["note"])
                result = self.db.get(own.UPLOAD + job["entries"][0])
                self.assertEqual(result["catalogue31"]["source"], src)
                self.assertEqual(result["hash"], result["original31"])
                self.assertEqual(result["number31"], i)
                self.assertEqual(music_metadata.path_of(result).stat().st_nlink, 1)
                with self.assertRaises(music_audio.Review):
                    self.submit()
        self.assertEqual(music_audio.sha256_file(music_metadata.path_of(self.input)), self.input["hash"])

    def test_album_rejects_duplicate_position_and_preserves_numbers(self):
        self.c.fill(2)
        self.configure("streamrip", album=True, tracks=2)
        picks = self.selected()
        self.assertEqual(len(picks), 2)
        with self.assertRaises(music_audio.Review):
            self.call("preview", own=[picks[0]] * 2)
        job = self.run_job(self.submit())
        self.assertEqual(job["status"], "ready", job["note"])
        self.assertEqual([x["number31"] for x in job["rows"]], [1, 2])

    def test_optional_gate_selection_consent_and_no_fallback(self):
        self.configure("youtube", activate=False)
        with self.assertRaises(music_audio.Review):
            self.selected()
        self.configure("youtube")
        with self.assertRaises(music_audio.Review):
            self.call("preview")
        with self.assertRaises(music_audio.Review):
            self.call("preview", own=["../../file"])
        picks = self.selected()
        preview = self.call("preview", own=picks)
        with self.assertRaises(music_audio.Review):
            self.call("confirm", own=picks, key=preview["key"], authorized=False)
        self.db.put(own.UPLOAD + self.key, dict(self.input, status="ready"))
        with self.assertRaises(music_audio.Review):
            self.call("confirm", own=picks, key=preview["key"], authorized=True)
        self.assertFalse(self.db.get(delivery.QUEUE))

    def test_worker_rechecks_audio_and_window(self):
        self.configure("lucida")
        key = self.submit()
        self.ctx["media_allowed"] = lambda: False
        self.assertFalse(delivery.tick(self.db, self.ctx))
        self.ctx["media_allowed"] = lambda: True
        f = music_metadata.path_of(self.input)
        with f.open("r+b") as raw:
            raw.write(b"BAD!")
        job = self.run_job(key)
        self.assertEqual(job["status"], "review")
        self.assertEqual(job["entries"], [])

    def test_profile_and_source_restrictions(self):
        self.configure("youtube", title="The Birds - Bird 1", artist="The Birds - Topic")
        self.assertEqual(len(self.selected()), 1)
        self.configure("youtube", artist="Other")
        self.assertFalse(self.selected())
        self.configure("streamrip")
        with self.assertRaises(music_audio.Review):
            self.call("own_list", source="lucida")
        self.db.put(own.UPLOAD + self.key, dict(self.input, transfer="old"))
        self.assertFalse(self.selected())
        self.db.put(own.UPLOAD + self.key, self.input)
        profiles = self.db.get("discovery")
        profiles["streamrip"]["quality"] = 3
        self.db.put("discovery", profiles)
        self.configure("streamrip")
        self.assertFalse(self.selected())

    def test_connected_beets_profile_and_revocation(self):
        self.configure("lucida")
        self.c.apply(self.key)
        entries = [r for r in self.call("own_list")["rows"] if r["managed"]]
        self.assertEqual(len(entries), 1)
        self.assertNotIn("profile", entries[0])
        tokens = [entries[0]["token"]]
        check = self.call("preview", own=tokens)
        result = self.call("confirm", own=tokens, key=check["key"], authorized=True)
        before = lib.profile(self.db)
        self.db.put(lib.STORE, dict(before, profile="New"))
        self.assertFalse(any(r["managed"] for r in self.call("own_list")["rows"]))
        key = result["rows"][0]["id"]
        self.assertEqual(self.run_job(key)["status"], "review")
        self.db.put(lib.STORE, before)
        self.call("retry", confirm=True, id=key)
        job = self.run_job(key)
        self.assertEqual(job["status"], "ready", job["note"])

    def test_hardlink_rejected_and_quota_rechecked(self):
        self.configure("youtube")
        key = self.submit()
        os.link(music_metadata.path_of(self.input), self.c.root / "alias.flac")
        self.assertEqual(self.run_job(key)["status"], "review")
        self.c.fill(2)
        self.configure("youtube", title="Bird 2")
        self.db.put("transfer-quota", [time.time()] * 5)
        with self.assertRaises(music_audio.Review):
            self.submit()

