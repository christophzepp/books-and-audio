"""Registry catch-up from real controller state and simulated public responses."""
import tempfile
import unittest
from unittest.mock import patch

from cryptography.fernet import Fernet

import images38
import ntfy35
import releases35
from operations22 import Operations
from test_images38 import OTHER, image, remote
from test_releases35 import Reply


class RegistryRetry(unittest.TestCase):
    def setUp(self):
        self.now = 1800000000
        self.root = self.enterContext(tempfile.TemporaryDirectory())
        self.key = Fernet.generate_key()
        self.restart()
        self.http = self.enterContext(patch.object(releases35.http.client, "HTTPSConnection"))
        self.reply = self.http.return_value.getresponse
        self.query = self.http.return_value.request
        self.rows = [image("grimmory-db", "11.8.10", "ghcr.io/linuxserver/mariadb"), image("unrelated")]
        cfg = ntfy35.defaults()
        docker = next(w for w in cfg["watches"] if w["kind"] == "docker")
        docker.update(enabled=True)
        watch = dict(docker, kind="inventory", id="fleet", category="server-updates", minutes=360)
        cfg.update(mode="observe", watches=[docker, watch])
        self.rev = ntfy35.handle("save", dict(config=cfg, revision=ntfy35.load(self.ops)[1], confirm=True),
                                 {"ops": self.ops})["revision"]

    def restart(self):
        self.ops = Operations(self.root, self.key, clock=lambda: self.now)

    def tick(self, advance=0, fresh=True):
        self.now += advance
        rt = ntfy35.runtime(self.ops)
        rt["status"]["docker"] = dict(next=self.now + 60)
        self.ops.put(ntfy35.RUNTIME, rt)
        if fresh:
            self.ops.put("ntfy35.images.docker", dict(at=self.now, rows=self.rows, containers={}))
        ntfy35.tick({"ops": self.ops})
        return ntfy35.snapshot(self.ops)["status"]["fleet"]

    def test_mariadb_tag_limit_restart_backoff_and_single_recovery(self):
        self.reply.side_effect = [Reply(status=429), Reply(status=429, **{"Retry-After": "100"}),
                                  Reply(dict(name="linuxserver/mariadb", tags=["11.8.10"]))]
        self.rows.append(dict(self.rows[0], name="another-db"))
        with patch.object(releases35, "compare_image", return_value=remote(OTHER)) as manifest:
            self.tick()
            self.tick(2)
            row = self.tick(2)
            regular = self.now + 21600
            self.assertEqual(row["next"], regular)
            self.assertEqual(ntfy35.runtime(self.ops)["cooldown"]["ghcr.io"], self.now + 900)
            self.assertEqual(row["retry_at"], self.now + 900)
            detail = next(i for i in row["inventory"] if "grimmory-db" in i["containers"])
            self.assertIn("Abweichender Inhalt", detail["detail"])
            self.assertEqual(detail["retries"], [{"check": "Version", "at": self.now + 900, "failures": 1}])
            before = self.ops.get("ntfy35.source.fleet")
            self.restart()
            self.tick(899)
            ntfy35.handle("check", dict(confirm=True, revision=self.rev, id="fleet"), {"ops": self.ops})
            self.assertEqual(self.query.call_count, 1)
            self.assertEqual(before, self.ops.get("ntfy35.source.fleet"))
            row = self.tick(1)
            self.assertEqual(row["retry_at"], self.now + 1800)
            self.assertEqual(row["next"], regular)
            self.assertEqual(len(ntfy35.runtime(self.ops)["history"]), 1)
            self.tick(1799)
            self.assertEqual(self.query.call_count, 2)
            row = self.tick(1)
            self.assertEqual((row["error"], row["retry_at"], row["next"]), ("", 0, regular))
            self.assertEqual(manifest.call_count, 2)
            self.assertEqual(self.query.call_count, 3)
            for attempt in self.query.call_args_list:
                self.assertEqual(attempt.args, ("GET", "/v2/linuxserver/mariadb/tags/list?n=500"))
            after = self.ops.get("ntfy35.source.fleet")
            self.assertEqual(before["cycle"], after["cycle"])
            for k, v in before["results"].items():
                if not v.get("error"):
                    self.assertEqual(after["results"][k], v)
            self.assertEqual([x["title"] for x in ntfy35.runtime(self.ops)["history"]],
                             ["Image-Prüfung wieder verfügbar", "Image-Prüfung fehlgeschlagen"])
            self.tick(regular - self.now)
            self.assertEqual(manifest.call_count, 3)

    def test_beta61_error_is_retried_without_repeating_stable_check(self):
        self.rows = self.rows[:1]
        with patch.object(releases35, "compare_image", side_effect=[releases35.ReleaseError("Netz"), remote()]) as manifest, \
                patch.object(releases35, "stable", return_value=({}, [], dict(latest="11.8.10", newer=False))) as tags:
            self.tick()
            row = self.tick(2)
            old = self.ops.get("ntfy35.source.fleet")
            for v in old["results"].values():
                v.pop("failures", None)
            self.ops.put("ntfy35.source.fleet", old)
            rt = ntfy35.runtime(self.ops)
            status = rt["status"]["fleet"]
            status.pop("retry_at")
            status["inventory"][0].pop("retries")
            self.ops.put(ntfy35.RUNTIME, rt)
            self.restart()
            status = self.tick(1200)
            self.assertEqual((status["error"], status["next"]), ("", row["next"]))
            self.assertEqual((manifest.call_count, tags.call_count), (2, 1))

    def test_later_shared_github_pause_blocks_only_immich_release(self):
        self.rows = [image("immich", "v4.0.1", "ghcr.io/immich-app/immich-server"), self.rows[0]]
        state = {}
        with patch.object(releases35, "compare_image", return_value=remote()), \
                patch.object(releases35, "stable", side_effect=releases35.ReleaseError("Fehler")):
            for i in range(4):
                state, _, _ = images38.step(self.rows, {}, state, self.now + i, {})
        pauses = {"github": self.now + 4500}
        with patch.object(releases35, "compare_image", side_effect=AssertionError), \
                patch.object(releases35, "stable", return_value=({}, [], dict(newer=False, latest=""))) as tags:
            state, _, info = images38.step(self.rows, {}, state, self.now + 1000, pauses, retry_only=True)
            self.assertEqual(tags.call_args.args[0], "ghcr.io/linuxserver/mariadb")
            self.assertEqual(info["retry_at"], pauses["github"])
            state, _, info = images38.step(self.rows, {}, state, self.now + 4499, pauses, retry_only=True)
            self.assertEqual(tags.call_count, 1)
            state, _, info = images38.step(self.rows, {}, state, self.now + 4500, pauses, retry_only=True)
            self.assertIn("immich", tags.call_args.args[0])
            self.assertEqual(info["retry_at"], 0)

    def test_stale_snapshot_and_replacement_do_not_query_stale_or_new_target(self):
        self.rows = [self.rows[1]]
        with patch.object(releases35, "compare_image", side_effect=releases35.ReleaseError("Limit", 1800)) as manifest:
            first = self.tick()
            self.assertEqual(first["retry_at"], self.now + 1800)
            source = self.ops.get("ntfy35.source.fleet")
            stale = self.tick(1800, fresh=False)
            self.assertIn("fehlt", stale["error"])
            self.assertEqual(source, self.ops.get("ntfy35.source.fleet"))
            self.rows = [image("replacement", "new")]
            current = self.tick(60)
            self.assertEqual(manifest.call_count, 1)
            self.assertEqual(current["next"], first["next"])
            self.assertEqual(current["retry_at"], 0)
            self.assertEqual(current["inventory"][0]["state"], "Ausstehend")
            self.assertEqual(self.ops.get("ntfy35.source.fleet")["results"], {})

    def test_extended_provider_pause_and_late_retry_coalesce(self):
        self.rows = [self.rows[1]]
        with patch.object(releases35, "compare_image", side_effect=[releases35.ReleaseError("Limit"), remote()]) as manifest:
            first = self.tick()
            rt = ntfy35.runtime(self.ops)
            rt["cooldown"]["docker.io"] = first["next"] - 200
            self.ops.put(ntfy35.RUNTIME, rt)
            self.tick(900)
            self.tick(first["next"] - self.now - 200)
            self.assertEqual(manifest.call_count, 1)
            self.assertFalse(self.tick(200)["error"])
            self.assertEqual(manifest.call_count, 2)

    def test_expired_host_snapshot_recovers_independently_of_registry(self):
        self.rows = [self.rows[1]]
        with patch.object(releases35, "compare_image", side_effect=releases35.ReleaseError("Netz")) as manifest:
            first = self.tick()
            self.tick(900, fresh=False)
            self.tick(60, fresh=False)
            status = self.tick(60)
            self.assertEqual(status["next"], first["next"])
            self.assertEqual(status["retry_at"], self.now + 1800)
            self.assertEqual(manifest.call_count, 2)
            titles = [e["title"] for e in ntfy35.runtime(self.ops)["history"]]
            self.assertEqual(titles, ["Prüfung wieder verfügbar · Docker-Image-Bestand · fleet",
                                      "Prüfung gestört · Docker-Image-Bestand · fleet", "Image-Prüfung fehlgeschlagen"])

    def test_backoff_ceiling_and_reset(self):
        state = {}
        self.rows = [self.rows[1]]
        with patch.object(releases35, "compare_image", side_effect=releases35.ReleaseError("Netz")) as manifest:
            for attempt, delay in enumerate((900, 1800, 3600, 7200, 14400, 21600, 21600), 1):
                state, events, status = images38.step(self.rows, {}, state, self.now, {}, retry_only=attempt > 1)
                self.assertEqual(len(events), int(attempt == 1))
                self.assertEqual(status["retry_at"], self.now + delay)
                self.now += delay
            manifest.side_effect = [remote(), releases35.ReleaseError("Netz")]
            state, events, status = images38.step(self.rows, {}, state, self.now, {}, retry_only=True)
            self.assertEqual([x["kind"] for x in events], ["recovery"])
            self.assertFalse(status["retry_at"])
            state, events, status = images38.step(self.rows, {}, state, self.now + 3600, {})
            self.assertEqual(status["retry_at"], self.now + 4500)

    def test_provider_pause_is_measured_from_response_and_docker_fallback_unchanged(self):
        self.rows = [self.rows[1]]
        def delayed(*args, **kwargs):
            self.now += 20
            raise releases35.ReleaseError("Abfragelimit", 2500)
        with patch.object(releases35, "compare_image", side_effect=delayed):
            row = self.tick()
        self.assertEqual(row["retry_at"], self.now + 2500)
        self.assertEqual(ntfy35.runtime(self.ops)["cooldown"]["docker.io"], row["retry_at"])
        self.reply.return_value = Reply(status=429)
        with self.assertRaises(releases35.ReleaseError) as err:
            releases35.stable("docker.io/library/alpine", "3.19", {})
        self.assertEqual(err.exception.retry_after, 21600)
