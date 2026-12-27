"""Install gate tests use inert fixture bytes and no external processes or HTTP."""

import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import MagicMock, patch

import codec25
import codec25_tools as tools
import music_audio
import pine_media_probe
from music_audio import Review


class Provision(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.magic = b"\xcf\xfa\xed\xfe" if sys.platform == "darwin" else b"\x7fELF"
        self.data = {}
        stack.enter_context(patch.dict(os.environ, {}, clear=True))
        self.raw_run = stack.enter_context(patch.object(tools.subprocess, "run"))
        self.session = stack.enter_context(patch.object(tools.requests, "Session"))
        self.http = self.session.return_value.__enter__.return_value
        self.http.get.side_effect = self.fetch
        self.status = 200
        self.headers = {}
        self.persisted = tools._check_account
        # The test suite also runs inside root-owned CI environments. Only
        # bypass this one check for mocked tests. Test it separately below.
        stack.enter_context(patch.object(tools, "_check_account"))
        self.configure("ffmpeg", "ffprobe", "rsgain")

    def configure(self, *names):
        for name in names:
            self.data[name] = self.magic + b"inert fixture: " + name.encode()
            stem = "BA_" + name.upper()
            os.environ[stem + "_SHA256"] = hashlib.sha256(self.data[name]).hexdigest()
            os.environ[stem + "_URL"] = "https://downloads.invalid/v7/" + name
            if name != "ffprobe":
                os.environ[stem + "_AUTO_DOWNLOAD"] = "1"
                os.environ[stem + "_DIR"] = str(self.root)

    def fetch(self, url, **options):
        self.assertFalse(self.http.trust_env)
        self.assertFalse(options["allow_redirects"])
        self.assertTrue(options["verify"])
        self.assertTrue(options["stream"])
        self.assertEqual(options["headers"], {"Accept-Encoding": "identity"})
        body = self.data[url.split("/")[-1]]
        response = MagicMock()
        response.__enter__.return_value = response
        response.status_code = self.status
        response.headers = {"Content-Length": str(len(body)), **self.headers}
        response.iter_content.return_value = [body[:2], body[2:]]
        return response

    def test_pair_first_demand_and_rsgain_independent(self):
        path = Path(music_audio.tool("ffprobe"))
        self.assertEqual(path.read_bytes(), self.data["ffprobe"])
        self.assertEqual(path.stat().st_mode & 0o777, 0o500)
        self.assertEqual(Path(codec25.program("ffmpeg")).parent, path.parent)
        self.assertEqual([x.args[0][1] for x in self.raw_run.call_args_list], ["-version", "-version"])
        self.assertEqual(self.http.get.call_count, 2)
        with (
            patch.object(tools, "_verify", wraps=tools._verify),
            patch.object(tools.os, "open", side_effect=AssertionError),
        ):
            self.assertEqual(pine_media_probe._probe_path(True), str(path.parent))
            self.assertEqual(music_audio.tool("ffprobe"), str(path))
        rg = Path(codec25.program("rsgain"))
        self.assertNotEqual(path.parent, rg.parent)
        self.assertEqual(self.http.get.call_count, 3)
        self.assertEqual(self.raw_run.call_args.args[0][1], "--version")
        self.assertEqual(self.raw_run.call_args.kwargs["env"], {"PATH": "/usr/bin:/bin", "LC_ALL": "C"})

    def test_no_provisioning_for_bounded_probe(self):
        self.assertEqual(pine_media_probe._probe_path(False), "/usr/bin:/bin")
        with self.assertRaises(Review):
            pine_media_probe._probe_path(True)
        self.session.assert_not_called()
        self.raw_run.assert_not_called()

    def test_auto_off_and_previous_workers(self):
        with patch.dict(sys.modules, {"codec25": None}):
            self.assertEqual(music_audio.tool("ffmpeg"), "ffmpeg")
            self.assertEqual(pine_media_probe._probe_path(True), "/usr/bin:/bin")
        os.environ.clear()
        self.assertEqual(codec25.program("ffmpeg"), "ffmpeg")
        self.assertEqual(codec25.program("rsgain"), "rsgain")
        self.assertEqual(music_audio.tool("ffprobe"), "ffprobe")
        path = self.root / "ffmpeg"
        path.write_bytes(b"fixture")
        path.chmod(0o500)
        os.environ["BA_FFMPEG_DIR"] = str(self.root)
        self.assertEqual(music_audio.tool("ffmpeg"), str(path))
        self.session.assert_not_called()

    def test_refuse_admin_and_unsafe_input_before_network(self):
        with patch.object(os, "geteuid", return_value=0), self.assertRaises(Review):
            self.persisted()
        for bad in [
            "http://host/v1/file",
            "https://user:password@host/x",
            "https://host/../x",
            "https://host/latest/file",
            "https://host/path?token=a",
            "https://host/x#frag",
            "https://host\\bad/path",
            "file:///tmp/binary",
            "https://host/path\n",
        ]:
            with self.subTest(bad=bad), patch.dict(os.environ, BA_FFPROBE_URL=bad), self.assertRaises(Review):
                codec25.program("ffmpeg")
        for key, bad in [
            ("BA_FFPROBE_SHA256", ""),
            ("BA_FFMPEG_SHA256", "gzip"),
            ("BA_FFMPEG_DIR", "../tmp"),
            ("BA_FFMPEG_AUTO_DOWNLOAD", "yes"),
        ]:
            with patch.dict(os.environ, {key: bad}), self.assertRaises(Review):
                codec25.program("ffprobe")
        with self.assertRaises(Review):
            tools.ensure("shell")
        self.session.assert_not_called()

    def test_untrusted_second_binary_blocks_entire_pair_and_backs_off(self):
        self.data["ffprobe"] += b"modified"
        with self.assertRaisesRegex(Review, "SHA-256"):
            codec25.program("ffmpeg")
        self.assertEqual([f for f in self.root.iterdir() if f.is_dir()], [])
        self.raw_run.assert_not_called()
        with self.assertRaisesRegex(Review, "15 Minuten"):
            codec25.program("ffprobe")
        self.assertEqual(self.http.get.call_count, 2)
        self.configure("ffprobe")
        with patch.object(tools.time, "time", return_value=tools.time.time() + 901):
            self.assertTrue(Path(codec25.program("ffmpeg")).is_file())

    def test_stream_and_protocol_limits(self):
        for status, headers in [
            (302, {}),
            (200, {"Content-Encoding": "gzip"}),
            (200, {"Content-Length": "1"}),
            (200, {"Content-Length": str(tools.LIMIT + 1)}),
        ]:
            self.status, self.headers = status, headers
            with self.subTest(headers=headers), self.assertRaises(Review):
                tools._fetch(
                    self.root / str(self.http.get.call_count),
                    os.environ["BA_RSGAIN_URL"],
                    os.environ["BA_RSGAIN_SHA256"],
                )
        self.headers = {}
        with patch.object(tools, "LIMIT", 1), self.assertRaises(Review):
            codec25.program("rsgain")
        self.raw_run.assert_not_called()

    def test_tampering_is_not_silently_overwritten(self):
        exe = Path(codec25.program("rsgain"))
        exe.chmod(0o700)
        exe.write_bytes(self.magic + b"unknown")
        exe.chmod(0o500)
        with self.assertRaisesRegex(Review, "SHA-256"):
            codec25.program("rsgain")
        exe.unlink()
        exe.symlink_to(self.root / "elsewhere")
        with self.assertRaises(Review):
            codec25.program("rsgain")
        self.assertEqual(self.http.get.call_count, 1)
        self.assertEqual(self.raw_run.call_count, 1)

    def test_invalid_second_version_retains_previous_generation(self):
        old = Path(codec25.program("ffmpeg"))
        self.data["ffmpeg"] += b"new"
        with patch.dict(os.environ, BA_FFMPEG_SHA256=hashlib.sha256(self.data["ffmpeg"]).hexdigest()):
            self.raw_run.side_effect = subprocess.CalledProcessError(1, "ffmpeg")
            with self.assertRaises(Review):
                codec25.program("ffmpeg")
        self.assertEqual(old, Path(codec25.program("ffmpeg")))
        self.assertEqual([f for f in self.root.iterdir() if f.is_dir()], [old.parent])

    def test_symlinks_writable_dirs_and_scripts_rejected(self):
        link = self.root / "alias"
        link.symlink_to(self.root)
        with patch.dict(os.environ, BA_RSGAIN_DIR=str(link)), self.assertRaises(Review):
            codec25.program("rsgain")
        self.root.chmod(0o770)
        with self.assertRaises(Review):
            codec25.program("rsgain")
        self.session.assert_not_called()
        self.root.chmod(0o700)
        self.data["rsgain"] = b"#!/bin/sh\nexit 0\n"
        with (
            patch.dict(os.environ, BA_RSGAIN_SHA256=hashlib.sha256(self.data["rsgain"]).hexdigest()),
            self.assertRaises(Review),
        ):
            codec25.program("rsgain")
        self.raw_run.assert_not_called()

    def test_managed_worker_never_downgrades_explicit_mode_on_incomplete_package(self):
        with patch.dict(sys.modules, {"codec25_tools": None}), self.assertRaises(Review):
            music_audio.tool("ffmpeg")
        self.session.assert_not_called()

    def test_new_pins_create_new_generation_with_rollback(self):
        prior = Path(codec25.program("ffmpeg"))
        self.data["ffprobe"] += b"new"
        with patch.dict(os.environ, BA_FFPROBE_SHA256=hashlib.sha256(self.data["ffprobe"]).hexdigest()):
            new = Path(codec25.program("ffmpeg"))
            self.assertNotEqual(prior.parent, new.parent)
            self.assertEqual((new.parent / "ffprobe").read_bytes(), self.data["ffprobe"])
        self.assertEqual(Path(codec25.program("ffmpeg")), prior)
        self.assertEqual(self.http.get.call_count, 4)

    def test_http_exception_and_timeout_sanitized(self):
        self.http.get.side_effect = tools.requests.RequestException("private URL")
        with self.assertRaises(Review) as result:
            codec25.program("rsgain")
        self.assertNotIn("private URL", str(result.exception))
        self.raw_run.assert_not_called()
        self.http.get.side_effect = self.fetch
        with patch.object(tools.time, "monotonic", side_effect=[0, 181]), self.assertRaises(Review):
            codec25.program("ffmpeg")
        self.raw_run.assert_not_called()

    def test_gate_allows_single_publisher(self):
        def concurrent(url, **options):
            with self.assertRaisesRegex(Review, "bereits"):
                codec25.program("ffprobe")
            return self.fetch(url, **options)

        self.http.get.side_effect = concurrent
        self.assertTrue(Path(codec25.program("ffmpeg")).exists())
        self.assertEqual(self.http.get.call_count, 2)
