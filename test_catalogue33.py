"""Offline test cases for the Commons catalogue, accounts, preview editions and lab."""

import json
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import yaml

import catalogue33
import deezer33
import discovery25_samples as clips
import music22
import music_discovery
import providers31 as api
import test_admin_web as web
import test_providers31 as fixture
import test_samples31 as samples


class Accounts(unittest.TestCase):
    setUp = fixture.Providers.setUp
    runop = fixture.Providers.runop
    state = fixture.Providers.state
    change = fixture.Providers.change
    uri = "https://library.invalid/deezer33/callback"

    def begin(self):
        data = self.change("deezer_start", client="1234", secret="private-demo", redirect=self.uri)
        self.assertNotIn("private-demo", str(data))
        args = parse_qs(urlsplit(data["deezer"]["authorize"]).query)
        self.assertEqual(args["perms"], ["basic_access"])
        return self.uri + "?state=" + args["state"][0] + "&code=sample"

    def test_account_identity_expiration_and_replay(self):
        with patch.object(
            api, "read_json", side_effect=[{"access_token": "placeholder-abc", "expires": "3600"}, {"id": 12}]
        ) as read:
            url = self.begin()
            with self.assertRaises(ValueError):
                self.change("deezer_finish", callback=url + "&code=other")
            with self.assertRaises(ValueError):
                self.change("deezer_finish", callback=url.replace("state=", "state=abc"))
            self.assertFalse(read.called)
            data = self.change("deezer_finish", callback=url)
            self.assertIn("deezer", data["linked"])
            self.assertGreater(data["deezer_until"], time.time())
            self.assertEqual(read.call_args_list[0].args, ("POST", deezer33.EXCHANGE))
            self.assertEqual(read.call_args_list[1].kwargs["params"]["access_token"], "placeholder-abc")
            self.assertNotIn("placeholder-abc", str(data))
            with self.assertRaises(ValueError):
                self.change("deezer_finish", callback=url)
            with music22.database(self.ctx) as db:
                cfg = db.get("discovery")
                self.assertEqual(db.get(deezer33.KEY), {})
                self.assertNotIn("placeholder-abc", json.dumps([cfg, music_discovery.profiles(db)]))
                with patch.object(music_discovery, "request", return_value={"data": []}) as req:
                    list(music_discovery.feed("streamrip", cfg["streamrip"], self.ctx, "name", 1))
                    self.assertEqual(req.call_args.args[1]["access_token"], "placeholder-abc")
        self.assertNotIn("deezer", self.change("forget", service="deezer")["linked"])

    def test_cancel_expired_and_profile_change(self):
        with patch.object(api, "read_json", side_effect=AssertionError):
            url = self.begin()
            self.change("deezer_cancel")
            with self.assertRaises(ValueError):
                self.change("deezer_finish", callback=url)
            url = self.begin()
            with patch.object(time, "time", return_value=time.time() + 601):
                self.assertFalse(self.state()["deezer"])
                with self.assertRaises(ValueError):
                    self.change("deezer_finish", callback=url)
            url = self.begin()
            self.runop("save", {"source": "streamrip", "app_id": "a-new-app"})
            with self.assertRaises(ValueError):
                self.change("deezer_finish", callback=url)

    def test_trial_never_touches_production(self):
        self.change("session", endpoint="https://catalog.example", attempts=8)
        self.ctx["ops"].put(
            api.BLOCK, dict(scope=api.digest("https://catalog.example"), reason="403", time=3)
        )
        api._CACHE["previous"] = 1
        self.addCleanup(api._CACHE.clear)
        before = self.state()
        with (
            patch.object(api, "read_json", side_effect=AssertionError),
            patch.object(time, "sleep", side_effect=AssertionError),
        ):
            for settings in (
                {},
                dict(timeout_ms=1, cache_minutes=1440, attempts=10),
                dict(timeout_ms=300000, attempts=1),
            ):
                out = self.change("trial", **settings)
                self.assertEqual(len(out["trial"]), 7)
                self.assertTrue(all(row["passed"] for row in out["trial"]))
            for invalid in [dict(attempts=True), dict(timeout_ms=0), dict(cache_minutes=1441)]:
                with self.assertRaises(ValueError):
                    self.change("trial", **invalid)
        self.assertEqual(api._CACHE, {"previous": 1})
        self.assertEqual(self.state(), before)

    def test_denial_crosses_automatic_retries(self):
        with patch.object(api, "read_json", side_effect=AssertionError):
            self.assertTrue(
                all(
                    c["passed"]
                    for c in catalogue33.run(dict(endpoint="https://other.invalid", cookie="invalid"))
                )
            )


class Routes(unittest.TestCase):
    setUp = web.WebTests.setUp
    request = web.WebTests.request
    tearDown = web.WebTests.tearDown

    def test_no_secret_echo(self):
        for route in ["deezer33", "tidal31", "youtube32"]:
            status, raw, headers = self.request(
                "GET", "/" + route + "/callback?code=not-in-response&state=state"
            )
            self.assertEqual(status, 200)
            self.assertIn(b"catalogue33.js", raw)
            self.assertNotIn(b"not-in-response", raw)
            self.assertIn(("referrer-policy", "no-referrer"), headers)
            self.assertIn(("cache-control", "no-store"), headers)
        self.assertEqual(self.request("GET", "/catalogue33.js")[0], 200)

    def test_offline_stack(self):
        compose = yaml.safe_load((Path(__file__).parent / "compose.test33.yaml").read_text())
        self.assertEqual(list(compose["services"]), ["probe"])
        spec = compose["services"]["probe"]
        self.assertEqual(spec["network_mode"], "none")
        self.assertEqual(spec["user"], "1000:1000")
        self.assertTrue(spec["read_only"])
        self.assertEqual(spec["cap_drop"], ["ALL"])
        self.assertFalse(set(spec) & {"volumes", "ports", "env_file", "privileged", "devices", "depends_on"})


class Editions(unittest.TestCase):
    def setUp(self):
        self.s = samples.Sampler()
        self.s.setUp()
        self.addCleanup(self.s.doCleanups)
        r = self.s.entry
        self.ident = "d" * 32
        self.key = "audio-entry:" + self.ident
        self.alt = dict(r, id=self.ident, proof=dict(r["proof"], pcm="e" * 64))
        with music22.database(self.s.ctx) as db:
            db.put(self.key, self.alt)

        def fake(ctx, artist, src, profile):
            if src == "youtube":
                return dict(channel="X - Topic", title="X - Own title", video="y" * 11)
            return dict(track="t" * 22, title="Own title")

        with patch.object(clips, "query", side_effect=fake):
            r = self.s.act("samples", **dict(self.s.data, ids=["x"], providers=["spotify", "youtube"]))
        self.versions = r["samples"][0]["sources"]
        self.enterContext(patch.object(clips, "query", side_effect=AssertionError))

    def select(self, v, token):
        return self.s.act("samples", batch="b", restore=True, choose33=dict(stamp=v["stamp"], token=token))[
            "samples"
        ][0]["sources"]

    def test_manual_choice_and_revoke(self):
        for i in [0, 1]:
            v = self.versions[i]["versions33"]
            self.assertEqual(v["total"], 2)
            self.assertNotIn("preview", self.versions[i])
            sources = self.select(v, v["versions"][1]["token"])
            self.assertEqual(sources[i]["preview"], "/api/care-audio/" + self.ident)
            self.assertNotIn("preview", sources[1 - i])
            with self.assertRaises(ValueError):
                self.select(v, v["versions"][0]["token"])
            reset = self.select(sources[i]["versions33"], "")
            self.assertNotIn("preview", reset[i])

    def test_cross_provider_selection_and_changed_audio(self):
        a, b = [r["versions33"] for r in self.versions]
        with self.assertRaises(ValueError):
            self.select(a, b["versions"][0]["token"])
        self.select(b, b["versions"][1]["token"])
        with music22.database(self.s.ctx) as db:
            db.put(self.key, dict(self.alt, hash="9" * 64))
        restored = self.s.act("samples", batch="b", restore=True)
        self.assertNotIn("preview", restored["samples"][0]["sources"][1])
