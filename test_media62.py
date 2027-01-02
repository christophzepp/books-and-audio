import datetime as dt
from email.utils import formatdate
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import brainz62 as brain
import music_limit62 as guard

URL = "https://musicbrainz.org/ws/2/release"
NOW = 1798877702
BUSY = 'Error in "MusicBrainz"\nMetaBrainz.Common.HttpError: The MusicBrainz web server is currently busy.'
BAD = 'Error for "/shows/a/Episode.mkv"\nFfmpegException: ffprobe failed - streams and format are both null.'


def record(text, at=NOW):
    t = dt.datetime.fromtimestamp(at, brain.ZONE).isoformat(" ", "milliseconds")
    return f'[{t[:-6]} {t[-6:]}] [ERR] [77] Service: {text}\n'.encode()


class LogTest(unittest.TestCase):
    def setUp(self):
        self.monitor = brain.Collector()
        self.today = dt.datetime.fromtimestamp(NOW, brain.ZONE).date()
        self.log = record(BUSY, NOW-300)+record(BAD, NOW-210)

    def read(self, day, cur):
        raw = self.log if day == self.today else b""
        return 2, cur[1], len(raw), raw[cur[1]:]

    def test_multiline_rotation_and_no_duplicate(self):
        with patch.object(brain, "read_day", self.read):
            d = self.monitor.collect(NOW)
            self.assertEqual(self.monitor.collect(NOW), d)
            self.assertEqual((d["limits"], d["recent"], d["total"]), (1, 0, 1))
            self.assertNotIn("/shows/", str(d))
            self.log += record(BAD) + record(BUSY)
            updated = self.monitor.collect(NOW)
            self.assertEqual(updated["files"][0]["count"], 2)
            self.assertTrue(guard.valid(updated,NOW))
            self.assertEqual((updated["limits"],updated["recent"]), (2,1))
            self.assertFalse(guard.valid(updated,NOW+361))
            self.assertFalse(guard.valid(dict(updated, extras="x"),NOW))
            updated["files"][0]["name"] = "dir/file.mkv"
            self.assertFalse(guard.valid(updated, NOW))
        with patch.object(brain, "read_day", return_value=(8,0,0,b"")):
            self.assertEqual(self.monitor.collect(NOW)["total"], 0)

    def test_pressure(self):
        for count in (2,3):
            data = record(BUSY, NOW-30) * count
            with patch.object(brain.time,"time",return_value=NOW), patch.object(
                    brain,"read_day",return_value=(0,0,len(data),data)):
                self.assertEqual(brain.pressure62(),count==3)
        with patch.object(brain,"read_day",side_effect=OSError):
            self.assertFalse(brain.pressure62())

    def test_no_metadata_or_access_false_positives(self):
        for text in (BAD.replace(".mkv",".nfo"), BAD+" permission denied", BAD+" sharing violation",
                     BAD+' "/a/b.flac"', 'No such file', 'Other service HTTP 429'):
            self.assertEqual(list(brain.events(record(text),NOW)),[])
        for message, reason in (("Invalid data found when processing input","invalid"),
                                ("moov atom not found","truncated")):
            self.assertEqual(brain.classify('"/a/b.mp4" '+message)[0],reason)
        self.assertFalse(list(brain.events(record(BAD,NOW-86400),NOW)))
        self.assertFalse(list(brain.events(record(BAD,NOW+5),NOW)))

    def test_status_not_thread_or_album(self):
        for number in ("429", "503"):
            self.assertIsNone(brain.classify(f'[ERR] [{number}] MusicBrainz failed on "/music/{number}"'))
            for tag in ("HTTP ", "HTTP/1.1 ", "Response status code: "):
                self.assertEqual(brain.classify("MusicBrainz "+tag+number)[0], "busy")

    def test_split_record(self):
        self.log = record(BAD)[:-10]
        with patch.object(brain, "read_day", self.read):
            self.assertEqual(self.monitor.collect(NOW)["total"],0)
            self.log += record(BAD)[-10:]
            self.assertEqual(self.monitor.collect(NOW)["total"],1)


class PacingTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        env = patch.dict(os.environ, BA22_ROOT=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        t = patch.object(guard.time,"time",return_value=NOW)
        self.clock = t.start()
        self.addCleanup(t.stop)

    def test_retry_after_and_shared_quiet_period(self):
        import care25_art, music_lidarr, music_brainz53
        guard.response(URL,429,{"Retry-After":"120"})
        guard.response(URL,503,{"Retry-After":"n/a"})
        guard.response(URL,200,{})
        self.assertEqual(guard.status(),NOW+120)
        guard.before("https://other.invalid/ws/2/")
        with self.assertRaises(guard.Pending):
            care25_art.fetch(URL)
        with self.assertRaises(guard.Pending):
            music_lidarr.request(URL,{},{})
        with self.assertRaises(guard.Pending):
            music_brainz53.Catalog().lookup("recording","11111111-1111-1111-1111-111111111111")
        guard.response(URL,503,{"Retry-After":formatdate(NOW+601,usegmt=True)})
        self.assertEqual(guard.status(),NOW+601)
        self.clock.return_value += 602
        guard.before(URL)
        guard.response(URL,200,{})
        guard.response(URL,503,{})
        self.assertEqual(guard.status(),NOW+632)
        self.assertNotIn("release",(self.tmp/"musicbrainz62.json").read_text())

    def test_pacing_serial(self):
        guard.before(URL)
        with patch.object(guard.time,"sleep", side_effect=lambda n:setattr(self.clock,"return_value", NOW+n)) as sleep:
            guard.before(URL)
            self.assertGreaterEqual(sleep.call_args.args[0],1.15)

    def test_no_repeated_alerts_or_extended_cooldown(self):
        ops = Mock()
        db = {}
        ops.get.side_effect = db.get
        ops.put.side_effect = db.__setitem__
        ops.clock.return_value = NOW
        result = dict(at=NOW, last=NOW-1, partial=False, files=[], recent=3, limits=50, total=0)
        host = lambda req:result.copy()
        guard.observe(ops,host)
        self.assertEqual(guard.status(),NOW+299)
        ops.notify.assert_not_called()
        for delta in (120,240):
            result.update(at=NOW+delta,total=1, files=[dict(key="1"*24,name="Episode.mkv",at=NOW+111,reason="probe",count=1)])
            ops.clock.return_value = NOW+delta
            guard.observe(ops,host)
            self.assertEqual(guard.status(),NOW+299)
        ops.notify.assert_called_once()
        self.assertNotIn("Episode",str(ops.notify.call_args))
        self.assertFalse(guard.view(ops)["stale"])
