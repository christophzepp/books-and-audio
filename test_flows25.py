import http.cookies
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

from cryptography.fernet import Fernet

import admin_web as web
import beets_archives25
import decision25
import discovery24_queue
import music22
import music_metadata
import runtime22
import test_admin_web as fixtures
from music_audio import Review
from operations22 import Operations


class Workflows(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        ops = Operations(self.root / "ops", Fernet.generate_key())
        self.ctx = dict(runtime22.context(ops), media_allowed=lambda: True)
        con = sqlite3.connect(":memory:", isolation_level=None)
        self.addCleanup(con.close)
        self.db = music22.Store(con)
        self.db.config.update(inbox="/incoming", max_mb=4)
        staging = self.root / "nvme"
        staging.mkdir()
        for attr, path in [("STAGE", staging), ("DOWNLOADS", self.root)]:
            p = patch.object(music22, attr, path)
            p.start()
            self.addCleanup(p.stop)

    def test_inventory(self):
        import arr23

        ctx = dict(
            self.ctx, host=lambda req: dict(containers=["media/jellyfin", "tv/sonarr-2", "bad/unknown"])
        )
        data = arr23.handle("inventory", {"revision": 0}, ctx)
        self.assertEqual(
            {v["url"] for v in data["candidates"]}, {"http://jellyfin:8096", "http://sonarr-2:8989"}
        )
        data = arr23.handle(
            "inventory",
            dict(
                revision=0,
                records=[["jellyseerr", "http://192.168.10.2:5055"], ["plex", "http://10.1.1.2"]],
                network="192.168.10.0/24",
            ),
            ctx,
        )
        self.assertEqual([v["kind"] for v in data["candidates"]], ["seerr"])
        for wrong in [dict(network="0.0.0.0/0"), dict(records=[["plex", "https://user:pass@domain.local"]])]:
            with self.assertRaises(ValueError):
                arr23.handle("inventory", dict(revision=0, **wrong), ctx)

    def test_activity(self):
        import time

        import activity25
        import music_care
        from music_audio import digest

        with music_care.database(self.ctx) as con:
            con.execute("INSERT INTO profiles VALUES (?,?)", ("sonarr", "sealed"))
            con.execute("INSERT INTO series VALUES (?,?,?,?,?)", ("sonarr", digest("sealed"), 1, 12, 2))
        with music22.database(self.ctx) as db:
            row = dict(
                entry="1",
                download="abc",
                scope=digest("sealed"),
                status="suggested",
                created=int(time.time()),
                seen=int(time.time()),
            )
            db.put(discovery24_queue.STORE + "sonarr", dict(test=row, other=dict(row, scope="old")))
            activity25.confirm(db, "sonarr", digest("sealed"), "1", "abc", False)
        data = activity25.overview(self.ctx["ops"], dict(days=10))
        self.assertEqual(data["errors"], [])
        self.assertEqual(data["libraries"]["sonarr"]["checked"], 12)
        self.assertEqual(data["byService"]["sonarr"]["total"], 1)
        self.assertEqual(sum(data["byService"]["sonarr"]["trend"]["resolved"]), 1)
        self.assertTrue(data["checks"])
        with self.assertRaises(ValueError):
            activity25.overview(self.ctx["ops"], dict(days=1000))

    def stage(self, file):
        p = {"path": "/incoming/" + file}
        result = beets_archives25.inspect(self.db, self.ctx, p, False)
        self.assertEqual(len(result["files"]), 1)
        p.update(confirm=True, proof=result["proof"])
        (key,) = beets_archives25.inspect(self.db, self.ctx, p, True)["ids"]
        with self.assertRaises(Review):
            beets_archives25.inspect(self.db, self.ctx, p, True)
        self.assertEqual(music_metadata.path_of(self.db.get("audio-entry:" + key)).read_bytes(), b"sample")

    def test_zip(self):
        with zipfile.ZipFile(self.root / "titles.zip", "w") as archive:
            archive.writestr("folder/song.mp3", b"sample")
            archive.writestr("folder/image.jpg", b"image")
        self.stage("titles.zip")

    @unittest.skipUnless(shutil.which("bsdtar"), "Fixture needs bsdtar")
    def test_7zip(self):
        (self.root / "song.mp3").write_bytes(b"sample")
        subprocess.run(
            ["bsdtar", "--format", "7zip", "-cf", "test.7z", "song.mp3"], cwd=self.root, check=True
        )
        self.stage("test.7z")

    def test_zip_bad_path(self):
        with zipfile.ZipFile(self.root / "titles.zip", "w") as archive:
            archive.writestr("../outside.mp3", b"sample")
        with self.assertRaises(Review):
            beets_archives25.inspect(self.db, self.ctx, {"path": "/incoming/titles.zip"}, False)
        self.assertFalse((self.root / "outside.mp3").exists())

    @unittest.skipUnless(os.getenv("BA_TEST_ARR"), "Original arr engine")
    def test_native_arr(self):
        import time

        import arr23
        import arr_queue25
        import care24

        ctx = dict(self.ctx, arr_test_engine=os.environ["BA_TEST_ARR"])
        cfg = dict(
            id="music",
            service="lidarr",
            url="http://127.0.0.1:7777",
            enabled=True,
            name="Music",
            secret=ctx["seal"]("local-test-credential"),
            dry=True,
            epoch="revision",
            retention=30,
        )
        with music22.database(ctx) as db:
            db.put(care24.PROFILES, dict(music=cfg))
            db.put(
                care24.LOG,
                [
                    dict(
                        epoch="revision", profile="music", at=int(time.time()), event="removed", title="Album"
                    )
                ],
            )
        binding = arr23._sources(ctx)["queue/music"]
        profile = dict(links=dict(lidarr=dict(source="queue/music", signature=binding["signature"])))
        data = arr_queue25.read(ctx, profile)
        self.assertEqual(len(data), 1)
        self.assertFalse(arr_queue25.project(data, dict(kind="movie"), "get_queue"))
        self.assertEqual(arr_queue25.project(data, dict(title="Other"), "diagnose_media")[0]["events"], [])
        params = dict(
            services={"lidarr": dict(url=cfg["url"], api_key="local-test-credential")},
            primary="",
            care25=data,
        )
        # Skip any real Arr requests. The live adapter is exercised against the internal queue only.
        with_empty = dict(params, services={}, show_all=True)
        result = arr23._run(
            ctx,
            action="read",
            name="get_history",
            args={"source": "services", "limit": 1, "event_type": "deleted"},
            **with_empty,
        )
        self.assertEqual(result["value"]["items"][0]["event"], "deleted")
        self.assertIn("<<untrusted:", result["value"]["items"][0]["title"])

    def test_proof(self):
        import versions25 as checks

        for name in ("VERSION", "requirements.txt", "app.py"):
            (self.root / name).write_text("1")
        checks.build(self.root)
        self.assertTrue(checks.check(self.root)["ok"])
        (self.root / "app.py").write_text("2")
        self.assertEqual(checks.check(self.root)["changes"], ["app.py"])

    def test_prepared_import(self):
        from music_audio import digest

        self.db.config.update(enabled=True, source=True, sole_owner=True, gate_confirmed=True)
        self.db.put("tested", digest(self.db.config))
        job = dict(
            id="single",
            row={"downloadId": "test"},
            config=digest(self.db.config),
            status="ready",
            plan=dict(
                revision="valid", artist="Artist", album="Album", actions=[dict(file="track.mp3", track=15)]
            ),
        )
        with patch("music22.Lidarr"), patch("music22.refresh") as refresh:
            fn = lambda **p: decision25.lidarr(self.db, self.ctx, None, job, **p)
            proof = fn()["key"]
            job["plan"]["revision"] = "second"
            with self.assertRaises(Review):
                fn(expected=proof, confirmed=True)
            self.assertEqual(job["status"], "ready")
            fn(expected=fn()["key"], confirmed=True)
            self.assertEqual(job["status"], "approved")
            self.assertEqual(refresh.call_count, 4)
            with self.assertRaises(Review):
                fn(expected=proof, confirmed=True)

    def test_notification(self):
        cfg = decision25.settings(
            dict(action_limit=2, action_channels=["alerts"], action_base="https://localhost"),
            dict(channels=[dict(id="alerts", kind="ntfy")]),
        )
        self.ctx["ops"].put("schedule", {"reports": cfg})
        with (
            patch("notify24.send", return_value=True) as send,
            patch("music_care.profile_scopes", return_value={"sonarr": "scope"}),
            patch("music_care._profile", return_value=({}, "scope")),
        ):
            row = dict(id=4, title="first", downloadId="12345")
            item = dict(title="first", candidate="episode", cause="other", score=1, entry="123")
            observe = lambda: discovery24_queue.observe(
                self.db, self.ctx, "sonarr", "scope", {"records": [row]}, [(row, item)]
            )
            observe()
            observe()
            send.assert_called_once()
            link = send.call_args.args[2]["Ablehnen"]
            token = link.split("#decision25=")[1]
            ident, kind = decision25.verify_action_token(self.db, self.ctx, token)
            self.assertEqual(kind, "reject")
            self.assertIsNone(decision25.verify_action_token(self.db, self.ctx, "B" + token[2:]))
            expired = decision25.make_action_token(self.db, self.ctx, ident, kind, -1)
            self.assertIsNone(decision25.verify_action_token(self.db, self.ctx, expired))
            self.assertEqual(decision25.handle(self.db, self.ctx, {"token": token})["title"], "first")
            item["candidate"] = "changed"
            observe()
            cmd = dict(token=token, confirm=True)
            with self.assertRaises(Review):
                decision25.handle(self.db, self.ctx, cmd)
            item["candidate"] = "episode"
            observe()
            self.assertEqual(decision25.handle(self.db, self.ctx, cmd)["outcome"], "Abgelehnt")
            with self.assertRaises(Review):
                decision25.handle(self.db, self.ctx, cmd)


class Forms(unittest.TestCase):
    request = fixtures.WebTests.request
    bootstrap = fixtures.WebTests.bootstrap
    tearDown = fixtures.WebTests.tearDown

    def setUp(self):
        fixtures.WebTests.setUp(self)
        self.server.operations = Operations(self.root / "ops", Fernet.generate_key())
        self.bootstrap()

    def submit(self, **params):
        msg = urlencode(dict(csrf=self.jar[web.CSRF_COOKIE], **params)).encode()
        heads = "Host: 127.0.0.1:8790\r\nOrigin: http://127.0.0.1:8790\r\nContent-Type: application/x-www-form-urlencoded\r\n"
        cookie = "; ".join(k + "=" + v for k, v in self.jar.items())
        raw = (
            f"POST /media HTTP/1.1\r\n{heads}Cookie: {cookie}\r\nContent-Length: {len(msg)}\r\n\r\n".encode()
            + msg
        )
        socket = fixtures.Socket(raw)
        web.AdminHandler(socket, ("127.0.0.1", 1000), self.server)
        result = bytes(socket.output).decode()
        for header in result.split("\r\n\r\n", 1)[0].split("\r\n"):
            if header.lower().startswith("set-cookie:"):
                jar = http.cookies.SimpleCookie(header.split(":", 1)[1].strip())
                for k, v in jar.items():
                    self.jar[k] = v.value
        self.assertIn(" 200 ", result[:50], result[:300])
        return result

    def test_server_rendered_dashboard(self):
        import arr23

        service = dict(url="http://example.test", api_key="secret-test-only")
        ops = self.server.operations
        cfg = dict(
            arr23.DEFAULT,
            revision=7,
            enabled=True,
            services={"lidarr": service},
            catalog={"tools": [{"name": "get_stack_health"}]},
        )
        ops.put(arr23.CONFIG, cfg)
        health = {
            "services": [{"service": "lidarr", "ok": True}],
            "scans": [{"service": "lidarr", "running": True, "lastCompleted": "2026-10-10"}],
            "disks": {"items": [{"services": ["lidarr"], "freeSpace": 2147483648}]},
            "failures": {"items": [{"service": "lidarr", "message": "<script>secret-test-only</script>"}]},
        }
        with patch("arr23._run", return_value={"value": health}) as run, patch("arr23._media"):
            self.request("GET", "/media")
            run.assert_not_called()
            page = self.submit(action="health", revision=7)
            self.assertIn("2.0 GiB", page)
            self.assertIn("2026-10-10", page)
            self.assertNotIn("secret-test-only", page)
            self.assertIn("&lt;script&gt;", page)
            self.assertIn("get_stack_health", self.submit(action="logs", revision=7))
            self.assertIn("Schreibvorgänge", self.submit(action="audit", revision=7))
            self.submit(action="remove", revision=6, service="lidarr", agree="on")
            self.submit(action="remove", revision=7, service="lidarr")
            self.assertEqual(ops.get(arr23.CONFIG), cfg)
            self.submit(action="toggle", revision=7, enabled="no", agree="on")
            self.assertFalse(ops.get(arr23.CONFIG)["enabled"])
            self.assertIn(
                "Profil entfernt", self.submit(action="remove", revision=8, service="lidarr", agree="on")
            )
            self.assertFalse(ops.get(arr23.CONFIG)["services"])
            self.assertIn("Abgemeldet", self.submit(action="logout"))
            self.assertIn(b'name="username"', self.request("GET", "/media")[1])

    @unittest.skipUnless(os.getenv("BA_TEST_ARR"), "Original arr engine")
    @patch("arr23.HOME", os.getenv("BA_TEST_ARR"))
    def test_login_and_yaml(self):
        import html

        self.jar.clear()
        code, page, _ = self.request("GET", "/media")
        self.assertEqual(code, 200)
        self.assertIn(b'name="username"', page)
        body = self.submit(action="login", username="Testuser", password="valid-password-long", code="")
        text = html.unescape(re.search(r"<textarea[^>]*>(.*?)</textarea>", body, re.S)[1])
        revision = re.search('name="revision" value="([0-9]+)"', body)[1]
        bad = self.submit(action="validateYaml", revision=revision, yaml="<script>alert(1)</script>")
        self.assertNotIn("<script>", bad)
        preview = self.submit(action="validateYaml", revision=revision, yaml=text)
        self.assertIn('name="proof"', preview, preview[:1000])
        proof = re.search('name="proof" value="([^"]+)"', preview)[1]
        self.assertIn(
            "gespeichert",
            self.submit(action="applyYaml", revision=revision, yaml=text, agree="on", proof=proof),
        )
