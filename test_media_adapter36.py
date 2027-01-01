"""Simulate the native single-phase APIs, never import or start installed services."""
import copy
from contextlib import nullcontext
import datetime as dt
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import media_adapter36 as adapter
from media_plan36 import preset

PHASES = [
    ("ta_metadata", "ta", "check_reindex", 90, False),
    ("ta_thumbnails", "ta", "thumbnail_check", 60, False),
    ("tdarr_video", "tdarr", "video", 60, False),
    ("sonarr_files", "arr", "sonarr", 30, False),
    ("sportarr_files", "sportarr", "sportarr", 30, False),
    ("radarr_files", "arr", "radarr", 30, False),
    ("whisparr_files", "arr", "whisparr", 30, False),
    ("whisparr-v3_files", "arr", "whisparr-v3", 30, False),
    ("lidarr_files", "folder_scan", "lidarr", 30, False),
    ("jellyfin_library", "jf", "RefreshLibrary", 90, False),
    ("bazarr_health", "bazarr_health", "check_health", 15, False),
    ("bazarr_movies", "bazarr", "movies", 30, False),
    ("bazarr_series", "bazarr", "series", 30, False),
    ("bazarr_missing_movies", "bazarr_missing", "movies", 30, False),
    ("bazarr_missing_series", "bazarr_missing", "series", 30, False),
    ("bazarr_upgrades", "bazarr_upgrade", "both", 30, False),
    ("jellyfin_intros", "jf", "IntroSkipperDetectSegmentsTask", 45, True),
    ("jellyfin_chapters", "jf", "RefreshChapterImages", 45, True),
    ("jellyfin_trickplay", "jf", "RefreshTrickplayImages", 90, True),
    ("jellyfin_segments", "jf", "TaskExtractMediaSegments", 90, False),
    ("readarr_files", "folder_scan", "readarr", 30, False),
    ("bookorbit_audiobooks", "book", 1, 30, False),
    ("bookorbit_books", "book", 2, 30, False),
    ("bookshelf_files", "folder_scan", "bookshelf", 30, False),
    ("chaptarr_files", "folder_scan", "chaptarr", 90, False),
]


class JellyfinError(Exception):
    cancellation_confirmed = True
    may_be_running = False


class BazarrError(Exception):
    reason = "providers_throttled"
    may_be_running = False


class Adapter(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.journal = self.root / "books-media36.json"
        files = patch.multiple(adapter, LOCK=self.root / "lock", TDARR=self.root / "tdarr.json")
        files.start()
        self.addCleanup(files.stop)
        self.date = dt.date(2026, 12, 28)
        self.plan = preset()
        self.tasks = {t["id"]: t for t in self.plan["tasks"]}
        clock = patch.object(adapter.time, "time", return_value=self.at("22:01"))
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.cfg = dict(enabled=True, max_files=2, max_source_bytes=45 * 2**30, cache_limit_bytes=150 * 2**30,
                        free_reserve_bytes=200 * 2**30, minimum_age_seconds=86400, minimum_saving_ratio=.15)
        adapter.commit(adapter.TDARR, self.cfg)
        self.native = Mock()
        self.native.window = dict(dispatch_end=self.at("03:15"), finish=self.at("03:30"),
                                  tdarr_encoder_end=self.at("23:50"), tdarr_admission_end=self.at("23:15"))
        self.native.record = {"phases": []}
        self.native.preference.check.return_value = False
        self.native.run_ta.side_effect = lambda name, end: self.native.receipt(dict(
            state="SUCCESS", reason="COMPLETED", task_name=name, task_id="native-id", workers=1,
            own_active=0, own_reserved=0, own_scheduled=0, reindex_queued=0, reindex_active_markers=0))
        self.native.run_sportarr.side_effect = lambda end: self.native.receipt(
            dict(state="Completed", task_id=5, may_be_running=False))
        self.native.run_book.side_effect = lambda value, end: self.native.receipt(
            dict(status="completed", job_id=3, library_id=value))
        self.finished = dict(state="completed", may_be_running=False)
        self.native.run_folder_scan.return_value = self.finished
        self.native.run_arr.return_value = self.finished
        self.native.run_bazarr.return_value = self.finished
        self.host = Mock()
        self.host.night.return_value = str(self.date)
        self.host.evening_slot.return_value = True
        self.host.last_backup.return_value = True
        self.host.phase.return_value = dict(status="completed", open_jobs=0)
        self.host.inspect_engine.return_value = dict(open_jobs=0, phases=[dict(phase=k) for k in ("evening", "tail")])
        initial_window = self.native.window.copy()
        def fresh_chain():
            # Each invocation gets its own deadlines and checkpoint closure.
            self.native.window = initial_window.copy()
            self.native.checkpoint = Mock()
            self.native.record = {"phases": []}
            return self.native
        self.runner = SimpleNamespace(
            PHASES=copy.deepcopy(PHASES), STATE=self.root, STOP=False, maintenance_busy=Mock(return_value=False),
            janitorr_state_change_lock=Mock(side_effect=lambda timeout: nullcontext()), neutarr_night=self.host,
            Chain=Mock(side_effect=fresh_chain), autopulse_observation=Mock(), Blocked=ValueError,
            run_tdarr=Mock(return_value=dict(status="completed", idle=True, may_be_running=False)),
            run_task=Mock(side_effect=lambda key, **kw: dict(self.finished, key=key, task_id="native-id",
                                                             terminal_status="Completed")),
            epoch=Mock(), JellyfinRunError=JellyfinError,
            BazarrRunError=BazarrError, bazarr_upgrade_finished_incompletely=Mock(return_value=False),
        )

    def at(self, text):
        return adapter.clock(self.date, text)

    def req(self, name):
        task = self.tasks[name]
        template = copy.deepcopy({k: task[k] for k in ("kind", "target", "action", "params", "resources")})
        return dict(id=adapter.digest([name, 1]), task=name, night=str(self.date), template=template,
                    deadline=self.at(task["params"]["finish_by"]), minutes=task["duration"],
                    after_backup=task["after_backup"], backup_ok=str(self.date) if task["after_backup"] else "")

    def prerequisites(self, name, **extra):
        previous = {adapter.digest([parent]): dict(task=parent, state="done", **extra)
                    for parent in self.tasks[name]["deps"]}
        adapter.commit(self.journal, {"night": str(self.date), "jobs": previous})

    def call(self, request, state):
        result = adapter.answer(request, self.runner, self.plan)
        self.assertEqual(result, dict(id=request["id"], state=state), request["task"])

    def test_existing_one_hour_library_request_keeps_its_limit(self):
        self.prerequisites("jellyfin_library")
        request = self.req("jellyfin_library")
        request["minutes"] = 60
        self.call(request, "done")
        self.assertEqual(self.runner.run_task.call_args.kwargs["deadline"], self.at("23:01"))

    def test_complete_ordered_plan_calls_only_individual_methods(self):
        self.clock.return_value = self.at("19:45")
        self.call(self.req("neutarr_evening"), "done")
        self.clock.return_value = self.at("22:01")
        self.call(self.req("neutarr_handoff"), "done")
        for name, *_ in PHASES:
            if name == "chaptarr_files":
                self.clock.return_value = self.at("01:45")
            self.call(self.req(name), "done")
        self.call(self.req("neutarr_tail"), "done")
        self.assertEqual(self.host.phase.call_count, 2)
        self.assertEqual(self.runner.autopulse_observation.call_count, 1)
        self.assertEqual(self.runner.run_task.call_count, 5)
        self.assertEqual(self.native.run_arr.call_count, 4)
        self.assertEqual(self.native.run_folder_scan.call_count, 4)
        self.assertEqual(self.native.run_bazarr.call_count, 6)
        self.assertEqual(self.native.run_book.call_count, 2)
        self.native.execute.assert_not_called()
        self.native.save.assert_not_called()
        self.assertFalse((self.root / "active.json").exists())
        self.assertEqual(len(adapter.read(self.journal)["jobs"]), 28)
        self.assertEqual(self.journal.stat().st_mode & 0o777, 0o600)

    def test_rejects_fields_templates_and_weakened_native_limits(self):
        for key, value in (("id_extra", "fake"), ("after_backup", 1), ("night", "2026-12-27"),
                           ("minutes", 61), ("minutes", True), ("deadline", float("nan"))):
            self.call(dict(self.req("tdarr_video"), **{key: value}), "failed")
        for key, value in (("max_files", 4), ("max_source_gib", 51), ("encoder_end", "23:55"),
                           ("finish_by", "00:05"), ("playback", False), ("unknown_busy", 1),
                           ("latest_dispatch", "23:16"), ("poll_seconds", 6), ("argv", "private")):
            req = self.req("tdarr_video")
            req["template"]["params"][key] = value
            self.call(req, "failed")
        req = self.req("tdarr_video")
        req["template"]["resources"].remove("gpu")
        self.call(req, "failed")
        self.assertFalse(self.journal.exists())
        self.runner.Chain.assert_not_called()
        with self.assertRaises(ValueError):
            adapter.unique([("task", "a"), ("task", "b")])

    def test_completed_job_replay_is_idempotent_and_prior_active_state_blocks(self):
        req = self.req("neutarr_handoff")
        adapter.commit(self.root / "active.json", dict(status="blocked_inflight"))
        self.call(req, "unknown")
        self.host.before_main.assert_not_called()
        (self.root / "active.json").unlink()
        self.call(req, "done")
        self.call(req, "done")
        self.call(dict(req, id="a" * 64), "unknown")
        self.host.before_main.assert_called_once()

    def test_native_flock_and_maintenance_must_be_clear(self):
        req = self.req("neutarr_handoff")
        with adapter.locked():
            self.call(req, "unknown")
        self.runner.maintenance_busy.return_value = True
        self.call(req, "unknown")
        self.host.before_main.assert_not_called()

    def test_lost_receipt_blocks_replay_and_new_night(self):
        self.prerequisites("ta_metadata")
        req = self.req("ta_metadata")
        def lost(*args):
            self.native.receipt(dict(state="publish_intent", task_id="original", may_be_running=True))
            raise RuntimeError("sensitive exception must remain private")
        self.native.run_ta.side_effect = lost
        self.call(req, "unknown")
        self.call(req, "unknown")
        self.call(self.req("ta_thumbnails"), "unknown")
        self.assertEqual(self.native.run_ta.call_count, 1)
        self.assertNotIn("sensitive", self.journal.read_text())
        self.date += dt.timedelta(days=1)
        self.clock.return_value = self.at("22:01")
        self.call(self.req("neutarr_handoff"), "unknown")
        self.host.before_main.assert_not_called()

    def test_missed_tdarr_can_only_defer_after_native_idle(self):
        self.prerequisites("tdarr_video")
        self.clock.return_value = self.at("00:20")
        req = self.req("tdarr_video")
        req["deadline"] = self.clock() + 120
        self.runner.run_tdarr.return_value = dict(status="deferred", idle=True, may_be_running=False)
        self.call(req, "deferred")
        opts = self.runner.run_tdarr.call_args.kwargs
        self.assertEqual(opts["admission_deadline"], 0)
        self.assertLess(opts["deadline"], self.clock())
        opts["checkpoint"]()
        for state, idle in (("deferred", False), ("completed", True), ("unknown", False)):
            self.prerequisites("tdarr_video")
            self.runner.run_tdarr.return_value = dict(status=state, idle=idle, may_be_running=False)
            self.call(req, "unknown")
        self.assertEqual(self.runner.run_tdarr.call_count, 4)

    def test_late_jobs_skip_without_native_start_or_autopulse(self):
        for name, stamp in (("ta_metadata", "02:15"), ("jellyfin_library", "03:10"),
                            ("bazarr_health", "02:45"), ("chaptarr_files", "02:00")):
            self.prerequisites(name)
            self.clock.return_value = self.at(stamp)
            req = self.req(name)
            req["deadline"] = self.clock() + 120
            self.call(req, "deferred")
        self.runner.Chain.assert_not_called()
        self.runner.autopulse_observation.assert_not_called()

    def test_tdarr_tighter_limits_and_native_controller_agreement(self):
        self.prerequisites("tdarr_video")
        self.clock.return_value = self.at("23:01")
        req = self.req("tdarr_video")
        req["template"]["params"].update(max_files=2, max_source_gib=45, latest_dispatch="23:09",
                                          encoder_end="23:45", poll_seconds=3, finalization_minutes=12)
        self.call(req, "done")
        opts = self.runner.run_tdarr.call_args.kwargs
        self.assertEqual(opts["admission_deadline"], self.at("23:09"))
        self.assertEqual(opts["encoder_deadline"], self.at("23:45"))
        self.assertEqual(opts["deadline"], self.at("00:00"))
        self.assertEqual(opts["poll_interval"], 3)
        self.prerequisites("tdarr_video")
        req["template"]["params"]["max_files"] = 1
        self.call(req, "unknown")
        self.runner.run_tdarr.assert_called_once()

    def test_tdarr_integer_template_edges_and_locked_margin(self):
        bounds = dict(max_files=(1, 3), max_source_gib=(1, 50), cache_limit_gib=(11, 150),
                      min_free_gib=(200, 100000), min_age_hours=(24, 87600),
                      min_saving_percent=(15, 99), finalization_minutes=(10, 59))
        for key, (low, high) in bounds.items():
            for value in (low, high, low - 1, high + 1, True, float(low), str(low), None):
                with self.subTest(key=key, value=value):
                    req = self.req("tdarr_video")
                    req["template"]["params"][key] = value
                    if type(value) is int and value in (low, high):
                        adapter.validate(req, self.plan, self.clock())
                    else:
                        self.call(req, "failed")
        req = self.req("tdarr_video")
        req["template"]["params"]["cache_margin_gib"] = 9
        self.call(req, "failed")
        self.assertFalse(self.journal.exists())
        self.runner.Chain.assert_not_called()

    def test_tdarr_controller_rejects_ambiguous_types_missing_or_invalid_thresholds(self):
        params = self.tasks["tdarr_video"]["params"]
        gib = 2**30
        invalid = dict(enabled=[1, False], max_files=[True, 1.0, 0, 4],
                       max_source_bytes=[True, 0, 1.5, 50 * gib + 1],
                       cache_limit_bytes=[float(150 * gib), 150 * gib - 1, 150 * gib + 1],
                       free_reserve_bytes=[float(200 * gib), 200 * gib - 1, 200 * gib + 1],
                       minimum_age_seconds=[86400.0, 86399, float("inf")],
                       minimum_saving_ratio=[True, .149999999, 1.0, float("inf"), float("nan")])
        for key, values in invalid.items():
            without = {k: v for k, v in self.cfg.items() if k != key}
            for config in [without, *(dict(self.cfg, **{key: v}) for v in [None, "1", *values])]:
                with self.subTest(key=key, value=config.get(key, "missing")):
                    with patch.object(adapter, "read", return_value=config), self.assertRaises(ValueError):
                        adapter.tdarr_policy(params)
        adapter.TDARR.chmod(0o644)
        with self.assertRaises(ValueError):
            adapter.tdarr_policy(params)

    def test_tdarr_controller_at_limits_can_run_without_rounding(self):
        req = self.req("tdarr_video")
        req["template"]["params"].update(min_age_hours=87600, min_saving_percent=99)
        adapter.commit(adapter.TDARR, dict(self.cfg, max_files=3, max_source_bytes=50 * 2**30,
                                           minimum_age_seconds=87600 * 3600, minimum_saving_ratio=.99))
        self.prerequisites("tdarr_video")
        self.call(req, "done")
        self.runner.run_tdarr.assert_called_once()

    def test_tdarr_stricter_draft_and_native_veto_prevent_dispatch(self):
        for changes, host in (
            ({"cache_limit_gib": 149}, {}), ({"min_free_gib": 201}, {}),
            ({"cache_limit_gib": 149}, {"cache_limit_bytes": 149 * 2**30}),
            ({"min_free_gib": 201}, {"free_reserve_bytes": 201 * 2**30}),
            ({"min_age_hours": 25}, {"minimum_age_seconds": 25 * 3600 - 1}),
            ({"min_saving_percent": 20}, {"minimum_saving_ratio": .1999999999}),
            ({"max_source_gib": 45}, {"max_source_bytes": 45 * 2**30 + 1}),
            ({}, {"enabled": False}), ({}, {"max_files": True}),
        ):
            with self.subTest(changes=changes, host=host):
                adapter.commit(adapter.TDARR, dict(self.cfg, **host))
                req = self.req("tdarr_video")
                req["template"]["params"].update(changes)
                self.prerequisites("tdarr_video")
                self.call(req, "unknown")
                self.runner.run_tdarr.assert_not_called()

    def test_safe_and_unverified_folder_deferral(self):
        req = self.req("lidarr_files")
        for attempted, expected in ((True, "unknown"), (False, "deferred")):
            self.prerequisites("lidarr_files")
            self.native.run_folder_scan.return_value = dict(state="deferred_lidarr_external_search",
                stage="lidarr_rescan", command_id=None, may_be_running=False,
                submission_intent=False, dispatch_attempted=attempted)
            self.call(req, expected)
        self.prerequisites("lidarr_files")
        self.native.run_folder_scan.return_value = dict(state="deferred_new_reason", may_be_running=False)
        self.call(req, "unknown")

    def test_readarr_prior_runtime_is_not_an_authorization_or_a_success(self):
        task = dict(id=19, interval=1440, previous_seconds=50037.2)
        proof = dict(state="deferred_readarr_previous_runtime", native_task=task,
                     scan_success_verified=False, may_be_running=False)
        for duration in (50037.2, 1800, 1799):
            self.prerequisites("readarr_files")
            self.native.run_folder_scan.return_value = dict(proof, native_task=dict(task, previous_seconds=duration))
            self.call(self.req("readarr_files"), "deferred")
        # A verified no-dispatch allows the next job, never a repeated Readarr POST.
        self.call(self.req("readarr_files"), "deferred")
        self.assertEqual(self.native.run_folder_scan.call_count, 3)
        self.call(self.req("bookorbit_audiobooks"), "done")
        for name in ("lidarr_files", "bookshelf_files", "chaptarr_files"):
            self.prerequisites(name)
            self.call(self.req(name), "unknown")
        for change in (dict(command_id=42), dict(scan_success_verified=True),
                       dict(stage="lidarr_rescan"), dict(may_be_running=True),
                       dict(dispatch_attempted=True), dict(submission_intent=True),
                       dict(status="blocked"), dict(native_task=None),
                       dict(native_task=dict(task, interval=1)), dict(native_task=dict(task, id=True)),
                       dict(native_task=dict(task, previous_seconds=float("inf"))),
                       dict(native_task=dict(task, previous_seconds=-1)),
                       dict(native_task=dict(task, previous_seconds=True))):
            with self.subTest(change=change):
                self.prerequisites("readarr_files")
                self.native.run_folder_scan.return_value = dict(proof, **change)
                self.call(self.req("readarr_files"), "unknown")
        # A conflicting callback from the same invocation overrides a later summary.
        def dispatched(*args):
            self.native.receipt(dict(state="started", command_id=42, may_be_running=True))
            return proof
        self.prerequisites("readarr_files")
        self.native.run_folder_scan.side_effect = dispatched
        self.call(self.req("readarr_files"), "unknown")

    def test_readarr_native_deferral_never_masks_an_attempt(self):
        state = "deferred_native_scheduled"
        proof = dict(state=state, may_be_running=False)
        for change, expected in (({}, "deferred"), (dict(command_id=42), "unknown"),
                                 (dict(state="deferred_book_pilot"), "unknown"),
                                 (dict(reason="deadline_no_safe_cancel"), "unknown"),
                                 (dict(status="failed"), "unknown")):
            self.prerequisites("readarr_files")
            self.native.run_folder_scan.return_value = dict(proof, **change)
            self.call(self.req("readarr_files"), expected)
        for earlier in (dict(may_be_running=True), dict(submission_intent=True), dict(command_id=42)):
            self.prerequisites("readarr_files")
            def deferred(*args):
                self.native.receipt(earlier)
                return proof
            self.native.run_folder_scan.side_effect = deferred
            self.call(self.req("readarr_files"), "unknown")

    def test_readarr_blocked_then_failed_cannot_be_relabelled(self):
        self.prerequisites("readarr_files")
        self.native.run_folder_scan.return_value = dict(
            state="blocked", command_id=42, reason="deadline_no_safe_cancel", may_be_running=True)
        self.call(self.req("readarr_files"), "unknown")
        self.native.run_folder_scan.return_value = dict(
            state="failed", command_id=42, may_be_running=False, scan_success_verified=False)
        self.call(self.req("readarr_files"), "unknown")
        self.native.run_folder_scan.assert_called_once()
        self.call(self.req("bookorbit_audiobooks"), "unknown")
        self.native.run_book.assert_not_called()
        for change in (dict(state="failed"), dict(state="completed", status="failed"),
                       dict(state="completed", reason="deadline_no_safe_cancel"),
                       dict(state="completed", scan_success_verified=False)):
            self.prerequisites("readarr_files")
            self.native.run_folder_scan.return_value = dict(command_id=42, may_be_running=False, **change)
            self.call(self.req("readarr_files"), "unknown")

    def test_throttled_providers_suppress_upgrade(self):
        self.prerequisites("bazarr_missing_movies")
        self.native.run_bazarr.side_effect = [BazarrError(), self.finished]
        self.call(self.req("bazarr_missing_movies"), "deferred")
        self.call(self.req("bazarr_missing_series"), "done")
        self.call(self.req("bazarr_upgrades"), "deferred")
        self.assertEqual(self.native.run_bazarr.call_count, 2)

    def test_jellyfin_playback_and_cancellation(self):
        self.prerequisites("jellyfin_intros")
        self.native.preference.check.side_effect = [True, False]
        self.runner.run_task.side_effect = JellyfinError()
        req = self.req("jellyfin_intros")
        req["template"]["params"].update(min_publish_seconds=75, poll_seconds=2)
        with patch.object(adapter.time, "sleep") as wait:
            self.call(req, "deferred")
            wait.assert_called_once()
        opts = self.runner.run_task.call_args.kwargs
        self.assertEqual((opts["minimum_start_seconds"], opts["poll_interval"]), (75, 2))
        self.prerequisites("jellyfin_intros")
        self.native.preference.check.side_effect = None
        err = JellyfinError()
        err.may_be_running = True
        self.runner.run_task.side_effect = err
        self.call(req, "unknown")

    def test_jellyfin_playback_race_uses_native_checkpoint_and_idle_proof(self):
        # Playback starts after the wait. Only the native adapter can tell
        # whether a POST was sent, including after a saved submission intent.
        for name in ("jellyfin_intros", "jellyfin_chapters", "jellyfin_trickplay"):
            with self.subTest(name=name):
                self.prerequisites(name)
                req = self.req(name)
                key = req["template"]["params"]["task"]
                err = JellyfinError()
                err.reason = "playback_preferred"
                err.cancellation_confirmed = False
                proof = dict(state="deferred_playback", key=key, task_id="native-id",
                             task_state="Idle", submitted=False, may_be_running=False,
                             mode=None, stop_reason=err.reason)
                preflight = Mock()
                self.runner.Chain.side_effect = None
                self.runner.Chain.return_value = self.native
                self.native.checkpoint = preflight
                self.native.jf_checkpoint = Mock(side_effect=err)
                self.native.safely_deferred = Mock(
                    side_effect=lambda exc, task: self.native.phase.get("receipt") == proof)

                def race(task, *, checkpoint, on_receipt, **kwargs):
                    on_receipt(dict(state="submission_intent", may_be_running=True))
                    try:
                        checkpoint()
                    except JellyfinError:
                        on_receipt(proof)
                        raise

                self.runner.run_task.side_effect = race
                self.call(req, "deferred")
                preflight.assert_called_once_with(False)
                self.native.jf_checkpoint.assert_called_once_with(True)
                self.native.safely_deferred.assert_called_once_with(err, key)
                job = adapter.read(self.journal)["jobs"][req["id"]]
                self.assertEqual((job["state"], job["proof"]), ("deferred", adapter.digest(proof)))

    def test_jellyfin_uncertain_or_unverified_stop_blocks_replay(self):
        for name, reason, running, verified in (
                ("jellyfin_intros", "playback_preferred", True, True),
                ("jellyfin_intros", "playback_preferred", None, True),
                ("jellyfin_intros", "playback_preferred", False, False),
                ("jellyfin_intros", "playback_unavailable", False, 1),
                ("jellyfin_intros", "maintenance_running", False, False),
                ("jellyfin_intros", "operator_stop", False, False),
                ("jellyfin_segments", "playback_preferred", False, True)):
            with self.subTest(name=name, reason=reason, running=running, verified=verified):
                self.prerequisites(name)
                req = self.req(name)
                err = JellyfinError()
                err.reason = reason
                err.cancellation_confirmed = False
                err.may_be_running = running
                self.native.safely_deferred = Mock(return_value=verified)
                self.runner.run_task = Mock(side_effect=err)
                self.call(req, "unknown")
                self.call(req, "unknown")
                self.runner.run_task.assert_called_once()
                self.assertEqual(adapter.read(self.journal)["jobs"][req["id"]]["state"], "unknown")

    def test_explicit_bookorbit_library_and_no_duplicate_scan(self):
        self.prerequisites("bookorbit_audiobooks")
        req = self.req("bookorbit_audiobooks")
        for value in (0, True, "1", -1):
            req["template"]["params"]["library_id"] = value
            self.call(req, "failed")
        req["template"]["params"]["library_id"] = 7
        self.call(req, "done")
        self.assertEqual(self.native.run_book.call_args.args[0], 7)
        again = self.req("bookorbit_books")
        again["template"]["params"]["library_id"] = 7
        self.call(again, "unknown")
        self.native.run_book.assert_called_once()

    def test_conflicting_native_evidence_is_never_completion(self):
        self.prerequisites("bookorbit_audiobooks")
        self.native.run_book.side_effect = lambda value, end: self.native.receipt(
            dict(status="completed", job_id=10, library_id=value + 1))
        self.call(self.req("bookorbit_audiobooks"), "unknown")
        self.prerequisites("jellyfin_segments")
        self.runner.run_task.side_effect = lambda key, **kw: dict(
            self.finished, key=key, task_id="native-id", terminal_status="Failed")
        self.call(self.req("jellyfin_segments"), "unknown")
        self.prerequisites("neutarr_tail", backup_at_end=True)
        self.clock.return_value = self.at("01:50")
        self.host.phase.return_value = dict(state="already_finished", open_jobs=0)
        self.host.inspect_engine.return_value = dict(open_jobs=0, phases=[dict(phase="tail", status="failed")])
        self.call(self.req("neutarr_tail"), "unknown")

    def test_native_ledger_reports_an_end_reason_not_the_word_completed(self):
        self.clock.return_value=self.at("20:00")
        for reason,wanted in (("window_closed","done"), ("no_further_eligible_work","done"),
                              ("lease_closed","deferred"), ("scene_grab_budget","deferred"),
                              ("instance_changed","unknown")):
            with self.subTest(reason=reason):
                self.prerequisites("neutarr_evening")
                reply=dict(run_id=str(self.date),open_jobs=[],phases=[
                    dict(phase="evening",finished=self.at("19:58"),reason=reason)])
                self.host.phase.return_value=dict(reply,state=reason)
                self.host.inspect_engine.return_value=reply
                self.call(self.req("neutarr_evening"),wanted)

    def test_no_neutarr_dispatch_requires_second_read_and_quiet_lidarr(self):
        self.clock.return_value = self.at("20:00")
        idle = dict(run_id=str(self.date), open_jobs=[], phases=[])
        for reason in ("outside_window", "lease_closed"):
            self.host.phase.return_value = dict(idle, state=reason)
            for change, expected in (({}, "deferred"), ({"open_jobs": [1]}, "unknown"),
                                     ({"run_id": "2030-10-10"}, "unknown"),
                                     ({"phases": [dict(phase="evening")]}, "unknown")):
                self.prerequisites("neutarr_evening")
                self.host.inspect_engine.return_value = dict(idle, **change)
                self.call(self.req("neutarr_evening"), expected)
        full = dict(idle, phases=[dict(phase="evening", finished=self.at("19:58"), reason="window_closed")])
        self.host.inspect_engine.return_value = full
        for step, expected in ((dict(status="deferred"), "deferred"),
                               (dict(status="deferred", may_be_running=True), "unknown"),
                               (dict(status="blocked"), "unknown")):
            self.prerequisites("neutarr_evening")
            self.host.phase.return_value = dict(full, state="window_closed", lidarr_before=step)
            self.call(self.req("neutarr_evening"), expected)

    def test_neutarr_cannot_expand_or_fake_fixed_lease_or_post_backup_window(self):
        self.clock.return_value = self.at("01:45")
        req = self.req("neutarr_tail")
        self.call(dict(req, backup_ok=""), "failed")
        self.call(dict(req, after_backup=False), "failed")
        self.call(dict(req, deadline=self.at("02:30")), "failed")
        self.prerequisites("neutarr_tail", backup_at_end=False)
        self.call(req, "deferred")
        self.host.phase.assert_not_called()
        self.prerequisites("neutarr_tail", backup_at_end=True)
        self.host.phase.return_value = dict(status="completed", open_jobs=1)
        self.call(req, "unknown")


if __name__ == "__main__":
    unittest.main()
