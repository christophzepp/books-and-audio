"""Local relay hand-off fixtures. No live ports, credentials, DNS, providers or media."""

import json
import os
import socket
import tempfile
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet

import gpodder_relay
import mcp22
import runtime22
import tracking26 as tracking
from operations22 import Operations
from test_gpodder_relay import BASE, Upstream, action
from test_native_tracking_relay import ExactResolver, NativeSource, native


class TrackingWorker(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.state = self.root / "state"
        self.state.mkdir(mode=0o700)
        self.db = self.state / "relay.sqlite"
        self.control = self.root / "control"
        self.control.mkdir()
        self.now = int(time.time())
        self.ops = Operations(self.root / "automation", Fernet.generate_key(), clock=lambda: self.now)
        self.key = self.root / "pinepods-api.key"
        self.key.write_text("test-only-personal-secret")
        self.key.chmod(0o600)
        self.cfg = {
            "username": "private-user",
            "upstream": "https://private-origin.invalid",
            "baseline": BASE,
            "native_source": {"user_id": 2, "api_key_file": str(self.key), "recovery_ids": []},
        }
        self.write()
        self.profile()
        stack.enter_context(
            patch.dict(
                os.environ,
                BA_TRACKING="1",
                ADMIN_STATE_DIR=str(self.root),
                BA_TRACKING_BIND="172.24.0.7",
                TRACKING_PINE_USER_ID="",
                TRACKING_PROFILE_ORIGIN="",
                TRACKING_DELIVERY_DB=str(self.db),
            )
        )
        stack.enter_context(patch.object(tracking, "ROOT", self.root))
        stack.enter_context(
            patch.object(
                gpodder_relay.requests.sessions.Session, "request", side_effect=AssertionError("network")
            )
        )
        stack.enter_context(patch.object(socket, "getaddrinfo", side_effect=AssertionError("DNS")))
        stack.enter_context(patch.object(socket.socket, "bind", side_effect=AssertionError("listener")))

    def write(self):
        path = self.root / "config.json"
        path.write_text(json.dumps(self.cfg))
        path.chmod(0o600)

    def profile(self, username="private-user"):
        self.view = {
            "profiles": [
                {
                    "active": True,
                    "kind": "pinepods",
                    "settings": {"username": username, "url": self.cfg["upstream"]},
                }
            ]
        }
        (self.control / "connections-public.json").write_text(json.dumps(self.view))

    def list_connections(self):
        return self.view

    def call(self, op="status", **payload):
        return tracking.handle(op, payload, self.ops, self)

    def enable(self):
        status = self.call("preview")
        self.assertTrue(status["ready"], status["reason"])
        self.assertTrue(self.call("enable", confirm=True, token=status["token"])["enabled"])
        return self.ops.get(tracking.POLICY)

    def test_gate_off_requires_explicit_host_consent(self):
        with patch.dict(os.environ, BA_TRACKING="0"):
            self.assertNotIn("tracking26", runtime22.commands())
            self.assertFalse(self.call()["available"])
            with self.assertRaises(ValueError):
                self.call("preview")
            with self.assertRaises(ValueError):
                self.call("enable", confirm=True, token="abc")
        self.assertEqual(runtime22.commands()["tracking26"], ["tracking26.py"])
        self.assertFalse(self.call()["enabled"])
        self.assertFalse(self.db.exists())

    def test_gui_preview_no_db_or_credentials(self):
        result = self.call("preview")
        self.assertTrue(result["initial"])
        self.assertEqual(result["mode"], "native-state")
        self.assertFalse(self.db.exists())
        for marker in ["private-origin", "private-user", "test-only-personal", str(self.root)]:
            self.assertNotIn(marker, json.dumps(result))
        self.assertFalse(self.call()["enabled"])
        with self.assertRaises(ValueError):
            self.call("enable", token=result["token"], confirm=1)
        with self.assertRaises(ValueError):
            self.call("enable", token=result["token"], confirm=True, baseline=0)
        self.assertFalse(self.db.exists())

    def test_only_one_owner_and_gpodder_has_same_guard(self):
        with gpodder_relay.owner(self.state):
            self.assertIn("bereits", self.call("preview")["reason"])
            with (
                self.assertRaises(ValueError),
                patch.object(gpodder_relay, "Relay", side_effect=AssertionError("opened")),
                patch(
                    "sys.argv",
                    [
                        "gpodder_relay.py",
                        "--config",
                        str(self.root / "config.json"),
                        "--state",
                        str(self.state),
                    ],
                ),
            ):
                gpodder_relay.main()
        with (
            tracking._activate(self.ops, self.enable()),
            self.assertRaises(ValueError),
            gpodder_relay.owner(self.state),
        ):
            pass
        with gpodder_relay.owner(self.state):
            pass

    def test_preview_expiry_replay_and_account_rotation(self):
        preview = self.call("preview")
        self.now += 301
        with self.assertRaises(ValueError):
            self.call("enable", token=preview["token"], confirm=True)
        preview = self.call("preview")
        self.key.write_text("rotated")
        with self.assertRaises(ValueError):
            self.call("enable", token=preview["token"], confirm=True)
        accepted = self.enable()
        self.profile("someone-else")
        self.assertFalse(self.call()["ready"])
        with self.assertRaises(ValueError), tracking._activate(self.ops, accepted):
            pass
        self.call("disable", confirm=True)
        self.profile()
        with self.assertRaises(ValueError):
            self.call("enable", token=preview["token"], confirm=True)

    def test_native_first_scan_no_history_then_exactly_one_pending_event(self):
        source = NativeSource([native("2:3:4", completed=True, position=600), native("2:3:5")])
        with tracking._activate(self.ops, self.enable()) as (relay, active):
            relay.native_source.close()
            relay.native_source = source
            relay.resolver = ExactResolver()
            first = relay.actions(None, "", "injected")
            self.assertEqual(first["actions"], [])
            self.assertFalse(self.call()["initial"])
            source.rows[-1] = native("2:3:5", completed=True, position=600)
            changed = relay.actions(first["timestamp"], "", "injected")
            self.assertEqual(len(changed["actions"]), 1)
            self.assertEqual(self.call()["pending_actions"], 1)
        with tracking._activate(self.ops, active) as (restarted, _):
            self.assertEqual(restarted.actions(None, "", "injected"), changed)
            restarted.native_source.close()
            restarted.native_source = source
            restarted.resolver = ExactResolver()
            self.assertEqual(restarted.actions(changed["timestamp"], "", "injected")["actions"], [])
            self.assertEqual(self.call()["acknowledged"], changed["timestamp"])
        self.assertEqual(self.call()["outstanding_events"], 0)

    def test_existing_actions_cursor_and_pending_survive(self):
        self.cfg.pop("native_source")
        self.write()
        self.assertFalse(self.call("preview")["ready"])
        upstream = Upstream()
        upstream.rows = [action()]
        old = gpodder_relay.Relay(self.cfg, self.state, upstream)
        self.assertFalse(self.call("preview")["ready"])
        pending = old.actions(None, "", "injected")
        self.assertEqual(self.call("preview")["pending_actions"], 1)
        with tracking._activate(self.ops, self.enable()) as (relay, _):
            self.assertEqual(relay.actions(None, "", "injected"), pending)
            relay.request = upstream
            upstream.cursor += 5
            self.assertEqual(relay.actions(pending["timestamp"], "", "injected")["actions"], [])
        self.call("disable", confirm=True)
        standalone = gpodder_relay.Relay(self.cfg, self.state, upstream)
        self.assertEqual(standalone.status()["acknowledged"], pending["timestamp"])
        self.assertEqual(standalone.status()["seen"], 1)
        self.cfg["baseline"] += 1
        self.write()
        self.assertFalse(self.call("preview")["ready"])

    def test_archive_recovery_is_never_enabled_in_new_or_blank_state(self):
        self.cfg["native_source"]["recovery_ids"] = ["2:3:4"]
        self.write()
        self.assertIn("Wiederherstellungs", self.call("preview")["reason"])
        self.assertFalse(self.db.exists())
        relay = gpodder_relay.Relay(self.cfg, self.state)
        relay.native_source.close()
        self.assertFalse(self.call("preview")["ready"])

    def test_ledger_disappears_or_replaced_never_reset(self):
        with tracking._activate(self.ops, self.enable()) as (relay, active):
            self.db.rename(self.root / "backup")
            with self.assertRaises(OSError):
                relay.status()
        with self.assertRaises(ValueError), tracking._activate(self.ops, active):
            pass
        self.assertFalse(self.db.exists())
        self.db.touch()
        self.assertFalse(self.call()["ready"])
        self.assertFalse(self.call("disable", confirm=True)["enabled"])

    def test_unsafe_mounts_and_configuration_refused(self):
        self.key.chmod(0o644)
        self.assertFalse(self.call("preview")["ready"])
        self.key.chmod(0o600)
        self.cfg["baseline"] = 0
        self.write()
        self.assertFalse(self.call("preview")["ready"])
        self.cfg["baseline"] = BASE
        self.write()
        self.db.symlink_to(self.key)
        self.assertFalse(self.call("preview")["ready"])
        self.assertEqual(self.key.read_text(), "test-only-personal-secret")

    def test_one_private_bind_address_and_no_public_listener(self):
        for bad in ["0.0.0.0", "203.0.113.1", "www.example.invalid", "::", "169.254.1.1"]:
            with patch.dict(os.environ, BA_TRACKING_BIND=bad), self.assertRaises(ValueError):
                tracking._bind(True)
        with patch.dict(os.environ, BA_TRACKING_BIND=tracking.ALIAS):
            rows = [(None, None, None, None, ("172.24.0.11", 8791))]
            with patch.object(socket, "getaddrinfo", return_value=rows):
                self.assertEqual(tracking._bind(True), "172.24.0.11")
                rows.append((None, None, None, None, ("172.24.0.12", 8791)))
                with self.assertRaises(ValueError):
                    tracking._bind(True)

    def test_supervised_start_stop_healthcheck_remains_local(self):
        policy = self.enable()
        with patch.object(tracking, "Listener") as listener:
            server = listener.return_value

            def stop():
                self.assertTrue(self.call()["running"])
                self.assertTrue(tracking.healthy(self.ops, os.getpid()))
                self.assertFalse(tracking.healthy(self.ops, os.getpid() + 1))
                self.call("disable", confirm=True)

            server.handle_request.side_effect = stop
            tracking._serve(self.ops, policy)
            server.handle_request.assert_called_once_with()
            self.assertEqual(listener.call_args.args[0], ("172.24.0.7", 8791))
        tracking._heartbeat(self.ops, {}, "idle")
        self.assertTrue(tracking.healthy(self.ops, os.getpid()))
        self.assertFalse(self.call()["running"])
        self.now += 66
        self.assertFalse(tracking.healthy(self.ops, os.getpid()))

    def test_reserved_listener_port_for_late_mcp_activation(self):
        for gate, expected in (("0", 8791), ("1", 8794)):
            with (
                self.subTest(gate=gate),
                patch.dict(os.environ, BA_TRACKING=gate),
                patch.object(mcp22, "_server", None),
                patch.object(mcp22, "database"),
                patch.object(mcp22, "catalog", return_value={}),
                patch.object(
                    mcp22,
                    "load",
                    side_effect=lambda _, key, default: (
                        dict(mcp22.DEFAULT, external=True) if key == "mcp" else default
                    ),
                ),
                patch.object(mcp22, "HTTPServer") as server,
                patch.object(mcp22.threading, "Thread"),
            ):
                self.assertEqual(mcp22.state(None, {})["port"], expected)
                mcp22.tick({})
                server.assert_called_once_with(("0.0.0.0", expected), mcp22.Endpoint)
                if gate == "1":
                    self.assertNotEqual(expected, tracking.PORT)
                    self.enable()
                    self.assertEqual(mcp22.state(None, {})["port"], 8794)

    def test_listener_after_internal_hand_off_keeps_ack_and_does_not_run_on_preview(self):
        old = gpodder_relay.Relay(
            self.cfg, self.state, source=NativeSource([native("2:3:4")]), resolver=ExactResolver()
        )
        first = old.actions(None, "", "injected")
        old.native_source.rows = [native("2:3:4", completed=True, position=600)]
        second = old.actions(first["timestamp"], "", "injected")
        self.assertEqual(len(second["actions"]), 1)
        self.cfg["native_source"]["recovery_ids"] = ["2:3:4"]
        self.write()
        before = self.db.read_bytes()
        proposed = self.call("preview")
        self.assertTrue(proposed["ready"])
        self.assertFalse(proposed["initial"])
        self.assertEqual(proposed["pending_actions"], 1)
        self.assertEqual(self.db.read_bytes(), before)
        accepted = self.enable()
        with tracking._activate(self.ops, accepted) as (current, _):
            self.assertEqual(current.actions(None, "", "injected"), second)
            current.native_source.close()
            current.native_source = old.native_source
            current.resolver = old.resolver
            ack = current.actions(second["timestamp"], "", "injected")
            self.assertEqual(ack["actions"], [])
        self.call("disable", confirm=True)
        self.assertEqual(old.actions(ack["timestamp"], "", "injected")["actions"], [])

    def test_cursor_changes_and_competing_takeover_cancel_preview(self):
        self.cfg.pop("native_source")
        self.write()
        upstream = Upstream()
        upstream.rows = [action()]
        old = gpodder_relay.Relay(self.cfg, self.state, upstream)
        pending = old.actions(None, "", "injected")
        token = self.call("preview")["token"]
        with gpodder_relay.owner(self.state), self.assertRaises(ValueError):
            self.call("enable", token=token, confirm=True)
        upstream.cursor += 10
        old.actions(pending["timestamp"], "", "injected")
        with self.assertRaises(ValueError):
            self.call("enable", token=token, confirm=True)
        self.assertFalse(self.call()["enabled"])

    def test_no_recreation_on_missing_database_before_open(self):
        with tracking._activate(self.ops, self.enable()) as (_, active):
            pass

        def disappear(*args, **kwargs):
            self.db.rename(self.root / "backup")
            return gpodder_relay.Relay(*args, **kwargs)

        with (
            patch.object(tracking, "Relay", wraps=gpodder_relay.Relay, side_effect=disappear),
            self.assertRaises(OSError),
            tracking._activate(self.ops, active),
        ):
            pass
        self.assertFalse(self.db.exists())

    def test_health_checks_expect_embedded_heartbeat_only_with_gate(self):
        live = runtime22.commands()
        now = time.time()
        self.ops.put("processes", {"live": list(live), "at": now, "pids": {n: os.getpid() for n in live}})
        for name in runtime22.MODULES:
            self.ops.put("heartbeat." + name, {"pid": os.getpid(), "at": now})
        with (
            patch.object(runtime22, "Operations", return_value=self.ops),
            patch.object(runtime22.subprocess, "run") as run,
        ):
            run.return_value.returncode = 0
            self.assertEqual(runtime22.health(), 1)
            tracking._heartbeat(self.ops, {}, "idle")
            self.assertEqual(runtime22.health(), 0)
            live.pop("tracking26")
            self.ops.put("processes", {"live": list(live), "at": now, "pids": {n: os.getpid() for n in live}})
            with patch.dict(os.environ, BA_TRACKING="0"):
                self.assertEqual(runtime22.health(), 0)
