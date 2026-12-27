"""Temporary NVMe workspace, fake origin and stubbed catalogue contracts."""

import unittest
from unittest.mock import patch

import discovery23_sources as peers
import music_discovery
import music_discovery24 as provider
import music_transfer24 as extra
import test_music_transfer22 as original
from test_discovery23 import A, B


class Originals(unittest.TestCase):
    def setUp(self):
        self.case = original.Transfers()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.case.enable("dabmusic", "invidious")
        self.invoke = self.case.invoke
        self.song = {"id": "123", "title": "Audio", "artist": "Artist"}

    def test_confirmed_dab_file_rechecks_identity_without_persisting_url(self):
        selection = self.case.select("dabmusic", {"tracks": [self.song]}, "all")

        def read(url, params, headers):
            if url.endswith("/api/track"):
                return self.song
            return {"url": "https://owner/media/audio.mp3?private=secret"}

        with (
            patch.object(extra, "request", side_effect=read),
            patch.object(extra.requests, "Session") as session,
        ):
            head = session.return_value.__enter__.return_value.head.return_value.__enter__.return_value
            head.status_code = 200
            head.headers = {"Content-Type": "audio/mpeg", "Content-Length": len(self.case.raw)}
            self.case.stream(session)
            self.case.queue(selection)
            self.assertNotIn("private=secret", str(self.invoke("transfer_status")))
            self.assertEqual(self.case.tick()["state"], "ready")
            args = session.return_value.__enter__.return_value.get.call_args
            self.assertNotIn("Authorization", args.kwargs["headers"])
            self.assertFalse(args.kwargs["allow_redirects"])

    def test_rejects_outside_host_and_drm_before_head(self):
        for url in (
            "https://owner.else/audio",
            "https://owner@other/path",
            "https://owner/%2e%2e/path",
            "https://owner/private\\a",
            "//redirect/path",
            "http://owner/test.mp3",
        ):
            with self.assertRaises(ValueError):
                extra.target(url, "https://owner", "")
        self.assertEqual(extra.target("/song", "https://owner", ""), "https://owner/song")
        with patch.object(extra.requests, "Session") as session:
            protected = {"streamable": True, "asin": "123", "decryptionKey": "protected"}
            with patch.object(extra, "request", return_value=[protected]), self.assertRaises(ValueError):
                extra.direct(
                    dict(self.song, ref="123"),
                    "triple",
                    "https://owner",
                    {},
                    {"scope": "DE"},
                    self.case.ctx,
                )
            session.assert_not_called()

    def test_invidious_and_triple_validate_media_identity(self):
        row = dict(self.song, ref="123")
        track = {"streamable": True, "asin": "123", "tags": self.song, "streamInfo": {"streamUrl": "/track"}}
        video = {
            "videoId": "123",
            "author": "Artist",
            "title": "Audio",
            "adaptiveFormats": [{"type": "audio/flac", "url": "/track"}],
        }
        with (
            patch.object(extra, "request", side_effect=[[track], video]),
            patch.object(extra.requests, "Session") as session,
        ):
            head = session.return_value.__enter__.return_value.head.return_value.__enter__.return_value
            head.status_code = 200
            head.headers = {"Content-Type": "audio/flac", "Content-Length": "4321"}
            for service in ("triple", "invidious"):
                desc, url = extra.direct(row, service, "https://owner", {}, {"scope": "DE"}, self.case.ctx)
                self.assertEqual(desc["size"], 4321)
                self.assertEqual(url, "https://owner/track")

    def test_profile_denylist_also_blocks_old_selection(self):
        selected = self.case.select("dabmusic", {"tracks": [self.song]}, "all")
        self.invoke(
            "transfer_settings",
            deny={"dabmusic": "Audio"},
            enabled=["dabmusic"],
            count=1,
            seconds=900,
            mb=20,
            folder="incoming",
        )
        with patch.object(extra, "request") as remote:
            with self.assertRaises(ValueError):
                self.invoke("transfer_preview", **selected)
            remote.assert_not_called()
        with patch.object(music_discovery, "request", return_value={"tracks": [self.song]}):
            reply = self.invoke("fetch", source="dabmusic", query="Example", mode="all")
            self.assertFalse(reply["rows"])

    def test_cost_controls(self):
        with (
            patch.object(extra.time, "monotonic", return_value=0),
            patch.object(extra.time, "sleep") as sleep,
        ):
            extra.throttle({"speed": 1, "timeout": 10}, 2048, 0)
            sleep.assert_called_once_with(2)
            with self.assertRaises(ValueError):
                extra.throttle({"speed": 1, "timeout": 1}, 2048, 0)

    def test_legacy_credentials_and_explicit_scope(self):
        with self.assertRaises(ValueError):
            self.invoke("save", source="subsonic", auth="password", url="http://test", user="me", key="test")
        options = {
            "source": "subsonic",
            "auth": "token",
            "url": "https://test",
            "user": "me",
            "key": "token123",
        }
        status = self.invoke("save", **options)
        self.assertNotIn("token123", str(status))
        with patch.object(
            music_discovery, "request", return_value={"subsonic-response": {"status": "ok"}}
        ) as remote:
            self.invoke("fetch", source="subsonic", query="title", mode="search")
            params = remote.call_args.args[1]
            self.assertTrue(params["s"])
            self.assertTrue(params["t"])
            self.assertNotIn("token123", str(params))
        with self.assertRaises(ValueError):
            self.invoke("save", **dict(options, user="another", key=""))

    def test_soundtrack_selection_and_list_identifiers(self):
        cfg = {"include": "2,3", "monitored": True}
        self.assertTrue(provider.soundtrack_allowed({"monitored": True, "tags": [2]}, cfg))
        self.assertFalse(provider.soundtrack_allowed({"monitored": False, "tags": [2]}, cfg))
        self.assertFalse(provider.soundtrack_allowed({"monitored": True, "tags": [4]}, cfg))
        self.invoke("save", source="listenbrainz")

        def feed(url, *args):
            return {"playlist": {"track": [{"title": url.rsplit("/", 1)[1]}]}}

        with patch.object(music_discovery, "request", side_effect=feed) as read:
            reply = self.invoke("fetch", source="listenbrainz", query=A + "," + B)
            self.assertEqual(len(reply["rows"]), 2)
            self.assertEqual(read.call_count, 2)

    def test_peer_normalization_variations(self):
        values = peers.terms(
            {
                "term": "Chéri Disc II",
                "year": "2023",
                "normalize": True,
                "discs": True,
                "singer": "Künstler",
                "single": "Titel",
                "template": "{{Artist.Name}} {{AlbumTitle}} {{AlbumYear}}",
            }
        )
        self.assertIn("Kunstler Cheri Disc II 2023", values)
        self.assertIn("Kunstler Cheri Disc 2 2023", values)
        self.assertIn("Künstler Titel", values)
        with self.assertRaises(ValueError):
            peers.terms({"term": "Album", "template": "{{Unknown}}"})
        self.assertTrue(extra.ignored("USER", {"ignore": "User, extra"}))


class Metadata(unittest.TestCase):
    def setUp(self):
        self.case = original.Transfers()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.invoke = self.case.invoke

    def test_paged_artist_album_join_ignores_duplicate_votes_and_uses_nvme(self):
        for i, k in enumerate(["lastfm", "deezer", "discogs"]):
            self.invoke(
                "save",
                source=k,
                key="test",
                user_agent="Test/2",
                storage="nvme",
                first_page=2,
                page_size=9,
                priority=i,
            )

        def mock(url, params, headers, body):
            self.assertEqual(headers["User-Agent"], "Test/2")
            if "deezer" in url:
                self.assertEqual(params["index"], 9)
                return {
                    "data": [
                        {"title": "A", "artist": {"name": "Name"}, "id": "1"},
                        {"title": "B", "artist": {"name": "Name"}, "id": "2"},
                    ]
                }
            self.assertEqual(params["page"], 2)
            if "discogs" in url:
                return {"results": [{"title": "Name - A", "id": "3"}, {"title": "Name - A", "id": "4"}]}
            return {"topalbums": {"album": [{"name": "A", "artist": {"name": "Name"}}]}}

        args = {"artist": "Name", "sources": ["discogs", "lastfm", "deezer"], "dynamic": True}
        with patch.object(music_discovery, "request", side_effect=mock) as remote:
            with self.assertRaises(ValueError):
                self.invoke("compare_albums", **args)
            r = self.invoke("compare_albums", **args, consent=True)
            self.assertEqual(self.invoke("compare_albums", **args, consent=True), r)
        self.assertEqual(remote.call_count, 3)
        self.assertEqual(len(r["rows"]), 1)
        self.assertEqual(r["sources"], ["lastfm", "deezer", "discogs"])
        self.assertTrue(r["rows"][0]["ambiguous"])
        self.assertEqual(r["rows"][0]["support"], 3)
        self.assertEqual(r["minimum"], 2)

    def test_read_deadline_for_external_catalogue(self):
        for timeout in (0, -1, "15", False, 91):
            with self.assertRaises(ValueError):
                self.invoke("save", source="dabmusic", url="https://owner", read_timeout=timeout)
        self.invoke("save", source="dabmusic", url="https://owner", read_timeout=13)
        with patch.object(music_discovery, "request", return_value={"albums": []}) as service:
            self.invoke("fetch", source="dabmusic", query="Artist")
            self.assertEqual(service.call_args.kwargs["read_timeout"], 13)

    def test_ram_resets_on_edit_and_agent_checked(self):
        for options in [{"first_page": 0}, {"page_size": 51}, {"priority": 55}, {"user_agent": "Test/4\n"}]:
            with self.assertRaises(ValueError):
                self.invoke("save", source="deezer", **options)
        self.invoke("save", source="deezer", storage="memory")
        with patch.object(music_discovery, "request", return_value={"data": []}) as service:
            for _ in range(2):
                self.invoke("fetch", source="deezer", query="Artist")
            self.assertEqual(service.call_count, 1)
            self.invoke("save", source="deezer", storage="memory", priority=3)
            self.invoke("fetch", source="deezer", query="Artist")
            self.assertEqual(service.call_count, 2)
