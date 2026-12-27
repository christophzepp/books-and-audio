"""Synthetic master selection, transport and worker tests. No real network or media files."""

import io
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch, MagicMock

from cryptography.fernet import Fernet
from operations22 import Operations
import livetv26 as tv

URL = "https://sender.example/test/master.m3u8"
OTHER = "https://new.example/path/master.m3u8"
MASTER = """#EXTM3U
#EXT-X-VERSION:4
#EXT-X-INDEPENDENT-SEGMENTS
#EXT-X-SESSION-DATA:DATA-ID="metadata",URI="relative/info"
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="sound",NAME="DE",URI="../audio/list.m3u8"
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="noise",NAME="DE",URI="other/list.m3u8"
#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="sub",NAME="DE",URI="sub.m3u8"
#EXT-X-STREAM-INF:BANDWIDTH=4000,RESOLUTION=3840x2160,CODECS="avc1.44"
ultra.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=4000,RESOLUTION=1920x1080,CODECS="hvc1.44"
other.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=1000,RESOLUTION=1280x720,CODECS="avc1.42"
base.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=3000,RESOLUTION=1920x1080,FRAME-RATE=25,CODECS="avc3.50"
slow.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=2000,RESOLUTION=1920x1080,FRAME-RATE=50,CODECS="avc1.564,mp4a.40.2",AUDIO="sound",SUBTITLES="sub"
hd.m3u8
"""


def channel(n=1):
    return dict(
        name="Test " + str(n),
        slug="test-" + str(n),
        epg_id=f"epg-{n}",
        channel_number=n,
        expected_height=1080,
        logo="https://logos.example/test.png",
        master_url=URL if n == 1 else OTHER,
    )


class Offline(unittest.TestCase):
    def setUp(self):
        for name in ("getaddrinfo", "socket", "create_connection"):
            self.guard = patch.object(
                tv.socket, name, side_effect=AssertionError("network forbidden")
            )
            self.guard.start()
            self.addCleanup(self.guard.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.path = self.base / "channels.json"
        self.path.write_text(json.dumps([channel(), channel(2)]))
        self.env = patch.dict(
            os.environ,
            {
                "BA_LIVETV": "1",
                "BA_LIVETV_BIND": "test-hd",
                "BA_LIVETV_PORT": "8080",
                "BA_LIVETV_CHANNELS": str(self.path),
                "BA_LIVETV_EXTRA_HOSTS": "",
            },
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        self.ops = Operations(self.base / "settings", Fernet.generate_key())

    def post(self, action, **kw):
        return tv.handle(action, kw, self.ops)

    def form(self):
        view = self.post("preview")
        return dict(
            ticket=view["ticket"],
            revision=view["revision"],
            enabled=True,
            selected=["test-1"],
            cache=30,
            stale=300,
            timeout=12,
        )

    def test_select_master_original_avc_hd_and_groups(self):
        selected = tv.select_master(MASTER, URL).decode()
        self.assertIn("https://sender.example/test/hd.m3u8\n", selected)
        self.assertIn('URI="https://sender.example/audio/list.m3u8"', selected)
        self.assertIn('URI="https://sender.example/test/sub.m3u8"', selected)
        self.assertIn('URI="https://sender.example/test/relative/info"', selected)
        self.assertEqual(selected.count("#EXT-X-STREAM-INF"), 1)
        self.assertNotIn("noise", selected)
        self.assertNotIn("ultra", selected)
        self.assertNotIn("slow", selected)
        self.assertNotIn("hvc1", selected)

    def test_reject_broken_and_unusable_qualities(self):
        for body in (
            "#EXTM3U\n#EXTINF:4,\nclip.ts",
            MASTER.replace("avc", "av01"),
            MASTER.replace('AUDIO="sound"', 'AUDIO="gone"'),
            MASTER.replace("FRAME-RATE=25", "FRAME-RATE=nan"),
            MASTER.replace("hd.m3u8", "{$var}"),
            MASTER + "#EXT-X-STREAM-INF:BANDWIDTH=2\n",
            MASTER.replace("BANDWIDTH=2000", "BANDWIDTH=2000,BANDWIDTH=3000"),
            "a" * (tv.MAX_BYTES + 1),
        ):
            with self.assertRaises(tv.InvalidMaster):
                tv.select_master(body, URL)

    def test_freshness_stale_and_expiry(self):
        clock = [0]
        body = tv.select_master(MASTER, URL)
        fetch = MagicMock(side_effect=[body, ValueError(), ValueError()])
        cache = tv.MasterCache({"hd": URL}, fetch, lambda: clock[0])
        self.assertEqual(cache.get("hd"), body)
        clock[0] = 29
        self.assertEqual(cache.get("hd"), body)
        fetch.assert_called_once()
        with self.assertLogs("livetv-hd", level="WARNING") as logs:
            clock[0] = 300
            self.assertEqual(cache.get("hd"), body)
            clock[0] = 301
            with self.assertRaises(ValueError):
                cache.get("hd")
        self.assertNotIn("sender.example", str(logs.output))
        with self.assertRaises(KeyError):
            cache.get("../../clip")

    def test_disabled_default_and_approval_preserves_privacy(self):
        status = self.post("status")
        self.assertFalse(status["enabled"])
        self.assertNotIn("ticket", status)
        view = self.post("preview")
        self.assertFalse(view["approved"])
        self.assertNotIn("example", json.dumps(view))
        req = self.form()
        with self.assertRaises(ValueError):
            self.post("apply", **req, url=URL)
        self.assertTrue(self.post("apply", **req)["approved"])
        with self.assertRaises(ValueError):
            self.post("apply", **req)
        req.pop("ticket")
        req.update(stale=0, revision=1)
        self.assertEqual(self.post("configure", **req)["stale"], 0)
        self.assertNotIn("sender.example", json.dumps(self.ops.get(tv.KEY)))
        self.path.unlink()
        self.assertFalse(self.post("disable", revision=2)["enabled"])

    def test_changed_source_new_permission_no_uncontrolled_test(self):
        self.post("apply", **self.form())
        with patch.object(
            tv, "fetch_master", return_value=tv.select_master(MASTER, URL)
        ) as fetch:
            self.assertTrue(self.post("check", slug="test-1", revision=1)["matches"])
            self.assertEqual(
                fetch.call_args.args[1], frozenset({"sender.example", "new.example"})
            )
            for bad in (
                dict(slug="test-2", revision=1),
                dict(slug="test-1", revision=1, url=OTHER),
            ):
                with self.assertRaises(ValueError):
                    self.post("check", **bad)
            os.environ["BA_LIVETV_EXTRA_HOSTS"] = "another.example"
            self.assertFalse(self.post("status")["approved"])
            with self.assertRaises(ValueError):
                self.post("check", slug="test-1", revision=1)
            fetch.assert_called_once()
        req = self.form()
        self.path.write_text(json.dumps([channel()]))
        with self.assertRaises(ValueError):
            self.post("apply", **req)

    def test_approval_values_and_host_guard(self):
        req = self.form()
        for bad in (
            dict(selected=["test-1"] * 2),
            dict(timeout=True),
            dict(revision=False),
            dict(stale=10),
            dict(enabled="true"),
            dict(cache=0),
        ):
            with self.assertRaises(ValueError):
                self.post("apply", **{**req, **bad})
        os.environ["BA_LIVETV"] = "0"
        with self.assertRaises(ValueError):
            self.post("apply", **req)
        with self.assertRaises(ValueError):
            tv.listener(self.ops, tv.DEFAULTS)

    def test_invalid_lists_symlinks_and_redaction(self):
        for data in (
            [channel(), channel()],
            [dict(channel(), epg_id="line\nbreak")],
            [dict(channel(), slug="../../admin")],
            [dict(channel(), master_url="https://user:secret@sender.example")],
            [dict(channel(), channel_number=True)],
            [dict(channel(), logo="javascript:noise")],
        ):
            self.path.write_text(json.dumps(data))
            with self.assertRaises(ValueError) as err:
                self.post("preview")
            self.assertNotIn("secret", str(err.exception))
        self.path.unlink()
        self.path.symlink_to(self.ops.db)
        self.assertFalse(self.post("status")["ready"])

    def test_redirect_rules_final_base_and_disallowed_media(self):
        with patch.object(
            tv, "request_once", side_effect=[(OTHER, None), (None, MASTER.encode())]
        ) as request:
            body = tv.fetch_master(URL, {"sender.example", "new.example"})
            self.assertIn(b"https://new.example/path/hd.m3u8", body)
            self.assertEqual(request.call_count, 2)
        for loc in (
            "https://other.example/x",
            "https://127.0.0.1/x",
            "http://sender.example/x",
            "https://user@sender.example/x",
            "https://sender.example:8443/x",
            "https://[::1]/x",
            r"https://sender.example\@blocked.example",
            "/x%0d",
        ):
            with (
                patch.object(tv, "request_once", return_value=(loc, None)) as request,
                self.assertRaises(tv.InvalidMaster),
            ):
                tv.fetch_master(URL)
            request.assert_called_once()
        with (
            patch.object(tv, "request_once", return_value=(URL, None)) as request,
            self.assertRaises(tv.InvalidMaster),
        ):
            tv.fetch_master(URL)
        self.assertEqual(request.call_count, 4)
        with (
            patch.object(
                tv,
                "request_once",
                return_value=(None, MASTER.replace("hd.m3u8", OTHER).encode()),
            ),
            self.assertRaises(tv.InvalidMaster),
        ):
            tv.fetch_master(URL)

    def test_private_mixed_and_rebinding_dns(self):
        for ip in (
            "0.0.0.0",
            "10.2.3.4",
            "127.0.0.1",
            "169.254.169.254",
            "172.23.0.4",
            "192.168.10.1",
            "224.1.1.1",
        ):
            with (
                patch.object(
                    tv.socket,
                    "getaddrinfo",
                    return_value=[
                        (0, 0, 0, 0, (ip, 443)),
                        (0, 0, 0, 0, ("8.8.8.8", 443)),
                    ],
                ),
                self.assertRaises(tv.InvalidMaster),
            ):
                tv.addresses("sender.example")
        with (
            patch.object(
                tv.socket, "getaddrinfo", return_value=[(0, 0, 0, 0, ("8.8.8.8", 443))]
            ) as dns,
            patch.object(tv.socket, "socket") as sock,
            patch.object(tv.http.client, "HTTPSConnection") as conn,
        ):
            c = conn.return_value

            def connect():
                c.sock = c._create_connection(None)

            c.connect.side_effect = connect
            answer = c.getresponse.return_value.__enter__.return_value
            answer.getheader.return_value = "identity"
            answer.status = 200
            answer.length = None
            answer.isclosed.side_effect = [False, True]
            answer.read1.return_value = MASTER.encode()
            self.assertIn(b"hd.m3u8", tv.fetch_master(URL))
            self.assertEqual(conn.call_args.args[0], "sender.example")
            dns.assert_called_once()
            sock.return_value.connect.assert_called_once_with(("8.8.8.8", 443))
            c.close.assert_called_once()
            c.request.assert_called_once()

    def test_http_head_health_playlist_and_cache(self):
        rows, _, _ = tv.catalogue()
        cache = tv.MasterCache(
            {"test-1": URL}, fetcher=lambda _: tv.select_master(MASTER, URL)
        )
        handler = tv.make_handler(cache, tv.m3u(rows, ["test-1"]))

        def get(target, method="GET"):
            conn = MagicMock()
            conn.makefile.return_value = io.BytesIO(
                (method + " " + target + " HTTP/1.0\r\n\r\n").encode()
            )
            handler(conn, ("192.168.1.2", 2000), object())
            return b"".join(call.args[0] for call in conn.sendall.call_args_list)

        self.assertIn(b"200 OK", get("/health"))
        self.assertIn(b"http://test-hd:8080/channels/test-1.m3u8", get("/channels.m3u"))
        self.assertNotIn(b"test-2", get("/channels.m3u"))
        self.assertIn(b"hd.m3u8", get("/channels/test-1.m3u8"))
        self.assertEqual(
            get("/channels/test-1.m3u8", "HEAD").split(b"\r\n\r\n")[1], b""
        )
        for path in (
            "/channels/test-1.m3u8?x=1",
            "/channels/test-2.m3u8",
            "/segments/test.ts",
            "/health#x",
        ):
            self.assertIn(b"404 Not Found", get(path))

    def test_worker_lifecycle_isolated_without_listening(self):
        self.post("apply", **self.form())
        stop = threading.Event()
        with (
            patch.object(tv, "addresses", return_value=["172.18.0.8"]),
            patch.object(tv, "PrivateServer") as server,
        ):
            server.return_value.handle_request.side_effect = stop.set
            tv.run(self.ops, stop)
            self.assertEqual(server.call_args.args[0], ("172.18.0.8", 8080))
            server.return_value.server_close.assert_called_once()
            self.assertTrue(tv.healthy(self.ops, os.getpid()))
            self.assertFalse(tv.healthy(self.ops, 1 + os.getpid()))
            self.assertFalse(server.return_value.active.is_set())
            self.ops.put(
                tv.BEAT, dict(pid=os.getpid(), at=time.time() - 90, state="online")
            )
            self.assertFalse(tv.healthy(self.ops, os.getpid()))

    def test_timing_and_selected_channels_persist_across_restart(self):
        rows = [channel(n) for n in range(1, 21)]
        for n, row in enumerate(rows):
            row["master_url"] = f"https://sender-{n % 19}.example/x.m3u8"
        self.path.write_text(json.dumps(rows))
        key = Fernet.generate_key()
        self.ops = Operations(self.base / "fresh", key)
        req = self.form()
        req.update(cache=60, stale=120, selected=["test-1", "test-3", "test-12"])
        stored = self.post("apply", **req)
        self.assertEqual(stored["count"], 19)
        self.ops = Operations(self.base / "fresh", key)
        self.assertEqual(self.post("status"), stored)
        data, _, _ = tv.catalogue()
        self.assertEqual(tv.m3u(data, req["selected"]).count(b"#EXTINF"), 3)
        self.ops.put(
            tv.BEAT, dict(pid=os.getpid(), at=time.time(), state="online", revision=1)
        )
        self.assertTrue(self.post("status")["online"])
        self.path.unlink()
        self.assertFalse(self.post("status")["online"])

    def test_disabled_worker_no_bind_or_request(self):
        class Once:
            done = False

            def is_set(self):
                return self.done

            def wait(self, _):
                self.done = True

        with (
            patch.object(tv, "listener") as listener,
            patch.object(tv, "fetch_master") as fetch,
        ):
            tv.run(self.ops, Once())
            self.assertEqual(self.ops.get(tv.BEAT)["state"], "paused")
            self.assertTrue(tv.healthy(self.ops, os.getpid()))
            listener.assert_not_called()
            fetch.assert_not_called()

    def test_only_unique_private_bindings(self):
        for inputs in (["127.0.0.1"], ["8.8.8.8"], ["172.20.0.2", "172.20.0.3"]):
            with (
                patch.object(
                    tv.socket,
                    "getaddrinfo",
                    return_value=[(0, 0, 0, 0, (ip, 443)) for ip in inputs],
                ),
                self.assertRaises(tv.InvalidMaster),
            ):
                tv.addresses("test-hd", private=True)
        for setting in ("0.0.0.0", "127.0.0.1", "example.net", "::"):
            os.environ["BA_LIVETV_BIND"] = setting
            with self.assertRaises(ValueError):
                tv.endpoint()
