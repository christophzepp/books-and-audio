import json
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

from cryptography.fernet import Fernet

import music22
import music_discovery
import providers31 as catalog
import runtime22
from music_audio import Review
from operations22 import Operations


class Providers(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ctx = runtime22.context(Operations(tmp.name, Fernet.generate_key()))
        self.ctx["media_allowed"] = lambda: True
        self.runop("save", {"source": "streamrip", "app_id": "myapp"})
        self.runop("save", {"source": "web", "url": "https://catalog.example"})
        catalog._CACHE.clear()

    def runop(self, name, params):
        return music22.handle("discovery_" + name, params, self.ctx)

    def state(self):
        return self.runop("provider31_state", {})

    def change(self, op, **args):
        return self.runop("provider31_" + op, dict(revision=self.state()["revision"], confirm=True, **args))

    def test_browser_link_and_refresh(self):
        url = "https://library.example/tidal31/callback"
        data = self.change("start", client="test", redirect=url)
        q = parse_qs(urlsplit(data["authorize"]).query)
        self.assertEqual(q["code_challenge_method"], ["S256"])
        self.assertNotIn("verifier", data["authorize"])
        self.assertEqual(self.state()["authorize"], data["authorize"])
        callback = url + "?" + urlencode({"state": q["state"][0], "code": "actual"})
        with self.assertRaises(ValueError):
            self.change("finish", callback=callback.replace("library", "unknown"))
        with self.assertRaises(ValueError):
            self.change("finish", callback=url + "?state=no&code=no")
        with patch.object(
            catalog,
            "login",
            return_value=dict(access_token="secret-one", expires_in=90, refresh_token="refresh-one"),
        ) as req:
            state = self.change("finish", callback=callback)
            args = req.call_args.args[1]
            self.assertEqual(args["code"], "actual")
            self.assertGreater(len(args["code_verifier"]), 45)
        self.assertIn("tidal", state["linked"])
        with self.assertRaises(ValueError):
            self.change("finish", callback=callback)
        self.runop("save", {"source": "streamrip", "region": "US", "app_id": "myapp"})
        with patch.object(
            catalog, "login", return_value=dict(access_token="secret-two", expires_in=3600)
        ) as request:
            with (
                music22.database(self.ctx) as db,
                patch.object(catalog.time, "time", return_value=time.time() + 85),
            ):
                catalog.refresh(db, self.ctx)
                stored = db.get("discovery")["streamrip"]
                self.assertEqual(self.ctx["unseal"](stored["tokens"]["tidal"]), "secret-two")
                self.assertNotIn("secret-two", json.dumps(stored))
                self.assertEqual(request.call_args.args[1]["refresh_token"], "refresh-one")
        self.assertNotIn("tidal", self.change("forget", service="tidal")["linked"])

    def test_auth_data_never_echoed(self):
        with patch.object(catalog, "login", return_value={"user_auth_token": "token-secret"}) as auth:
            result = self.change("qobuz", email="user@example.org", password="sample-pass")
            self.assertIn("qobuz", result["linked"])
            self.assertNotIn("sample-pass", repr(auth.call_args))
        with patch.object(catalog, "read_json", return_value={"id": 38}):
            self.change("deezer", access="api-secret")
        with music22.database(self.ctx) as db:
            data = db.get("discovery")
            for value in ("token-secret", "api-secret", "sample-pass", "user@example.org"):
                self.assertNotIn(value, json.dumps([data, music_discovery.profiles(db), catalog.public(db)]))
            with patch.object(music_discovery, "request", return_value={"data": []}) as req:
                list(music_discovery.feed("streamrip", data["streamrip"], self.ctx, "demo", 3))
                self.assertEqual(req.call_args.args[2]["Authorization"], "Bearer api-secret")
        self.assertFalse("qobuz" in self.change("forget", service="qobuz")["linked"])

    def test_retry_session_scope_and_revoke(self):
        base = "https://catalog.example"
        raw = "catalog.example\tFALSE\t/\tTRUE\t" + str(int(time.time() + 60)) + "\tba_session\tfake-secret"
        with self.assertRaises(ValueError):
            self.change("session", endpoint=base, cookie=raw.replace("catalog.example", "other.example"))
        state = self.change("session", endpoint=base, cookie=raw, verify=True, attempts=2, timeout_ms=6000)
        self.assertNotIn("fake-secret", json.dumps(state))
        confirmation = dict(active=True, expires=int(time.time() + 120), audience=base)
        answer = dict(items=[dict(id="abc", title="Fixture", artist="Test")])
        with music22.database(self.ctx) as db:
            cfg = db.get("discovery")["web"]

            def read():
                return list(music_discovery.feed("web", cfg, self.ctx, "demo", 4))

            with patch.object(
                catalog, "read_json", side_effect=[confirmation, catalog.Temporary(), answer, answer]
            ) as req:
                self.assertEqual(len(read()), 1)
                self.assertEqual(read()[0]["ref"], "abc")
                self.assertEqual(req.call_count, 4)
                self.assertEqual(req.call_args.kwargs["headers"]["Cookie"], "ba_session=fake-secret")
            with patch.object(catalog, "read_json", side_effect=Review("403")) as bad:
                with self.assertRaises(Review):
                    read()
                self.assertEqual(bad.call_count, 1)
                self.assertFalse(catalog._CACHE)
        self.assertFalse(self.change("clear_session")["active"])

    def test_defaults_invalid_input_and_change_of_server(self):
        endpoint = self.state()["endpoint"]
        for key, val in (("attempts", 11), ("timeout_ms", 0), ("verify", 1), ("cache_minutes", 1441)):
            with self.assertRaises(ValueError):
                self.change("session", endpoint=endpoint, **{key: val})
        before = self.state()["revision"]
        self.change("session", endpoint=endpoint)
        with self.assertRaises(ValueError):
            self.runop("provider31_clear_session", {"revision": before, "confirm": True})
        self.runop("save", {"source": "web", "url": "https://other.example"})
        self.assertFalse(self.state()["active"])

    def test_reject_unsafe_callback(self):
        with self.assertRaises(ValueError):
            self.change("start", client="test", redirect="http://bad.example/tidal31/callback")
        with self.assertRaises(ValueError):
            self.change("start", client="test", redirect="https://bad.example/user")
