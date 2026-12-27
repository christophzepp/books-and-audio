"""In-memory mock delivery. No live client actions, all files are generated fixtures."""

import unittest
from unittest.mock import patch

import imports25_files as fs
import music22
import music_audio as audio
import test_imports24
import test_imports25


class Release(unittest.TestCase):
    setUp = test_imports24.TestImportAutomation.setUp
    call = test_imports24.TestImportAutomation.call
    snapshot = test_imports24.TestImportAutomation.snapshot
    save = test_imports24.TestImportAutomation.save
    job = test_imports24.TestImportAutomation.job

    def prepare(self, enable=True):
        self.service.row.update(indexer="Fixture")
        with music22.database(self.ctx) as db:
            db.config["block_defects"] = True
            db.put("config", db.config)
        self.save(tools=2)
        key = self.job()
        with music22.database(self.ctx) as db:
            db.put("auto", True)
            db.put("tested", audio.digest(db.config))
        info = self.call("imports.care.status")
        self.call(
            "imports.care.save",
            config=dict(info["config"], agent_remove=enable),
            revision=info["revision"],
            confirm=True,
            extra_confirm=True,
        )
        self.ctx["ai"].return_value = dict(ok=True, candidate_id="tool.remove_release", reason="wrong")
        self.calls = []
        self.entries = []

        def pages(api, route, **p):
            if route == "queue":
                return [] if self.entries else [self.service.row]
            if route == "history":
                return [
                    dict(
                        id=7,
                        eventType="grabbed",
                        downloadId="SAB_1",
                        albumId=3,
                        artistId=2,
                        sourceTitle=self.service.row["title"],
                        data=dict(indexer="Fixture"),
                    )
                ]
            if route == "blocklist":
                return self.entries
            raise AssertionError(route)

        def remove(api, route, args):
            self.calls.append([route, args])
            self.entries.append(
                dict(id=92, artistId=2, indexer="Fixture", sourceTitle=self.service.row["title"], albumId=3)
            )

        self.enterContext(patch.object(music22.Lidarr, "pages", pages))
        self.enterContext(patch("music_defects.delete", remove))
        return key

    def test_explicit_decision_marker_and_single_confirmation(self):
        key = self.prepare()
        result = self.call("helpers.agent", id=key, ai=True)
        self.assertIn("removal", result)
        self.assertFalse(self.calls)
        p = dict(id=key, handoff="remove_release", ticket=result["removal"]["ticket"])
        with self.assertRaises(ValueError):
            self.call("helpers.agent", **p)
        self.assertEqual(self.call("helpers.agent", **p, confirm=True), dict(blocked=92, kept=True))
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0][1]["removeFromClient"], "false")
        self.assertEqual(self.calls[0][1]["blocklist"], "true")
        with self.assertRaises(ValueError):
            self.call("helpers.agent", **p, confirm=True)
        self.assertTrue(self.path.exists())
        self.assertEqual(len(self.calls), 1)

    def test_disabled_remove_tool(self):
        key = self.prepare(False)
        with self.assertRaises(ValueError):
            self.call("helpers.agent", id=key, ai=True)
        self.assertFalse(self.calls)
        self.assertNotIn("tool.remove_release", str(self.ctx["ai"].call_args))

    def test_stale_source_never_deleted(self):
        key = self.prepare()
        offer = self.call("helpers.agent", id=key, ai=True)["removal"]
        self.path.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.call(
                "helpers.agent", id=key, handoff="remove_release", ticket=offer["ticket"], confirm=True
            )
        self.assertFalse(self.calls)


class Cleanup(unittest.TestCase):
    setUp = test_imports25.TestMaintenance.setUp
    call = test_imports25.TestMaintenance.call
    sample = test_imports25.TestMaintenance.sample
    age = test_imports25.TestMaintenance.age
    queue = test_imports25.TestMaintenance.queue
    execute = test_imports25.TestMaintenance.execute

    def settings(self, extra=True, **values):
        return self.call(
            "save",
            confirm=True,
            auto_confirm=True,
            extra_confirm=extra,
            revision=self.call("status")["revision"],
            config=dict(watch=["/in/watch"], trash="/in/trash", age=30, **values),
        )

    def test_filter_immediate_only_for_this_run(self):
        self.incoming = self.incoming.with_name("Sample Remix")
        self.sample()
        opts = dict(filtered="filtered", purge_filtered=True, extra_filters=["remix"])
        with self.assertRaises(ValueError):
            self.settings(False, **opts)
        self.settings(**opts)
        plan = self.call("preview")
        self.assertTrue(plan["rows"][0]["purge_filtered"])
        self.assertEqual(self.execute(plan)["action"], "purge_filtered")
        self.assertEqual(self.db.get(fs.trash_key(self.db)), {})
        self.assertFalse(self.incoming.exists())
        self.assertTrue(self.incoming.parent.exists())

    def test_active_torrents_stay_put_after_import(self):
        self.sample()
        service = dict(
            kind="qbittorrent",
            prefix="/in",
            category="music",
            url="http://client",
            user="user",
            secret="sealed",
        )
        self.db.put("clients", {"demo": service})
        self.db.config.update(client="demo", source="demo", source_profile=service)
        self.db.put("tested", audio.digest(self.db.config))
        self.settings(
            move_verified=True,
            move_released=True,
            clients={"demo": dict(enabled=True, folder="/in/watch", post="")},
        )
        source = audio.inventory(
            music22.DOWNLOADS, self.incoming.relative_to(music22.DOWNLOADS), self.db.config
        )
        row = dict(
            id=12,
            protocol="torrent",
            downloadClient="demo",
            title="Album",
            downloadId="feed",
            outputPath="/in/watch/Sample",
        )
        job = dict(
            id="42",
            row=row,
            config=audio.digest(self.db.config),
            receipt={"1": {"id": 3}},
            plan=dict(actions=[dict(file="test.flac", track=1)]),
            input_snapshot=audio.digest(source),
        )
        self.db.save(job, "verified", "test")
        with patch("imports25_clients.inspect", return_value=[]), patch("music_clients.inspect") as clients:
            clients.return_value = [dict(id="feed", path="/other")]
            self.assertFalse(self.call("preview")["rows"])
            clients.return_value = []
            plan = self.call("preview")
            self.assertEqual(plan["rows"][0]["action"], "move_after")
            self.api.verify.return_value = True
            self.assertEqual(self.execute(plan)["state"], "done")
            self.assertTrue(self.db.get(fs.trash_key(self.db)))

    def test_verified_partial_album_never_clears_whole_source(self):
        from imports25_seeding import fully_imported

        job = dict(plan=dict(actions=[dict(file="disc/a.flac", track=1)]), receipt={"1": {"id": 3}})
        self.assertTrue(fully_imported(job, ["disc/a.flac", "cover.jpg"]))
        self.assertFalse(fully_imported(job, ["disc/a.flac", "bonus.opus"]))
        self.assertFalse(fully_imported(job, ["disc/a.flac", "bonus.eac3"]))
        self.assertFalse(fully_imported(job, ["disc/a.flac", "unknown.bin"]))
        self.assertFalse(fully_imported(job, ["disc/b.flac"]))
        job["receipt"] = {"3": {"id": 3}}
        self.assertFalse(fully_imported(job, ["disc/a.flac"]))

    def test_actual_low_score_and_block_policy(self):
        self.sample()
        self.settings(low_score=50, block_policy="remove")
        job = self.queue()
        job["row"]["title"] = "Very Strange"
        self.api.queue.return_value[0]["title"] = "Very Strange"
        self.api.pages.return_value[0]["sourceTitle"] = "Very Strange"
        job["id"] = music22.identity(self.db.config, job["row"])
        job["input_files"] = ["test.flac"]
        job["input_snapshot"] = audio.digest(
            audio.inventory(music22.DOWNLOADS, self.incoming.relative_to(music22.DOWNLOADS), self.db.config)
        )
        self.db.save(job, "review", "test")
        self.api.get.return_value = dict(id=7, artistName="Writer", tags=[])
        self.api.album.return_value = (
            dict(id=2, title="Zero", foreignAlbumId="id"),
            dict(foreignReleaseId="id2"),
            [],
            [],
        )
        self.api.preview.return_value = [
            dict(path="/in/watch/Sample/test.flac", tracks=[dict(title="Wrong")])
        ]
        proposal = self.call("preview")
        self.assertEqual(proposal["rows"][0]["kind"], "low")
        self.api.get.return_value["artistName"] = "Very Strange"
        self.assertTrue(all(x["action"] == "hold" for x in self.call("preview")["rows"]))
        self.api.get.return_value["artistName"] = "Writer"

        def delete(api, route, params):
            self.assertEqual(params["removeFromClient"], "false")
            api.queue.return_value = []

        with patch("music_defects.delete", delete):
            self.assertEqual(self.execute()["state"], "done")
        self.assertTrue(self.incoming.exists())
