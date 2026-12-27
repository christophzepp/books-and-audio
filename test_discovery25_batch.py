"""Powarr queue adaptation exercised with temporary databases and mocked Arr."""

import time
import unittest
from unittest.mock import patch

import discovery25_batch as batch
import music22
import test_discovery23_manual as base


class Batch(unittest.TestCase):
    def test_single_automatically_rechecks_late_arr_history_without_resubmitting(self):
        import discovery23_manual as manual

        self.call("manual_copy", **self.case.preview())
        now = int(time.time())
        with music22.database(self.ctx) as db:
            self.assertFalse(manual.verify_due(db, self.ctx, now))
            self.assertTrue(manual.verify_due(db, self.ctx, now + 62))
            self.case.events = [
                dict(eventType="movieFileImported", movieId=4, downloadId="abc", date="2099-01-01T00:00:00Z")
            ]
            self.case.verified = True
            self.assertTrue(manual.verify_due(db, self.ctx, now + 124))
            self.assertFalse(manual.verify_due(db, self.ctx, now + 185))
        self.assertEqual(self.call("manual_settings")["history"][0]["status"], "Bestätigt")
        self.assertEqual(self.call("queue_list", service="radarr")["rows"][0]["status"], "accepted")
        self.writer.assert_called_once()

    def test_timeout_marks_an_incomplete_case_for_human_review(self):
        import discovery23_manual as manual

        self.call("manual_copy", **self.case.preview())
        with music22.database(self.ctx) as db:
            self.assertTrue(manual.verify_due(db, self.ctx, int(time.time()) + 3601))
        self.assertEqual(self.call("manual_settings")["history"][0]["status"], "Prüfung nötig")
        self.assertEqual(self.call("queue_list", service="radarr")["rows"][0]["status"], "resolve_failed")
        self.writer.assert_called_once()

    def setUp(self):
        self.case = base.ImportTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.call = self.case.call
        self.ctx = self.case.ctx
        self.writer = self.case.writer
        with music22.database(self.ctx) as db:
            db.put("config", {"enabled": True})
        self.case.allow()
        self.recheck()

    def recheck(self):
        self.row = self.call("imports", service="radarr")["rows"][0]
        self.ticket = self.call("batch_preview", case=self.row["case_id"], service="radarr")["key"]

    def enqueue(self, confirm=True):
        return self.call("batch_enqueue", service="radarr", confirm=confirm, tickets=[self.ticket] * 2)

    def advance(self, offset=0):
        with patch.object(time, "time", return_value=time.time() + offset), music22.database(self.ctx) as db:
            return batch.tick(db, self.ctx)

    def test_batch_coalesces_one_use_tickets_and_waits_for_receipt(self):
        with self.assertRaises(ValueError):
            self.enqueue(False)
        reply = self.enqueue()
        self.assertEqual((reply["added"], reply["coalesced"]), (1, 1))
        with self.assertRaises(ValueError):
            self.enqueue()
        self.ctx["media_allowed"] = lambda: False
        self.assertFalse(self.advance())
        self.writer.assert_not_called()
        self.ctx["media_allowed"] = lambda: True
        self.assertTrue(self.advance())
        self.writer.assert_called_once()
        self.advance(90)
        self.assertEqual(self.call("batch_list")["rows"][0]["status"], "Prüfe Ergebnis")
        self.case.events = [
            {
                "eventType": "downloadFolderImported",
                "downloadId": "abc",
                "movieId": 4,
                "date": "2099-01-01T00:00:00Z",
            }
        ]
        self.case.verified = True
        self.advance(160)
        self.assertEqual(self.call("batch_list")["rows"][0]["status"], "Bestätigt")
        self.writer.assert_called_once()

    def test_revoke_regrant_invalidates(self):
        self.enqueue()
        self.case.allow()
        self.advance()
        self.writer.assert_not_called()
        self.assertEqual(self.call("batch_list")["rows"][0]["status"], "Prüfung nötig")

    def test_cancel_drift_deadline_and_revoked_queue(self):
        s = self.enqueue()
        self.call("batch_cancel", id=s["rows"][0]["id"], confirm=True, revision=s["revision"])
        self.assertFalse(self.advance())
        self.recheck()
        self.enqueue()
        self.case.files[0]["size"] = 101
        self.advance()
        self.writer.assert_not_called()
        self.recheck()
        self.enqueue()
        self.advance(86401)
        self.recheck()
        self.enqueue()
        q = self.call("queue_list", service="radarr")
        self.call(
            "queue_mark",
            service="radarr",
            target="rejected",
            confirm=True,
            ids=[self.row["case_id"]],
            revision=q["revision"],
        )
        self.advance()
        self.writer.assert_not_called()

    def test_uncertain_reply_never_resends(self):
        self.enqueue()
        self.writer.side_effect = TimeoutError()
        self.advance()
        self.advance(80)
        self.advance(3600)
        self.writer.assert_called_once()
        self.assertEqual(self.call("batch_list")["rows"][0]["status"], "Prüfe Ergebnis")
