import json
import os
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from cryptography.fernet import Fernet

import ai22
import ai22_providers
import backup25
import identity25
import runtime22
import test_admin_web as fixtures
import test_ai22
from operations22 import Operations


class Access(unittest.TestCase):
    request = fixtures.WebTests.request
    bootstrap = fixtures.WebTests.bootstrap
    tearDown = fixtures.WebTests.tearDown

    def setUp(self):
        fixtures.WebTests.setUp(self)
        self.server.operations = Operations(self.root / "ops", Fernet.generate_key())
        self.bootstrap()
        self.creds = dict(password="valid-password-long")

    def test_limit_proxies_default_and_duplicate(self):
        self.assertEqual(
            self.request(
                "POST", "/api/account", dict(self.creds, action="identity25", allow="10.1.1.1", minutes=15)
            )[0],
            400,
        )
        p = dict(
            self.creds,
            action="identity25",
            proxies="127.0.0.1",
            header="Remote-User",
            minutes=15,
            confirm=True,
        )
        self.assertEqual(self.request("POST", "/api/account", p)[0], 200)
        self.assertEqual(self.request("GET", "/api/session")[0], 403)
        headers = [("X-Forwarded-For", "10.1.2.3"), ("Remote-User", "Testuser")]
        result = self.request("GET", "/api/session", extra=headers)
        self.assertFalse(json.loads(result[1])["authenticated"])
        self.assertEqual(
            self.request("POST", "/api/identity/start", dict(kind="proxy"), extra=headers + headers[1:])[0],
            403,
        )
        self.assertEqual(
            self.request("POST", "/api/identity/start", dict(kind="proxy"), extra=headers)[0], 200
        )
        self.clock[0] += 901
        self.assertFalse(json.loads(self.request("GET", "/api/session", extra=headers)[1])["authenticated"])

    def test_local_and_only_after_link(self):
        p = dict(self.creds, action="identity25", minutes=10, local="127.0.0.1", confirm=True)
        self.assertEqual(self.request("POST", "/api/account", dict(p, only=True))[0], 400)
        self.assertEqual(self.request("POST", "/api/account", dict(p, local="0.0.0.0/0"))[0], 400)
        self.assertEqual(self.request("POST", "/api/account", p)[0], 200)
        self.request("GET", "/api/session")
        self.assertEqual(self.request("POST", "/api/identity/start", dict(kind="local"))[0], 200)

    def test_oidc_state_and_plex(self):
        self.server.cookie_secure = True
        issuer = "https://auth.example"

        def post(path, p):
            resp = self.request("POST", path, p, origin="https://127.0.0.1:8790")
            return resp[0], json.loads(resp[1])

        doc = {
            "issuer": issuer,
            "authorization_endpoint": issuer + "/authorize",
            "token_endpoint": issuer + "/token",
            "jwks_uri": issuer + "/keys",
        }
        with patch("identity25.remote", return_value=doc):
            code, req = post(
                "/api/identity/link",
                dict(
                    self.creds,
                    kind="oidc",
                    issuer=issuer,
                    scope="openid email",
                    client="ba",
                    label="Test",
                    secret="ABCD",
                ),
            )
        self.assertEqual(code, 200, req)
        args = parse_qs(urlsplit(req["url"]).query)
        self.assertEqual(args["code_challenge_method"], ["S256"])
        callback = dict(state=args["state"][0], proof=req["proof"], code="one")
        self.assertEqual(post("/api/identity/finish", dict(callback, proof="wrong"))[0], 403)
        with (
            patch("identity25.remote", side_effect=[dict(id_token="test"), {}]),
            patch("identity25.verify", return_value="acct"),
        ):
            self.assertEqual(post("/api/identity/finish", callback)[0], 200)
        self.assertEqual(post("/api/identity/finish", callback)[0], 403)
        self.assertNotIn("ABCD", str(post("/api/account", dict(action="state"))))
        with patch(
            "identity25.remote", side_effect=[dict(id=11, code="pin"), dict(authToken="yes"), dict(id=123)]
        ):
            code, req = post("/api/identity/link", dict(self.creds, kind="plex"))
            self.assertEqual(code, 200, req)
            cb = parse_qs(urlsplit(req["url"]).fragment[1:])["forwardUrl"][0]
            key = parse_qs(urlsplit(cb).query)["state"][0]
            self.assertEqual(post("/api/identity/finish", dict(state=key, proof=req["proof"]))[0], 200)
        self.assertEqual(
            post("/api/account", dict(self.creds, action="identity25", only=True, confirm=True, minutes=60))[
                0
            ],
            200,
        )
        options = json.loads(self.request("GET", "/api/session")[1])
        self.assertEqual(options["providers"], {"oidc": "Test"})
        self.assertEqual(post("/api/login", self.creds)[0], 403)
        with patch("identity25.remote", return_value=doc):
            _, req = post("/api/identity/start", dict(kind="oidc"))
            key = parse_qs(urlsplit(req["url"]).query)["state"][0]
            with patch("identity25.identity", return_value="wrong"):
                self.assertEqual(post("/api/identity/finish", dict(state=key, proof=req["proof"]))[0], 403)

    @unittest.skipUnless(os.getenv("BA_TEST_ARR"), "node+jose")
    def test_signed_oidc(self):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding, rsa

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        b64 = identity25.b64
        keys = {
            "keys": [
                dict(
                    kty="RSA",
                    kid="a",
                    e="AQAB",
                    n=b64(key.public_key().public_numbers().n.to_bytes(256, "big")),
                )
            ]
        }

        def encode(data):
            return b64(json.dumps(data).encode())

        message = (
            encode(dict(alg="RS256", kid="a"))
            + "."
            + encode(
                dict(
                    iss="test",
                    aud="ba",
                    nonce="n",
                    sub="account",
                    iat=int(time.time()),
                    exp=int(time.time()) + 600,
                )
            )
        )
        token = message + "." + b64(key.sign(message.encode(), padding.PKCS1v15(), hashes.SHA256()))
        verify = lambda n: identity25.verify(token, keys, "ba", "test", n, os.getenv("BA_TEST_ARR"))
        self.assertEqual(verify("n"), "account")
        import subprocess

        with self.assertRaises(subprocess.CalledProcessError):
            verify("bad")

    def test_reports(self):
        with patch.dict(os.environ, BASE_PATH="/ba"):
            self.assertEqual(self.request("GET", "/ba/health")[0], 200)
            self.assertEqual(self.request("GET", "/ba/health/detailed")[0], 401)
        self.assertEqual(self.request("GET", "/api/v1/system/health")[0], 503)
        self.assertEqual(self.request("POST", "/api/backup", dict(action="run", kind="database"))[0], 403)
        self.assertEqual(
            self.request("POST", "/api/backup", dict(self.creds, action="run", kind="database"))[0], 200
        )

    def test_import_events(self):
        import music22

        web = self.server
        with music22.database(runtime22.context(web.operations)) as db:
            db.save({"id": "secret-job"}, "held", "secret-reason")
        with patch("activity25.CYCLES", 1):
            route = "/api/activity25/events"
            code, body, headers = self.request("GET", route)
            self.assertEqual(code, 200)
            self.assertIn(("content-type", "text/event-stream"), headers)
            self.assertNotIn(b"secret", body)
            self.assertIn(b'"imports"', body)
            last = body.split(b"id: ")[1].splitlines()[0].decode()
            self.assertNotIn(b'"imports"', self.request("GET", route, extra=[("Last-Event-ID", last)])[1])
            self.assertEqual(self.request("GET", route, extra=[("Origin", "https://invalid.local")])[0], 403)
            self.jar.clear()
            self.assertEqual(self.request("GET", route)[0], 401)

    def test_backup_retention_wal_and_stale(self):
        ops = self.server.operations
        with patch.dict(os.environ, BA_HEADLESS="1"):
            self.assertNotIn("web", runtime22.commands())
        ops.put("schedule", {"test": "hidden-value"})
        cfg = {"database": 24, "settings": 6, "retain": 1, "action": "save"}
        self.assertTrue(backup25.handle(ops, cfg)["stale"]["settings"])
        backup25.tick(ops)
        state = backup25.status(ops)
        self.assertFalse(any(state["stale"].values()))
        file = state["files"]["settings"][0]["name"]
        self.assertNotIn(b"hidden-value", (backup25.directory(ops) / file).read_bytes())
        ops.put("schedule", {"test": "other"})
        preview = backup25.simulate(ops, file)
        self.assertIn(dict(name="system/schedule", state="geändert"), preview["diff"])
        self.assertNotIn("hidden-value", str(preview))
        with self.assertRaises(ValueError):
            backup25.simulate(ops, "../" + file)
        with patch("backup25.database", side_effect=OSError):
            with self.assertRaises(OSError):
                backup25.run(ops, "database")
        self.assertEqual(backup25.status(ops)["files"], state["files"])
        backup25.run(ops, "settings")
        self.assertFalse((backup25.directory(ops) / file).exists())


class Models(unittest.TestCase):
    setUp = test_ai22.Policy.setUp
    profile = test_ai22.Policy.profile
    task = test_ai22.Policy.task
    call = test_ai22.Policy.call

    def test_inheritance(self):
        a, b = self.profile("a"), self.profile("b", True, keep_alive_minutes=0)
        self.task(a)
        self.task(b, "music.match.radarr")
        with ai22.database(self.ctx) as con:
            self.assertEqual(ai22.scoped_task(con, "music.match", "lidarr"), "music.match")
            self.assertEqual(ai22.scoped_task(con, "music.match", "Radarr"), "music.match.radarr")
        self.assertEqual(ai22_providers.keep_alive(self.call()["profiles"][b["profile"]]), 0)
        self.assertEqual(ai22_providers.keep_alive({"keep_alive_minutes": 12}), "12m")
