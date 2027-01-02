"""HTTP and encrypted storage contracts for the two podcast connections."""
import copy
import json
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cryptography.fernet import Fernet

from admin_runtime import Administration
from admin_store import AdminStore
import operations22
import podcast27 as pod
import test_admin_web as web


API = "/api/podcast27/"
RP = dict(provider="rpodder", url="http://rpodder:3005", username="reader",
          secret="test-password-private", interval=900, bidirectional=False)
MP = dict(provider="minuspod", url="http://minuspod:8000", proxy_base="https://rss.example.org",
          secret="mp_" + "Z" * 43, interval=600)
CONFIG = {
    "abs_url": "http://abs",
    "pinepods": {"url": "http://pine", "username": "listener"},
    "podcasts": {"abs_library_id": "library", "pinepods_enabled": True, "expected_abs_user_id": "user"},
}


def pin(key):
    return dict(podcast_id=key, library_id="library", proxy_sha256=key * 64,
                original_feed="https://original.example.org/" + key + "?key=private-value")


def inspection():
    return dict(scope=pod.scope_key(CONFIG), candidates=[
        dict(id=k, title="Example " + k, host="original.example.org") for k in ("a", "b")],
        conflicts=[dict(title="Pending", reason="No match")], routes={k: pin(k) for k in ("a", "b")},
        bindings={k:pod.digest([k,5,42]) for k in ("a", "b")},
        stats=dict(feeds=3, matched=2, approved=0, conflicts=1))


class PodcastWebTests(unittest.TestCase):
    # Real cookie, origin and CSRF checks using the existing in-memory Web fixture.
    request = web.WebTests.request
    bootstrap = web.WebTests.bootstrap
    tearDown = web.WebTests.tearDown

    def setUp(self):
        web.WebTests.setUp(self)
        key = self.root / "key"
        key.write_bytes(Fernet.generate_key())
        self.store = self.server.store = AdminStore(self.root, key)
        self.server.operations = operations22.Operations(self.root / "ops", Fernet.generate_key())
        rp = patch.object(pod, "RPodderClient", autospec=True)
        self.rp = rp.start()
        self.addCleanup(rp.stop)
        self.client = self.rp.return_value.__enter__.return_value
        self.client.probe.return_value = dict(devices=2, subscriptions=3, timestamp=12345678)
        mp = patch("minuspod_routes27.inspect_routes", side_effect=lambda *_: inspection())
        self.inspect = mp.start()
        self.addCleanup(mp.stop)

    def post(self, action, payload, expected=200):
        code, raw, headers = self.request("POST", API + action, payload)
        self.assertEqual(code, expected, raw)
        for secret in (RP["secret"], MP["secret"], "private-value"):
            self.assertNotIn(secret.encode(), raw)
        self.assertIn(("cache-control", "no-store"), headers)
        return json.loads(raw)

    def test_only_authenticated_same_origin_posts_and_known_actions(self):
        paths = [API + action for action in ("state", "test", "save", "disable", "refresh", "preview", "approve")]
        self.request("GET", "/api/session")
        for path in paths:
            self.assertEqual(self.request("POST", path, {})[0], 401)
        self.bootstrap()
        with patch.object(pod, "handle") as handle:
            for path in paths:
                self.assertEqual(self.request("GET", path)[0], 404)
                self.assertEqual(self.request("POST", path, {}, csrf=False)[0], 403)
                self.assertEqual(self.request("POST", path, {}, origin=False)[0], 403)
            for path in ("write", "tick", "prefill", "save/custom", "../approve"):
                self.assertNotEqual(self.request("POST", API + path, {})[0], 200)
            handle.assert_not_called()
        self.server.operations = None
        self.post("save", RP, 503)
        self.rp.assert_not_called()

    def test_gui_script_is_served_before_page_controller(self):
        html = self.request("GET", "/")[1].decode()
        self.assertEqual(html.count('id="podcast27"'), 1)
        self.assertLess(html.index("/podcast27.js"), html.index("/services26.js"))
        code, js, _ = self.request("GET", "/podcast27.js")
        self.assertEqual(code, 200)
        self.assertIn(b"BApodcast27", js)
        self.assertIn(API.encode(), js)
        for private in ("/podcast27.py", "/rpodder27.py", "/control/admin.sqlite"):
            self.assertNotEqual(self.request("GET", private)[0], 200)

    def test_probes_do_not_store_credentials_saves_encrypt_and_audit_only_actions(self):
        self.bootstrap()
        initial = self.post("state", {})
        self.assertEqual(set(initial), set(pod.PROVIDERS))
        for provider in (RP, MP):
            name = provider["provider"]
            self.assertFalse(initial[name]["enabled"])
            self.assertTrue(self.post("test", provider)[name]["tested"])
        self.assertEqual(self.post("state", {}), initial)
        for provider in (RP, MP):
            state = self.post("save", provider)[provider["provider"]]
            self.assertTrue(state["has_secret"] and state["enabled"])
            self.assertNotIn("secret", state)
        with self.store.db() as db:
            rows = db.execute("SELECT key,value FROM settings WHERE key LIKE 'podcast27.%'").fetchall()
            self.assertEqual(len(rows), 2)
            for key, raw in rows:
                expected = RP if key == "podcast27.rpodder" else MP
                self.assertEqual(self.store.decode(raw)["secret"], expected["secret"])
            audit = [json.loads(row[0]) for row in db.execute(
                "SELECT detail FROM audit WHERE kind='podcast27' ORDER BY id")]
            self.assertEqual(audit, [dict(provider=name, action="save") for name in ("rpodder", "minuspod")])
        for secret in (RP["secret"], MP["secret"]):
            self.assertNotIn(secret.encode(), self.store.path.read_bytes())
        self.assertFalse(self.post("state", {})["rpodder"]["bidirectional"])
        self.client.write.assert_not_called()

    def test_blank_secret_reusable_only_for_same_server_account_and_proxy(self):
        self.bootstrap()
        for provider in (RP, MP):
            self.post("save", provider)
            self.post("save", dict(provider, secret="", url=provider["url"] + "/", interval=300))
            stored = pod._read(self.store, provider["provider"])
            self.assertEqual(stored["secret"], provider["secret"])
            self.assertEqual(stored["interval"], 300)
        self.rp.reset_mock()
        self.inspect.reset_mock()
        for change in (dict(RP, username="other"), dict(RP, url="https://different.example.org"),
                       dict(MP, proxy_base="https://different.example.org"), dict(MP, url="http://other")):
            for action in ("test", "save"):
                self.post(action, dict(change, secret=""), 409)
        self.rp.assert_not_called()
        self.inspect.assert_not_called()
        self.assertEqual(self.post("state", {})["rpodder"]["username"], RP["username"])

    def test_invalid_input_and_service_failure_preserve_previous_profile(self):
        self.bootstrap()
        self.post("save", RP)
        old = pod._read(self.store, "rpodder")
        self.rp.reset_mock()
        for payload in (dict(RP, interval=True), dict(RP, interval=299), dict(RP, interval=86401),
                        dict(RP, bidirectional=1), dict(RP, provider="other"), dict(RP, username=""),
                        dict(RP, requested=True), dict(MP, bidirectional=True)):
            self.post("save", payload, 409)
        self.rp.assert_not_called()
        self.client.probe.side_effect = RuntimeError("private-value")
        self.post("save", dict(RP, secret="replacement-private-value", bidirectional=True), 409)
        self.assertEqual(pod._read(self.store, "rpodder"), old)

    def test_host_prefill_and_web_refresh_never_start_transfers(self):
        self.bootstrap()
        state = pod.prefill(self.store, "rpodder", RP["url"])
        self.assertTrue(state["healthy"])
        self.assertFalse(state["enabled"] or state["configured"])
        self.post("refresh", {"provider": "rpodder"})
        self.assertEqual(self.client.health.call_count, 2)
        self.client.probe.assert_not_called()
        self.post("save", dict(RP, bidirectional=True))
        with self.assertRaises(pod.Notice):
            pod.prefill(self.store, "rpodder", "http://other")
        self.post("refresh", {"provider": "rpodder"})
        self.assertTrue(pod._read(self.store, "rpodder")["requested"])
        self.client.write.assert_not_called()
        self.client.poll.assert_not_called()
        self.post("disable", {"provider": "rpodder", "confirm": 1}, 409)
        self.assertTrue(self.post("state", {})["rpodder"]["enabled"])
        self.post("disable", {"provider": "rpodder", "confirm": True})
        self.assertFalse(self.post("state", {})["rpodder"]["enabled"])
        self.post("refresh", {"provider": "rpodder"}, 409)

    def test_competing_requests_lock_only_the_affected_connection(self):
        self.bootstrap()
        with pod._exclusive(self.store, "rpodder"):
            self.post("save", RP, 409)
            self.post("save", MP)
            self.rp.assert_not_called()
        self.post("save", RP)

    def test_preview_requires_fresh_single_use_proof_and_explicit_selection(self):
        self.bootstrap()
        self.post("save", MP)
        source = {"provider": "minuspod"}
        preview = self.post("preview", source)["minuspod"]["preview"]
        self.assertEqual(set(preview), {"candidates", "conflicts", "token"})
        self.assertNotIn(preview["token"], str(self.post("state", {})))
        approval = dict(source, token=preview["token"], ids=["a"], confirm=True)
        for wrong in (dict(approval, token="wrong"), dict(approval, confirm=1),
                      dict(approval, ids=[]), dict(approval, ids=["a", "a"]),
                      dict(approval, ids=["other"]), dict(approval, routes=[pin("b")])):
            self.post("approve", wrong, 409)
        self.assertEqual(pod.approved(self.store, CONFIG), [])
        self.post("approve", approval)
        self.post("approve", approval, 409)
        self.assertEqual(pod.approved(self.store, CONFIG), [pin("a")])
        self.post("disable", dict(source, confirm=True))
        self.assertEqual(pod.approved(self.store, CONFIG), [pin("a")])

    def test_stale_preview_and_changed_account_rejected(self):
        self.bootstrap()
        self.post("save", MP)
        source = {"provider": "minuspod"}
        with patch.object(pod, "time", SimpleNamespace(time=lambda: 1500)):
            token = self.post("preview", source)["minuspod"]["preview"]["token"]
        approval = dict(source, token=token, ids=["b"], confirm=True)
        with patch.object(pod, "time", SimpleNamespace(time=lambda: 2101)):
            self.post("approve", approval, 409)
        token = self.post("preview", source)["minuspod"]["preview"]["token"]
        self.inspect.side_effect = lambda *_: dict(inspection(), scope="changed")
        self.post("approve", dict(approval, token=token), 409)
        self.assertFalse(pod.approved(self.store, CONFIG))

    def test_runtime_accepts_only_reviewed_pins_for_matching_scope_and_preserves_host(self):
        old = copy.deepcopy(CONFIG)
        pod._put(self.store, pod.ROUTES, {pod.scope_key(old): [pin("a"), pin("b")]})
        host = dict(pin("a"), original_feed="https://fixed.example.org/feed")
        runtime = SimpleNamespace(base_config={"podcasts": {"feed_routes": [host]}}, store=self.store)
        old["podcasts"]["feed_routes"] = [pin("c")]
        def loaded(cfg):
            return Administration.podcast_effective(runtime, cfg)["podcasts"]["feed_routes"]
        with patch.dict(os.environ, {"BA22_ROOT": str(self.root / "ops")}):
            self.assertEqual(loaded(old), [host, pin("b")])
            for section, key in (("podcasts", "expected_abs_user_id"), ("podcasts", "abs_library_id"),
                                 ("pinepods", "username"), ("pinepods", "url")):
                changed = copy.deepcopy(old)
                changed[section][key] = "changed"
                self.assertEqual(loaded(changed), [host])
        with patch.dict(os.environ, {"BA22_ROOT": ""}):
            self.assertEqual(loaded(old), [host])
        self.assertEqual(old["podcasts"]["feed_routes"], [pin("c")])


if __name__ == "__main__":
    unittest.main()
