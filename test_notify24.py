"""Channel integration with mocked transports only."""

import json
import os
import unittest
from unittest.mock import patch

import maintenance22
import notify24
import reports22
import test_operations22 as fixture

HOSTS = "ntfy.sh,discord.com,n.local,n2.local,api.telegram.org,api.pushover.net,notifiarr.com"
IMAGE = "https://example.org/i.png"


@patch.dict(os.environ, {"BA22_NOTIFY_HOSTS": HOSTS})
class Channels(unittest.TestCase):
    clock = fixture.Cases.clock
    host = fixture.Cases.host
    setUp = fixture.Cases.setUp

    def channel(self, k, url="", **options):
        return reports22.configure(
            {"channels": [dict(id="orders", kind=k, endpoint=url, options=options)]}, {"channels": []}
        )["channels"][0]

    def packet(self, *a, **kw):
        cfg = self.channel(*a, **kw)
        return next(notify24.http_requests(cfg, "Hallo"))

    def test_allowed_endpoints_rechecked_and_disabled(self):
        channel = self.channel("ntfy", "https://ntfy.sh/topic")
        with patch("notify24.requests.Session") as factory:
            session = factory.return_value.__enter__.return_value
            session.request.return_value.__enter__.return_value.status_code = 201
            self.assertTrue(notify24.send(channel, "text"))
            self.assertFalse(session.trust_env)
            self.assertFalse(session.request.call_args.kwargs["allow_redirects"])
            self.assertFalse(notify24.send(dict(channel, enabled=False), "text"))
            with patch.dict(os.environ, BA22_NOTIFY_HOSTS="other"), self.assertRaises(ValueError):
                notify24.send(channel, "text")
            self.assertEqual(session.request.call_count, 1)
        for url in [
            "https://other.invalid",
            "https://u:pw@n.local",
            "https://n.local#a",
            "http://ntfy.sh/topic",
        ]:
            with self.assertRaises(ValueError):
                self.channel("ntfy", url)

    def test_old_channel_migration_and_no_leaks(self):
        previous = dict(
            channels=[
                dict(
                    id="orders",
                    kind="ntfy",
                    endpoint="https://ntfy.sh/privateTopic",
                    secret="SENSITIVE",
                    levels=["critical"],
                )
            ]
        )
        ch = notify24.public(previous["channels"][0])
        self.assertNotIn("privateTopic", str(ch))
        self.assertNotIn("SENSITIVE", str(ch))
        migrated = reports22.configure(dict(channels=[ch]), previous)["channels"][0]
        self.assertEqual(migrated["options"]["token"], "SENSITIVE")
        self.assertEqual(migrated["levels"], ["critical"])
        with self.assertRaises(ValueError):
            reports22.configure(dict(channels=[dict(ch, endpoint="https://n.local/new")]), previous)

    def test_store_encrypted_secret_filtered_and_confirmed_send_only(self):
        def dispatch(action, **p):
            return maintenance22.handle(action, p, self.ctx)

        view = dispatch("status")
        channel = dict(
            id="notify",
            kind="gotify",
            endpoint="https://n.local",
            enabled=True,
            options=dict(token="PRIVATE-CREDENTIAL", priority=3),
        )
        dispatch("reports", settings=dict(channels=[channel]), revision=view["revision"])
        view = dispatch("status")
        self.assertNotIn("PRIVATE-CREDENTIAL", str(view))
        self.assertNotIn("https://n.local", str(view))
        self.assertNotIn(b"PRIVATE-CREDENTIAL", self.ops.db.read_bytes())
        self.assertEqual(len(view["config"]["reports"]["schema"]), 9)
        with patch("reports22.send", return_value=True) as send:
            with self.assertRaises(ValueError):
                dispatch("reports.test", id="notify", revision=view["revision"])
            dispatch("reports.test", id="notify", revision=view["revision"], confirm=True)
            self.assertEqual(send.call_count, 1)
            send.side_effect = RuntimeError("PRIVATE-CREDENTIAL")
            with self.assertRaisesRegex(ValueError, "nicht bestätigt") as error:
                dispatch("reports.test", id="notify", revision=view["revision"], confirm=True)
            self.assertNotIn("PRIVATE-CREDENTIAL", str(error.exception))
        previous = view["config"]["reports"]["channels"][0]
        dispatch(
            "reports", settings=dict(channels=[dict(previous, enabled=False)]), revision=view["revision"]
        )
        cfg = self.ops.get("schedule")
        self.assertEqual(cfg["reports"]["channels"][0]["options"]["token"], "PRIVATE-CREDENTIAL")
        self.ops.notify("event", "Fehler", "critical")
        reports22.deliver(self.ctx, cfg, self.now, lambda *a: self.fail("Unerwarteter Versand"))

    def test_apprise_modes_discord_and_gotify(self):
        _, url, req = self.packet("apprise", "https://n.local/hook", mode="key", key="test", tags="music")
        self.assertEqual(url, "https://n.local/hook/notify/test")
        self.assertEqual(req["json"]["tag"], "music")
        _, url, req = self.packet("apprise", "https://n.local", mode="urls", urls="discord://a/b,ntfy://c")
        self.assertTrue(url.endswith("/notify/"))
        self.assertEqual(req["json"]["urls"], "discord://a/b,ntfy://c")
        with self.assertRaises(ValueError):
            self.channel("apprise", "http://n.local", mode="urls", urls="discord://a/b")
        _, _, req = self.packet(
            "discord", "https://discord.com/api/webhooks/abc/x", username="Nacht", avatar=IMAGE, image=IMAGE
        )
        self.assertEqual(req["json"]["username"], "Nacht")
        self.assertEqual(req["json"]["avatar_url"], IMAGE)
        self.assertEqual(req["json"]["allowed_mentions"]["parse"], [])
        self.assertEqual(req["json"]["embeds"][0]["image"]["url"], IMAGE)
        _, url, req = self.packet("gotify", "https://n.local", token="TOKEN", priority=7, image=IMAGE)
        self.assertEqual(url, "https://n.local/message")
        self.assertEqual(req["headers"]["X-Gotify-Key"], "TOKEN")
        self.assertEqual(req["json"]["priority"], 7)

    def test_email_both_tls_modes_and_no_plain_login(self):
        base = dict(sender="a@b.de", to="x@y.de,z@y.de", username="tester", password="pw")
        for mode, constructor, port in [("starttls", "SMTP", 587), ("ssl", "SMTP_SSL", 465)]:
            channel = self.channel("email", "n.local", tls=mode, port=port, **base)
            with patch("notify24.smtplib." + constructor) as mail:
                server = mail.return_value.__enter__.return_value
                server.send_message.return_value = {}
                self.assertTrue(notify24.send(channel, "Grüße"))
                self.assertEqual(server.starttls.called, mode == "starttls")
                server.login.assert_called_once_with("tester", "pw")
                self.assertEqual(server.send_message.call_args.kwargs["to_addrs"], ["x@y.de", "z@y.de"])
                self.assertEqual(mail.call_args.args, ("n.local", port))
        for values in [dict(tls="none"), dict(port=65536), dict(sender="a@b.de\nBcc: other@x.de")]:
            with self.assertRaises(ValueError):
                self.channel("email", "n.local", **(base | values))

    def test_ntfy_multitopic_token_basic_and_no_auth(self):
        channel = self.channel(
            "ntfy",
            "https://n.local",
            auth="basic",
            username="u",
            password="p",
            topics="books,music,music",
            tags="warning,media",
            priority=5,
        )
        packets = list(notify24.http_requests(channel, "Hallo"))
        self.assertEqual([x[2]["json"]["topic"] for x in packets], ["books", "music"])
        self.assertEqual(packets[0][2]["auth"], ("u", "p"))
        self.assertEqual(packets[0][2]["json"]["tags"], ["warning", "media"])
        self.assertEqual(packets[0][2]["json"]["priority"], 5)
        self.assertEqual(
            self.packet("ntfy", "https://n.local/t", auth="token", token="x")[2]["headers"][
                "Authorization"
            ],
            "Bearer x",
        )
        self.assertNotIn("Authorization", self.packet("ntfy", "https://n.local/t")[2]["headers"])

    def test_notifiarr_telegram_pushover(self):
        _, url, req = self.packet("notifiarr", token="XYZ", channel="345")
        self.assertTrue(url.endswith("/passthrough/XYZ"))
        self.assertEqual(req["json"]["discord"]["ids"]["channel"], "345")
        _, url, req = self.packet(
            "telegram", token="12:ab", chat="-123", topic="1", silent=True, image=IMAGE
        )
        self.assertTrue(url.endswith("/bot12:ab/sendPhoto"))
        self.assertEqual(req["json"]["photo"], IMAGE)
        self.assertTrue(req["json"]["disable_notification"])
        self.assertEqual(req["json"]["message_thread_id"], 1)
        _, url, req = self.packet(
            "pushover",
            token="X",
            user="Y",
            devices="phone",
            priority=2,
            retry=45,
            expire=90,
            sound="bike",
            tags="music",
        )
        self.assertEqual(
            req["data"],
            dict(
                token="X",
                user="Y",
                device="phone",
                priority=2,
                retry=45,
                expire=90,
                sound="bike",
                tags="music",
                title="Books & Audio",
                message="Hallo",
            ),
        )

    def test_webhook_shape_is_data_and_forbidden_headers(self):
        channel = self.channel(
            "webhook",
            "https://n.local/h",
            method="PUT",
            headers='{"X-Private":"secret"}',
            template='{"text":"{title} · {message}","flags":[1]}',
        )
        method, url, kw = next(notify24.http_requests(channel, 'Hallo","flag":true'))
        self.assertEqual(method, "PUT")
        self.assertEqual(kw["headers"]["X-Private"], "secret")
        self.assertEqual(kw["json"], dict(text='Books & Audio · Hallo","flag":true', flags=[1]))
        for headers in [{"Host": "other"}, {"Transfer-Encoding": "x"}, {"X-Key": "secret\nfoo"}]:
            with self.assertRaises(ValueError):
                self.channel("webhook", "https://n.local/h", headers=json.dumps(headers))
