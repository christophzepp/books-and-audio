"""Fixture-only tests for long-running local metadata audits."""

from datetime import UTC, datetime

import discovery25_history as history
import music_care as care
from test_discovery23_native import Case


class LongHistory(Case):
    def setUp(self):
        super().setUp()
        self.events = []
        self.page_size = 100
        self.service = "radarr"
        for service in care.ARR:
            care.configure(
                self.ctx, {"service": service, "url": "https://owner", "key": "test", "tags": ["75"]}
            )

        def remote(cfg, service, path, params):
            self.assertEqual(service, self.service)
            self.assertEqual(path, "/api/" + care.ARR[service][0] + "/history")
            self.assertEqual(params["sortDirection"], "ascending")
            self.assertEqual(params["pageSize"], 100)
            n = params["page"]
            return {
                "page": n,
                "pageSize": self.page_size,
                "totalRecords": len(self.events),
                "records": self.events[(n - 1) * self.page_size : n * self.page_size],
            }

        self.remote = self.swap(care, "api", side_effect=remote)

    def call(self, mode="status", last=None, **p):
        if last:
            p.update(revision=last["revision"])
        return self.invoke("pow_triage_mismatch", service=self.service, mode=mode, **p)

    def test_across_thirteen_pages_report_pagination_and_duplicate_evidence(self):
        self.events = [
            {
                "id": k,
                "downloadId": "grab" + str(k),
                "sourceTitle": "Title " + str(k),
                "movieId": 1,
                "eventType": "grabbed",
            }
            for k in range(1, 1101)
        ] + [
            {
                "id": k + 1100,
                "downloadId": "GRAB" + str(k),
                "movieId": 2,
                "eventType": "downloadFolderImported",
            }
            for k in range(1, 103)
        ]
        status = self.call()
        self.assertEqual(status["phase"], "idle")
        self.assertFalse(self.remote.called)
        status = self.call("start", status)
        self.assertEqual(status["read"], 100)
        self.assertEqual(status["rows"], [])
        # Reopening via the API preserves state and doesn't touch a service.
        self.assertEqual(status, self.call())
        with care.database(self.ctx) as sql:
            found = sql.execute("SELECT dl,title FROM history25groups").fetchone()
            self.assertNotIn("grab", found[0])
            self.assertTrue(found[1].startswith("sealed:"))
        steps = 0
        while status["phase"] != "done":
            steps += 1
            self.assertLess(steps, 30)
            before = status
            status = self.call("next", status)
            self.assertLessEqual(status["checked"] - before["checked"], 100)
            self.assertLessEqual(status["read"] - before["read"], 100)
            self.assertLessEqual(len(status["rows"]), 25)
        self.assertEqual(self.remote.call_count, 13)
        self.assertEqual(status["total"], 102)
        self.assertEqual(status["checked"], 102)
        self.assertEqual(status["unpaired"], 998)
        titles = {row["title"] for n in range(1, 6) for row in self.call(result_page=n)["rows"]}
        self.assertEqual(len(titles), 102)
        self.assertIn("Title 1", titles)
        with care.database(self.ctx) as sql:
            for table in history.TABLES[1:4]:
                self.assertEqual(sql.execute("SELECT COUNT(*) FROM " + table).fetchone()[0], 0)
        care.configure(
            self.ctx,
            {"service": "radarr", "revision": care.profile_scopes(self.ctx)["radarr"], "remove": True},
        )
        with care.database(self.ctx) as sql:
            for table in history.TABLES:
                self.assertEqual(sql.execute("SELECT COUNT(*) FROM " + table).fetchone()[0], 0)

    def test_protected_group_and_late_matching_claim(self):
        self.page_size = 2
        self.events = [
            {"id": 1, "downloadId": "a", "movieId": 1, "eventType": "grabbed"},
            {"id": 2, "downloadId": "a", "movieId": 2, "eventType": "movieFileImported"},
            {"id": 3, "downloadId": "a", "movieId": 2, "eventType": "grabbed"},
            {"id": 4, "downloadId": "b", "movieId": 1, "eventType": "grabbed"},
            {"id": 5, "downloadId": "b", "movieId": 2, "eventType": "movieFileImported"},
            {
                "id": 6,
                "downloadId": "b",
                "movieId": 2,
                "movie": {"tags": [75]},
                "eventType": "downloadFailed",
            },
        ]
        status = self.call("start")
        again = self.call("next", status)
        with self.assertRaises(ValueError):
            self.call("next", status)
        done = self.call("next", again)
        self.assertEqual((done["checked"], done["skipped"], done["total"]), (1, 1, 0))

    def test_changed_history_rolls_back(self):
        self.page_size = 1
        self.events = [
            {"id": 1, "downloadId": "a", "movieId": 1, "eventType": "grabbed"},
            {"id": 1, "downloadId": "a", "movieId": 2, "eventType": "movieFileImported"},
        ]
        status = self.call("start")
        with self.assertRaisesRegex(ValueError, "doppelt"):
            self.call("next", status)
        self.events.pop()
        with self.assertRaisesRegex(ValueError, "geändert"):
            self.call("next", status)
        self.assertEqual(self.call(), status)
        self.assertEqual(self.call("start", status)["phase"], "done")

    def test_old_sonarr_pack_and_active_release(self):
        self.service = "sonarr"
        self.events = [
            {
                "id": 1,
                "downloadId": "pack",
                "sourceTitle": "Show.S03.1080p",
                "seriesId": 1,
                "eventType": "grabbed",
            },
            {
                "id": 2,
                "downloadId": "active",
                "sourceTitle": "Show.S03.1080p",
                "seriesId": 1,
                "eventType": "grabbed",
            },
        ] + [
            {
                "id": i,
                "downloadId": "s" + str(i),
                "sourceTitle": "Single.S01E02",
                "seriesId": 1,
                "eventType": "grabbed",
            }
            for i in range(3, 1101)
        ]
        previous = self.remote.side_effect
        eps = [
            {
                "id": i,
                "episodeNumber": i,
                "seasonNumber": 3,
                "airDateUtc": "2020-01-01T10:00:00Z",
                "seriesId": 1,
                "hasFile": i == 1,
            }
            for i in (1, 2)
        ]

        def remote(cfg, service, path, params):
            if path.endswith("/history"):
                return previous(cfg, service, path, params)
            if path.endswith("/episode"):
                self.assertEqual(params["includeEpisodeFile"], "false")
                return eps
            if path.endswith("/series/1"):
                return {"id": 1}
            if path.endswith("/queue"):
                return {"totalRecords": 1, "records": [{"id": 1, "downloadId": "ACTIVE"}]}
            self.fail(path)

        self.remote.side_effect = remote
        status = self.call("start")
        for _ in range(32):
            if status["phase"] == "done":
                break
            status = self.call("next", status)
        self.assertEqual(status["phase"], "done")
        self.assertEqual(status["packs"], 1)
        self.assertEqual(status["total"], 1)
        self.assertIn("S03E02", status["rows"][0]["reason"])
        self.assertEqual(sum(call.args[2].endswith("/episode") for call in self.remote.call_args_list), 1)

    def test_all_services_check_parent_and_child(self):
        for service, child in history.CHILD.items():
            self.service = service
            parent = care.ARR[service][1] + "Id"
            self.events = [
                dict(id=1, downloadId="a", eventType="grabbed", **{parent: 1, child: 10}),
                dict(id=2, downloadId="a", eventType="downloadFolderImported", **{parent: 1, child: 11}),
                dict(id=3, downloadId="a", eventType="grabbed", **{parent: 2, child: 11}),
            ]
            status = self.call("start")
            self.assertEqual(status["total"], 1)
            self.assertIn(child + " 11", status["rows"][0]["reason"])
            self.events.append(dict(id=4, downloadId="a", eventType="grabbed", **{parent: 1}))
            self.assertEqual(self.call("start", status)["total"], 0)


class Family(Case):
    def test_family_history_across_pages_for_plex_and_jellyfin(self):
        source = self.swap(care, "api")
        moment = datetime.now(UTC)
        for service in ("plex", "jellyfin"):
            scope = "1" if service == "plex" else "f" * 32
            care.configure(
                self.ctx,
                {"service": service, "url": "https://owner", "key": "test", "scope": scope, "tags": ["75"]},
            )
            for kind in ("Episode", "Audio"):

                def scan(service=service, kind=kind):
                    return self.invoke("pow_index_scan", service=service, kind=kind)

                def page(rows, service=service):
                    if service == "plex":
                        return {"MediaContainer": {"Metadata": rows, "totalSize": 102}}
                    return {"Items": rows, "TotalRecordCount": 102}

                def entry(n, family, watched=False, service=service):
                    if service == "plex":
                        r = {
                            "title": str(n),
                            "ratingKey": str(n),
                            "parentRatingKey": family,
                            "grandparentRatingKey": family,
                        }
                        if watched:
                            r.update(viewCount=1, lastViewedAt=int(moment.timestamp()))
                        return r
                    r = {"Name": str(n), "Id": str(n), "AlbumId": family, "SeriesId": family}
                    if watched:
                        r.update(UserData={"PlayCount": 1, "LastPlayedDate": moment.isoformat()})
                    return r

                source.return_value = page([entry(n, "a" if n < 99 else "b") for n in range(100)])
                self.assertEqual(scan()["next"], 2)
                source.return_value = page([entry(100, "a", True), entry(101, "c")])
                result = scan()
                self.assertEqual(result["count"], 102)
                by_title = {x["title"]: x["score"] for x in result["rows"]}
                self.assertGreater(by_title["99"], by_title["0"])
                self.assertEqual(by_title["99"], by_title["101"])
                with care.database(self.ctx) as sql:
                    self.assertEqual(sql.execute("SELECT COUNT(*) FROM series25").fetchone()[0], 0)
                source.return_value = page([entry(n, "a" if n < 99 else "b") for n in range(100)])
                earlier = self.invoke("pow_library", service=service, kind=kind)
                view = {x["title"]: x["score"] for x in earlier["rows"]}
                self.assertEqual(view["0"], by_title["0"])
                self.assertEqual(view["99"], by_title["99"])


class Backlog(Case):
    def setUp(self):
        super().setUp()
        import test_discovery25_rules as rules

        self.rules = rules.Rules()
        self.rules.setUp()
        self.addCleanup(self.rules.doCleanups)
        self.call = self.rules.call
        self.rules.schedule()

    def test_old_suggestion_two_checks_and_budget(self):
        self.rules.tick(0)
        self.rules.toggle()
        state = self.call("auto_get", service="radarr")
        self.assertEqual((state["eligible"], state["pending"]), (1, 1))
        with self.assertRaises(ValueError):
            self.call("auto_backlog", service="radarr", confirm=True, revision="old")
        self.call("auto_backlog", service="radarr", confirm=True, revision=state["revision"])
        self.rules.tick(1)
        self.rules.case.writer.assert_not_called()
        self.assertEqual(self.call("auto_get", service="radarr")["pending"], 1)
        self.rules.tick(2)
        self.rules.case.writer.assert_called_once()
        self.assertEqual(self.call("auto_get", service="radarr")["pending"], 0)
        self.rules.tick(3)
        self.rules.case.writer.assert_called_once()

    def test_not_eligible_after_rejection(self):
        self.rules.tick(0)
        self.rules.toggle()
        self.rules.tick(1)
        status = self.call("queue_list", service="radarr")
        self.call(
            "queue_mark",
            service="radarr",
            revision=status["revision"],
            target="rejected",
            confirm=True,
            ids=[status["rows"][0]["id"]],
        )
        self.assertEqual(self.call("auto_get", service="radarr")["eligible"], 0)
        self.rules.tick(2)
        self.rules.case.writer.assert_not_called()

    def test_new_dual_threshold_requires_both_scores_and_reapproval(self):
        self.rules.tick(0)
        self.rules.toggle()

        def schedule(threshold):
            self.call(
                "audit_save",
                service="radarr",
                confirm=True,
                revision=self.call("audit_state")["revision"],
                minutes=15,
                ai=True,
                threshold=0.7,
                ai_threshold=threshold,
                gate="both",
            )

        schedule(0.95)
        self.assertFalse(self.call("auto_get", service="radarr")["active"])
        self.assertEqual(self.call("auto_get", service="radarr")["eligible"], 0)
        self.rules.tick(1)
        self.assertEqual(self.call("auto_get", service="radarr")["eligible"], 0)
        schedule(0.9)
        self.assertEqual(self.call("auto_get", service="radarr")["eligible"], 1)
        self.assertFalse(self.call("auto_get", service="radarr")["active"])
        self.rules.toggle()
        self.assertEqual(self.call("auto_get", service="radarr")["pending"], 1)
        self.rules.tick(2)
        self.rules.case.writer.assert_not_called()
        self.rules.tick(3)
        self.rules.case.writer.assert_called_once()
