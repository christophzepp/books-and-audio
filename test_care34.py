"""Local-only import regression cases with generated fixtures and isolated Beets DB."""
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest.mock import patch

import mutagen
import care25_tags as tags
import care25_library as lib
import care32_inline as inline
import music_audio
import music_metadata
import test_care25

Review = music_audio.Review


def rule(field, value):
    return dict(field=field, when="", value=value)


class Bounds(unittest.TestCase):
    def test_multiple_rules_share_one_limit(self):
        budget = [6]
        self.assertEqual(inline.evaluate("title.upper()", {"title": "test"}, budget=budget), "TEST")
        with self.assertRaisesRegex(Review, "Regeln zu aufwendig"):
            inline.evaluate('sum(x for x in [1,2,3])', {}, budget=budget)
        self.assertEqual(inline.evaluate("title.upper()", {"title": "ok"}), "OK")

    def test_validate_disc_track_and_release_identity(self):
        a,b = dict(album="One", tracknumber="1"), dict(album="One", tracknumber="2")
        for value in ("0", "7/4", "A", "1A", "01/03", "1"):
            with self.subTest(value=value), self.assertRaises(Review):
                tags.validate_plan([a,b], [a,dict(b,tracknumber=value)])
        tags.validate_plan([a,b], [a,dict(b,discnumber="2",tracknumber="01/03")])
        # Do not assume two recordings with the same recording ID are one release track.
        tags.validate_plan([a,b], [dict(a,musicbrainz_trackid="r"),dict(b,musicbrainz_trackid="r")])
        with self.assertRaisesRegex(Review, "Ausgabetitel"):
            tags.validate_plan([a,b],[dict(a,musicbrainz_releasetrackid="R"),
                                      dict(b,musicbrainz_releasetrackid="r")])

    def test_utf8_file_name_reserves_sidecar_and_prefix_length(self):
        filename = tags.filename("original.flac", dict(title="𠀀" * 100), ".flac", True)
        self.assertLessEqual(len(("001 - " + filename).encode()), 255)
        self.assertNotIn("�", filename)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("beet"), "Local Beets and FFmpeg required")
class Import(unittest.TestCase):
    def setUp(self):
        self.c = test_care25.Care25()
        self.c.setUp()
        self.addCleanup(self.c.doCleanups)
        self.call = self.c.call

    def fixture(self, index, mp3=False):
        key = self.c.fill(index)
        row = self.c.db.get("audio-entry:" + key)
        path = music_metadata.path_of(row)
        if mp3:
            dest = path.with_suffix(".mp3")
            subprocess.run(["ffmpeg","-v","error","-nostdin","-i",str(path),str(dest)],check=True)
            row.update(ext=".mp3", name=dest.name)
            path = dest
        item = mutagen.File(path, easy=True)
        for tag, values in dict(artist=["The Birds", "Guest"], genre=["Jazz","Fusion"],
                                musicbrainz_albumtype=["ep"], date=["2021-08-03"]).items():
            item[tag] = values
        item.save()
        row.update(name="Take" + path.suffix, size=path.stat().st_size, hash=music_audio.sha256_file(path),
                   proof=music_audio.verify_copy(path))
        self.c.db.put("audio-entry:" + key, row)
        return key, path

    def after(self, request):
        preview = self.call("preview", **request)
        self.call("import", **request, proof=preview["proof"], confirm=True)
        row = self.call("query")["rows"][0]
        record = lib.media(self.c.db, self.c.ctx, row["audio"])
        return mutagen.File(lib.managed_file(self.c.ctx, record), easy=True)

    def test_live_and_final_preserve_existing_multiple_tags_and_albumtype(self):
        key, src = self.fixture(1)
        oldhash = music_audio.sha256_file(src)
        options = dict(tags.ACTIONS, rules32=[rule("title","title.upper()")], albumtype=True, zero=["date"])
        request = dict(ids=[key], actions=options)
        self.assertEqual(self.call("preview32", **request)["rows"][0]["diff"], {
            "title": ["Bird 1","BIRD 1"], "date": ["2021-08-03",""]})
        self.assertEqual(self.call("preview", **request)["rows"][0]["tags"]["musicbrainz_albumtype"],"ep")
        result = self.after(request)
        self.assertEqual(music_audio.sha256_file(src), oldhash)
        self.assertNotIn("date", result)
        self.assertEqual(result["title"], ["BIRD 1"])
        self.assertEqual(result["musicbrainz_albumtype"], ["ep"])
        self.assertEqual(result["artist"], ["The Birds", "Guest"])
        self.assertEqual(result["genre"], ["Jazz", "Fusion"])

    def test_multiple_tags_survive_flac_to_mp3(self):
        key, src = self.fixture(1)
        result = self.after(dict(ids=[key],actions=dict(tags.ACTIONS, convert=True,
            rules32=[rule("title",'", ".join(artists)')])))
        self.assertEqual(result["title"],["The Birds, Guest"])
        self.assertEqual(result["artist"],["The Birds","Guest"])
        self.assertEqual(result["genre"],["Jazz","Fusion"])

    def test_scrub_preserves_selected_fields_and_respects_explicit_removal(self):
        key, src = self.fixture(1)
        opts = dict(tags.ACTIONS, scrub=True, zero=["genre"], rules32=[rule("title","title.upper()")])
        result = self.after(dict(ids=[key], actions=opts))
        self.assertEqual(result["artist"],["The Birds","Guest"])
        self.assertNotIn("genre", result)
        self.assertEqual(mutagen.File(src,easy=True)["genre"],["Jazz","Fusion"])

    def test_invalid_manual_data_rejected_before_metadata_and_no_multivalue_truncation(self):
        key, path = self.fixture(1)
        req = dict(ids=[key],actions=dict(tags.ACTIONS,rules32=[rule("title","artists[-1]")]))
        with patch.object(inline, "metadata") as read, self.assertRaises(Review):
            self.call("preview32", **req, changes={key:dict(genre=["bad"])})
        read.assert_not_called()
        item = mutagen.File(path, easy=True)
        item["artist"] = [f"Part {i}" for i in range(81)]
        item.save()
        row = self.c.db.get("audio-entry:" + key)
        row.update(proof=music_audio.verify_copy(path), hash=music_audio.sha256_file(path),
                   size=path.stat().st_size)
        self.c.db.put("audio-entry:" + key, row)
        with self.assertRaisesRegex(Review, "Mehrfachfeld"):
            self.call("preview32",**req)

    def test_manual_edit_updates_plural_view_and_persists(self):
        key, _ = self.fixture(1)
        request = dict(ids=[key],actions=dict(tags.ACTIONS,rules32=[rule("title",'", ".join(artists)')]),
                       changes={key:dict(artist="New artist")})
        self.assertEqual(self.call("preview32",**request)["rows"][0]["diff"]["title"][1],"New artist")
        self.assertEqual(self.after(request)["artist"],["New artist"])

    def test_repeated_preview_reuses_only_verified_metadata(self):
        key, path = self.fixture(1)
        request = dict(ids=[key],actions=dict(tags.ACTIONS,rules32=[rule("title","date")]))
        with patch.object(mutagen, "File", wraps=mutagen.File) as opened:
            for op in ("preview32", "preview32", "preview"):
                self.call(op, **request)
            self.assertEqual(opened.call_count,1)
            with path.open("r+b") as f:
                f.seek(-1,2)
                b = f.read(1)
                f.seek(-1,2)
                f.write(bytes([b[0] ^ 1]))
            with self.assertRaises(Review):
                self.call("preview32",**request)
            self.assertEqual(opened.call_count,1)

    def test_failed_tag_roundtrip_never_publishes(self):
        key, src = self.fixture(1)
        original = music_audio.sha256_file(src)
        request = dict(ids=[key], actions=dict(tags.ACTIONS, rules32=[rule("title", "title.upper()")]))
        preview = self.call("preview",**request)
        with patch.object(mutagen.flac.FLAC, "save", return_value=None):
            with self.assertRaisesRegex(Review,"Vorschau"):
                self.call("import",**request, proof=preview["proof"], confirm=True)
        self.assertEqual(self.call("stats")["tracks"],0)
        self.assertEqual(music_audio.sha256_file(src),original)

    def test_inconsistent_album_and_position_refused_before_commit(self):
        a = self.fixture(1)[0]
        b = self.fixture(2)[0]
        for field, expr in (("tracknumber",'"01"'), ("album",'"Garden" if track==1 else "Garden  Two"')):
            for op in ("preview32", "preview"):
                with self.subTest(op=op,field=field), self.assertRaises(Review):
                    self.call(op, ids=[a,b], actions=dict(tags.ACTIONS,rules32=[rule(field,expr)]))
        self.assertEqual(self.call("stats")["tracks"],0)

    def test_mixed_formats_cannot_overlap_sidecars(self):
        keys = [self.fixture(1)[0], self.fixture(2,mp3=True)[0]]
        output = self.call("preview",ids=keys)
        self.assertEqual([r["file"] for r in output["rows"]],["001 - Take.flac","002 - Take.mp3"])
        self.assertEqual(len({Path(t["file"]).with_suffix(".lrc") for t in output["rows"]}),2)

