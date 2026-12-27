"""Offline bridge tests. No real webhook, notification or catalogue used."""

import json
import os
import unittest
from unittest.mock import Mock, mock_open, patch

import imports23_matches as matches
import imports25
import imports25_ai
import imports25_cli as cli
import imports25_clients as clients
import imports25_mapper as mapper
import imports25_results as results
import imports25_review
import music22
import test_imports25 as fixture
from music_audio import Review


class Results(unittest.TestCase):
    setUp = fixture.TestMaintenance.setUp
    save = fixture.TestMaintenance.save
    call = fixture.TestMaintenance.call
    queue = fixture.TestMaintenance.queue

    def test_analysis_is_not_a_receipt_and_sends_once(self):
        self.save(notify_all=True)
        job = self.queue()
        info = dict(
            proposal={"ticket": "TOKEN"},
            classification="mapping",
            suggestion="Example",
            advice="/private/raw path",
            rounds=[dict(tool="get_artist", reason="TOKEN"), dict(tool="never")],
            count=2,
        )
        with patch("imports25_results.time.time", return_value=100):
            for _ in range(2):
                results.analysis(self.db, self.ctx, job, info)
        saved = self.call("results")
        self.assertEqual(saved["total"], 1)
        row = saved["rows"][0]
        self.assertNotIn("TOKEN", json.dumps(saved))
        self.assertNotIn("/private", json.dumps(saved))
        self.assertEqual(
            row["tools"], ["manualimport_get", "get_artist", "get_album", "update_manual_import"]
        )
        self.assertFalse(row["verified"])
        self.ctx["notify"].assert_called_once()
        self.assertNotIn("Example", self.ctx["notify"].call_args.args[1])
        self.db.save(job, "verified", "ok")
        self.assertTrue(self.call("results")["rows"][0]["verified"])
        self.db.config["url"] = "http://another.example"
        self.assertEqual(self.call("results")["total"], 0)

    def test_delivery_off_and_error_isolated(self):
        results.emit(self.db, self.ctx, kind="Import", outcome="Prüfung", at=1)
        self.ctx["notify"].assert_not_called()
        self.save(notify_all=True)
        self.ctx["notify"].side_effect = RuntimeError("TOKEN")
        with self.assertLogs("imports25_results", level="WARNING") as logged:
            results.emit(self.db, self.ctx, kind="Import", outcome="Prüfung", at=2)
        self.assertNotIn("TOKEN", str(logged.output))
        self.assertEqual(self.call("results")["total"], 2)
        call = Mock(return_value=self.call("results"))
        self.assertEqual(cli.main(["report", "-q"], call), 0)
        call.assert_called_once_with("imports.care.results")

    def test_mapper_archives_private_files_only_after_confirm(self):
        data = dict(
            rows=[dict(folder="A", state="done", beets=dict(state="corrections", count=2))],
            active=False,
            revision="abc",
            scope=mapper.signature(self.db),
        )
        self.db.put(mapper.RUN, data)
        for args in [dict(revision="wrong", confirm=True), dict(revision="abc")]:
            with self.assertRaises(Review):
                self.call("mapper.archive", **args)
        saved = self.call("mapper.archive", revision="abc", confirm=True)
        home = music22.STAGE / saved["folder"]
        self.assertEqual((home.stat().st_mode & 0o077), 0)
        self.assertIn("corrections | A | 2", (home / "beets.log").read_text())
        self.assertIn("done | A", (home / "beets_lidarr_cleanup.log").read_text())
        self.assertEqual((home / "beets.log").stat().st_mode & 0o077, 0)

    def test_webhook_reuses_native_route_and_requires_private_key(self):
        import admin_web

        directory = self.root / "admin"
        (directory / "web-auth").mkdir(parents=True)
        (directory / "web-auth" / "credentials.json").write_text("{}")
        key = self.root / "key"
        key.write_text("A" * 45)
        key.chmod(0o644)
        with (
            patch.dict(
                os.environ,
                dict(
                    ADMIN_STATE_DIR=str(directory),
                    MUSIC_WEBHOOK_KEY_FILE=str(key),
                    BA22_ROOT=str(self.root),
                ),
                clear=True,
            ),
            patch("http.server.ThreadingHTTPServer") as server,
            patch.object(admin_web, "Auth"),
            patch.object(cli, "Operations") as ops,
        ):
            with self.assertRaises(ValueError):
                cli.serve(cli.arguments(["serve"]))
            server.assert_not_called()
            key.chmod(0o600)
            self.assertEqual(cli.main(["webhook", "--port", "9457"]), 0)
            server.assert_called_once_with(("127.0.0.1", 9457), admin_web.AdminHandler)
            entry = server.return_value.__enter__.return_value
            self.assertIs(entry.webhook_only25, True)
            self.assertIs(entry.operations, ops.return_value)
            entry.serve_forever.assert_called_once()

    def test_untrusted_mounts_blocked(self):
        text = "1 2 3 / /music-tag-roots/A ro\n1 2 3 / /music-tag-roots/A/disc rw\n1 2 3 / /music-tag-roots/B ro\n1 2 3 / /music-tag-roots/C rw"
        with patch("builtins.open", mock_open(read_data=text)):
            self.assertEqual(imports25_review.roots(), ["B"])

    def test_post_category_without_seed_release(self):
        profile = dict(
            kind="transmission",
            prefix="/suite",
            category="music",
            secret="sealed",
            url="http://client",
            user="sample",
        )
        self.db.put("clients", {"Transmission": profile})
        cfg = dict(
            imports25.SETTINGS,
            clients={"Transmission": dict(enabled=True, folder="/in/watched", post="Done")},
        )
        raw = dict(
            id="x", path="/suite/one", category="one,doNe", name="xyz", complete=True, state="paused"
        )
        with patch.object(clients, "inspect", return_value=[raw]):
            paths, rows, _ = clients.collect(self.db, self.ctx, cfg, [], 10)
            self.assertEqual(paths, ["/in/watched/one"])
            self.assertEqual(rows[0]["action"], "hold")
            self.assertIn("nach Import", rows[0]["reason"])
            raw.update(category="other")
            self.assertEqual(clients.collect(self.db, self.ctx, cfg, [], 10)[1], [])

    def test_full_candidate_set_is_not_truncated(self):
        choices = [
            dict(id=str(n), score=90, title="Track", existing=False, conflict=False) for n in range(259)
        ]
        item = dict(title="Song", choices=choices, complete_set=True)
        seen = []

        def ask(task, payload):
            ids = [r["id"] for r in payload["candidates"] if r["id"] != "skip"]
            seen.extend(ids)
            return dict(ok=True, candidate_id="258" if "258" in ids else "skip", confidence=1, mode="auto")

        self.ctx["ai"] = ask
        result = matches.question(self.ctx, "music.match", item, dict(confidence=80))
        self.assertEqual(result["recommended"], "258")
        self.assertEqual(seen, [r["id"] for r in choices])
        choices.append(choices[-1])
        with self.assertRaises(Review):
            matches.question(self.ctx, "music.match", item, dict(confidence=80))

    def test_gap_candidates_recomputed_and_stale_blocked(self):
        self.save(full_list=True)
        albums = {1: dict(id=1, title="album", artistId=2), 2: dict(id=2, title="other", artistId=2)}
        tracks = [
            dict(
                artistId=2,
                id=n,
                title="Track",
                albumId=1 if n == 1 else 2,
                hasFile=n != 1,
                trackFileId=None if n == 1 else n,
                duration=11000,
            )
            for n in range(1, 63)
        ]
        item = matches.artist_gaps(2, albums, tracks, [(1, 1)], 90, 0)[0][0]
        self.assertEqual(len(item["choices"]), 5)
        with patch.object(matches, "catalog", return_value=(albums, tracks)):
            rebuilt = imports25_ai.full_gap(self.db, self.api, self.ctx, item)
            self.assertEqual(len(rebuilt["choices"]), 61)
            tracks[0]["hasFile"] = True
            with self.assertRaises(Review):
                imports25_ai.full_gap(self.db, self.api, self.ctx, item)
