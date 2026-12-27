"""Temporary real MP3/FLAC media and simulated Lidarr. No network or original user files."""

import os
import shutil
import time
import unittest
from unittest.mock import patch

import imports24_upgrade as upgrade
import music22
import music_audio
import test_imports24 as suite
import test_music22 as fixture


class Candidate(unittest.TestCase):
    def test_scoped_rejections_and_exact_track_count(self):
        item = dict(
            artist=dict(id=2),
            album=dict(id=3),
            albumReleaseId=4,
            path="/test/source.flac",
            tracks=[dict(id=9)],
            quality=fixture.QUALITY,
        )
        for kwargs in (
            dict(downloadId="foreign"),
            dict(additionalFile=True),
            dict(tracks=[dict(id=1), dict(id=2)]),
            dict(quality=dict(quality=dict(name="mp3"))),
            dict(rejections=[dict(reason="Audio damaged")]),
        ):
            with self.assertRaises(ValueError):
                upgrade._folder_commit_file(dict(item, **kwargs))
        approved = upgrade._folder_commit_file(dict(item, rejections=[dict(reason="Has missing tracks")]))
        self.assertEqual(approved["trackIds"], [9])


@unittest.skipUnless(fixture.CODECS and shutil.which("beet"), "ffmpeg and Beets required")
class Takeout(unittest.TestCase):
    call = fixture.MusicTest.call
    snapshot = suite.TestImportAutomation.snapshot
    save = suite.TestImportAutomation.save

    def setUp(self):
        fixture.MusicTest.setUp(self)
        self.library = self.stage.parent / "library"
        self.library.mkdir()
        patcher = patch.object(music22, "LIBRARY", self.library)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.old = self.library / "Before.mp3"
        self.source = self.download / "Takeout/First.flac"
        self.source.parent.mkdir()
        self.target = self.library / "A/First.flac"
        self.target.parent.mkdir()
        fixture.generate(self.source)
        fixture.generate(self.old)
        self.pristine = self.source.read_bytes()
        self.before = self.old.read_bytes()
        self.existing = dict(
            id=19,
            path="/data/music/Before.mp3",
            albumId=3,
            size=len(self.before),
            quality={"quality": {"id": 1, "name": "MP3-320"}},
        )
        self.reject = [dict(reason="Has missing tracks")]
        self.albumConflict = False
        self.changing = False
        self.undone = False
        self.artist = {}
        self.manualCount = 0
        self.save(dict(takeout_flac=True))
        self.profile = dict(
            name="takeout",
            kind="takeout",
            enabled=True,
            folder="/ssd_downloads/Takeout",
            owner=True,
            auto=True,
        )
        self.call("batch_profile", **self.profile)
        with music22.database(self.ctx) as db:
            db.put("auto", True)
            db.put("tested", music_audio.digest(db.config))
            db.put("last", time.time())
        self.call("batch_scan", name="takeout")
        patcher = patch("music_lidarr.request", side_effect=self.request)
        patcher.start()
        self.addCleanup(patcher.stop)

    def request(self, url, params, headers, data=None, method=None, auth=None):
        route = url.split("/api/v1/")[-1]
        if route == "artist/2":
            return dict(id=2, artistName="Artist", qualityProfileId=12, **self.artist)
        if route == "manualimport":
            self.manualCount += 1
            if self.changing and self.manualCount == 2:
                self.old.write_bytes(self.before[:-2] + b"zz")
            return [
                dict(
                    id=20,
                    path=params["folder"] + "/source.flac",
                    size=len(self.pristine),
                    artist=dict(id=2),
                    album=dict(id=3),
                    albumReleaseId=5,
                    quality=fixture.QUALITY,
                    tracks=[dict(self.service.track, hasFile=True, trackFileId=19)],
                    rejections=self.reject,
                )
            ]
        if self.undone and route == "history":
            restored = dict(
                id=14,
                eventType="trackFileImported",
                albumId=3,
                trackId=4,
                data=dict(
                    fileId="12",
                    droppedPath=self.service.bodies[1]["files"][0]["path"],
                    importedPath=self.existing["path"],
                ),
            )
            return dict(records=[restored], totalRecords=1)
        if route == "trackfile":
            if self.undone:
                return [dict(self.existing, id=12)]
            if self.service.ready:
                return [
                    dict(
                        id=10,
                        path="/data/music/A/First.flac",
                        size=self.target.stat().st_size,
                        quality=fixture.QUALITY,
                        artistId=2,
                        albumId=3,
                    )
                ]
            return [self.existing]
        if route == "track":
            result = [
                dict(
                    self.service.track,
                    hasFile=True,
                    trackFileId=12 if self.undone else 10 if self.service.ready else 19,
                ),
                dict(
                    self.service.track,
                    id=6,
                    foreignRecordingId="m-second",
                    foreignTrackId="m-recording-2",
                    title="Missing",
                    trackNumber="2",
                ),
            ]
            if self.albumConflict and params.get("albumId"):
                result[1].update(hasFile=True, trackFileId=19)
            return result
        return self.service.request(url, params, headers, data, method, auth)

    def invoke(self):
        music22.tick(self.ctx)
        self.assertEqual(self.source.read_bytes(), self.pristine)
        return self.call("batch_report", name="takeout")

    def blocked(self):
        report = self.invoke()
        self.assertEqual(self.service.bodies, [], report)
        self.assertEqual(report["rows"][0]["state"], "inspected", report)

    def test_backup_integrity_copy_mode_confirmation_and_rollback(self):
        report = self.invoke()
        self.assertEqual(len(self.service.bodies), 1, report)
        command = self.service.bodies[0]
        self.assertFalse(command["replaceExistingFiles"])
        self.assertEqual(command["importMode"], "copy")
        self.assertTrue(command["files"][0]["disableReleaseSwitching"])
        self.assertNotIn("downloadId", command["files"][0])
        self.assertEqual(self.old.read_bytes(), self.before)
        job = self.call("status")["jobs"][0]
        job = self.call("history", id=job["id"])
        backup = self.stage / job["work"] / job["backups"][0]["copy"]
        self.assertEqual(backup.read_bytes(), self.before)
        self.assertNotEqual(backup.stat().st_ino, self.old.stat().st_ino)
        path = self.stage / job["work"] / job["evidence"][0]["path"]
        self.assertNotEqual(path.stat().st_ino, self.source.stat().st_ino)
        shutil.copyfile(path, self.target)
        self.service.ready = True
        self.assertEqual(self.invoke()["rows"][0]["state"], "verified")
        self.call("rollback", id=job["id"], revision=job["plan"]["revision"])
        self.assertEqual(len(self.service.bodies), 2)
        self.assertEqual(self.service.bodies[1]["files"][0]["quality"], self.existing["quality"])
        self.undone = True
        self.invoke()
        with music22.database(self.ctx) as db:
            undo = db.job(music_audio.digest(["rollback", job["id"]]))
            self.assertEqual(undo["status"], "verified", undo["reason"])
            self.assertEqual(undo["receipt"]["4"]["id"], 12)
        self.assertEqual(self.old.read_bytes(), self.before)

    def test_unrelated_destination_never_confirms_or_repeats(self):
        self.invoke()
        self.assertEqual(len(self.service.bodies), 1)
        self.target.write_bytes(b"wrong")
        self.service.ready = True
        for _ in range(2):
            self.assertEqual(self.invoke()["rows"][0]["state"], "uncertain")
        self.assertEqual(len(self.service.bodies), 1)

    def test_interrupted_flac_handoff_never_replays(self):
        self.service.drop = True
        for _ in range(3):
            self.invoke()
        self.assertEqual(len(self.service.bodies), 1)
        with music22.database(self.ctx) as db:
            job = next(db.jobs())
            self.assertEqual(job["status"], "uncertain", job["reason"])
            backup = self.stage / job["work"] / job["backups"][0]["copy"]
            self.assertEqual(backup.read_bytes(), self.before)

    def test_changed_mp3_between_backup_and_submit(self):
        self.changing = True
        self.blocked()
        self.assertEqual(self.manualCount, 2)
        self.assertTrue(self.old.read_bytes().endswith(b"zz"))

    def test_album_state_disagrees_or_multiple_tracks_share_the_file(self):
        self.albumConflict = True
        self.blocked()

    def test_quality_cutoff(self):
        self.service.profile["cutoff"] = 1
        self.blocked()

    def test_outside_artist_folder(self):
        self.artist.update(path="/data/music/Other")
        self.blocked()

    def test_unmonitored_album(self):
        self.service.album["monitored"] = False
        self.blocked()

    def test_unmonitored_artist(self):
        self.artist.update(monitored=False)
        self.blocked()

    def test_source_library_already_flac(self):
        self.existing["path"] = "/data/music/First.flac"
        self.blocked()

    def test_different_recording_blocks_automatic_change(self):
        import mutagen

        item = mutagen.File(self.old, easy=True)
        item["musicbrainz_trackid"] = "another"
        item.save()
        self.existing["size"] = self.old.stat().st_size
        self.blocked()

    def test_foreign_rejection_prevents_submission(self):
        self.reject.append(dict(reason="Unknown artist"))
        self.blocked()

    def test_hardlinked_original_never_subject_to_replace(self):
        os.link(self.old, self.library / "AlsoHere.mp3")
        self.blocked()

    def test_closed_media_window(self):
        self.allowed = False
        self.assertEqual(self.invoke()["rows"][0]["state"], "waiting")
        self.assertFalse(self.manualCount)
        self.assertFalse(self.service.bodies)

    def test_opt_in_gate_reset_and_profile_change(self):
        self.assertTrue(self.snapshot()["approved"])
        self.save(dict(takeout_flac=False))
        self.assertFalse(self.snapshot()["approved"])
        self.save(dict(takeout_flac=True))
        self.call("save", url="https://other.invalid", key="test")
        self.assertFalse(self.snapshot()["filters"]["takeout_flac"])
