"""Real offline Beets tag writes. All media here are generated single tones."""

import os
import shutil
import unittest
from unittest.mock import patch

import discovery25_beets as writer
import music22
import music_audio as audio
import music_metadata
import test_imports24_upgrade
import test_music22
import test_music_batch

REAL = test_music22.CODECS and shutil.which("beet")


def enable(call, enabled=True):
    state = call("imports.care.status")
    return call(
        "imports.care.save",
        revision=state["revision"],
        config=dict(state["config"], beets_write=enabled),
        confirm=True,
    )


@unittest.skipUnless(REAL, "Beets and codecs required")
class Queue(unittest.TestCase):
    def setUp(self):
        self.case = test_music22.MusicTest()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.call = self.case.call
        self.ctx = self.case.ctx
        self.path = self.case.path
        self.path.unlink()
        test_music22.generate(self.path)
        self.initial = self.path.read_bytes()

    def test_trial_writes_only_copy_and_records_actual_beets_version(self):
        self.assertFalse(self.call("imports.care.status")["config"]["beets_write"])
        self.assertTrue(enable(self.call)["config"]["beets_write"])
        self.case.trial()
        self.assertEqual(len(self.case.service.bodies), 1, self.call("status"))
        with music22.database(self.ctx) as db:
            job = db.job(self.case.case["id"])
        evidence = job["evidence"][0]
        self.assertRegex(evidence["changes"]["writer"], r"^Beets \d")
        path = self.case.stage / job["work"] / evidence["path"]
        actual = audio.verify_copy(path)
        self.assertEqual(actual["tags"]["artist"], "Artist")
        self.assertEqual(actual["tags"]["album"], "Album")
        self.assertEqual(actual["pcm"], audio.verify_copy(self.path)["pcm"])
        self.assertEqual(self.initial, self.path.read_bytes())
        music22.tick(self.ctx)
        self.assertEqual(len(self.case.service.bodies), 1)

    def test_no_transfer_or_fallback_on_beets_failure(self):
        enable(self.call)
        with patch.object(writer, "_python", side_effect=FileNotFoundError):
            self.case.trial()
        self.assertFalse(self.case.service.bodies)
        msg = self.call("status")["jobs"][0]
        self.assertEqual(msg["status"], "review", msg)
        self.assertIn("Beets", msg["reason"])
        self.assertEqual(self.initial, self.path.read_bytes())

    def test_independent_bytes_multivalue_fields_and_ids(self):
        import mutagen

        self.case.call("save", cover=False)
        enable(self.call)
        for ext in (".mp3", ".flac"):
            with self.subTest(ext=ext), music22.database(self.ctx) as db:
                row = music_metadata.create(db, "fixture" + ext, 500000)
                path = music_metadata.path_of(row)
                test_music22.generate(path)
                item = mutagen.File(path, easy=True)
                for key in writer.IDS:
                    del item[key]
                item["genre"] = ["Spoken", "Example"]
                item.save()
                genres = mutagen.File(path, easy=True)["genre"]
                source = audio.verify_copy(path)
                edits = {
                    "musicbrainz_trackid": "new-recording",
                    "musicbrainz_albumid": "new-release",
                    "musicbrainz_releasetrackid": "new-id",
                    "artist": "Älla",
                    "albumartist": "Älla",
                    "album": "Test",
                    "tracknumber": "1",
                    "discnumber": "2",
                }
                change = writer.select(db, "new-release", audio.sha256_file(path))
                self.assertRegex(change(path, source, edits), r"^Beets \d")
                after = audio.verify_copy(path)
                self.assertEqual(source["pcm"], after["pcm"])
                self.assertEqual(source["tags"] | edits, after["tags"])
                self.assertEqual(mutagen.File(path, easy=True)["genre"], genres)
                with patch.object(writer, "_run", side_effect=AssertionError):
                    self.assertFalse(
                        audio.edit_copy(
                            path,
                            {"file": path.name, "tags": edits},
                            dict(db.config, cover=False),
                            after,
                            path.parent,
                            path.parent,
                            {},
                            writer=change,
                        )
                    )

    def test_foreign_paths_links_conflicts_and_failed_readback_protect_files(self):
        enable(self.call)
        with music22.database(self.ctx) as db:
            row = music_metadata.create(db, "fixture.flac", 500000)
            path = music_metadata.path_of(row)
            path.write_bytes(self.initial)
            proof = audio.verify_copy(path)
            raw = audio.sha256_file(path)
            write = writer.select(db, "m-release", raw)
            edits = {"album": "Test"}
            with patch.object(writer, "_run", side_effect=AssertionError):
                with self.assertRaises(audio.Review):
                    write(self.path, proof, edits)
                linked = path.parent / "other.flac"
                linked.hardlink_to(path)
                with self.assertRaises(audio.Review):
                    write(path, proof, edits)
                linked.unlink()
                with self.assertRaisesRegex(audio.Review, "Aufnahme nicht eindeutig"):
                    write(path, proof, {"musicbrainz_trackid": "another-recording"})
                with self.assertRaises(audio.Review):
                    writer.select(db, "wrong-release", raw)(path, proof, edits)
                with self.assertRaises(audio.Review):
                    writer.select(db, "m-release", "other")(path, proof, edits)
            with (
                patch.object(writer, "_run", return_value="test"),
                self.assertRaisesRegex(audio.Review, "Metadaten"),
            ):
                write(path, proof, edits)
            with self.assertRaisesRegex(audio.Review, "Toninhalt"):
                write(path, dict(proof, pcm="different"), edits)
            self.assertEqual(path.read_bytes(), self.initial)
            self.assertEqual(self.path.read_bytes(), self.initial)
            self.assertFalse(list(self.case.stage.glob(".beets-retag-*")))

    def test_no_worker_by_default_or_when_music_tags_disabled(self):
        self.case.call("save", tags=False)
        with music22.database(self.ctx) as db:
            self.assertIsNone(writer.select(db, "m-release", "original"))
        enable(self.call)
        with patch.object(writer, "_run", side_effect=AssertionError):
            self.case.trial()
        self.assertEqual(len(self.case.service.bodies), 1)

    def test_limit_to_approved_fields_and_preserve_cover(self):
        import mutagen
        from mutagen.flac import Picture

        enable(self.call)
        with music22.database(self.ctx) as db:
            row = music_metadata.create(db, "fixture.flac", 500000)
            path = music_metadata.path_of(row)
            path.write_bytes(self.initial)
            file = mutagen.File(path)
            pic = Picture()
            pic.type, pic.mime, pic.data = 3, "image/jpeg", b"fixture"
            file.add_picture(pic)
            file["artist"] = ["Artist", "Other"]
            file["comment"] = ["not included in preview"]
            file.save()
            proof = audio.verify_copy(path)
            change = writer.select(db, "m-release", audio.sha256_file(path))
            with self.assertRaisesRegex(audio.Review, "weitere Werte"):
                change(path, proof, {"artist": "Artist"})
            edits = {"album": "Album"}
            run = writer._run

            def damage(home, temp, ids, edits):
                result = run(home, temp, ids, edits)
                out = mutagen.File(temp)
                out.clear_pictures()
                out.save()
                return result

            with (
                patch.object(writer, "_run", side_effect=damage),
                self.assertRaisesRegex(audio.Review, "Cover"),
            ):
                change(path, proof, edits)
            self.assertRegex(change(path, proof, edits), r"^Beets \d")
            actual = mutagen.File(path)
            self.assertEqual(actual["artist"], ["Artist", "Other"])
            self.assertEqual(actual["comment"], ["not included in preview"])
            self.assertEqual(actual.pictures[0].data, pic.data)

    def test_release_switch_requires_explicit_same_recording(self):
        enable(self.call)
        with music22.database(self.ctx) as db:
            row = music_metadata.create(db, "fixture.flac", 500000)
            path = music_metadata.path_of(row)
            path.write_bytes(self.initial)
            proof = audio.verify_copy(path)
            raw = audio.sha256_file(path)
            edits = {"musicbrainz_albumid": "new-release", "musicbrainz_releasetrackid": "new-position"}
            with self.assertRaises(audio.Review):
                writer.select(db, "new-release", raw)(path, proof, edits)
            write = writer.select(db, "new-release", raw, edition_change=True)
            with self.assertRaises(audio.Review):
                write(path, proof, dict(edits, musicbrainz_trackid="other"))
            self.assertEqual(path.read_bytes(), self.initial)
            write(path, proof, edits)
            final = audio.verify_copy(path)
            self.assertEqual(final["tags"], proof["tags"] | edits)
            self.assertEqual(final["pcm"], proof["pcm"])

    def test_replaygain_after_beets_preserves_tagged_audio(self):
        enable(self.call)
        with music22.database(self.ctx) as db:
            row = music_metadata.create(db, "fixture.flac", 500000)
            path = music_metadata.path_of(row)
            path.write_bytes(self.initial)
            proof = audio.verify_copy(path)
            write = writer.select(db, "m-release", audio.sha256_file(path))
            edits = audio.edit_copy(
                path,
                {"file": path.name, "tags": {"artist": "Artist", "album": "Test"}},
                dict(db.config, gain=True, cover=False),
                proof,
                path.parent,
                path.parent,
                {},
                writer=write,
            )
            self.assertRegex(edits["writer"], r"^Beets \d")
            self.assertIn("replaygain_track_gain", edits)
            final = audio.verify_copy(path)
            self.assertEqual(final["pcm"], proof["pcm"])
            self.assertEqual(final["tags"]["artist"], "Artist")
            self.assertEqual(final["tags"]["album"], "Test")


@unittest.skipUnless(REAL, "Beets and codecs required")
class Takeout(unittest.TestCase):
    def setUp(self):
        self.case = test_imports24_upgrade.Takeout()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        enable(self.case.call)

    def test_upgrade_uses_beets_and_preserves_old_mp3_and_input_flac(self):
        self.case.invoke()
        self.assertEqual(len(self.case.service.bodies), 1)
        with music22.database(self.case.ctx) as db:
            job = next(db.jobs("status='sent'"))
        self.assertRegex(job["evidence"][0]["changes"]["writer"], r"^Beets \d")
        self.assertEqual(self.case.source.read_bytes(), self.case.pristine)
        self.assertEqual(self.case.old.read_bytes(), self.case.before)


@unittest.skipUnless(REAL, "Beets and codecs required")
class Batch(unittest.TestCase):
    def setUp(self):
        self.batch = test_music_batch.Batch()
        self.batch.setUp()
        self.addCleanup(self.batch.doCleanups)
        self.call = self.batch.call
        self.source = self.batch.source / "First.mp3"
        test_music22.generate(self.source)
        self.initial = self.source.read_bytes()
        enable(self.call)

    def test_confirmed_correction_can_be_reverted(self):
        self.call("batch_scan", name="Archiv")
        original = self.batch.stage()[0]["id"]
        params = {"ids": [original], "artist": 2, "album": 3, "track": 4}
        plan = self.call("batch_preview", **params)
        self.call("batch_apply", revision=plan["revision"], **params)
        entries = self.batch.stage()
        ident = next(row["id"] for row in entries if row.get("parent") == original)
        with music22.database(self.batch.ctx) as db:
            row = db.get("audio-entry:" + ident)
            self.assertRegex(row["writer"], r"^Beets \d")
            self.assertEqual(row["proof"]["tags"]["artist"], "Artist")
        self.call("batch_revert", id=ident)
        self.assertEqual(self.source.read_bytes(), self.initial)
        self.assertEqual(len(self.call("metadata_list")["entries"]), 1)

    def test_explicit_single_track_uses_beets_after_approval(self):
        import mutagen

        from music_lidarr import Lidarr

        path = self.batch.case.download / "First.flac"
        test_music22.generate(path)
        item = mutagen.File(path, easy=True)
        item["artist"] = "Artist"
        item.save()
        os.utime(path, (1000, 1000))
        initial = path.read_bytes()
        service = self.batch.case.service
        original = Lidarr.get

        def respond(api, route, **params):
            if route == "manualimport":
                return [
                    {
                        "path": params["folder"] + "/source.flac",
                        "size": len(initial),
                        "quality": test_music22.QUALITY,
                        "artist": {"id": 2},
                        "album": {"id": 3},
                        "albumReleaseId": 5,
                        "tracks": [service.track],
                        "rejections": [],
                    }
                ]
            return original(api, route, **params)

        self.call("metadata_take", source="download", path="/ssd_downloads/First.flac")
        entry = self.batch.stage()[0]
        with music22.database(self.batch.ctx) as db:
            db.put("tested", audio.digest(db.config))
        with patch.object(Lidarr, "get", respond):
            p = {"id": entry["id"], "artist": 2, "album": 3, "track": 4}
            plan = self.call("metadata_preview", **p)
            self.call("metadata_submit", **p, revision=plan["revision"])
            self.assertFalse(service.bodies)
            self.batch.stage()
        self.assertEqual(len(service.bodies), 1)
        with music22.database(self.batch.ctx) as db:
            job = next(db.jobs("status='sent'"))
            self.assertRegex(job["evidence"][0]["changes"]["writer"], r"^Beets \d")
            source = music_metadata.path_of(db.get("audio-entry:" + entry["id"]))
            self.assertEqual(source.read_bytes(), initial)
        self.assertEqual(path.read_bytes(), initial)
