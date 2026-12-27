"""Temporary databases, mocked Arr and scoped local model."""

import time
import unittest
from unittest.mock import Mock, patch

import discovery24_imports as audit
import discovery25_rules as rules
import music22
import test_discovery23_manual as base


class Rules(unittest.TestCase):
    def setUp(self):
        self.case = base.ImportTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.call = self.case.call
        self.ctx = self.case.ctx
        self.ctx["ai_scoped"] = Mock(
            return_value={
                "ok": True,
                "candidate_id": "first",
                "confidence": 0.92,
                "reason": "good",
                "model": "local",
            }
        )
        with music22.database(self.ctx) as db:
            db.put("config", {"enabled": True, "recommendations": True})
        self.case.allow()

    def schedule(self):
        self.call(
            "audit_save",
            service="radarr",
            revision=self.call("audit_state")["revision"],
            confirm=True,
            minutes=15,
            threshold=0.7,
        )

    def toggle(self):
        v = self.call("auto_get", service="radarr")
        self.assertTrue(v["possible"])
        self.call("auto_save", service="radarr", revision=v["revision"], confirm=True, active=True, limit=1)

    def tick(self, n):
        with patch.object(time, "time", return_value=time.time() + n * 950), music22.database(self.ctx) as db:
            self.assertTrue(audit.tick(db, self.ctx))
        return self.call("audit_state")["jobs"]["radarr"]["note"]

    def save(self, **params):
        s = self.call("policy_get", service="radarr")
        return self.call("policy_save", service="radarr", revision=s["revision"], confirm=True, config=params)

    def test_label_follows_human_queue_review_and_explicit_override_wins(self):
        self.call("imports", service="radarr", ai=True)

        def mark(status):
            q = self.call("queue_list", service="radarr")
            return self.call(
                "queue_mark",
                service="radarr",
                ids=[q["rows"][0]["id"]],
                revision=q["revision"],
                target=status,
                confirm=True,
            )

        mark("rejected")
        res = self.call("accuracy_list")
        self.assertEqual(res["overall"]["outcome_agreement_rate"], 0)
        mark("suggested")
        self.assertIsNone(self.call("accuracy_list")["overall"]["outcome_agreement_rate"])
        mark("rejected")
        item = self.call("accuracy_list")["rows"][0]
        self.call("accuracy_label", id=item["id"], revision=item["revision"], outcome="accepted")
        self.assertEqual(self.call("accuracy_list")["overall"]["outcome_agreement_rate"], 1)

    def test_profile_extension_rechecked_late_and_beyond_first_hundred(self):
        from discovery25_rules import suspect

        self.assertTrue(suspect({"files": [{"path": "track.flac"}] * 100 + [{"relativePath": "last.JS "}]}))
        self.assertTrue(suspect({"files": ["safe.mp3", "extra.FOO"]}, "foo"))
        self.assertFalse(suspect({"files": ["extra.foo"]}))
        args = self.case.selection()
        preview = self.call("manual_preview", **args)
        self.save(deny_ext="mkv,mp4")
        with self.assertRaisesRegex(ValueError, "verdächtiges Dateiformat"):
            self.call("manual_copy", **args, key=preview["key"], confirm=True)
        self.case.writer.assert_not_called()

    def test_scoped_model_and_minimized_csv_data(self):
        self.save(
            template="Betrachte {candidate} und {release}", capacity="small", style="strict", retain=True
        )
        self.call("imports", service="radarr", ai=True)
        task, payload, service = self.ctx["ai_scoped"].call_args.args
        self.assertEqual(service, "radarr")
        self.assertEqual(task, "music.match")
        self.assertIn("Betrachte Movie", payload["context"])
        self.assertLessEqual(len(payload["context"]), 240)
        state = self.call("policy_get", service="radarr")
        self.assertEqual(state["count"], 1)
        result = self.call("policy_records", service="radarr", revision=state["revision"], confirm=True)
        self.assertEqual(result["rows"][0]["reason"], "good")
        self.assertNotIn("secret", str(result))
        state = self.call("policy_erase", service="radarr", revision=state["revision"], confirm=True)
        self.assertEqual(state["count"], 0)
        with self.assertRaises(ValueError):
            self.save(template="{{secret}}")

    def test_file_assessment_requires_opt_in_and_explicit_consent(self):
        args = self.case.selection()
        with self.assertRaises(ValueError):
            self.call("auto_files", confirm=True, **args)
        self.save(per_file=True)
        with self.assertRaises(ValueError):
            self.call("auto_files", **args)
        result = self.call("auto_files", confirm=True, **args)
        self.assertEqual(result["rows"][0]["decision"], "Bestätigt")
        self.case.writer.assert_not_called()

    def test_two_snapshots_verify_and_avoid_duplicate_submissions(self):
        self.schedule()
        self.tick(0)
        self.case.writer.assert_not_called()
        self.toggle()
        self.assertIn("1 Kopien", self.tick(1))
        self.case.writer.assert_not_called()
        self.assertIn("Eingereicht", self.tick(2))
        self.case.writer.assert_called_once()
        self.assertIn("Vorherigen", self.tick(3))
        self.case.verified = True
        self.case.events = [
            {
                "eventType": "downloadFolderImported",
                "downloadId": "abc",
                "movieId": 4,
                "date": "2099-01-01T00:00:00Z",
            }
        ]
        self.assertIn("bestätigt", self.tick(4))
        self.case.writer.assert_called_once()

    def test_change_and_rejection_prevent_automatic_copy(self):
        self.schedule()
        self.toggle()
        self.tick(0)
        self.case.files[0]["size"] = 900
        self.tick(1)
        self.case.writer.assert_not_called()
        states = self.call("queue_list", service="radarr")
        self.call(
            "queue_mark",
            service="radarr",
            ids=[states["rows"][0]["id"]],
            revision=states["revision"],
            target="rejected",
            confirm=True,
        )
        self.tick(2)
        self.case.writer.assert_not_called()
        self.save(confidence_floor=0.9)
        self.assertFalse(self.call("auto_get", service="radarr")["active"])

    def test_filter_and_clock(self):
        self.save(tags="5")
        self.assertFalse(self.call("imports", service="radarr")["rows"])
        self.case.row["tags"] = [5]
        self.assertTrue(self.call("imports", service="radarr")["rows"])
        with patch("time.localtime", return_value=type("Time", (), {"tm_hour": 1})):
            self.assertTrue(rules.in_window({"quiet_start": 22, "quiet_end": 6}))
            self.assertFalse(rules.in_window({"quiet_start": 2, "quiet_end": 14}))

    def test_sonarr_binding_blocks_edits_outside_download(self):
        c = self.case
        c.service = "sonarr"
        c.auth()
        c.allow()
        c.row.update(
            seriesId=4, episodeId=3, series=c.target, episode=c.episode, title="Movie.S01E03.Episode"
        )
        c.files[0].update(seriesId=4, episodeIds=[3])
        args = c.selection()
        preview = self.call("manual_preview", **args)
        handle = preview["files"][0]["handle"]
        with self.assertRaises(ValueError):
            self.call("manual_preview", **args, edits={handle: 90})
        edits = {handle: 3}
        updated = self.call("manual_preview", **args, edits=edits)
        self.call("manual_copy", **args, edits=edits, confirm=True, key=updated["key"])
        self.assertEqual(c.writer.call_args.kwargs["data"]["files"][0]["episodeIds"], [3])
