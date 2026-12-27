"""No live service access. Original media generated here for tests."""

import shutil
import subprocess
import time
import unittest
from unittest.mock import MagicMock, patch

import music22
import music_discovery
import music_transfer25 as delivery
import test_music_transfer22 as original


class Transfer(unittest.TestCase):
    def setUp(self):
        self.case = original.Transfers()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.case.enable("dabmusic", "invidious")
        self.invoke = self.case.invoke
        self.ctx = self.case.ctx
        self.data = [{"id": str(n), "title": f"Audio {n}", "artist": "Artist"} for n in (1, 2)]
        self.server = self.enterContext(patch.object(delivery.requests, "Session"))
        self.http = self.server.return_value.__enter__.return_value
        self.raw = b"data"
        self.setupRemote()
        self.agree()
        self.calls = []
        self.remote = self.enterContext(patch.object(delivery, "request", side_effect=self.read))

    def setupRemote(self, mime="audio/mpeg"):
        h = self.http.head.return_value.__enter__.return_value
        h.status_code = 200
        h.headers = {"Content-Length": len(self.raw), "Content-Type": mime, "ETag": "verified"}

        def get(url, **kw):
            self.assertFalse(kw["allow_redirects"])
            self.assertNotIn("Authorization", kw["headers"])
            reply = MagicMock()
            r = reply.__enter__.return_value
            r.headers = h.headers.copy()
            if "Range" in kw["headers"]:
                lo, hi = map(int, kw["headers"]["Range"][6:].split("-"))
                body = self.raw[lo : hi + 1]
                r.status_code = 206
                r.headers.update(
                    {"Content-Range": f"bytes {lo}-{hi}/{len(self.raw)}", "Content-Length": len(body)}
                )
            else:
                body = self.raw
                r.status_code = 200
            r.iter_content.return_value = [body]
            return reply

        self.http.get.side_effect = get

    def read(self, url, params, headers):
        self.calls.append(url)
        if url.endswith("/api/track"):
            return self.data[int(params["trackId"]) - 1]
        if url.endswith("/api/stream"):
            return {"url": "/media?private=secret"}
        if url.endswith("/api/v1/videos/test"):
            return {
                "videoId": "test",
                "title": "Noise",
                "author": "Artist",
                "adaptiveFormats": [
                    {"type": 'audio/webm; codecs="opus"', "url": "/file.webm", "bitrate": 128000}
                ],
            }
        if url.endswith("/api/skipSegments"):
            return [{"category": "music_offtopic", "segment": [0.2, 0.3]}]
        raise AssertionError(url)

    def select(self):
        with patch.object(music_discovery, "request", return_value={"tracks": self.data}):
            result = self.invoke("fetch", source="dabmusic", query="Artist", mode="all")
        return {"batch": result["batch"], "source": "dabmusic", "ids": [r["id"] for r in result["rows"]]}

    def agree(self, source="dabmusic", **kw):
        cfg = self.invoke("delivery_get", source=source)
        return self.invoke(
            "delivery_save", source=source, active=True, confirm=True, revision=cfg["revision"], **kw
        )

    def queue(self, args):
        preview = self.invoke("delivery_preview", **args)
        return self.invoke("delivery_confirm", **args, authorized=True, key=preview["key"])["rows"][0]

    def tick(self, source="dabmusic"):
        with music22.database(self.ctx) as db:
            self.assertTrue(music_discovery.transfer_tick(db, self.case.api, self.ctx))
        return self.invoke("delivery_get", source=source)["rows"][0]

    def audio(self, codec):
        if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
            self.skipTest("Codecs missing")
        out = self.case.root / ("original." + codec)
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "anoisesrc=duration=2:sample_rate=48000:seed=8",
                "-metadata",
                "title=Noise",
                "-c:a",
                "libmp3lame" if codec == "mp3" else "libopus",
                str(out),
            ],
            check=True,
        )
        self.raw = out.read_bytes()
        self.setupRemote("audio/mpeg" if codec == "mp3" else "audio/webm")

    def test_hires_proof_independent_of_manifest(self):
        if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
            self.skipTest("Codecs missing")
        path = self.case.root / "hires.flac"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "anoisesrc=duration=2:sample_rate=192000:seed=8",
                "-sample_fmt",
                "s32",
                "-c:a",
                "flac",
                str(path),
            ],
            check=True,
        )
        desc = {"source_ext": "flac", "requested_rate": 192000, "requested_bits": 24}
        cfg = delivery.settings({})
        self.assertEqual(delivery.convert(self.ctx, cfg, desc, {}, path, 3 * 1048576), path)
        with self.assertRaisesRegex(ValueError, "Abtastrate"):
            delivery.convert(self.ctx, cfg, {**desc, "requested_rate": 96000}, {}, path, 3 * 1048576)

    def test_triple_codec_match_and_rejection(self):
        row = {"ref": "A", "kind": "track", "artist": "Artist", "title": "Test"}
        account = {"scope": "de", "url": "https://owner"}
        record = {"asin": "A", "streamable": True, "tags": row, "streamInfo": {"streamUrl": "/file"}}
        self.remote.side_effect = None
        self.remote.return_value = [record]
        for codec, mime in (("opus", "audio/ogg"), ("eac3", "audio/eac3")):
            profile = {"config": delivery.settings({"codec": codec})}
            self.setupRemote(mime)
            desc, _ = delivery.resolve(self.ctx, "triple", row, profile, account)
            self.assertEqual(self.remote.call_args.args[1]["codec"], codec)
            self.assertEqual(desc["output"], codec)
            self.setupRemote("audio/mpeg")
            with self.assertRaises(ValueError):
                delivery.resolve(self.ctx, "triple", row, profile, account)
        record["streamInfo"]["encrypted"] = True
        with self.assertRaisesRegex(ValueError, "ungeschützte"):
            delivery.resolve(self.ctx, "triple", row, profile, account)

    def test_triple_codec_original_verified(self):
        with self.assertRaises(ValueError):
            self.agree(codec="opus")
        if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
            self.skipTest("Codecs missing")
        for ext, codec, encoder in [("ogg", "opus", "libopus"), ("eac3", "eac3", "eac3")]:
            path = self.case.root / ("test." + ext)
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "anoisesrc=duration=2:sample_rate=48000:seed=8",
                    "-c:a",
                    encoder,
                    str(path),
                ],
                check=True,
            )
            data = path.read_bytes()
            cfg = delivery.settings({"codec": codec})
            desc = {"source_ext": ext, "output": codec}
            with self.assertRaises(ValueError):
                delivery.convert(
                    self.ctx,
                    cfg,
                    {**desc, "output": "eac3" if codec == "opus" else "opus"},
                    {},
                    path,
                    1048576,
                )
            new = delivery.convert(self.ctx, cfg, desc, {}, path, 1048576)
            self.assertEqual(new.suffix, "." + codec)
            self.assertEqual(new.read_bytes(), data)

    def test_batch_with_ranges_and_bounded_concurrency(self):
        self.audio("mp3")
        self.agree(folder="custom", parallel=2, chunks=3)
        args = self.select()
        result = self.queue(args)
        self.assertNotIn("private=secret", str(result))
        with self.assertRaises(ValueError):
            self.queue(args)
        ready = self.tick()
        self.assertEqual(ready["status"], "ready", ready)
        self.assertEqual(len(ready["entries"]), 2)
        self.assertEqual(self.http.get.call_count, 6)
        for folder in ready["entries"]:
            self.assertEqual((self.case.stage / folder / "source.mp3").read_bytes(), self.raw)
        self.assertEqual(list((self.case.stage / "delivery" / "custom").iterdir()), [])

    def test_named_persistent_download_target(self):
        import music_metadata as meta

        self.audio("mp3")
        self.agree(destination="Label A/2026", early_unlimited=True)
        self.data[0]["releaseDate"] = time.time() + 7200
        self.queue(self.select())
        ready = self.tick()
        self.assertEqual(ready["status"], "ready", ready)
        self.agree(destination="Label B")
        with music22.database(self.ctx) as db:
            for key in ready["entries"]:
                row = db.get("audio-entry:" + key)
                path = meta.path_of(row)
                self.assertEqual(path.read_bytes(), self.raw)
                self.assertEqual(
                    path, self.case.stage / "deliveries" / "Label A" / "2026" / key / "source.mp3"
                )
                self.assertEqual(meta.relative_entry(row), path.parent.relative_to(self.case.stage))
            with self.assertRaises(ValueError):
                meta.destination_root("../other", True)
            link = self.case.stage / "deliveries" / "symlink"
            link.symlink_to(self.case.root)
            with self.assertRaises(ValueError):
                meta.destination_root("symlink/misc", True)
            self.assertFalse((self.case.root / "misc").exists())

    def test_unknown_release(self):
        self.agree(require_date=True)
        with self.assertRaisesRegex(ValueError, "Erscheinungsdatum"):
            self.invoke("delivery_preview", **self.select())
        self.assertFalse(self.http.get.called)
        self.assertEqual(delivery.date_gate(2000000000, 2), 2000000000 - 172800)
        for folder in ("/mnt/other", "abc//def", "name/..", ".secret", 1, None):
            with self.assertRaises(ValueError):
                self.agree(destination=folder)

    def test_video_uses_local_conversion_and_only_explicit_permission(self):
        self.audio("webm")
        self.agree("invidious", codec="mp3", id3=3, bitrate=128, sponsor="https://owner")
        args = self.case.select(
            "invidious", [{"videoId": "test", "author": "Artist", "title": "Noise", "type": "video"}], "video"
        )
        self.queue(dict(args, source="invidious"))
        ready = self.tick("invidious")
        self.assertEqual(ready["status"], "ready", ready)
        from mutagen.mp3 import MP3

        song = MP3(self.case.stage / ready["entries"][0] / "source.mp3")
        self.assertEqual(song.tags.version[1], 3)
        self.assertGreater(song.info.length, 1.7)
        self.assertLess(song.info.length, 2.0)

    def test_block_drm_and_state_changes(self):
        args = self.select()
        preview = self.invoke("delivery_preview", **args)
        self.agree(codec="mp3")
        with self.assertRaises(ValueError):
            self.invoke("delivery_confirm", key=preview["key"], authorized=True, **args)
        self.queue(args)
        self.remote.side_effect = lambda *v: dict(self.data[int(v[1]["trackId"]) - 1], drm=True)
        self.assertEqual(self.tick()["status"], "review")
        self.assertFalse(self.http.get.called)

    def test_release_date_and_retry(self):
        self.data[0]["releaseDate"] = time.time() + 7200
        self.queue(self.select())
        with music22.database(self.ctx) as db:
            self.assertFalse(delivery.tick(db, self.ctx))
        self.assertFalse(self.http.get.called)
        self.remote.side_effect = TimeoutError()
        with patch("time.time", return_value=time.time() + 7500):
            queued = self.tick()
        self.assertEqual(queued["tries"], 1)
        self.assertEqual(queued["status"], "queued")

    def test_profile_requires_explicit_proxy_and_secret_is_not_visible(self):
        for opts in (
            {"folder": "../abc"},
            {"parallel": 5},
            {"delay_low": 5},
            {"proxy_secret": "leak:secret"},
        ):
            with self.assertRaises(ValueError):
                self.agree(**opts)
        state = self.agree(proxy_url="https://proxy", proxy_secret="user:pw")
        self.assertNotIn("user:pw", str(state))
        self.assertTrue(state["proxy_secret"])

    def test_login(self):
        r = self.http.post.return_value.__enter__.return_value
        r.status_code = 200
        r.cookies = {"session": "my-token"}
        self.assertEqual(delivery.session("https://owner", "m@example.org", "pw"), "session=my-token")
        self.assertFalse(self.http.post.call_args.kwargs["allow_redirects"])
        with self.assertRaises(ValueError):
            delivery.session("http://owner", "m@example.org", "pw")


class Artist(unittest.TestCase):
    def setUp(self):
        import test_music_discovery as t

        self.case = t.Discovery()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.api = t.Catalogue()
        get = self.api.get

        def read(route, **params):
            if route == "tag":
                return []
            if route == "rootfolder":
                return [{"path": "/data/music"}, {"path": "/data/music2"}]
            return get(route, **params)

        self.api.get = read
        self.enterContext(patch.object(music_discovery, "Lidarr", return_value=self.api))
        self.invoke = self.case.invoke
        self.params = {
            "kind": "artist",
            "term": "Test",
            "id": t.ARTIST,
            "monitor": "future",
            "search": True,
            "tag": "BookAudio",
            "root": "/data/music2",
            "quality": 4,
            "metadata": 7,
        }

    def test_create_tag_and_search_only_after_confirmation(self):
        data = self.invoke("preview", **self.params)
        self.assertFalse(self.api.writes)
        self.assertEqual(self.invoke("lookup", kind="artist", term="Test")["roots"][1], "/data/music2")
        self.invoke("add", key=data["key"], **self.params)
        self.assertEqual(self.api.writes[0], ("tag", {"label": "bookaudio"}))
        artist = self.api.writes[1][1]
        self.assertEqual(artist["tags"], [11])
        self.assertTrue(artist["monitored"])
        self.assertTrue(artist["addOptions"]["searchForMissingAlbums"])
        self.assertEqual(artist["addOptions"]["monitor"], "future")
        self.assertEqual(artist["rootFolderPath"], "/data/music2")

    def test_protect_root_and_preview(self):
        data = self.invoke("preview", **self.params)
        for changes in [{"root": "/data/other"}, {"monitor": "none"}, {"tag": "other"}]:
            with self.assertRaises(ValueError):
                self.invoke("add", key=data["key"], **(self.params | changes))
        self.assertFalse(self.api.writes)
