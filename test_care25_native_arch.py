"""ALPM package tests. No host install or Docker use."""

import hashlib
import importlib.util
import io
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location(
    "ba_local", ROOT / "packaging/arch_local.py"
)
arch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(arch)


@unittest.skipUnless(shutil.which("bsdtar"), "libarchive required")
class ArchLocal(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.tmp = Path(work.name)
        self.root = self.tmp / "src"
        self.root.mkdir()
        for name, value in {
            ".dockerignore": "**",
            "Dockerfile": "FROM scratch",
            "requirements.txt": "",
            "VERSION": "0.1.0-beta.25\n",
            "third_party/clean/LICENSE": "test",
            "third_party/skip.key": "private",
            "admin_static/index.html": "Hello",
            "admin_static/space here.js": "const a = 1",
            "setup-token": "bad",
            "test_misc.py": "not for the package",
            "state/secret.key": "bad",
        }.items():
            file = self.root / name
            file.parent.mkdir(exist_ok=True, parents=True)
            file.write_text(value)
        self.package = arch.build(self.root, self.tmp / "packages", 1743100000)

    def test_metadata_and_repeatable_build(self):
        self.assertGreater(arch.verify(self.package), 20)
        second = arch.build(self.root, self.tmp / "second", 1743100000)
        self.assertEqual(self.package.read_bytes(), second.read_bytes())
        stage = self.tmp / "control"
        arch.bundle.build(self.root, stage)
        digest = hashlib.sha256((stage / "arch/PKGBUILD").read_bytes()).hexdigest()

        def extract(name):
            return subprocess.check_output(["bsdtar", "-xOf", str(self.package), name])

        self.assertIn(digest.encode(), extract(".BUILDINFO"))
        self.assertIn(b"pkgver = 0.1.0_beta.25-1\n", extract(".PKGINFO"))
        self.assertIn(b"WorkingDirectory=/usr/share/books-audio\n", extract(arch.UNIT))
        self.assertIn(b"portable.sh", extract("usr/bin/books-audio"))
        with tarfile.open(self.package) as source:
            names = source.getnames()
            for forbidden in ("test_misc.py", "setup-token", "secret.key", "skip.key"):
                self.assertFalse(any(forbidden in n for n in names))

    def test_tampered_file_rejected(self):
        bad = self.tmp / "tamper.pkg.tar.gz"
        with tarfile.open(self.package) as src, tarfile.open(bad, "w:gz") as dest:
            for entry in src:
                data = src.extractfile(entry) if entry.isfile() else None
                if entry.name.endswith("/index.html"):
                    data = io.BytesIO(b"HELLO")
                dest.addfile(entry, data)
        with self.assertRaisesRegex(ValueError, "Abweichender Inhalt"):
            arch.verify(bad)
