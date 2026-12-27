"""Synthetic files only. Exercise each new input through normal preview, worker and export."""

import shutil
import subprocess
import unittest
from pathlib import Path

import discovery24_audio as audio
import test_discovery23_native as native
from music_audio import Review, sha256_file


@unittest.skipUnless(native.CODECS and shutil.which("ffprobe"), "ffmpeg, ffprobe and mutagen required")
class MoreCodecs(unittest.TestCase):
    def setUp(self):
        self.case = native.Audio()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()

    def create(self, extension, encoder):
        path = self.case.source.with_name(encoder + "." + extension)
        args = [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "anoisesrc=duration=1:sample_rate=48000:seed=8",
            "-ac",
            "2",
            "-metadata",
            "title=First",
            "-c:a",
            encoder,
        ]
        if encoder in ("libopus", "libvorbis", "aac", "wmav2", "libmp3lame"):
            args += ["-b:a", "192k"]
        subprocess.run([*args, str(path)], check=True)
        self.case.entry.update(size=path.stat().st_size, path="/data/music/Artist/" + path.name)
        return path

    def test_lossless_audio_and_lossy_transcodes(self):
        for ext, encoder, codec in [
            ("wav", "pcm_s24le", "wav"),
            ("aiff", "pcm_s16be", "aiff"),
            ("m4a", "alac", "alac"),
            ("m4a", "aac", "aac"),
            ("aac", "aac", "aac"),
            ("ogg", "libvorbis", "vorbis"),
            ("opus", "libopus", "opus"),
            ("wma", "wmav2", "wma"),
            ("mp3", "libmp3lame", "mp3"),
        ]:
            with self.subTest(ext=ext, encoder=encoder):
                path = self.create(ext, encoder)
                before = sha256_file(path)
                output = "flac" if codec in ("wav", "aiff", "alac") else "opus:64"
                args = self.case.plan(rules=[{"key": codec, "value": output}], inputs=list(audio.GROUPS))
                self.case.invoke("tubi_apply", **args)
                self.assertTrue(self.case.tick())
                row = self.case.invoke("tubi_state")["history"][0]
                self.assertEqual(row["status"], "Geprüft", msg=row)
                file = self.case.stage / Path(row["path"]).parent.name / Path(row["path"]).name
                self.assertEqual(row["sha256"], sha256_file(file))
                self.assertEqual(sha256_file(path), before)
                self.assertEqual(file.suffix, ".flac" if output == "flac" else ".opus")

    def test_disabled_container_codecs_and_false_extension(self):
        path = self.create("m4a", "alac")
        self.assertTrue(audio.accepts("m4a", ["aac"], []))
        with self.assertRaises(Review):
            audio.probe(path, ["aac"])
        self.assertFalse(audio.accepts("m4a", ["opus"], []))
        self.assertFalse(audio.accepts("mp3", ["mp3"], []))
        self.assertFalse(audio.accepts("txt", list(audio.GROUPS), []))
        for bad in ([], ["fake"], ["flac", "flac"]):
            with self.assertRaises(ValueError):
                self.case.save(inputs=bad)
        wrong = path.with_suffix(".wav")
        shutil.copyfile(path, wrong)
        with self.assertRaises(Review):
            audio.probe(wrong, ["wav"])

    def test_block_upsampling_and_wrong_title_before_conversion(self):
        for source, q, rule in [
            ("aac", 120, {"output": "mp3", "quality": 160}),
            ("mp3", 120, {"output": "flac", "quality": 16}),
            ("alac", 16, {"output": "wav", "quality": 24}),
        ]:
            with self.assertRaises(Review):
                audio.guard(source, q, rule)
        self.create("m4a", "aac")
        self.case.track["title"] = "Second"
        args = self.case.plan(rules=[{"key": "aac", "value": "opus:64"}], inputs=["aac"])
        self.case.invoke("tubi_apply", **args)
        self.assertTrue(self.case.tick())
        self.assertIn("Dateititel", self.case.invoke("tubi_state")["history"][0]["status"])
