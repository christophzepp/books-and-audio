"""GitHub polling with a temporary controller and simulated HTTP responses."""
import tempfile
import unittest
from unittest.mock import patch

from cryptography.fernet import Fernet

import images38
import ntfy35
import releases35
from operations22 import Operations
from test_images38 import image as installed, remote
from test_releases35 import Reply, image, immich, release


class GitHubPolling(unittest.TestCase):
    def setUp(self):
        self.now = 1800000000
        self.root = self.enterContext(tempfile.TemporaryDirectory())
        self.key = Fernet.generate_key()
        self.restart()
        self.enterContext(patch.object(releases35.time, "time", lambda: self.now))
        self.connection = self.enterContext(patch.object(releases35.http.client, "HTTPSConnection"))
        self.request = self.connection.return_value.request
        self.response = self.connection.return_value.getresponse
        self.cfg = ntfy35.defaults()
        self.watch = dict(self.cfg["watches"][0], id="releases", kind="github", target="immich-app/immich",
                          minutes=360)
        self.cfg.update(mode="observe", watches=[self.watch])

    def restart(self):
        self.ops = Operations(self.root, self.key, clock=lambda: self.now)

    def save(self):
        result = ntfy35.handle("save", dict(config=self.cfg, revision=ntfy35.load(self.ops)[1], confirm=True),
                               {"ops": self.ops})
        return result["revision"]

    def tick(self, advance=0):
        self.now += advance
        ntfy35.tick({"ops": self.ops})
        return ntfy35.runtime(self.ops)["status"]["releases"]

    def test_reset_after_restart_preserves_cursor_alert_and_regular_slot(self):
        revision = self.save()
        self.response.side_effect = [
            Reply([release("v1", 1)], ETag='"old"'),
            Reply(status=403, **{"X-RateLimit-Reset": str(self.now + 21600 + 1800),
                                  "X-RateLimit-Remaining": "0", "Retry-After": "30"}),
            Reply([release("v2", 2), release("v1", 1)]),
        ]
        self.tick()
        old = self.ops.get("ntfy35.source.releases")
        status = self.tick(21600)
        regular = self.now + 21600
        self.assertIn("Abfragelimit", status["error"])
        self.assertEqual(status["next"], self.now + 1800)
        self.assertEqual(old, self.ops.get("ntfy35.source.releases"))
        self.restart()
        self.tick(1799)
        with self.assertRaisesRegex(ValueError, "begrenzt"):
            ntfy35.handle("check", dict(confirm=True, revision=revision, id="releases"), {"ops": self.ops})
        self.assertEqual(self.request.call_count, 2)
        status = self.tick(1)
        self.assertEqual(self.request.call_args.kwargs["headers"]["If-None-Match"], '"old"')
        self.assertEqual((status["error"], status["next"]), ("", regular))
        self.assertNotIn("github_resume", status)
        history = ntfy35.runtime(self.ops)["history"]
        self.assertEqual(len(history), 1)
        self.assertIn("GitHub-Release", history[0]["title"])

    def test_single_retry_then_one_problem_and_one_recovery(self):
        self.watch.update(kind="tags")
        self.save()
        self.response.side_effect = [Reply(status=429), Reply(status=429), Reply([])]
        regular = self.now + 21600
        self.assertEqual(self.tick()["next"], self.now + 900)
        self.tick(899)
        self.assertEqual(self.request.call_count, 1)
        status = self.tick(1)
        self.assertEqual((status["failures"], status["next"]), (2, regular))
        self.tick(regular - self.now - 1)
        self.assertEqual(self.request.call_count, 2)
        self.assertEqual(self.tick(1)["failures"], 0)
        history = ntfy35.runtime(self.ops)["history"]
        self.assertEqual(len(history), 2)
        self.assertIn("wieder verfügbar", history[0]["title"])
        self.assertIn("gestört", history[1]["title"])

    def test_short_interval_and_access_denied_keep_regular_schedule(self):
        self.watch.update(minutes=15)
        self.save()
        self.response.side_effect = [Reply(status=429, **{"Retry-After": "20"}), Reply([]), Reply(status=403)]
        self.assertNotIn("github_resume", self.tick())
        self.tick(899)
        self.assertEqual(self.request.call_count, 1)
        self.tick(1)
        self.watch["minutes"] = 360
        self.save()
        self.assertEqual(self.tick()["next"], self.now + 21600)

    def test_no_partial_page_commit_or_retry_during_longer_poll_interval(self):
        self.save()
        self.response.side_effect = [Reply([release("v1", 1)], Link='<unused>; rel="next"',
                                           **{"X-RateLimit-Remaining": "0", "X-Poll-Interval": "2500"})]
        self.assertEqual(self.tick()["next"], self.now + 2500)
        self.assertIsNone(self.ops.get("ntfy35.source.releases"))
        self.assertEqual(ntfy35.runtime(self.ops)["cooldown"]["github"], self.now + 2500)
        self.assertEqual(self.request.call_count, 1)

    def test_late_retry_coalesces_with_regular_slot_and_new_schedule_supersedes_it(self):
        self.watch.update(start="00:00", minutes=60)
        self.save()
        self.response.side_effect = [Reply(status=429), Reply([]), Reply(status=429)]
        due = self.tick()["next"]
        self.tick(due - self.now)
        self.tick(3500)
        self.assertEqual(self.request.call_count, 1)
        self.assertEqual(self.tick(100)["next"], due + 7200)
        self.assertIn("github_resume", self.tick(3600))
        self.watch["minutes"] = 120
        self.save()
        self.assertNotIn("github_resume", ntfy35.runtime(self.ops)["status"]["releases"])


class ImmichInventory(unittest.TestCase):
    def setUp(self):
        self.rows = [installed(name, "v4.0.1", "ghcr.io/immich-app/immich-" + name)
                     for name in ("machine-learning", "server")]
        self.enterContext(patch.object(releases35, "compare_image", return_value=remote()))
        self.connection = self.enterContext(patch.object(releases35.http.client, "HTTPSConnection"))
        self.state = {}

    def step(self, now):
        self.state, events, details = images38.step(self.rows, {}, self.state, now, {})
        return events, details

    def test_each_cycle_checks_one_release_and_both_manifests(self):
        self.connection.return_value.getresponse.side_effect = [
            Reply(immich()), image("a"), image("b"), Reply(immich("v4.1.0")), image("c"), image("d")]
        for start, tag in [(0, "v4.0.1"), (3600, "v4.1.0")]:
            events = []
            for i in range(4):
                updates, report = self.step(start + i)
                events.extend(updates)
            self.assertFalse(report["more"])
            self.assertNotIn("partial", report)
            self.assertEqual(len(events), 2 if start else 0)
            requests = self.connection.return_value.request.call_args_list[-3:]
            self.assertEqual(requests[0].args, ("GET", "/repos/immich-app/immich/releases/latest"))
            self.assertCountEqual([c.args for c in requests[1:]], [
                ("HEAD", "/v2/immich-app/immich-" + row["name"] + "/manifests/" + tag) for row in self.rows])

    def test_expired_sibling_result_is_not_reused(self):
        self.connection.return_value.getresponse.side_effect = [Reply(immich()), image("a"),
                                                                Reply(immich()), image("b")]
        for at in (1, 2, 3, 124):
            _, report = self.step(at)
        self.assertNotIn("partial", report)
        self.assertEqual(self.connection.call_count, 4)

    def test_registry_failure_does_not_discard_github_pause(self):
        self.connection.return_value.getresponse.side_effect = [
            Reply(immich(), **{"X-RateLimit-Remaining": "0"}),
            Reply(status=429, **{"Retry-After": "90"})]
        for at in (1, 2, 3):
            events, report = self.step(at)
        self.assertEqual(report["registry_pauses"], {"github": 63, "ghcr.io": 93})
        self.assertEqual(report["github_retry_after"], 60)
        self.assertEqual([e["kind"] for e in events], ["problem"])
