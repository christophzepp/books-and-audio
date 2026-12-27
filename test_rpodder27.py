import base64
import hashlib
import io
import json
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import requests

from rpodder27 import RPodderClient, RPodderError


FEED = "https://publisher.test/feed?key=private-value"
EPISODE = "https://publisher.test/media?id=432&key=private-value"
PLAY = dict(podcast=FEED, episode=EPISODE, action="play", timestamp="2025-01-01T00:00:00",
            position=84, total=100, device="private-value")
SEND = dict(PLAY, timestamp=1_800_000_010, device="books-audio")


class RPodderTests(unittest.TestCase):
    def setUp(self):
        self.client = RPodderClient("http://rpodder:3005/", "tést@a", "sëcret:1")
        self.addCleanup(self.client.close)
        self.requests = []
        self.batch = dict(timestamp=1_800_000_000, actions=[])
        self.posts = []
        self.receipt = None
        self.apply = True
        self.replies = {
            "/health": {"status": "ok", "other": "private-value"},
            "/api/2/me": dict(username="Tést@a", is_active=True, email="private-value"),
            "/api/2/devices/t%C3%A9st%40a.json": [{"id": "private-value"}],
            "/subscriptions/t%C3%A9st%40a.json": [FEED, FEED],
            "/api/2/episodes/t%C3%A9st%40a.json": self.batch,
        }
        # Exercise real requests preparation, authorization and streaming,
        # with just the adapter replaced. No sockets or real media needed.
        p = patch.object(requests.adapters.HTTPAdapter, "send", self.reply)
        p.start()
        self.addCleanup(p.stop)

    def reply(self, request, **kwargs):
        self.assertTrue(kwargs["stream"] and kwargs["verify"])
        self.assertFalse(kwargs["proxies"])
        self.assertNotIn("Cookie", request.headers)
        self.requests.append(request)
        url = urlsplit(request.url)
        self.assertEqual(url.netloc, "rpodder:3005")
        item = self.replies[url.path]
        if request.method == "POST":
            self.assertEqual(url.path, "/api/2/episodes/t%C3%A9st%40a.json")
            self.assertFalse(url.query)
            self.assertIn("Authorization", request.headers)
            body = json.loads(request.body)
            self.assertEqual(set(body), {"actions"})
            row, = body["actions"]
            self.posts.append(row)
            if self.apply:
                self.batch["actions"].append(row)
            item = self.receipt or dict(timestamp=1_800_000_010, update_urls=[])
        else:
            self.assertEqual(request.method, "GET")
        if isinstance(item, Exception):
            raise item
        response = requests.Response()
        response.request = request
        response.url = request.url
        response.status_code = 200
        if isinstance(item, int):
            response.status_code = item
            response.headers["Location"] = "https://wrong.test/private-value"
            item = b"private-value"
        response.raw = io.BytesIO(item if isinstance(item, bytes) else json.dumps(item).encode())
        return response

    def test_public_health_without_credentials_or_cookies(self):
        with RPodderClient("http://rpodder:3005") as client:
            self.assertEqual(client.health(), {"status": "ok"})
            with self.assertRaises(RPodderError):
                client.poll()
        self.client._session.cookies.set("sessionid", "private-value")
        self.assertEqual(self.client.health(), {"status": "ok"})
        self.assertEqual(len(self.requests), 2)
        for request in self.requests:
            self.assertNotIn("Authorization", request.headers)
        self.replies["/health"] = {"status": "failed"}
        with self.assertRaises(RPodderError):
            self.client.health()

    def test_identity_basic_utf8_and_future_cursor_without_history(self):
        self.assertEqual(self.client.probe(), dict(devices=1, subscriptions=1, timestamp=1_800_000_000))
        self.assertEqual([urlsplit(r.url).path for r in self.requests], list(self.replies)[1:])
        for request in self.requests:
            self.assertEqual(base64.b64decode(request.headers["Authorization"].split()[1]),
                             "tést@a:sëcret:1".encode())
        self.assertEqual(parse_qs(urlsplit(self.requests[-1].url).query),
                         {"since": ["253402300799"], "aggregated": ["false"]})
        report = self.client.poll()
        self.assertTrue(report["initial"])
        self.assertFalse(report["actions"])
        self.assertEqual(report["feeds"], [hashlib.sha256(FEED.encode()).hexdigest()])
        self.assertNotIn("private-value", json.dumps(report))
        self.client.close()
        with self.assertRaises(RPodderError):
            self.client.probe()

    def test_cursor_tracks_receipt_even_for_late_offline_actions(self):
        self.batch["actions"] = [PLAY, PLAY, dict(PLAY, position=91), dict(PLAY, action="new",
                                    position=None, total=None, timestamp=1_737_000_000)]
        report = self.client.poll(1_799_999_950)
        self.assertEqual(parse_qs(urlsplit(self.requests[-1].url).query)["since"], ["1799999950"])
        self.assertFalse(report["initial"])
        self.assertEqual(report["timestamp"], 1_800_000_000)
        self.assertEqual(len(report["actions"]), 3)
        self.assertEqual(report["actions"][0],
                         dict(feed=report["feeds"][0], episode=hashlib.sha256(EPISODE.encode()).hexdigest(),
                              action="play", timestamp=1_735_689_600, position=84, total=100, own=False))
        self.assertEqual(report["actions"][1]["position"], 91)
        self.assertIsNone(report["actions"][2]["position"])
        self.assertNotIn("private-value", json.dumps(report))

    def test_exact_latest_play_or_new_not_downloads_or_other_feeds(self):
        self.batch["actions"] = [
            dict(PLAY, action="download", timestamp=1_800_000_006),
            dict(PLAY, episode=EPISODE + "&extra=1"),
            dict(PLAY, podcast=FEED + "&extra=1"),
        ]
        self.assertIsNone(self.client.current(FEED, EPISODE))
        self.assertEqual(parse_qs(urlsplit(self.requests[-1].url).query),
                         {"since": ["0"], "podcast": [FEED], "aggregated": ["false"]})
        self.batch["actions"].extend([PLAY, PLAY])
        self.assertEqual(self.client.current(FEED, EPISODE)["position"], 84)
        self.batch["actions"].append(dict(PLAY, position=11))
        with self.assertRaises(RPodderError):
            self.client.current(FEED, EPISODE)
        self.batch["actions"].append(dict(PLAY, action="new", timestamp=1_800_000_004))
        self.assertEqual(self.client.current(FEED, EPISODE)["action"], "new")
        self.assertFalse(self.posts)

    def test_one_verified_play_or_new_with_echo_and_readback_recovery(self):
        receipt = self.client.write(SEND, expected=None)
        self.assertEqual(self.posts, [SEND])
        self.assertTrue(receipt["own"])
        self.assertEqual(receipt["position"], 84)
        self.assertNotIn("private-value", json.dumps(receipt))
        self.assertEqual(self.client.poll(1_799_999_950)["actions"], [receipt])
        self.assertEqual(self.client.write(SEND, expected=None), receipt)
        self.assertEqual(len(self.posts), 1)
        reset = dict(SEND, action="new", timestamp=1_800_000_011)
        result = self.client.write(reset, expected=receipt)
        self.assertEqual(self.posts[1], {k: v for k, v in reset.items() if k not in ("position", "total")})
        self.assertTrue(result["own"])
        self.assertIsNone(result["position"])
        self.assertIsNone(result["total"])
        self.assertEqual(result["action"], "new")

    def test_uncertain_upload_fails_closed_without_retries(self):
        self.apply = False
        for invalid in (None, dict(timestamp=1_800_000_010, update_urls=[["a", "b"]]),
                        dict(timestamp=False, update_urls=[]), 307, requests.Timeout("private-value")):
            self.receipt = invalid
            self.posts.clear()
            with self.assertRaisesRegex(RPodderError, "ungeklärt") as err:
                self.client.write(SEND)
            self.assertNotIn("private-value", str(err.exception))
            self.assertEqual(self.posts, [SEND])
        self.apply = True
        with self.assertRaises(RPodderError):
            self.client.write(SEND)
        self.assertEqual(len(self.posts), 2)
        self.assertTrue(self.client.write(SEND)["own"])
        self.assertEqual(len(self.posts), 2)

    def test_no_upload_when_stale_unauthorized_or_out_of_scope(self):
        self.batch["actions"] = [PLAY]
        for action in (dict(SEND, action="delete"), dict(SEND, device="other"),
                       dict(SEND, action="download"), dict(SEND, total=0), dict(SEND, position=True),
                       dict(SEND, position=101), dict(SEND, timestamp=0),
                       dict(SEND, timestamp=1_735_689_600), dict(SEND, extra=True),
                       dict(SEND, episode="https://publisher.test/media/"), dict(SEND, podcast=FEED + "2")):
            with self.assertRaises(RPodderError):
                self.client.write(action)
        with self.assertRaises(RPodderError):
            self.client.write(SEND, expected=None)
        previous = self.client.current(FEED, EPISODE)
        self.batch["actions"] = [dict(PLAY, timestamp=1_799_999_980)]
        with self.assertRaises(RPodderError):
            self.client.write(SEND, expected=previous)
        with patch.dict(self.replies, {"/api/2/me": dict(username="wrong", is_active=True)}):
            with self.assertRaises(RPodderError):
                self.client.write(SEND)
        self.assertFalse(self.posts)

    def test_first_poll_refuses_unexpected_history_or_rewound_cursor(self):
        self.batch["actions"] = [PLAY]
        with self.assertRaises(RPodderError):
            self.client.poll()
        with self.assertRaises(RPodderError):
            self.client.poll(self.batch["timestamp"] + 1)
        before = len(self.requests)
        for value in (True, 0, -1, "123", 253_402_300_799):
            with self.assertRaises(RPodderError):
                self.client.poll(value)
        self.assertEqual(len(self.requests), before)

    def test_reject_ambiguous_or_incomplete_inventory(self):
        for path, invalid in (
            ("/api/2/me", dict(username="wrong", is_active=True)),
            ("/api/2/me", dict(username="tést@a", is_active=False)),
            ("/api/2/devices/t%C3%A9st%40a.json", [{"id": "same"}, {"id": "same"}]),
            ("/subscriptions/t%C3%A9st%40a.json", ["not a url"]),
        ):
            with patch.dict(self.replies, {path: invalid}):
                with self.assertRaises(RPodderError):
                    self.client.poll(1_799_999_950)
        for bad in (dict(position=False), dict(action="other"), dict(episode=""),
                    dict(timestamp="yesterday"), dict(total=-10), dict(podcast=None)):
            self.batch["actions"] = [PLAY, PLAY | bad]
            with self.assertRaises(RPodderError):
                self.client.poll(1_799_999_950)

    def test_limits_and_redacted_failures(self):
        for reply in (401, 403, 302, 500, b"private-value", requests.Timeout("private-value"),
                      b'{"username":"private-value","username":"t\\u00e9st@a","is_active":true}'):
            self.requests.clear()
            with patch.dict(self.replies, {"/api/2/me": reply}):
                with self.assertRaises(RPodderError) as error:
                    self.client.poll()
                self.assertNotIn("private-value", str(error.exception))
                self.assertEqual(len(self.requests), 1)
        with patch.object(self.client, "MAX_ROWS", 1), self.assertRaises(RPodderError):
            self.client.poll()
        with patch.object(self.client, "MAX_BODY", 3), self.assertRaises(RPodderError):
            self.client.probe()

    def test_unsafe_server_addresses_and_credentials(self):
        for origin in ("http://example.com", "https://x:0", "https://x/path", "http://169.254.169.254",
                       "https://private-value@x", "https://x?private-value", "ftp://x", "https://x#x"):
            with self.assertRaises(RPodderError):
                RPodderClient(origin)
        for user, password in (("x", ""), ("", "x"), ("../me", "x"), ("a:b", "x"), ("x", "a\nb")):
            with self.assertRaises(RPodderError):
                RPodderClient("https://x", user, password)


if __name__ == "__main__":
    unittest.main()
