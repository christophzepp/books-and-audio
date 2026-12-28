"""Provider account boundaries. No tokens or network outside these fixtures."""

import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import discovery25_samples as clips
import music22
import music_discovery
import providers31 as catalog
import test_providers31 as fixture
import test_samples31 as samples
import youtube32


class Account(unittest.TestCase):
    setUp = fixture.Providers.setUp
    runop = fixture.Providers.runop
    state = fixture.Providers.state
    change = fixture.Providers.change

    def test_denial_persists_until_verified(self):
        base = "https://catalog.example"
        self.change("session", endpoint=base, attempts=8)
        with music22.database(self.ctx) as db:
            cfg = db.get("discovery")["web"]

        def search():
            return list(music_discovery.feed("web", cfg, self.ctx, "demo", 4))

        with patch.object(catalog, "read_json", side_effect=catalog.AccessDenied("HTTP 403")) as bad:
            with self.assertRaises(ValueError):
                search()
            catalog._CACHE.clear()
            self.change("clear_session")
            with self.assertRaisesRegex(ValueError, "pausiert"):
                search()
            self.assertEqual(self.state()["blocked"], "HTTP 403")
            self.assertEqual(bad.call_count, 1)
        reply = dict(active=True, expires=int(time.time() + 60), audience=base)
        with patch.object(
            catalog, "read_json", return_value=dict(reply, audience="https://unrelated.example")
        ):
            with self.assertRaises(ValueError):
                self.change("verify_session", endpoint=base)
        self.assertTrue(self.state()["blocked"])
        with patch.object(catalog, "read_json", return_value=reply) as ok:
            self.assertFalse(self.change("verify_session", endpoint=base)["blocked"])
            self.assertEqual(ok.call_args.args[1], base + "/.well-known/books-audio-session")

    def test_denied_html_and_http(self):
        for code in (200, 401, 403, 407, 429, 451, 503):
            with patch.object(catalog.requests, "Session") as s:
                response = s.return_value.__enter__.return_value.request.return_value.__enter__.return_value
                response.status_code = code
                response.headers = {"Content-Type": "text/html; charset=UTF-8"} if code in (200, 503) else {}
                with self.assertRaises(catalog.AccessDenied):
                    catalog.read_json("GET", "https://catalog.example/test")
                response.iter_content.assert_not_called()

    def test_device_code(self):
        uri = "https://library.example/tidal31/callback"
        a = self.change("start", client="test", redirect=uri, pair=True)
        self.assertNotIn("authorize", a)
        self.assertNotIn(a["device_code"], repr(self.state()))
        self.assertIn("pair_error", self.change("join", code="wrong"))
        b = self.change("join", code=a["device_code"])
        with self.assertRaises(ValueError):
            self.change("join", code=a["device_code"])
        state = parse_qs(urlsplit(b["authorize"]).query)["state"][0]
        with patch.object(catalog, "login", return_value=dict(access_token="example", expires_in=1800)):
            c = self.change("finish", callback=uri + "?state=" + state + "&code=ok")
        self.assertIn("tidal", c["linked"])
        self.assertFalse(c["pending_until"])
        self.change("start", client="test", redirect=uri, pair=True)
        for _ in range(5):
            self.change("join", code="x")
        self.assertFalse(self.state()["pending_until"])

    def test_deezer_renewal(self):
        with patch.object(catalog, "read_json", return_value={"id": 123}):
            self.change("deezer", access="testA", expires=int(time.time() + 60))
            self.change("deezer_check")
        with patch.object(catalog, "read_json", return_value={"id": 321}):
            with self.assertRaisesRegex(ValueError, "Anderes Konto"):
                self.change("deezer", access="testB")
        with patch.object(catalog.time, "time", return_value=time.time() + 180):
            with self.assertRaises(ValueError):
                self.change("deezer_check")
        self.assertEqual(self.change("forget", service="deezer")["deezer_until"], 0)

    def test_readonly_youtube(self):
        self.runop("save", {"source": "youtube", "key": "demo"})
        callback = "https://local.example/youtube32/callback"
        result = self.change(
            "google_start",
            client="my.apps.googleusercontent.com",
            secret="private-value",
            redirect=callback,
            renew=True,
        )
        self.assertNotIn("private-value", str(result))
        query = parse_qs(urlsplit(result["youtube"]["authorize"]).query)
        self.assertEqual(query["scope"], [youtube32.SCOPE])
        self.assertEqual(query["code_challenge_method"], ["S256"])
        with self.assertRaises(ValueError):
            self.change("google_finish", callback=callback + "?state=bad&code=x")
        access = dict(
            access_token="access-test",
            expires_in=600,
            refresh_token="refresh-test",
            scope=youtube32.SCOPE,
            token_type="Bearer",
        )
        with (
            patch.object(youtube32, "login", return_value=access),
            patch.object(youtube32, "read_json", return_value={"items": [{"id": "own"}]}),
        ):
            complete = callback + "?state=" + query["state"][0] + "&code=y"
            out = self.change("google_finish", callback=complete)
            self.assertTrue(out["youtube"]["linked"])
            with self.assertRaises(ValueError):
                self.change("google_finish", callback=complete)
            with music22.database(self.ctx) as db:
                cfg = db.get("discovery")["youtube"]
                for secret in ("access-test", "refresh-test", "private-value"):
                    self.assertNotIn(secret, repr([out, cfg, music_discovery.profiles(db)]))
                with patch.object(music_discovery, "request", return_value={"items": []}) as req:
                    list(music_discovery.feed("youtube", cfg, self.ctx, "list", 2, "playlist"))
                    self.assertEqual(req.call_args.args[2].get("Authorization"), "Bearer access-test")
                    self.assertNotIn("key", req.call_args.args[1])
                    list(music_discovery.feed("youtube", cfg, self.ctx, "song", 2))
                    self.assertNotIn("Authorization", req.call_args.args[2])
                cfg["google32"]["until"] = 0
                with (
                    patch.object(youtube32, "read_json", return_value={"items": [{"id": "other"}]}),
                    self.assertRaises(ValueError),
                ):
                    youtube32.authorization(cfg, self.ctx)
                self.assertEqual(youtube32.authorization(cfg, self.ctx), "access-test")
                with patch.object(youtube32, "login", side_effect=AssertionError):
                    self.assertEqual(youtube32.authorization(cfg, self.ctx), "access-test")
        with self.assertRaises(ValueError):
            youtube32.verify(dict(access, scope=youtube32.SCOPE + " other"))
        self.assertFalse(self.change("google_forget")["youtube"]["linked"])
        self.assertFalse(self.ctx["ops"].get("youtube32.cache"))


class Matched(unittest.TestCase):
    def setUp(self):
        self.s = samples.Sampler()
        self.s.setUp()
        self.addCleanup(self.s.doCleanups)

    def test_exact_local_match_no_extra_download_or_ambiguous_audio(self):
        def fake(url, args, headers):
            if "youtube" in url:
                return {
                    "items": [
                        dict(
                            snippet={"title": "X - Own title", "channelTitle": "X - Topic"},
                            id={"videoId": "a" * 11},
                        )
                    ]
                }
            return {"tracks": {"items": [dict(artists=[{"name": "X"}], name="Own title", id="B" * 22)]}}

        with patch.object(clips, "request", side_effect=fake):
            r = self.s.act("samples", **dict(self.s.data, ids=["x"], providers=["youtube", "spotify"]))
        for hit in r["samples"][0]["sources"]:
            self.assertTrue(hit.get("local_match"), hit)
            self.assertTrue(hit["href"].startswith("https://"))
            self.assertEqual(hit["preview"], "/api/care-audio/" + "a" * 32)
        with music22.database(self.s.ctx) as db:
            record = self.s.entry
            db.put(
                "audio-entry:" + "d" * 32,
                dict(record, id="d" * 32, proof=dict(record["proof"], pcm="e" * 64)),
            )
        with patch.object(clips, "request", side_effect=AssertionError):
            data = self.s.act("samples", batch="b", restore=True)
        for hit in data["samples"][0]["sources"]:
            self.assertNotIn("preview", hit)
            self.assertIn("href", hit)
