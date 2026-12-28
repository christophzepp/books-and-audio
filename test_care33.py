"""The reference InlinePlugin only receives these hardcoded, local test cases."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import care25_tags as tags
import care25_library as lib
import care32_inline as inline
from music_audio import Review
import test_care25


RECORDS = [
    dict(disc=2, track=2, title="Beta", artist="Ada", album="Garden", albumartist="Various", genre="Jazz"),
    dict(disc=1, track=1, title="Alpha", artist="Bea", album="Garden", albumartist="Various", genre="Folk"),
]
ITEM_CASES = (
    'f"{disc}.{track:02d} - {title.upper()}"',
    'artist.lower() if title.startswith("B") else title',
    'db_obj.title.strip() + " · " + db_obj.artist',
    'artist if genre in {"Jazz", "Folk"} else "Unknown"',
)
ALBUM_CASES = (
    '", ".join(sorted({i.artist for i in items if i.artist}))',
    'sum(i.track for i in items)',
    'f"{album} · {len(items)} · {min(i.disc for i in items):02d}"',
    'max((i.track for i in items if i.track > 7), default=0)',
    'sorted(items, key=lambda x: (x.disc, x.track))[0].title',
    'max(items, key=lambda i: i.track).artist',
    '" | ".join(sorted([i.title for i in items], key=str.casefold, reverse=True))',
    'all(t.album for t in items) and any(t.track == 2 for t in items)',
    'len(set(t.genre for t in items))',
)


class Inline33(unittest.TestCase):
    def setUp(self):
        self.items = [inline.projected(v) for v in RECORDS]
        self.album = inline.album_snapshot(self.items)

    def evaluate(self, expr):
        return inline.evaluate(expr, self.album, self.items)

    def test_album_and_item_syntax(self):
        self.assertEqual([self.evaluate(s) for s in ALBUM_CASES],
                         ["Ada, Bea", "3", "Garden · 2 · 01", "0", "Alpha", "Ada", "Beta | Alpha", "True", "2"])
        self.assertEqual([inline.evaluate(s, self.items[0]) for s in ITEM_CASES],
                         ["2.02 - BETA", "ada", "Beta · Ada", "Ada"])

    def test_multiple_artist_fields_and_aliases(self):
        one = inline.projected(dict(artist=["Ada", "Bea"], album="Garden", comp="1",
                                    originaldate="1953-12-01", musicbrainz_albumtype="ep"))
        self.assertEqual(one["artist"], "Ada")
        self.assertEqual(one["artists"], ["Ada", "Bea"])
        self.assertEqual(one["albumtypes"], ["ep"])
        self.assertTrue(one["comp"])
        self.assertEqual(one["original_year"], 1953)
        self.assertEqual(inline.evaluate('", ".join(sorted({a for i in items for a in i.artists if a}, key=str.casefold))',
                                         self.album, self.items + [one]), "Ada, Bea")
        self.assertEqual(self.evaluate('sum([i["track"] for i in items], start=7)'), "10")
        self.assertEqual(self.evaluate('items[0].get("artist", "n/a")'), "Ada")
        self.assertEqual(self.evaluate('list(x.title for x in items if x.track == 1)[0]'), "Alpha")
        self.assertEqual(self.evaluate('min(items, key=lambda t: t.track).title is not None'), "True")
        self.assertEqual(self.evaluate('",".join(sorted({"a", "A"}, key=str.casefold))'), "A,a")

    def test_reference_plugin_with_fixed_fixtures(self):
        beet = shutil.which("beet")
        if not beet:
            self.skipTest("Local Beets installation required")
        python = Path(beet).with_name("python3")
        if not python.is_file():
            self.skipTest("Python next to Beets executable required")
        program = """
from beets.library import Item, Album
from beetsplug.inline import InlinePlugin
import json
records = %r
items = [Item(**v) for v in records]
class Example(Album):
    def items(self):
        return items
album = Example(album="Garden", albumartist="Various")
out = []
for obj, is_album, cases in ((items[0], False, %r), (album, True, %r)):
    for expr in cases:
        out.append(str(InlinePlugin.compile_inline(None, expr, is_album, "fixture")(obj)))
print(json.dumps(out))
""" % (RECORDS, ITEM_CASES, ALBUM_CASES)
        with tempfile.TemporaryDirectory() as work:
            result = subprocess.run([str(python), "-I", "-B", "-c", program], check=False,
                                    text=True, capture_output=True, timeout=15, cwd=work,
                                    env={"PATH": os.environ["PATH"], "BEETSDIR": work, "HOME": work})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout),
                         [inline.evaluate(s, self.items[0]) for s in ITEM_CASES]
                         + [self.evaluate(s) for s in ALBUM_CASES])

    def test_short_circuit_and_local_names(self):
        self.assertEqual(self.evaluate('any(i.track == 2 or 1 / 0 for i in items)'), "True")
        self.assertEqual(self.evaluate('all(i.track == 1 and 1 / 0 for i in items)'), "False")
        self.assertEqual(self.evaluate('sum(item.track for item in items) + item.track'), "3")
        self.assertEqual(self.evaluate('sum(x.track for x in items) + sum(x.disc for x in items)'), "6")

    def test_reject_unsafe_constructs_including_dead_paths(self):
        for expr in (
            'db_obj.path', 'items[0].__class__', 'db_obj.get("path")', 'items[0]["path"]',
            'sorted(items,key=eval)', 'sorted(items,key=lambda x: x.__dict__)',
            'sorted(items,key=lambda x, y: x.track)', 'sorted(items,key=lambda x=open("f"):x)',
            'sorted(items,key=str.format)', 'sum(i.track for i in items if __import__("os"))',
            'sum(item.path for item in [])', 'list(a for a in items if a.save())',
            'all(open("f") for i in [])', 'max(items, **db_obj)',
            'sum(x for db_obj in items)', 'sum(x for items in items)',
            'sum(x.track for x in items for y in items for z in items)',
            'sum(x.track for x in items for x in items)', 'sum(x.track for (x,y) in items)',
            'sorted(items, key=lambda x: (lambda y:y)(x))', 'min((x.track for x in items), default=print(1))',
            'sorted([3,1],reverse=True,reverse=True)', 'any([x for x in items]) and x',
        ):
            with self.subTest(expr=expr), self.assertRaises(Review):
                self.evaluate("1 if True else " + expr)

    def test_limits_and_single_album(self):
        for expr in ('sum(x.track for x in items for y in items)',
                     'all(x.track for x in items for y in items)', 'list("a"*81)[0]',
                     'sum([track], start="x")', 'sorted(items, reverse=99)[0]'):
            with self.subTest(expr=expr), self.assertRaises(Review):
                inline.evaluate(expr, self.album, self.items * 40)
        for data in ([inline.projected({})], [*self.items, dict(self.items[0], album="Different")],
                     [dict(self.items[0], mb_albumid="x"), dict(self.items[1], mb_albumid="y")]):
            with self.assertRaises(Review):
                inline.album_snapshot(data)
        with self.assertRaises(Review):
            inline.validate([dict(scope="host", field="genre", value="album", when="")])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("beet"), "Local fixtures require Beets and FFmpeg")
class RuleWorkflow(unittest.TestCase):
    def test_album_once_item_twice_and_confirmed_import(self):
        app = test_care25.Care25()
        app.setUp()
        self.addCleanup(app.doCleanups)
        ids = [app.fill(1), app.fill(2)]
        rules = [
            dict(scope="album", field="genre", when='all(i.title for i in items)',
                 value='f"{album} {sum(i.track for i in items)}"'),
            dict(field="title", when="", value='f"{track:02d} {title}"'),
        ]
        options = dict(ids=ids, actions=dict(tags.ACTIONS, rules32=rules))
        with patch.object(inline, "evaluate", wraps=inline.evaluate) as called:
            data = app.call("preview32", **options)
        self.assertEqual([c.args[0] for c in called.call_args_list],
                         [rules[0]["when"], rules[0]["value"], rules[1]["value"], rules[1]["value"]])
        self.assertEqual([row["diff"]["genre"][1] for row in data["rows"]], ["Garden 3"] * 2)
        state = app.call("inline32")
        app.call("save32", name="Album", revision=state["revision"], confirm=True, rules=rules)
        self.assertEqual(app.call("inline32")["presets"]["Album"], rules)
        approved = app.call("preview", **options)
        other = [dict(rules[0], scope="item"), rules[1]]
        with self.assertRaises(Review):
            app.call("import", ids=ids, actions=dict(tags.ACTIONS, rules32=other),
                     confirm=True, proof=approved["proof"])
        app.call("import", **options, confirm=True, proof=approved["proof"])
        rows = app.call("query", q="artist:Birds")["rows"]
        self.assertEqual(sorted(row["title"] for row in rows), ["01 Bird 1", "02 Bird 2"])
        self.assertEqual([row["genre"] for row in rows], ["Garden 3"] * 2)
        with self.assertRaises(Review):
            app.call("terminal", line="inline album 1 album")
        app.db.put(lib.STORE, dict(lib.profile(app.db), console=True))
        album_id = rows[0]["album_id"]
        report = app.call("terminal", line=f"inline album {album_id} 'sum(i.track for i in items)'")
        self.assertEqual(report, {"scope": "album", "id": album_id, "value": "3"})
        report = app.call("terminal", line=f"inline item {rows[0]['id']} 'title.upper()'")
        self.assertEqual(report["value"], rows[0]["title"].upper())
        with patch.object(lib, "run") as worker:
            for line in ("inline album 1 'db_obj.__class__'", "inline item 0 artist",
                         "inline item xyz title", "inline album 1 'open(1)'"):
                with self.assertRaises(Review):
                    app.call("terminal", line=line)
            worker.assert_not_called()
        with self.assertRaisesRegex(Review, "Kennung"):
            app.call("terminal", line="inline album 9000 album")

