"""Local Beets with generated tone, private temp folders and no online requests."""

import shutil
import unittest
from unittest.mock import Mock

import care25_library as lib
import imports25_cli as cli
import test_care25
import test_imports23


class Policy(unittest.TestCase):
    setUp = test_imports23.Imports.setUp
    call = test_imports23.Imports.call

    def test_explicit_overlay(self):
        for action in ("remove", "merge"):
            old = self.call("imports.settings")
            self.call(
                "imports.configure",
                policy=old["policy"],
                revision=old["revision"],
                options=old["options"] | dict(duplicate_action=action),
                confirm=True,
                remove_confirm=True,
            )
            self.assertEqual(self.call("imports.beets_config")["import"]["duplicate_action"], action)

    def test_cli_guards(self):
        call = Mock(return_value={})
        for args in [
            ["duplicates", "3", "2", "--confirm"],
            ["duplicates", "3", "2", "--confirm", "--drop-copy", "3", "--preview-key", "token"],
        ]:
            with self.assertRaises(ValueError):
                list(cli.invoke(call, cli.arguments(args)))
        call.assert_not_called()
        list(
            cli.invoke(
                call,
                cli.arguments(
                    ["duplicates", "3", "2", "--confirm", "--drop-copy", "2", "--preview-key", "token"]
                ),
            )
        )
        call.assert_called_once_with(
            "cleanup_care_plus_beets25_prune_duplicates",
            ids=[3, 2],
            album=2,
            proof="token",
            confirm=True,
            delete_confirm=True,
        )


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("beet"), "Beets and FFmpeg required")
class Duplicates(unittest.TestCase):
    setUp = test_care25.Care25.setUp
    fill = test_care25.Care25.fill
    call = test_care25.Care25.call
    apply = test_care25.Care25.apply

    def test_old_copy_only(self):
        raw = self.fill(1)
        old = self.apply(raw)
        new = self.apply(raw, duplicate="keep")
        ids = [new["id"], old["id"]]
        group = self.call("duplicates")["rows"][0]
        self.assertEqual(group["ids"], ids)
        offer = self.call("prune_duplicates", ids=ids)
        req = dict(ids=ids, proof=offer["proof"], album=old["id"], confirm=True)
        with self.assertRaises(ValueError):
            self.call("prune_duplicates", **req)
        with self.assertRaises(ValueError):
            self.call("prune_duplicates", **(req | dict(album=new["id"], delete_confirm=True)))
        result = self.call("prune_duplicates", **req, delete_confirm=True)
        self.assertEqual(result["removed"], 1)
        self.assertTrue(result["backup"])
        self.assertEqual(self.call("stats")["albums"], 1)
        base = lib.paths(self.ctx, lib.profile(self.db))[1]
        self.assertFalse((base / old["folder"]).exists())
        self.assertTrue((base / new["folder"]).is_dir())
        self.assertTrue((self.stage / raw / "source.flac").is_file())
        with self.assertRaises(ValueError):
            self.call("prune_duplicates", **req, delete_confirm=True)

    def test_distinct_older_content(self):
        old = self.apply(self.fill(1))
        new = self.apply(self.fill(2), duplicate="keep")
        with self.assertRaises(ValueError):
            self.call("prune_duplicates", ids=[new["id"], old["id"]])
        self.assertEqual(self.call("stats")["tracks"], 2)
