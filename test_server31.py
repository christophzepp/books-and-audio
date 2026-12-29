"""Portable Compose contract and real, disposable volume/restart checks.

No Docker daemon, installed accounts, network endpoints or host media required.
"""

import json
import os
import re
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

import dockge_init
import runtime22
from admin_store import AdminStore
from admin_web import Auth, allowed_hosts
from operations22 import Operations

ROOT = Path(__file__).parent
SERVER = yaml.safe_load((ROOT / "compose.server.yaml").read_text())
DOCKGE = yaml.safe_load((ROOT / "compose.dockge.yaml").read_text())


def expand(text, values):
    """Expand only the default-value syntax used by the standalone file."""
    return re.sub(r"\$\{([A-Z0-9_]+):-(.*?)\}", lambda m: values.get(m[1]) or m[2], text)


class PortableCompose(unittest.TestCase):
    def test_self_contained_build_and_existing_volume_layout(self):
        self.assertNotIn("name", SERVER)
        self.assertNotIn("networks", SERVER)
        self.assertEqual(SERVER["volumes"], DOCKGE["volumes"])
        self.assertEqual(set(SERVER["volumes"]), {"config", "web_key", "state", "web", "control"})
        self.assertEqual(set(SERVER["services"]), {"init", "books-audio"})
        for name, service in SERVER["services"].items():
            old = DOCKGE["services"][name]
            self.assertEqual(service["build"], {"context": ".", "dockerfile": "Dockerfile"})
            for field in ("image", "container_name", "networks", "privileged", "devices", "env_file"):
                self.assertNotIn(field, service)
            for field in (
                "volumes",
                "command",
                "user",
                "restart",
                "security_opt",
                "cap_drop",
                "read_only",
                "init",
                "tmpfs",
                "network_mode",
                "healthcheck",
                "mem_limit",
                "pids_limit",
                "stop_grace_period",
                "depends_on",
            ):
                self.assertEqual(service.get(field), old.get(field), (name, field))
            self.assertEqual(service["user"], "1000:1000")
            self.assertEqual(service["cap_drop"], ["ALL"])
            self.assertTrue(service["read_only"])
            for volume in service["volumes"]:
                source, target, *_ = volume.split(":")
                self.assertIn(source, SERVER["volumes"])
                self.assertNotIn("docker.sock", target)
            self.assertTrue((ROOT / service["command"][1]).is_file())
        self.assertEqual(SERVER["services"]["init"]["network_mode"], "none")
        app = SERVER["services"]["books-audio"]
        self.assertEqual(app["depends_on"]["init"]["condition"], "service_completed_successfully")
        self.assertIn("config:/installation:ro", app["volumes"])
        self.assertIn("web_key:/keys:ro", app["volumes"])
        self.assertEqual(app["healthcheck"]["test"], ["CMD", "python", "runtime22.py", "--health"])
        for path in ("Dockerfile", "VERSION", "requirements.txt", "third_party/arr-mcp/package-lock.json"):
            self.assertTrue((ROOT / path).is_file(), path)

    def test_local_default_host_and_optional_lan(self):
        app = SERVER["services"]["books-audio"]
        env = app["environment"]
        original = DOCKGE["services"]["books-audio"]["environment"]
        for key, value in env.items():
            if key != "ADMIN_COOKIE_SECURE":
                self.assertEqual(value, original[key], key)
        self.assertEqual(len(app["ports"]), 1)
        self.assertEqual(expand(app["ports"][0], {}), "127.0.0.1:8790:8790")
        self.assertEqual(
            allowed_hosts(expand(env["ADMIN_ALLOWED_HOSTS"], {})), {("localhost", None), ("127.0.0.1", None)}
        )
        self.assertEqual(expand(env["ADMIN_COOKIE_SECURE"], {}), "0")
        custom = dict(
            BOOKS_AUDIO_BIND="192.0.2.30",
            BOOKS_AUDIO_HOST="books.example.org",
            BOOKS_AUDIO_PORT="18980",
            BOOKS_AUDIO_COOKIE_SECURE="1",
        )
        self.assertEqual(expand(app["ports"][0], custom), "192.0.2.30:18980:8790")
        self.assertIn(("books.example.org", None), allowed_hosts(expand(env["ADMIN_ALLOWED_HOSTS"], custom)))
        self.assertEqual(expand(env["ADMIN_COOKIE_SECURE"], custom), "1")
        bad = dict(custom, BOOKS_AUDIO_HOST="http://books.example.org/test")
        with self.assertRaises(ValueError):
            allowed_hosts(expand(env["ADMIN_ALLOWED_HOSTS"], bad))

    def test_default_worker_layout_matches_dockge(self):
        def workers(template):
            env = template["services"]["books-audio"]["environment"]
            with patch.dict(os.environ, {k: expand(v, {}) for k, v in env.items()}, clear=True):
                return runtime22.commands()

        self.assertEqual(workers(SERVER), workers(DOCKGE))
        self.assertEqual(
            set(workers(SERVER)), {"web", "sync", "maintenance22", "series22", "music22", "ai22"}
        )
        self.assertIn("/installation/current/secret.key", workers(SERVER)["sync"])


class Restart(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.config, self.keys, self.state, self.web = [
            home / v for v in ("installation", "keys", "state", "web")
        ]
        for path in (self.config, self.keys, self.state / "control", self.web):
            path.mkdir(mode=0o700, parents=True)
        self.key = self.keys / "secret.key"
        self.current = self.config / "current"
        self.enterContext(
            patch.dict(os.environ, {"BA_BOOTSTRAP_PASSWORD_FILE": "", "BA_POSTGRES_DSN_FILE": ""})
        )

    def init(self):
        dockge_init.prepare(self.config, self.keys, self.state)

    def test_real_init_credentials_approvals_and_paused_state_survive(self):
        self.init()
        store = AdminStore(self.state, self.key)
        self.assertTrue(store.paused())
        self.assertEqual(self.key.read_bytes(), (self.current / "secret.key").read_bytes())
        self.assertFalse(self.key.stat().st_mode & 0o077)
        self.assertEqual(json.loads((self.current / "config.json").read_text())["mappings"], [])
        snapshots = {f: f.read_bytes() for f in self.current.iterdir() if f.is_file()}
        auth = Auth(self.web)
        setup = auth.setup_file.read_text().strip()
        self.init()
        auth = Auth(self.web)
        self.assertEqual(auth.setup_file.read_text().strip(), setup)
        login = {"username": "installer-test", "password": secrets.token_urlsafe(24)}
        auth.setup(dict(login, token=setup, confirmation=login["password"]), "test", None)
        self.assertFalse(auth.setup_file.exists())
        request = store.submit("episode.approve", {"id": "test-only"})
        store.pause(False)
        evidence = {"progress": 173, "approvals": ["test-only"]}
        ops = Operations(self.state / "automation22", self.key.read_bytes())
        ops.put("server31.test", evidence)
        self.init()
        current = AdminStore(self.state, self.key)
        self.assertFalse(current.paused())
        self.assertEqual(current.command(request["id"])["status"], "queued")
        self.assertEqual(
            Operations(self.state / "automation22", self.key.read_bytes()).get("server31.test"), evidence
        )
        self.assertEqual(snapshots, {f: f.read_bytes() for f in self.current.iterdir() if f.is_file()})
        recovered = Auth(self.web)
        self.assertTrue(recovered.initialized)
        self.assertFalse(recovered.setup_file.exists())
        self.assertTrue(recovered.login(login, "test", None))

    def test_reject_mixed_keys_and_missing_database_without_regenerating(self):
        self.init()
        original = self.key.read_bytes()
        self.key.write_bytes(b"wrong-volume")
        with self.assertRaises(ValueError):
            self.init()
        self.assertEqual((self.current / "secret.key").read_bytes(), original)
        self.assertEqual(self.key.read_bytes(), b"wrong-volume")
        self.key.write_bytes(original)
        db = self.state / "control/admin.sqlite"
        db.rename(db.with_suffix(".missing"))
        with self.assertRaises(ValueError):
            self.init()
        self.assertFalse(db.exists())

    def test_fail_closed_on_existing_state_without_config(self):
        check = self.state / "old-state.json"
        check.write_text('{"position":42}')
        with self.assertRaises(ValueError):
            self.init()
        self.assertFalse(self.current.exists())
        self.assertFalse(self.key.exists())
        self.assertEqual(json.loads(check.read_text()), {"position": 42})


class ServerDistribution(unittest.TestCase):
    def test_self_contained_archive(self):
        import runpy
        import zipfile
        import versions25

        tool = runpy.run_path(str(ROOT / "packaging" / "server_zip.py"))
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "standalone.zip"
            count = tool["build"](path)
            with zipfile.ZipFile(path) as archive:
                self.assertEqual(len(archive.namelist()), count)
                self.assertEqual(
                    archive.read("books-audio/compose.yaml"), (ROOT / "compose.server.yaml").read_bytes()
                )
                for name in archive.namelist():
                    self.assertTrue(name.startswith("books-audio/"))
                    self.assertNotIn("packaging/", name)
                    self.assertNotRegex(name, r"(?:^|/)(?:\.env|\.github|node_modules|__pycache__)(?:/|$)")
                    self.assertNotRegex(name, r"(?i)\.(?:db|sqlite|pem|key|exe|msi|ps1|pkg|command|cmd)$")
                for filename in (
                    "compose.sources29.yaml",
                    "compose.sources30.yaml",
                    "compose.services26.yaml",
                ):
                    example = archive.read("books-audio/" + filename).decode()
                    self.assertNotIn("/opt/stacks/", example)
                    self.assertNotIn("media-stack_", example)
                    self.assertIn(":?Set ", example)
                    self.assertIn("books-audio", yaml.safe_load(example)["services"])
                archive.extractall(temp)
            out = Path(temp) / "books-audio"
            self.assertTrue(versions25.check(out)["ok"])
            for name in (
                "Dockerfile",
                "VERSION",
                ".dockerignore",
                "requirements.txt",
                "third_party/arr-mcp/package-lock.json",
                "admin_static/index.html",
                "runtime22.py",
                "ntfy_inputs35.py",
                "night36.py", "night_host36.py", "media_adapter36.py", "BETA36.md",
                "host38.py", "images38.py", "BETA38.md",
                "test_host38.py", "test_images38.py", "test_ntfy_receipts38.py",
                "BETA50.md", "Sicherheit50.md", "BETA49.md", "BETA48.md", "BETA47.md", "BETA46.md",
                "music_pipeline46.py", "library47.py", "media48.py", "attention49.py", "safety50.py", "recovery50.py",
                "admin_static/attention49.js", "compose.recovery50.yaml",
                "BETA45.md", "music_auto45.py", "music_watch45.py", "music_repair45.py", "music_tags45.py",
                "music_watch_sources45.py", "test_music_auto45.py", "test_music_repair45.py", "test_music_watch45.py",
                "test_music_watch_sources45.py", "test_music_repair45_tags.py", "test_music_archive44.py",
                "host_ntfy35/observer36.py", "host_ntfy35/collector.py",
                "host_ntfy35/backup_meta.py",
                "host_ntfy35/books-meta35.timer",
                "host_ntfy35/books-kernel35.timer",
                "host_ntfy35/books-night37.service", "host_ntfy35/books-night37.timer",
                "NACHTLAUF37.md", "test_protected37.py",
            ):
                self.assertTrue((out / name).is_file(), name)

    def test_script_rejects_escape_and_links(self):
        import runpy

        tool = runpy.run_path(str(ROOT / "packaging" / "server_zip.py"))
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            (root / "link").symlink_to(ROOT / "VERSION")
            for name in ("../VERSION", "/etc/passwd", "link", "child/../VERSION"):
                with self.assertRaises(ValueError):
                    tool["asset"](root, name)
