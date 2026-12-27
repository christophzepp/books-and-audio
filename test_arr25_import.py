"""Exercise the Arr approval, mapped re-evaluation and actual copy-based music worker offline."""

import copy
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import arr23
import arr25_import
import music22
import test_arr23
import test_music22
from music_audio import Review


class Mapping(unittest.TestCase):
    def setUp(self):
        engine = self.engine = test_arr23.Engine()
        engine.setUp()
        self.addCleanup(engine.doCleanups)
        self.runner = arr23._run
        self.stub = engine.stub()
        engine.value.update(tool="import_download", target="lidarr:SAB_1")
        engine.install()
        cfg = engine.ops.get(arr23.CONFIG)
        cfg["catalog"]["tools"].append({"name": "import_download"})
        engine.ops.put(arr23.CONFIG, cfg)
        self.ctx = engine.ctx
        case = self.case = test_music22.MusicTest()
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.service = case.service
        self.judgments = []
        self.change = None
        self.unmatched = True
        net = patch("music_lidarr.request", side_effect=self.request)
        net.start()
        self.addCleanup(net.stop)
        music22.handle(
            "save",
            dict(
                enabled=True,
                url=engine.cfg["url"],
                sab_url="http://sab",
                key=engine.cfg["credential"],
                sab_key="simulated",
                gate_confirmed=True,
                sole_owner=True,
            ),
            self.ctx,
        )
        self.mapping = [dict(path="First.flac", album_id="3")]
        self.params = dict(
            revision=2,
            name="import_download",
            args=dict(service="lidarr", download_id="SAB_1", mapping=self.mapping),
        )

    def request(self, url, params, headers, data=None, **kwargs):
        result = self.service.request(url, params, headers, data, **kwargs)
        if url.endswith("/manualimport"):
            if data is not None:
                self.judgments.append(data)
                if self.change:
                    self.change(result)
            elif self.unmatched:
                result[0].update(
                    album=None,
                    artist=None,
                    albumReleaseId=None,
                    tracks=[],
                    rejections=[dict(reason="No album")],
                )
        return result

    def seed(self, tested=True):
        music22.tick(self.ctx)
        with music22.database(self.ctx) as db:
            if tested:
                db.put("tested", music22.digest(db.config))
            self.job = next(db.jobs())
            self.assertEqual(
                self.job["status"], "review" if self.unmatched else "ready", self.job["reason"]
            )

    def saved(self):
        with music22.database(self.ctx) as db:
            return db.job(self.job["id"])

    def preview(self):
        result = self.engine.call("preview", **self.params)
        self.assertIn("ticket", result, result)
        return dict(self.params, agree=True, ticket=result["ticket"], target=result["value"]["target"])

    def approve(self):
        result = self.engine.call("apply", **self.preview())
        self.assertTrue(result["value"]["queued"])
        self.assertEqual(self.saved()["status"], "approved")
        self.assertFalse(self.service.bodies)

    @unittest.skipUnless(test_music22.CODECS, "ffmpeg and mutagen required")
    def test_map_recheck_copy_and_confirm_history(self):
        self.case.path.unlink()
        test_music22.generate(self.case.path)
        before = self.case.path.read_bytes()
        self.seed()
        self.approve()
        music22.tick(self.ctx)
        self.assertEqual(self.saved()["status"], "sent", self.saved()["reason"])
        self.assertEqual(len(self.judgments), 4)
        for (request,) in self.judgments:
            self.assertEqual(
                (request["albumId"], request["artistId"], request["downloadId"]), (3, 2, "SAB_1")
            )
            self.assertNotIn("trackIds", request)
            self.assertNotIn("albumReleaseId", request)
            self.assertFalse(request["replaceExistingFiles"])
        (body,) = self.service.bodies
        self.assertEqual(body["name"], "ManualImport")
        self.assertEqual(body["importMode"], "copy")
        self.assertFalse(body["replaceExistingFiles"])
        (item,) = body["files"]
        self.assertTrue(item["path"].startswith("/ssd_downloads/books-audio/"))
        self.assertTrue(item["disableReleaseSwitching"])
        self.assertEqual(item["trackIds"], [4])
        self.assertNotIn("downloadId", item)
        self.service.ready = True
        music22.tick(self.ctx)
        self.assertEqual(self.saved()["status"], "verified", self.saved()["reason"])
        self.assertEqual(before, self.case.path.read_bytes())

    def test_requires_existing_trial_and_unambiguous_album(self):
        self.seed(tested=False)
        with self.assertRaises(Review):
            self.preview()
        self.assertFalse(self.judgments)
        with music22.database(self.ctx) as db:
            db.put("tested", music22.digest(db.config))
        for mapping in (
            [self.mapping[0]] * 2,
            [dict(path="First.flac", album_id="4")],
            [dict(path="../First.flac", album_id="3")],
        ):
            self.params["args"]["mapping"] = mapping
            with self.assertRaises(Review):
                self.preview()
        self.assertFalse(self.service.bodies)

    def test_failed_or_changed_verdict_before_acceptance(self):
        self.seed()
        for change in (
            lambda r: r.clear(),
            lambda r: r[0].update(rejections=["rejected"]),
            lambda r: r[0].update(albumReleaseId=8),
            lambda r: r[0].update(album={"id": 7}),
            lambda r: r[0].update(downloadId="foreign"),
            lambda r: r[0].update(path="/original"),
        ):
            self.change = None
            params = self.preview()
            self.change = change
            with self.assertRaises(Review):
                self.engine.call("apply", **params)
        self.assertEqual(self.saved()["status"], "review")
        self.assertFalse(self.service.bodies)

    def test_lost_permission_stops_already_authorized_job(self):
        self.seed()
        self.approve()
        self.engine.call("toggle", revision=2, enabled=False)
        music22.tick(self.ctx)
        self.assertEqual(self.saved()["status"], "review")
        self.assertNotIn("arr25_mapping", self.saved())
        self.assertFalse(self.service.bodies)

    def test_existing_receipts_keep_priority(self):
        self.seed()
        self.approve()
        with music22.database(self.ctx) as db:
            db.save(dict(id="previous"), "uncertain", "Beleg noch offen")
        with patch.object(music22, "reconcile") as settle:
            music22.tick(self.ctx)
        self.assertEqual(settle.call_args.args[3]["id"], "previous")
        self.assertEqual(self.saved()["status"], "approved")
        self.assertFalse(self.service.bodies)

    def test_changed_source_before_confirmation_requires_rescan(self):
        self.seed()
        params = self.preview()
        self.case.path.write_bytes(b"replacement")
        with self.assertRaises(Review):
            self.engine.call("apply", **params)
        self.assertEqual(self.saved()["status"], "review")
        self.assertFalse(self.service.bodies)

    def test_revoke_during_final_album_recheck(self):
        self.seed()
        self.approve()
        self.change = lambda r: self.engine.call("toggle", revision=2, enabled=False)
        music22.tick(self.ctx)
        self.assertIn("Arr-Freigabe", self.saved()["reason"])
        self.assertFalse(self.service.bodies)

    def test_recheck_at_worker_and_no_fallback_to_unmapped_data(self):
        self.seed()
        self.approve()
        self.change = lambda r: r[0].update(tracks=[dict(self.service.track, id=6)])
        music22.tick(self.ctx)
        self.assertEqual(self.saved()["status"], "review")
        self.assertNotIn("arr25_mapping", self.saved())
        self.assertFalse(self.service.bodies)

    def test_no_mapping_uses_existing_approval(self):
        self.unmatched = False
        self.params["args"].pop("mapping")
        self.seed()
        self.approve()
        self.assertNotIn("arr25_mapping", self.saved())
        self.assertFalse(self.judgments)

    def test_arr_original_maps_only_after_explicit_approval(self):
        if not (Path(self.ctx.get("arr_test_engine", arr23.HOME)) / "node_modules").is_dir():
            self.skipTest("Original-Engine benötigt npm ci in third_party/arr-mcp")
        calls = []
        fixture = self

        class FakeLidarr(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_GET(self):
                path = self.path.split("?")[0]
                calls.append((self.command, path))
                data = (
                    json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                    if self.command == "POST"
                    else None
                )
                result = json.dumps(fixture.request("http://mock" + path, None, {}, data)).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(result)))
                self.end_headers()
                self.wfile.write(result)

            do_POST = do_GET

        server = ThreadingHTTPServer(("127.0.0.1", 0), FakeLidarr)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.stub.side_effect = self.runner
        cfg = self.engine.ops.get(arr23.CONFIG)
        url = "http://127.0.0.1:" + str(server.server_port)
        cfg["services"]["lidarr"]["url"] = url
        self.engine.ops.put(arr23.CONFIG, cfg)
        music22.handle(
            "save",
            dict(
                enabled=True,
                url=url,
                sab_url="http://sab",
                key=self.engine.cfg["credential"],
                sab_key="simulated",
                gate_confirmed=True,
                sole_owner=True,
            ),
            self.ctx,
        )
        self.seed()
        self.approve()
        self.assertIn(("POST", "/api/v1/manualimport"), calls)
        self.assertNotIn(("POST", "/api/v1/command"), calls)

    def test_same_basename_is_ambiguous(self):
        original = self.service.request("http://fake/api/v1/manualimport", None, {})[0]
        other = copy.deepcopy(original)
        other["path"] = other["path"].replace("/First.flac", "/CD2/First.flac")
        entries = {"First.flac": [1, 1, original["size"]]}
        with self.assertRaisesRegex(Review, "mehrdeutig"):
            arr25_import.locate([original, other], self.mapping, self.service.row, entries)
