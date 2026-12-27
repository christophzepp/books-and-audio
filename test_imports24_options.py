"""Checks for optional Beets reads, receipts and scoped Artist rescans."""

import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import imports24
import music22
import music_audio
import music_metadata


class Options(unittest.TestCase):
    def setUp(self):
        conn = sqlite3.connect(":memory:", isolation_level=None)
        self.addCleanup(conn.close)
        self.db = music22.Store(conn)
        self.db.config["enabled"] = True
        self.job = dict(
            id="one",
            status="verified",
            config=music_audio.digest(self.db.config),
            reason="ok",
            row=dict(artistId=2, title="Song"),
            receipt={"5": dict(id=20, path="/data/music/A/First.flac")},
        )
        self.db.save(self.job, "verified", "ok")
        self.api = Mock()
        self.api.get.return_value = dict(id=2, path="/data/music/A")
        self.api.call.return_value = dict(id=18)
        self.ctx = dict(media_allowed=Mock(return_value=True), notify=Mock())

    def configure(self, **params):
        imports24.configure(
            self.db, dict(config=imports24.START | params, filters=imports24.FILTER, confirm=True), 1
        )

    def test_receipt_mandatory_even_without_limit(self):
        self.api.verify.return_value = False
        job = dict(self.job, command=27, status="sent", sent_at=10)
        self.configure(receipt_timeout=0)
        music22.reconcile(self.db, self.api, self.ctx, job, 999999)
        self.assertEqual(job["status"], "sent")
        self.configure(receipt_timeout=10)
        music22.reconcile(self.db, self.api, self.ctx, job, 21)
        self.assertEqual(job["status"], "uncertain")
        self.api.call.assert_not_called()

    def test_rescan_command_follows_verified_receipt_once(self):
        self.configure(rescan_artist=True)
        self.job.update(command=11)
        music22.reconcile(self.db, self.api, self.ctx, self.job, 123)
        imports24.rescan_after_import(self.db, self.api, self.ctx, self.db.job("one"))
        self.api.call.assert_called_once_with(
            "command",
            data=dict(name="RescanFolders", artistIds=[2], folders=["/data/music/A"], addNewArtists=False),
        )
        self.assertEqual(self.db.job("one")["artist_scan"], dict(state="sent", command=18))

    def test_receipt_without_wait_keeps_proof_and_prevents_post(self):
        self.configure(immediate_review=True, receipt_timeout=0)
        job = dict(self.job, command=27, status="sent", sent_at=10)
        self.api.verify.return_value = False
        music22.reconcile(self.db, self.api, self.ctx, job, 10)
        self.assertEqual(self.db.job("one")["status"], "uncertain")
        self.assertTrue(self.db.pending())
        self.api.verify.return_value = True
        music22.reconcile(self.db, self.api, self.ctx, self.db.job("one"), 11)
        self.assertEqual(self.db.job("one")["status"], "verified")
        self.api.call.assert_not_called()
        self.assertEqual(self.api.verify.call_count, 2)

    def test_no_retry_after_ambiguous_rescan_reply(self):
        self.configure(rescan_artist=True)
        self.api.call.side_effect = TimeoutError
        for _ in range(2):
            imports24.rescan_after_import(self.db, self.api, self.ctx, self.db.job("one"))
        self.api.call.assert_called_once()
        job = self.db.job("one")
        self.assertEqual(job["artist_scan"]["state"], "unknown")
        self.assertEqual(job["status"], "verified")

    def test_rescan_guards(self):
        imports24.rescan_after_import(self.db, self.api, self.ctx, self.job)
        self.api.get.assert_not_called()
        self.configure(rescan_artist=True)
        for kwargs in (
            dict(undo_for="old"),
            dict(rescan23=True),
            dict(config="revoked"),
            dict(receipt={}),
            dict(status="uncertain"),
            dict(receipt={"5": dict(path="/data/music/B/First.flac")}),
        ):
            imports24.rescan_after_import(self.db, self.api, self.ctx, dict(self.job, **kwargs))
        self.ctx["media_allowed"].side_effect = [True, False]
        imports24.rescan_after_import(self.db, self.api, self.ctx, self.job)
        self.api.call.assert_not_called()

    def test_metadata_probe_still_required_with_optional_beets(self):
        with tempfile.TemporaryDirectory() as home:
            source = Path(home) / "source.flac"
            source.write_bytes(b"demo")
            row = dict(status="ready", id="item", size=4, ext=".flac")
            with (
                patch("music_metadata.path_of", return_value=source),
                patch("music_metadata.verify_copy", return_value={"pcm": "abc"}) as verify,
                patch("music_metadata.beet", return_value={}) as beet,
                patch("care23_media.identifiers", return_value={}),
            ):
                self.configure(inspect_beets=False)
                music_metadata.inspect(self.db, row)
                self.assertEqual(row["proof"]["pcm"], "abc")
                beet.assert_not_called()
                self.configure(beet_timeout=73)
                music_metadata.inspect(self.db, row)
                beet.assert_called_once_with(source, timeout=73)
                self.assertEqual(verify.call_count, 2)

    def test_strict_settings(self):
        for invalid in [
            dict(receipt_timeout=-1),
            dict(rescan_artist=1),
            dict(beet_timeout=0),
            dict(inspect_beets=0),
        ]:
            with self.assertRaises(ValueError):
                self.configure(**invalid)

    def test_quality_priority_only_compares_pending_siblings(self):
        import imports23

        raw = dict(
            id=1,
            artistId=2,
            albumId=3,
            downloadClient=self.db.config["client"],
            downloadId="file-1",
            title="a",
            status="completed",
            sizeleft=0,
            trackedDownloadState="importFailed",
            protocol="usenet",
            outputPath="/ssd_downloads/first",
            quality=dict(quality=dict(name="MP3-320")),
        )
        rows = [
            raw,
            dict(raw, id=2, downloadId="file-2", quality=dict(quality=dict(name="FLAC"))),
            dict(
                raw, id=3, downloadId="file-3", artistId=20, quality=dict(quality=dict(name="FLAC 24bit"))
            ),
        ]
        jobs = []
        for row in rows:
            job = dict(
                row=row, id=music22.identity(self.db.config, row), config=music_audio.digest(self.db.config)
            )
            self.db.save(job, "new", "ok")
            jobs.append(job)
        imports23.census(self.db, rows, 100)
        report = self.db.get("imports23_census")["rows"]
        self.assertEqual(report[0]["comparison"]["count"], 2)
        self.assertNotIn("comparison", report[2])
        self.assertEqual(imports24.preferred_download(self.db, jobs[0]), jobs[1])
        approved = dict(jobs[0], status="approved")
        self.assertEqual(imports24.preferred_download(self.db, approved), approved)
        self.db.save(jobs[1], "held", "ok")
        self.assertEqual(imports24.preferred_download(self.db, jobs[0]), jobs[0])
