"""Local-only fixtures for the limited Beets console and inline interpreter."""
from io import StringIO
import os
import shutil
import unittest
from unittest.mock import patch

import care25_tags as tags
import care25_library as lib
import care32_console as console
import care32_inline as inline
import music_audio
import music_metadata
import test_care25


class Rules(unittest.TestCase):
    def setUp(self):
        self.data = inline.projected(dict(title="05 · Test", artist="The Birds", genre="Jazz",
                                          tracknumber="5/12", discnumber="2", date="2025-11-03"))

    def read(self, text):
        return inline.evaluate(text, self.data, [self.data])

    def test_numeric_string_bool_and_album_fields(self):
        self.assertEqual(self.read('f"{disc}.{track:02d} {title[5:].upper()}"'), "2.05 TEST")
        self.assertEqual(self.read('items[0]["artist"].split()[-1] if year > 2020 and 1 <= month <= 12 else ""'), "Birds")
        self.assertEqual(self.read('"-".join([artist, title]).replace(" · ", ".")'), "The Birds-05.Test")
        self.assertEqual(self.read('genre.lower() in ("pop", "jazz") and not year < 1990'), "True")
        self.assertEqual(self.read('str(int(track) + 1).zfill(3)'), "006")
        self.assertEqual(self.read('sum([tracktotal, len(items)])'), "13")
        self.assertEqual(self.read('title if artist else 1/0'), "05 · Test")
        self.assertEqual(self.read('title[::-1]'), "tseT · 50")
        self.assertEqual(self.read('db_obj["title"]'), self.data["title"])
        self.assertEqual(self.read('round(10 / 3, 2)'), "3.33")

    def test_fail_closed_even_in_skipped_branch(self):
        for bad in [
            '__import__("os")', 'title if artist else __import__("os")', 'db_obj.__class__',
            'items[0]["path"]', 'getattr(title, "split")', 'title[:999]', 'title[::0]',
            'title.format(artist)', 'f"{title:{track}}"', 'f"{artist:10000000}"',
            'title * 99999999', 'artist.replace("",title*50)', 'artist.zfill(999999999)',
            '(lambda:1)()', 'open("library.db")', '1 / 0', '[x for x in items]',
            '"%9999999d" % 1', 'title\\x00', '[title]*300', '2**9999999',
            'round(track, 9999999999)', 'str(10**300)', 'int("9"*500)', '"\\udaaa"',
            'artist + "x"' * 90, '(title+', 'artist.strip' + '()' * 30,
        ]:
            with self.subTest(bad=bad), self.assertRaises(music_audio.Review):
                self.read(bad)

    def test_no_unknown_rule_or_id_destination(self):
        for rule in (dict(field="path", value='"new"', when=""),
                     dict(field="musicbrainz_trackid", value='title', when=""),
                     dict(field="genre", value='artist', when='__import__("os")'),
                     dict(field="artist", value='', when="")):
            with self.assertRaises(music_audio.Review):
                tags.validate(dict(tags.ACTIONS, rules32=[rule]))
        self.assertEqual(tags.validate(tags.ACTIONS), tags.ACTIONS)

    def test_no_console_without_tty(self):
        with patch("sys.stdin", StringIO("help\nexit\n")), self.assertRaises(music_audio.Review):
            console.interactive({})


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("beet"), "Beets and FFmpeg required")
class BeetsStudio(unittest.TestCase):
    def setUp(self):
        c = self.c = test_care25.Care25()
        c.setUp()
        self.addCleanup(c.doCleanups)
        self.db = c.db
        self.ctx = c.ctx
        self.ids = [c.fill(1), c.fill(2)]
        self.rules = [
            dict(field="title", when='track == 1 and format == "FLAC"', value='f"{track:02d} {title}"'),
            dict(field="genre", when='len(items) == 2', value='"Test"'),
            dict(field="artist", when='artist.startswith("The ")', value='artist[4:]'),
        ]
        self.actions = dict(tags.ACTIONS, rules32=self.rules)

    def term(self, command, **opts):
        return self.c.call("terminal", line=command, **opts)

    def enable(self):
        self.db.put(lib.STORE, dict(lib.profile(self.db), console=True))

    def test_preview_commit_and_pinned_proof(self):
        preview = self.c.call("preview32", ids=self.ids, actions=self.actions)
        self.assertEqual(preview["changed"], 2)
        self.assertEqual(preview["rows"][0]["diff"]["title"], ["Bird 1","01 Bird 1"])
        self.assertNotIn("title", preview["rows"][1]["diff"])
        self.assertFalse((self.c.root / "beets25").exists())
        req = dict(ids=self.ids, actions=self.actions)
        approved = self.c.call("preview", **req)
        changed = dict(self.actions, rules32=self.rules[1:])
        with self.assertRaises(music_audio.Review):
            self.c.call("import", ids=self.ids, actions=changed, confirm=True, proof=approved["proof"])
        self.c.call("import", **req, proof=approved["proof"], confirm=True)
        result = self.c.call("query", q="artist:Birds")
        self.assertEqual(sorted(r["title"] for r in result["rows"]), ["01 Bird 1", "Bird 2"])
        self.assertTrue(all(r["genre"] == "Test" for r in result["rows"]))
        for key in self.ids:
            row = self.db.get("audio-entry:" + key)
            self.assertEqual(row["hash"], music_audio.sha256_file(music_metadata.path_of(row)))

    def test_metadata_from_upload_and_unknown_original(self):
        import mutagen
        row = self.db.get("audio-entry:" + self.ids[0])
        path = music_metadata.path_of(row)
        f = mutagen.File(path, easy=True)
        f["date"], f["composer"] = ["2016-04-04"], ["Annie"]
        f.save()
        row["hash"] = music_audio.sha256_file(path)
        row["size"] = path.stat().st_size
        self.db.put("audio-entry:" + self.ids[0], row)
        actions = dict(tags.ACTIONS, rules32=[dict(field="title", when="year > 2000", value="composer")])
        self.assertEqual(self.c.call("preview32", ids=self.ids[:1], actions=actions)["rows"][0]["diff"]["title"][1], "Annie")
        os.link(path, self.c.root / "alias")
        with self.assertRaises(music_audio.Review):
            self.c.call("preview32", ids=self.ids[:1], actions=actions)

    def test_preset_revision_and_profile(self):
        current = self.c.call("inline32")
        args = dict(name="Katalog", rules=self.rules, confirm=True, revision=current["revision"])
        saved = self.c.call("save32", **args)
        self.assertEqual(self.c.call("inline32")["presets"]["Katalog"], self.rules)
        with self.assertRaises(music_audio.Review):
            self.c.call("save32", **args, remove=True)
        self.db.put(lib.STORE, dict(lib.profile(self.db), profile="Andere"))
        self.assertEqual(self.c.call("inline32")["presets"], {})
        self.db.put(lib.STORE, dict(lib.profile(self.db), profile="Standard"))
        self.c.call("save32", name="Katalog", remove=True, confirm=True, revision=saved["revision"])
        self.assertEqual(self.c.call("inline32")["presets"], {})

    def test_console_real_library_and_confirmation(self):
        with self.assertRaises(music_audio.Review):
            self.term("help")
        self.enable()
        self.assertIn("stats", self.term("help stats")["commands"][0])
        self.assertIn("track", self.term("fields track")["fields"])
        self.assertEqual(len(self.term("inbox")["rows"]), 2)
        self.assertEqual(self.term("pwd")["cwd"], "Uploads")
        line = "beet import " + " ".join(self.ids)
        check = self.term(line)
        self.assertEqual(self.term("stats")["tracks"], 0)
        with self.assertRaises(music_audio.Review):
            self.term(line, proof="stale", confirm=True)
        with self.assertRaises(music_audio.Review):
            console.execute(self.db, self.ctx, lib.profile(self.db), dict(line=line, proof=check["proof"], confirm=True), local=True)
        self.term(line, proof=check["proof"], confirm=True)
        self.assertEqual(self.term("stats")["tracks"], 2)
        self.assertTrue(self.term("version")["version"])
        self.assertEqual(self.term('ls -f "$track $title" track:1')["rows"], ["1 Bird 1"])
        self.assertEqual(len(self.term("beet list -a")["rows"]),1)
        self.assertEqual(self.term("formats")["rows"][0]["tracks"],2)
        self.assertEqual(self.term("duplicates")["rows"],[])
        self.assertEqual(self.term("artist The Birds")["tracks"],2)
        self.assertEqual(self.term("ls --page 2")["rows"],[])

    def test_operator_console_tty_loop_without_host_commands(self):
        import music22
        # The main fixture holds a music lock. The interactive process takes
        # the same exclusive lock per command, just as on the server.
        ctx = dict(self.ctx, root=self.c.root / "console")
        with music22.database(ctx) as db:
            db.put(lib.STORE, dict(lib.profile(db), console=True))
        output = StringIO()
        with patch("sys.stdin.isatty", return_value=True), patch("sys.stdout", output), \
                patch.object(output, "isatty", return_value=True), \
                patch("builtins.input", side_effect=["version", "beet stats", "exit"]):
            console.interactive(ctx)
        self.assertIn('"tracks": 0', output.getvalue())
        self.assertIn('"version":', output.getvalue())

    def test_reject_unsafe_commands_before_worker(self):
        self.enable()
        with patch.object(lib, "run", side_effect=AssertionError("unexpected worker")):
            for cmd in ["exec env","beet rm -a", "import /tmp/file", "beet -c other.yaml", "ls -f '$path'",
                        "ls path:/test", "ls --help; rm", "stats && sh", "ls --page 0", "version\nstats",
                        "ls title::.*", "ls artist:'", "ls --config a", "plugins | cat", "cd ../../",
                        "ls $(pwd)", "beet fields /etc/passwd | echo", "ls -f '$artist.__class__' ;"]:
                with self.subTest(cmd=cmd), self.assertRaises(music_audio.Review):
                    self.term(cmd)

