"""Managed watch lists in an isolated stage and simulated Lidarr + Deezer."""

import time
from unittest.mock import patch

import discovery24_m3u as m3u
import music22
import music_discovery
from test_discovery23_native import Case


class Export(Case):
    def music(self, action, **kw):
        return music22.handle("discovery_" + action, kw, self.ctx)

    def setUp(self):
        super().setUp()
        self.stage = self.root / "nvme"
        self.stage.mkdir()
        self.swap(music22, "STAGE", self.stage)
        with music22.database(self.ctx) as db:
            db.put("config", dict(db.config, enabled=True, recommendations=True, playlist=True))
        self.music("save", source="deezer")
        self.music(
            "lists_save", source="deezer", query="Album", hours=24, limit=20, consent=True, mode="album"
        )
        self.remote = self.swap(
            music_discovery,
            "request",
            return_value={"data": [{"title": "Released", "artist": {"name": "Artist"}, "id": 10}]},
        )
        self.tracks = [
            {
                "id": i,
                "albumId": 10,
                "trackFileId": i,
                "duration": 7000,
                "title": f"Song {i}",
                "trackNumber": str(i),
            }
            for i in (12, 2)
        ]
        self.files = [
            {"id": i, "path": f"/data/music/Artist/{i}.flac", "albumId": 10, "artistId": 5} for i in (12, 2)
        ]
        before = self.api.get

        def get(route, **kw):
            if route in {"track", "album", "trackfile"}:
                self.assertEqual(kw, {"artistId": 5})
                return {"album": self.api.items, "trackfile": self.files, "track": self.tracks}[route]
            return before(route, **kw)

        self.api.get = get
        self.assertTrue(self.tick())
        self.refresh()
        self.path = self.stage / m3u.ROOT / "deezer" / (self.args["id"] + ".m3u8")

    def refresh(self):
        state = self.music("lists_list")
        entry = state["rows"][0]
        self.assertTrue(entry["current"], entry)
        self.args = {"id": entry["id"], "revision": state["revision"]}
        return entry["export"]

    def enable(self, **params):
        preview = self.music("lists_export_preview", **self.args, **params)
        self.assertEqual(preview["count"], 2)
        self.assertFalse(self.path.exists())
        self.music("lists_export_enable", **self.args, **params, key=preview["key"], confirm=True)
        return self.refresh()

    def after_day(self, multiplier=1):
        with patch("discovery23_lists.time.time", return_value=time.time() + 90000 * multiplier):
            self.assertTrue(self.tick())
        return self.refresh()

    def test_managed_library_requires_alias_and_explicit_permission(self):
        import imports25_files as fs
        library=self.root/'music'
        library.mkdir()
        self.swap(music22,'LIBRARY',library)
        args=dict(library=True,auto_cleanup=True,cleanup=True,directory='Listen/Test')
        with patch.object(fs,'LIBRARY_WRITE',self.stage),self.assertRaises(ValueError):
            self.music("lists_export_preview",**self.args,**args)
        self.swap(fs,'LIBRARY_WRITE',library)
        preview = self.music("lists_export_preview", **self.args, **args)
        self.assertIn("/data/music/playlist-exports/Listen/Test/",preview["path"])
        with self.assertRaises(ValueError):
            self.music("lists_export_enable", **self.args, **args, key=preview["key"],confirm=True)
        self.enable(confirm_location=True,**args)
        path=library/m3u.ROOT/'Listen'/'Test'/self.path.name
        self.assertTrue(path.exists())
        self.music("lists_remove", **self.args)
        self.assertFalse(path.exists())

    def test_profile_changes_pause_and_prevent_cleanup(self):
        self.enable(cleanup=True)
        with music22.database(self.ctx) as db:
            db.put("config", dict(db.config, protected_tags=[8, 9]))
        with patch("discovery23_lists.time.time", return_value=time.time() + 90000):
            self.assertFalse(self.tick())
        state = self.music("lists_list")["rows"][0]
        self.assertFalse(state["valid"])
        self.assertFalse(state["export"])
        self.music("lists_remove", **self.args, confirm_export_cleanup=True)
        self.assertTrue(self.path.is_file())

    def test_auto_refresh_changes_and_stop(self):
        status = self.enable(relative=True)
        self.assertTrue(status["enabled"])
        self.assertNotIn("file", status)
        lines = self.path.read_text().splitlines()
        self.assertEqual(lines[1], "#EXTINF:7,Artist - Song 2")
        self.assertTrue(lines[2].startswith("../"))
        self.assertTrue(lines[4].endswith("/12.flac"))
        saved = self.path.stat().st_ino
        self.after_day()
        self.assertEqual(saved, self.path.stat().st_ino)
        self.tracks[0]["title"] = "Second"
        self.after_day(2)
        self.assertIn("Second", self.path.read_text())
        self.music("lists_export_stop", **self.args)
        self.tracks[0]["title"] = "Third"
        self.assertFalse(self.after_day(3)["enabled"])
        self.assertNotIn("Third", self.path.read_text())

    def test_no_overwrites_cleanup_of_external_changes_or_reads_outside_window(self):
        self.enable(cleanup=True)
        self.path.write_text("Custom")
        self.assertFalse(self.after_day()["enabled"])
        self.assertEqual("Custom", self.path.read_text())
        with self.assertRaises(ValueError):
            self.music("lists_remove", **self.args, confirm_export_cleanup=True)
        self.music("lists_remove", **self.args, keep=True)
        self.assertTrue(self.path.is_file())

    def test_remove_owned_file_needs_separate_confirmation(self):
        self.enable(cleanup=True)
        self.assertIn("/data/music/Artist/12.flac", self.path.read_text().splitlines())
        with self.assertRaises(ValueError):
            self.music("lists_remove", **self.args)
        self.ctx["media_allowed"] = lambda: False
        with self.assertRaises(ValueError):
            self.music("lists_remove", **self.args, confirm_export_cleanup=True)
        self.assertTrue(self.path.exists())
        self.ctx["media_allowed"] = lambda: True
        self.music("lists_remove", **self.args, confirm_export_cleanup=True)
        self.assertFalse(self.path.exists())

    def test_refuse_tampering_symlinks_or_ambiguous_destinations(self):
        for opts in ({"directory": "../illegal"}, {"mode": "track"}, {"relative": 1}):
            with self.assertRaises(ValueError):
                self.music("lists_export_preview", **self.args, **opts)
        preview = self.music("lists_export_preview", **self.args)
        self.tracks[0]["title"] = "Changed"
        with self.assertRaises(ValueError):
            self.music("lists_export_enable", **self.args, key=preview["key"], confirm=True)
        self.tracks[0]["title"] = "Song 12"
        (self.stage / m3u.ROOT).symlink_to(self.root)
        with self.assertRaises(ValueError):
            self.music("lists_export_enable", **self.args, key=preview["key"], confirm=True)
        self.assertFalse((self.root / "deezer").exists())
        self.files[0]["path"] = "/data/music/Artist/../other.flac"
        with self.assertRaises(ValueError):
            self.music("lists_export_preview", **self.args)
        self.api.items[0]["tags"] = [8]
        with self.assertRaises(ValueError):
            self.music("lists_export_preview", **self.args)

    def test_fallback_only_for_album_rows(self):
        item = {"kind": "track", "artist": "Artist", "title": "Song 2", "album": "Released"}
        with music22.database(self.ctx) as db:

            def resolve(mode):
                return m3u.matches(
                    self.api, self.ctx, db.config, [item], m3u.options({"mode": mode}), self.path
                )

            self.assertEqual(resolve("album")[1], 2)
            self.assertEqual(resolve("prefer")[1], 1)
            item["title"] = "Unknown"
            with self.assertRaises(ValueError):
                resolve("prefer")
            self.tracks.append(dict(self.tracks[0]))
            item["title"] = self.tracks[0]["title"]
            with self.assertRaises(ValueError):
                resolve("track")
