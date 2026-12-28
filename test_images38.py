"""Public registry simulations and encrypted controller round-trips, no network."""
import json
import tempfile
import unittest
from unittest.mock import patch

from cryptography.fernet import Fernet

import images38 as monitor
import hibiscus38
import ntfy35
import ntfy_host35
import releases35
from operations22 import Operations
from test_releases35 import manifest

INDEX = "sha256:" + "1" * 64
CHILD = "sha256:" + "2" * 64
CONFIG = "sha256:" + "3" * 64
OTHER = "sha256:" + "4" * 64


def image(name, tag="latest", target="docker.io/library/alpine", pin="", **changes):
    ref = target + (":" + tag if tag else "") + ("@" + pin if pin else "")
    return dict(dict(name=name, image=ref, target=target, tag=tag, digests=[pin or INDEX],
                     os="linux", architecture="amd64", variant="", id=CONFIG), **changes)


def remote(config=CONFIG, delay=0):
    return dict(config_id=config, digest=INDEX, platform_digest=CHILD, retry_after=delay)


class Inventory(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(releases35.http.client, "HTTPSConnection", side_effect=AssertionError))

    def test_local_reference_checks_all_members_and_rejects_replacement(self):
        source = image("instance", "2.12.4", hibiscus38.IMAGE, id="")
        rows = [source, dict(source, name="instance2")]
        opt = dict(hibiscus_reference="2.12.4@" + INDEX)
        vendor = ({}, [], dict(newer=True, latest="2.14.0", archive_sha256="b"*64))
        with patch.object(hibiscus38, "stable", return_value=vendor):
            state, _, _ = monitor.step(rows, {}, {}, 1, {"ghcr.io": 200}, **opt)
            self.assertTrue(next(iter(state["results"].values()))["local_verified"])
            state, _, report = monitor.step(rows, {}, state, 2, {"ghcr.io": 200}, **opt)
            self.assertEqual(report["inventory"][0]["state"], "Programm-Update")
            self.assertNotIn("partial", report)
            self.assertIn("0 Updates", report["summary"])
            self.assertEqual(state["updates"], {})
            rows[1]["digests"] = [OTHER]
            state["more"] = True
            state, events, report = monitor.step(rows, {}, state, 3, {}, **opt)
            self.assertIn("partial", report)
            self.assertIn("Digest fehlt", report["inventory"][0]["detail"])
            self.assertNotIn("Installierter Digest bestätigt", report["inventory"][0]["detail"])
            self.assertIn("problem", [x["kind"] for x in events])

    def test_local_reference_is_opt_in_scoped_and_version_bound(self):
        opt = dict(hibiscus_reference="2.12.4@" + INDEX)
        source = image("instance", "2.12.5", hibiscus38.IMAGE, id="")
        normal = monitor.plan([source])
        self.assertFalse(any(t.get("reference") for t in normal["tasks"].values()))
        other = image("instance", "2.12.4", "ghcr.io/other/hibiscus-server")
        self.assertEqual(monitor.plan([other]), monitor.plan([other], **opt))
        state, _, report = monitor.step([source], {}, {}, 3, {}, **opt)
        state, _, report = monitor.step([source], {}, state, 4, {}, **opt)
        self.assertIn("Version geändert", report["inventory"][0]["detail"])
        self.assertIn("partial", report)

    def test_immich_pause_does_not_block_independent_manifests(self):
        source = image("immich", "v4.0.1", "ghcr.io/immich-app/immich-server")
        with patch.object(releases35, "compare_image", return_value=remote()) as compare:
            s, _, report = monitor.step([source], {}, {}, 1, {"github": 100})
            compare.assert_called_once()
            self.assertEqual(report["retry_after"], 99)
            with patch.object(releases35, "stable", side_effect=releases35.ReleaseError("limit", 30, provider="github")):
                s, _, report = monitor.step([source], {}, s, 100, {})
                self.assertEqual(report["registry_pauses"], {"github": 130})
                self.assertIn("partial", report)

    def test_planner_covers_all_without_publishing_private_names(self):
        good = image("web", "v2.1-alpine")
        data = [good, good, dict(good, name="worker"), image("test", "v3.7-beta"),
                image("private", target="private.example/secret"),
                image("unverified", digests=[]), image("wrong", pin=CHILD, digests=[INDEX])]
        statuses = dict(web="running", worker="exited", local="paused")
        plan = monitor.plan(data, statuses)
        self.assertEqual(len(plan["groups"]), 2)
        self.assertEqual(len(plan["tasks"]), 3)
        self.assertEqual(plan["unverified"], ["local", "private", "unverified", "wrong"])
        state, events, details = monitor.step(data, statuses, {}, 1000, {}, preview=True)
        self.assertIn("7 Container (2 inaktiv)", details["summary"])
        self.assertNotIn("private.example", json.dumps([state, events, details]))
        self.assertNotIn("secret", json.dumps([state, events, details]))
        self.assertFalse(events)

    def test_platform_aware_dedup_mixed_config_and_containerd(self):
        data = [image("a"), image("b", id=OTHER), image("c", id="", digests=[CHILD]),
                image("d", id="", digests=[OTHER]), image("arm", architecture="arm64", variant="v8")]
        with patch.object(releases35, "compare_image", return_value=remote()) as compare:
            state, events, details = monitor.step(data, {}, {}, 1, {})
            self.assertTrue(details["more"])
            self.assertEqual(compare.call_count, 1)
            state, events, details = monitor.step(data, {}, json.loads(json.dumps(state)), 2, {})
            self.assertFalse(details["more"])
            self.assertEqual(compare.call_count, 2)
            self.assertEqual({(c.args[3], c.kwargs["variant"]) for c in compare.call_args_list},
                             {("arm64", "v8"), ("amd64", "")})
            row = details["inventory"][0]
            self.assertEqual(row["detail"], "Abweichender Inhalt für b, d")
            self.assertEqual(row["state"], "Update")
            self.assertEqual(events, [])

    def test_pure_digest_never_assumes_latest(self):
        pinned, response = manifest({"config": {"digest": CONFIG}})
        data = [image("app", tag="", pin=pinned)]
        with patch.object(releases35._Registry, "request",
                          return_value=(200, {"docker-content-digest": pinned}, response.body.getvalue())) as call:
            state, events, details = monitor.step(data, {}, {}, 1, {})
        self.assertEqual(call.call_args.args, ("GET", "/v2/library/alpine/manifests/" + pinned))
        self.assertEqual(details["inventory"][0]["state"], "Aktuell")
        self.assertFalse(events)
        self.assertFalse(details["more"])
        self.assertNotIn("latest", str(details))

    def test_confirmed_unchanged_manifest_only_needs_head(self):
        digest, response = manifest({"config": {"digest": CONFIG}})
        record = (200, {"docker-content-digest": digest}, response.body.getvalue())
        with patch.object(releases35._Registry, "request", side_effect=[record, (*record[:2], b"")]) as call:
            data = [image("app", digests=[digest])]
            state, _, _ = monitor.step(data, {}, {}, 1, {})
            state, events, details = monitor.step(data, {}, state, 2, {})
        self.assertEqual([x.args[0] for x in call.call_args_list], ["GET", "HEAD"])
        self.assertEqual(details["inventory"][0]["state"], "Aktuell")
        self.assertFalse(events)

    def test_digest_change_behind_same_tag_must_fetch_new_manifest(self):
        new, response = manifest({"config": {"digest": OTHER}})
        record = (200, {"docker-content-digest": new}, response.body.getvalue())
        with patch.object(releases35._Registry, "request", side_effect=[(*record[:2], b""), record]) as call:
            changed = releases35.compare_image("alpine", "latest", "linux", "amd64",
                                               installed_id=CONFIG, cached=remote())
        self.assertTrue(changed["changed"])
        self.assertEqual([x.args[0] for x in call.call_args_list], ["HEAD", "GET"])

    def test_digest_override_requires_confirmed_public_repository(self):
        from test_ntfy_host35 import A, IMAGE, inspect
        line = inspect().strip().replace("test/image:stable", IMAGE)
        override = "ghcr.io/a/b:stable"
        def fake(command, timeout):
            if command[1] == "inspect":
                return line + "\t" + json.dumps(override)
            return f'{IMAGE}\tlinux\tamd64\t\t["ghcr.io/a/b@{INDEX}"]'
        agent = ntfy_host35.Observer({"ntfy35": {}}, run=fake)
        snapshot = agent._inspect([A])
        self.assertEqual(agent._images({"app": snapshot["server"]["_image"]})[0]["image"], override)
        override = "ghcr.io/other/b:stable"
        snapshot = agent._inspect([A])
        self.assertEqual(agent._images({"app": snapshot["server"]["_image"]}), [])

    def test_exact_public_aliases_share_canonical_evidence_and_limits(self):
        for alias, canonical in (
                ("lscr.io/linuxserver/sonarr", "ghcr.io/linuxserver/sonarr"),
                ("docker.stirlingpdf.com/stirlingtools/stirling-pdf", "docker.io/stirlingtools/stirling-pdf")):
            with self.subTest(alias=alias):
                self.assertEqual(releases35.normalize("image", alias, "latest"), (canonical, "latest"))
                for source in (alias, canonical):
                    manifests = json.dumps([source + "@" + INDEX])
                    host = ntfy_host35.Observer({"ntfy35": {}}, run=lambda *_: f"{CONFIG}\tlinux\tamd64\t\t{manifests}")
                    data = host._images({"a": (CONFIG, alias + ":latest"), "b": (CONFIG, canonical + ":latest")})
                    self.assertEqual(len(data), 2)
                    self.assertTrue(all(row["target"] == canonical for row in data))
                    with patch.object(releases35, "compare_image", return_value=remote(delay=120)) as lookup:
                        _, _, info = monitor.step(data, {}, {}, 1, {})
                    self.assertEqual(lookup.call_count, 1)
                    self.assertEqual(lookup.call_args.args[:2], (canonical, "latest"))
                    self.assertEqual(info["registry_pauses"], {canonical.split("/")[0]: 121})
                    self.assertEqual(info["inventory"][0]["containers"], ["a", "b"])

    def test_registry_aliases_reject_other_namespaces_deceptive_hosts_and_tags(self):
        for target in ("lscr.io", "lscr.io/other/sonarr", "lscr.io/linuxserver/sub/sonarr",
                       "lscr.io/linuxserver/..", "lscr.io/linuxserver/user%2Fapp",
                       "lscr.io.invalid/linuxserver/sonarr", "lscr.io:443/linuxserver/sonarr",
                       "docker.stirlingpdf.com/test/stirling-pdf", "docker.stirlingpdf.com/stirlingtools/other",
                       "docker.stirlingpdf.com/stirlingtools/stirling-pdf/extra",
                       "docker.stirlingpdf.com.invalid/stirlingtools/stirling-pdf"):
            with self.subTest(target=target):
                self.assertIsNone(ntfy_host35.public_image(target + ":latest"))
                with self.assertRaises(ValueError):
                    releases35.normalize("image", target, "latest")
        restricted = "docker.stirlingpdf.com/stirlingtools/stirling-pdf"
        self.assertIsNone(ntfy_host35.public_image(restricted + ":dev"))
        with self.assertRaises(ValueError):
            releases35.normalize("image", restricted, "dev")

    def test_docker_window_and_explicit_retry(self):
        self.assertEqual(releases35.retry_seconds({"ratelimit-remaining": "0;w=21600"}), 21600)
        self.assertEqual(releases35.retry_seconds({"ratelimit-remaining": "3;w=21600"}), 0)
        self.assertEqual(releases35.retry_seconds({"ratelimit-remaining": "0;w=21600", "Retry-After": "45"}), 45)

    def test_drifts_updates_and_removals_only_once(self):
        source = [image("a"), image("b")]
        with patch.object(releases35, "compare_image", return_value=remote()) as compare:
            state, events, _ = monitor.step(source, {}, {}, 1, {})
            self.assertEqual(events, [])
            compare.return_value = remote(OTHER)
            state, events, _ = monitor.step(source, {}, state, 2, {})
            self.assertEqual(len(events), 1)
            self.assertIn("a, b", events[0]["message"])
            state, events, _ = monitor.step(source, {}, state, 3, {})
            self.assertEqual(events, [])
            state, events, _ = monitor.step([image("b", id=OTHER), image("c", id=OTHER)], {}, state, 4, {})
            self.assertEqual([(e["title"], e["message"]) for e in events],
                             [("Image-Bestand · Neu", "c"), ("Image-Bestand · Geändert", "b"),
                              ("Image-Bestand · Entfernt", "a")])
            state, events, info = monitor.step([], {}, state, 5, {})
            self.assertFalse(state["results"])
            self.assertFalse(info["inventory"])
            self.assertEqual(len(events), 1)
            compare.assert_called()
            self.assertEqual(compare.call_count, 4)

    def test_independent_tags_and_manifest_failures(self):
        rows = [image("one", "3.13-alpine"), image("two", "3.13-alpine")]
        with patch.object(releases35, "compare_image", return_value=remote()), patch.object(
            releases35, "stable", side_effect=[releases35.ReleaseError("Tags fehlen"),
                                              ({"highest": "3.14-alpine"}, [], {"newer": True, "latest": "3.14-alpine"})]
        ) as stable:
            state, _, _ = monitor.step(rows, {}, {}, 10, {})
            state, events, details = monitor.step(rows, {}, state, 12, {})
            self.assertEqual(events[0]["kind"], "problem")
            self.assertIn("Tags fehlen", details["inventory"][0]["detail"])
            self.assertIn("partial", details)
            state, _, _ = monitor.step(rows, {}, state, 20, {})
            state, events, details = monitor.step(rows, {}, state, 22, {})
            self.assertEqual(events[0]["kind"], "recovery")
            self.assertNotIn("partial", details)
            self.assertIn("3.14-alpine", details["inventory"][0]["detail"])
            self.assertEqual(stable.call_count, 2)

    def test_provider_backoff_independent_of_order_or_restarts(self):
        data = [image("a"), image("b", "beta"), image("c", target="ghcr.io/a/b")]
        pauses = {"ghcr.io": 200}
        with patch.object(releases35, "compare_image", side_effect=[releases35.ReleaseError("Limit", 600),
                                                                     remote(), remote()]) as compare:
            state, _, info = monitor.step(data, {}, {}, 100, pauses)
            self.assertEqual(info["registry_pauses"], {"ghcr.io": 200, "docker.io": 700})
            self.assertEqual(info["retry_after"], 100)
            state, _, info = monitor.step(data[::-1], {}, state, 200, info["registry_pauses"])
            self.assertEqual(compare.call_args.args[0], "ghcr.io/a/b")
            state, _, info = monitor.step(data, {}, state, 250, info["registry_pauses"])
            self.assertEqual(compare.call_count, 2)
            self.assertEqual(info["retry_after"], 450)
            state, _, info = monitor.step(data, {}, state, 700, info["registry_pauses"])
            self.assertEqual(compare.call_count, 3)
            self.assertFalse(info["more"])

    def test_host_snapshot_counts_inactive_and_does_not_invent_missing(self):
        from test_ntfy_host35 import docker, NOW
        data = dict(rows={"app": docker(), "oneoff": docker(status="exited", persistent=False, target="")},
                    services={"unused/test": "not-created"}, events=[], images=[image("app")],
                    gap=False, errors=[], pending=False)
        _, _, details = ntfy_host35.poll(lambda req: dict(state="ready", key="docker", data=data, stamp=NOW),
                                         "docker", {}, {})
        self.assertEqual(details["containers"], {"app": "running", "oneoff": "exited"})

    def test_large_snapshot_one_request_per_increment(self):
        rows = [image("worker-" + str(i), "tag" + str(i % 114)) for i in range(240)]
        statuses = {row["name"]: "running" for row in rows}
        state = {}
        with patch.object(releases35, "compare_image", return_value=remote()) as compare:
            for i in range(114):
                state, events, details = monitor.step(rows, statuses, state, i + 1, {})
                self.assertEqual(compare.call_count, i + 1)
                self.assertEqual(details["more"], i != 113)
                self.assertFalse(events)
        self.assertIn("114/114", details["summary"])
        self.assertEqual(len(details["inventory"]), 114)


class Integration(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.now = 1800000000
        self.ops = Operations(tmp, Fernet.generate_key(), clock=lambda: self.now)
        self.cfg = ntfy35.defaults()
        self.cfg.update(mode="observe")
        docker = next(w for w in self.cfg["watches"] if w["kind"] == "docker")
        docker.update(enabled=True)
        self.cfg["watches"] = [docker, dict(docker, kind="inventory", id="auto", category="server-updates", minutes=360)]
        self.enterContext(patch.object(releases35.http.client, "HTTPSConnection", side_effect=AssertionError))

    def save(self):
        return ntfy35.handle("save", dict(revision=ntfy35.load(self.ops)[1], config=self.cfg, confirm=True),
                             dict(ops=self.ops))

    def test_opt_in_validation_and_preview(self):
        self.assertFalse(any(w["kind"] == "inventory" for w in ntfy35.defaults()["watches"]))
        with self.assertRaises(ValueError):
            ntfy35.validate(dict(self.cfg, watches=self.cfg["watches"] + [dict(self.cfg["watches"][1], id="dup")]), {})
        self.cfg["watches"][1]["minutes"] = 1
        with self.assertRaises(ValueError):
            self.save()
        self.cfg["watches"][1]["minutes"] = 360
        rev = self.save()["revision"]
        self.ops.put("ntfy35.images.docker", dict(at=self.now, rows=[image("a")], containers={"a": "running"}))
        with patch.object(releases35, "compare_image") as network:
            result = ntfy35.handle("check", dict(revision=rev, confirm=True, id="auto"), dict(ops=self.ops))
            network.assert_not_called()
        self.assertEqual(len(result["status"]["auto"]["inventory"]), 1)
        self.assertIsNone(self.ops.get("ntfy35.source.auto"))

    def test_tick_restart_stale_snapshot_and_disabled(self):
        self.save()
        data = dict(images=[image("a"), image("b", "test")], containers={"a": "running", "b": "paused"})
        with patch.object(ntfy_host35, "poll", return_value=({}, [], data)), patch.object(
                releases35, "compare_image", return_value=remote()) as compare:
            ctx = dict(ops=self.ops)
            ntfy35.tick(ctx)
            ntfy35.tick(ctx)
            first = ntfy35.snapshot(self.ops)["status"]["auto"]
            self.assertTrue(first["more"])
            self.assertEqual(len(first["inventory"]), 2)
            self.now += 3
            ntfy35.tick(ctx)
            self.assertEqual(compare.call_count, 2)
            self.assertEqual(ntfy35.snapshot(self.ops)["queue"], [])
            rev = ntfy35.load(self.ops)[1]
            state = self.ops.get("ntfy35.source.auto")
            self.now += 4000
            ntfy35._observe(self.ops, self.cfg, rev, self.cfg["watches"][1], self.now)
            status = ntfy35.snapshot(self.ops)["status"]["auto"]
            self.assertIn("fehlt", status["error"])
            self.assertEqual(self.ops.get("ntfy35.source.auto"), state)
            self.assertEqual(len(status["inventory"]), 2)
            self.cfg["watches"][1]["enabled"] = False
            self.save()
            self.assertIsNone(self.ops.get("ntfy35.source.auto"))
            self.assertEqual(compare.call_count, 2)

    def test_reference_change_repairs_only_four_jobs_and_preserves_normal_slot(self):
        rows = [image("unrelated"), image("app", "2.12.4", hibiscus38.IMAGE, id="")]
        rows.extend(image(name, "v4.0.1", "ghcr.io/immich-app/" + name)
                    for name in ("immich-machine-learning", "immich-server"))
        w = self.cfg["watches"][1]
        for value in ("not-a-reference", "02.12.4@" + INDEX, "2.12.4@" + INDEX[:-1]):
            w["hibiscus_reference"] = value
            with self.assertRaises(ValueError):
                self.save()
        del w["hibiscus_reference"]
        rev = self.save()["revision"]
        self.ops.put("ntfy35.images.docker", dict(at=self.now, rows=rows, containers={}))
        def observe():
            ntfy35._observe(self.ops, self.cfg, rev, w, self.now)
            self.now += 3
            return ntfy35.runtime(self.ops)["status"]["auto"]
        def compare(target, *args, **kwargs):
            if target == hibiscus38.IMAGE:
                raise releases35.ReleaseError("private")
            return remote()
        with patch.object(releases35, "compare_image", side_effect=compare), patch.object(
            releases35, "stable", side_effect=releases35.ReleaseError("tags")
        ):
            for _ in range(7):
                report = observe()
        self.assertIn("4 Fehler", report["summary"])
        original_next = report["next"]
        w["hibiscus_reference"] = "2.12.4@" + INDEX
        rev = self.save()["revision"]
        self.assertEqual(ntfy35.runtime(self.ops)["status"]["auto"]["next"], self.now)
        with patch.object(releases35, "compare_image", side_effect=AssertionError), patch.object(
            releases35, "stable", return_value=({}, [], dict(latest="v4.0.1", newer=False, project="immich-app/immich", digest=INDEX))
        ) as stable, patch.object(hibiscus38, "stable", return_value=({}, [], dict(latest="2.14.0", newer=True, archive_sha256="b"*64))):
            for _ in range(4):
                report = observe()
            self.assertEqual(stable.call_count, 2)
        self.assertFalse(report["more"])
        self.assertIn("7/7 Prüfungen", report["summary"])
        self.assertFalse(report["error"])
        self.assertEqual(report["next"], original_next)
        self.assertEqual(ntfy35.runtime(self.ops)["queue"], [])

    def test_partial_and_conflicting_replacements_preserve_evidence(self):
        state = {"cycle": 2, "more": True}
        watches = self.cfg["watches"][:1]
        self.ops.put("ntfy35.images.docker", dict(at=self.now, rows=[image("a")], containers={"a": "running"}))
        with patch.object(releases35, "compare_image") as network:
            kept, _, info = monitor.poll(self.ops, watches, state, self.now, {}, status={"docker": {"error": "Gap"}})
            self.assertIn("fehlt", info["partial"])
            self.assertEqual(kept, state)
            self.ops.put("ntfy35.images.alt", dict(at=self.now, rows=[image("a", "new")], containers={"a": "running"}))
            kept, _, info = monitor.poll(self.ops, watches + [dict(watches[0], id="alt")], state, self.now, {})
            self.assertIn("widersprüchlich", info["partial"])
            self.assertEqual(kept, state)
            self.assertEqual(info["retry_after"], 60)
            network.assert_not_called()

    def test_cooldown_shared_with_manual_checks_even_after_controller_restart(self):
        self.save()
        data = dict(images=[image("a"), image("b", "test")], containers={"a": "running", "b": "paused"})
        with patch.object(ntfy_host35, "poll", return_value=({}, [], data)), patch.object(
                releases35, "compare_image", side_effect=releases35.ReleaseError("Pause", 360)) as compare:
            ctx = dict(ops=self.ops)
            ntfy35.tick(ctx)
            ntfy35.tick(ctx)
            self.assertEqual(ntfy35.runtime(self.ops)["cooldown"]["docker.io"], self.now + 360)
            self.now += 3
            ntfy35.tick(ctx)
            self.assertEqual(compare.call_count, 1)
            self.assertEqual(ntfy35.snapshot(self.ops)["queue"], [])

class LocalImages38(unittest.TestCase):
    def test_compose_build_with_self_digest_remains_local(self):
        from test_ntfy_host35 import A, IMAGE, inspect
        for separator in ("-", "_"):
            generated = "hydra" + separator + "hydra-server"
            manifests = json.dumps([generated + "@" + CONFIG])
            output = (A, inspect().replace(IMAGE, CONFIG).replace("test/image:stable", generated + ":latest"),
                      "\t".join((CONFIG, "linux", "amd64", "", manifests, '"hydra"', '"hydra-server"')))
            with self.subTest(separator=separator), patch.object(monitor, "_query", side_effect=AssertionError):
                host = ntfy_host35.Observer({"ntfy35": {}})
                with patch.object(host, "run", side_effect=output) as commands:
                    data = host.docker(0, 100)
                self.assertFalse(data["images_unavailable"])
                self.assertEqual(data["images"], [])
                self.assertEqual(set(data["local_ids"]), {"server"})
                self.assertNotIn("hydra", json.dumps(data))
                template = commands.call_args.args[0][4]
                self.assertEqual(template.count("com.docker.compose."), 2)
                self.assertIn("com.docker.compose.project", template)
                self.assertIn("com.docker.compose.service", template)
                self.assertNotIn(".Config.Env", template)
                _, events, info = monitor.step(data["images"], {"server": "running"}, {}, 100, {},
                                               local_ids=data["local_ids"])
                self.assertFalse(events)
                self.assertIn("Lokale Image-ID", info["inventory"][0]["detail"])

    def test_build_labels_only_exclude_matching_implicit_name(self):
        manifests = json.dumps(["site-app@" + CONFIG, "ghcr.io/a/site-app@" + CONFIG, "busybox@" + CONFIG])
        prefix = "\t".join((CONFIG, "linux", "amd64", "", manifests))
        for suffix in ("", '\t""\t""', '\t"site"\t""', '\t""\t"app"', "\tsite\tother", "\tsite\tapp"):
            with self.subTest(suffix=suffix):
                host = ntfy_host35.Observer({"ntfy35": {}}, run=lambda *_: prefix + suffix)
                refs = {"generated": (CONFIG, "site-app"), "hub": (CONFIG, "docker.io/library/site-app:latest"),
                        "explicit": (CONFIG, "ghcr.io/a/site-app:stable"), "other": (CONFIG, "busybox")}
                expected = set(refs) - ({"generated"} if suffix == "\tsite\tapp" else set())
                for _ in range(2):
                    self.assertEqual({row["name"] for row in host._images(refs)}, expected)

    def test_scoped_host_permission_is_a_comparison_only(self):
        agent = ntfy_host35.Observer({"ntfy35":{"compare_refs":{"front":"docker.io/library/nginx:alpine"}}},
              run=lambda *a:CONFIG + "\tlinux\tamd64\t\t[]")
        self.assertFalse(agent._images({"front":(CONFIG, "nginx:latest")}))
        self.assertFalse(agent._images({"other":(CONFIG, "nginx:alpine")}))
        rows=agent._images({"front":(CONFIG, "nginx:alpine")})
        self.assertTrue(rows[0]["compare_only"])
        self.assertFalse(rows[0]["digests"])
        self.assertEqual(len(monitor.plan(rows)["installed"]),1)
        self.assertFalse(monitor.plan([dict(rows[0],compare_only=False)])["installed"])
        for ident in (CONFIG,INDEX,CHILD):
            self.assertFalse(monitor._differs(dict(rows[0],id=ident),dict(config_id=CONFIG,digest=INDEX,platform_digest=CHILD)))
        self.assertIn("ohne Herkunftsbeleg",monitor.step(rows,{"front":"running"},{},100,{},True)[2]["inventory"][0]["detail"])

    def test_local_replacement_never_queries_registry(self):
        with patch.object(monitor,'_query',side_effect=AssertionError):
            a,_,info=monitor.step([],{"builder":"running"},{},100,{},local_ids={"builder":"1"*64})
            self.assertEqual(info["inventory"][0]["last"],100)
            b,events,_=monitor.step([],{"builder":"running"},a,200,{},local_ids={"builder":"2"*64})
            self.assertEqual(len(events),1)
            self.assertIn("builder",events[0]["message"])
            self.assertFalse(monitor.step([],{"builder":"running"},b,300,{},local_ids={"builder":"2"*64})[1])
