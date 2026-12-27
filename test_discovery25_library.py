"""Powarr profile, multi-catalogue and protection tests without online services."""

import time

import discovery25_library as policy
import music22
import music_care as care
import music_discovery
import music_discovery25 as streams
import test_discovery24 as original
from test_discovery23_native import Case


class Library(Case):
    def setUp(self):
        super().setUp()
        self.now = int(time.time())
        care.configure(self.ctx, {"service": "plex", "url": "https://media", "key": "test", "scope": "7"})
        self.args = {"service": "plex", "kind": "Episode", "section": "9"}
        self.episode = {
            "title": "Title",
            "ratingKey": "100",
            "grandparentRatingKey": "90",
            "Media": [{"Part": [{"size": 128, "file": "/one/test.mkv"}]}],
        }

        def plex(config, service, path, params=None):
            data = {
                "/library/sections": {"Directory": [{"key": "9", "title": "Example"}]},
                "/library/sections/9/all": {"Metadata": [self.episode]},
            }
            return {"MediaContainer": data[path]}

        self.swap(care, "api", side_effect=plex)

    def save(self, **params):
        profile = self.invoke("pow_sections_profile", **self.args)
        return self.invoke(
            "pow_sections_save", **self.args, confirm=True, revision=profile["revision"], config=params
        )

    def review(self):
        return self.invoke("pow_library", cleanup=True, **self.args)

    def test_scoped_profile(self):
        self.assertEqual(self.review()["eligible"], 1)
        self.save(excluded=True)
        with self.assertRaises(ValueError):
            self.review()
        self.save(minimum=100)
        self.assertEqual(self.review()["eligible"], 0)
        self.args["section"] = "500"
        with self.assertRaises(ValueError):
            self.save(minimum=0)

    def test_others_progress_history_bound_to_account(self):
        def configure(token):
            music22.handle(
                "discovery_save",
                {"source": "tautulli", "url": "https://history", "key": token, "scope": "42"},
                self.ctx,
            )

        configure("test")
        self.save(history=True, primary="Home", others=3, lower=10, upper=90, started=10)
        event = {
            "date": self.now,
            "rating_key": "100",
            "friendly_name": "Home",
            "percent_complete": "54",
            "grandparent_rating_key": "90",
        }
        data = {"response": {"result": "success", "data": {"data": [event], "recordsFiltered": 1}}}
        mock = self.swap(policy, "request", return_value=data)
        self.assertFalse(self.review()["rows"])
        event["percent_complete"] = "99"
        self.assertEqual(self.review()["eligible"], 1)
        event["friendly_name"] = "Other"
        self.assertFalse(self.review()["rows"])
        event["date"] -= 4 * 86400
        self.assertEqual(self.review()["eligible"], 1)
        data["response"]["data"]["recordsFiltered"] = 25
        with self.assertRaises(ValueError):
            self.review()
        configure("changed")
        mock.reset_mock()
        with self.assertRaises(ValueError):
            self.review()
        mock.assert_not_called()

    def test_torrent_owner_and_unknown_protected(self):
        import music_clients

        with music22.database(self.ctx) as db:
            db.put("clients", {"test": {"kind": "qbittorrent"}})
        self.save(protect_torrents=True)
        mock = self.swap(music_clients, "inspect", return_value=[{"path": "/one"}])
        self.assertEqual(self.review()["eligible"], 0)
        mock.return_value = [{"path": "/elsewhere/test.mkv"}]
        self.assertEqual(self.review()["eligible"], 0)
        mock.return_value = [{"path": "/torrent/incoming"}]
        self.assertEqual(self.review()["eligible"], 1)
        self.save(protect_torrents=True, torrent_paths="/torrent/incoming => /one")
        self.assertEqual(self.review()["eligible"], 0)
        for invalid in ("/ => /one", "/dl => /x/../y", "/dl => /one;/dl => /two"):
            with self.assertRaises(ValueError):
                self.save(protect_torrents=True, torrent_paths=invalid)
        mock.return_value = [{"path": None}]
        with self.assertRaises(ValueError):
            self.review()
        mock.return_value = []
        self.assertEqual(self.review()["eligible"], 1)

    def test_ignore_unignore_persists(self):
        self.args["section"] = ""
        care.configure(
            self.ctx,
            {
                "service": "plex",
                "url": "https://media",
                "key": "test",
                "scope": "9",
                "revision": care.profile_scopes(self.ctx)["plex"],
            },
        )
        report = self.invoke("pow_index_scan", **self.args)
        for action, count in [("ignore", 0), ("new", 1), ("later", 0), ("new", 1)]:
            report = self.invoke(
                "pow_index_mark",
                **self.args,
                generation=report["generation"],
                rows=report["rows"],
                decision=action,
            )
            self.assertEqual(self.review()["eligible"], count)


class Link(original.Disposal):
    def test_scoped_suggestions_omit_pending_and_preserve_single_preview(self):
        def read():
            return self.invoke("pow_library", service="jellyfin", kind="Movie",
                               cleanup=True, suggestions=True, simulate=True)
        first = read()
        self.assertEqual(len(first["rows"]), 1)
        self.assertNotIn("selection", first["rows"][0])
        self.assertNotIn("/films/", str(first))
        self.assertFalse(first["auto_reason"])
        self.plan(days=7)
        added = read()
        self.assertEqual(added["eligible"], 0)
        self.assertEqual(added["rows"], [])
        self.assertNotEqual(first["snapshot"], added["snapshot"])
        self.assertEqual(len(self.act("state")["rows"]), 1)
        self.remote.assert_not_called()

    def test_scoped_pending_advice_once_without_automatic_deletion(self):
        from discovery24_cleanup import review_pending

        args = {"service": "jellyfin", "kind": "Movie"}
        before = self.invoke("pow_sections_profile", **args)
        self.invoke(
            "pow_sections_save",
            **args,
            revision=before["revision"],
            confirm=True,
            config={"pending_advice": True},
        )
        rows = self.invoke("pow_library", cleanup=True, **args)["rows"]
        self.args = {"selection": rows[0]["selection"], "file": 30}
        self.plan()
        calls = []
        self.ctx["ai"] = lambda *args: calls.append(args) or {"ok": True, "reason": "Behalten"}
        with music22.database(self.ctx) as db:
            self.ctx["media_allowed"] = lambda: False
            self.assertFalse(review_pending(db, self.ctx))
            self.ctx["media_allowed"] = lambda: True
            self.assertTrue(review_pending(db, self.ctx))
            self.assertFalse(review_pending(db, self.ctx))
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.act("state")["rows"][0]["reason"], "Behalten")
        self.remote.assert_not_called()

    def test_link_does_not_authorize_deletion(self):
        pr = self.act("preview", **self.args)
        self.act("link", **self.args, key=pr["key"], confirm=True)
        self.assertFalse(self.act("state")["enabled"])

        def check():
            return self.invoke("pow_library", service="jellyfin", kind="Movie", cleanup=True)

        self.assertEqual(check()["linked"], 1)
        self.source["UserData"]["PlayCount"] += 1
        self.assertEqual(check()["linked"], 0)
        self.remote.assert_not_called()


class Catalog(Case):
    def setUp(self):
        super().setUp()
        with music22.database(self.ctx) as db:
            db.put("config", dict(db.config, recommendations=True))

    def cmd(self, action, **kw):
        return music22.handle("discovery_" + action, kw, self.ctx)

    def test_segregated_access(self):
        self.cmd(
            "save",
            source="streamrip",
            tidal_access="tidal-test",
            qobuz_access="qobuz-test",
            app_id="app",
            tracks_delta=1,
            year_delta=1,
        )
        self.assertNotIn("qobuz-test", str(self.cmd("list")))
        albums = [
            {
                "id": "2",
                "title": "Name",
                "performer": {"name": "Artist"},
                "tracks_count": 14,
                "release_date": "2020-01-02",
            }
        ]
        remote = self.swap(music_discovery, "request", return_value={"albums": {"items": albums}})

        def fetch(year):
            return self.cmd(
                "fetch", source="streamrip", mode="qobuz_album", query="Artist", tracks=15, year=year
            )["rows"]

        self.assertEqual(fetch(2021)[0]["provider"], "qobuz")
        self.assertEqual(remote.call_args.args[2]["X-User-Auth-Token"], "qobuz-test")
        self.assertNotIn("tidal-test", str(remote.call_args))
        self.assertFalse(fetch(2016))
        self.cmd("save", source="streamrip", app_id="changed")
        with self.assertRaises(ValueError):
            fetch(2020)
        self.assertTrue(streams.accepted({"title": "Test"}, {}))
        self.assertFalse(streams.accepted({"title": "Test"}, {"ban": "Test"}))

    def test_country_and_priority(self):
        self.cmd(
            "save",
            source="lucida",
            scope="DE",
            url="https://catalog",
            priority_order="tidal,amazon",
            countries="DE,AT",
        )
        value = {"results": {"success": True, "results": {"tracks": [{"id": "1", "title": "Example"}]}}}
        remote = self.swap(music_discovery, "request", side_effect=[RuntimeError(), value, value, value])
        rows = self.cmd("fetch", source="lucida", query="Artist")["rows"]
        self.assertEqual([(r["provider"], r["country"]) for r in rows], [("tidal", "AT"), ("amazon", "DE")])
        self.assertEqual(remote.call_count, 4)
