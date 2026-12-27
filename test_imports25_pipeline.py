"""Offline end-to-end trials using isolated music folders."""

import shutil
import subprocess
import unittest
from unittest.mock import Mock
from uuid import uuid4

import mutagen

import imports25_cli as cli
import imports25_mapper as mapper
import imports25_names as names
import music22
import music_batch
import test_imports25 as fixture
from music_audio import Review, digest


class Pipeline(unittest.TestCase):
    setUp = fixture.TestMaintenance.setUp
    sample = fixture.TestMaintenance.sample
    save = fixture.TestMaintenance.save
    call = fixture.TestMaintenance.call
    execute = fixture.TestMaintenance.execute
    age = fixture.TestMaintenance.age

    def prepare(self):
        music_batch.configure(
            self.db, dict(name="owned", kind="takeout", folder="/in/owned", enabled=True, owner=True)
        )
        target = music22.DOWNLOADS / "owned"
        target.mkdir()
        file = target / "Demo.flac"
        file.write_bytes(b"fixture")
        self.age(file)
        self.db.put("imports23_census", dict(scope=digest(self.db.config), rows=[]))
        self.db.put("last", 100)
        self.sample()
        self.save(handoff="/in/handoff", auto=["stage"])
        return file

    def test_prepare_commit_and_replay(self):
        self.prepare()
        preview = self.call("pipeline.preview", mapper=True)
        self.assertEqual(preview["tasks"], 1)
        self.assertEqual(preview["planned"], 1)
        self.assertFalse(
            any(self.db.get(k) for k in ("batch", "imports25.run", "imports24.active", mapper.RUN))
        )
        args = dict(confirm=True, token=preview["token"])
        self.assertRaises(Review, self.call, "pipeline.start", **args)
        result = self.call("pipeline.start", external=True, **args)
        self.assertTrue(result["started"])
        self.assertEqual(self.db.get("batch")[0]["source"], "download")
        self.assertTrue(self.db.get(mapper.RUN)["active"])
        self.assertEqual(self.db.get("imports25.run")["total"], 1)
        self.assertTrue(self.db.get("imports24.active"))
        self.assertTrue(self.incoming.is_dir())
        self.assertRaises(Review, self.call, "pipeline.start", external=True, **args)
        self.assertEqual(len(self.db.get("batch")), 1)
        self.api.call.assert_not_called()

    def test_new_source_rolls_back_whole_pass(self):
        song = self.prepare()
        preview = self.call("pipeline.preview")
        song.write_bytes(b"changed")
        self.age(song)
        with self.assertRaises(Review):
            self.call("pipeline.start", token=preview["token"], confirm=True)
        self.assertFalse(
            any(self.db.get(k) for k in ("batch", "imports25.run", "imports24.active", mapper.RUN))
        )
        self.assertTrue(self.incoming.is_dir())
        self.api.call.assert_not_called()

    def test_cli_pipeline(self):
        call = Mock(return_value=dict(token="t"))
        self.assertEqual(cli.main(["--pipeline", "--dry-run", "-q"], call), 0)
        call.assert_called_once_with("imports.care.pipeline.preview", target="", options={}, mapper=False)
        call.reset_mock()
        self.assertEqual(cli.main(["--pipeline", "--confirm", "--external", "-q"], call), 0)
        self.assertEqual(call.call_args_list[-1].args[0], "imports.care.pipeline.start")
        self.assertTrue(call.call_args_list[-1].kwargs["external"])

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg")
    def test_real_name_correction_preserves_audio_and_tags(self):
        self.incoming.mkdir()
        file = self.incoming / "old.flac"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=850:duration=1", str(file)],
            check=True,
        )
        audio = mutagen.File(file, easy=True)
        for key in mapper.IDS:
            audio[key] = str(uuid4())
        audio["title"] = "Abend"
        audio["tracknumber"] = "2/3"
        audio["discnumber"] = "01"
        audio.save()
        self.age(file, self.incoming)
        self.save(rename_tracks=True)
        before = file.read_bytes()
        plan = self.call("preview")
        self.assertEqual(plan["rows"][0]["action"], "rename_tracks")
        self.assertEqual(plan["rows"][0]["changes"], [dict(old="old.flac", new="01-02 - Abend.flac")])
        self.assertEqual(self.execute(plan)["state"], "done")
        self.assertEqual((self.incoming / "01-02 - Abend.flac").read_bytes(), before)
        self.assertFalse(file.exists())
        history = self.call("names")["rows"][0]
        self.assertEqual(history["processed"], 1)
        self.assertEqual(history["state"], "done")

    def test_name_traversal_and_ambiguous_source(self):
        for title in ("../file", "with/child", "unacceptable.", "\nhidden\nname"):
            with self.assertRaises(Review):
                names.basename(dict(title=[title], discnumber=["1"], tracknumber=["2"]), ".mp3")
        self.sample()
        self.save(rename_tracks=True)
        self.assertEqual(self.call("preview")["rows"][0]["action"], "hold")
