"""Network-free regressions for scheduled metrics, event pictures and media controls."""

import unittest
from unittest.mock import patch, Mock
import os
import test_operations22 as fixture
import test_notify24
import notify24
import reports22
import music22
import care24
import care26_jobs as jobs
import care24_rules as rules
import care24_stats as stats
import care23_seeding as seeding
import care25_transport as network
import care26_events as art
import care25_seeker
import requests

IMAGE = "https://image.tmdb.org/t/p/w500/poster123.jpg"


@patch.dict(os.environ, BA22_NOTIFY_HOSTS=test_notify24.HOSTS)
class Cases(unittest.TestCase):
    clock = fixture.Cases.clock
    host = fixture.Cases.host
    setUp = fixture.Cases.setUp

    def test_poster(self):
        for path in (
            IMAGE + "?token=example",
            IMAGE + "#ref",
            "http://example.org/a.jpg",
            "https://private/img.jpg",
            IMAGE.replace("tmdb.org", "tmdb.org.bad"),
            "/api/v3",
        ):
            self.assertFalse(art.clean(path))
        row = {
            "series": {
                "images": [
                    dict(coverType="poster", url="/image/poster", remoteUrl=IMAGE)
                ]
            }
        }
        self.assertEqual(art.artwork(row), IMAGE)
        reports = reports22.configure(
            dict(
                daily="",
                channels=[
                    dict(
                        id="orders",
                        kind="discord",
                        endpoint="https://discord.com/api/webhooks/abc/x",
                        options=dict(poster=True),
                    ),
                    dict(
                        id="nopictures",
                        kind="discord",
                        endpoint="https://discord.com/api/webhooks/abc/y",
                    ),
                ],
            ),
            {"channels": []},
        )
        self.ops.notify("episode", "Alert", "critical", event_image=art.artwork(row))
        with patch("notify24.requests.Session") as mock:
            req = mock.return_value.__enter__.return_value.request
            req.return_value.__enter__.return_value.status_code = 201
            reports22.deliver(self.ctx, dict(reports=reports), self.now)
            self.assertEqual(req.call_count, 2)
            payloads = [
                c.kwargs["json"].get("embeds", [{}])[0] for c in req.call_args_list
            ]
            self.assertEqual(payloads[0]["image"]["url"], IMAGE)
            self.assertNotIn("image", payloads[1])
            self.assertIsNone(self.ops.get("poster26.1"))

    def test_scheduled(self):
        now = int(self.clock())
        with music22.database(self.ctx) as db:
            cfg = dict(
                rules.DEFAULT,
                id="a",
                service="sonarr",
                name="Shows",
                enabled=True,
                search=True,
                format=True,
                minutes=12,
                dry=True,
            )
            db.put("care24.profiles", {"a": cfg})
            db.put(care24.key(cfg), dict(last=now - 20))
            with jobs.track("QueueCleaner"):
                pass
            with jobs.scheduled(db, now - 1):
                with self.assertRaises(RuntimeError), jobs.track("QueueCleaner"):
                    raise RuntimeError("private_url")
            result = jobs.summary(db.db, now - 3600, now)
            self.assertEqual(result["total"], 1)
            self.assertEqual(result["failed"], 1)
            self.assertNotIn("private_url", repr(result))
            self.assertEqual(
                result["byType"]["QueueCleaner"]["lastRunError"], "RuntimeError"
            )
            self.assertEqual(
                result["byType"]["Seeker"]["nextRunAt"], stats.iso(now + 700)
            )
            with jobs.scheduled(db, now), jobs.track("QueueCleaner"):
                pass
        loaded = stats.summarize(self.ops, {})
        self.assertEqual(loaded["jobs"]["total"], 2)
        self.assertIsNone(loaded["jobs"]["byType"]["QueueCleaner"]["lastRunError"])

    def test_schedule(self):
        now = int(self.clock())
        self.assertEqual(
            jobs.planned(
                dict(enabled=True, zone="Europe/Berlin", cron="3 22 * * *"), now, now
            ),
            now + 120,
        )
        self.assertEqual(
            jobs.planned(
                dict(enabled=True, zone="Europe/Berlin", quiet_from=22, quiet_to=23),
                0,
                now,
            ),
            now + 59 * 60,
        )
        self.assertIsNone(jobs.planned(dict(enabled=False), 0, now))

    def test_upgrades(self):
        now = int(self.clock())
        state = {}
        with music22.database(self.ctx) as db:
            cfg = dict(
                rules.DEFAULT,
                id="a",
                service="sonarr",
                name="Shows",
                enabled=True,
                dry=True,
            )
            db.put("care24.profiles", {"a": cfg})
            for score in [50, 40, 60]:
                care25_seeker.scores(
                    state,
                    [
                        dict(
                            id=x,
                            title="Episode " + str(x),
                            score=score,
                            profile="Main",
                            goal=100,
                        )
                        for x in range(60)
                    ],
                    now - 20,
                )
            db.put(care24.key(cfg), state)
            d = jobs.dashboard(db, now, dict(type="episode", sort="title", offset=50))
            self.assertEqual(len(d["upgrades"]), 10)
            self.assertEqual(d["total"], 60)
            self.assertEqual(d["upgrades"][0]["gain"], 20)
            self.assertEqual(jobs.dashboard(db, now, dict(q="episode 59"))["total"], 1)
            self.assertEqual(
                jobs.dashboard(db, now, dict(instance="unknown"))["total"], 0
            )

    def test_activity(self):
        with patch("care23_seeding.time.time", return_value=86400 * 12):
            self.assertEqual(
                seeding._extra(dict(last_activity=86400 * 9))["inactive"], 3
            )
            self.assertEqual(
                seeding._extra(dict(last_activity=86400 * 9, upspeed=5000))["inactive"],
                0,
            )
            for x in [None, 0, 86400 * 14]:
                self.assertNotIn("inactive", seeding._extra(dict(last_activity=x)))

    def test_transport(self):
        config = dict(network.DEFAULT, verify=False, retries=4)
        with requests.Session() as session:
            network.configure(session, public=config)
            adapter = session.get_adapter(IMAGE)
            self.assertTrue(session.verify)
            self.assertEqual(adapter.max_retries.total, 4)
            self.assertNotIn("POST", adapter.max_retries.allowed_methods)
        db = Mock()
        db.get.return_value = config
        with network.scoped(db):
            self.assertEqual(
                network.retries("/api", "GET", dict(params={"mode": "history"})), 4
            )
            self.assertEqual(
                network.retries(
                    "/api", "GET", dict(params={"mode": "history", "name": "delete"})
                ),
                0,
            )
            self.assertEqual(
                network.retries(
                    "/json", "POST", dict(json={"method": "core.remove_torrent"})
                ),
                0,
            )

    def test_isolated_cancellation(self):
        import care26_search as search
        import threading
        import sys

        args = dict(input=b"{}", capture_output=True, timeout=4, check=True)
        session = "3" * 32
        run = search.runner(self.ctx, session)
        self.ops.submit("music22", search.CANCEL, dict(session="4" * 32))
        self.assertEqual(
            run([sys.executable, "-c", "print(321)"], **args).stdout, b"321\n"
        )
        timer = threading.Timer(
            0.1,
            lambda: self.ops.submit("music22", search.CANCEL, dict(session=session)),
        )
        timer.start()
        self.addCleanup(timer.cancel)
        with self.assertRaises(search.Cancelled):
            run([sys.executable, "-c", "import time;time.sleep(3)"], **args)
        with self.assertRaises(search.Cancelled):
            run(["never_started"], **args)
        with self.assertRaises(ValueError):
            search.runner(self.ctx, "bad")


import test_care25
import care25_library as lib
import care25_tags as tags
import care26_playback as playback
import music_audio
import shutil
import subprocess


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("beet"), "Beets and FFmpeg required"
)
class Library(unittest.TestCase):
    setUp = test_care25.Care25.setUp
    fill = test_care25.Care25.fill
    call = test_care25.Care25.call
    apply = test_care25.Care25.apply

    def test_scoped_preview(self):
        source = self.stage / self.fill(1) / "source.flac"
        folder = self.root / "library"
        folder.mkdir()
        file = folder / "Track.flac"
        shutil.copyfile(source, file)
        self.enterContext(patch.object(music22, "LIBRARY", folder))
        self.db.config.update(library="/media", url="https://invalid.local")
        c = lib.profile(self.db)
        album = {
            "id": 22,
            "artistId": 6,
            "title": "Garden",
            "statistics": {"trackFileCount": 1},
        }
        artist = {"id": 6, "tags": []}
        track = {
            "id": 33,
            "albumId": 22,
            "path": "/media/Track.flac",
            "size": file.stat().st_size,
        }
        items = {
            "artist": [artist],
            "album": [album],
            "trackfile": [track],
            "artist/6": artist,
            "album/22": album,
        }
        fake = self.enterContext(patch.object(music22, "Lidarr"))
        fake.return_value.get.side_effect = lambda method, **kw: items[method]
        lib.scan(self.db, self.ctx, c, 1)
        result = self.call("query", q="artist:Birds")
        self.assertNotIn("/media/", repr(result))
        key = result["rows"][0]["listen"]
        artist["tags"] = [2]
        self.db.config["protected_tags"] = [2]
        with self.assertRaises(ValueError):
            self.call("listen", track=key, confirm=True)
        artist["tags"] = []
        self.ctx["media_allowed"] = lambda: False
        with self.assertRaises(ValueError):
            self.call("listen", track=key, confirm=True)
        self.ctx["media_allowed"] = lambda: True
        data = self.call("listen", track=key, confirm=True)
        rec = lib.media(self.db, self.ctx, data["id"])
        path = lib.managed_file(self.ctx, rec)
        self.assertNotEqual(path.stat().st_ino, file.stat().st_ino)
        with lib.care24_media.audio(rec, True) as (f, _):
            self.assertEqual(f.read(4), b"fLaC")
        playback.purge(self.db, self.ctx, now=data["expires"] + 1)
        self.assertFalse(path.exists())
        self.assertTrue(file.exists())
        file.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.call("listen", track=key, confirm=True)

    def test_conversion_options(self):
        key = self.fill(1)
        source = self.stage / key / "source.flac"
        original = music_audio.sha256_file(source)
        with self.assertRaises(ValueError):
            tags.validate(dict(tags.ACTIONS, mp3_quality=99))
        self.apply(key, actions=dict(tags.ACTIONS, mp3_quality=2, convert=True))
        rec = lib.media(self.db, self.ctx, self.call("query")["rows"][0]["audio"])
        self.assertEqual(rec["ext"], ".mp3")
        self.assertEqual(music_audio.sha256_file(source), original)
        second = self.fill(2)
        self.apply(second, actions=dict(tags.ACTIONS, flac_level=7), duplicate="merge")
        rec = lib.media(
            self.db, self.ctx, self.call("query", q="title:2")["rows"][0]["audio"]
        )
        self.assertEqual(
            rec["proof"]["pcm"], self.db.get("audio-entry:" + second)["proof"]["pcm"]
        )

    def test_conversion_pcm_timeline(self):
        path = self.root / "generated.wav"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=1",
                str(path),
            ],
            check=True,
        )
        proof = music_audio.verify_copy(path)
        target, current = playback.convert(path, proof, 10 * 1024**2)
        self.assertEqual(target.suffix, ".flac")
        self.assertEqual(current["samples"], proof["samples"])


class Message(unittest.TestCase):
    def test_poster_in_mail(self):
        opts = dict(
            sender="from@example.org",
            to="to@example.org",
            image=IMAGE,
            tls="ssl",
            port=465,
            username="",
        )
        with patch("notify24.smtplib.SMTP_SSL") as mock:
            sender = mock.return_value.__enter__.return_value.send_message
            sender.return_value = {}
            self.assertTrue(notify24._mail("mail.local", opts, "<unsafe>"))
            mail = sender.call_args.args[0]
            text = mail.get_body(("html",)).get_content()
            self.assertIn(IMAGE, text)
            self.assertNotIn("<unsafe>", text)
            self.assertIn("&lt;unsafe&gt;", text)
