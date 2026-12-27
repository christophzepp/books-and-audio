import discovery25_health as health
import music_care as care
from test_discovery23_native import Case


class LocalCoverage(Case):
    def test_artists_can_be_explained_but_never_selected_for_removal(self):
        self.mock.return_value = dict(
            Items=[self.rows[0], dict(self.rows[1], Tags=["private"])], TotalRecordCount=2
        )
        result = self.invoke("pow_library", service="jellyfin", kind="MusicArtist", reasons=True)
        self.assertEqual(len(result["rows"]), 1)
        row = result["rows"][0]
        self.assertNotIn("selection", row)
        self.ctx["ai"] = lambda task, payload: dict(ok=True, reason="Beispiel")
        self.assertEqual(self.invoke("pow_remove_explain", explain=row["explain"])["reason"], "Beispiel")
        with self.assertRaises(ValueError):
            self.invoke("pow_remove_preview", selection=row["explain"], file=1)

    def test_scored_recommendations_have_independent_anchor_and_window(self):
        from discovery25_scorecard import aggregate

        now = 100 * 86400
        past = now - 20 * 86400
        items = {
            k: {"at": past, "vote": k, "bucket": "new", "sources": ["primary", "secondary"]}
            for k in ("a", "b", "c", "d", "e")
        }
        items["a"]["added"] = now - 100
        items["b"]["at"] = now - 200
        plays = {"a": [past + 20], "c": [past + 1], "d": [now], "e": [past - 1]}
        result = aggregate(items, plays, {"e"}, now, 30, 7)
        self.assertEqual(
            result["totals"],
            {"suggested": 5, "added": 1, "rejected": 1, "pending": 3, "hits": 1, "measurable": 4},
        )
        self.assertEqual([r["hit_rate"] for r in result["rows"]], [0.25] * 3)
        self.assertEqual(aggregate(items, plays, set(), now, 7, 30)["totals"]["suggested"], 1)
        plays["a"].append(now - 99)
        self.assertEqual(aggregate(items, plays, set(), now, 30, 7)["hit_rate"], 0.5)

    def test_play_index_only_current_account_verified_minimum_time(self):
        import music22
        from discovery25_scorecard import digest, history, play_index

        with music22.database(self.ctx) as db:
            cfg = {
                "order": "lastfm",
                "lastfm": "private",
                "verified_seconds": True,
                "min_seconds": 30,
                "tolerance": 15,
            }
            key = history.account_key(db, cfg)
            history.table(db)
            for i, (account, duration) in enumerate([(key, None), (key, 4), ("other", 120), (key, 120)]):
                db.db.execute(
                    "INSERT INTO listen24 VALUES (?,?,?,?,?,?,?,?,?)",
                    (account, "lastfm", str(i), 100 * i, "Example", "Track", "", 200, duration),
                )
            self.assertEqual(dict(play_index(db, cfg, 500, 0)), {digest("example"): [300]})

    def setUp(self):
        super().setUp()
        care.configure(
            self.ctx,
            {
                "service": "jellyfin",
                "url": "http://jelly",
                "key": "test",
                "scope": "f" * 32,
                "tags": ["private"],
            },
        )
        care.configure(
            self.ctx, {"service": "radarr", "url": "http://radarr", "key": "test", "tags": ["bad"]}
        )
        self.mock = self.swap(care, "api")
        self.rows = [{"Id": str(i), "Name": "film-" + str(i), "ProductionYear": 2020} for i in range(101)]

    def act(self, a="list", kind="Movie", **kwargs):
        return self.invoke("pow_index_" + a, service="jellyfin", kind=kind, **kwargs)

    def test_completed_generation_with_years_duplicates_and_private_media(self):
        self.mock.return_value = {"Items": self.rows[:100], "TotalRecordCount": 101}
        self.assertEqual(self.act("scan")["next"], 2)
        self.mock.return_value = {"Items": self.rows[100:], "TotalRecordCount": 101}
        gen = self.act("scan")["generation"]
        self.mock.return_value = [
            {"id": 10, "title": "film 0", "year": 2021},
            {"id": 11, "title": "film 1", "year": 2019},
            {"id": 14, "title": "film 1", "year": 2021},
            {"id": 20, "title": "film 2", "year": 2020, "tags": ["bad"]},
            {"id": 4, "title": "film-100", "year": 2020},
        ]
        stats = self.act("links", generation=gen)["health"]
        self.assertEqual((stats["linked"], stats["ambiguous"], stats["missing"]), (2, 1, 98))
        self.assertEqual(self.mock.call_count, 3)
        self.mock.reset_mock()
        self.ctx["media_allowed"] = lambda: False
        self.assertEqual(stats, self.act(page=2)["health"])
        with self.assertRaises(ValueError):
            self.act("links", generation=gen)
        self.mock.assert_not_called()
        rev = care.profile_scopes(self.ctx)["radarr"]
        care.configure(
            self.ctx, {"service": "radarr", "url": "http://different", "key": "test", "revision": rev}
        )
        self.assertNotIn("linked", self.act()["health"])

    def test_partial_does_not_replace_artwork_totals_and_credentials_are_not_saved(self):
        self.mock.return_value = {
            "Items": [
                dict(self.rows[0], ImageTags={"Primary": "secret-url"}),
                self.rows[1],
                dict(self.rows[2], Tags=["private"]),
            ],
            "TotalRecordCount": 3,
        }
        data = self.act("scan", "MusicArtist")
        self.assertEqual(data["health"], {"artists": 2, "images": 1, "missing": 1})
        self.assertNotIn("secret-url", str(data))
        self.mock.return_value = {"Items": self.rows[:100], "TotalRecordCount": 101}
        self.assertEqual(self.act("scan", "MusicArtist")["health"], data["health"])
        with care.database(self.ctx) as sql:
            self.assertNotIn("secret-url", str(sql.execute("SELECT * FROM evidence25").fetchall()))

    def test_mapping_uses_original_parent_and_preserves_choice_across_collisions(self):
        self.assertEqual(
            health.key_for("Episode", {"SeriesName": "S_How"}),
            health.key_for("Episode", {"grandparentTitle": "S How"}),
        )
        self.assertEqual(
            health.key_for("Audio", {"AlbumArtist": "Queen"}),
            health.key_for("Audio", {"grandparentTitle": "Queen"}),
        )
        self.assertEqual(health.key_for("Audio", {"Artists": ["Artist A", "Artist B"]}), ("", 0))
