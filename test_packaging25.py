"""Packaging tests. No real Docker call, installer execution or system changes."""

from pathlib import Path
import tempfile
import zipfile
import hashlib
import unittest
import importlib.util
import plistlib
import shutil
import stat
import subprocess
import os
import yaml

ROOT = Path(__file__).parent.resolve()
PKG = ROOT / "packaging"
spec = importlib.util.spec_from_file_location("books_package", PKG / "bundle.py")
bundle = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bundle)


class TestPackaging25(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name) / "synthetic code"
        self.root.mkdir()
        (self.root / "VERSION").write_text("0.2.0-beta.27\n")
        for file in (
            "admin_static/index.html",
            "third_party/reference/LICENSE",
            "runtime/secret.key",
            "Dockerfile",
            "requirements.txt",
            ".dockerignore",
            "main.py",
            "test_x.py",
            ".env",
            "admin_static/.env",
            "third_party/key.pem",
        ):
            path = self.root / file
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("fixture")
        self.dest = self.root.parent / "Build 1"

    def test_artifacts(self):
        bundle.build(self.root, self.dest)
        other = self.root.parent / "Build 2"
        bundle.build(self.root, other)
        first = next(self.dest.glob("*.zip"))
        self.assertEqual(first.read_bytes(), next(other.glob("*.zip")).read_bytes())
        with zipfile.ZipFile(first) as z:
            self.assertIn("books-audio/main.py", z.namelist())
            self.assertIn("books-audio/third_party/reference/LICENSE", z.namelist())
            self.assertTrue(
                z.getinfo("books-audio/packaging/Start.command").external_attr >> 16
                & stat.S_IXUSR
            )
            for name in z.namelist():
                self.assertNotRegex(
                    name,
                    r"(\.env$|\.pem$|/runtime/|/test_)"
                    if not name.endswith("local.env")
                    else r"no-credentials",
                )
        with self.assertRaises(FileExistsError):
            bundle.build(self.root, self.dest)
        app = self.dest / "macos" / "Applications" / "Books and Audio.app" / "Contents"
        info = plistlib.loads((app / "Info.plist").read_bytes())
        self.assertTrue((app / "MacOS" / info["CFBundleExecutable"]).is_file())
        self.assertIn(
            "PrivilegesRequired=lowest",
            (self.dest / "windows.iss").read_text("utf-8-sig"),
        )
        archive = next((self.dest / "arch").glob("*.tar.gz"))
        pkg = (self.dest / "arch" / "PKGBUILD").read_text("utf-8")
        self.assertIn(hashlib.sha256(archive.read_bytes()).hexdigest(), pkg)
        if shutil.which("bash"):
            subprocess.run(
                ["bash", "-n", str(self.dest / "arch" / "PKGBUILD")], check=True
            )

    @unittest.skipUnless(os.name == "posix", "Unix filesystem")
    def test_unsafe_source(self):
        (self.root / "third_party" / "link.py").symlink_to(
            self.root / "runtime" / "secret.key"
        )
        with self.assertRaises(ValueError):
            bundle.build(self.root, self.dest)

    def test_compose(self):
        project = yaml.safe_load((PKG / "compose.local.yaml").read_text("utf-8"))
        config = project["services"]
        self.assertEqual(set(config), {"init", "books-audio"})
        self.assertEqual(config["books-audio"]["build"]["context"], "..")
        self.assertEqual(
            config["books-audio"]["healthcheck"]["test"],
            ["CMD", "python", "runtime22.py", "--health"],
        )
        self.assertTrue(config["books-audio"]["ports"][0].startswith("127.0.0.1:"))
        for service in config.values():
            self.assertTrue(service["read_only"])
            self.assertEqual(service["pull_policy"], "never")
            for mount in service["volumes"]:
                self.assertIn(mount.split(":")[0], project["volumes"])
                self.assertNotIn("docker.sock", mount)

    @unittest.skipUnless(os.name == "posix", "Unix launcher")
    def test_fake_docker(self):
        for file in (
            "portable.sh",
            "install-systemd.sh",
            "Start.command",
            "mac-launcher",
        ):
            subprocess.run(["/bin/sh", "-n", str(PKG / file)], check=True)
        docker = self.root / "docker"
        log = self.root / "calls"
        docker.write_text("""#!/bin/sh
echo "$*" >>"$CALLS"
if [ "$1" = context ]; then echo "unix:///var/run/docker.sock"; fi
if [ "$1" = compose ] && [ -n "$SIMULATED_ERROR" ]; then exit 31; fi
""")
        docker.chmod(0o700)

        def run(action="start", **extra):
            return subprocess.run(
                ["/bin/sh", str(PKG / "portable.sh"), action],
                env={
                    "PATH": str(self.root) + ":/usr/bin:/bin",
                    "CALLS": str(log),
                    **extra,
                },
                capture_output=True,
            )

        self.assertEqual(run("stop", DOCKER_HOST="tcp://remote:1234").returncode, 2)
        self.assertEqual(run("start", BA_PORTABLE_PORT="8 x").returncode, 2)
        self.assertFalse(log.exists())
        self.assertEqual(run(SIMULATED_ERROR="true").returncode, 31)
        self.assertNotIn(" up ", log.read_text())
        self.assertEqual(run(BA_PORTABLE_PORT="9790").returncode, 0)
        self.assertEqual(run("stop").returncode, 0)
        capture = log.read_text()
        self.assertIn("--project-name books-audio-portable", capture)
        self.assertIn(" build books-audio", capture)
        self.assertIn(" up --detach --no-build --pull never --wait ", capture)
        self.assertIn(" stop\n", capture)
        self.assertNotIn(" down ", capture)
        self.assertNotIn("setup-token", capture)
