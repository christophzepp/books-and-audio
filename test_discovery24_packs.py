"""Original Powarr pack audit against offline Sonarr data using the music dispatcher."""

import time
from datetime import UTC, datetime
from unittest.mock import patch

import music_care as care
from test_discovery23_native import Case


class PackAudit(Case):
    def setUp(self):
        super().setUp()
        care.configure(self.ctx, {"service": "sonarr", "url": "https://sonarr", "key": "test", "tags": ["9"]})
        self.queue = {"totalRecords": 0, "records": []}
        self.series = {"id": 4, "tags": []}
        now = datetime.now(UTC).isoformat()
        grab = {
            "sourceTitle": "Show.S01.1080p",
            "seriesId": 4,
            "downloadId": "123",
            "date": now,
            "eventType": "grabbed",
        }
        self.rows = [
            grab,
            grab,
            dict(grab, sourceTitle="Anime.001-003", downloadId="456"),
            dict(grab, sourceTitle="Show.S01E01", downloadId="789"),
            dict(grab, sourceTitle="Other.S02", downloadId="10", tags=[9]),
            dict(grab, downloadId="11", eventType="episodeFileImported"),
        ]
        self.episodes = [
            {
                "id": i,
                "seriesId": 4,
                "hasFile": i == 1,
                "seasonNumber": 1 if i <= 2 else 2,
                "episodeNumber": i,
                "absoluteEpisodeNumber": i,
                "airDateUtc": now if i < 4 else "2099-01-01",
            }
            for i in range(1, 5)
        ]

        def remote(cfg, name, path, params):
            self.assertEqual(name, "sonarr")
            if path.endswith("/history"):
                return {"records": self.rows}
            if path.endswith("/queue"):
                return self.queue
            if path.endswith("/series/4"):
                return self.series
            if path.endswith("/episode"):
                self.assertEqual(params, {"seriesId": 4})
                return self.episodes
            raise AssertionError(path)

        self.remote = self.swap(care, "api", side_effect=remote)

    def act(self, action="state", **p):
        if action not in ("state", "archive") and "revision" not in p:
            p.update(revision=self.act()["revision"], confirm=True)
        return self.invoke("pow_packs_" + action, service="sonarr", **p)

    def test_scopes_and_protected_entries(self):
        result = self.act("run")
        self.assertEqual(result["checked"], 2)
        self.assertEqual(self.remote.call_count, 4)
        findings = {r["scope"]: r for r in result["rows"]}
        self.assertEqual(findings["S01"]["missing"], ["S01E02"])
        self.assertEqual(findings["1-3 (absolut)"]["missing"], ["2", "3"])
        result = self.act("run", minimum=50, anime_minimum=33)
        self.assertFalse(result["rows"])
        result = self.act("run", anime=False)
        self.assertEqual(result["checked"], 1)
        self.series["tags"] = [9]
        self.assertEqual(self.act("run")["checked"], 0)

    def test_grabs_in_queue_or_incomplete_queue(self):
        self.queue.update(totalRecords=1, records=[{"downloadId": "123"}])
        self.assertEqual(self.act("run")["checked"], 1)
        self.queue.update(totalRecords=2)
        with self.assertRaises(ValueError):
            self.act("run")
        self.assertEqual(self.act()["checked"], 1)
        with self.assertRaises(ValueError):
            self.act("run", minimum=101)

    def test_ignore_restores_and_recalculates(self):
        result = self.act("run", anime=False)
        key = result["rows"][0]["id"]
        self.assertTrue(self.act("ignore", id=key)["rows"][0]["ignored"])
        with self.assertRaises(ValueError):
            self.act("restore", revision=result["revision"], confirm=True, id=key)
        self.assertTrue(self.act("run", anime=False)["rows"][0]["ignored"])
        self.assertFalse(self.act("restore", id=key)["rows"][0]["ignored"])
        self.act("ignore", id=key)
        self.episodes[0]["hasFile"] = False
        self.assertFalse(self.act("run", anime=False)["rows"][0]["ignored"])

    def test_archive_import_idempotent_and_profile_bound(self):
        self.assertEqual(self.act("archive")["total"], 0)
        self.assertFalse(self.remote.called)
        self.assertEqual(self.act("pull")["new"], 4)
        self.assertEqual(self.act("pull")["new"], 0)
        care.configure(
            self.ctx,
            {
                "service": "sonarr",
                "url": "https://different",
                "key": "new",
                "revision": care.profile_scopes(self.ctx)["sonarr"],
            },
        )
        self.assertEqual(self.act("archive")["total"], 0)

    def test_schedule_stops_after_profile_change(self):
        plan = self.act("save", hours=2)
        self.assertTrue(plan["scheduled"])
        self.assertFalse(self.remote.called)
        self.assertFalse(self.tick())
        later = time.time() + 9000
        with patch("time.time", return_value=later):
            self.ctx["media_allowed"] = lambda: False
            self.assertFalse(self.tick())
            self.ctx["media_allowed"] = lambda: True
            self.assertTrue(self.tick())
            self.assertEqual(self.act()["checked"], 2)
        care.configure(
            self.ctx,
            {
                "service": "sonarr",
                "url": "https://different",
                "key": "new",
                "revision": care.profile_scopes(self.ctx)["sonarr"],
            },
        )
        self.remote.reset_mock()
        with patch("time.time", return_value=later + 9000):
            self.assertFalse(self.tick())
            self.assertFalse(self.remote.called)
        self.assertFalse(self.act()["rows"])
