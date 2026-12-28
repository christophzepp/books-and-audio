"""OpenSubsonic ownership bridge tests. All remote I/O is stubbed.
Audio is a one second synthetic oscillator created locally by test_care25.
"""
import hashlib
import json
import shutil
import time
import unittest
from unittest.mock import MagicMock, patch

import library32
import music_audio
import music_discovery
import music_metadata
import music_transfer25 as transfer
import ownmedia31 as own
import test_care25


BASE = "https://owned.invalid/music"
LIBRARY_KEY = "test-library-key"
CATALOG_KEY = "test-catalog-key"


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed for synthetic recordings")
class LibraryTransfer(unittest.TestCase):
    def setUp(self):
        for name in ("socket.socket.connect", "socket.getaddrinfo", "requests.sessions.Session.request"):
            self.enterContext(patch(name, side_effect=AssertionError("network forbidden")))
        fixture = self.fixture = test_care25.Care25()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.db = fixture.db
        self.ctx = fixture.ctx
        self.db.config["recommendations"] = True
        self.db.put("transfer-settings", dict(enabled=[*own.SOURCES, "subsonic"], count=5, seconds=300, mb=2))
        services = {src: dict(url="https://" + src + ".invalid", secret="!" + CATALOG_KEY)
                    for src in own.SOURCES}
        services["subsonic"] = dict(url=BASE, secret="!" + LIBRARY_KEY, auth="api")
        self.db.put("discovery", services)
        self.data, self.records, self.overrides, self.downloads, self.events = {}, {}, {}, [], []
        self.albums = {"edition1": dict(name="Garden", artist="The Birds", id="edition1")}
        self.add_song(1)
        self.search_status = "ok"
        self.http_status = 200
        self.request = self.enterContext(patch.object(transfer, "request", side_effect=self.read))
        sessions = self.enterContext(patch.object(transfer.requests, "Session"))
        self.http = sessions.return_value.__enter__.return_value
        self.http.head.side_effect = AssertionError("Unexpected HEAD")
        self.http.get.side_effect = self.receive
        self.configure("subsonic", active=True)
        self.select("lucida")

    def add_song(self, track, album="edition1", *, disc=1, number=None):
        record = self.db.get(own.UPLOAD + self.fixture.fill(track))
        ident = "song-" + str(track)
        number = number or track
        path = music_metadata.path_of(record)
        if disc != 1 or number != track:
            import mutagen
            tagged = mutagen.File(path, easy=True)
            tagged["tracknumber"] = [str(number)]
            tagged["discnumber"] = [str(disc)]
            tagged.save()
            record.update(size=path.stat().st_size, bytes=path.stat().st_size,
                          hash=music_audio.sha256_file(path), proof=music_audio.verify_copy(path))
            music_metadata.store(self.db, record)
        self.data[ident] = path.read_bytes()
        self.records[ident] = dict(
            id=ident, title=f"Bird {track}", artist="The Birds", album="Garden", albumId=album,
            size=record["size"], suffix="flac", duration=1, track=number, discNumber=disc,
            bitDepth=record["proof"]["bits"], samplingRate=record["proof"]["rate"],
            created="2024-01-01", updated="2024-02-01", path="/private/never-public.flac",
            url="https://other.invalid/private", musicBrainzId="recording-" + str(track),
        )

    def read(self, url, params, headers):
        # The catalogue's credentials must never be attached to a library request.
        self.assertEqual(headers, {"Accept": "application/json"})
        self.assertEqual(params["apiKey"], LIBRARY_KEY)
        self.assertEqual(params["f"], "json")
        self.assertNotIn(CATALOG_KEY, str(params))
        self.assertTrue(url.startswith(BASE + "/rest/"))
        method = url.rsplit("/", 1)[-1]
        self.events.append(method)
        body = {"status": self.search_status}
        if method == "search3.view":
            self.assertEqual(params["artistCount"], 0)
            if params["albumCount"]:
                self.assertEqual(params["songCount"], 0)
                body["searchResult3"] = {"album": list(self.albums.values())}
            else:
                self.assertEqual(params["songCount"], 100)
                body["searchResult3"] = {"song": list(self.records.values())}
        elif method == "getAlbum.view":
            uid = params["id"]
            body["album"] = dict(self.albums[uid], song=[r for r in self.records.values() if r.get("albumId") == uid])
            body["album"].update(self.overrides.get(uid, {}))
        elif method == "getSong.view":
            uid = params["id"]
            body["song"] = dict(self.records[uid], **self.overrides.get(uid, {}))
        else:
            self.fail("Unexpected library request " + method)
        return {"subsonic-response": body}

    def receive(self, url, **kw):
        self.assertEqual(url, BASE + "/rest/download.view")
        self.assertEqual(kw["params"]["apiKey"], LIBRARY_KEY)
        self.assertTrue(kw["stream"])
        self.assertFalse(kw["allow_redirects"])
        self.assertFalse(self.http.trust_env)
        self.assertNotIn("proxies", kw)
        self.assertNotIn("Range", kw["headers"])
        self.assertNotIn(CATALOG_KEY, str(kw))
        uid = kw["params"]["id"]
        self.downloads.append(uid)
        self.events.append("download.view")
        body = self.data[uid]
        result = MagicMock()
        response = result.__enter__.return_value
        response.status_code = self.http_status
        response.headers = {"Content-Type": "audio/flac", "Content-Length": str(len(body))}
        response.iter_content.return_value = [body[:128], body[128:]]
        return result

    def select(self, src, *, track=1, album=False, **changes):
        hit = dict(id="selection", kind="album" if album else "track", ref="catalog-001",
                   title="Garden" if album else f"Bird {track}", artist="The Birds", album="Garden")
        if src in ("lucida", "streamrip"):
            hit["provider"] = "tidal"
        hit.update(changes)
        self.params = dict(source=src, batch="fixture", ids=[hit["id"]])
        account = self.db.get("discovery")[src]
        self.db.put("suggestions", dict(source=src, batch="fixture", rows=[hit], stamp=time.time(),
                                         config=music_audio.digest([account, self.db.config])))
        self.configure(src, own_active=True)

    def configure(self, src, **data):
        state = transfer.handle(self.db, self.ctx, "get", dict(source=src))
        transfer.handle(self.db, self.ctx, "save", dict(source=src, confirm=True, revision=state["revision"], **data))

    def call(self, operation, **options):
        return music_discovery.execute(self.db, None, "delivery_" + operation, dict(self.params, **options), self.ctx)

    def tokens(self):
        result = self.call("library32")
        self.assertTrue(all(r["origin"] == "subsonic" for r in result["rows"]))
        for private in (LIBRARY_KEY, CATALOG_KEY, BASE, "other.invalid", "never-public", "song-"):
            self.assertNotIn(private, json.dumps(result))
        return [r["token"] for r in result["rows"]]

    def submit(self):
        picks = self.tokens()
        preview = self.call("preview", library32=picks)
        self.assertIn("OpenSubsonic", preview["host"])
        response = self.call("confirm", library32=picks, key=preview["key"], authorized=True)
        for private in (LIBRARY_KEY, CATALOG_KEY, BASE, "other.invalid", "never-public"):
            self.assertNotIn(private, json.dumps([preview, response]))
        return response["rows"][0]["id"]

    def tick(self, job):
        self.assertTrue(transfer.tick(self.db, self.ctx))
        result = self.db.get(transfer.STORE + "job:" + job)
        for secret in (LIBRARY_KEY, CATALOG_KEY):
            self.assertNotIn(secret, json.dumps(result))
        return result

    def test_all_catalogues_confirm_then_copy_only_from_owned_library(self):
        for track, src in enumerate(("lucida", "streamrip", "youtube"), 1):
            with self.subTest(source=src):
                if track > 1:
                    self.add_song(track)
                self.select(src, track=track)
                self.events.clear()
                key = self.submit()
                self.assertEqual(self.events, ["search3.view"] * 3)
                job = self.tick(key)
                self.assertEqual(job["status"], "ready", job["note"])
                self.assertTrue(job["library32"])
                self.assertEqual(self.events[-2:], ["getSong.view", "download.view"])
                self.assertEqual(len(job["entries"]), 1)
                entry = self.db.get(own.UPLOAD + job["entries"][0])
                self.assertEqual(entry["source"], src)
                self.assertEqual(entry["catalogue31"]["ref"], "catalog-001")
                self.assertEqual(entry["number31"], track)
                self.assertEqual(entry["original31"], hashlib.sha256(self.data[f"song-{track}"]).hexdigest())
                self.assertEqual(entry["hash"], entry["original31"])
                p = music_metadata.path_of(entry)
                self.assertEqual(p.stat().st_nlink, 1)
                self.assertEqual(p.read_bytes(), self.data[f"song-{track}"])
        self.assertEqual(self.downloads, ["song-1", "song-2", "song-3"])

    def test_one_album_preserves_disc_and_track_order(self):
        self.add_song(2, disc=2, number=1)
        self.select("streamrip", album=True, tracks=2)
        key = self.submit()
        self.assertEqual(self.events, ["search3.view", "getAlbum.view"] * 3)
        job = self.tick(key)
        self.assertEqual(job["status"], "ready", job["note"])
        self.assertEqual([(r["disc31"], r["number31"]) for r in job["rows"]], [(1, 1), (2, 1)])
        self.assertEqual(self.downloads, ["song-1", "song-2"])

    def test_prevent_cross_source_duplicate_and_mixed_tokens(self):
        local = self.call("own_list")["rows"][0]["token"]
        picked = self.tokens()
        self.assertNotEqual(local, picked[0])
        with self.assertRaises(music_audio.Review):
            self.call("preview", library32=[local])
        with self.assertRaises(music_audio.Review):
            self.call("preview", library32=picked, own=[local])
        with self.assertRaises(music_audio.Review):
            self.call("preview", own=picked)
        self.submit()
        self.select("youtube")
        with self.assertRaises(music_audio.Review):
            self.submit()
        self.assertEqual(len(self.db.get(transfer.QUEUE)), 1)
        self.assertEqual(self.downloads, [])

    def test_require_library_and_catalogue_activation_https_credentials_and_window(self):
        self.configure("lucida", own_active=False)
        with self.assertRaises(music_audio.Review):
            self.tokens()
        self.configure("lucida", own_active=True)
        self.ctx["media_allowed"] = lambda: False
        with self.assertRaises(music_audio.Review):
            self.tokens()
        self.ctx["media_allowed"] = lambda: True
        self.configure("subsonic", active=False)
        with self.assertRaises(music_audio.Review):
            self.tokens()
        self.configure("subsonic", active=True, proxy_url="https://proxy.invalid")
        with self.assertRaises(music_audio.Review):
            self.tokens()
        original = self.db.get("discovery")
        for change in (dict(url="http://owned.invalid"), dict(secret="")):
            services = dict(original, subsonic=dict(original["subsonic"], **change))
            self.db.put("discovery", services)
            self.configure("subsonic", active=True)
            with self.assertRaises(music_audio.Review):
                self.tokens()
        self.request.assert_not_called()

    def test_album_rejects_mixed_editions_duplicate_position_and_stale_identity(self):
        self.albums["edition2"] = dict(self.albums["edition1"], id="edition2")
        self.add_song(2, album="edition2")
        self.select("streamrip", album=True, tracks=2)
        options = self.tokens()
        self.assertEqual(len(options), 2)
        with self.assertRaises(music_audio.Review):
            self.call("preview", library32=options)
        with self.assertRaises(music_audio.Review):
            self.call("preview", library32=options[:1] * 2)
        self.overrides["edition1"] = dict(artist="Another artist")
        with self.assertRaises(music_audio.Review):
            self.tokens()
        self.assertEqual(self.downloads, [])

    def test_stale_preview_and_denied_consent(self):
        picks = self.tokens()
        preview = self.call("preview", library32=picks)
        with self.assertRaises(music_audio.Review):
            self.call("confirm", library32=picks, key=preview["key"], authorized=False)
        self.records["song-1"].update(updated="2026-03-19")
        with self.assertRaises(music_audio.Review):
            self.call("confirm", library32=picks, key=preview["key"], authorized=True)
        self.assertFalse(self.db.get(transfer.QUEUE))
        self.assertFalse(self.downloads)

    def test_worker_stale_library_profile_cannot_fetch_media(self):
        job = self.submit()
        self.ctx["media_allowed"] = lambda: False
        self.assertFalse(transfer.tick(self.db, self.ctx))
        self.ctx["media_allowed"] = lambda: True
        self.configure("subsonic", active=True, priority=42)
        self.request.reset_mock()
        result = self.tick(job)
        self.assertEqual(result["status"], "review")
        self.assertFalse(result["entries"])
        self.request.assert_not_called()

    def test_track_changes_after_confirmation_prevent_download(self):
        job = self.submit()
        self.overrides["song-1"] = dict(albumId="different-release")
        result = self.tick(job)
        self.assertEqual(result["status"], "review")
        self.assertEqual(self.events[-1], "getSong.view")
        self.assertFalse(self.downloads)

    def test_filters_size_type_video_quality_and_empty_identifiers(self):
        original = self.records["song-1"]
        for invalid in (dict(id="../track"), dict(id=None), dict(id=False), dict(size=0),
                        dict(size=3*1024**2), dict(size=True), dict(suffix="mp4"), dict(isVideo=True),
                        dict(artist="Other"), dict(album="Other"), dict(bitDepth=-1), dict(samplingRate="44100")):
            with self.subTest(invalid=invalid):
                self.records["song-1"] = dict(original, **invalid)
                self.assertEqual(self.tokens(), [])
        missing_title = original.copy()
        del missing_title["title"]
        self.records["song-1"] = missing_title
        self.assertEqual(self.tokens(), [])

    def test_reject_duplicate_and_protected_entries(self):
        self.records["song-2"] = self.records["song-1"].copy()
        with self.assertRaises(music_audio.Review):
            self.tokens()
        del self.records["song-2"]
        self.records["song-1"]["encrypted"] = True
        with self.assertRaises(music_audio.Review):
            self.tokens()
        self.assertEqual(self.downloads, [])

    def test_no_fallback_to_upload_when_remote_transfer_is_short(self):
        job = self.submit()
        self.data["song-1"] = self.data["song-1"][:-20]
        result = self.tick(job)
        self.assertEqual(result["status"], "review")
        self.assertFalse(result["entries"])
        self.assertEqual(self.downloads, ["song-1"])

    def test_equal_length_unexpected_payload_title_fails_closed(self):
        job = self.submit()
        raw = self.data["song-1"]
        self.assertIn(b"Bird 1", raw)
        # A valid FLAC with the same length and unchanged audio checksum can
        # nevertheless contradict the authenticated getSong response.
        self.data["song-1"] = raw.replace(b"Bird 1", b"Bird X")
        result = self.tick(job)
        self.assertEqual(result["status"], "review", result["note"])
        self.assertFalse(result["entries"])

    def test_position_disagreement_does_not_publish_partial_album(self):
        self.add_song(2, disc=2, number=1)
        self.records["song-2"].update(discNumber=3)
        self.select("streamrip", album=True, tracks=2)
        job = self.submit()
        result = self.tick(job)
        self.assertEqual(self.downloads, ["song-1", "song-2"])
        self.assertEqual(result["status"], "review", result["note"])
        self.assertEqual(result["entries"], [])

    def test_credentials_cannot_follow_redirect(self):
        job = self.submit()
        self.http_status = 302
        result = self.tick(job)
        self.assertEqual(result["status"], "review")
        self.assertFalse(result["entries"])
        self.assertEqual(self.downloads, ["song-1"])

    def test_quota_and_open_subsonic_exclusions(self):
        rules = self.db.get("transfer-settings")
        self.db.put("transfer-settings", dict(rules, deny={"subsonic": "song-1"}))
        self.assertEqual(self.tokens(), [])
        self.db.put("transfer-settings", rules)
        self.db.put("transfer-quota", [time.time()] * rules["count"])
        with self.assertRaises(music_audio.Review):
            self.submit()
        self.assertFalse(self.db.get(transfer.QUEUE))

    def test_streamrip_quality_compared_to_decoded_file(self):
        services = self.db.get("discovery")
        services["streamrip"]["quality"] = 2
        self.db.put("discovery", services)
        self.select("streamrip")
        self.assertEqual(self.tokens(), [])
        self.records["song-1"].update(bitDepth=24, samplingRate=96000)
        job = self.tick(self.submit())
        self.assertEqual(job["status"], "review")
        self.assertFalse(job["entries"])

    def test_search_failure_and_stale_catalogue(self):
        self.search_status = "failed"
        with self.assertRaises(music_audio.Review):
            self.tokens()
        self.select("youtube")
        self.request.reset_mock()
        with self.assertRaises(music_audio.Review):
            self.call("library32", source="lucida")
        with self.assertRaises(music_audio.Review):
            self.call("library32", batch="stale")
        self.request.assert_not_called()

