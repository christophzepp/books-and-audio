"""Integrated correction and source verification. No external traffic."""

import hashlib
import os
import unittest
from unittest.mock import patch

import mutagen

import imports25_assignment as assignments
import imports25_resolution
import imports25_review
import music22
import music_batch
import music_metadata as meta
import test_imports24_matching as f
import test_imports25 as fixture
import test_music22 as codec
from music_audio import Review, digest, stamp


class Sources(unittest.TestCase):
    setUp = fixture.TestMaintenance.setUp
    sample = fixture.TestMaintenance.sample
    queue = fixture.TestMaintenance.queue
    age = fixture.TestMaintenance.age
    call = fixture.TestMaintenance.call

    def _coarse_time(self):
        # A same-inode rewrite can share the previous ctime tick on overlayfs.
        def frozen(st):
            snapshot = stamp(st)
            snapshot[4] = 100
            return snapshot

        for module in ("music_audio", "music_batch", "imports25_review", "imports23_inventory"):
            self.enterContext(patch(module + ".stamp", frozen))

    def _offer(self, *, sibling=False):
        self.queue()
        sample = self.sample()
        if sibling:
            self.sample("other.flac")
        offered = self.call("review.rows")["rows"][0]
        ref = dict(id=14, proof=offered["proof"])
        files = self.call("review.files", **ref)["items"]
        key = next(x["key"] for x in files if x["path"].endswith("/test.flac"))
        return sample, dict(**ref, key=key, confirm=True)

    def test_unknown_artist_row_and_change_denial(self):
        self._coarse_time()
        old = self.queue()
        sample = self.sample()
        row = self.api.queue.return_value[0]
        row.update(
            artistId=None,
            albumId=None,
            statusMessages=[dict(title="Unknown Artist", messages=["could not import"])],
        )
        current = music22.queue_record(row)
        key = music22.identity(self.db.config, current)
        old.update(id=key, row=current)
        self.db.save(old, "waiting", "unknown artist")
        self.api.get.return_value = [dict(id=2, artistName="New")]
        offered = self.call("review.rows", unknown=True)["rows"][0]
        self.assertEqual(len(offered["issues"]), 2)
        ref = dict(id=14, proof=offered["proof"])
        found = self.call("review.suggest", query="New", **ref)
        self.assertEqual(found["artists"][0]["id"], 2)
        file = self.call("review.files", **ref)["items"][0]
        self.call("review.stage", key=file["key"], confirm=True, **ref)
        task = self.db.get("batch")[0]
        root, rel = music_batch.validate(self.db, self.api, self.ctx, task)
        self.assertEqual(root / rel, sample)
        sample.write_bytes(b"changed")
        self.age(sample)
        self.assertEqual(music_batch.stamp(sample.stat()), task["file"]["stamp"])
        with self.assertRaisesRegex(Review, "Dateiinhalt"):
            music_batch.validate(self.db, self.api, self.ctx, task)
        row.update(downloadId="substituted")
        with self.assertRaises(Review):
            self.call("review.files", **ref)

    def test_hash_only_selected_file_then_reuse_copy_hash(self):
        with patch.object(imports25_review, "source_sha256", wraps=imports25_review.source_sha256) as read:
            sample, payload = self._offer(sibling=True)
            read.assert_not_called()
            self.call("review.stage", **payload)
            read.assert_called_once()
            task = self.db.get("batch")[0]
            self.assertEqual(task["file"]["source_sha256"], hashlib.sha256(b"fixture").hexdigest())
            self.assertEqual(read.call_args.args[1] / read.call_args.args[2], sample)
            with patch.object(meta, "inspect", side_effect=lambda db, row: row):
                row = music_batch.work(self.db, self.api, self.ctx, task)
            read.assert_called_once()
            self.assertEqual(row["hash"], task["file"]["source_sha256"])

    def test_no_grandfathering_of_unpinned_reassignments(self):
        _, payload = self._offer()
        self.call("review.stage", **payload)
        task = self.db.get("batch")[0]
        del task["file"]["source_sha256"]
        with patch.object(music_batch, "copy_checked", side_effect=AssertionError):
            for check in (music_batch.validate, music_batch.work):
                with self.assertRaisesRegex(Review, "Inhaltsnachweis"):
                    check(self.db, self.api, self.ctx, task)

    def test_swap_between_snapshot_and_copy_cannot_publish(self):
        self._coarse_time()
        sample, payload = self._offer()
        self.call("review.stage", **payload)
        task = self.db.get("batch")[0]
        copy = music_batch.copy_checked

        def changed(*args):
            sample.write_bytes(b"changed")
            self.age(sample)
            self.assertEqual(music_batch.stamp(sample.stat()), task["file"]["stamp"])
            return copy(*args)

        with patch.object(music_batch, "copy_checked", side_effect=changed), \
                patch.object(meta, "store", side_effect=AssertionError):
            with self.assertRaisesRegex(Review, "Dateiinhalt"):
                music_batch.work(self.db, self.api, self.ctx, task)
        self.assertFalse(self.db.get("staged", {}))
        self.assertEqual(list(music22.STAGE.iterdir()), [])
        self.assertEqual(sample.read_bytes(), b"changed")

    def test_replacement_during_confirmation_is_not_enqueued(self):
        sample, payload = self._offer()
        read = os.read

        def changed(fd, count):
            block = read(fd, count)
            if block == b"fixture":
                sample.unlink()
                sample.write_bytes(b"changed")
                self.age(sample)
            return block

        with patch("imports25_review.os.read", side_effect=changed):
            with self.assertRaises(Review):
                self.call("review.stage", **payload)
        self.assertFalse(self.db.get("batch", []))

    def test_queue_quality_comparison_includes_external_and_warning_entries(self):
        self.queue()
        row = self.api.queue.return_value[0]
        row.update(quality=dict(quality=dict(name="mp3-320")))
        self.api.queue.return_value.extend(
            [
                dict(row, id=15, downloadClient="Other", quality=dict(quality=dict(name="flac"))),
                dict(
                    row,
                    id=16,
                    albumId=22,
                    status="warning",
                    trackedDownloadState=None,
                    statusMessages=[dict(messages=["unknown"])],
                ),
            ]
        )
        data = self.call("review.rows")
        self.assertEqual(data["total"], 3)
        self.assertEqual(data["rows"][0]["comparison"][0]["queue_id"], 15)
        self.assertFalse(data["rows"][1]["can_stage"])
        self.assertEqual(self.call("review.rows", query="unknown")["total"], 1)

    def test_extra_tag_roots_never_follow_links_or_unregistered_paths(self):
        root = self.root / "extra"
        root.mkdir()
        (root / "tape").mkdir()
        path = root / "tape" / "test.flac"
        path.write_bytes(b"original")
        (root / "tape" / "alias.flac").symlink_to(path)
        self.age(path)
        with (
            patch.object(imports25_review, "BASE", root),
            patch.object(imports25_review, "roots", return_value=["tape"]),
        ):
            for alias, name in [("unknown", "test.flac"), ("tape", "../test.flac"), ("tape", "alias.flac")]:
                with self.assertRaises((Review, OSError)):
                    self.call("review.read", alias=alias, name=name)
            args = dict(alias="tape", name="test.flac")
            result = self.call("review.read", **args)
            self.call("review.read", **args, proof=result["proof"], confirm=True)
            task = self.db.get("batch")[0]
            base, rel = music_batch.validate(self.db, self.api, self.ctx, task)
            self.assertEqual(base / rel, path)
            path.write_bytes(b"new")
            with self.assertRaises(Review):
                music_batch.validate(self.db, self.api, self.ctx, task)


@unittest.skipUnless(codec.CODECS, "FFmpeg required")
class Assignments(unittest.TestCase):
    setUp = f.TestTagMatcher.setUp
    call = f.TestTagMatcher.call
    snapshot = f.TestTagMatcher.snapshot
    save = f.TestTagMatcher.save

    def real(self, db, switch):
        row = meta.create(db, "fixture.flac", 100000)
        path = meta.path_of(row)
        codec.generate(path)
        tags = mutagen.File(path, easy=True)
        for k, v in dict(
            artist="Artist", album="Album", albumartist="Artist", tracknumber="7", discnumber="2"
        ).items():
            tags[k] = v
        if switch:
            tags["musicbrainz_albumid"] = "old-edition"
            tags["musicbrainz_releasetrackid"] = "old-slot"
        tags.save()
        row.update(bytes=path.stat().st_size, size=path.stat().st_size, status="ready", source="upload")
        with patch.object(meta, "beet", return_value={}):
            row = meta.inspect(db, row)
        db.put("tested", digest(db.config))
        db.put("auto", True)
        return row, path.read_bytes()

    def test_real_edition_switch_dry_preview_replay_and_commit(self):
        self.save(dict(recalculate=True))
        with music22.database(self.ctx) as db, patch.object(meta, "beet", return_value={}):
            row, original = self.real(db, True)
            api = music22.Lidarr(db.config, self.ctx)
            read = api.get
            service = self.service

            def router(route, **kw):
                if route == "manualimport":
                    file = kw["folder"] + "/source.flac"
                    copy = db.get("audio-entry:" + kw["folder"].split("/")[-1])
                    return [
                        dict(
                            path=file,
                            size=copy["size"],
                            artist=dict(id=2),
                            album=dict(id=3),
                            albumReleaseId=5,
                            tracks=[service.track],
                            quality=codec.QUALITY,
                            rejections=[],
                        )
                    ]
                return read(route, **kw)

            api.get = router
            handle = lambda action, **p: assignments.handle(db, api, self.ctx, action, p)
            ref = dict(id=row["id"], artist=2, album=3)
            tracks = handle("tracks", **ref)
            self.assertTrue(tracks["tracks"][0]["same"])
            preview = handle("preview", **ref, edition=tracks["edition"], mbid=tracks["mbid"], track=4)
            self.assertEqual(preview["after"]["tracknumber"], "1")
            self.assertTrue(preview["switch"])
            with self.assertRaises(Review):
                handle("apply", ticket=preview["ticket"], confirm=True)
            self.assertFalse(service.bodies)
            handle("apply", ticket=preview["ticket"], confirm=True, change=True)
            with self.assertRaises(Review):
                handle("apply", ticket=preview["ticket"], confirm=True, change=True)
            music_batch.tick(db, api, self.ctx, 101)
            self.assertEqual(len(service.bodies), 1, db.get("batch"))
            self.assertEqual(meta.path_of(row).read_bytes(), original)
            job = service.bodies[0]
            self.assertEqual(job["files"][0]["trackIds"], [4])
            self.assertFalse(job["replaceExistingFiles"])
            self.assertEqual(handle("report")["rows"][0]["status"], "sent")

    def test_wrong_recording_and_position_fix(self):
        self.save(dict(agent_fix=True))
        with music22.database(self.ctx) as db, patch.object(meta, "beet", return_value={}):
            row, original = self.real(db, False)
            api = music22.Lidarr(db.config, self.ctx)
            ref = dict(id=row["id"], artist=2, album=3, track=4, edition=5, mbid="m-release")
            with patch.dict(self.service.track, foreignRecordingId="other"), self.assertRaises(Review):
                assignments.assignment(db, api, self.ctx, ref)
            result = imports25_resolution.correct(db, api, self.ctx, row, ref)
            self.assertEqual(result["proof"]["tags"]["tracknumber"], "1")
            self.assertEqual(result["proof"]["tags"]["discnumber"], "1")
            self.assertEqual(result["proof"]["pcm"], row["proof"]["pcm"])
            self.assertEqual(meta.path_of(row).read_bytes(), original)
