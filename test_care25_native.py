"""Temporary native service tests. No systemctl registration or user installation.

BA_NATIVE_TEST_NODE, BA_NATIVE_TEST_BEETS and BA_NATIVE_TEST_MODULES name a trusted,
locally pre-installed test toolchain. BA_NATIVE_TEST_WEB=1 additionally runs the
authenticated web server on a temporary loopback port if host policy permits.
"""

import configparser
import contextlib
import http.client
import importlib.util
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

TOP = Path(__file__).resolve().parent
SCRIPT = TOP / "packaging/native.py"
spec = importlib.util.spec_from_file_location("ba_native", SCRIPT)
native = importlib.util.module_from_spec(spec)
spec.loader.exec_module(native)
TOOLCHAIN = ("BA_NATIVE_TEST_NODE", "BA_NATIVE_TEST_MODULES", "BA_NATIVE_TEST_BEETS")


class NativeLayout(unittest.TestCase):
    def test_local_bind_does_not_depend_on_dns(self):
        import admin_web

        with patch("socket.getfqdn", side_effect=AssertionError("Unnecessary lookup")), patch(
            "socketserver.TCPServer.server_bind"
        ) as bind:
            service = object.__new__(admin_web.LocalAdminServer)
            service.server_address = ("127.0.0.1", 8790)
            service.server_bind()
            bind.assert_called_once_with(service)
            self.assertEqual(service.server_name, "127.0.0.1")
            self.assertEqual(service.server_port, 8790)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.test = self.root / "local launch"
        self.cfg = {
            "python": str(self.root / "Python 3" / "bin/python3"),
            "port": 8787,
            "beets": str(self.root / "beets"),
        }

    def test_isolated_environment(self):
        with patch.dict(
            os.environ,
            ADMIN_HOST="0.0.0.0",
            BA_BOOTSTRAP_PASSWORD_FILE="/home/user/private",
            BA_POSTGRES_DSN_FILE="test",
            NODE_OPTIONS="--inspect",
        ):
            env = native.environment(self.test, self.cfg)
        self.assertNotIn("BA_BOOTSTRAP_PASSWORD_FILE", env)
        self.assertNotIn("BA_POSTGRES_DSN_FILE", env)
        self.assertNotIn("NODE_OPTIONS", env)
        self.assertNotIn("BA_HEADLESS", env)
        self.assertEqual(env["ADMIN_HOST"], "127.0.0.1")
        self.assertEqual(env["ADMIN_ALLOWED_HOSTS"], "localhost:8787,127.0.0.1:8787")
        self.assertEqual(env["ADMIN_PORT"], "8787")
        self.assertEqual(env["BA22_STATE"], env["ADMIN_STATE_DIR"])
        self.assertEqual(env["BA_MUSIC_STAGE"], str(self.test / "data/music-stage"))
        self.assertEqual(
            env["BA22_HOST_SOCKET"], str(self.test / "data/inactive/agent.sock")
        )
        self.assertEqual(env["PATH"].split(":")[0], str(self.test / "tools"))

    def test_direct_service(self):
        unit = native.service(self.test, self.cfg)
        config = configparser.ConfigParser(interpolation=None)
        config.read_string(unit)
        service = config["Service"]
        self.assertEqual(config["Install"]["WantedBy"], "default.target")
        self.assertEqual(service["Type"], "simple")
        self.assertEqual(service["Restart"], "on-failure")
        self.assertEqual(service["WorkingDirectory"], str(self.test / "code"))
        self.assertEqual(service["UMask"], "0077")
        self.assertTrue(service.getboolean("NoNewPrivileges"))
        self.assertEqual(
            shlex.split(service["ReadWritePaths"]), [str(self.test / "data")]
        )
        self.assertEqual(
            shlex.split(service["ReadOnlyPaths"]),
            [str(self.test / "data/installation"), str(self.test / "data/keys")],
        )
        for directive, op in [("ExecStart", "run"), ("ExecStartPost", "wait-ready")]:
            self.assertEqual(
                shlex.split(service[directive]),
                [
                    self.cfg["python"],
                    "-I",
                    "-B",
                    str(self.test / "code/packaging/native.py"),
                    op,
                ],
            )
        for text in [
            "docker",
            "compose",
            "sudo",
            "root",
            "@DATA@",
            "@PYTHON@",
            "@CODE@",
        ]:
            self.assertNotIn(text, unit.lower())

    def test_path_and_port_guards(self):
        for bad in [
            "/",
            "relative/path",
            "/tmp/../other",
            "/tmp/here\nExecStart=/bin/false",
            "/tmp/%u",
            "/tmp/a:b",
            "/tmp/$VAR",
            '/tmp/"',
        ]:
            with self.subTest(path=bad), self.assertRaises(ValueError):
                native.absolute(bad)
        for port in [0, True, -1, 1023, 65536, "8790"]:
            with self.subTest(port=port), self.assertRaises(ValueError):
                native.validate(dict(port=port))
        file = self.root / "runtime"
        file.write_text("test")
        file.chmod(0o600)
        self.assertEqual(native.trusted(file, private=True), file)
        with self.assertRaises(ValueError):
            native.trusted(file, executable=True)
        file.chmod(0o777)
        with self.assertRaises(ValueError):
            native.trusted(file, executable=True)
        directory = self.root / "shared"
        directory.mkdir()
        directory.chmod(0o777)
        file = directory / "hidden"
        file.write_text("test")
        with self.assertRaises(ValueError):
            native.trusted(file)
        with self.assertRaises(ValueError):
            native.service(self.test, dict(python="/tmp/@PYTHON@"))

    def test_beets_tree_and_substitution(self):
        for name in ["python", "node", "ffmpeg", "ffprobe", "beets/bin/python3"]:
            p = self.root / name
            p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            p.write_text("not executed")
            p.chmod(0o700)
            if "/" not in name:
                self.cfg[name] = str(p)
        (self.root / "beets/pyvenv.cfg").write_text("no system packages")
        with self.assertRaises((ValueError, FileNotFoundError)):
            native.validate(self.cfg)
        executable = self.root / "beets/bin/beet"
        executable.write_text("not executed")
        executable.chmod(0o700)
        self.assertEqual(native.validate(self.cfg), self.cfg)
        self.test.mkdir()
        keep = self.test / "existing"
        keep.write_text("untouched")
        with self.assertRaises(FileExistsError):
            native.install(self.test, self.cfg, self.root / "unused")
        self.assertEqual(keep.read_text(), "untouched")

    def test_no_systemd_when_staging(self):
        args = type(
            "Options",
            (),
            dict(
                command="stage",
                destination=self.test,
                beets_venv=self.root / "beets",
                python=sys.executable,
                node_modules=None,
                port=8790,
                node=None,
                ffmpeg=None,
                ffprobe=None,
                rsgain=None,
            ),
        )
        with (
            patch.object(native, "install", return_value=self.root / "stub"),
            patch.object(subprocess, "run") as command,
        ):
            with contextlib.redirect_stdout(None):
                native.deploy(args)
            command.assert_not_called()

    @unittest.skipIf(os.getuid() == 0, "Der Benutzerinstaller lehnt root ab.")
    def test_cli_rejects_bad_target(self):
        cmd = [sys.executable, "-I", "-B", str(SCRIPT)]
        result = subprocess.run([*cmd, "--help"], capture_output=True, check=True)
        self.assertIn(b"install", result.stdout)
        result = subprocess.run(
            [
                *cmd,
                "stage",
                "relative",
                "--beets-venv",
                "/nowhere",
                "--node",
                "/nowhere",
                "--ffmpeg",
                "/nowhere",
                "--ffprobe",
                "/nowhere",
            ],
            capture_output=True,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn(b"Absoluten Pfad", result.stderr)


@unittest.skipUnless(
    os.getuid() != 0
    and all(os.getenv(name) for name in TOOLCHAIN)
    and shutil.which("ffmpeg")
    and shutil.which("ffprobe"),
    "Lokale Node-, Beets- und FFmpeg-Testumgebung erforderlich",
)
class NativeRuntime(unittest.TestCase):
    def setup_program(self, port=8790):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name).resolve() / "Private native test"
        args = [
            sys.executable,
            "-I",
            "-B",
            str(SCRIPT),
            "stage",
            str(folder),
            "--python",
            sys.executable,
            "--node",
            str(Path(os.environ["BA_NATIVE_TEST_NODE"]).resolve()),
            "--node-modules",
            str(Path(os.environ["BA_NATIVE_TEST_MODULES"]).resolve()),
            "--beets-venv",
            str(Path(os.environ["BA_NATIVE_TEST_BEETS"]).resolve()),
            "--ffmpeg",
            str(Path(shutil.which("ffmpeg")).resolve()),
            "--ffprobe",
            str(Path(shutil.which("ffprobe")).resolve()),
            "--port",
            str(port),
        ]
        result = subprocess.run(args, capture_output=True, timeout=90)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.root = folder
        self.unit = folder / native.UNIT
        self.cmd = [
            sys.executable,
            "-I",
            "-B",
            str(folder / "code/packaging/native.py"),
        ]
        cfg = configparser.ConfigParser(interpolation=None)
        cfg.read(self.unit)
        self.assertEqual(shlex.split(cfg["Service"]["ExecStart"]), [*self.cmd, "run"])
        if shutil.which("systemd-analyze") and sys.platform == "linux":
            subprocess.run(
                ["systemd-analyze", "--user", "verify", str(self.unit)],
                capture_output=True,
                timeout=20,
                check=True,
            )
        result = subprocess.run([*self.cmd, "check"], capture_output=True, timeout=55)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertEqual(
            (self.root / "data/keys/secret.key").stat().st_mode & 0o777, 0o600
        )
        self.assertEqual(
            (self.root / "data/state/control/admin.sqlite").stat().st_mode & 0o777,
            0o600,
        )

    @contextlib.contextmanager
    def server(self, *options):
        with patch.dict(
            os.environ,
            ADMIN_HOST="0.0.0.0",
            BA_BOOTSTRAP_PASSWORD_FILE="/must/not/be/read",
        ):
            proc = subprocess.Popen(
                [*self.cmd, "run", *options],
                stdin=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                stdout=subprocess.PIPE,
            )
        try:
            end = time.monotonic() + 26
            while time.monotonic() < end:
                self.assertIsNone(proc.poll(), "Startup ended unexpectedly")
                probe = subprocess.run(
                    [*self.cmd, "health", *options], capture_output=True, timeout=21
                )
                if probe.returncode == 0:
                    break
                time.sleep(0.25)
            else:
                self.fail("Health check failed")
            yield
        finally:
            proc.send_signal(signal.SIGTERM)
            try:
                output, error = proc.communicate(timeout=50)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
                self.fail("Supervisor did not stop gracefully")
            self.assertEqual(proc.returncode, 0)
            self.assertNotIn(b"setup-token", output + error)

    def test_real_supervisor_restart_and_no_reset(self):
        self.setup_program()
        key = self.root / "data/keys/secret.key"
        original = key.read_bytes()
        db = self.root / "data/state/control/admin.sqlite"
        with self.server("--headless"):
            with contextlib.closing(sqlite3.connect(db)) as conn:
                self.assertEqual(
                    conn.execute(
                        "SELECT value FROM settings WHERE key='paused'"
                    ).fetchone()[0],
                    "true",
                )
                conn.execute(
                    "INSERT INTO settings (key,value) VALUES ('native_test','preserve')"
                )
                conn.commit()
            with contextlib.closing(
                sqlite3.connect(self.root / "data/state/automation22/operations.sqlite")
            ) as con:
                self.assertEqual(
                    con.execute(
                        "SELECT COUNT(*) FROM kv WHERE k LIKE 'heartbeat.%'"
                    ).fetchone()[0],
                    4,
                )
                self.assertEqual(
                    con.execute(
                        "SELECT COUNT(*) FROM notices WHERE level='critical'"
                    ).fetchone()[0],
                    0,
                )
            second = subprocess.run(
                [*self.cmd, "run", "--headless"], capture_output=True, timeout=20
            )
            self.assertEqual(second.returncode, 2)
            self.assertIn("bereits", second.stderr.decode())
        self.assertNotEqual(
            subprocess.run(
                [*self.cmd, "health", "--headless"], capture_output=True, timeout=20
            ).returncode,
            0,
        )
        with self.server("--headless"):
            self.assertEqual(key.read_bytes(), original)
            with contextlib.closing(sqlite3.connect(db)) as conn:
                self.assertEqual(
                    conn.execute(
                        "SELECT value FROM settings WHERE key='native_test'"
                    ).fetchone()[0],
                    "preserve",
                )
        key.rename(key.with_name("removed-for-test"))
        probe = subprocess.run([*self.cmd, "check"], capture_output=True, timeout=20)
        self.assertEqual(probe.returncode, 2)
        self.assertFalse(key.exists())

    @unittest.skipUnless(
        os.getenv("BA_NATIVE_TEST_WEB") == "1", "Expliziter Loopback-Test"
    )
    def test_live_loopback_only(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self.setup_program(port)
        with self.server():
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                conn.request("GET", "/health")
                self.assertEqual(conn.getresponse().read(), b'{"ok":true}')
                conn.request("GET", "/api/session")
                session = json.loads(conn.getresponse().read())
                self.assertFalse(session["initialized"])
                self.assertFalse(session["authenticated"])
                self.assertEqual(
                    (self.root / "data/state/web-auth/setup-token").stat().st_mode
                    & 0o777,
                    0o600,
                )
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
