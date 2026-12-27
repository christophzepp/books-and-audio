"""Offline: isolated SQLite stores and media folders, no credential or network access."""

import datetime as dt
import os
import unittest
from unittest.mock import Mock, patch

import imports23_matches as matches
import imports23_review
import imports24 as runs
import imports24_held
import music22
import music_audio
import test_imports23_agent as fixture


class TestImportAutomation(unittest.TestCase):
    call = fixture.Agent.call
    setUp = fixture.Agent.setUp

    def snapshot(self):
        return self.call("imports.runs.status")

    def save(self, filters=None, **changes):
        status = self.snapshot()
        return self.call(
            "imports.runs.configure",
            revision=status["revision"],
            confirm=True,
            config=status["config"] | changes,
            filters=status["filters"] | (filters or {}),
        )

    def job(self):
        music22.tick(self.ctx)
        return self.call("imports.sources")["jobs"][0]["id"]

    def run_at(self, now):
        with music22.database(self.ctx) as db:
            return runs.tick(db, music22.Lidarr(db.config, self.ctx), self.ctx, now)

    def start(self, dry=True):
        return self.call("imports.runs.start", revision=self.snapshot()["revision"], dry=dry, confirm=True)

    def test_schedule_weekday_hourly_invalid_values_and_no_auto_without_trial(self):
        local = dt.datetime(2026, 1, 2, 23, tzinfo=dt.timezone.utc)
        now = int(local.timestamp())
        for token, expected in [
            ("weekdays", "2026-01-05 22:00"),
            ("6h", "2026-01-03 04:00"),
            ("1h", "2026-01-03 00:00"),
        ]:
            due = runs.due(dict(runs.START, every=token, enabled=True, zone="UTC"), now)
            self.assertEqual(
                dt.datetime.fromtimestamp(due, dt.timezone.utc).strftime("%Y-%m-%d %H:%M"), expected
            )
        for args in [
            dict(at="24:00"),
            dict(zone="invalid"),
            dict(keep=True),
            dict(dry=False, enabled=True),
            dict(tools=7),
            dict(link="https://user:pass@admin.local"),
            dict(filters=dict(protect=["/a/../b"])),
        ]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.save(**args)
        self.assertFalse(self.snapshot()["config"]["enabled"])
        self.assertFalse(self.snapshot()["history"])

    def test_schedule_offline_and_retention(self):
        conf = self.save(enabled=True, notify="problems", link="https://test.local", keep=1)
        self.job()
        calls = len(self.service.calls)
        self.allowed = False
        self.assertFalse(self.run_at(conf["next"]))
        self.allowed = True
        self.assertFalse(self.run_at(conf["next"] - 1))
        self.assertTrue(self.run_at(conf["next"]))
        self.assertEqual(len(self.service.calls), calls)
        snap = self.snapshot()
        first = snap["history"][0]
        self.assertEqual(first["attention"], 1)
        self.assertEqual(first["queued"], 0)
        self.assertNotIn("private", str(snap))
        self.assertIn("test.local", self.notes[-1][1])
        self.assertGreater(snap["next"], conf["next"])
        report = self.call("imports.runs.report", id=first["id"])
        self.assertEqual(report["rows"][0]["title"], self.service.row["title"])
        with self.assertRaises(ValueError):
            self.call("imports.runs.start", revision=conf["revision"], dry=True)
        other = self.start()
        self.assertEqual(other["current"]["total"], 1)
        with self.assertRaises(ValueError):
            self.save(keep=2)
        with self.assertRaises(ValueError):
            self.start()
        stopped = self.call("imports.runs.stop", id=other["current"]["id"], revision=other["revision"])
        self.assertEqual(len(stopped["history"]), 1)
        self.assertTrue(stopped["history"][0]["interrupted"])
        with self.assertRaises(ValueError):
            self.call("imports.runs.report", id=first["id"])
        cleared = self.call("imports.runs.erase", revision=stopped["revision"], id="dry", confirm=True)
        self.assertEqual(cleared["history"], [])
        self.assertFalse(self.service.bodies)

    def test_productive_schedule_requires_fresh_queue_and_reports_retries(self):
        self.save(max_retries=1, retry_delay=60, stop_on_error=True)
        job = self.job()
        with self.assertRaises(ValueError):
            self.start(False)
        with music22.database(self.ctx) as db:
            db.put("auto", True)
            db.put("tested", music_audio.digest(db.config))
            j = db.job(job)
            j["updated"] = int(dt.datetime.now().timestamp()) - 4 * 86400
            db.db.execute("UPDATE jobs SET data=? WHERE id=?", (music22.json.dumps(j), job))
        current = self.start(False)["current"]
        now = current["started"]
        with patch.object(music22, "refresh", side_effect=TimeoutError):
            self.assertTrue(self.run_at(now))
            self.assertEqual(self.snapshot()["current"]["attempt"], 1)
            self.assertFalse(self.run_at(now + 59))
        self.service.row["outputPath"] += "/changed"
        self.assertTrue(self.run_at(now + 60))
        self.assertEqual(self.snapshot()["history"][0]["failed"], 1)
        with music22.database(self.ctx) as db:
            self.assertEqual(db.job(job)["status"], "review")
        self.service.row["outputPath"] = self.service.row["outputPath"][:-8]
        self.start(False)
        self.assertTrue(self.run_at(now + 120))
        self.assertEqual(self.snapshot()["history"][0]["queued"], 1)
        with music22.database(self.ctx) as db:
            self.assertEqual(db.job(job)["status"], "new")
        self.assertFalse(self.service.bodies)

    def test_configuration_scope_masked_backup_and_invalidation(self):
        self.save(backups=1, tools=1, enabled=True)
        self.save(backups=1, tools=2)
        self.assertEqual(self.snapshot()["backups"][0]["config"]["tools"], 1)
        self.job()
        self.start()
        self.call("save", enabled=False)
        self.assertTrue(self.snapshot()["history"][0]["interrupted"])
        self.assertIsNone(self.snapshot()["current"])
        self.call("save", enabled=True)
        self.assertFalse(self.snapshot()["config"]["enabled"])
        self.call("save", url="https://lidarr-new", key="next")
        self.assertEqual(self.snapshot()["history"], [])
        self.assertEqual(self.snapshot()["config"]["tools"], 0)

    def test_filters_protect_scores_and_inventory(self):
        self.save(
            filters=dict(
                junk=["*.xyz"],
                forbidden=["sicher"],
                system=["@eaDir"],
                protect=["/ssd_downloads/incoming/release/private"],
                min_tracks=2,
                folder_score=97,
            )
        )
        (self.path.parent / "private").mkdir()
        (self.path.parent / "more.xyz").write_bytes(b"test")
        os.utime(self.path.parent / "more.xyz", (1000, 1000))
        music22.tick(self.ctx)
        snapshot = self.call("imports.queue")
        self.assertEqual(snapshot["blocked"], 1)
        job = snapshot["rows"][0]["job"]
        with music22.database(self.ctx) as db:
            plan = db.job(job)["plan"]
            self.assertTrue(plan["policy_block"])
            self.assertEqual(plan["cleaner"]["title_score"], 100)
            self.assertTrue(runs.guard(db.config, "/x/@eadir/y"))
            self.assertTrue(runs.guard(db.config, "/x/sicher1"))
            self.assertFalse(runs.guard(db.config, "/ssd_downloads/incoming/release/private-new"))
        inventory = self.call("imports.inventory", job=job)
        self.assertEqual({i["kind"] for i in inventory["items"]}, {"audio", "protected", "custom"})
        with self.assertRaises(ValueError):
            self.call("helpers.agent", id=job, ai=True)
        self.assertFalse(self.service.bodies)

    def test_choice_limits_same_album_and_explicit_skip(self):
        albums = {
            1: dict(self.service.album, id=1, albumType="album"),
            2: dict(self.service.album, id=2, albumType="album"),
        }
        tracks = [dict(self.service.track, id=k, albumId=k, duration=7000) for k in (1, 2)]
        choices = matches.choices(self.service.track, tracks, albums, 90, limit=20, per_type=1, tolerance=7)
        self.assertEqual(len(choices), 1)
        self.assertFalse(choices[0]["conflict"])
        self.assertTrue(matches.choices(self.service.track, tracks, albums, 90)[0]["conflict"])
        self.ctx["ai"].return_value = dict(ok=True, candidate_id="skip", confidence=0.99)
        item = dict(title="First", choices=choices)
        result = matches.question(self.ctx, "music.match", item, dict(confidence=80))
        self.assertEqual(result["decision"], "skip")
        self.assertIsNone(result["recommended"])
        with music22.database(self.ctx) as db:
            imports23_review.record(db, 300, "Import", item, "Vorschlag", "kein Treffer", result)
            self.assertEqual(db.get("imports23_history")[0]["state"], "Übersprungen")

    def test_legacy_record_only_after_confirmed_unchanged_signature(self):
        job = self.job()
        cfg = self.call("helpers.state")
        params = dict(revision=cfg["revision"])
        path = self.service.row["outputPath"]
        signature, size = imports24_held.signature_and_size(
            {"First.flac": [0, 0, self.path.stat().st_size]}
        )
        items = {
            path: dict(
                folder=path,
                first_held="2026-01-01",
                last_checked="2026-01-02",
                retries=1,
                signature=signature,
                bytes=size,
            )
        }
        preview = self.call("helpers.held", items=items, **params)
        self.assertEqual(len(preview["titles"]), 1)
        with self.assertRaises(ValueError):
            self.call("helpers.held", items=items, ticket="fake", confirm=True, **params)
        updated = self.call("helpers.held", items=items, ticket=preview["ticket"], confirm=True, **params)
        self.assertIn(updated["jobs"][0]["timer"]["state"], ("paused", "expired"))
        self.assertEqual(updated["jobs"][0]["timer"]["count"], 1)
        self.assertEqual(self.call("helpers.held", items=items, **params)["titles"], [])
        with music22.database(self.ctx) as db:
            self.assertEqual(db.job(job)["status"], "review")

    def test_tool_rounds_artist_history_tags_finish_no_writes(self):
        self.save(tools=4, tags=True)
        job = self.job()
        self.ctx["ai"].side_effect = [
            dict(ok=True, candidate_id="tool." + k, reason="test")
            for k in ["get_artist", "history", "tags", "finish"]
        ]
        with patch("music_evidence22.metadata", return_value=dict(title="First", duration=2)):
            result = self.call("helpers.agent", id=job, ai=True)
        self.assertTrue(result["finished"])
        self.assertEqual(len(result["rounds"]), 4)
        self.assertNotIn("proposal", result)
        last = self.ctx["ai"].call_args.args[1]
        self.assertNotIn("/ssd_downloads", str(last))
        self.assertNotIn("SAB_1", str(last))
        self.assertEqual(last["evidence"][0]["status"], "grabbed")
        self.assertEqual(last["tracks"][0]["duration"], 2)
        self.assertFalse(self.service.bodies)

    def test_tool_bound_and_tamper(self):
        self.save(tools=1)
        job = self.job()
        for key in ("tags", "delete", "history"):
            self.ctx["ai"].side_effect = [
                dict(ok=True, candidate_id="tool.history"),
                dict(ok=True, candidate_id="tool." + key),
            ]
            with self.assertRaises(ValueError):
                self.call("helpers.agent", id=job, ai=True)
        self.ctx["ai"].side_effect = [
            dict(ok=True, candidate_id="tool.history"),
            dict(ok=True, candidate_id="3"),
        ]
        self.assertEqual(self.call("helpers.agent", id=job, ai=True)["proposal"]["edition"], 5)
        self.assertFalse(self.service.bodies)

    def test_catalog_title_advisory_only(self):
        job = self.job()
        with patch("music_evidence22.metadata", return_value=dict(duration=1)):
            data = self.call("imports.resolve", job=job, artist=2, index=0)
        self.assertTrue(data["catalog_title"])
        self.assertEqual(data["title"], "First")
        with music22.database(self.ctx) as db:
            db.put("imports23_options", {"automatic": True})
            db.put("auto", True)
            db.put("tested", music_audio.digest(db.config))
            data["ai"] = dict(mode="auto", recommended="4", confidence=0.99)
            self.assertFalse(imports23_review.automatic(db, Mock(), self.ctx, db.job(job), 0, data))

    def test_importfailure_uses_audio_folder_dedup_without_opening_any_path(self):
        opts = dict(
            eventType="ImportFailure",
            downloadId="known",
            trackFiles=[dict(path="/a/cover.jpg"), dict(path="/a/01.FLAC")],
        )
        for evt in [
            dict(trackFiles=[]),
            dict(trackFiles=[dict(path="/a/scan.pdf")]),
            dict(downloadClient="other"),
            dict(trackFiles=[dict(path="/a/../x.mp3")]),
        ]:
            self.assertIn("ignored", self.call("webhook", **(opts | evt)))
        with patch("music22.time.time", return_value=9000):
            self.assertTrue(self.call("webhook", **opts)["queued"])
        opts["trackFiles"][1]["path"] = "/a/02.mp3"
        with patch("music22.time.time", return_value=12599):
            self.assertTrue(self.call("webhook", **opts)["deduped"])
        with patch("music22.time.time", return_value=12600):
            self.assertTrue(self.call("webhook", **opts)["queued"])
        self.assertFalse(self.service.calls)

    def test_custom_http_timeouts_independent(self):
        self.save(filters=dict(timeout=31, manual_timeout=64))
        with music22.database(self.ctx) as db, patch("music_lidarr.request", return_value=[]) as get:
            lidarr = music22.Lidarr(db.config, self.ctx)
            lidarr.get("artist")
            self.assertEqual(get.call_args.kwargs["read_timeout"], 31)
            lidarr.preview(self.service.row)
            self.assertEqual(get.call_args.kwargs["read_timeout"], 64)
        with self.assertRaises(ValueError):
            self.save(filters=dict(timeout=0))

    def test_web_worker_ai_second_and_importarr_are_independently_granted(self):
        import ai22
        import operations22
        import runtime22
        from test_ai22 import VALID

        ops = operations22.Operations(root=self.ctx["root"], key=operations22.Fernet.generate_key())
        ctx = self.ctx
        ctx["ai"] = lambda task, p: ai22.invoke(task, p, ctx)

        def dispatch(action, **p):
            token = ops.submit("music22", action, p)
            self.assertTrue(runtime22.execute(ops, "music22", music22, ctx))
            done = ops.poll(token)
            self.assertEqual(done["state"], "done", done)
            return done["result"]

        def enable(task):
            rev = ai22.handle("state", {}, ctx)["tasks"][task]["revision"]
            ai22.handle(
                "task",
                dict(
                    task=task,
                    target=target,
                    selection="own",
                    revision=rev,
                    grants=[target],
                    mode="hint",
                    fields=["metadata", "diagnosis"],
                ),
                ctx,
            )

        self.save(tools=2)
        job = self.job()
        with (
            patch("ai22.providers.complete", return_value=(VALID, 5, 4)) as remote,
            patch("music_evidence22.metadata", return_value=dict(title="First", duration=1)),
        ):
            pid = ai22.handle(
                "profile",
                dict(
                    name="mock",
                    provider="OpenAI",
                    url="https://example.org/v1",
                    key="testapi",
                    fields=["metadata", "diagnosis"],
                ),
                ctx,
            )["id"]
            ai22.handle("probe", dict(id=pid, model="fixture"), ctx)
            remote.reset_mock()
            rev = ai22.handle("state", {}, ctx)["profiles"][pid]["revision"]
            target = dict(profile=pid, model="fixture", revision=rev)
            ai22.handle("area", dict(area="music", target=target), ctx)
            self.assertEqual(dispatch("ai", task="music.second", id=job)["code"], "denied")
            self.assertNotIn("proposal", dispatch("helpers.agent", id=job, ai=True))
            remote.assert_not_called()
            enable("music.second")
            second = dispatch("ai", task="music.second", id=job)
            self.assertTrue(second["ok"], second)
            self.assertNotIn("proposal", dispatch("helpers.agent", id=job, ai=True))
            self.assertEqual(remote.call_count, 1)
            enable("music.importarr")
            remote.side_effect = [(VALID.replace("c1", "c3"), 7, 6), (VALID, 8, 7)]
            analysis = dispatch("helpers.agent", id=job, ai=True)
            self.assertEqual(analysis["rounds"][0]["tool"], "history")
            self.assertIn("proposal", analysis)
            for prompt in [args.args[4] for args in remote.call_args_list]:
                self.assertNotIn("/ssd_downloads", prompt)
                self.assertNotIn("SAB_1", prompt)
            ai22.handle(
                "profile",
                dict(id=pid, name="mock", provider="OpenAI", url="https://example.org/v1", key="rotate"),
                ctx,
            )
            self.assertEqual(dispatch("ai", task="music.second", id=job)["code"], "denied")
            self.assertNotIn("proposal", dispatch("helpers.agent", id=job, ai=True))
            self.assertEqual(remote.call_count, 3)
            self.assertFalse(self.service.bodies)

    def test_decisions_persist_across_review_pages_and_follow_only_verified_submissions(self):
        job = self.job()
        answer = dict(decision="apply", submitted=job)
        with music22.database(self.ctx) as db:
            for i in range(201):
                imports23_review.record(
                    db, 200 + i, "Import", dict(title=str(i)), "Übermittelt", "ok", answer
                )
        page = self.call("imports.decisions", page=5)
        self.assertEqual(page["total"], 201)
        self.assertEqual(page["rows"][0]["title"], "0")
        self.assertIn("ausstehend", page["rows"][0]["state"])
        with music22.database(self.ctx) as db:
            api = Mock()
            api.verify.return_value = True
            music22.reconcile(db, api, self.ctx, dict(db.job(job), command=1), 1000)
        self.assertEqual(self.call("imports.decisions")["rows"][0]["state"], "Durch Lidarr bestätigt")

    def test_cli_pipeline_resolve_and_reconcile_offline(self):
        import contextlib
        import io
        import json

        import imports24_cli

        self.job()
        root = self.ctx["root"]
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(imports24_cli.main(["resolve"], self.call), 0)
            self.assertEqual(json.loads(out.getvalue())["classification"], "mapping")
        self.assertEqual(imports24_cli.main(["pipeline", "--target", "Test", "--quiet"], self.call), 0)
        current = self.snapshot()["current"]
        self.assertTrue(current["dry"])
        self.assertEqual(current["total"], 1)

        def fake(action, **p):
            return dict(revision="r", finished=1, total=1, items=[dict(title="Song")])

        dest = root / "report.json"
        with contextlib.redirect_stderr(io.StringIO()):
            args = ["reconcile", "--json", str(dest)]
            self.assertEqual(imports24_cli.main(args, fake), 0)
            self.assertEqual(imports24_cli.main(args, fake), 1)
        self.assertEqual(json.loads(dest.read_text()), [dict(title="Song")])
        self.assertEqual(os.stat(dest).st_mode & 0o777, 0o600)
        self.assertFalse(self.service.bodies)
