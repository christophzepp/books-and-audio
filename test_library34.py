"""Loopback-only regressions covering the complete transfer and its private NVMe state."""
import shutil
import time
import unittest
from unittest.mock import patch

import library32
import music_audio
import music_metadata
import music_transfer25 as delivery
import test_library33 as fixture


@unittest.skipUnless(shutil.which("ffmpeg"), "synthetic FLAC needs ffmpeg")
class Transfers(unittest.TestCase):
    setUp = fixture.LiveLibrary.setUp
    configure = fixture.LiveLibrary.configure
    select = fixture.LiveLibrary.select
    call = fixture.LiveLibrary.call
    submit = fixture.LiveLibrary.submit
    current = fixture.LiveLibrary.current
    tick = fixture.LiveLibrary.tick
    restart = fixture.LiveLibrary.restart
    assert_ready = fixture.LiveLibrary.assert_ready

    def interrupt_second(self):
        self.select("lucida", album=True)
        self.submit()
        download = delivery.download
        def cut(ctx, profile, limits, desc, origin, path):
            self.error = "cut" if desc["ref"] == "test-2" else ""
            return download(ctx, profile, limits, desc, origin, path)
        with patch.object(delivery, "download", cut):
            failed = self.tick()
        self.assertEqual(failed["status"], "queued",failed["note"])
        self.assertEqual(self.downloads, ["test-1","test-2"])
        self.assertEqual(failed["entries"],[])
        self.restart()
        self.error = ""
        self.enterContext(patch.object(time,"time",return_value=failed["not_before"]+1))
        return failed

    def test_interruption_preserves_completed_download_after_restart(self):
        self.interrupt_second()
        already = self.call("library32")["rows"][0]
        self.assertTrue(already["cached34"])
        self.assertNotIn("original33",already)
        self.assert_ready(self.tick(), ["test-1","test-2"])
        self.assertEqual(self.downloads, ["test-1","test-2","test-2"])
        self.assertFalse(any((self.ctx["root"]/"Staging"/"delivery"/"lucida").iterdir()))

    def test_no_full_rehash_of_source_during_original_transfer(self):
        self.select("youtube")
        self.submit()
        with patch.object(delivery,"sha256_file",wraps=music_audio.sha256_file) as outputs, \
             patch.object(library32,"sha256_file",wraps=music_audio.sha256_file) as sources:
            self.assert_ready(self.tick(),["test-1"])
        # Stream digest and decoder remain mandatory. One independent destination attestation.
        self.assertEqual(outputs.call_count+sources.call_count,1)

    def test_full_work_area_rejected_before_fetching_audio(self):
        self.select("streamrip",album=True)
        self.submit()
        # One file would fit, two would not.
        db_limit = self.db.config["max_mb"] * 1048576
        existing = sum(len(data) for data in self.bytes.values())
        self.db.put("trash23:test", {"size":db_limit - 2*existing + 1})
        result = self.tick()
        self.assertEqual(result["status"],"review")
        self.assertFalse(self.downloads)
        self.assertNotIn("register33",result)

    def test_replaced_copy_is_detected_before_registration(self):
        self.select("youtube")
        self.submit()
        convert = delivery.convert
        def tamper(*args):
            result = convert(*args)
            raw = result.read_bytes()
            result.write_bytes(raw.replace(b"Bird 1", b"Bird X"))
            return result
        with patch.object(delivery,"convert",tamper):
            failed = self.tick()
        self.assertEqual(failed["status"],"review")
        self.assertFalse(failed["entries"])
        self.assertNotIn("register33",failed)

    def cached(self, failed):
        cache = failed["descriptors"][0]["cached34"]
        return self.ctx["root"]/"Staging"/"delivery"/cache["folder"]/cache["name"]

    def test_tampered_checkpoint_never_reused_or_removed(self):
        cache = self.cached(self.interrupt_second())
        self.assertEqual(cache.stat().st_mode & 0o777, 0o600)
        cache.write_bytes(b"unexpected")
        self.events.clear()
        failed = self.tick()
        self.assertEqual(failed["status"],"review")
        self.assertFalse(failed["entries"])
        self.assertFalse(self.events)
        self.assertEqual(cache.read_bytes(),b"unexpected")
        self.assertNotIn("release34",self.call("library32")["rows"][0])

    def test_link_in_place_of_checkpoint_never_followed_or_removed(self):
        cache = self.cached(self.interrupt_second())
        original = cache.with_suffix(".unrelated")
        cache.rename(original)
        cache.symlink_to(original)
        self.assertEqual(self.tick()["status"],"review")
        self.assertTrue(cache.is_symlink())
        self.assertEqual(original.read_bytes(),self.bytes["test-1"])

    def test_missing_checkpoint_refetched_only_with_expected_digest(self):
        cache = self.cached(self.interrupt_second())
        cache.unlink()
        self.bytes["test-1"] = self.bytes["test-1"].replace(b"Bird 1", b"Bird X")
        failed = self.tick()
        self.assertEqual(failed["status"],"review")
        self.assertFalse(failed["entries"])
        self.assertEqual(self.downloads,["test-1","test-2","test-1"])

    def test_retry_rechecks_live_metadata_before_reusing_original(self):
        cache = self.cached(self.interrupt_second())
        self.variation["updated"] = "2026-07-14"
        self.events.clear()
        self.assertEqual(self.tick()["status"],"review")
        self.assertEqual(self.events,["getSong"])
        self.assertFalse(cache.exists())

    def test_changed_profile_stops_replay_and_releases_only_own_cached_file(self):
        cache = self.cached(self.interrupt_second())
        other = cache.with_suffix(".unrelated")
        other.write_bytes(b"unchanged")
        self.configure("subsonic",active=True,priority=34)
        self.events.clear()
        self.assertEqual(self.tick()["status"],"review")
        self.assertFalse(cache.exists())
        self.assertFalse(self.events)
        self.assertEqual(other.read_bytes(),b"unchanged")
        ticket = self.call("library32")["rows"][0]["release34"]
        self.assertEqual(ticket["count"],2)
        quota = self.db.get("transfer-quota")
        with self.assertRaises(music_audio.Review):
            self.call("release34",release34=ticket,confirm=False)
        with self.assertRaises(music_audio.Review):
            self.call("release34",release34=dict(ticket,proof="stale"),confirm=True)
        self.assertTrue(self.call("release34",release34=ticket,confirm=True)["released"])
        self.assertEqual(self.current()["status"],"released")
        self.assertEqual(self.db.get("transfer-quota"), quota)
        with self.assertRaises(music_audio.Review):
            self.call("release34",release34=ticket,confirm=True)
        self.submit()
        self.assert_ready(self.tick(),["test-1","test-2"])
        self.assertNotIn("release34",self.call("library32")["rows"][0])

    def test_changed_reservation_cannot_be_revoked_with_stale_ticket(self):
        self.select("youtube")
        self.submit()
        self.error = "redirect"
        failed = self.tick()
        ticket = self.call("library32")["rows"][0]["release34"]
        key, other = failed["reservations33"]
        self.db.put(other,"replacement")
        with self.assertRaises(music_audio.Review):
            self.call("release34", release34=ticket, confirm=True)
        self.assertEqual(self.db.get(other),"replacement")
        self.assertEqual(self.db.get(key),self.key)

    def test_changes_during_final_attestation_hold_entire_batch(self):
        self.select("lucida",album=True)
        self.submit()
        checked = []
        def check(path):
            checked.append(path)
            if len(checked)==2:
                checked[0].write_bytes(b"unexpected")
            return music_audio.sha256_file(path)
        with patch.object(library32,"sha256_file",side_effect=check):
            failed = self.tick()
        self.assertEqual(failed["status"],"review")
        self.assertFalse(failed["entries"])
        self.assertNotIn("release34",self.call("library32")["rows"][0])
