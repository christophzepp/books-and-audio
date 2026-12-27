"""Offline proof of album, track, retry and delivery behavior."""

import importlib.util
import os
import unittest
from unittest.mock import Mock, patch

import requests
import yaml

import imports23_matches
import imports25_mapper
import imports25_resolution as resolver
import music22
import music_batch
import music_lidarr
import music_metadata
import notify24
import test_imports24_matching as f
import test_imports25 as maint
from music_audio import Review, digest


class Matching(unittest.TestCase):
    setUp = f.TestTagMatcher.setUp
    staged = f.TestTagMatcher.staged
    service_stub = f.TestTagMatcher.service_stub
    call = f.TestTagMatcher.call
    snapshot = f.TestTagMatcher.snapshot
    save = f.TestTagMatcher.save

    def test_two_artists_one_discography_folder_match(self):
        self.save(dict(expanded=True, tag_match=True, recalculate=True))
        with music22.database(self.ctx) as db, patch.object(music_metadata, "submit") as submit:
            row = self.staged(db)
            row["proof"]["tags"]["album"] = ""
            row["batch"] = dict(file=dict(path="/src/Artist - Album/First.flac"))
            api = self.service_stub(db, row)
            self.data["artist"].append(dict(id=9, artistName="Artist"))
            other = dict(self.service.album, artistId=9, id=77, title="Unavailable")
            api.get.side_effect = lambda endpoint, **kw: (
                [other] if endpoint == "album" and kw["artistId"] == 9 else self.data[endpoint]
            )
            music_batch.resolve_automatic(db, api, self.ctx, row)
            self.assertEqual(submit.call_count, 1)
            self.assertEqual(submit.call_args.args[-1]["artist"], 2)
            other["title"] = "Album"
            with self.assertRaises(Review):
                resolver.resolve(db, api, self.ctx, row)
            self.assertEqual(submit.call_count, 1)

    def test_untitled_single_track_uses_only_unique_checked_release(self):
        self.save(dict(expanded=True, tag_match=True, recalculate=True))
        with music22.database(self.ctx) as db, patch.object(music_metadata, "submit") as submit:
            row = self.staged(db)
            api = self.service_stub(db, row)
            row["proof"]["tags"].update(title="", album="", tracknumber="", discnumber="")
            row["batch"] = dict(file=dict(path="/src/Artist - Album/001.flac"))
            self.service.album["releases"][0]["trackCount"] = 1
            music_batch.resolve_automatic(db, api, self.ctx, row)
            self.assertEqual(submit.call_args.args[-1]["track"], 4)
            self.service.album["releases"][0]["trackCount"] = 2
            with self.assertRaises(Review):
                resolver.resolve(db, api, self.ctx, row)
            self.service.album["releases"][0]["trackCount"] = 1
            row["proof"]["samples"] *= 100
            with self.assertRaises(Review):
                resolver.resolve(db, api, self.ctx, row)

    def test_loose_score_requires_complete_ids_and_no_other_rejection(self):
        self.save(dict(loose_score=75))
        with music22.database(self.ctx) as db:
            row = self.staged(db)
            api = self.service_stub(db, row)
            target = dict(artist=2, album=3, track=4)
            self.preview[0] = dict(
                self.candidate, rejections=[dict(reason="Track match not close enough: 76.1% vs 80%")]
            )
            with self.assertRaises(Review):
                music_metadata.propose(db, api, row, target)
            row["proof"]["tags"].update(resolver.ids(self.service.album["releases"][0], self.service.track))
            self.assertEqual(music_metadata.propose(db, api, row, target)["release"], 5)
            self.preview[0]["rejections"].append(dict(reason="Permission denied"))
            with self.assertRaises(Review):
                music_metadata.propose(db, api, row, target)
            self.preview[0]["rejections"] = [dict(reason="Track match not close enough: 74.5% vs 80%")]
            with self.assertRaises(Review):
                music_metadata.propose(db, api, row, target)

    def test_prevent_same_recording_other_albums_and_already_imported_files(self):
        self.save(dict(recordings=True))
        with music22.database(self.ctx) as db:
            row = self.staged(db)
            api = self.service_stub(db, row)
            db.put("inputs", {"src": {"kind": "takeout"}})
            row["batch"] = dict(channel="src", source="download")
            artist = self.data["artist"][0]
            associated = dict(
                self.service.track, id=90, albumId=34, hasFile=True, trackFileId=30, foreignTrackId="other"
            )
            self.data["track"] = [self.service.track, associated]
            self.data["trackfile/30"] = dict(id=30, path="/library/title.flac")
            with self.assertRaises(Review):
                resolver.prevent_duplicate(db, api, row, self.service.track, artist)
            self.assertTrue(resolver.existing(api, "/library/title.flac", self.data["track"]))
            self.assertFalse(resolver.existing(api, "/download/title.flac", self.data["track"]))
            self.data["track"] = [self.service.track]
            resolver.prevent_duplicate(db, api, row, self.service.track, artist)
            db.save(
                dict(
                    id="test",
                    config=digest(db.config),
                    row=dict(title="first"),
                    plan=dict(
                        actions=[
                            dict(tags={"musicbrainz_trackid": self.service.track["foreignRecordingId"]})
                        ]
                    ),
                ),
                "verified",
                "success",
            )
            with self.assertRaises(Review):
                resolver.prevent_duplicate(db, api, row, self.service.track, artist)


class Maintenance(unittest.TestCase):
    setUp = maint.TestMaintenance.setUp
    call = maint.TestMaintenance.call

    def test_beets_configuration_and_explicit_recovery(self):
        rendered = self.call("mapper.settings", flags={"cover": True, "genres": True})
        cfg = yaml.safe_load(rendered["text"])
        self.assertIn("lastgenre", cfg["plugins"])
        self.assertIn("embedart", cfg["plugins"])
        run = dict(
            active=False,
            revision="old-run",
            scope=imports25_mapper.signature(self.db),
            rows=[dict(state="running", folder="A")],
        )
        self.db.put(imports25_mapper.RUN, run)
        with self.assertRaises(Review):
            self.call("mapper.interrupt_ack", revision="different", confirm=True)
        recovered = self.call("mapper.interrupt_ack", revision="old-run", confirm=True)
        self.assertEqual(recovered["rows"][0]["state"], "interrupted")
        self.assertNotEqual(recovered["revision"], "old-run")

    def test_gap_pages_rolled_back_on_failed_artist(self):
        api = Mock()
        api.get.return_value = dict(
            totalRecords=2, records=[dict(artistId=1, id=4), dict(artistId=2, id=5)]
        )
        run = imports23_matches.begin(self.db, api, self.ctx, 10)
        with (
            patch.object(imports23_matches, "catalog", side_effect=[({}, []), RuntimeError(), ({}, [])]),
            patch.object(
                imports23_matches,
                "artist_gaps",
                side_effect=[([dict(track_id=1)], 1, 1, "signature"), ([], 1, 0, "ready")],
            ),
        ):
            imports23_matches.step(self.db, api, self.ctx, run, 11)
            self.assertEqual(run["reported"], 1)
            imports23_matches.step(self.db, api, self.ctx, run, 12)
            self.assertEqual(run["reported"], 0)
            imports23_matches.step(self.db, api, self.ctx, run, 13)
            self.assertEqual(run["finished"], 13)
            self.assertEqual(run["errors"], [1])
            self.assertEqual(run["tracks"], 1)

    def test_get_retry_budgets_no_post_repeat(self):
        cfg = dict(
            self.db.config,
            secret="sealed",
            imports24={"connect_retries": 1, "service_retries": 1, "read_delay": 2},
        )
        api = music_lidarr.Lidarr(cfg, self.ctx)
        with (
            patch.object(music_lidarr.time, "sleep") as pause,
            patch.object(
                music_lidarr,
                "request",
                side_effect=[
                    requests.ConnectionError(),
                    RuntimeError("Dienst meldet HTTP 503"),
                    "ok",
                    requests.ConnectionError(),
                ],
            ) as http,
        ):
            self.assertEqual(api.get("artist"), "ok")
            self.assertEqual(pause.call_count, 2)
            pause.assert_called_with(2)
            with self.assertRaises(requests.ConnectionError):
                api.call("command", data={"name": "Test"})
            self.assertEqual(http.call_count, 4)


class Channel(unittest.TestCase):
    def config(self, urls):
        return notify24.configure(
            dict(kind="apprise", id="music", options=dict(mode="native", urls=urls)), {}, ["info"]
        )

    def test_untrusted_or_local_url_rejected(self):
        for url in [
            "file:///tmp/test",
            "exec://bad",
            "ntfy://mytopic?verify=false",
            "tgram://123/a",
            "https://api.telegram.org/a",
            "gotifys://untrusted/token",
        ]:
            with self.assertRaises(ValueError):
                self.config(url)

    @unittest.skipUnless(
        importlib.util.find_spec("apprise"), "Apprise required for native notification URLs"
    )
    @patch.dict(
        os.environ,
        {
            "BA22_NOTIFY_HOSTS": "ntfy.sh,discord.com,n.test,api.telegram.org,api.pushover.net,hooks.slack.com"
        },
    )
    def test_all_native_targets_use_host_checks_and_transport(self):
        settings = self.config(
            ",".join(
                [
                    "discord://12345678/" + "A" * 64,
                    "ntfy://local",
                    "ntfys://n.test/mytopic",
                    "tgram://12345678:" + "a" * 35 + "/123456",
                    "pover://" + "a" * 30 + "@" + "B" * 30,
                    "gotifys://n.test/NotAToken",
                    "slack://T" + "0" * 8 + "/B" + "0" * 8 + "/" + "a" * 22,
                ]
            )
        )
        self.assertNotIn("NotAToken", str(notify24.public(settings)))
        with patch("requests.Session.request") as request:
            request.return_value.__enter__.return_value.status_code = 200
            self.assertTrue(notify24.send(settings, "ok"))
            self.assertEqual(request.call_count, 7)
            self.assertTrue(all(call.kwargs["allow_redirects"] is False for call in request.call_args_list))
            with patch.dict(os.environ, {"BA22_NOTIFY_HOSTS": "ntfy.sh"}):
                with self.assertRaises(ValueError):
                    notify24.send(settings, "ok")
            self.assertEqual(request.call_count, 7)
