"""Use the Berlin night of the scan, including its midnight and 03:30 cutoff."""
import datetime as dt
import unittest

from host_plan40.library59 import library_deadline
from media_adapter36 import clock
from media_plan36 import preset


class LibraryWindowTests(unittest.TestCase):
    day = dt.date(2026, 12, 31)

    def at(self, stamp):
        return clock(self.day, stamp)

    def deadline(self, now, minutes=90):
        return library_deadline(now, minutes, self.at("00:00"), self.at("03:30"))

    def test_native_scan_ceiling_and_full_early_budget(self):
        task, = [t for t in preset()["tasks"] if t["id"] == "jellyfin_library"]
        self.assertEqual(task["duration"], 90)
        self.assertEqual(task["params"]["task"], "RefreshLibrary")
        self.assertEqual(self.deadline(self.at("22:00"), 120), self.at("23:30"))
        self.assertEqual(self.deadline(self.at("22:25")), self.at("23:55"))

    def test_observed_year_end_start_leaves_five_minutes_for_cancellation(self):
        now = self.at("22:36") + 51
        deadline = self.deadline(now)
        self.assertEqual(deadline - now, 78 * 60 + 9)
        self.assertEqual(deadline + 300, self.at("00:00"))

    def test_late_starts_keep_the_original_budget_across_midnight(self):
        for start in ("22:55", "23:16", "23:59", "00:00", "01:40"):
            with self.subTest(start=start):
                now = self.at(start)
                self.assertEqual(self.deadline(now), now + 3600)
        self.assertEqual(self.deadline(self.at("03:09")), self.at("03:30"))

    def test_shorter_grants_and_earlier_finish_are_binding(self):
        now = self.at("22:05")
        for minutes in (15, 60, 75):
            with self.subTest(minutes=minutes):
                self.assertEqual(self.deadline(now, minutes), now + minutes * 60)
        finish = self.at("22:45")
        self.assertEqual(library_deadline(now, 90, self.at("00:00"), finish), finish)

    def test_dst_nights_use_elapsed_seconds_and_local_finish(self):
        for night in (dt.date(2027, 3, 27), dt.date(2027, 10, 30)):
            with self.subTest(night=night):
                self.day = night
                self.assertEqual(self.deadline(self.at("22:40")), self.at("23:55"))
                now = self.at("01:50")
                self.assertEqual(self.deadline(now), min(now + 3600, self.at("03:30")))


if __name__ == "__main__":
    unittest.main()
