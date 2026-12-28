"""ntfy receipts with real requests.Response objects and no network access."""

import json
import os
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import requests
from cryptography.fernet import Fernet

import maintenance22
import ntfy35 as n
from operations22 import Operations


def response(data, status=200):
    result = requests.Response()
    result.status_code = status
    result._content = data if isinstance(data, bytes) else (json.dumps(data) + "\n").encode()
    result._content_consumed = True
    return result


class Receipts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.now = 1800000000
        self.ops = Operations(tmp.name, Fernet.generate_key(), clock=lambda: self.now)
        self.enterContext(patch.dict(os.environ, BA22_NOTIFY_HOSTS="notify.test"))
        self.enterContext(patch.object(n.time, "time", side_effect=lambda: self.now))
        self.sleep = self.enterContext(patch.object(n.time, "sleep"))
        self.original_request = requests.Session.request
        self.http = self.enterContext(patch("requests.Session.request", side_effect=self.reply))
        self.cfg = n.defaults()
        self.cfg.update(mode="live", url="https://notify.test", auth="token", token="secretPRIVATE")
        self.cat = n.categories(self.cfg)["server-health"]
        self.post, self.cache = {}, {}

    def action(self, name, **args):
        payload = dict(confirm=True, revision=n.load(self.ops)[1]) | args
        return n.handle(name, payload, dict(ops=self.ops))

    def reply(self, method, url, **kw):
        if method == "POST":
            self.event = dict(kw["json"], event="message", time=self.now, id="j0oRcLu9U" + str(self.http.call_count),
                              sender="192.0.2.1", extra="secretPRIVATE")
            return response({**self.event, **self.post})
        if isinstance(self.cache, Exception):
            raise self.cache
        if isinstance(self.cache, requests.Response):
            return self.cache
        return response({**self.event, **self.cache})

    def enqueue(self):
        self.action("save", config=self.cfg)
        with self.ops.transaction() as con:
            rt = n.runtime(self.ops, con)
            event = dict(id="E1", message="Privater Text", title="Prüfung", kind="problem", priority=4)
            n._record(rt, self.cfg, self.cfg["watches"][0], [event], self.now, False)
            self.delivery_id = rt["queue"][0]["id"]
            self.ops.put(n.RUNTIME, rt, con)

    def test_normal_receipt_survives_queue_completion_without_raw_data(self):
        self.enqueue()
        n._deliver(self.ops, self.now)
        n._deliver(self.ops, self.now + 600)
        out = self.action("state")
        self.http.assert_called_once()
        self.assertFalse(out["queue"])
        entry = out["history"][0]
        self.assertEqual(("sent", "books", self.delivery_id),
                         (entry["state"], entry["watch"], entry["delivery_id"]))
        self.assertEqual(entry["receipt"], dict(id="j0oRcLu9U1", topic="server-health",
                                                time=self.now, cache="unchecked"))
        for secret in ("secretPRIVATE", "Privater Text", "192.0.2.1"):
            self.assertNotIn(secret, json.dumps(out))
            self.assertNotIn(secret, json.dumps(n.runtime(self.ops)))

    def test_readback_matches_same_publication_and_is_separate_from_test(self):
        self.cfg.update(verify_cache=True, auth="basic", username="tester", password="geheim!")
        self.enqueue()
        n._deliver(self.ops, self.now)
        entry = self.action("state")["history"][0]
        self.assertEqual("confirmed", entry["receipt"]["cache"])
        post, get = self.http.call_args_list
        self.assertEqual(("GET", "https://notify.test/server-health/json"), get.args)
        self.assertEqual(dict(id="j0oRcLu9U1", since=self.now - 1, poll=1), get.kwargs["params"])
        self.assertEqual(post.kwargs["headers"]["Authorization"], get.kwargs["headers"]["Authorization"])
        for call in (post, get):
            self.assertFalse(call.kwargs["allow_redirects"])
            self.assertEqual((3, 5), call.kwargs["timeout"])
        test = self.action("test", id=self.cat["id"])
        self.assertEqual("unchecked", test["history"][0]["receipt"]["cache"])
        self.assertEqual(3, self.http.call_count)

    def test_test_receipt_has_unique_challenge_and_opt_in_readback(self):
        self.action("save", config=self.cfg)
        messages = []
        for _ in range(2):
            out = self.action("test", id=self.cat["id"], verify_cache=True)
            messages.append(self.event["message"])
            self.assertEqual("test", out["history"][0]["state"])
            self.assertEqual("confirmed", out["history"][0]["receipt"]["cache"])
            self.assertIn("Geräteempfang", out["message"])
        self.assertNotEqual(*messages)
        self.assertEqual(["POST", "GET"] * 2, [c.args[0] for c in self.http.call_args_list])

    def test_explicit_one_shot_with_readback_keeps_shadow_and_jobs_secret(self):
        self.cfg["mode"] = "observe"
        self.action("save", config=self.cfg)
        out = self.action("test", id=self.cat["id"], one_shot=True, verify_cache=True)
        receipt = out["history"][0]["receipt"]
        self.assertEqual((self.now + 600, 5), (receipt["device_until"], receipt["device_tries_left"]))
        code = self.event["message"].split()[-1]
        self.assertRegex(code, r"^[a-f0-9]{12}$")
        proof = n.digest([receipt["id"], code])
        self.assertNotIn(proof, json.dumps(out))
        self.assertNotIn(code, json.dumps(out))
        self.assertNotIn(code, json.dumps(n.runtime(self.ops)))
        self.assertEqual("observe", out["config"]["mode"])
        self.assertEqual("confirmed", receipt["cache"])
        self.assertNotIn("device_at", receipt)
        self.assertFalse(out["queue"])
        self.now += 4
        job = self.ops.submit("maintenance22", "ntfy35_confirm_receipt", dict(
            id=receipt["id"], code=code.upper(), revision=out["revision"], confirm=True))
        _, action, payload = self.ops.claim("maintenance22")
        self.ops.finish(job, n.handle(action[7:], payload, dict(ops=self.ops)))
        result = self.ops.poll(job)["result"]
        with self.ops.transaction(False) as con:
            self.assertIsNone(con.execute("SELECT payload FROM jobs WHERE id=?", (job,)).fetchone()[0])
        self.assertNotIn(code, json.dumps([result, n.runtime(self.ops), self.ops.journal()]).lower())
        self.assertNotIn(proof, json.dumps([result, n.runtime(self.ops)]))
        self.assertEqual(self.now, result["history"][0]["receipt"]["device_at"])
        with self.assertRaises(ValueError):
            self.action("confirm_receipt", id=receipt["id"], code=code)
        self.assertEqual(["POST", "GET"], [c.args[0] for c in self.http.call_args_list])

    def test_wire_format_for_scoped_rw_access_and_delayed_ntfy_cache(self):
        self.cfg["mode"] = "observe"
        self.cat["id"] = "different-id"
        for w in self.cfg["watches"]:
            if w["category"] == "server-health":
                w["category"] = self.cat["id"]
        self.action("save", config=self.cfg)
        captured = []

        def fake_send(request, **kwargs):
            captured.append(request)
            if request.method == "POST":
                self.event = dict(json.loads(request.body), event="message", time=self.now, id="j0oRcLu9U1")
                return response(self.event)
            return response(b"" if len(captured) == 2 else self.event)

        with patch.object(requests.Session, "request", self.original_request), \
                patch("requests.adapters.HTTPAdapter.send", side_effect=fake_send):
            payload = dict(id=self.cat["id"], one_shot=True, verify_cache=True, confirm=True,
                           revision=n.load(self.ops)[1])
            job = self.ops.submit("maintenance22", "ntfy35_test", payload)
            _, action, payload = self.ops.claim("maintenance22")
            self.ops.finish(job, maintenance22.handle(action, payload, dict(ops=self.ops)))
            out = self.ops.poll(job)["result"]
        self.assertEqual("confirmed", out["history"][0]["receipt"]["cache"])
        self.assertEqual(["POST", "GET", "GET"], [r.method for r in captured])
        self.assertEqual("https://notify.test/", captured[0].url)
        self.assertEqual("server-health", self.event["topic"])
        self.assertNotIn(self.event["message"].split()[-1], json.dumps(out))
        for r in captured:
            self.assertEqual("Bearer secretPRIVATE", r.headers["Authorization"])
        for r in captured[1:]:
            self.assertEqual("/server-health/json", urlsplit(r.url).path)
            self.assertEqual(dict(poll=["1"], since=[str(self.now - 1)], id=["j0oRcLu9U1"]),
                             parse_qs(urlsplit(r.url).query))
        self.sleep.assert_called_once_with(1)

    def test_observe_requires_explicit_one_shot_readback_credentials_and_active_topic(self):
        self.cfg["mode"] = "observe"
        self.action("save", config=self.cfg)
        args = dict(id=self.cat["id"], one_shot=True, verify_cache=True)
        for field in ("one_shot", "verify_cache", "confirm"):
            with self.assertRaises(ValueError):
                self.action("test", **{**args, field: False})
        self.cat["enabled"] = False
        self.action("save", config=self.cfg)
        with self.assertRaises(ValueError):
            self.action("test", **args)
        self.cat["enabled"] = True
        self.cfg.update(auth="none", token="")
        self.action("save", config=self.cfg)
        with self.assertRaises(ValueError):
            self.action("test", **args)
        self.http.assert_not_called()

    def test_challenge_expires_and_five_attempts_consume_it(self):
        self.action("save", config=self.cfg)
        receipt = self.action("test", id=self.cat["id"])["history"][0]["receipt"]
        code = self.event["message"].split()[-1]
        self.now += 600
        with self.assertRaises(ValueError):
            self.action("confirm_receipt", id=receipt["id"], code=code)
        self.assertNotIn("device_until", self.action("state")["history"][0]["receipt"])
        receipt = self.action("test", id=self.cat["id"])["history"][0]["receipt"]
        for tries in reversed(range(5)):
            out = self.action("confirm_receipt", id=receipt["id"], code="wrong")
            row = out["history"][0]["receipt"]
            self.assertNotIn("device_at", row)
            self.assertEqual(tries, row.get("device_tries_left", 0))
        with self.assertRaises(ValueError):
            self.action("confirm_receipt", id=receipt["id"], code=self.event["message"].split()[-1])
        self.assertEqual(2, self.http.call_count)

    def test_unconfirmed_post_stays_pending_without_automatic_resend(self):
        self.cfg["verify_cache"] = True
        self.enqueue()
        self.post = dict(id="secretPRIVATE")
        n._deliver(self.ops, self.now)
        n._deliver(self.ops, self.now + 86400)
        out = self.action("state")
        self.assertEqual("unknown", out["queue"][0]["state"])
        self.assertEqual("unknown", out["history"][0]["state"])
        self.assertNotIn("receipt", out["history"][0])
        self.assertNotIn("secretPRIVATE", json.dumps(out))
        self.http.assert_called_once()

    def test_receipt_replay_does_not_confirm_second_delivery(self):
        self.enqueue()
        n._deliver(self.ops, self.now)
        self.post = dict(id=self.event["id"])
        out = self.action("test", id=self.cat["id"])
        self.assertEqual(["unknown", "sent"], [row["state"] for row in out["history"]])
        self.assertNotIn("receipt", out["history"][0])

    def test_incomplete_foreign_stale_or_oversized_receipts_are_unknown(self):
        item = dict(body="Prüfung", title="Test", priority=4)
        for self.post in (dict(id=""), dict(id=12345678), dict(event="open"), dict(title="alt"),
                          dict(topic="other"), dict(message="fremd"), dict(time=self.now-300),
                          dict(time=self.now+300), dict(time=True), dict(extra="X"*16384)):
            with self.subTest(field=next(iter(self.post))):
                self.assertEqual(("unknown", 0), n.publish(self.cfg, self.cat, item))
                self.assertNotIn("receipt", item)
        for data in (b"", b"{}", b"[]", b"login", b'{"ok":true}\n{}'):
            self.http.side_effect = [response(data)]
            self.assertEqual(("unknown", 0), n.publish(self.cfg, self.cat, item))

    def test_cache_failure_never_invalidates_post_or_triggers_republication(self):
        self.cfg["verify_cache"] = True
        for self.cache in (response(b"", 403), response(b"", 302), response(b""),
                           requests.exceptions.ConnectTimeout(), dict(id="other123456"),
                           dict(topic="other"), dict(time=self.now - 1), dict(message="foreign")):
            self.http.reset_mock()
            item = dict(body="Prüfung", title="Test", priority=4)
            self.assertEqual(("sent", 0), n.publish(self.cfg, self.cat, item))
            self.assertEqual("unconfirmed", item["receipt"]["cache"])
            empty_poll = isinstance(self.cache, requests.Response) and self.cache.status_code == 200
            expected = ["POST", "GET", "GET"] if empty_poll else ["POST", "GET"]
            self.assertEqual(expected, [c.args[0] for c in self.http.call_args_list])

    def test_old_settings_and_opt_in_validation(self):
        self.cfg.pop("verify_cache")
        self.ops.put(n.CONFIG, dict(config=self.cfg, revision="old"))
        self.assertIs(False, self.action("state")["config"]["verify_cache"])
        self.cfg["verify_cache"] = "true"
        with self.assertRaises(ValueError):
            self.action("save", config=self.cfg)
        with self.assertRaises(ValueError):
            self.action("test", id=self.cat["id"], verify_cache=1)
        self.http.assert_not_called()
