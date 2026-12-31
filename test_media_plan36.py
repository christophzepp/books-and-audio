"""Public contract for the editable media preset. No real host or service calls."""
import datetime as dt
import json
import unittest
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

import maintenance22 as m
from media_plan36 import DESCRIPTIONS, preset
from operations22 import digest


PHASES = """
ta_metadata ta_thumbnails tdarr_video sonarr_files sportarr_files radarr_files
whisparr_files whisparr-v3_files lidarr_files jellyfin_library bazarr_health
bazarr_movies bazarr_series bazarr_missing_movies bazarr_missing_series bazarr_upgrades
jellyfin_intros jellyfin_chapters jellyfin_trickplay jellyfin_segments readarr_files
bookorbit_audiobooks bookorbit_books bookshelf_files chaptarr_files
""".split()
ORDER = ["neutarr_evening", "neutarr_handoff", *PHASES, "neutarr_tail"]
PLAYBACK = {"tdarr_video", "jellyfin_intros", "jellyfin_chapters", "jellyfin_trickplay"}


class MediaPlan(unittest.TestCase):
    def setUp(self):
        self.plan = preset()
        self.cfg = m.validate(dict(m.DEFAULTS, **self.plan))
        self.rows = {t["id"]: t for t in self.cfg["tasks"]}
        self.zone = ZoneInfo("Europe/Berlin")
        self.date = dt.date(2026, 12, 28)
        self.approved = {name: digest(m.template(t)) for name, t in self.rows.items()}

    def status(self, now):
        return dict(timestamp=now.timestamp(), backup=False, snapraid=False, storage=False,
                    inflight=False, free_gib=250, busy=[], heavy_busy=False, playback_busy=False,
                    all_drives_running=False, approved_tasks=self.approved,
                    backup_ok=str(self.date), last_ok=True, timer_active=True)

    def test_complete_plan_and_serial_dependencies(self):
        self.assertEqual(self.cfg["mode"], "compare")
        self.assertNotIn("mode", self.plan)
        self.assertEqual(list(self.rows), ORDER)
        self.assertEqual(set(DESCRIPTIONS), set(ORDER))
        for index, name in enumerate(ORDER):
            task = self.rows[name]
            with self.subTest(task=name):
                self.assertEqual(task, m.task_definition(task))
                self.assertTrue(task["enabled"])
                self.assertTrue(DESCRIPTIONS[name].strip())
                self.assertEqual(task["deps"], [] if index < 2 else [ORDER[index - 1]])
                self.assertEqual(task["days"], list(range(7)))
                self.assertEqual(task["retries"], 0)
                self.assertIn("media-nightly", task["resources"])
                self.assertIn(task["target"], task["resources"])
        self.assertEqual(len(set(self.approved.values())), len(ORDER))
        self.assertFalse(set(self.rows).intersection(m.PROTECTED))
        self.assertFalse({t["target"] for t in self.rows.values()}.intersection(m.PROTECTED))

    def test_editability_and_host_approval(self):
        self.plan["tasks"][0]["params"]["lidarr_sync"] = False
        self.plan["tasks"][0]["days"].clear()
        self.plan["tasks"][-1]["deps"].clear()
        again = preset()
        self.assertTrue(again["tasks"][0]["params"]["lidarr_sync"])
        self.assertTrue(again["tasks"][-1]["params"]["lidarr_sync"])
        self.assertEqual(again["tasks"][0]["days"], list(range(7)))
        self.assertEqual(again["tasks"][-1]["deps"], ["chaptarr_files"])
        now = m.when(self.date, "22:01", self.zone)
        task = self.rows["ta_metadata"]
        snap = self.status(now)
        done = set(task["deps"])
        self.assertEqual(m.decide(task, self.cfg, now, snap, done), "bereit")
        self.assertNotEqual(m.decide(task, self.cfg, now, snap, set()), "bereit")
        self.assertNotEqual(m.decide(task, self.cfg, now, dict(snap, approved_tasks={}), done), "bereit")
        changed = dict(task, params=dict(task["params"], workers=2))
        self.assertNotEqual(m.decide(changed, self.cfg, now, snap, done), "bereit")
        for guard in m.PROTECTED:
            self.assertNotEqual(m.decide(task, self.cfg, now, dict(snap, **{guard: True}), done), "bereit")

    def test_no_private_endpoints_or_unapproved_commands(self):
        for task in self.rows.values():
            self.assertEqual(task["kind"], "app")
            self.assertIn(task["action"], {"check", "scan", "run"})
            names = set(task["params"])
            self.assertFalse(names & {"argv", "command", "script", "password", "token", "path", "url"})
            self.assertTrue(all(type(v) in (str, bool, int) for v in task["params"].values()))
        data = json.dumps([self.plan, DESCRIPTIONS])
        for private_fragment in ("/", "://", "@", "127.0.", "192.168.", ".service", ".timer", "--"):
            self.assertNotIn(private_fragment, data)

    def test_windows_duration_and_admission_reserve(self):
        self.assertEqual({k: v for k, v in self.plan.items() if k != "tasks"}, dict(
            start="22:00", media_end="00:00", heavy_end="02:30", latest="03:15",
            end="03:30", tdarr_queue="23:15", tdarr_encode="23:50", tdarr_end="00:00", min_free=200))
        expected = {
            "neutarr_evening": ("19:45", "21:44", 120, 1, "21:45"),
            "ta_metadata": ("22:00", "02:15", 90, 60, "03:30"),
            "tdarr_video": ("22:00", "23:15", 60, 0, "00:00"),
            "jellyfin_library": ("22:00", "03:10", 60, 5, "03:30"),
            "bazarr_health": ("22:00", "02:45", 15, 30, "03:30"),
            "jellyfin_trickplay": ("22:00", "02:25", 90, 5, "02:30"),
            "jellyfin_segments": ("22:00", "03:10", 90, 5, "03:30"),
            "readarr_files": ("22:00", "03:00", 30, 15, "03:30"),
            "chaptarr_files": ("22:00", "02:00", 90, 90, "03:30"),
            "neutarr_tail": ("01:30", "02:59", 90, 1, "03:00"),
        }
        for name, limits in expected.items():
            task = self.rows[name]
            p = task["params"]
            self.assertEqual((task["start"], task["latest"], task["duration"], p["min_start_minutes"],
                              p["finish_by"]), limits, name)
        for task in self.rows.values():
            p = task["params"]
            self.assertEqual(m.offset(task["latest"]) + p["min_start_minutes"], m.offset(p["latest_dispatch"]))
            self.assertLessEqual(m.offset(p["latest_dispatch"]), m.offset(p["finish_by"]))
            self.assertLessEqual(m.offset(task["start"]) + task["duration"], m.offset(p["finish_by"]))

    def test_all_windows_have_budget_including_clock_changes(self):
        for date in (self.date, dt.date(2027, 3, 27), dt.date(2027, 10, 30)):
            now = m.when(date, "19:45", self.zone)
            rows = m.preview(self.cfg, now)
            self.assertEqual(len(rows), len(ORDER) * 7)
            self.assertTrue(all(r["budget"] for r in rows))
            for task in self.rows.values():
                start, latest, finish = m.span(task, self.cfg, date, self.zone)
                self.assertLessEqual(start, latest)
                self.assertLess(latest, finish)
                self.assertEqual(m.night(dt.datetime.fromtimestamp(start, self.zone)), date)

    def test_neutarr_windows_and_lidarr_handoff(self):
        self.assertEqual(self.rows["jellyfin_library"]["deps"], ["lidarr_files"])
        self.assertFalse(self.rows["neutarr_handoff"]["params"]["search"])
        self.assertEqual([k for k, t in self.rows.items() if t["after_backup"]], ["neutarr_tail"])
        for name in ("neutarr_evening", "neutarr_tail"):
            task = self.rows[name]
            p = task["params"]
            self.assertTrue(p["lidarr_sync"] and p["require_state_locks"])
            self.assertEqual((p["lease_seconds"], p["renew_seconds"]), (45, 10))
            self.assertEqual((p["sync_before_minutes"], p["sync_after_minutes"]), (15, 4))
            now = m.when(self.date, task["start"], self.zone)
            snap = self.status(now)
            self.assertNotEqual(m.decide(task, self.cfg, now, dict(snap, free_gib=199), set(task["deps"])), "bereit")
        self.assertTrue(task["params"]["requires_backup_at_media_end"])
        self.assertNotEqual(m.decide(task, self.cfg, now, dict(snap, backup_ok=""), set(task["deps"])), "bereit")

    def test_playback_veto_and_video_limits(self):
        self.assertEqual({name for name, t in self.rows.items() if t["params"].get("playback")}, PLAYBACK)
        now = m.when(self.date, "22:20", self.zone)
        for name in PLAYBACK:
            task = self.rows[name]
            p = task["params"]
            self.assertTrue(p["unknown_busy"] and p["jellyfin"] and p["audiobookshelf"])
            self.assertEqual((p["pause_minutes"], p["max_poll_gap_seconds"], p["idle_grace_seconds"]), (30, 120, 120))
            for busy in ("media", "gpu", "disks"):
                snap = dict(self.status(now), busy=[busy])
                self.assertNotEqual(m.decide(task, self.cfg, now, snap, set(task["deps"])), "bereit")
        tdarr = self.rows["tdarr_video"]["params"]
        self.assertEqual(tdarr["encoder_end"], self.plan["tdarr_encode"])
        self.assertTrue(tdarr["idle_before_deferral"] and tdarr["require_process_exit"])
        self.assertTrue(tdarr["require_native_idle"] and tdarr["require_verified_publication"])
        self.assertTrue(1 <= tdarr["max_files"] <= 3)
        self.assertTrue(0 < tdarr["max_source_gib"] <= 50)
        self.assertGreaterEqual(tdarr["min_free_gib"], 200)
        self.assertGreaterEqual(tdarr["min_age_hours"], 24)
        self.assertGreaterEqual(tdarr["min_saving_percent"], 15)

    def test_native_checks_are_integrated_not_duplicate_launches(self):
        for name in ("ta_metadata", "ta_thumbnails"):
            p = self.rows[name]["params"]
            self.assertEqual((p["workers"], p["resume"], p["resume_minutes"]), (1, "manual", 45))
            self.assertTrue(p["resume_observe_only"] and p["resume_once"] and p["resume_matching_history"])
            self.assertFalse(p["republish"])
        self.assertEqual(self.rows["jellyfin_library"]["params"]["autopulse"], "counts_only")
        self.assertTrue(self.rows["bazarr_upgrades"]["params"]["skip_after_throttle"])
        self.assertEqual([self.rows["bookorbit_" + k]["params"]["library_id"] for k in ("audiobooks", "books")], [1, 2])
        for name in ("bookshelf_files", "chaptarr_files"):
            p = self.rows[name]["params"]
            self.assertTrue(p["require_verified_layout"] and p["require_verified_indexer"])
            self.assertFalse(p["automatic_import"] or p["rename_books"])
        self.assertFalse(self.rows["chaptarr_files"]["params"]["initial_import"])

    def test_comparison_does_not_dispatch(self):
        now = m.when(self.date, "22:01", self.zone)
        ops = Mock()
        ops.clock.return_value = now.timestamp()
        ops.get.return_value = {}
        host = Mock()
        ctx = dict(ops=ops, host=host)
        status = self.status(now)
        decisions = {name: "bereit" for name in self.rows}
        with patch.object(m, "inspect", return_value=(self.cfg, now, status, [], [], decisions)), \
                patch("reports22.deliver"):
            m.tick(ctx)
        host.assert_not_called()


if __name__ == "__main__":
    unittest.main()
