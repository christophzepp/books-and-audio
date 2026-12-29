"""All writes go to temporary copies and a fake Arr transport."""

from datetime import datetime
import hashlib
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

import care24
import care24_rules as rules
import care24_media as media
from care24_seeker import Api
import music22
import music_metadata


class Care24(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ctx = dict(
            root=self.root,
            seal=lambda v: "sealed:" + v,
            unseal=lambda v: v[7:],
            media_allowed=lambda: True,
            notify=Mock(),
        )
        self.queue = [
            dict(
                id=19,
                episodeId=23,
                title="Nachricht",
                downloadId="CLIENT42",
                category="tv",
                downloadClient="SAB",
                trackedDownloadState="importFailed",
                status="warning",
                protocol="usenet",
                statusMessages=[{"messages": ["broken archive"]}],
            )
        ]
        self.wanted = [
            dict(id=31, title="Next", seasonNumber=1, seriesId=77, monitored=True)
        ]
        self.fail = False
        self.writes = []
        mock = patch("care24_seeker.request", side_effect=self.http)
        self.http_calls = mock.start()
        self.addCleanup(mock.stop)
        self.clock = patch("care24.time.time", return_value=2000000000)
        self.now = self.clock.start()
        self.addCleanup(self.clock.stop)

    def request(self, action, **kw):
        return music22.handle("cleanup_care_plus_" + action, kw, self.ctx)

    def http(self, url, params, headers, data, method):
        self.assertEqual(headers["X-Api-Key"], "SENSITIVE")
        if url.endswith("/system/status"):
            return dict(version="4.02", appName="Sonarr")
        if data or method:
            self.writes.append((url, data, method, params))
            if self.fail:
                raise TimeoutError()
            return dict(id=19)
        if url.endswith("/queue"):
            return dict(totalRecords=len(self.queue), records=self.queue)
        if url.endswith("/wanted/missing"):
            return dict(totalRecords=len(self.wanted), records=self.wanted)
        if url.endswith("/wanted/cutoff"):
            return dict(totalRecords=0, records=[])
        raise AssertionError(url)

    def profile(self, **params):
        values = dict(
            service="sonarr",
            name="Serien",
            key="SENSITIVE",
            category="tv",
            url="https://arr/sonarr",
            enabled=True,
            failed=1,
            cleanup=True,
        )
        p = self.request("save", **dict(values, **params))
        self.assertNotIn("SENSITIVE", str(p))
        return {k: p[k] for k in ("id", "revision")}

    def test_chaptarr_missing_category_uses_aliases_only_in_dry_mode(self):
        self.queue[0].update(category=None, bookId=23)
        def read(url, params, headers, data, method):
            self.assertIsNone(data)
            self.assertIsNone(method)
            if url.endswith("/system/status"):
                return dict(version="1.0", appName="Chaptarr")
            if url.endswith("/downloadclient"):
                return [dict(name="SAB", enable=True, fields=[
                    dict(name="audiobookCategory", value="books"),
                    dict(name="ebookCategory", value="books")])]
            return self.http(url, params, headers, data, method)
        self.http_calls.side_effect = read
        cfg = dict(service="chaptarr", category="books", name="Books", url="http://chaptarr")
        dry = self.profile(**cfg)
        self.assertTrue(self.request("preview", **dry)["ticket"])
        live = self.profile(**cfg, **dry, dry=False, confirm=True)
        self.assertIsNone(self.request("preview", **live)["ticket"])
        self.assertFalse(self.writes)

    def test_explicit_profiles_and_secret_binding(self):
        one = self.profile()
        self.profile(name="Shows", url="http://shows")
        self.assertEqual(len(self.request("list")["profiles"]), 2)
        self.assertEqual(self.request("test", **one)["version"], "4.02")
        with self.assertRaises(ValueError):
            self.profile(url="http://evil", **one)
        with self.assertRaises(ValueError):
            self.profile(dry=False, **one)
        self.profile(enabled=False, **one)
        with self.assertRaises(ValueError):
            self.request("preview", **one)
        self.assertFalse(self.writes)

    def test_dry_run_and_replay_protection(self):
        pf = self.profile()
        result = self.request("preview", **pf)
        self.assertNotIn("CLIENT42", str(result))
        self.assertEqual(result["result"]["action"]["kind"], "remove")
        self.request("apply", ticket=result["ticket"], **pf)
        with self.assertRaises(ValueError):
            self.request("apply", ticket=result["ticket"], **pf)
        self.assertFalse(self.writes)
        self.assertTrue(self.request("journal")["rows"][0]["dry"])

    def test_revalidation_count_and_failure_pattern(self):
        pf = self.profile(
            failed=2,
            minutes=1,
            pattern="allow",
            messages=["broken *"],
            dry=False,
            confirm=True,
        )
        for _ in range(3):
            self.assertIsNone(self.request("preview", **pf)["ticket"])
        self.now.return_value += 60
        ticket = self.request("preview", **pf)["ticket"]
        self.assertTrue(ticket)
        self.queue[0]["statusMessages"][0]["messages"][0] = "New error"
        with self.assertRaises(ValueError):
            self.request("apply", ticket=ticket, confirm=True, **pf)
        self.assertFalse(self.writes)

    def test_private_guard_and_cross_instance(self):
        pf = self.profile(dry=False, confirm=True)
        self.queue[0]["protocol"] = "torrent"
        self.assertIsNone(self.request("preview", **pf)["ticket"])
        self.queue[0]["isPrivate"] = False
        ticket = self.request("preview", **pf)["ticket"]
        self.assertTrue(ticket)
        self.profile(name="Second", url="https://other")
        with self.assertRaises(ValueError):
            self.request("apply", ticket=ticket, confirm=True, **pf)
        self.assertFalse(self.writes)

    def test_one_step_and_replacement_before_proactive(self):
        pf = self.profile(
            dry=False, confirm=True, search=True, replace=True, auto=True, minutes=1
        )
        with music22.database(self.ctx) as db:
            care24.tick(db, self.ctx, self.now.return_value)
            self.assertEqual(
                self.writes,
                [
                    (
                        "https://arr/sonarr/api/v3/queue/19",
                        None,
                        "DELETE",
                        dict(
                            blocklist="true",
                            skipRedownload="true",
                            changeCategory="false",
                            removeFromClient="false",
                        ),
                    )
                ],
            )
            self.queue.clear()
            self.wanted.append(dict(id=23, title="Replacement", monitored=True))
            self.now.return_value += 60
            care24.tick(db, self.ctx, self.now.return_value)
            self.assertEqual(
                self.writes[1][1], {"name": "EpisodeSearch", "episodeIds": [23]}
            )
            care24.tick(db, self.ctx, self.now.return_value)
            self.assertEqual(len(self.writes), 2)
        self.assertEqual(
            self.request("preview", **pf)["result"]["action"]["target"], 31
        )

    def test_timeout_preserves_gate_across_restart(self):
        pf = self.profile(dry=False, confirm=True)
        ticket = self.request("preview", **pf)["ticket"]
        self.fail = True
        with self.assertRaisesRegex(ValueError, "unklar"):
            self.request("apply", ticket=ticket, confirm=True, **pf)
        self.assertTrue(self.request("list")["profiles"][0]["blocked"])
        with self.assertRaises(ValueError):
            self.request("preview", **pf)
        self.request("ack", confirm=True, **pf)
        self.assertIsNone(self.request("preview", **pf)["ticket"])
        self.assertEqual(len(self.writes), 1)

    def test_schedule_and_windows(self):
        opts = rules.parse(
            dict(name="A", category="tv", zone="UTC", cron="*/5 1-3 * * 1,3")
        )
        when = datetime.fromisoformat("2026-03-02T03:05:00+00:00")
        self.assertTrue(rules.due(opts, 0, when.timestamp() + 122))
        self.assertFalse(rules.due(opts, when.timestamp(), when.timestamp() + 122))
        self.assertFalse(
            rules.due(dict(opts, quiet_from=22, quiet_to=5), 0, when.timestamp())
        )
        with self.assertRaises(ValueError):
            rules.parse(dict(opts, cron="*/0 * * * 0"))
        self.profile(auto=True)
        self.ctx["media_allowed"] = lambda: False
        with music22.database(self.ctx) as db:
            care24.tick(db, self.ctx, self.now.return_value)
        self.http_calls.assert_not_called()

    def test_adaptive_filters_and_reset(self):
        pf = self.profile(
            minutes=1,
            rules=[
                dict(kind="stall", name="Still", threshold=2, minutes=1, minchange=5),
                dict(kind="speed", name="Langsam", threshold=2, kib=10),
            ],
        )
        self.queue[0].update(
            trackedDownloadState="downloading",
            status="downloading",
            size=1000,
            sizeleft=800,
        )
        for i in range(3):
            result = self.request("preview", **pf)
            self.now.return_value += 60
        self.assertEqual(
            result["result"]["queue"][0]["hits"], ["stall/Still", "speed/Langsam"]
        )
        self.assertIsNone(result["ticket"])
        self.queue[0]["sizeleft"] = 0
        self.assertEqual(
            self.request("preview", **pf)["result"]["queue"][0]["hits"], []
        )

    def test_command_shapes_and_tag_filter(self):
        for service, kind, name in [
            ("lidarr", "albumIds", "AlbumSearch"),
            ("whisparr3", "movieIds", "MoviesSearch"),
            ("chaptarr", "bookIds", "BookSearch"),
            ("whisparr2", "episodeIds", "EpisodeSearch"),
        ]:
            api = Api(
                dict(
                    rules.DEFAULT,
                    url="https://test",
                    secret="sealed:SENSITIVE",
                    service=service,
                    dry=False,
                ),
                self.ctx,
            )
            self.assertEqual(api.command({"target": 31}), 19)
            self.assertEqual(self.writes[-1][1], dict(name=name, **{kind: [31]}))
        pf = self.profile(include=["1"], search=True, cleanup=False)
        self.assertIsNone(self.request("preview", **pf)["ticket"])
        self.wanted[0].update(series={"tags": [1]})
        self.assertEqual(
            self.request("preview", **pf)["result"]["action"]["target"], 31
        )

    def test_stream_range_and_resume_check(self):
        key = "a" * 32
        audio = b"ABCDEFGHIJ"
        (self.root / key).mkdir()
        path = self.root / key / "source.mp3"
        path.write_bytes(audio)
        row = dict(
            id=key,
            size=10,
            bytes=10,
            status="ready",
            ext=".mp3",
            name="Test.mp3",
            hash=hashlib.sha256(audio).hexdigest(),
            proof={"pcm": "checked"},
        )
        with patch.object(music_metadata, "stage", return_value=self.root):
            with music22.database(self.ctx) as db:
                music_metadata.store(db, row)
                req = dict(id=key, name=row["name"], size=10, offset=0)
                self.assertEqual(
                    media.resume(db, dict(req, chunk="QUJD"))["verified"], 3
                )
                with self.assertRaises(ValueError):
                    media.resume(db, dict(req, chunk="QUJE"))
                row["status"] = "inspected"
                music_metadata.store(db, row)
            for span, expected, status in [
                ("bytes=-3", b"HIJ", 206),
                ("bytes=1-2", b"BC", 206),
                ("bytes=0-", audio, 206),
                ("bytes=4-1", b"", 416),
                ("bytes=2-3,4-5", b"", 416),
                ("bytes=-0", b"", 416),
            ]:
                handler = Mock(headers={"Range": span}, wfile=BytesIO())
                media.stream(handler, "/api/care-audio/" + key, Mock(root=self.root))
                handler.send_response.assert_called_once_with(status)
                self.assertEqual(handler.wfile.getvalue(), expected)
            path.write_bytes(b"1234567890")
            with self.assertRaises(ValueError), media.audio(row):
                self.fail("Changed audio was accepted")
            handler = Mock(headers={"Sec-Fetch-Site": "cross-site"})
            media.stream(handler, "/api/care-audio/" + key, Mock(root=self.root))
            handler.respond.assert_called_once()
