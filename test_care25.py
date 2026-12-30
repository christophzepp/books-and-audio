"""Independent, temporary fixture media. Network calls are fake, no service mutations."""

import json, shutil, tempfile, subprocess, secrets, time, os, unittest
from unittest.mock import patch, Mock
from pathlib import Path, PurePosixPath
import music22, music_audio
import care24, care24_clients as clients
import care25_client as cleanup, care25_arr as arr, care25_library as lib, care25_tags as tags, care25_art as art, care25_transport as http


class Care25(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.stage = self.root / "Staging"
        self.stage.mkdir()
        self.ctx = dict(
            root=self.root,
            media_allowed=lambda: True,
            seal=lambda x: "!" + x,
            unseal=lambda x: x[1:],
            notify=Mock(),
        )
        self.enterContext(patch.object(music22, "STAGE", self.stage))
        self.db = self.enterContext(music22.database(self.ctx))
        self.db.config["enabled"] = True

    def call(self, op, **kw):
        return care24.handle(self.db, self.ctx, "beets25_" + op, kw)

    def fill(self, num):
        key = secrets.token_hex(16)
        f = self.stage / key / "source.flac"
        f.parent.mkdir()
        subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=1",
                "-metadata",
                "album=Garden",
                "-metadata",
                "artist=The Birds",
                "-metadata",
                "albumartist=The Birds",
                "-metadata",
                "title=Bird " + str(num),
                "-metadata",
                "track=" + str(num),
                str(f),
            ],
            check=True,
        )
        self.db.put(
            "audio-entry:" + key,
            dict(
                id=key,
                status="inspected",
                ext=".flac",
                created=1,
                name=f"Bird {num}.flac",
                proof=music_audio.verify_copy(f),
                hash=music_audio.sha256_file(f),
                size=f.stat().st_size,
                bytes=f.stat().st_size,
            ),
        )
        return key

    def apply(self, key, **kw):
        req = dict(ids=[key], **kw)
        check = self.call("preview", **req)
        return self.call("import", **req, confirm=True, proof=check["proof"])

    def test_art(self):
        with patch.object(
            art,
            "fetch",
            return_value=b'{"thumbnail_url":"https://i.scdn.co/image/123"}',
        ) as fetch:
            self.assertEqual("Spotify", art.resolve("a" * 22, {})[0])
            self.assertIn("oembed", fetch.call_args.args[0])
        with patch.object(
            art,
            "fetch",
            return_value=b'<script type="application/ld+json">{"image":"https://f4.bcbits.com/img/a11_10.jpg"}</script>',
        ):
            self.assertTrue(
                art.resolve("https://test.bandcamp.com/album/something", {})[1][
                    0
                ].endswith("11_4.jpg")
            )
        with patch.object(
            art, "fetch", return_value=b'{"images":[{"uri":"https://i.discogs.com/a"}]}'
        ):
            self.assertEqual(
                art.resolve("https://discogs.com/release/123", {})[0], "Discogs"
            )
        for link in [
            "https://localhost/s",
            "http://example.org",
            "https://x@spotify.com",
            "https://musicbrainz.org.evil/",
        ]:
            with self.assertRaises(ValueError):
                art.validate(link)

    def test_restricted_template(self):
        self.assertEqual(
            tags.expression(
                'artist.upper() + " / " + title', dict(artist="xyz", title="a")
            ),
            "XYZ / a",
        )
        with self.assertRaises(ValueError):
            tags.expression('__import__("os")', {})
        row = dict(proof={"tags": {}}, name="The Birds - Garden - 01 - Title.mp3")
        fields = tags.tags(
            row,
            dict(
                tags.ACTIONS,
                derive=True,
                articles=True,
                albumtype=True,
                zero=["artist"],
            ),
        )
        self.assertEqual(
            fields,
            dict(
                artist="",
                title="Title",
                album="Garden",
                tracknumber="01",
                musicbrainz_albumtype="album",
            ),
        )
        with self.assertRaises(ValueError):
            self.call("terminal", line="beet stats")

    def test_transport(self):
        self.assertEqual(http.timeout(5), 5)
        p = dict(
            config=dict(http.DEFAULT, verify=False, timeout=12),
            revision=http.status(self.db)["revision"],
        )
        with self.assertRaises(ValueError):
            http.save(self.db, p)
        http.save(self.db, dict(p, insecure=True))
        with http.scoped(self.db):
            self.assertEqual(http.timeout(5), 12)
        self.assertEqual(http.timeout(5), 5)

    def test_arr_force(self):
        api = Mock(service="sonarr", kind="episode", cfg={"api": "auto"})
        row = dict(episodeId=1, seriesId=2, downloadId="q", outputPath="/tv/X")
        file = dict(
            path="/tv/X/file.mp4",
            episodeIds=[1],
            seriesId=2,
            quality=dict(id=1),
            downloadId="q",
            rejections=[dict(reason="matched to series by ID")],
        )
        api.call.return_value = [file]
        self.assertEqual(arr.candidate(api, row)[0]["episodeIds"], [1])
        for item in [
            dict(file, path="/tv/X2/file.mp4"),
            dict(file, episodeIds=[2]),
            dict(file, rejections=[dict(reason="Other reason")]),
            dict(file, downloadId="r"),
        ]:
            api.call.return_value = [item]
            self.assertIsNone(arr.candidate(api, row))

    def test_scores(self):
        api = Mock(kind="movie")
        api.call.side_effect = [
            [dict(id=7, name="HD", upgradeAllowed=True, cutoffFormatScore=20)],
            [
                dict(
                    id=1,
                    qualityProfileId=7,
                    title="A",
                    movieFile=dict(customFormatScore=10),
                ),
                dict(
                    id=2,
                    title="B",
                    qualityProfileId=7,
                    movieFile=dict(customFormatScore=30),
                ),
            ],
        ]
        state = {}
        self.assertEqual([x["id"] for x in arr.format_rows(api, state)], [1])
        self.assertEqual([x["score"] for x in state["scores"]], [10, 30])

    def test_orphans(self):
        directory = self.root / "Incoming"
        directory.mkdir()
        base = directory / "Audio"
        base.mkdir()
        f = base / "music.mp3"
        f.write_bytes(b"old media")
        (base / "excluded.flac").write_bytes(b"not orphan")
        (base / "symlink").symlink_to(f)
        self.enterContext(patch.object(cleanup, "WRITE", directory))
        self.enterContext(patch.object(music22, "DOWNLOADS", directory))
        opts = dict(cleanup.DEFAULT, roots=["Audio"], exclude=["*.flac"], expire=True)
        now = int(time.time()) + 14 * 86400
        actions = list(cleanup.orphans(self.db, self.ctx, opts, "p", now))
        self.assertEqual([a["path"] for a in actions], ["Audio/music.mp3"])
        cleanup.apply_file(self.db, self.ctx, "p", actions[0], now)
        self.assertFalse(f.exists())
        restore = list(cleanup.orphans(self.db, self.ctx, opts, "p", now + 10))
        self.assertEqual([x["op"] for x in restore], ["restore"])
        cleanup.apply_file(self.db, self.ctx, "p", restore[0], now)
        self.assertEqual(f.read_bytes(), b"old media")
        with self.assertRaises(ValueError):
            cleanup.apply_file(self.db, self.ctx, "p", actions[0], now)

    def test_orphan_restore_with_identical_ctime(self):
        source = self.root / "Audio" / "track.mp3"
        source.parent.mkdir()
        source.write_bytes(b"old media")
        self.enterContext(patch.object(cleanup, "WRITE", self.root))
        self.enterContext(patch.object(music22, "DOWNLOADS", self.root))
        self.enterContext(patch.object(cleanup.music_clients, "Session"))
        # Model a single filesystem clock tick. Keep inode, size, mtime and link checks real.
        ctime = source.stat().st_ctime_ns

        def fixed_ctime(st):
            proof = music_audio.stamp(st)
            proof[4] = ctime
            return proof

        self.enterContext(patch.object(cleanup, "stamp", fixed_ctime))
        now = int(time.time()) + 14 * 86400
        opts = dict(cleanup.DEFAULT, roots=["Audio"], enabled=True, dry=False, orphans=True, move=True)

        def run(op, **payload):
            return cleanup.run(
                self.db, self.ctx, "test", {"kind": "qbittorrent"}, "p", opts, op, payload, now
            )

        old = next(cleanup.orphans(self.db, self.ctx, opts, "p", now))
        first = run("preview")["rows"][0]["token"]
        run("apply", token=first, confirm=True)
        bin_key = cleanup.STORE + ".bin.p"
        self.assertEqual(len(self.db.get(bin_key)), 1)
        restore = run("preview")["rows"][0]
        self.assertEqual(restore["op"], "restore")
        run("apply", token=restore["token"], confirm=True)
        self.assertEqual(self.db.get(bin_key), {})
        self.assertEqual(old["expected"], fixed_ctime(source.stat()))
        with self.assertRaises(music_audio.Review):
            cleanup.apply_file(self.db, self.ctx, "p", old, now)
        self.assertNotIn("executed", run("auto"))
        fresh = run("preview")["rows"][0]["token"]
        self.assertNotEqual(first, fresh)
        with self.assertRaises(music_audio.Review):
            run("apply", token=first, confirm=True)
        self.assertEqual(source.read_bytes(), b"old media")
        run("apply", token=fresh, confirm=True)
        self.assertFalse(source.exists())

    def test_sab(self):
        s = Mock(key="abc")
        s.fetch.return_value = {"status": True}
        cleanup.issue(s, dict(op="purge", item=dict(id="42")))
        self.assertEqual(s.fetch.call_args.kwargs["data"]["del_files"], "1")
        self.assertEqual(s.fetch.call_args.kwargs["data"]["archive"], "0")
        cleanup.issue(s, dict(op="retry", item=dict(id="42")))
        self.assertEqual(s.fetch.call_args.kwargs["data"]["mode"], "retry")

    def test_torrent(self):
        s = Mock()
        s.fetch.return_value = b"Ok."
        for op, expect in [("detach", "false"), ("purge", "true")]:
            clients.mutation(s, dict(op=op, hash="b" * 40))
            self.assertEqual(s.fetch.call_args.kwargs["data"]["deleteFiles"], expect)

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("beet"), "Beets and FFmpeg required"
    )
    def test_native(self):
        first = self.fill(1)
        self.assertEqual(self.call("stats")["tracks"], 0)
        receipt = self.apply(first)
        self.assertEqual(receipt["copied"], 1)
        data = self.call("query", q="artist:Birds")
        self.assertEqual(len(data["rows"]), 1)
        key = data["rows"][0]["audio"]
        with lib.care24_media.audio(lib.media(self.db, self.ctx, key), True) as (f, _):
            self.assertTrue(f.read(4) == b"fLaC")
        self.assertEqual(self.call("stats")["tracks"], 1)
        self.assertTrue(self.apply(first)["skipped"])
        other = self.fill(2)
        receipt = self.apply(other, duplicate="merge")
        self.assertEqual(receipt["copied"], 1)
        self.assertEqual(self.call("stats")["tracks"], 2)
        self.assertEqual(self.call("stats")["albums"], 1)
        receipt = self.apply(other, duplicate="keep")
        self.assertEqual(self.call("stats")["tracks"], 3)
        self.call("undo", folder=receipt["folder"], confirm=True, files=True)
        self.assertEqual(self.call("stats")["tracks"], 2)

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("beet"), "Beets and FFmpeg required"
    )
    def test_edited(self):
        a = self.fill(1)
        self.apply(
            a,
            actions=dict(
                tags.ACTIONS,
                convert=True,
                articles=True,
                expression="title.upper()",
                rename=True,
                albumtype=True,
            ),
        )
        item = self.call("query")["rows"][0]
        self.assertEqual(item["artist"], "Birds, The")
        self.assertEqual(item["title"], "BIRD 1")
        self.assertEqual(item["format"], "MP3")
        self.assertEqual(self.call("trash", ids=[a])["count"], 1)

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("beet"), "Beets and FFmpeg required"
    )
    def test_bootlegs(self):
        self.fill(1)
        state = self.call("status")
        self.call(
            "save",
            revision=state["revision"],
            confirm=True,
            config=dict(state["config"], bootlegs=["Uploads"]),
        )
        lib.tick(self.db, self.ctx, int(time.time()))
        report = self.call("status")
        self.assertEqual(report["queue"][0]["status"], "imported", report["watch"])
        self.assertEqual(self.call("stats")["tracks"], 1)

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("beet"), "Beets and FFmpeg required"
    )
    def test_sessions(self):
        title = self.fill(1)
        state = self.call("status")
        cfg = dict(state["config"], preview=["Uploads"], online=True)
        self.call("save", revision=state["revision"], confirm=True, config=cfg)
        saved = self.call("draft", ids=[title], changes={title: dict(title="One")})
        self.assertEqual(
            self.call("open", keys=[saved["key"]])["request"]["changes"][title][
                "title"
            ],
            "One",
        )
        release = dict(
            id="d" * 36,
            artist="The Birds",
            title="Garden",
            tracks=[
                dict(
                    id="f" * 36,
                    disc=1,
                    track=1,
                    title="Bird 1",
                    recording="a" * 36,
                    artist="The Birds",
                    duration=1000,
                )
            ],
        )
        candidates = [dict(release, tracks=1)]
        with (
            patch.object(art, "candidates", return_value=candidates),
            patch.object(art, "release", return_value=release),
            patch.object(lib.time, "sleep"),
        ):
            lib.tick(self.db, self.ctx, int(time.time()))
        report = self.call("status")
        task = report["queue"][0]
        self.assertEqual(task["status"], "preview", task)
        keys = [task["key"]]
        plan = self.call("batch", keys=keys)
        with self.assertRaises(ValueError):
            self.call("batch", keys=keys, proof="wrong", confirm=True)
        done = self.call("batch", keys=keys, proof=plan["proof"], confirm=True)
        self.assertEqual(done["processed"], 1)
        self.assertEqual(self.call("artist", name="The Birds")["rows"][0]["count"], 1)
        with self.assertRaises(ValueError):
            self.call("batch", keys=keys, proof=plan["proof"], confirm=True)

    def test_season(self):
        import care25_seeker as seek

        api = Mock(cfg={"season": False}, kind="episode")
        row = dict(id=14, seriesId=7, seasonNumber=1, series=dict(seriesType="anime"))
        now = 1717200000
        api.call.return_value = [
            dict(row, airDateUtc="2024-06-01T00:00:00Z"),
            dict(row, id=15, airDateUtc="2024-06-03T00:00:00Z"),
        ]
        self.assertEqual(seek.season(api, row, {}, set(), now), (False, False, []))
        cache = {}
        self.assertEqual(
            seek.season(api, row, cache, {15}, now + 86400), (True, True, [14, 15])
        )
        self.assertEqual(
            seek.season(api, row, cache, set(), now + 86400), (True, False, [14, 15])
        )
        self.assertEqual(
            seek.season(api, dict(row, seasonNumber=0), cache, set(), now + 86400),
            (False, False, []),
        )
        self.assertEqual(api.call.call_count, 2)

    def test_search_rest(self):
        import care25_seeker as seek

        cfg = dict(miss_rest=True, max_rest=1500, dry=False)
        api = Mock(kind="episode", cfg=cfg)
        state = {"cycle": 2}
        for n in range(1, 7):
            seek.register(state, api, dict(key="6", target=6), n, n * 100)
            api.call.side_effect = [[], dict(id=n, status="completed")]
            seek.check_commands(api, state, n * 100 + 61)
            self.assertEqual(
                seek.resting(state, cfg, "6", n * 100 + 61), [0, 0, 2, 3, 5, 9][n - 1]
            )
        seek.register(state, api, dict(key="6", target=6), 50, 800)
        api.call.side_effect = [[], dict(id=50, status="failed")]
        seek.check_commands(api, state, 900)
        self.assertEqual(state["misses"]["6"]["n"], 6)
        self.assertEqual(seek.resting(state, cfg, "6", 900 + 1500 * 3600), 0)
        seek.register(state, api, dict(key="6", target=6), 51, 1000)
        api.call.side_effect = [
            [dict(episodeId=6, eventType="grabbed", date="1970-01-01T00:17:00Z")],
            dict(id=51, status="completed"),
        ]
        seek.check_commands(api, state, 1200)
        self.assertFalse(state["misses"])

    def test_search_removals_and_score_history(self):
        import care25_seeker as seek

        state = {}
        cfg = dict(replace=True, watch_removed=True, minutes=1, category="Movies")
        row = dict(category="Movies", movieId=1, downloadId="1")
        seek.replacements(
            cfg,
            "movie",
            state,
            [row, dict(row, movieId=2, protocol="torrent", isPrivate=True)],
            1000,
        )
        self.assertNotIn("replacements", state)
        seek.replacements(cfg, "movie", state, [], 1010)
        self.assertEqual(state["replacements"], {"1": 1010})
        title = dict(title="A", profile="HD", score=50, goal=80, id=1)
        seek.scores(state, [title], 1000)
        seek.scores(state, [dict(title, score=70)], 1100)
        self.assertEqual(
            state["improvements"], [dict(title, score=70, at=1100, previous=50)]
        )

    def test_tracker_and_mount_mapping(self):
        opts = dict(mapping=["/dl => Normal", "/dl/extra => X"])
        cfg = dict(prefix="/downloads")
        self.assertEqual(
            str(cleanup.mapped("/dl/extra/one.mp3", cfg, opts)), "X/one.mp3"
        )
        self.assertEqual(
            str(cleanup.mapped("/dl/extra2/name", cfg, opts)), "Normal/extra2/name"
        )
        with self.assertRaises(ValueError):
            cleanup.mapped("/dl/extra", cfg, opts)
        with self.assertRaises(ValueError):
            cleanup.aliases25(dict(mapping=["/dl => ../else"]))
        with self.assertRaises(ValueError):
            cleanup.aliases25(dict(mapping=["/dl => A", "/dl => B"]))
        row = dict(
            category="music", all_trackers=["a.net", "sub.b.net"], completeTrackers=True
        )
        rule = dict(
            priority=2,
            categories=["music"],
            trackerPatterns=["b.net"],
            tagsAll=[],
            tagsAny=[],
            privacyType="both",
        )
        self.assertEqual(clients.tracker_match(row, [rule]), rule)
        self.assertIsNone(
            clients.tracker_match(row, [dict(rule, trackerPatterns=["ub.b.net"])])
        )
        with self.assertRaises(ValueError):
            clients.tracker_match(row, [rule, dict(rule, trackerPatterns=["a.net"])])

    def test_cross_link_or_missing_rejects_purge(self):
        self.enterContext(patch.object(music22, "DOWNLOADS", self.root))
        track = self.root / "file.mp3"
        track.write_bytes(b"data")
        path = PurePosixPath(track.name)
        self.assertTrue(cleanup.unlinked(path, self.ctx))
        os.link(track, self.root / "other")
        with self.assertRaises(ValueError):
            cleanup.unlinked(path, self.ctx)
        track.unlink()
        with self.assertRaises((ValueError, OSError)):
            cleanup.unlinked(path, self.ctx)

    def test_amule_following_page(self):
        from care23_profiles import _amule

        session = Mock(key="x")
        rows = [
            dict(hash=f"{n:032x}", name=f"{n}.mp3", incomplete=False, size_bytes=10)
            for n in range(10)
        ]
        session.fetch.side_effect = [
            dict(token="foo"),
            dict(categories=[dict(index=1, name="music", save_path="/dl")]),
            dict(downloads=[]),
            dict(shared=rows),
            dict(rows[8], directory="/dl"),
            dict(rows[9], directory="/dl"),
        ]
        results = list(_amule(session, 8))
        self.assertEqual(results[8]["path"], "/dl/8.mp3")
        self.assertEqual(results[9]["category"], "music")

    @unittest.skipUnless(shutil.which("beet"), "Beets required")
    def test_isolated_plugins(self):
        packages = self.root / "packages"
        folder = packages / "beetsplug"
        folder.mkdir(parents=True)
        (folder / "fixture25.py").write_text(
            "from beets.plugins import BeetsPlugin\nclass TestPlugin(BeetsPlugin):\n    pass\n"
        )
        directory = self.root / "settings"
        directory.mkdir()
        (directory / "config.yaml").write_text(
            "plugins: [fixture25]\nmusicbrainz:\n  enabled: false\n"
        )
        with patch(
            "beets_runtime25.env",
            return_value={"BEETSDIR": str(directory), "PYTHONPATH": str(packages)},
        ):
            report = self.call("plugins")
            self.assertTrue(report["enabled"])
            self.assertIn("fixture25", {r["name"] for r in report["installed"]})
        with patch("beets_runtime25.env", return_value={}):
            self.assertEqual(self.call("plugins")["installed"], [])

    def test_mb_relation(self):
        import care25_beets

        artist = "a" * 22
        data = care25_beets.sources(
            dict(mb_trackid="f", spotify_track_id="f", mb_artistid=artist)
        )
        self.assertEqual(data, dict(spotify=dict(track="f", artist=artist)))
        release = {
            "release": {
                "title": "X",
                "id": "a" * 8 + "-" + "-".join(["b" * 4] * 3) + "-" + "a" * 12,
            }
        }
        with patch.object(
            art, "fetch", return_value=json.dumps({"relations": [release, release]})
        ) as f:
            with self.assertRaises(ValueError):
                self.call("resolve", url=artist)
            self.db.put(lib.STORE, dict(lib.DEFAULT, online=True))
            result = self.call(
                "resolve", url="https://open.spotify.com/album/" + artist + "?si=SECRET"
            )
            self.assertEqual(result["rows"][0]["title"], "X")
            self.assertEqual(len(result["rows"]), 1)
            self.assertNotIn("SECRET", f.call_args.args[0])
            with self.assertRaises(ValueError):
                self.call(
                    "resolve",
                    url="https://open.spotify.com.private.test/album/" + artist,
                )
            f.assert_called_once()

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("beet"), "Beets and FFmpeg required"
    )
    def test_paths_and_folders(self):
        profile = lib.validate(
            dict(
                lib.DEFAULT,
                destinations=["Uploads => Eingang", "Uploads/Neu => Neu/Alben"],
            )
        )
        self.db.put(lib.STORE, profile)
        with self.assertRaises(ValueError):
            lib.validate(dict(profile, destinations=["Uploads => ../Neu"]))
        first, other = self.fill(1), self.fill(2)
        self.db.put(
            "audio-entry:" + first,
            dict(self.db.get("audio-entry:" + first), inbox24="Uploads/Neu/März"),
        )
        request = dict(ids=[first, other])
        with self.assertRaises(ValueError):
            self.call("preview", **request)
        plan = self.call("preview", **request, target="Sammlung")
        with self.assertRaises(ValueError):
            self.call(
                "import",
                **request,
                target="Abweichend",
                proof=plan["proof"],
                confirm=True,
            )
        a = self.apply(first)
        self.assertEqual(a["target"], "Neu/Alben")
        stat = self.call("measure", confirm=True)
        self.assertEqual(stat["files"], 1)
        self.assertEqual(stat["size"], self.db.get("audio-entry:" + first)["bytes"])
        self.ctx["media_allowed"] = lambda: False
        with self.assertRaises(ValueError):
            self.call("measure", confirm=True)
        self.ctx["media_allowed"] = lambda: True
        data = self.call("trash", allFolders=True)
        self.assertEqual(data["folders"], ["Uploads/Neu/März"])
        self.call("trash", allFolders=True, proof=data["proof"], confirm=True)
        self.assertIsNone(self.db.get("audio-entry:" + first))
        self.assertIsNotNone(self.db.get("audio-entry:" + other))
        self.assertTrue(self.db.get("trash23:" + first))
        self.call("undo", folder=a["folder"], confirm=True, files=True)
        self.assertEqual(self.call("measure", confirm=True)["files"], 0)

    def test_crash_recovery(self):
        profile = lib.profile(self.db)
        slot = lib.STORE + ".queue." + lib.scope(profile)
        self.db.put(slot, [dict(status="running")])
        lib.schedule(self.db, self.ctx, profile, 999)
        self.assertEqual(self.db.get(slot)[0]["status"], "review")

    def test_clients_access(self):
        import music_clients

        cfg = dict(
            kind="qbittorrent",
            url="https://example.test",
            secret="!foo",
            user="bar",
            category="music",
        )
        self.db.put("clients", {"test": cfg})
        meta = cleanup.handle(self.db, self.ctx, "load", dict(name="test"))
        active = cleanup.handle(
            self.db,
            self.ctx,
            "save",
            dict(
                name="test",
                revision=meta["revision"],
                password="encrypted",
                options=dict(meta["options"], basic="forward", proxy_header=True),
            ),
        )
        self.assertNotIn("encrypted", json.dumps(active))
        with http.scoped(self.db):
            s = music_clients.Session(cfg, self.ctx)
            self.assertTrue(
                s.http.headers["X-Proxy-Authorization"].startswith("Basic ")
            )
            self.assertIsNone(s.http.auth)
            s.http.close()
            cleanup.handle(
                self.db,
                self.ctx,
                "save",
                dict(
                    name="test",
                    revision=active["revision"],
                    options=dict(active["options"], paused=True),
                ),
            )
            with self.assertRaises(ValueError):
                music_clients.Session(cfg, self.ctx)
        self.assertTrue(cleanup.paused(self.db, "test"))
        self.assertEqual(cleanup.fault(dict(state="missingFiles")), "Dateien fehlen")
        self.assertEqual(cleanup.fault(dict(state="uploading")), "")
        self.assertEqual(
            cleanup.fault(dict(state="inactive", client_fault="Fehler")), "Fehler"
        )

    def test_clients_retry_read_only(self):
        import requests, music_clients

        cfg = dict(
            kind="qbittorrent",
            url="https://example.test",
            secret="!foo",
            user="bar",
            category="music",
        )
        self.db.put(http.STORE, dict(http.DEFAULT, retries=1))

        def fake(status):
            reply = requests.Response()
            reply._content = b"{}"
            reply._content_consumed = True
            reply.status_code = status
            return reply

        with http.scoped(self.db), patch.object(http.time, "sleep"):
            session = music_clients.Session(cfg, self.ctx)
            with patch.object(
                session.http,
                "request",
                side_effect=[fake(503), fake(200), fake(429), fake(504), fake(503)],
            ) as request:
                self.assertEqual(session.fetch("/api/v2/torrents/info"), {})
                self.assertEqual(request.call_count, 2)
                with self.assertRaises(ValueError):
                    session.fetch("/gui/", params={"action": "removedata"})
                with self.assertRaises(ValueError):
                    session.fetch("/api/v2/torrents/delete", data={"hashes": "test"})
                with self.assertRaises(ValueError):
                    session.fetch(
                        "/transmission/rpc", json=dict(method="torrent-remove")
                    )
                self.assertEqual(request.call_count, 5)
            session.http.close()

    def test_six_external_sources(self):
        urls = [
            "https://tidal.com/browse/album/33",
            "https://www.deezer.com/de/album/88",
            "https://www.beatport.com/release/a/22",
            "https://open.spotify.com/album/" + "x" * 22,
            "https://bands.bandcamp.com/album/x",
            "https://discogs.com/release/123",
        ]
        key = "b" * 8 + "-" + "-".join(["a" * 4] * 3) + "-" + "a" * 12
        with patch.object(
            art,
            "fetch",
            return_value=json.dumps(
                dict(
                    id=key,
                    title="X",
                    relations=[dict(url=dict(resource=u)) for u in urls],
                )
            ),
        ) as fake:
            response = art.release(key)
            self.assertEqual(len(response["identifiers"]), 6)
            self.assertEqual(len(response["urls"]), 3)
            for url in response["identifiers"]:
                art.related(url)
            self.assertEqual(fake.call_count, 7)
        with self.assertRaises(ValueError):
            art.validate(urls[0])

    def test_enhanced_text(self):
        self.assertEqual(
            tags.expression(
                'artist.removeprefix("The ") if title[:2] == "01" else ""',
                dict(title="01 Song", artist="The Birds"),
            ),
            "Birds",
        )
        with self.assertRaises(ValueError):
            tags.expression('title if artist else __import__("os")', dict(artist="a"))
        with self.assertRaises(ValueError):
            tags.expression("artist[500000:]", dict(artist="a"))

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_tonality(self):
        src = self.root / "output.flac"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "aevalsrc=if(gt(t\\,26)\\,0.2*(sin(2*PI*261.63*t)+sin(2*PI*329.63*t)+sin(2*PI*392*t))\\,0):d=31",
                str(src),
            ],
            check=True,
        )
        self.assertEqual(tags.analyze(src, 31), "C")

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("beet"), "Beets and FFmpeg required"
    )
    def test_selective_undo(self):
        import sqlite3

        first = self.fill(1)
        other = self.fill(2)
        self.apply(first)
        for mode in ("merge", "replace"):
            merged = self.apply(other, duplicate=mode)
            self.assertTrue(merged["snapshot"])
            self.call("undo", folder=merged["folder"], files=True, confirm=True)
            data = self.call("query", q="artist:Birds")
            self.assertEqual([x["title"] for x in data["rows"]], ["Bird 1"])
        merged = self.apply(other, duplicate="replace")
        f = lib.paths(self.ctx, lib.profile(self.db))[0]
        con = sqlite3.connect(f)
        with con:
            con.execute("UPDATE items SET title='Edited'")
        con.close()
        with self.assertRaises(ValueError):
            self.call("undo", folder=merged["folder"], confirm=True)
        self.assertEqual(self.call("query")["rows"][0]["title"], "Edited")

    def test_scoped_yaml(self):
        for text in [
            "plugins: [unsafe]",
            "ignore: &a [*a]",
            "library: /mnt/library",
            "match: {strong_rec_thresh: 2}",
            "ignore: nope",
            "match: 33",
        ]:
            with self.assertRaises(ValueError):
                lib.overlay(text)
        profile = self.call("status")
        cfg = dict(
            profile["config"], overlay="match:\n  rec_gap_thresh: 0.1\nignore: ['*.x']"
        )
        self.call("save", revision=profile["revision"], confirm=True, config=cfg)
        conf = lib.config(self.ctx, lib.profile(self.db))
        self.assertEqual(conf["match"]["rec_gap_thresh"], 0.1)
        self.assertIn("*.x", conf["ignore"])
