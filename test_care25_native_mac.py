"""Temporary offline launch from the actual bundle. No installation or GUI."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import test_care25_native as existing
import test_packaging25 as pk


class TestMac(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.tmp = Path(td.name).resolve()
        self.dest = self.tmp / "Build"

    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("pkgbuild"), "macOS")
    def test_pkg(self):
        pk.bundle.build(pk.ROOT, self.dest, compile_pkg=True)
        pkg = next(self.dest.glob("*.pkg"))
        files = subprocess.check_output(
            ["/usr/sbin/pkgutil", "--payload-files", str(pkg)], text=True
        )
        self.assertIn("packaging/Native.command", files)
        self.assertNotIn("setup-token", files)
        self.assertNotIn("secret.key", files)

    @unittest.skipUnless(
        sys.platform == "darwin"
        and all(os.getenv(x) for x in existing.TOOLCHAIN)
        and shutil.which("ffmpeg")
        and shutil.which("ffprobe"),
        "local macOS toolchain",
    )
    def test_mac_launch(self):
        pk.bundle.build(pk.ROOT, self.dest)
        keys = []
        for script, mode in (
            (self.dest / "books-audio/packaging/Native.command", "Portabel"),
            (
                self.dest
                / "macos/Applications/Books and Audio.app/Contents/Resources/books-audio/packaging/Native.command",
                "App",
            ),
        ):
            env = dict(
                HOME=str(self.tmp),
                PATH="/usr/bin:/bin",
                BA_NATIVE_PYTHON=sys.executable,
                BA_MAC_APP_PYTHON=sys.executable,
                BA_NATIVE_NODE=str(Path(os.environ["BA_NATIVE_TEST_NODE"]).resolve()),
                BA_NATIVE_FFMPEG=str(Path(shutil.which("ffmpeg")).resolve()),
                BA_NATIVE_FFPROBE=str(Path(shutil.which("ffprobe")).resolve()),
                BA_MAC_BEETS=str(Path(os.environ["BA_NATIVE_TEST_BEETS"]).resolve()),
                BA_MAC_MODULES=str(
                    Path(os.environ["BA_NATIVE_TEST_MODULES"]).resolve()
                ),
            )
            result = subprocess.run(
                [str(script), "--headless", "--once"],
                capture_output=True,
                stdin=subprocess.DEVNULL,
                timeout=110,
                env=env,
            )
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            self.assertIn("bereit", result.stdout.decode())
            folder = self.tmp / "Library/Application Support/Books and Audio" / mode
            self.assertTrue((folder / "data/state/last-run.json").is_file())
            self.assertFalse((folder / existing.native.UNIT).exists())
            keys.append((folder / "data/keys/secret.key").read_bytes())
        self.assertNotEqual(*keys)
