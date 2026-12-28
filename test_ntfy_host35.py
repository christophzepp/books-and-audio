"""No Docker daemon, systemd, media mounts, secrets, registry or other network connection."""
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock

import host22
import ntfy_host35 as n
import tdarr_notice39 as t


A = "a" * 64
B = "b" * 64
IMAGE = "sha256:" + "c" * 64
REPO = "sha256:" + "d" * 64
NOW = 1777777700


def docker(status="running", health="healthy", ident=A, count=0, code=0,
           oom=False, persistent=True, target="test/server", **kwargs):
    return dict(id=ident, status=status, health=health, restarts=count, exit=code, oom=oom,
                persistent=persistent, target=target, **kwargs)


def inspect(**extra):
    row = docker(**extra)
    return "\t".join((row["id"], "/server", row["status"], row["health"], str(row["restarts"]),
                      str(row["exit"]), str(row["oom"]).lower(), "always", "test", "server", "false",
                      IMAGE, "test/image:stable")) + "\n"


def response(name, data, stamp=NOW):
    return dict(state="ready", key=name, stamp=stamp, data=data)


class Sample(unittest.TestCase):
    def setUp(self):
        self.prev, self.options, self.time = {}, {}, NOW

    def scan(self, key, data):
        before = json.dumps(self.prev, sort_keys=True)
        host = Mock(return_value=response(key, data, self.time))
        updated, events, self.details = n.poll(host, key, self.options, self.prev)
        expected = {"op": "ntfy35", "key": key}
        if key in n.TIMED:
            expected["since"] = self.prev.get("since", 0)
        host.assert_called_once_with(expected)
        self.assertEqual(before, json.dumps(self.prev, sort_keys=True))
        self.prev = json.loads(json.dumps(updated))
        self.time += 60
        for event in events:
            self.assertEqual(set(event), {"id", "title", "kind", "message", "priority"})
            self.assertEqual(len(event["id"]), 64)
        self.assertEqual(len(events), len(set(event["id"] for event in events)))
        return events

    def d(self, row, events=None, services=None, errors=None):
        data = dict(rows={"server": row} if row else {}, services=services or {}, errors=errors or [],
                    pending=False, events=events or [], gap=False)
        return self.scan("docker", data)

    def test_bad_reply_pending_and_stale(self):
        old = {"since": NOW}
        for data in ({}, {"state": "error"}, {"state": "disabled"}, response("other", {}),
                     response("docker", {}, NOW - 1), response("docker", {"rows": "secret"})):
            with self.assertRaisesRegex(ValueError, "^Hostprüfung"):
                n.poll(lambda req: data, "docker", {}, old)
        state, events, details = n.poll(lambda req: {"state": "pending"}, "docker", {}, old)
        self.assertEqual(state, old)
        self.assertEqual(events, [])
        self.assertTrue(details["pending"])

    def test_no_recovery_storm_and_no_recovery_on_starting(self):
        self.assertFalse(self.d(docker(health="starting")))
        self.assertFalse(self.d(docker()))
        event, = self.d(docker(health="unhealthy"))
        self.assertEqual(event["kind"], "problem")
        for _ in range(50):
            self.assertFalse(self.d(docker(health="unhealthy")))
        self.assertFalse(self.d(docker(health="starting")))
        recovered, = self.d(docker())
        self.assertEqual(recovered["kind"], "recovery")
        self.assertFalse(self.d(docker()))
        again, = self.d(docker(health="unhealthy"))
        self.assertNotEqual(again["id"], event["id"])
        explicit, = self.d(docker(health=""))
        self.assertIn("kein Docker-Healthcheck", explicit["message"])

    def test_down_to_unhealthy_has_one_alert_one_recovery(self):
        self.assertEqual(len(self.d(docker("exited", code=1))), 1)
        self.assertFalse(self.d(docker(health="unhealthy")))
        self.assertFalse(self.d(docker(health="starting")))
        self.assertEqual(self.d(docker())[0]["kind"], "recovery")

    def test_oom_restart_health_and_events_are_one_notification(self):
        self.d(docker())
        observed = [[1, A, "server", "oom", 0], [2, A, "server", "die", 137],
                    [3, A, "server", "restart", 0]]
        state = docker("restarting", code=137, count=1, oom=True)
        failure, = self.d(state, observed)
        self.assertIn("OOM", failure["message"])
        self.assertIn("Neustart", failure["message"])
        self.assertFalse(self.d(state))
        self.assertEqual(self.d(docker(count=1))[0]["kind"], "recovery")
        self.assertFalse(self.d(docker(count=1)))

    def test_recreation_will_not_replay_removed_instance(self):
        self.d(docker(count=17))
        fail = [1, A, "server", "die", 1]
        self.assertFalse(self.d(docker(ident=B), [fail]))
        self.assertFalse(self.d(docker(ident=B)))
        self.assertEqual(len(self.d(docker(ident=B, count=1))), 1)

    def test_compose_missing_confirmed_then_recovered_only_once(self):
        config = {"test/server": "server"}
        self.assertFalse(self.d(None, services=config))
        self.assertEqual(len(self.d(None, services=config)), 1)
        self.assertFalse(self.d(None, services=config))
        self.assertFalse(self.d(docker(health="starting"), services=config))
        self.assertEqual(self.d(docker(), services=config)[0]["kind"], "recovery")
        self.assertFalse(self.d(None, services=config))
        self.assertFalse(self.d(docker(ident=B), services=config))

    def test_compose_project_key_carries_over_without_explicit_name(self):
        config = {"test/server": ""}
        self.d(None, services=config)
        self.assertEqual(len(self.d(None, services=config)), 1)
        event, = self.d(docker(), services=config)
        self.assertEqual(event["kind"], "recovery")

    def test_missing_old_standalone(self):
        self.d(docker(target=""))
        self.assertFalse(self.d(None))
        self.assertEqual(len(self.d(None)), 1)
        self.assertFalse(self.d(None))
        self.assertEqual(self.d(docker(ident=B, target=""))[0]["kind"], "recovery")

    def test_removed_after_crash_is_not_also_missing(self):
        self.d(docker())
        self.assertEqual(len(self.d(None, [[1, A, "server", "die", 2]])), 1)
        self.assertFalse(self.d(None))
        self.assertEqual(self.d(docker(ident=B))[0]["kind"], "recovery")

    def test_compose_service_deliberately_unlisted_does_not_stay_missing(self):
        self.d(docker(), services={"test/server": "server"})
        self.assertFalse(self.d(None))
        self.assertFalse(self.d(None))
        self.assertFalse(self.prev["containers"])

    def test_oneoff_success_and_failure(self):
        self.assertFalse(self.d(docker("exited", persistent=False, target="")))
        self.assertFalse(self.d(None))
        self.assertFalse(self.d(None))
        broken = docker("exited", code=2, persistent=False, target="")
        self.assertEqual(len(self.d(broken)), 1)
        self.assertFalse(self.d(broken))
        self.assertFalse(self.d(None))
        self.assertFalse(self.d(None))

    def test_paused_during_backup(self):
        self.d(docker())
        self.assertFalse(self.d(docker(status="paused", planned=True)))
        self.assertFalse(self.d(docker(planned=True, health="starting")))
        self.assertFalse(self.d(docker()))
        self.assertTrue(self.d(docker(count=1, planned=True)))
        self.assertTrue(self.d(docker(count=1, oom=True, planned=True)))

    def test_scheduled_termination_event_does_not_replay_after_resume(self):
        self.d(docker())
        self.assertFalse(self.d(docker(planned=True, status="exited", code=143)))
        self.assertFalse(self.d(docker(), [[1, A, "server", "die", 143]]))
        self.assertFalse(self.d(docker()))

    def test_unready_after_maintenance(self):
        self.d(docker(planned=True, deadline=NOW + 90))
        self.assertFalse(self.d(docker(health="starting")))
        self.assertEqual(len(self.d(docker(health="starting"))), 1)
        self.assertFalse(self.d(docker(health="starting")))
        self.assertEqual(self.d(docker())[0]["kind"], "recovery")

    def test_tdarr_only_filters_clean_stops_even_across_poll_boundaries(self):
        planned = docker(status="exited", planned=True, tdarr=True, deadline=NOW + 300)
        self.assertFalse(self.d(docker()))
        self.assertFalse(self.d(planned))
        self.assertFalse(self.d(docker(health="starting", planned=True, tdarr=True, deadline=NOW + 210)))
        self.assertFalse(self.d(docker()))
        self.assertFalse(self.d(planned))
        self.assertIn("Exitcode 1", self.d(docker(), [[1, A, "server", "die", 1]])[0]["message"])
        self.assertFalse(self.d(planned))
        self.assertIn("OOM", self.d(planned, [[2, A, "server", "oom", 0]])[0]["message"])
        self.assertIn("Neustart", self.d(planned, [[3, A, "server", "restart", 0]])[0]["message"])
        self.assertIn("Neustart", self.d(dict(planned, restarts=1))[0]["message"])

    def test_tdarr_hung_startup_or_exit_is_reported_once_if_receipt_is_lost(self):
        for state in (docker(status="exited"), docker(health="starting")):
            self.assertFalse(self.d(dict(state, planned=True, tdarr=True, deadline=self.time + 300)))
            self.assertEqual(self.d(state)[0]["kind"], "problem")
            self.assertFalse(self.d(state))
            self.assertEqual(self.d(docker())[0]["kind"], "recovery")

    def test_filters_by_compose_id_and_name(self):
        self.options.update(include=["other/service"])
        self.assertFalse(self.d(docker(health="unhealthy")))
        self.options.update(include=["test/server"], exclude=["server"])
        self.assertFalse(self.d(docker(health="unhealthy")))
        self.options.update(exclude=[])
        self.assertTrue(self.d(docker(health="unhealthy")))

    def test_disk(self):
        self.options.update(minimum=20)
        self.assertFalse(self.scan("disk", dict(free=20, total=100)))
        self.assertEqual(self.scan("disk", dict(free=19, total=100))[0]["priority"], 5)
        self.assertFalse(self.scan("disk", dict(free=18, total=100)))
        self.assertEqual(self.scan("disk", dict(free=35, total=100))[0]["kind"], "recovery")

    def test_service_fail_stopped_and_oneshot(self):
        def step(state, muted=None):
            return self.scan("systemd", dict(units={"demo.service": state}, muted=muted or []))
        self.assertFalse(step("idle"))
        self.assertFalse(step("running"))
        self.assertEqual(len(step("failed")), 1)
        self.assertFalse(step("failed"))
        self.assertFalse(step("idle"))
        self.assertFalse(step("starting"))
        self.assertEqual(step("running")[0]["kind"], "recovery")
        self.assertFalse(step("failed", ["demo.service"]))
        self.assertFalse(step("running"))

    def test_debian(self):
        self.options.update(exclude=["other"])
        data = dict(versions={"other": "1.1", "demo": "2.0"}, reboot=True)
        self.assertEqual({e["kind"] for e in self.scan("debian", data)}, {"problem", "update"})
        self.assertFalse(self.scan("debian", data))
        self.assertEqual(self.scan("debian", dict(data, reboot=False))[0]["kind"], "recovery")

    def test_nextcloud(self):
        data = dict(versions={"demo": "2.0"}, installed={"demo": "1.0", "extra": "2.0"})
        self.assertEqual(self.scan("nextcloud", data)[0]["kind"], "update")
        self.assertEqual(self.details["available"], ["demo", "extra"])
        self.assertFalse(self.scan("nextcloud", data))
        self.assertEqual(len(self.scan("nextcloud", dict(data, versions={"demo": "3.0"}))), 1)

    def test_journal_error_does_not_hide_mount_or_advance_cursor(self):
        self.prev = {"since": NOW - 60}
        data = dict(mounts={"pool": "missing"}, journal_error=True, usb=0, critical=0, gap=False)
        self.assertEqual(len(self.scan("storage", data)), 2)
        self.assertEqual(self.prev["since"], NOW - 60)
        self.assertFalse(self.scan("storage", data))
        events = self.scan("storage", dict(data, mounts={"pool": "ok"}, journal_error=False))
        self.assertEqual([x["kind"] for x in events], ["recovery", "recovery"])

    def test_kernel_warning_throttling_and_escalation(self):
        data = dict(mounts={}, critical=0, usb=1, gap=False)
        self.assertEqual(len(self.scan("storage", data)), 1)
        self.assertFalse(self.scan("storage", data))
        self.assertEqual(self.scan("storage", dict(data, critical=1))[0]["priority"], 5)
        self.assertFalse(self.scan("storage", dict(data, critical=2)))


class LocalAgent(unittest.TestCase):
    def setUp(self):
        self.cfg = {"ntfy35": {"enabled": list(n.KEYS)}}
        self.run = Mock()
        self.agent = n.Observer(self.cfg, run=self.run)
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)

    def test_denied_extra_arguments_invalid_cursors_and_disabled_default(self):
        cfg = host22.Bridge({}, self.root / "host")
        self.assertIsNone(cfg.observer)
        self.assertEqual(cfg.dispatch(dict(op="ntfy35", key="disk")), {"state": "disabled"})
        self.agent.cfg["enabled"] = ["docker"]
        for req in (dict(key="disk"), dict(key="__class__"), dict(key="docker", args=["anything"]),
                    dict(key="docker", since="42"), dict(key="docker", since=-1), dict(key="docker", since=True)):
            self.assertIn(self.agent.request(req)["state"], ("disabled", "error"))
        self.run.assert_not_called()

    def test_host_gate_nonblocking_single_worker_and_service_replay(self):
        cfg = host22.Bridge(self.cfg, self.root / "host")
        req = {"op": "ntfy35", "key": "debian"}
        hold = threading.Event()
        self.addCleanup(hold.set)
        def blocked(*_):
            hold.wait(1)
            return {"versions": {}, "reboot": False}
        with patch.object(cfg.observer, "debian", side_effect=blocked) as probe:
            before = time.monotonic()
            for _ in range(10):
                self.assertEqual(cfg.dispatch(req)["state"], "pending")
            self.assertLess(time.monotonic() - before, 0.3)
            hold.set()
            for _ in range(60):
                if cfg.dispatch(req)["state"] == "ready":
                    break
                time.sleep(0.005)
            self.assertEqual(cfg.dispatch(req)["state"], "ready")
            probe.assert_called_once()

    def test_overlapping_watch_cursors_and_memory_bound(self):
        with patch.object(self.agent, "docker", side_effect=lambda since, now: {"cursor": since}):
            for value in range(10):
                self.agent._collect("docker", {"since": value})
        self.assertEqual(len(self.agent.ready["docker"]), 4)
        for value in (8, 9):
            reply = self.agent.request(dict(op="ntfy35", key="docker", since=value))
            self.assertEqual(reply["data"]["cursor"], value)

    def test_failure_does_not_expose_data(self):
        self.run.side_effect = ValueError("unapproved raw payload")
        task = {"since": 0}
        self.agent._collect("nextcloud", task)
        self.assertEqual(task["result"], {"state": "error"})

    def test_no_occ_during_planned_maintenance(self):
        task = {"since": 0}
        with patch.object(self.agent, "_planned_stop", return_value=True):
            self.agent._collect("nextcloud", task)
        self.run.assert_not_called()
        old = {"versions": {"demo": "2.0"}}
        new, events, details = n.poll(lambda req: task["result"], "nextcloud", {}, old)
        self.assertEqual(new, old)
        self.assertTrue(details["pending"] and details["deferred"])
        self.assertFalse(events)

    def test_nextcloud_is_read_only(self):
        self.run.side_effect = ['{"enabled":{"demo":"1.0"},"disabled":{"other":null}}',
                                "demo new version available: 2.0\n"]
        self.assertEqual(self.agent.nextcloud(0, NOW),
                         {"installed": {"demo": "1.0", "other": ""}, "versions": {"demo": "2.0"}})
        calls = [c.args[0] for c in self.run.call_args_list]
        self.assertEqual(calls[0][:7], ["docker", "exec", "--user", "www-data", "nextcloud", "php", "occ"])
        self.assertEqual(calls[0][7:9], ["app:list", "--output=json"])
        self.assertEqual(calls[1][7:9], ["app:update", "--showonly"])
        self.agent.cfg["nextcloud_container"] = "--user"
        with self.assertRaises(ValueError):
            self.agent.nextcloud(0, NOW)
        self.assertEqual(self.run.call_count, 2)

    def test_nextcloud_disabled_shipped_and_installed_versions(self):
        self.run.side_effect = [
            '{"enabled":{},"disabled":{"demo":"2.0.0 (installed 1.13.1)","other":"8.0.0 (installed 5.0.0-dev.0)"}}',
            "demo new version available: 2.1.0\n",
        ]
        self.assertEqual(self.agent.nextcloud(0, NOW), {
            "installed": {"demo": "1.13.1", "other": "5.0.0-dev.0"}, "versions": {"demo": "2.1.0"}})
        for version in ("1 (installed )", "1 (installed 2) extra", "1 (installed 2", "bad data (installed 2)"):
            self.run.side_effect = ['{"enabled":{},"disabled":{"demo":"' + version + '"}}']
            with self.assertRaises(ValueError):
                self.agent.nextcloud(0, NOW)

    def test_unknown_app_update_or_unexpected_output_rejected(self):
        for text in ("Internal error. Please check logs.", "missing new version available: 2.0"):
            self.run.side_effect = ['{"enabled":{"demo":"1.0"},"disabled":[]}', text]
            with self.assertRaises(ValueError):
                self.agent.nextcloud(0, NOW)

    def test_debian_does_not_update_package_lists(self):
        self.run.return_value = "Listing...\nlib-one/stable 1:6.1+10 amd64 [upgradable from: 6.0]\n"
        with patch.object(Path, "exists", return_value=True):
            self.assertEqual(self.agent.debian(0, NOW), {"versions": {"lib-one": "1:6.1+10"}, "reboot": True})
        self.run.assert_called_once_with(["apt", "list", "--upgradable"], 12)

    def test_fake_kernel_and_mount_without_data_read(self):
        def log(stamp, message):
            return json.dumps({"__REALTIME_TIMESTAMP": str(stamp * 1000000), "MESSAGE": message})
        self.run.return_value = "\n".join([log(NOW - 1, "USB disconnect"), log(NOW, "USB disconnect"),
                                           log(NOW - 1, "I/O error confidential"), log(NOW - 2, "other")])
        self.agent.cfg["mounts"] = {"test": {"path": "/test", "fstype": "ext4", "mode": "rw"}}
        with patch.object(n, "mount_table", return_value={"/test": ("4:5", "ext4", {"ro"})}):
            data = self.agent.storage(NOW - 60, NOW)
        self.assertEqual(data, dict(mounts={"test": "mode"}, usb=1, critical=1, gap=False))
        self.assertNotIn("confidential", str(data))
        args = self.run.call_args.args[0]
        self.assertIn("--since=@" + str(NOW - 60), args)

    def test_check_mount_failure_modes(self):
        spec = dict(path="/test", fstype="ext4", uuid="0000-0000")
        self.assertEqual(n.check_mount(spec, {}), "missing")
        self.assertEqual(n.check_mount(spec, {"/test": ("1:1", "other", {"ro"})}), "filesystem")
        with patch.object(Path, "stat", side_effect=FileNotFoundError):
            self.assertEqual(n.check_mount(spec, {"/test": ("1:1", "ext4", {"rw"})}), "uuid")

    def test_complete_reconciliation_events_and_filtered_images(self):
        self.run.side_effect = [
            f"{(NOW-1)*10**9}\t{A}\tserver\toom\t\n{NOW*10**9}\t{A}\tserver\tdie\t137\n",
            A, inspect(health="unhealthy"), inspect(),
            f'{IMAGE}\tlinux\tarm64\tv8\t["test/image@{REPO}","private.invalid/test/image@{REPO}"]']
        data = self.agent.docker(NOW - 60, NOW)
        self.assertEqual(data["rows"]["server"], docker())
        self.assertEqual(len(data["events"]), 1)
        self.assertEqual(data["events"][0][3], "oom")
        self.assertEqual(data["images"], [dict(name="server", image="docker.io/test/image:stable",
                         target="docker.io/test/image", tag="stable", variant="v8", digests=[REPO], os="linux",
                         architecture="arm64", id=IMAGE)])
        self.assertNotIn("private.invalid", str(data))
        for call in self.run.call_args_list:
            self.assertNotIn(".Config.Env", str(call.args))
            self.assertNotIn(".State.Health.Log", str(call.args))

    def test_registry_rejections_and_implicit_library(self):
        self.assertEqual(n.public_image("busybox"), ("docker.io/library/busybox", "latest", ""))
        self.assertEqual(n.public_image("docker.io/test:2"), ("docker.io/library/test", "2", ""))
        self.assertEqual(n.public_image("ghcr.io/a/b@" + IMAGE), ("ghcr.io/a/b", "", IMAGE))
        for ref in (IMAGE, "host.invalid/test/p:tag", "local/unverified:2", "team/app:local", "foo:abc xyz",
                    "foo:token@bad", "../name", "localhost:1234/app"):
            self.assertIsNone(n.public_image(ref))
        self.run.return_value = f"{IMAGE}\tlinux\tamd64\t\t[]"
        self.assertEqual(self.agent._images({"app": (IMAGE, "busybox:1")}), [])
        self.assertEqual(self.agent._images({"app": (IMAGE, "busybox:1")}), [])
        self.run.assert_called_once()

    def test_232_container_inventory_through_host_wire_limit(self):
        names = [f"example-{index:03d}-" + "x" * 30 for index in range(232)]
        ids = {name: f"{i:064x}" for i, name in enumerate(names)}
        self.agent.cfg["services"] = {name + "/web": name for name in names}
        containers, images = [], []
        digests = [f"sha256:{i:064x}" for i in range(6)]
        for i, (name, ident) in enumerate(ids.items()):
            repo = "ghcr.io/test/" + name
            ref = repo + ":stable" + ("@" + digests[-1] if i == 0 else "")
            installed = f"sha256:{i + 1000:064x}"  # distinct classic config IDs
            containers.append("\t".join((ident, "/" + name, "running", "healthy" if i % 2 else "",
                                         "0", "0", "false", "always", name, "web", "False", installed, ref)))
            images.append("\t".join((installed, "linux", "amd64", "",
                                     json.dumps([repo + "@" + digest for digest in digests]))))
        self.run.side_effect = ["\n".join(items) + "\n" for items in (ids.values(), containers, images)]
        task = {"since": 0}
        self.agent._collect("docker", task)
        wire = json.dumps(task["result"], allow_nan=False).encode() + b"\n"
        self.assertLess(len(wire), 260000)
        incoming = io.BytesIO(wire)
        new, events, details = n.poll(lambda req: json.loads(incoming.readline(262144)), "docker", {}, {})
        self.assertEqual(len(new["containers"]), 232)
        self.assertFalse(events)
        self.assertEqual(len(details["images"]), 232)
        self.assertFalse(details["images_unavailable"])
        self.assertEqual(details["images"][0]["digests"][0], digests[-1])
        self.assertTrue(all(len(item["digests"]) == 2 for item in details["images"]))
        self.assertEqual(self.run.call_count, 3)
        self.assertEqual(self.run.call_args_list[1].args[0][5], n.INSPECT)
        self.assertEqual(self.run.call_args_list[2].args[0][4], n.IMAGE)

    def test_templates_match_typed_docker_structs(self):
        self.assertTrue(n.INSPECT.startswith("{{.ID}}\t{{.Name}}"))
        self.assertIn("{{with .State.Health}}{{.Status}}{{end}}", n.INSPECT)
        self.assertTrue(n.IMAGE.startswith("{{.ID}}\t{{.Os}}\t{{.Architecture}}\t{{.Variant}}"))
        self.assertIn("{{.TimeNano}}\t{{.Actor.ID}}", n.EVENTS)
        self.assertIn('{{index .Actor.Attributes "exitCode"}}', n.EVENTS)

    def test_compose_cache_skips_profiles_and_scaled_down(self):
        self.agent.root = self.root
        folder = self.root / "example"
        folder.mkdir()
        (folder / "compose.yaml").touch()
        self.assertEqual(self.agent._expected(), ({}, [], False))
        self.run.assert_not_called()
        self.agent.cfg["discover_compose"] = True
        self.run.return_value = json.dumps({"name": "example", "services": {
            "web": {"container_name": "demo", "environment": {"private": "do not persist"}},
            "optional": {"profiles": ["test"]}, "stopped": {"deploy": {"replicas": 0}}, "test": {"scale": 0}}})
        for _ in range(3):
            self.assertEqual(self.agent._expected(), ({"example/web": "demo"}, [], False))
        self.assertNotIn("do not persist", str(self.agent.compose))
        self.run.assert_called_once()
        (folder / ".env").touch()
        self.run.side_effect = TimeoutError
        self.assertEqual(self.agent._expected(), ({}, ["example"], False))

    def test_limited_receipts_and_expired_stops(self):
        doc = {"kind": "backup", "started": NOW - 60, "deadline": NOW + 60,
               "containers": [{"id": A, "target": "test/server", "cold_copy": True}], "result": "running"}
        self.agent.cfg["maintenance_receipts"] = ["/example"]
        with patch.object(n, "protected_json", return_value=doc), patch.object(n, "owner_alive", return_value=True):
            leases = self.agent._pauses(NOW)
            self.assertTrue(n.planned(docker(status="exited", code=143), leases[A]))
            self.assertFalse(n.planned(docker(status="exited", code=137), leases[A]))
            self.assertFalse(n.planned(docker(oom=True), leases[A]))
            self.assertFalse(n.planned(docker(status="restarting"), leases[A]))
            self.assertFalse(n.planned(docker(target="other/server"), leases[A]))
            self.assertFalse(self.agent._pauses(NOW+90))
            doc.update(result="success", finished=NOW)
            self.assertTrue(n.planned(docker(), self.agent._pauses(NOW+1)[A]))
            self.assertFalse(n.planned(docker(status="paused"), self.agent._pauses(NOW+1)[A]))
            self.assertFalse(self.agent._pauses(NOW+91))
        with patch.object(n, "protected_json", return_value=doc), patch.object(n, "owner_alive", return_value=False):
            doc.update(result="running")
            self.assertFalse(self.agent._pauses(NOW))

    def test_matching_unit_invocation_only(self):
        doc = {"kind": "snapraid", "started": NOW - 10, "deadline": NOW + 90,
               "confirmed": True, "invocation": "f" * 32, "unit": "demo.service"}
        unit = json.dumps([dict(unit="demo.service", active="failed", sub="failed")])
        with patch.object(self.agent, "_receipts", return_value=[doc]):
            self.run.side_effect = [unit, doc["invocation"], unit, "e" * 32]
            self.assertEqual(self.agent.systemd(0, NOW)["muted"], ["demo.service"])
            self.assertFalse(self.agent.systemd(0, NOW)["muted"])

    def test_active_oneshot_not_enrolled_as_daemon(self):
        self.run.side_effect = [json.dumps([dict(unit="test.service", active="active", sub="running")]),
                                "Id=test.service\nType=oneshot\n"]
        self.assertEqual(self.agent.systemd(0, NOW)["units"]["test.service"], "idle")

    def test_pause_ledger_and_container_identity(self):
        bridge = host22.Bridge(self.cfg, self.root / "host")
        before = (A, "running")
        after = (A, "paused")
        with patch.object(host22, "container", side_effect=[before, after, after, before]), patch.object(host22, "call"):
            self.assertEqual(bridge.docker(dict(target="test/server", action="pause"), 30), "done")
            self.assertIn(A, bridge.paused_targets())
            self.assertNotIn(B, bridge.paused_targets())
            self.assertEqual(bridge.docker(dict(target="test/server", action="resume"), 30), "done")
            self.assertFalse(bridge.paused_targets())

    def test_app_handoff(self):
        apps = SimpleNamespace(host_snapshot=Mock(return_value={"safe": True}), poll=Mock(return_value=({}, [], {})))
        self.agent.cfg["sabnzbd"] = {"container": "demo"}
        task = {"since": 0}
        with patch.dict(sys.modules, {"ntfy_apps35": apps}):
            self.agent._collect("sabnzbd", task)
            state, events, details = n.poll(lambda req: task["result"], "sabnzbd", {}, {})
        self.assertTrue(state["since"])
        apps.host_snapshot.assert_called_once_with("sabnzbd", self.agent.cfg["sabnzbd"], 0, state["since"], self.run)
        apps.poll.assert_called_once_with("sabnzbd", {}, {}, {"safe": True})

    def test_limited_local_executor(self):
        # A local test process creates harmless output, no host utility or server involved.
        self.assertEqual(n.bounded([sys.executable, "-c", "print('ok')"]), "ok\n")
        with self.assertRaises(TimeoutError):
            n.bounded([sys.executable, "-c", "import time; time.sleep(2)"], 0.02)


class TdarrReceipts(unittest.TestCase):
    request = "11111111-2222-4333-8444-555555555555"

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.path = self.root / t._DIR / "sonarr.json"
        self.sec = NOW
        self.old = self.stamp(-60)
        self.new = self.stamp(5)
        self.stop = self.stamp(3)
        self.row = docker("exited", health="", started=self.old, finished=self.stop)
        self.ticks = Mock(return_value=111)
        clock = SimpleNamespace(time_ns=lambda: self.sec * 10**9)
        for obj, key, value in ((t, "_RUN", str(self.root)), (t, "_ROOT", os.geteuid()),
                                (t, "_ticks", self.ticks), (t, "time", clock), (os, "getpid", lambda: 4123)):
            patcher = patch.object(obj, key, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    @staticmethod
    def stamp(offset):
        return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(NOW + offset)) + ".123456789Z"

    def begin(self, app="sonarr", deadline=NOW + 1800):
        self.assertTrue(t.begin(app, A, self.old, self.request, deadline))
        self.sec += 4

    def test_target_identity_owner_and_evidence(self):
        for name in sorted(t.APPS):
            self.sec = NOW
            self.begin(name)
            self.assertEqual(t.planned(name, self.row), NOW + 300)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o644)
        self.assertEqual(self.path.parent.stat().st_mode & 0o777, 0o755)
        self.assertIsNone(t.planned("sabnzbd", self.row))
        for change in (dict(id=B), dict(oom=True), dict(exit=143), dict(exit=137), dict(exit=1),
                       dict(started=self.new), dict(finished=self.old), dict(finished=self.new),
                       dict(status="dead"), dict(status="restarting"), dict(status="paused"),
                       dict(status="running", health="unhealthy"), dict(status="running", health="starting")):
            self.assertIsNone(t.planned("sonarr", dict(self.row, **change)))
        self.ticks.return_value = 112
        self.assertIsNone(t.planned("sonarr", self.row))
        self.ticks.side_effect = FileNotFoundError
        self.assertIsNone(t.planned("sonarr", self.row))

    def test_resume_bound_to_new_run_and_hard_deadline(self):
        self.begin(deadline=NOW + 25)
        self.sec += 3
        starting = docker(health="starting", started=self.new)
        self.assertEqual(t.planned("sonarr", starting), NOW + 25)
        self.assertTrue(t.finish("sonarr", self.request, True, resumed_started=self.new))
        self.ticks.side_effect = FileNotFoundError
        self.assertEqual(t.planned("sonarr", starting), NOW + 25)
        self.assertIsNone(t.planned("sonarr", self.row))
        self.assertIsNone(t.planned("sonarr", dict(starting, started=self.stamp(6))))
        self.sec = NOW + 25
        self.assertIsNone(t.planned("sonarr", starting))

    def test_restore_failure_expiry_and_stale_callback(self):
        self.begin()
        self.assertFalse(t.finish("sonarr", self.request.replace("111", "222"), False))
        self.assertEqual(t.planned("sonarr", self.row), NOW + 300)
        self.sec = NOW + 300
        self.assertIsNone(t.planned("sonarr", self.row))
        self.assertTrue(t.finish("sonarr", self.request, False))
        self.assertFalse(self.path.exists())
        self.sec = NOW
        self.begin()
        self.assertFalse(t.finish("sonarr", self.request, True, resumed_started=self.old))
        self.assertIsNone(t.planned("sonarr", self.row))

    def test_unsafe_or_malformed_receipts_are_ignored(self):
        for value in (float("inf"), float("nan"), NOW - 1):
            self.assertFalse(t.begin("sonarr", A, self.old, self.request, value))
        self.assertFalse(t.begin("../other", A, self.old, self.request, NOW + 1))
        self.begin()
        self.path.chmod(0o666)
        self.assertIsNone(t.planned("sonarr", self.row))
        self.path.chmod(0o644)
        alternate = self.root / "other"
        self.path.rename(alternate)
        self.path.symlink_to(alternate)
        self.assertIsNone(t.planned("sonarr", self.row))
        self.path.unlink()
        self.path.write_text("invalid")
        self.path.chmod(0o644)
        self.assertIsNone(t.planned("sonarr", self.row))
        self.path.parent.chmod(0o777)
        self.assertFalse(t.begin("sonarr", A, self.old, self.request, NOW + 15))

    def test_observer_uses_private_inspection_fields_without_expanding_ipc(self):
        self.begin()
        self.sec += 2
        def scan(status, health, started):
            line = inspect(status=status, health=health).replace("/server", "/sonarr").strip()
            reply = line + "\t\t" + started + "\t" + self.stop + "\n"
            run = Mock(side_effect=[A + "\n", reply, reply])
            agent = n.Observer({"ntfy35": {"images": False}}, run=run)
            row = agent.docker(0, self.sec)["rows"]["sonarr"]
            self.assertNotIn("_dates", row)
            self.assertNotIn(started, json.dumps(row))
            return row
        self.assertTrue(scan("exited", "", self.old)["tdarr"])
        self.assertTrue(t.finish("sonarr", self.request, True, resumed_started=self.new))
        self.assertEqual(scan("running", "starting", self.new)["deadline"], self.sec + 90)
        self.assertNotIn("tdarr", scan("running", "healthy", self.new))
        self.assertNotIn("tdarr", scan("exited", "", self.new))
        self.sec += 90
        self.assertNotIn("tdarr", scan("running", "starting", self.new))


if __name__ == "__main__":
    unittest.main()
