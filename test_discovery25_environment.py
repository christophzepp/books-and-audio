"""Host-managed paths and a real isolated Python parser, no external clients."""

import os
import shutil
import tempfile
import unittest
import venv
from pathlib import Path
from unittest.mock import patch

import beets_runtime25 as runtime
import music_discovery25 as streams


class Environment(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(
            patch.dict(os.environ, {"BA_BEETS_CONFIG": "", "BA_BEETS_VENV": "", "BA_STREAMRIP_VENV": ""})
        )

    def test_host_yaml_only(self):
        file = self.home / "custom.yaml"
        file.write_text("plugins: []")
        os.environ["BA_BEETS_CONFIG"] = str(file)
        self.assertEqual(runtime.env()["BA_BEETS_CONFIG"], str(file))
        link = self.home / "alias.yaml"
        link.symlink_to(file)
        os.environ["BA_BEETS_CONFIG"] = str(link)
        with self.assertRaises(ValueError):
            runtime.env()
        os.environ["BA_BEETS_CONFIG"] = str(file)
        file.chmod(0o666)
        with self.assertRaises(ValueError):
            runtime.env()

    def test_streamrip_real_environment_and_unchanged_results(self):
        root = self.home / "venv"
        venv.EnvBuilder(with_pip=False, symlinks=True).create(root)
        os.environ["BA_STREAMRIP_VENV"] = str(root)
        cfg = streams.validate("streamrip", {"host_runtime": True, "python": "/bin/sh"}, {}, {})
        self.assertTrue(streams.public(cfg)["host_runtime"])
        self.assertNotIn("python", cfg)
        samples = [{"id": 1, "title": "Test", "artist": {"name": "Artist"}, "maximum_sampling_rate": 192}]
        self.assertEqual(streams.normalize(cfg, "qobuz", samples), streams.normalize({}, "qobuz", samples))
        os.environ["BA_STREAMRIP_VENV"] = "../venv"
        with self.assertRaises(ValueError):
            streams.normalize(cfg, "deezer", samples)
        os.environ["BA_BEETS_VENV"] = str(root)
        with self.assertRaises(ValueError):
            runtime.runtime("BA_BEETS_VENV")

    @unittest.skipUnless(shutil.which("beet"), "Beets environment required")
    def test_beets_environment(self):
        root = Path(shutil.which("beet")).parent.parent
        if not (root / "pyvenv.cfg").is_file():
            self.skipTest("Beets not installed in virtualenv")
        import care25_library as lib

        config = self.home / "music.yaml"
        config.write_text("plugins: []\nid3v23: true\n")
        os.environ["BA_BEETS_CONFIG"] = str(config)
        os.environ["BA_BEETS_VENV"] = str(root.resolve())
        result = lib.run({"root": self.home}, lib.DEFAULT, "plugins")
        self.assertIn("version", result)
        self.assertEqual(result["installed"], [])
        config.write_text("unbalanced: [abc\n")
        with self.assertRaises(ValueError):
            lib.run({"root": self.home}, lib.DEFAULT, "plugins")
        self.assertEqual(runtime.runtime("BA_BEETS_VENV"), root.resolve() / "bin" / "python3")
