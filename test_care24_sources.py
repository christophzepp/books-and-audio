"""No Internet access or host credentials. Synthetic timing and candidate fixtures."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import yaml

import care24_mapper as mapper
import care24_lyrics as lyrics
import imports23_mapper
import music22


class MapperSources(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ctx = dict(
            root=self.root,
            media_allowed=lambda: True,
            seal=lambda s: "sealed" + s,
            unseal=lambda s: s[6:],
        )
        self.meta = dict(artist="Artist", title="Title", album="Disc", duration=90)
        with music22.database(self.ctx) as db:
            db.put("config", dict(enabled=True, lyrics=True))
            db.put(
                "audio-entry:" + "a" * 32,
                dict(
                    id="a" * 32,
                    status="inspected",
                    proof=dict(tags=self.meta, samples=900, rate=10),
                ),
            )
        mock = patch("care24_lyrics.fetch")
        self.http = mock.start()
        self.addCleanup(mock.stop)
        self.lookup = dict(
            trackName="Title",
            artistName="Artist",
            albumName="Disc",
            duration=90,
            syncedLyrics="[00:02.30]one\n[00:03.40]two",
        )
        self.plus = dict(
            metadata={"title": "Title", "totalDuration": "01:30"},
            lyrics=[
                {
                    "text": "one two",
                    "time": 1500,
                    "duration": 2000,
                    "syllabus": [
                        {"text": "o", "time": 1500, "duration": 500},
                        {"text": "ne ", "time": 2000, "duration": 500},
                        {"text": "two", "time": 2500, "duration": 1000},
                    ],
                }
            ],
        )

    def invoke(self, action, **kw):
        return music22.handle("cleanup_care_plus_" + action, kw, self.ctx)

    def enable(self, names, **params):
        cfg = self.invoke("lyrics_settings")
        return self.invoke(
            "lyrics_save",
            revision=cfg["revision"],
            confirm=True,
            key="SECRET",
            config=dict(lyrics.DEFAULT, priority=names, enabled=True, **params),
        )

    def test_exact_metadata_and_custom_server(self):
        self.enable(["lrclib"], base="https://alternate.local/lyrics/")
        self.http.return_value = self.lookup
        result = self.invoke("lyrics_export", id="a" * 32, confirm=True)
        self.assertIn("alternate.local/lyrics/api/get", self.http.call_args.args[0])
        self.assertEqual(result["files"]["txt"], "one\ntwo")
        self.assertIn("[00:02.300]", result["files"]["lrc"])
        self.assertNotIn("elrc", result["files"])
        self.assertEqual(yaml.safe_load(result["files"]["yaml"])["metadata"]["duration_ms"], 90000)
        self.http.return_value = dict(self.lookup, albumName="Other")
        with self.assertRaises(ValueError):
            self.invoke("lyrics_export", id="a" * 32, confirm=True)
        with music22.database(self.ctx) as db:
            db.config["secret"] = "Different scope"
            self.assertFalse(lyrics.settings(db)["enabled"])

    def test_word_timing_precedence_and_no_automatic_unverified_text(self):
        self.enable(["lrclib", "lyricsplus"])
        self.http.side_effect = [self.lookup, self.plus]
        entry = self.invoke("lyrics_export", id="a" * 32, confirm=True)
        self.assertFalse(entry["verified"])
        self.assertEqual(entry["provider"], "lyricsplus")
        self.assertIn("<00:01.500>one <00:02.500>two", entry["files"]["elrc"])
        for fmt in ("ttml", "elrc"):
            parsed = lyrics.read(entry["files"][fmt])
            self.assertEqual(parsed[0]["words"][1]["start_ms"], 2500)
        self.http.side_effect = [self.lookup]
        with music22.database(self.ctx) as db:
            found = lyrics.automatic(db, self.ctx, dict(tags=self.meta, duration=90000))
        self.assertIn("[00:02.300]one", found)
        self.assertEqual(self.http.call_count, 3)

    def test_tekstowo_manual_only(self):
        self.enable(["tekstowo"])
        self.http.side_effect = [
            '<div class="flex-group"><a href="//other.invalid" title="Artist - Title"></a>'
            '<a href="/piosenka,artist,title.html" title="Artist - Title"></a></div>',
            '<div class="song-text"><div class="inner-text">Test 1<br>Test 2</div></div>',
        ]
        result = self.invoke("lyrics_export", id="a" * 32, confirm=True)
        self.assertEqual(result["files"]["txt"], "Test 1\nTest 2")
        self.assertFalse(result["verified"])
        self.assertEqual(self.http.call_args.args[0], "https://www.tekstowo.pl/piosenka,artist,title.html")
        with music22.database(self.ctx) as db, self.assertRaises(ValueError):
            lyrics.select(db, self.ctx, self.meta, True)
        self.assertEqual(self.http.call_count, 2)

    def test_genius_never_forwards_key_or_embeds_missing_album(self):
        saved = self.enable(["genius"])
        self.assertNotIn("SECRET", str(saved))
        self.http.side_effect = [
            {
                "response": {
                    "hits": [
                        {
                            "type": "song",
                            "result": {
                                "title": "Title",
                                "primary_artist": {"name": "Artist"},
                                "path": "/track",
                            },
                        }
                    ]
                }
            },
            '<div data-lyrics-container="true">Line 1<br/>Line 2</div>',
        ]
        result = self.invoke("lyrics_export", id="a" * 32, confirm=True)
        self.assertEqual(result["files"]["txt"], "Line 1\nLine 2")
        self.assertFalse(result["verified"])
        self.assertEqual(self.http.call_args_list[0].kwargs["key"], "SECRET")
        self.assertNotIn("key", self.http.call_args_list[1].kwargs)
        with music22.database(self.ctx) as db, self.assertRaises(ValueError):
            lyrics.automatic(db, self.ctx, dict(tags=self.meta, duration=90000))

    def test_binimum_net_ease_unison_and_limited_xml(self):
        match = dict(track_name="Title", album_name="Disc", artist_name="Artist", duration=90)
        self.http.side_effect = [{"results": [dict(match, lyricsUrl="https://different.example/1")]}]
        with self.assertRaises(ValueError):
            lyrics.lookup("binimum", lyrics.DEFAULT, None, self.meta)
        self.assertEqual(self.http.call_count, 1)
        self.http.side_effect = [
            {"results": [dict(match, lyricsUrl=lyrics.URLS["binimum"] + "/1")]},
            '<tt><body><p begin="00:03">a</p></body></tt>',
            {
                "result": {
                    "songs": [
                        dict(
                            id=3,
                            name="Title",
                            artists=[dict(name="Artist")],
                            album=dict(name="Disc"),
                            duration=90000,
                        )
                    ]
                }
            },
            {"lrc": {"lyric": "[00:02.000]b"}},
            {
                "success": True,
                "data": dict(song="Title", artist="Artist", album="Disc", duration=90, lyrics="c"),
            },
        ]
        for name, value in [("binimum", "a"), ("netease", "b"), ("unison", "c")]:
            lines, exact = lyrics.lookup(name, lyrics.DEFAULT, None, self.meta)
            self.assertTrue(exact)
            self.assertEqual(lines[0]["text"], value)
        with self.assertRaises(ValueError):
            lyrics.read("<tt><!DOCTYPE a><p>no</p></tt>")

    def test_mapper_config_env(self):
        env = self.root / "config.env"
        env.write_text("API_KEY=TESTSECRET\nLIDARR_HOST=http://127.0.0.1:8686 # local\nROOT_DIR=/music\n")
        env.chmod(0o600)
        with patch.object(mapper, "MAPPER_ENV", env), music22.database(self.ctx) as db:
            view = mapper.handle(db, self.ctx, "inspect_env", {})
            self.assertNotIn("TESTSECRET", str(view))
            change = dict(proof=view["proof"], confirm=True)
            with self.assertRaises(ValueError):
                mapper.handle(db, self.ctx, "apply_env", change)
            db.config["enabled"] = False
            with self.assertRaises(ValueError):
                mapper.handle(db, self.ctx, "apply_env", change)
            change.update(proof=mapper.handle(db, self.ctx, "inspect_env", {})["proof"])
            mapper.handle(db, self.ctx, "apply_env", change)
            self.assertEqual(db.config["secret"], "sealedTESTSECRET")
            self.assertFalse(db.config["enabled"])
            env.write_text("API_KEY=$(echo bad)\n")
            with self.assertRaises(ValueError):
                mapper.handle(db, self.ctx, "inspect_env", {})

    def test_mapper_whitelist_and_yaml_guard(self):
        with patch.object(mapper.shutil, "which", return_value=None):
            data = self.invoke("mapper_inspect", genres=True)
            saved = self.invoke(
                "mapper_save",
                genres=True,
                revision=data["revision"],
                template="genre_whitelist: [Rock, Jazz]\ntrack_length_grace: 5\n",
            )
            config = yaml.safe_load(saved["config"])
            self.assertEqual(config["lastgenre"]["whitelist"], "beets-genre-whitelist.txt")
            spec = mapper.parse_yaml(saved["template"])
            mapper.overlay(config, spec, self.root)
            self.assertEqual((self.root / "beets-genre-whitelist.txt").read_text(), "Rock\nJazz\n")
            self.assertFalse(config["import"]["move"])
            for bad in (
                "plugins: [exec]",
                "group_albums: &s true",
                "quiet_fallback: prompt",
                "track_length_max: .inf",
            ):
                with self.assertRaises(ValueError):
                    mapper.parse_yaml(bad)
            with self.assertRaises(ValueError):
                self.invoke("mapper_save", revision=data["revision"], template="genre_count: 7")
        self.http.assert_not_called()

    def test_mapper_export_and_resume_without_scan(self):
        items = [
            dict(folder="A", state="pending"),
            dict(folder="C", state="failed"),
            dict(folder="B", state="done", beets=dict(state="preview", count=1)),
        ]
        with music22.database(self.ctx) as db:
            imports23_mapper.save(db, dict(scope=mapper.digest(db.config), at=123, rows=items))
        logs = self.invoke("mapper_logs")
        self.assertEqual(logs["files"]["beets_remaining.log"], "A\n")
        self.assertEqual(logs["files"]["beets_matched.log"], "B\n")
        self.assertEqual(logs["files"]["beets_failed.log"], "C\n")
        with patch.object(imports23_mapper, "scan") as scan:
            report = self.invoke("mapper_run", flags="--dry-run --resume-only", confirm=True)
            self.assertEqual(report["total"], 3)
            scan.assert_not_called()
            with self.assertRaises(ValueError):
                self.invoke("mapper_run", flags="--dry-run --invalid", confirm=True)
