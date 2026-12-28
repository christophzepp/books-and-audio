"""Simulate rotating TIDAL credentials for both catalogue and scheduled queries."""

import time
import unittest
from unittest.mock import patch

import discovery23_lists as lists
import discovery23_playlists as playlists
import discovery24
import music22
import music_discovery
import providers31
import test_providers31 as fixtures


class TidalRefresh(unittest.TestCase):
    runop = fixtures.Providers.runop
    state = fixtures.Providers.state
    change = fixtures.Providers.change

    def setUp(self):
        fixtures.Providers.setUp(self)
        with music22.database(self.ctx) as db:
            db.put("config", dict(db.config, enabled=True, recommendations=True))
            self.login(db, "first")
        self.request = dict(source="streamrip", mode="tidal_track", query="Fixture", limit=4)
        self.runop("lists_save", dict(self.request, consent=True, hours=1))
        state = self.runop("plus_studio_state", {})
        self.runop("plus_studio_save", dict(revision=state["revision"], config=state["config"]))

    def login(self, db, value):
        data = db.get("discovery")
        providers31.store_tidal(
            data["streamrip"],
            self.ctx,
            "myclient",
            dict(access_token=value, expires_in=60, refresh_token="refresh-" + value),
        )
        db.put("discovery", data)

    def test_scheduled_refresh_is_stable_across_rotation_and_restart(self):
        before = self.state()
        with music22.database(self.ctx) as db:
            scope = discovery24.context(db)
            rev = playlists.revision(db, {})
            lists.publish(db, "streamrip", [dict(id="prior", title="Prior proposal")])
        with (
            patch.object(time, "time", return_value=time.time() + 40),
            patch.object(
                providers31,
                "login",
                return_value=dict(access_token="second", expires_in=3600, refresh_token="new-refresh"),
            ) as login,
            patch.object(music_discovery, "request", return_value={"data": []}) as req,
        ):
            with music22.database(self.ctx) as db:
                self.assertTrue(lists.tick(db, self.ctx))
            self.assertEqual(req.call_args.args[2]["Authorization"], "Bearer second")
            self.assertEqual(login.call_args.args[1]["refresh_token"], "refresh-first")
            with music22.database(self.ctx) as db:
                self.assertEqual(discovery24.context(db), scope)
                self.assertFalse(discovery24.state(db)["changed"])
                self.assertEqual(playlists.revision(db, {}), rev)
                self.assertEqual(lists.public(db)["rows"][0]["status"], "Aktualisiert")
                self.assertTrue(lists.public(db)["rows"][0]["valid"])
                key = db.get("suggestions")["batch"]
                source, rows = music_discovery.selection(db, dict(batch=key, ids=["prior"]))
                self.assertEqual((source, rows[0]["id"]), ("streamrip", "prior"))
                self.assertEqual(
                    "new-refresh", self.ctx["unseal"](db.get("discovery")["streamrip"]["oauth31"]["refresh"])
                )
            self.assertEqual(self.state()["revision"], before["revision"])
            self.runop("fetch", self.request)
            login.assert_called_once()

    def test_interactive_rotation_then_explicit_reauthorization(self):
        with (
            patch.object(time, "time", return_value=time.time() + 40),
            patch.object(providers31, "login", return_value=dict(access_token="next", expires_in=3600)),
            patch.object(music_discovery, "request", return_value={"data": []}) as req,
        ):
            self.runop("fetch", dict(self.request, mode="tidal_album"))
            self.assertEqual(req.call_args.args[2]["Authorization"], "Bearer next")
        with music22.database(self.ctx) as db:
            self.assertTrue(lists.public(db)["rows"][0]["valid"])
            self.assertFalse(discovery24.state(db)["changed"])
            self.login(db, "new-account")
            self.assertFalse(lists.public(db)["rows"][0]["valid"])
            self.assertTrue(discovery24.state(db)["changed"])

    def test_no_refresh_outside_window_or_on_cache_hit(self):
        with (
            patch.object(time, "time", return_value=time.time() + 40),
            patch.object(providers31, "login", side_effect=AssertionError),
            patch.object(music_discovery, "request", side_effect=AssertionError),
        ):
            with music22.database(self.ctx) as db:
                self.assertFalse(lists.tick(db, dict(self.ctx, media_allowed=lambda: False)))
                with patch.object(lists.extra, "cached", return_value=True):
                    self.assertTrue(lists.tick(db, self.ctx))
