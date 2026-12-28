import datetime as dt
import json
import unittest
from zoneinfo import ZoneInfo

import protection36 as plan


SATURDAY = dt.date(2026, 12, 26)
BERLIN = ZoneInfo("Europe/Berlin")


def at(clock):
    return dt.datetime.combine(SATURDAY + dt.timedelta(days=1), dt.time.fromisoformat(clock), BERLIN)


class ProtectionPlanTests(unittest.TestCase):
    def test_api_has_no_control_parameters_or_shared_state(self):
        cfg = plan.defaults()
        self.assertEqual(cfg, plan.validate({}))
        self.assertEqual(cfg.keys(), plan.FIELDS.keys())
        self.assertEqual(cfg.keys(), plan.HELP.keys())
        self.assertTrue(all(type(value) in (str, bool, int) for value in cfg.values()))
        self.assertTrue(all(type(k) is type(v) is str and v for k, v in plan.POLICIES.items()))
        cfg["backup_time"] = "23:00"
        self.assertEqual(plan.defaults()["backup_time"], "01:30")
        self.assertEqual(plan.validate(cfg), cfg)
        json.dumps(plan.calendar(cfg, SATURDAY))

    def test_default_timer_checks_are_not_unconditional_attempts(self):
        rows = plan.calendar({}, SATURDAY)
        self.assertTrue(all(set(row) == {"time", "id", "label"} for row in rows))
        self.assertEqual(len({r["id"] for r in rows}), len(rows))
        times = {r["id"]: r["time"] for r in rows}
        self.assertEqual((times["backup"], times["snapraid"], times["storage"]), ("01:30", "04:00", "04:15"))
        self.assertEqual([r["time"] for r in rows if r["id"].startswith("storage")], [
            "04:15", "04:30", "04:45", "05:00", "05:15", "05:30",
            "05:45", "06:00", "06:15", "06:30", "06:45", "07:00",
        ])
        self.assertEqual(rows[-1]["id"], "storage-end")
        self.assertEqual(sum("offenem Auftrag" in r["label"] for r in rows), 11)

    def test_local_weekday_is_the_next_calendar_date_even_at_clock_changes(self):
        for day in (SATURDAY, dt.date(2026, 3, 28), dt.date(2026, 10, 24), dt.date(2022, 12, 31)):
            with self.subTest(day=day):
                rows = plan.calendar({}, day)
                self.assertEqual(sum(r["id"] == "scrub-weekly" for r in rows), 1)
                self.assertTrue(any("8 %" in r["label"] for r in rows))
                following = plan.calendar({}, day + dt.timedelta(days=1))
                self.assertFalse(any("scrub" in r["id"] for r in following))

    def test_date_replaces_partial_even_before_threshold_and_never_catches_up(self):
        cfg = {"full_scrub_date": "2026-12-27", "full_scrub_time": "05:45"}
        items = [r for r in plan.calendar(cfg, SATURDAY) if "scrub" in r["id"]]
        self.assertEqual([r["id"] for r in items], ["scrub-full"])
        self.assertIn("05:45", items[0]["label"])
        self.assertIn("100 %", items[0]["label"])
        following = plan.calendar(cfg, SATURDAY + dt.timedelta(days=1))
        self.assertFalse(any("scrub" in r["id"] for r in following))
        self.assertTrue(any(r["id"] == "scrub-weekly"
                            for r in plan.calendar(cfg, SATURDAY + dt.timedelta(days=7))))

    def test_override_applies_only_to_the_projection(self):
        cfg = {"backup_time": "22:30", "snapraid_time": "04:15", "retry_start": "04:30",
               "retry_end": "05:30", "retry_interval": 30, "weekly_scrub_day": 0}
        self.assertEqual([r["time"] for r in plan.calendar(cfg, SATURDAY)],
                         ["22:30", "04:15", "04:30", "05:00", "05:30"])
        self.assertEqual(plan.calendar({}, SATURDAY)[0]["time"], "01:30")

    def test_boundaries_and_types_fail_closed(self):
        for cfg in (
            None, [], {"active": True}, {"skip_locks": True}, {"sync_enabled": True},
            {"backup_time": "1:30"}, {"snapraid_time": "04:15"}, {"backup_time": "04:00"},
            {"retry_start": "04:00"}, {"retry_start": "04:16"}, {"retry_end": "07:15"},
            {"retry_end": "04:15"}, {"retry_interval": 0}, {"retry_interval": 16},
            {"retry_limit": True}, {"retry_limit": 9}, {"conflict_delay": 29},
            {"conflict_limit": 3}, {"retry_limit": 1, "conflict_limit": 2},
            {"weekly_scrub_day": -1}, {"weekly_scrub_day": 7}, {"weekly_scrub_day": False},
            {"full_scrub_date": "20260203"}, {"full_scrub_date": "2026-02-29"},
            {"full_scrub_date": None}, {"full_scrub_time": "24:00"},
        ):
            with self.subTest(cfg=cfg), self.assertRaises(ValueError):
                plan.validate(cfg)

    def test_attempt_limits_and_exact_expiry(self):
        for reason in ("media", "stability", "lock"):
            slots = plan.retry_slots({}, SATURDAY, reason, observed=at("04:00"))
            self.assertEqual(len(slots), 8)
            self.assertEqual((slots[0], slots[-1]), ("04:15", "06:00"))
        self.assertEqual(plan.retry_slots({}, SATURDAY, "lock", observed=at("06:30"), attempts=7), ["06:45"])
        self.assertEqual(plan.retry_slots({}, SATURDAY, "lock", observed=at("06:45")), [])
        self.assertEqual(plan.retry_slots({}, SATURDAY, "lock", observed=at("04:00"), attempts=8), [])

    def test_conflict_wait_survives_reason_change_and_respects_host_deadline(self):
        self.assertEqual(plan.retry_slots({}, SATURDAY, "concurrent_changes", observed=at("04:00")),
                         ["04:30", "05:00"])
        observed = at("04:00:01").astimezone(dt.timezone.utc)
        self.assertEqual(plan.retry_slots({}, SATURDAY, "concurrent_changes", observed=observed),
                         ["04:45", "05:15"])
        self.assertEqual(plan.retry_slots({}, SATURDAY, "lock", observed=at("04:30"),
                                         attempts=2, conflict_attempts=1, not_before=at("05:01")), ["05:15"])
        self.assertEqual(plan.retry_slots({}, SATURDAY, "media", observed=at("04:30"), limited=True),
                         ["05:00", "05:30"])
        self.assertEqual(plan.retry_slots({}, SATURDAY, "lock", observed=at("04:30"),
                                         attempts=2, conflict_attempts=2), [])

    def test_no_retry_for_uncertain_or_technical_state(self):
        for reason in (None, "io", "scrub_interrupted", "journal_gap", "backup", "unknown"):
            self.assertEqual(plan.retry_slots({}, SATURDAY, reason, observed=at("04:00")), [])
        for overrides in ({"attempts": True}, {"conflict_attempts": 1}, {"transaction_open": True},
                          {"transaction_open": None}, {"not_before": at("07:00")}):
            self.assertEqual(plan.retry_slots({}, SATURDAY, "lock", observed=at("04:00"), **overrides), [])
        for stamp in (at("04:00").replace(tzinfo=None), at("04:00") - dt.timedelta(days=1)):
            self.assertEqual(plan.retry_slots({}, SATURDAY, "lock", observed=stamp), [])


if __name__ == "__main__":
    unittest.main()
