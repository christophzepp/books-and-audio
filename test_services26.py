"""Authenticated integration, packaging and supervisor contract for optional services."""
import importlib
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from cryptography.fernet import Fernet
import yaml

import operations22
import runtime22
import test_admin_web as web

ROOT = Path(__file__).parent
SERVICES = {
    "tracking26": ("BA_TRACKING", "status"),
    "livetv26": ("BA_LIVETV", "status"),
    "cardcal26": ("BA_CARDCAL26", "state"),
    "dav26": ("BA_DAV26", "status"),
}


class ServiceWeb(unittest.TestCase):
    # Reuse the in-memory HTTP socket fixture, never open real admin endpoints.
    setUp = web.WebTests.setUp
    tearDown = web.WebTests.tearDown
    request = web.WebTests.request
    bootstrap = web.WebTests.bootstrap

    def ops(self):
        self.server.operations = operations22.Operations(self.root / "ops", Fernet.generate_key())
        return self.server.operations

    def test_auth_csrf_origin_methods_and_allowlisted_routes(self):
        ops = self.ops()
        self.request("GET", "/api/session")
        for module, (_, action) in SERVICES.items():
            path = "/api/" + module + "/" + action
            self.assertEqual(self.request("POST", path, {})[0], 401)
        self.bootstrap()
        for module, (_, action) in SERVICES.items():
            path = "/api/" + module + "/" + action
            with self.subTest(module=module), patch.object(importlib.import_module(module), "handle", return_value={"ready": False}) as handler:
                self.assertEqual(self.request("GET", path)[0], 404)
                self.assertEqual(self.request("POST", path, {}, origin=False)[0], 403)
                self.assertEqual(self.request("POST", path, {}, csrf=False)[0], 403)
                self.assertEqual(self.request("POST", path + "/status", {})[0], 404)
                handler.assert_not_called()
                code, doc, headers = self.request("POST", path, {})
                self.assertEqual(code, 200)
                self.assertEqual(json.loads(doc), {"ready": False})
                self.assertIn(("cache-control", "no-store"), headers)
                args = (action, {}, ops) + ((self.store,) if module == "tracking26" else ())
                handler.assert_called_once_with(*args)
        self.assertEqual(self.request("POST", "/api/subprocess/run", {})[0], 404)

    def test_no_supervisor_does_not_accept_activation(self):
        self.bootstrap()
        for module in SERVICES:
            self.assertEqual(self.request("POST", f"/api/{module}/enable", {"confirm":True})[0], 503)

    def test_disabled_services_and_bad_requests(self):
        self.ops()
        self.bootstrap()
        with patch.dict(os.environ, {k: "0" for k, _ in SERVICES.values()}):
            for module, (_, action) in SERVICES.items():
                with self.subTest(module=module):
                    code, doc, _ = self.request("POST", "/api/" + module + "/" + action, {})
                    self.assertEqual(code, 200, doc)
                    code, doc, _ = self.request("POST", "/api/" + module + "/arbitrary", {"secret":"redact-dummy-secret"})
                    self.assertEqual(code, 400, doc)
                    self.assertNotIn(b"redact-dummy-secret", doc)
        self.assertEqual(self.store.calls, [])

    def test_included_pages_and_scripts(self):
        html = self.request("GET", "/")[1].decode()
        for page in ("cardcal26", "livetv26", "deliveries"):
            self.assertIn(f'data-page="{page}"', html)
            self.assertIn(f'id="page-{page}"', html)
        for service in SERVICES:
            self.assertEqual(html.count(f'id="{service}"'), 1)
        for name in ("services26", "dav26", "livetv26"):
            src = "/" + name + ".js"
            self.assertTrue(0 < html.index(src) < html.index("/app.js"))
            code, doc, _ = self.request("GET", src)
            self.assertEqual(code, 200)
            self.assertIn(("BA" + name).encode(), doc)
        for code in ("/tracking26.py", "/cardcal26/sync.json", "/livetv/channels.json", "/secrets/"):
            self.assertNotEqual(self.request("GET", code)[0], 200)

    def test_supervisor_independent_and_opt_in(self):
        off = {k:"0" for k, _ in SERVICES.values()}
        with patch.dict(os.environ, off):
            self.assertFalse(SERVICES.keys() & runtime22.commands().keys())
            for key, (flag, _) in SERVICES.items():
                os.environ[flag] = "1"
                self.assertEqual(runtime22.commands()[key], [key + ".py"])
                self.assertTrue(callable(importlib.import_module(key).healthy))
            self.assertTrue(SERVICES.keys() <= runtime22.commands().keys())
            os.environ["BA_HEADLESS"]="1"
            self.assertNotIn("web", runtime22.commands())
            self.assertTrue(SERVICES.keys() <= runtime22.commands().keys())

    def test_dockge_defaults_and_optional_configuration(self):
        compose = yaml.safe_load((ROOT/"compose.dockge.yaml").read_text())
        self.assertNotIn("tracking",compose["services"])
        primary = compose["services"]["books-audio"]
        self.assertEqual(len(primary["ports"]), 1)
        self.assertTrue(all(k not in primary["environment"] for k, _ in SERVICES.values()))
        override = yaml.safe_load((ROOT/"compose.services26.yaml").read_text())
        self.assertEqual(set(override["services"]), {"books-audio"})
        service = override["services"]["books-audio"]
        self.assertNotIn("ports", service)
        self.assertNotIn("image", service)
        self.assertEqual(service["networks"]["floppy"]["aliases"],["books-audio-tracking"])
        self.assertEqual(service["networks"]["media"]["aliases"],["livetv-hd"])
        self.assertTrue(all(service["environment"][key]=="1" for key,_ in SERVICES.values()))
        for volume in service["volumes"]:
            self.assertFalse(volume["bind"]["create_host_path"])
            if volume["target"] not in ("/tracking/state","/data/private-task-sync","/tracking-alias"):
                self.assertTrue(volume["read_only"])
            self.assertNotIn("docker.sock", volume["source"])

    def test_idle_processes_share_one_state_and_stop_cleanly(self):
        """Real supervised workers, isolated storage, no approval, network or live media."""
        import subprocess
        import sys
        import time
        import health24
        root = self.root / "isolated"
        key_file = self.root / "key"
        key_file.write_bytes(Fernet.generate_key())
        key_file.chmod(0o600)
        env = {k:"1" for k, _ in SERVICES.values()}
        env.update(BA22_ROOT=str(root), ADMIN_KEY_FILE=str(key_file), BA_HEALTH_FREE_MIB="1",
                   BA_LIVETV_CHANNELS=str(self.root/"missing.json"), SYNC_CONFIG=str(self.root/"missing-tasks.json"),
                   SYNC_STATE_DIR=str(self.root/"no-tasks"), BA_HEADLESS="0", BA_POSTGRES_DSN_FILE="")
        with patch.dict(os.environ,env):
            ops = operations22.Operations()
            self.assertEqual(root, ops.root)
            procs = {}
            try:
                for name in SERVICES:
                    procs[name] = subprocess.Popen(
                        [sys.executable, "-B", *runtime22.commands()[name]], cwd=ROOT,
                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    )
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    self.assertTrue(all(p.poll() is None for p in procs.values()))
                    if all(importlib.import_module(n).healthy(ops, p.pid) for n,p in procs.items()):
                        break
                    time.sleep(.1)
                else:
                    self.fail("An optional worker did not report readiness while idle")
                pids = {n:p.pid for n,p in procs.items()}
                for name in operations22.MODULES:
                    pids[name] = 123
                    ops.put("heartbeat."+name,{"at":ops.clock(),"pid":123})
                live = list(runtime22.commands())
                ops.put("processes", {"pids":pids,"live":live,"at":ops.clock()})
                self.assertEqual(health24.report(ops)[0], 200)
                live.remove("cardcal26")
                ops.put("processes", {"pids":pids,"live":live,"at":ops.clock()})
                self.assertEqual(health24.report(ops)[0], 503)
                self.assertFalse((self.root/"no-tasks").exists())
            finally:
                for proc in procs.values():
                    if proc.poll() is None:
                        proc.terminate()
                for proc in procs.values():
                    try:
                        proc.wait(timeout=6)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
            self.assertTrue(all(p.returncode == 0 for p in procs.values()))
