"""Independent staging + frozen Lidarr replies. No programs or services started."""

import shutil
import unittest
from unittest.mock import Mock, patch

import imports24_matching as match
import music22
import music_audio
import music_batch
import music_metadata as meta
import test_imports24 as suite
import test_music22 as fixture


class TestTagMatcher(unittest.TestCase):
    call = suite.TestImportAutomation.call
    setUp = suite.TestImportAutomation.setUp
    save = suite.TestImportAutomation.save
    snapshot = suite.TestImportAutomation.snapshot
    job = suite.TestImportAutomation.job

    @unittest.skipUnless(fixture.CODECS and shutil.which("beet"), "Codecs and Beets required")
    def test_real_flac_without_ids_reaches_command_and_original_is_unchanged(self):
        import os
        import time

        import mutagen

        self.save(dict(tag_match=True, recalculate=True))
        target = self.download / "Takeout"
        target.mkdir()
        source = target / "First.flac"
        fixture.generate(source)
        audio = mutagen.File(source, easy=True)
        for field in ("musicbrainz_albumid", "musicbrainz_trackid", "musicbrainz_releasetrackid"):
            del audio[field]
        for key, value in dict(artist="Artist", album="Album", discnumber="1", tracknumber="1").items():
            audio[key] = value
        audio.save()
        os.utime(source, (1000, 1000))
        original = source.read_bytes()
        self.call(
            "batch_profile",
            name="first",
            kind="takeout",
            folder="/ssd_downloads/Takeout",
            enabled=True,
            owner=True,
            auto=True,
        )
        self.call("batch_scan", name="first")
        with music22.database(self.ctx) as db:
            db.put("tested", music_audio.digest(db.config))
            db.put("auto", True)
            db.put("last", time.time())
        get = music22.Lidarr.get
        call = music22.Lidarr.call
        service = self.service
        current = []

        def direct(api, route, params=None, data=None):
            if route == "manualimport" and data:
                self.assertEqual(current[0]["path"], data[0]["path"])
                self.assertFalse(data[0]["replaceExistingFiles"])
                return current
            return call(api, route, params, data)

        def read(api, route, **params):
            if route == "artist":
                return [dict(id=2, artistName="Artist")]
            if route == "manualimport":
                current[:] = [
                    dict(
                        id=11,
                        path=params["folder"] + "/source.flac",
                        size=len(original),
                        quality=fixture.QUALITY,
                        artist=dict(id=2),
                        album=dict(id=3),
                        albumReleaseId=5,
                        tracks=[service.track],
                        rejections=[],
                    )
                ]
                return [dict(current[0], tracks=[], rejections=[dict(reason="Track not recognized")])]
            return get(api, route, **params)

        with patch.object(music22.Lidarr, "get", read), patch.object(music22.Lidarr, "call", direct):
            music22.tick(self.ctx)
        report = self.call("batch_report", name="first")
        self.assertEqual(report["rows"][0]["state"], "sent", report)
        self.assertEqual(len(service.bodies), 1)
        file = service.bodies[0]["files"][0]
        self.assertEqual(file["trackIds"], [4])
        self.assertNotIn("downloadId", file)
        self.assertEqual(source.read_bytes(), original)
        service.ready = True
        music22.tick(self.ctx)
        report = self.call("batch_report", name="first")
        self.assertEqual(report["rows"][0]["state"], "verified", report)
        self.assertEqual(len(service.bodies), 1)

    def staged(self, db):
        r = meta.create(db, "Track.flac", 5)
        path = meta.path_of(r)
        path.write_bytes(b"12345")
        tags = dict(
            musicbrainz_trackid="",
            musicbrainz_albumid="",
            musicbrainz_releasetrackid="",
            tracknumber="01/01",
            discnumber="1",
            title="First",
            artist="Artist",
            album="Album",
        )
        r.update(
            hash=music_audio.sha256_file(path),
            bytes=5,
            status="inspected",
            proof=dict(tags=tags, samples=44100, rate=44100),
            source="download",
        )
        return r

    def service_stub(self, db, row):
        api = Mock()
        artist = dict(id=2, artistName="Artist", qualityProfileId=12)
        album = self.service.album
        track = self.service.track
        release = album["releases"][0]
        api.album.return_value = (album, release, [track], [])
        self.candidate = dict(
            id=42,
            path=db.config["stage"] + "/" + row["id"] + "/source.flac",
            size=5,
            artist=artist,
            album=album,
            tracks=[track],
            albumReleaseId=5,
            quality=fixture.QUALITY,
        )
        self.preview = [dict(self.candidate, tracks=[], rejections=[dict(reason="Track not recognized")])]
        self.data = {
            "artist": [artist],
            "album": [album],
            "artist/2": artist,
            "qualityprofile/12": fixture.PROFILE,
            "manualimport": self.preview,
        }
        api.get.side_effect = lambda endpoint, **kw: self.data[endpoint]
        api.call.return_value = [self.candidate]
        return api

    def test_strict_tags_remap_and_final_submission_preserve_source(self):
        self.save(dict(tag_match=True, recalculate=True))
        with music22.database(self.ctx) as db, patch.object(meta, "submit") as submit:
            row = self.staged(db)
            api = self.service_stub(db, row)
            music_batch.resolve_automatic(db, api, self.ctx, row)
            args = submit.call_args.args
            self.assertEqual(args[-1], dict(artist=2, album=3, track=4, revision=row["preview"]))
            self.assertEqual(meta.path_of(row).read_bytes(), b"12345")
            self.assertEqual(row["proof"]["tags"]["musicbrainz_albumid"], "")
            self.assertEqual(api.call.call_args.args, ("manualimport",))
            remap = api.call.call_args.kwargs["data"][0]
            self.assertEqual(remap["albumReleaseId"], 5)
            self.assertEqual(remap["downloadId"], None)
            self.assertFalse(remap["replaceExistingFiles"])
            self.assertTrue(remap["disableReleaseSwitching"])
            self.assertEqual(meta.propose(db, api, row, args[-1])["revision"], row["preview"])
            db.put("tested", music_audio.digest(db.config))
        with music22.database(self.ctx) as db, patch.object(meta, "submit") as submit:
            target = self.staged(db)
            api = self.service_stub(db, target)
            self.preview[0]["rejections"] = [dict(reason="Permission denied")]
            with self.assertRaises(ValueError):
                music_batch.resolve_automatic(db, api, self.ctx, target)
            api.call.assert_not_called()
            submit.assert_not_called()

    def test_ambiguity_existing_track_changed_edition_or_sleep_prevents_match(self):
        self.save(dict(tag_match=True, recalculate=True))
        with music22.database(self.ctx) as db, patch.object(meta, "submit") as submit:
            row = self.staged(db)
            api = self.service_stub(db, row)
            self.allowed = False
            with self.assertRaises(ValueError):
                music_batch.resolve_automatic(db, api, self.ctx, row)
            api.get.assert_not_called()
            self.allowed = True
            for field in ("artist", "album"):
                self.data[field].append(dict(self.data[field][0], id=99))
                with self.assertRaises(ValueError):
                    music_batch.resolve_automatic(db, api, self.ctx, row)
                self.data[field].pop()
            for field, val in [("tracknumber", "2"), ("title", "Second"), ("musicbrainz_trackid", "Other")]:
                tags = row["proof"]["tags"]
                with patch.dict(tags, {field: val}), self.assertRaises(ValueError):
                    music_batch.resolve_automatic(db, api, self.ctx, row)
            with patch.dict(self.service.track, hasFile=True), self.assertRaises(ValueError):
                music_batch.resolve_automatic(db, api, self.ctx, row)
            api.call.assert_not_called()
            for field, val in [("path", "/home/x"), ("size", 10), ("albumReleaseId", 7)]:
                api.call.return_value = [dict(self.candidate, **{field: val})]
                with self.assertRaises(ValueError):
                    music_batch.resolve_automatic(db, api, self.ctx, row)
            submit.assert_not_called()

    def test_tag_match_is_off_unless_approved_and_reapproval_required(self):
        with music22.database(self.ctx) as db, patch.object(meta, "submit") as submit:
            row = self.staged(db)
            api = self.service_stub(db, row)
            music_batch.resolve_automatic(db, api, self.ctx, row)
            api.get.assert_not_called()
            submit.assert_not_called()
            db.put("auto", True)
            db.put("tested", music_audio.digest(db.config))
        self.assertTrue(self.snapshot()["approved"])
        self.save(dict(tag_match=True))
        self.assertFalse(self.snapshot()["approved"])

    def test_rejections_bitrate_and_protection_are_minimized(self):
        from imports23_matches import resolve

        job_id = self.job()
        with music22.database(self.ctx) as db:
            job = db.job(job_id)
            self.assertEqual(job["plan"]["rejections24"], {"First.flac": ["Titel nicht erkannt"]})
            api = self.service_stub(db, dict(id="x"))
            self.data["track"] = [self.service.track]
            with patch(
                "music_evidence22.evidence",
                return_value=dict(
                    tracks=[dict(artist="Artist", title="First", duration=1, bitrate=320000)]
                ),
            ):
                item = resolve(db, api, self.ctx, dict(job=job_id, artist=2, index=0))
            self.assertIn("Titel nicht erkannt", item["warnings"])
            self.assertEqual(item["quality"], "320 kbit/s")
        warnings = match.reasons(
            {"rejections": [{"reason": "Unknown album /private/file"}, {"reason": "Bearer SECRET"}]}
        )
        self.assertEqual(warnings, ["Unbekanntes Album", "Sonstiger Lidarr-Einwand"])

    def test_already_in_library_and_album_folder_hint(self):
        self.assertEqual(match.folder_album_hint("Artist - Album", "Artist"), "Album")
        self.assertEqual(match.folder_album_hint("Other - Album", "Artist"), "")
        api = Mock()
        fixture = {"tracks": [dict(id=3)]}
        track = dict(id=3, hasFile=True, trackFileId=9)
        api.get.side_effect = [track, dict(id=9, path="/a/b"), track, dict(id=9, path="/a/c")]
        self.assertTrue(match.same_library_file(api, "/a/b", fixture))
        self.assertFalse(match.same_library_file(api, "/a/b", fixture))

    def test_multiple_inputs_per_cli_dry_run_real_queue_and_offline_report(self):
        import contextlib
        import io
        import json
        import os
        import time

        import imports24_cli

        paths = []
        for i in [1, 2]:
            folder = self.download / f"Takeout{i}"
            folder.mkdir()
            child = folder / "first.flac"
            child.write_bytes(b"copy")
            os.utime(child, (1000, 1000))
            paths.append("/ssd_downloads/" + folder.name)
            self.call(
                "batch_profile",
                kind="takeout",
                folder=paths[-1],
                name=str(i),
                enabled=True,
                owner=True,
                minimum_age=600,
            )
        with contextlib.redirect_stdout(io.StringIO()) as text:
            self.assertEqual(imports24_cli.main(["import", *paths], self.call), 0)
        self.assertEqual([json.loads(r)["added"] for r in text.getvalue().splitlines()], [1, 1])
        self.assertFalse(self.call("batch_list")["batch"])
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(imports24_cli.main(["import", *paths, "/unknown", "--confirm"], self.call), 1)
        self.assertFalse(self.call("batch_list")["batch"])
        self.assertEqual(imports24_cli.main(["stage", *paths, "--quiet", "--confirm"], self.call), 0)
        self.assertEqual(len(self.call("batch_list")["batch"]), 2)
        self.allowed = False
        self.assertEqual(self.call("batch_report", name="1")["bytes"], 4)
        self.assertEqual(imports24_cli.main(["import", *paths, "--quiet", "--report"], self.call), 0)
        self.allowed = True
        os.utime(child, (time.time() - 300, time.time() - 300))
        with self.assertRaisesRegex(ValueError, "Ruhezeit"):
            self.call("batch_scan", name="2", preview=True)
