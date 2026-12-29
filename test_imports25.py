"""Fixtures for native maintenance. No external service or network used."""

import os
import shutil
import sqlite3
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import imports23
import imports25
import imports25_audio
import imports25_cli
import imports25_clients as clients
import imports25_files as fs
import imports25_legacy as legacy
import imports25_mapper as mapper
import music22
from music_audio import Review, digest


class TestMaintenance(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        for directory in ("in", "library", "stage", "in/watch", "in/handoff", "in/blackhole"):
            (self.root / directory).mkdir()
        for mod, attr, name in (
            (music22, "DOWNLOADS", "in"),
            (music22, "LIBRARY", "library"),
            (music22, "STAGE", "stage"),
            (fs, "DOWNLOAD_WRITE", "in"),
            (fs, "LIBRARY_WRITE", "library"),
        ):
            p = patch.object(mod, attr, self.root / name)
            p.start()
            self.addCleanup(p.stop)
        self.api = Mock()
        self.api.queue.return_value = []
        self.api.get.return_value = []
        self.ctx = dict(
            media_allowed=Mock(return_value=True),
            notify=Mock(),
            seal=lambda x: "sealed",
            unseal=lambda x: "secret",
        )
        self.db = music22.Store(sqlite3.connect(":memory:", isolation_level=None))
        self.addCleanup(self.db.db.close)
        self.db.config.update(
            inbox="/in",
            library="/library",
            stage="/stage",
            enabled=True,
            gate_confirmed=True,
            sole_owner=True,
            url="http://lidarr:8686",
            quiet=30,
        )
        self.api.cfg = self.db.config
        self.db.put("auto", True)
        self.db.put("tested", digest(self.db.config))
        self.now = int(time.time())
        self.incoming = music22.DOWNLOADS / "watch" / "Sample"

    def test_confirmed_sab_identity_mapping_is_not_a_cleanup_root(self):
        profile = dict(prefix="/in", kind="sabnzbd", category="music")
        self.db.put("clients", {"sab": profile})
        self.db.config.update(source="sab", source_profile=profile, category="music")
        rule = dict(folder="/in", post="", enabled=True)
        raw = dict(clients={"sab": rule})
        cfg = imports25.validate(self.db, raw)
        self.assertEqual(clients.translate(profile, cfg["clients"]["sab"], "/in/music/disc"), "/in/music/disc")
        for path in ("/in", "/other/album", "/in/../escape"):
            with self.assertRaises(Review):
                clients.translate(profile, rule, path)
        for extra in (dict(watch=["/in"]), dict(trash="/in"), dict(clients={"sab": dict(rule, post="books")})):
            with self.assertRaises(Review):
                imports25.validate(self.db, raw | extra)
        for change in (dict(category="books"), dict(source="other"), dict(source_profile={})):
            with patch.dict(self.db.config, change), self.assertRaises(Review):
                imports25.validate(self.db, raw)
        for change in (dict(prefix="/remote"), dict(kind="transmission"), dict(category="")):
            other = profile | change
            self.db.put("clients", {"sab": other})
            self.db.config.update(source_profile=other)
            with self.assertRaises(Review):
                imports25.validate(self.db, raw)

    def call(self, action, **kw):
        return imports23.handle(self.db, self.api, self.ctx, "care." + action, kw)

    def save(self, **kw):
        return self.call(
            "save",
            revision=self.call("status")["revision"],
            config=dict(watch=["/in/watch"], age=30, **kw),
            confirm=True,
            auto_confirm=True,
        )

    def age(self, *files):
        for item in files:
            os.utime(item, (self.now - 4000,) * 2)

    def sample(self, name="test.flac"):
        self.incoming.mkdir(exist_ok=True)
        path = self.incoming / name
        path.write_bytes(b"fixture")
        self.age(path, self.incoming)
        return path

    def queue(self):
        row = dict(
            id=14,
            title="Album",
            downloadId="download",
            downloadClient="SABnzbd",
            outputPath="/in/watch/Sample",
            status="completed",
            trackedDownloadState="importFailed",
            albumId=2,
            artistId=7,
            size=8,
            sizeleft=0,
            indexer="Mock",
            protocol="usenet",
        )
        entry = music22.queue_record(row)
        job = dict(
            id=music22.identity(self.db.config, entry),
            row=entry,
            config=digest(self.db.config),
            plan={"triage": "mapping"},
        )
        self.db.save(job, "review", "Mock")
        self.api.get.return_value = dict(id=7, tags=[])
        self.api.pages.return_value = [
            dict(
                id=123,
                downloadId="download",
                eventType="grabbed",
                sourceTitle="Album",
                artistId=7,
                albumId=2,
                data={"indexer": "Mock", "releaseSource": "rss"},
            )
        ]
        self.api.queue.return_value = [row]
        return job

    def execute(self, plan=None, at=None):
        plan = plan or self.call("preview")
        self.call("apply", keys=[plan["rows"][0]["key"]], token=plan["token"], confirm=True)
        imports25.tick(self.db, self.api, self.ctx, at or self.now + 1)
        return self.call("status")["history"][0]["rows"][0]

    def test_idle_approval_and_schedule(self):
        self.sample()
        initial = self.call("status")
        self.api.queue.assert_not_called()
        self.save(handoff="/in/handoff", interval=300, auto=["stage"])
        self.assertRaises(Review, self.call, "save", revision=initial["revision"], config={}, confirm=True)
        self.assertEqual(len(self.call("status")["backups"]), 1)
        imports25.tick(self.db, self.api, self.ctx, self.now + 301)
        self.assertTrue(self.call("status")["history"][0]["dry"])
        self.assertTrue(self.incoming.is_dir())
        self.ctx["media_allowed"].return_value = False
        self.assertRaises(Review, self.call, "preview")

    def test_safe_shift_and_blackhole(self):
        self.sample()
        self.save(handoff="/in/handoff", blackhole="/in/blackhole", workers=2)
        self.assertEqual(self.execute()["state"], "done")
        self.assertTrue((music22.DOWNLOADS / "handoff/Sample/test.flac").is_file())
        self.assertEqual(self.execute()["action"], "blackhole")
        self.assertTrue((music22.DOWNLOADS / "blackhole/Sample/test.flac").is_file())

    def test_changed_manifest_and_protection(self):
        path = self.sample()
        self.save(handoff="/in/handoff")
        plan = self.call("preview")
        path.write_bytes(b"changed")
        self.assertEqual(self.execute(plan)["state"], "review")
        self.age(path)
        self.db.put("tested", "old")
        plan = self.call("preview")
        self.assertFalse(plan["approved"])
        self.assertRaises(
            Review, self.call, "apply", keys=[plan["rows"][0]["key"]], token=plan["token"], confirm=True
        )
        self.assertRaises(Review, self.save, handoff="/in/watch/other")
        self.assertRaises(Review, self.save, handoff="/in/../invalid")

    def test_alias_guard_symlink_no_overwrite(self):
        original = self.sample()
        (self.incoming / "other").symlink_to(original)
        self.save(handoff="/in/handoff")
        self.assertEqual(self.call("preview")["rows"][0]["action"], "hold")
        (self.incoming / "other").unlink()
        self.age(self.incoming)
        (music22.DOWNLOADS / "handoff/Sample").mkdir()
        self.assertEqual(self.execute()["state"], "review")
        self.assertTrue(original.exists())
        with patch.object(fs, "DOWNLOAD_WRITE", music22.LIBRARY):
            self.assertRaises(Review, fs.root, write=True)

    def test_recycle_exact_copy_then_purge(self):
        original = self.sample("file.nfo")
        self.save(trash="/in/trash", retention=1, junk=["*.nfo"])
        self.assertEqual(self.execute()["state"], "done")
        self.assertFalse(original.exists())
        state = self.call("status")
        p = dict(id=state["trash"][0]["id"], confirm=True, revision=state["revision"])
        self.assertRaises(Review, self.call, "purge", **p)
        self.call("restore", **p)
        self.assertEqual(original.read_bytes(), b"fixture")
        self.age(self.incoming)
        self.assertEqual(self.execute()["state"], "done")
        p["id"] = self.call("status")["trash"][0]["id"]
        with patch.object(imports25.time, "time", return_value=self.now + 87000):
            self.call("purge", **p)
        self.assertEqual(self.call("status")["trash"], [])

    def test_rename_and_filter_override(self):
        self.sample()
        self.incoming.rename(self.incoming.with_name("Sample Remix... "))
        self.save(rename=True, failed="/in/failed")
        self.assertEqual(self.execute()["state"], "done")
        result = self.call("preview", options=dict(extra_filters=["remix"], filtered="failed"))
        self.assertEqual(self.execute(result)["state"], "done")
        self.assertTrue((music22.DOWNLOADS / "failed/Sample Remix/test.flac").is_file())

    def test_queue_release_keep_and_remove(self):
        self.sample()
        job = self.queue()
        state = self.save(when="metadata", block_policy="remove", scope="queue")
        plan = self.call("preview")
        self.call("keep", keys=[plan["rows"][0]["key"]], token=plan["token"], confirm=True)
        self.assertEqual(self.call("preview")["rows"], [])
        self.call("clear_keep", revision=state["revision"], confirm=True)

        def remove(api, route, params):
            self.assertEqual(route, "queue/14")
            self.assertEqual(params["removeFromClient"], "false")
            self.assertEqual(params["blocklist"], "false")
            self.api.queue.return_value = []

        with patch("music_defects.delete", side_effect=remove):
            self.assertEqual(self.execute()["state"], "done")
        self.assertEqual(self.db.job(job["id"])["status"], "closed")

    def test_client_removal_requires_original_profile(self):
        from imports25_queue import removable_source

        row = dict(outputPath="/in/watch/one", downloadClient="client", protocol="torrent")
        cfg = dict(
            clients={"client": {"enabled": True}}, watch=["/in/watch"], seed=False, remove_client=True
        )
        db = Mock(config=dict(client="client", source="client", source_profile={"category": "one"}))
        db.get.return_value = {"client": {"category": "one"}}
        self.assertTrue(removable_source(db, cfg, row))
        self.assertFalse(removable_source(db, cfg | dict(seed=True), row))
        self.assertFalse(removable_source(db, cfg, row | dict(outputPath="/in/watch")))
        db.get.return_value = {"client": {"category": "two"}}
        self.assertFalse(removable_source(db, cfg, row))

    def test_missing_folder_delayed_proof(self):
        self.queue()
        self.save(missing_folder=True, missing_age=300, scope="queue")
        self.assertEqual(self.call("preview")["rows"][0]["action"], "hold")
        with patch.object(imports25.time, "time", return_value=self.now + 301):
            self.assertEqual(self.call("preview")["rows"][0]["kind"], "absent")

    def test_client_failure_halts_all(self):
        self.db.put(
            "clients",
            {"client": dict(kind="slskd", url="http://private", prefix="/in", secret="sealed", user="")},
        )
        self.save(clients={"client": dict(enabled=True, folder="/in/watch", post="")})
        with patch.object(clients, "Session", side_effect=OSError):
            self.assertRaises(Review, self.call, "preview")

    def test_slskd_completed_vs_failed(self):
        def data(state):
            return [
                dict(
                    username="name",
                    directories=[
                        dict(
                            directory="dir/Sample",
                            files=[dict(id="1", state=state, endedAt="2024-01-01T10:00:00Z")],
                        )
                    ],
                )
            ]

        self.assertFalse(clients.slskd(data("Completed, Errored"))["Sample"]["ready"])
        self.assertEqual(clients.slskd(data("Completed, Errored"))["Sample"]["failed"], 1)
        self.assertFalse(clients.slskd(data("InProgress"))["Sample"]["ready"])
        self.assertTrue(clients.slskd(data("Completed, Succeeded"))["Sample"]["ready"])

    def test_nzbget_single_retry(self):
        profile = dict(prefix="/downloads", category="music", kind="nzbget")
        rule = dict(post="", folder="/in/watch")
        cfg = dict(imports25.SETTINGS, retry_nzb=True)
        self.db.put("clients", dict(nzb=profile))
        history = dict(
            Category="music", Status="FAILURE", NZBID=1, HistoryTime=1, DestDir="/downloads/Sample"
        )

        def fetch(method, *params):
            return dict(listgroups=[], history=[history], version="21.1", editqueue=True)[method]

        with (
            patch.object(clients, "rpc", side_effect=lambda s, *args: fetch(*args)),
            patch.object(clients, "Session") as s,
        ):

            def observe():
                return clients.nzbget(self.db, cfg, "nzb", profile, s, rule, set(), self.now)[1][0]

            self.assertEqual(observe()["action"], "retry_nzb")
            clients.execute(self.db, self.ctx, cfg, observe())
            self.assertEqual(observe()["action"], "hold")

    def test_legacy_read_write(self):
        config = self.root / "config.json"
        config.write_text('{"LIDARR_API_KEY":"old","MAX_CONCURRENT_WORKERS":2,"unchanged":1}')
        self.assertTrue(legacy.update(config, True, True))
        self.assertNotIn("old", config.read_text())
        self.assertIn("unchanged", config.read_text())
        side = self.root / "secrets.json"
        self.assertEqual(side.stat().st_mode & 0o077, 0)
        self.assertEqual(legacy.load(config, {})["settings"]["LIDARR_API_KEY"], "old")
        self.assertEqual(legacy.warnings({"LIDAR_API_KEY": "x"})[0]["suggested"], "LIDARR_API_KEY")
        self.db.config.update(enabled=False)
        bundle = legacy.load(
            config, {"LIDARR_API_KEY": "new", "LIDARR_URL": "http://lidarr", "QBIT_URL": "http://qb"}
        )
        preview = self.call("legacy.inspect", bundle=bundle)
        self.assertNotIn("'new'", str(preview))
        self.call(
            "legacy.apply",
            bundle=bundle,
            revision=preview["revision"],
            proof=preview["proof"],
            confirm=True,
        )
        self.assertEqual(self.db.config["secret"], "sealed")
        self.assertEqual(self.call("status")["config"]["workers"], 2)

    def test_mapper_yaml_and_safe_swap(self):
        flags = mapper.template("plugins: [lyrics, embedart]\nlyrics: {sources: [genius, lrclib]}")["flags"]
        self.assertTrue(flags["genius"] and flags["cover"])
        self.assertRaises(Review, mapper.template, "plugins: [inline]")
        self.assertRaises(Review, mapper.template, "a: &k [1,2]\nb: *k")
        old = self.root / "old"
        new = self.root / "new"
        old.write_bytes(b"old")
        new.write_bytes(b"new")
        with fs.directory(self.root, Path()) as fd:
            mapper.exchange(fd, "old", new, mapper.stamp(old.stat()), mapper.sha256_file(new))
        self.assertEqual(old.read_bytes(), b"new")

    def test_mapper_pause_and_resume(self):
        path = music22.LIBRARY / "artist/album"
        path.mkdir(parents=True)
        track = path / "a.flac"
        track.write_bytes(b"fixture")
        self.age(track)
        preview = self.call("mapper.preview", refresh=True)
        self.assertEqual(preview["total"], 1)
        self.assertRaises(
            Review, self.call, "mapper.resume", revision=preview["revision"], flags={}, confirm=True
        )
        run = self.call(
            "mapper.resume", revision=preview["revision"], flags={}, confirm=True, external=True
        )
        self.call("mapper.stop", revision=run["revision"])
        run = self.call("mapper.resume", revision=run["revision"], flags={}, confirm=True, external=True)
        with patch.object(
            mapper, "album", side_effect=lambda db, api, ctx, r, row: row.update(state="done")
        ):
            mapper.tick(self.db, self.api, self.ctx, self.now)
            mapper.tick(self.db, self.api, self.ctx, self.now + 90)
        self.assertFalse(self.call("mapper.status")["active"])
        self.assertIn(str("/library/artist/album"), self.call("mapper.logs")["files"]["beets_done.log"])

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg")
    def test_audio_passthrough(self):
        self.assertFalse(imports25_audio.allowed(self.db))
        self.save(convert_extra=True)
        for ext in (".wav", ".m4a", ".ogg", ".aiff"):
            self.assertIn(ext, imports25_audio.allowed(self.db))
            f = self.root / ("sample" + ext)
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=1100:duration=1",
                    "-metadata",
                    "title=Track",
                    str(f),
                ],
                check=True,
            )
            result = imports25_audio.proof(f)
            self.assertGreater(result["samples"], 40000)
            self.assertEqual(result["unchanged"], mapper.sha256_file(f))

    def test_cli_flags(self):
        call = Mock(return_value=dict(rows=[]))
        self.assertEqual(imports25_cli.main(["-c", "-w", "2", "-k", "-f", "-n", "-q"], call), 0)
        call.assert_called_once_with(
            "imports.care.preview",
            target="",
            options=dict(scope="folders", workers=2, extra_filters=["karaoke"], filtered="failed"),
        )
        call.reset_mock()
        imports25_cli.main(["--clients", "--target", "name", "--dry-run", "-q"], call)
        call.assert_called_once_with("imports.care.preview", target="name", options={"scope": "clients"})
        call.reset_mock()
        imports25_cli.main(["mapper", "--dry-run", "--refresh-cache", "-q"], call)
        self.assertEqual(call.call_args_list[-1].args[0], "imports.care.mapper.preview")

    def test_journal_mirror_recovers_after_path_change(self):
        import contextlib

        import imports24_journal
        import imports25_journal

        self.db = music22.Store(sqlite3.connect(self.root / "music.sqlite", isolation_level=None))
        self.addCleanup(self.db.db.close)
        self.assertRaises(Review, self.save, journal="../bad.sqlite")
        self.db.config.update(inbox="/in", library="/library", stage="/stage")
        self.save(journal="music.sqlite")
        entry = dict(
            title="Eins",
            artist="Band",
            choice="selected",
            tools=[],
            state="sent",
            at=1,
            kind="Album",
            decision="apply",
            confidence=0.97,
            reason="approved",
        )
        imports24_journal.record_decision(self.db, entry, "job")
        imports24_journal.mark_applied(self.db, "job")
        self.save(journal="music-other.sqlite")
        for file in ("music.sqlite", "music-other.sqlite"):
            with contextlib.closing(sqlite3.connect(imports25_journal.destination(self.db, file))) as db:
                self.assertEqual(db.execute("SELECT applied FROM imports24_decisions").fetchall(), [(1,)])

    def test_legacy_held_items_retain_and_restore(self):
        import imports25_held

        self.incoming = music22.DOWNLOADS / "blackhole" / "Album"
        self.sample()
        self.save(blackhole="/in/blackhole", trash="/in/trash")
        record = dict(
            first_held="2026-01-01T10:00:00",
            last_checked="2026-01-02T10:00:00",
            signature=imports25_held.fingerprint(fs.manifest(music22.DOWNLOADS, Path("blackhole/Album"))),
        )
        items = {"/in/blackhole/Album": record, "/library/other": record}
        info = self.call("held.inspect", items=items)
        self.assertEqual(len(info["items"]), 1)
        self.assertEqual(info["skipped"], 1)
        self.call("held.inspect", items=items, proof=info["proof"], confirm=True)
        saved = self.call("held.status")
        self.assertEqual(saved["groups"][0]["bytes"], 7)
        state = self.call("held.trash", paths=["/in/blackhole/Album"], proof=saved["proof"], confirm=True)
        self.assertFalse(state["items"])
        self.assertFalse(self.incoming.is_dir())
        restored = self.call("status")
        self.call("restore", id=restored["trash"][0]["id"], revision=restored["revision"], confirm=True)
        self.assertTrue(self.incoming.is_dir())

    def test_ai_minimization_and_full_set(self):
        import imports23_matches
        import imports25_ai

        name = imports25_ai.source_name("/private/example/album", "disc/a.mp3")
        self.assertEqual(name, "album › disc › a.mp3")
        self.assertRaises(Review, imports25_ai.source_name, "/private/example/album", "../a.mp3")
        options = dict(confidence=80)
        choices = [
            dict(id=str(n), score=90, title="Track", existing=False, conflict=False) for n in range(60)
        ]
        item = dict(title="Song", choices=choices, filename=True, complete_set=True)
        self.assertRaises(Review, imports23_matches.question, self.ctx, "music.match", item, options)
        item["source_context"] = name
        self.ctx["ai"] = Mock(
            side_effect=[
                dict(ok=True, candidate_id="skip", confidence=1),
                dict(ok=True, candidate_id="50", confidence=0.97),
            ]
        )
        answer = imports23_matches.question(self.ctx, "music.match", item, options)
        self.assertEqual(answer["recommended"], "50")
        self.assertEqual(self.ctx["ai"].call_count, 2)
        self.assertEqual(self.ctx["ai"].call_args.args[1]["name"], name)
        self.ctx["ai"] = Mock(
            side_effect=[
                dict(ok=True, candidate_id="1", confidence=1),
                dict(ok=True, candidate_id="50", confidence=0.97),
            ]
        )
        answer = imports23_matches.question(self.ctx, "music.match", item, options)
        self.assertEqual(answer["decision"], "needs_review")

    def test_mapper_legacy_env_file(self):
        import care24_mapper

        env = self.root / "config.env"
        env.write_text(
            "API_KEY=test\nLIDARR_HOST=http://lidarr\nROOT_DIR=/library\nBEETS_CONFIG=/scripts/config.yaml"
        )
        env.chmod(0o600)
        (self.root / "config.yaml").write_text(mapper.adapter.UPSTREAM.read_text())
        self.db.config["enabled"] = False
        with patch.object(care24_mapper, "MAPPER_ENV", env):
            preview = care24_mapper.import_env(self.db, self.ctx, {}, False)
            self.assertTrue(preview["template"]["flags"]["lyrics"])
            care24_mapper.import_env(self.db, self.ctx, dict(proof=preview["proof"], confirm=True), True)
            self.assertTrue(self.call("mapper.status")["defaults"]["cover"])
            env.write_text(env.read_text().replace("/scripts/config.yaml", "/etc/settings.yaml"))
            self.assertRaises(Review, care24_mapper.import_env, self.db, self.ctx, {}, False)

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg")
    def test_real_flac_retagging_and_undo(self):
        from uuid import uuid4

        import mutagen

        path = music22.LIBRARY / "artist/album"
        path.mkdir(parents=True)
        song = path / "song.flac"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=1100:duration=1", str(song)],
            check=True,
        )
        source = mutagen.File(song, easy=True)
        for field in mapper.IDS:
            source[field] = [str(uuid4())]
        source["title"] = ["Title"]
        source.save()
        before = song.read_bytes()
        self.age(song)

        def re_tag(tmp, work, config):
            self.assertFalse(next(work.iterdir()).samefile(song))
            file = mutagen.File(next(work.iterdir()), easy=True)
            file["genre"] = ["Jazz"]
            file.save()

        info = self.call("mapper.preview", refresh=True)
        self.call(
            "mapper.resume",
            revision=info["revision"],
            flags=dict(write=True, mark=True),
            confirm=True,
            external=True,
            write_confirm=True,
        )
        with patch.object(mapper.adapter, "run_beets", side_effect=re_tag):
            mapper.tick(self.db, self.api, self.ctx, self.now)
            mapper.tick(self.db, self.api, self.ctx, self.now + 30)
        self.assertTrue((path / ".beets_done").exists(), self.call("mapper.status"))
        self.assertNotEqual(song.read_bytes(), before)
        self.assertEqual(mutagen.File(song, easy=True)["genre"], ["Jazz"])
        item = self.call("mapper.backup_list")["items"][0]
        self.call("mapper.restore", id=item["id"], proof=item["proof"], confirm=True)
        self.assertEqual(song.read_bytes(), before)
        self.assertFalse((path / ".beets_done").exists())
        self.assertRaises(
            Review, self.call, "mapper.restore", id=item["id"], proof=item["proof"], confirm=True
        )
