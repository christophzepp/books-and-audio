"""Offline regression fixtures for the Arr workflow. No real API or media."""

import copy
import unittest
from unittest.mock import Mock, patch

import arr31 as arr
import discovery23_manual as manual
import discovery25_removal
import music22
import music_discovery
import test_discovery23_manual as imports
import test_discovery24 as cleanup
import test_imports25 as maintenance


class UI:
    def go(self, action="state", **kwargs):
        if action != "state" and "revision" not in kwargs:
            kwargs["revision"] = self.go()["revision"]
        return music22.handle("discovery_arr31_" + action, kwargs, self.ctx)

    def confirm(self, plan):
        return self.go(
            "confirm", revision=plan["revision"], confirm=True, key=plan["key"], phrase=plan["phrase"]
        )

    def work(self):
        with music22.database(self.ctx) as db:
            return music_discovery.transfer_tick(db, None, self.ctx)


class ArrImport(UI, unittest.TestCase):
    def setUp(self):
        self.f = imports.ImportTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.ctx = self.f.ctx
        with music22.database(self.ctx) as db:
            db.put("config", dict(enabled=True))

    def start(self, kind="copy"):
        if not self.f.call("manual_settings")["profiles"][self.f.service]["active"]:
            self.f.allow()
        self.f.selection()
        s = self.go()
        self.assertNotIn("secret", str(s))
        return self.go("prepare", kind=kind, service=self.f.service, ids=[s["cases"][0]["id"]])

    def test_import_received_after_restart_without_duplicates(self):
        p = self.start()
        self.assertIn("film.mkv", p["rows"][0]["detail"])
        self.assertRaises(ValueError, self.go, "confirm", key=p["key"], confirm=True, phrase="wrong")
        self.confirm(p)
        self.assertRaises(ValueError, self.confirm, p)
        self.ctx["media_allowed"] = lambda: False
        self.assertFalse(self.work())
        self.f.writer.assert_not_called()
        self.ctx["media_allowed"] = lambda: True
        self.assertTrue(self.work())
        self.work()
        self.f.writer.assert_called_once()
        data = self.f.writer.call_args.kwargs["data"]
        self.assertFalse(data["replaceExistingFiles"])
        self.assertEqual(data["importMode"], "copy")
        self.assertEqual(self.go()["jobs"][0]["status"], "Eingereicht")
        self.f.events = [
            dict(eventType="downloadFolderImported", downloadId="abc", movieId=4, date="2099-01-01T00:00:00Z")
        ]
        self.f.verified = True
        receipt = self.f.call("manual_settings")["history"][0]["key"]
        self.f.call("manual_verify", key=receipt)
        self.assertEqual(self.go()["jobs"][0]["status"], "Bestätigt")

    def test_sonarr_partial_keeps_covered(self):
        f = self.f
        f.service = "sonarr"
        f.auth()
        f.row.update(
            seriesId=4, episodeId=3, series=f.target, episode=f.episode, title="Movie.S01E03.Episode"
        )
        f.files[0].update(seriesId=4, episodeIds=[3])
        f.files.append(
            dict(
                path="/downloads/job/old.mkv",
                rejections=[dict(reason="Not an upgrade for existing episode file")],
            )
        )
        p = self.start()
        self.assertIn("1 bereits", p["rows"][0]["detail"])
        self.confirm(p)
        self.work()
        self.assertEqual(len(f.writer.call_args.kwargs["data"]["files"]), 1)

    def test_readarr_folder_fallback_requires_download_id(self):
        f = self.f
        f.service = "readarr"
        f.auth()
        f.row.update(authorId=4, bookId=3, title="Author - Book")
        f.files[0].update(authorId=4, bookId=3, path="/downloads/job/book.epub")

        def read(cfg, svc, path, params=None):
            if path.endswith("/manualimport"):
                if params.get("folder") == "/downloads/job":
                    self.assertNotIn("downloadId",params)
                    return f.files
                raise RuntimeError("Dienst meldet HTTP 500")
            return f.read(cfg, svc, path, params)

        self.enterContext(patch.object(manual, "api", side_effect=read))
        self.assertRaisesRegex(ValueError, "Download-ID", self.start)
        f.files[0]["downloadId"] = "abc"
        self.confirm(self.start())
        self.work()
        self.assertEqual(f.writer.call_args.kwargs["data"]["files"][0]["bookId"], 3)

    def test_move_requires_checked_single_source(self):
        self.assertRaises(ValueError, self.start, "move")
        self.go("settings", options=dict(move=True), confirm=True)
        self.f.row.update(downloadClient="SABnzbd", protocol="torrent")
        self.assertRaises(ValueError, self.start, "move")
        self.f.row.update(protocol="usenet")
        self.assertRaises(ValueError, self.start, "move")
        capture = self.enterContext(
            patch.object(discovery25_removal, "capture", return_value={"files": "sample"})
        )
        p = self.start("move")
        self.confirm(p)
        self.work()
        self.assertGreaterEqual(capture.call_count, 3)
        self.assertEqual(self.f.writer.call_args.kwargs["data"]["importMode"], "move")

    def test_revoke_profile_change_and_payload_drift(self):
        p = self.start()
        job = self.confirm(p)["jobs"][0]
        self.go("cancel", id=job["id"])
        self.work()
        self.confirm(self.start())
        self.f.files[0]["size"] = 222
        self.work()
        self.confirm(self.start())
        self.go("settings", options={}, confirm=True)
        self.work()
        self.f.writer.assert_not_called()

    def test_quality_reject_only_if_all_covered(self):
        f = self.f
        f.selection()
        k = self.go()["cases"][0]["id"]
        opts = dict(ids=[k], service="radarr", kind="quality")
        old = dict(
            path="/downloads/job/old.mkv", rejections=[dict(reason="Not an upgrade for existing movie file")]
        )

        def read(cfg, svc, path, params=None):
            if path.endswith("/manualimport"):
                return f.files
            return f.read(cfg, svc, path, params)

        self.enterContext(patch.object(arr.care, "api", side_effect=read))
        f.files.append(old)
        self.assertRaises(ValueError, self.go, "prepare", **opts)
        f.files[:] = [old]
        p = self.go("prepare", **opts)
        self.confirm(p)
        self.assertTrue(self.work())
        self.assertFalse(self.go()["cases"])
        f.writer.assert_not_called()

    def test_automatic_downgrade_and_verified_queue_receipt(self):
        f = self.f
        f.row["statusMessages"] = [dict(messages=["Not an upgrade for existing movie file"])]
        self.go("settings", options=dict(quality=["radarr"], quality_remove=True), confirm=True)

        def read(cfg, svc, path, params=None):
            if path.endswith("/manualimport"):
                return []
            if path.endswith("/queue") and remote.called:
                return dict(records=[], totalRecords=0)
            return f.read(cfg, svc, path, params)

        remote = self.enterContext(patch.object(arr, "request", return_value=204))
        self.enterContext(patch.object(arr.care, "api", side_effect=read))
        self.assertTrue(self.work())
        remote.assert_not_called()
        self.assertTrue(self.work())
        self.assertEqual(remote.call_args.args[1]["removeFromClient"], "false")
        self.assertEqual(remote.call_args.args[1]["blocklist"], "false")
        self.assertFalse(self.go()["cases"])


class Removal(UI, unittest.TestCase):
    def setUp(self):
        self.f = cleanup.Disposal()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.ctx = self.f.ctx

    def test_recheck_seerr_after_confirmation(self):
        p = self.go("prepare", kind="delete", ids=[self.f.plan()["id"]])
        self.assertIn("DATEI LÖSCHEN", p["phrase"])
        self.confirm(p)
        self.f.requests.append({"media": dict(mediaType="movie", tmdbId=45)})
        self.work()
        self.f.remote.assert_not_called()
        self.assertIn("Seerr", self.go()["jobs"][0]["status"])

    def test_single_file_verified_receipt_and_grace(self):
        self.assertRaises(ValueError, self.go, "prepare", kind="delete", ids=[self.f.plan(days=3)["id"]])
        p = self.go("prepare", kind="delete", ids=[self.f.plan()["id"]])
        self.confirm(p)
        self.work()
        self.assertEqual(self.f.remote.call_count, 2)
        self.assertEqual(self.go()["jobs"][0]["status"], "Gelöscht")

    def test_explicit_followup_preserves_other_seasons(self):
        parent = dict(
            id=4,
            path="/shows/a",
            tvdbId=12,
            monitored=False,
            seasons=[dict(seasonNumber=i, monitored=True) for i in (0, 1)],
        )
        old = copy.deepcopy(parent)
        after = copy.deepcopy(parent)
        after["seasons"][1]["monitored"] = False
        from music_care import configure

        configure(self.ctx, dict(service="sonarr", url="http://test", key="test"))
        self.f.act("grant", revision=self.f.act("state")["revision"], enabled=True, days=0, confirm=True)
        with music22.database(self.ctx) as db:
            result = dict(
                scope=arr.disposal.scope(db, self.ctx),
                arr="sonarr",
                parent=4,
                parent_stamp=arr.follow.stamps("sonarr", old),
            )
            responses = [parent, dict(appName="Sonarr"), dict(totalRecords=0), old, after]
            with (
                patch.object(arr.triage, "get_arr", return_value=Mock(side_effect=responses)),
                patch.object(arr.disposal, "guards"),
                patch.object(arr, "request") as write,
            ):
                self.assertIn("Staffel 1", arr.unmonitor(db, self.ctx, result, 1))
            self.assertEqual(write.call_args.kwargs["data"], after)


class Queue(unittest.TestCase):
    call = maintenance.TestMaintenance.call
    sample = maintenance.TestMaintenance.sample
    age = maintenance.TestMaintenance.age
    save = maintenance.TestMaintenance.save
    queue = maintenance.TestMaintenance.queue

    def setUp(self):
        maintenance.TestMaintenance.setUp(self)
        self.ctx.update(root=self.root)
        self.file = self.sample()
        self.job = self.queue()
        self.save(dry=False)
        self.blocks = []
        history = self.api.pages.return_value
        self.api.pages.side_effect = lambda name, **kw: history if name == "history" else self.blocks

    def go(self, action, **kw):
        return arr.handle(
            self.db, self.api, self.ctx, action, dict(kw, revision=arr.profile(self.db, self.ctx)[1])
        )

    def block(self, api, route, params):
        self.assertEqual(params["removeFromClient"], "false")
        self.assertEqual(params["blocklist"], "true")
        self.assertEqual(params["skipRedownload"], "true")
        self.blocks.append(dict(id=7, albumIds=[2], artistId=7, sourceTitle="Album", indexer="Mock"))
        self.api.queue.return_value = []

    def test_check_messages_and_health_gate(self):
        row = self.api.queue()[0]
        row.update(statusMessages=[dict(messages=["HAS MISSING TRACKS", "Worst track match 0"])])
        for option in ("missing", "metadata", "always"):
            self.assertTrue(arr.check_import(row, option))
            self.assertFalse(arr.check_import(dict(row, trackedDownloadState="imported"), option))

    def test_automatic_block_and_remove_with_limited_retry(self):
        self.go(
            "settings", confirm=True, options=dict(queue="both", when="always", retry=True, auto_clean=True)
        )
        self.api.album.return_value = (
            dict(id=2, artistId=7, foreignAlbumId="group", monitored=True),
            dict(id=14, foreignReleaseId="release"),
            [dict(hasFile=False)],
            [],
        )
        self.api.get.side_effect = lambda route: (
            []
            if route == "importlistexclusion"
            else dict(id=7, monitored=True, tags=[], foreignArtistId="artist")
        )
        self.api.call.return_value = dict(id=9)
        with patch("music_defects.delete", side_effect=self.block) as remove:
            self.assertTrue(arr.tick(self.db, self.api, self.ctx))
            remove.assert_not_called()
            self.assertTrue(arr.tick(self.db, self.api, self.ctx))
            remove.assert_called_once()
            self.api.call.assert_called_once_with("command", data=dict(name="AlbumSearch", albumIds=[2]))
        self.assertTrue(self.file.exists())
        self.assertEqual(self.db.job(self.job["id"])["block_id"], 7)

    def test_manifest_drift_blocks_combined_cleanup(self):
        self.go("settings", confirm=True, options=dict(queue="both", when="always"))
        p = self.go("prepare", kind="queue")
        self.go("confirm", key=p["key"], phrase=p["phrase"], confirm=True)
        self.file.write_bytes(b"changed")
        with patch("music_defects.delete") as remove:
            self.assertTrue(arr.tick(self.db, self.api, self.ctx))
        remove.assert_not_called()

    def test_settings_require_explicit_scope_and_types(self):
        for bad in [
            dict(queue="both", minutes=1),
            dict(new_artists=True),
            dict(move=1),
            dict(url="http://bad"),
            dict(retry=True),
        ]:
            self.assertRaises(ValueError, self.go, "settings", confirm=True, options=bad)
        self.assertRaises(ValueError, self.go, "settings", options=dict(move=True))

    def test_soundtracks_require_permission_identity_and_two_matches(self):
        self.db.config["recommendations"] = True
        self.db.put(
            "discovery", dict(radarr=dict(url="http://mock", secret="token", include="9", monitored=True))
        )
        p = dict(options=dict(sources=["radarr"]), confirm=True)
        self.assertRaises(ValueError, self.go, "settings", **p)
        self.go("settings", consent=True, **p)
        movie = dict(title="Fixture", year=2020, id=8, tags=[9], monitored=True)
        hit = dict(title="Fixture Original Soundtrack", id="group", artist="Artist", year="2020")
        check = dict(body=dict(monitored=False), kind="album", newArtist=False, record=hit)
        self.api.call.return_value = self.api.get.return_value = dict(
            foreignAlbumId="group", monitored=False, id=9
        )
        with (
            patch.object(arr, "request", side_effect=[[dict(movie, id=7, tags=[]), movie], movie]),
            patch("discovery23_sources.soundtracks", return_value=dict(rows=[hit])) as lookup,
            patch.object(music_discovery, "lidarr_preview", return_value=check),
        ):
            self.assertTrue(arr.tick(self.db, self.api, self.ctx))
            self.api.call.assert_not_called()
            self.assertTrue(arr.tick(self.db, self.api, self.ctx))
            self.assertEqual(lookup.call_count, 2)
            self.assertTrue(lookup.call_args.kwargs["fresh"])
        self.api.call.assert_called_once_with("album", data=dict(monitored=False))

    def test_ambiguous_soundtracks_never_submitted(self):
        self.db.config["recommendations"] = True
        hit = dict(title="Fixture", id="group", artist="Artist", year="2020")
        with patch("discovery23_sources.soundtracks", return_value=dict(rows=[hit, hit])):
            self.assertRaises(
                ValueError,
                arr.soundtrack,
                self.db,
                self.ctx,
                self.api,
                dict(sources=["sonarr"]),
                "sonarr",
                hit,
            )
        self.api.call.assert_not_called()
