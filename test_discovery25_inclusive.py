"""Temporary files and fake slskd. No transfers submitted."""

import unittest
from unittest.mock import patch

import discovery25_inclusive as local
import test_music_transfer22 as original


class TestInclusive(unittest.TestCase):
    def setUp(self):
        c = self.case = original.Transfers()
        self.addCleanup(c.doCleanups)
        c.setUp()
        c.enable("slskd")
        self.ctx = c.ctx
        self.local = c.root / "slskd" / "album" / "audio.mp3"
        self.local.parent.mkdir()
        self.local.write_bytes(c.raw)
        self.file = {
            "id": original.SEARCH,
            "filename": r"@@rootA\album\audio.mp3",
            "username": "Owner",
            "state": "Completed, Succeeded",
            "size": len(c.raw),
            "bytesTransferred": len(c.raw),
        }
        self.files = [self.file]
        self.remote = self.enterContext(
            patch.object(
                local.client,
                "request",
                return_value=[{"username": "Owner", "directories": [{"files": self.files}]}],
            )
        )
        self.api = self.case.api
        self.settings = {
            "enabled": ["slskd"],
            "folder": "slskd",
            "count": 4,
            "seconds": 300,
            "mb": 1,
            "inclusive": True,
            "peer_root": "/shared",
        }
        self.probe = self.enterContext(patch("music_audio.verify_copy"))

    def run_local(self, action, **kw):
        with local.music22.database(self.ctx) as db:
            return local.handle(db, self.api, self.ctx, action, kw)

    def enable(self):
        self.case.invoke("transfer_settings", **self.settings)

    def test_exact_local_identity_and_fresh_proof(self):
        with self.assertRaises(ValueError):
            self.run_local("list")
        self.remote.assert_not_called()
        self.enable()
        self.file["localFilename"] = "/shared/album/audio.mp3"
        key = self.run_local("list")["rows"][0]["id"]
        result = self.run_local("preview", id=key)
        with self.assertRaises(ValueError):
            self.run_local("confirm", id=key, key=result["key"])
        job = self.run_local("confirm", id=key, key=result["key"], authorized=True)
        self.assertEqual(self.run_local("list")["rows"], [])
        done = self.case.tick()
        self.assertEqual(done["state"], "ready", done)
        self.assertEqual(job["id"], done["id"])
        self.probe.assert_called_once()
        self.assertFalse(self.local.samefile(self.probe.call_args.args[0]))
        self.assertTrue(
            all(
                c.args[0].endswith("/api/v0/transfers/downloads") and len(c.args) == 3
                for c in self.remote.call_args_list
            )
        )

    def test_changed_files_dont_advance(self):
        self.enable()
        key = self.run_local("list")["rows"][0]["id"]
        result = self.run_local("preview", id=key)
        self.run_local("confirm", id=key, key=result["key"], authorized=True)
        self.local.write_bytes(b"other")
        self.assertEqual(self.case.tick()["state"], "review")
        self.probe.assert_not_called()

    def test_collisions_links_limits_and_queue(self):
        self.enable()
        key = self.run_local("list")["rows"][0]["id"]
        self.files.append(dict(self.file, id="abcd0000-2222-3333-4444-555555555555"))
        self.assertEqual(self.run_local("list")["rows"], [])
        self.files.pop()
        self.api.queue = lambda: [{"outputPath": "/data/downloads/slskd/album"}]
        with local.music22.database(self.ctx) as db:
            self.api.queue = lambda: [{"outputPath": db.config["inbox"] + "/slskd/album"}]
        with self.assertRaises(ValueError):
            self.run_local("preview", id=key)
        self.api.queue = list
        self.local.rename(self.local.parent / "renamed.mp3")
        self.local.symlink_to(self.local.parent / "renamed.mp3")
        with self.assertRaises((ValueError, OSError)):
            self.run_local("preview", id=key)
        for k, v in (
            ("localFilename", "/shared-other/test.mp3"),
            ("filename", "../test.mp3"),
            ("isLocked", True),
            ("removed", True),
            ("state", "Active"),
        ):
            self.files[:] = [dict(self.file, **{k: v})]
            self.assertEqual(self.run_local("list")["rows"], [])

    def test_patterns_and_drive_roots(self):
        self.assertEqual(str(local.remap("D:/Media", r"d:\media\file.mp3")), "file.mp3")
        for value in (
            "/media/../file.mp3",
            "/other/name.mp3",
            "/media/./file.mp3",
            "/media/.secret/name.mp3",
        ):
            with self.assertRaises(ValueError):
                local.remap("/media", value)
        pattern = "$" + "{SOURCE_USERNAME}/$" + "{SOURCE_DIRECTORY}"
        self.assertEqual(
            str(local.resolve({"peer_pattern": pattern}, "Owner", self.file)), "Owner/album/audio.mp3"
        )
        self.assertEqual(str(local.resolve({"peer_pattern": "{}"}, "Owner", self.file)), "audio.mp3")
        with self.assertRaises(ValueError):
            local.validate({"peer_pattern": "../x"})
        with self.assertRaises(ValueError):
            local.validate({"peer_pattern": "$" + "{x}"})


class RetryCleanup(unittest.TestCase):
    def setUp(self):
        c = self.case = original.Transfers()
        self.addCleanup(c.doCleanups)
        c.setUp()
        c.enable("slskd")
        c.invoke(
            "transfer_settings",
            enabled=["slskd"],
            folder="slskd",
            count=4,
            seconds=300,
            mb=1,
            peer_retry=1,
            auto_empty=True,
            peer_root="D:/share",
        )
        self.reply = "Completed, TimedOut"
        self.transferred = 0
        self.before = self.enterContext(patch.object(local.client, "request", side_effect=self.remote))
        self.job = c.queue(c.select("slskd", [c.peer], "responses"))
        self.folder = c.root / "slskd" / "books-audio" / self.job["id"]

    def remote(self, url, params, headers, data=None):
        c = self.case
        if url.endswith("/responses"):
            return [c.peer]
        if data:
            c.sent.append(data)
            return {"batch": data}
        job = c.sent[-1]
        self.assertTrue(url.endswith(job["id"]))
        t = dict(
            c.peer["files"][0],
            id=original.SEARCH if len(c.sent) == 1 else "bbbb0000-2222-3333-4444-555555555555",
            username="Artist",
            batchId=job["id"],
            state=self.reply,
            bytesTransferred=self.transferred,
        )
        return dict(job, options={"destination": "D:/share/" + job["options"]["destination"]}, transfers=[t])

    def test_only_confirmed_failed_batch_retried(self):
        import time

        c = self.case
        self.assertEqual(c.tick()["state"], "waiting")
        self.assertEqual(len(c.sent), 1)
        with patch.object(time, "time", return_value=time.time() + 91):
            state = c.tick()
            self.assertEqual(state["state"], "queued", state)
            self.assertEqual(len(c.sent), 1)
            self.assertEqual(c.tick()["state"], "review")
            self.assertEqual(len(c.sent), 2)
            self.assertNotEqual(c.sent[0]["id"], c.sent[1]["id"])
            self.assertEqual(c.sent[0]["options"], c.sent[1]["options"])
            self.assertEqual(c.sent[0]["files"], c.sent[1]["files"])

    def test_refuse_new_destination_content_before_resend(self):
        import time

        c = self.case
        self.assertEqual(c.tick()["state"], "waiting")
        with patch.object(time, "time", return_value=time.time() + 91):
            self.assertEqual(c.tick()["state"], "queued")
            self.folder.mkdir(parents=True)
            sidecar = self.folder / "cover.jpg"
            sidecar.write_bytes(b"untouched")
            self.assertEqual(c.tick()["state"], "review")
            self.assertEqual(sidecar.read_bytes(), b"untouched")
            self.assertEqual(len(c.sent), 1)

    def test_no_retry_after_partial(self):
        self.transferred = 1
        self.assertEqual(self.case.tick()["state"], "review")
        self.assertEqual(len(self.case.sent), 1)

    def test_no_retry_after_rejection(self):
        self.reply = "Completed, Rejected"
        self.assertEqual(self.case.tick()["state"], "review")
        self.assertEqual(len(self.case.sent), 1)

    def test_sweep_only_empty_and_unclaimed_own_directories(self):
        import time

        import imports25_files

        c = self.case
        self.folder.mkdir(parents=True)
        audio = self.folder / "Audio.mp3"
        audio.write_bytes(c.raw)
        self.reply = "Completed, Succeeded"
        self.transferred = len(c.raw)
        state = c.tick()
        self.assertEqual(state["state"], "ready", state)
        self.assertTrue(state["can_cleanup"])
        other = self.folder.parent / "unrelated"
        other.mkdir()
        t = time.time()
        with patch.object(imports25_files, "DOWNLOAD_WRITE", c.root):
            with patch.object(time, "time", return_value=t + 90000):
                c.tick()
            self.assertTrue(audio.exists())
            audio.unlink()
            c.api.queue = lambda: [{}]
            with patch.object(time, "time", return_value=t + 180000):
                c.tick()
            self.assertTrue(self.folder.exists())
            c.api.queue = list
            c.ctx["media_allowed"] = lambda: False
            with patch.object(time, "time", return_value=t + 270000):
                c.tick()
                self.assertTrue(self.folder.exists())
                c.ctx["media_allowed"] = lambda: True
                self.assertTrue(c.tick()["removed_dir"])
            self.assertFalse(self.folder.exists())
            self.assertTrue(other.is_dir())
