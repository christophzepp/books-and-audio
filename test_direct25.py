"""Integration with the existing manual copy proof and the notification webhooks."""

import time
import unittest
from unittest.mock import patch

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import admin_web as web
import direct25
import discovery23_manual as manual
import discovery24_queue as queue
import music22
import music_care as care
import notify24
import reports22
import test_admin_web as fixtures
import test_discovery23_manual as media
from operations22 import Operations


class DirectImport(unittest.TestCase):
    request = fixtures.WebTests.request
    bootstrap = fixtures.WebTests.bootstrap
    tearDown = fixtures.WebTests.tearDown
    auth_media = media.ImportTests.auth
    read = media.ImportTests.read
    call = media.ImportTests.call
    allow = media.ImportTests.allow

    def setUp(self):
        env = patch.dict("os.environ", {"ADMIN_COOKIE_SECURE": "1"})
        env.start()
        self.addCleanup(env.stop)
        media.ImportTests.setUp(self)
        fixtures.WebTests.setUp(self)
        self.bootstrap()
        self.root = "/library"
        self.jar = {}
        self.server.cookie_secure = True
        self.ops = self.server.operations = Operations(
            self.ctx["root"], Fernet.generate_key()
        )
        self.ctx["ops"] = self.ops
        self.scope = care.profile_scopes(self.ctx)[self.service]
        self.allow()
        self.secret = Ed25519PrivateKey.generate()
        self.webhook = "12345678901234567"
        self.cfg = dict(
            action_base="https://127.0.0.1:8790",
            action_channels=["ntfy", "discord"],
            direct_channels=["ntfy", "discord"],
            direct_consent=True,
            discord_public=self.secret.public_key().public_bytes_raw().hex(),
            discord_app="12345678901234560",
            discord_channel="12345678901234561",
            discord_user="12345678901234562",
            channels=[
                dict(
                    id="ntfy",
                    kind="ntfy",
                    endpoint="https://ntfy.sh/topic",
                    options=dict(auth="token", token="private"),
                ),
                dict(
                    id="discord",
                    kind="discord",
                    endpoint=f"https://discord.com/api/webhooks/{self.webhook}/secret",
                ),
            ],
        )
        self.save()

    def auth(self):
        self.auth_media()

    def save(self):
        self.reports = reports22.configure(self.cfg, {"channels": []})
        self.ops.put("schedule", dict(reports=self.reports))

    def observe(self):
        item = dict(
            title=self.row["title"],
            candidate="Requested film",
            entry=manual.ref(self.service, self.row, self.scope),
            cause="pending",
            score=1,
        )
        with (
            music22.database(self.ctx) as db,
            patch("notify24.send", return_value=True) as mock,
        ):
            db.put("manualPreview23", {"key": "gui"})
            queue.observe(
                db,
                self.ctx,
                self.service,
                self.scope,
                {"records": [self.row]},
                [(self.row, item)],
            )
            self.assertEqual(db.get("manualPreview23"), {"key": "gui"})
        self.assertEqual(mock.call_count, 2)
        self.nt, self.dc = mock.call_args_list
        self.tokens = self.nt.kwargs["direct"]["tokens"]
        self.buttons = self.dc.kwargs["direct"]["tokens"]
        self.writer.assert_not_called()

    def submit(self, name="accept", secret=None, **kw):
        return self.request(
            "POST",
            direct25.ROUTE + "ntfy",
            origin=False,
            csrf=False,
            extra=[("X-BA-Decision", secret or self.tokens[name])],
            **kw,
        )[0]

    def process(self):
        job, action, payload = self.ops.claim("music22")
        self.assertEqual(action, "notification25.direct")
        return music22.handle(action, payload, dict(self.ctx, job_id=job))

    def discord(self, obj, age=0, invalid=False):
        stamp = str(int(time.time()) - age)
        raw = web.json_bytes(obj)
        signature = self.secret.sign(stamp.encode() + raw).hex()
        return self.request(
            "POST",
            direct25.ROUTE + "discord",
            origin=False,
            csrf=False,
            raw=raw + (b" " if invalid else b""),
            extra=[
                ("X-Signature-Ed25519", signature),
                ("X-Signature-Timestamp", stamp),
            ],
        )

    def test_submit_with_current_verified_preview_only(self):
        self.observe()
        self.assertEqual(self.submit(), 202)
        self.assertEqual(self.submit(), 409)
        self.assertEqual(self.submit("reject"), 409)
        self.process()
        self.writer.assert_called_once()
        data = self.writer.call_args.kwargs["data"]
        self.assertEqual(data["importMode"], "copy")
        self.assertFalse(data["replaceExistingFiles"])
        with music22.database(self.ctx) as db:
            self.assertEqual(db.get("manualPreview23"), {"key": "gui"})

    def test_strict_scope(self):
        self.observe()
        self.assertEqual(self.request("GET", direct25.ROUTE + "ntfy")[0], 405)
        self.assertEqual(self.submit(secret=self.buttons["accept"]), 401)
        self.assertEqual(self.submit(secret="abc"), 401)
        self.server.cookie_secure = False
        self.assertEqual(self.submit(), 403)
        self.server.cookie_secure = True
        self.save()
        self.assertEqual(self.submit(), 401)
        self.assertIsNone(self.ops.claim("music22"))

    def test_disabled_by_default(self):
        self.cfg.pop("direct_consent")
        with self.assertRaises(ValueError):
            self.save()
        self.cfg["direct_consent"] = True
        self.cfg["channels"][0]["options"]["auth"] = "none"
        with self.assertRaises(ValueError):
            self.save()
        del self.cfg["direct_channels"]
        self.save()
        self.assertNotIn("direct_channels", self.reports)

    def test_ntfy_and_discord_wire_format(self):
        self.observe()
        for call in (self.nt, self.dc):
            ch, body, links = call.args
            method, url, kw = next(
                notify24.http_requests(ch, body, links, **call.kwargs)
            )
            self.assertNotIn("/downloads", body)
            self.assertNotIn(self.tokens["accept"], url)
            if ch["kind"] == "ntfy":
                self.assertIn(
                    "X-BA-Decision=" + self.tokens["accept"], kw["headers"]["Actions"]
                )
                ch["options"]["topics"] = "one"
                actions = next(notify24.http_requests(ch, body, links, **call.kwargs))[
                    2
                ]["json"]["actions"]
                self.assertEqual(
                    [x["action"] for x in actions], ["http", "http", "view"]
                )
                self.assertEqual(
                    actions[1]["headers"]["X-BA-Decision"], self.tokens["reject"]
                )
            else:
                self.assertIn("with_components=true", url)
                self.assertEqual(
                    kw["json"]["components"][0]["components"][0]["custom_id"],
                    self.buttons["accept"],
                )

    def test_discord_requires_correct_signature_user_channel_and_webhook(self):
        self.observe()
        self.assertEqual(self.discord({"type": 1})[0:2], (200, b'{"type":1}'))
        obj = dict(
            type=3,
            application_id=self.cfg["discord_app"],
            channel_id=self.cfg["discord_channel"],
            member=dict(user=dict(id=self.cfg["discord_user"])),
            message=dict(webhook_id=self.webhook),
            data=dict(component_type=2, custom_id=self.buttons["reject"]),
        )
        for wrong in [
            dict(obj, member={}),
            dict(obj, channel_id="bad"),
            dict(obj, message=dict(webhook_id="wrong")),
        ]:
            self.assertEqual(self.discord(wrong)[0], 401)
        self.assertEqual(self.discord(obj, age=370)[0], 401)
        self.assertEqual(self.discord(obj, invalid=True)[0], 401)
        self.assertIsNone(self.ops.claim("music22"))
        self.assertEqual(self.discord(obj)[0], 200)
        self.assertEqual(self.process()["outcome"], "Abgelehnt")
        self.writer.assert_not_called()

    def test_proof_recomputed(self):
        self.observe()
        self.assertEqual(self.submit(), 202)
        self.files[0]["size"] += 1
        with self.assertRaises(ValueError):
            self.process()
        self.writer.assert_not_called()

    def test_expired_after_queue(self):
        self.observe()
        self.assertEqual(self.submit(), 202)
        self.ops.clock = lambda: time.time() + 301
        with self.assertRaises(ValueError):
            self.process()
        self.writer.assert_not_called()

    def test_window_denies_preview_and_import(self):
        self.ctx["media_allowed"] = lambda: False
        self.observe()
        self.assertEqual(set(self.tokens), {"reject"})
        self.assertEqual(self.submit("reject"), 202)
        self.assertEqual(self.process()["outcome"], "Abgelehnt")
        self.writer.assert_not_called()
