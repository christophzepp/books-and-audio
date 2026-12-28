"""Synthetic, path-independent media and backup evidence. No host calls."""
import datetime as dt
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

import host_probe22 as probe
import host_watch36 as watch
from media_plan36 import preset


ZONE = ZoneInfo("Europe/Berlin")
NIGHT = "2026-12-26"
NOW = dt.datetime(2026, 12, 27, 2, 40, tzinfo=ZONE).timestamp()


def iso(offset):
    return dt.datetime.fromtimestamp(NOW + offset, dt.timezone.utc).isoformat()


def phase(name, state="completed", start=-45, end=-40):
    row = dict(name=name, status=state, may_be_running=False)
    if start is not None:
        row["started"] = iso(start)
    if end is not None:
        row["finished"] = iso(end)
    return row


def media():
    return dict(schema=1, run_id="sample-run", status="completed_with_deferrals",
                started=iso(-16800), finished=iso(-5),
                phases=[phase("ta_metadata", start=-900, end=-600),
                        phase("ta_thumbnails", "deferred_budget", None, None),
                        phase("tdarr_video", "deferred_tdarr", -75, -60),
                        phase("sonarr_files")])


def backup():
    return dict(started=iso(-3895), finished=iso(-2700), snapshot_ids=["a1"],
                nextcloud_snapshot_ids=["b1"], nextcloud_technical_status="verified",
                nextcloud_portable_status="complete", nextcloud_error=None,
                document_snapshot_ids=["c1"], document_capture_run_id="sample-capture",
                document_error=None, source="/opt/stacks", containers=5,
                export_manifest_sha256="e"*64, anytype_backup={"status": "success"},
                anytype_initial_recovery_error=None)


class ProbeTests(unittest.TestCase):
    def setUp(self):
        self.cfg = dict(resources="resources", night_report="active.json", media_devices=["disk"],
                        backup_receipt="last-success.json", guards={"backup": "stacks-backup.service"})
        self.data = {"resources": dict(timestamp=NOW-1, busy=[], heavy_busy=False, drives={"disk": "running"}),
                     "active.json": media(), "last-success.json": backup()}
        done = dict(LoadState="loaded", Result="success", ActiveState="inactive", ExecMainStatus="0")
        self.units = {"media-nightly.service": done, "stacks-backup.service": dict(
            done, ExecMainStartTimestamp=f"@{int(NOW-3900)}", ExecMainExitTimestamp=f"@{int(NOW-2699)}")}

    def snapshot(self):
        def read(name):
            if name not in self.data:
                raise FileNotFoundError
            return self.data[name]
        return probe.snapshot(self.cfg, NOW, read, self.units.__getitem__)

    def test_safe_deferrals_are_distinct_and_not_given_synthetic_times(self):
        state = self.snapshot()
        self.assertTrue(state["last_ok"])
        self.assertFalse(state["inflight"])
        self.assertEqual(state["media_finished"], NOW-5)
        self.assertEqual(state["completed"], {NIGHT: ["ta_metadata", "sonarr_files"]})
        self.assertEqual(state["deferred"], {NIGHT: ["ta_thumbnails", "tdarr_video"]})
        self.assertEqual(state["observed"], {
            "tdarr_video": dict(night=NIGHT, decision="wait", at=NOW-60),
            "sonarr_files": dict(night=NIGHT, decision="start", at=NOW-45),
        })
        self.assertEqual(state["phase_states"]["neutarr_handoff"], "unknown")
        self.assertFalse(any("neutarr" in k for k in state["observed"]))

    def test_unknown_busy_and_inconsistent_flags_never_certify_deferral(self):
        for change in (dict(may_be_running=True), dict(may_be_running=None), dict(may_be_running=0),
                       dict(status="deferred_unverified"), dict(status="blocked"),
                       dict(receipt={"may_be_running": True}), dict(status="waiting")):
            doc = media()
            doc["phases"][1].update(change)
            state = probe.runner(doc, NOW, ZONE)
            self.assertTrue(state["inflight"])
            self.assertFalse(state["last_ok"])
            self.assertNotIn("ta_thumbnails", state["deferred"].get(NIGHT, []))
            self.assertNotIn("media_finished", state)
        self.assertFalse(probe.runner(dict(media(), status="completed"), NOW, ZONE)["last_ok"])

    def test_lidarr_requires_explicit_undispatched_receipt(self):
        doc = media()
        row = phase("lidarr_files", "deferred_lidarr_external_search", -38, -8)
        doc["phases"].append(row)
        self.assertTrue(probe.runner(doc, NOW, ZONE)["inflight"])
        row["receipt"] = dict(stage="lidarr_rescan", command_id=None, may_be_running=False,
                              dispatch_attempted=False, submission_intent=False)
        self.assertIn("lidarr_files", probe.runner(doc, NOW, ZONE)["deferred"][NIGHT])
        row["receipt"]["command_id"] = 42
        self.assertTrue(probe.runner(doc, NOW, ZONE)["inflight"])

    def test_readarr_prior_runtime_needs_its_own_pre_dispatch_proof(self):
        state = "deferred_readarr_previous_runtime"
        row = phase("readarr_files", state, -28, -25)
        receipt = dict(stage="readarr_rescan", state=state, may_be_running=False,
                       native_task=dict(id=14, interval=1440, previous_seconds=1790.5),
                       scan_success_verified=False)
        def result(proof, **kwargs):
            doc = media()
            doc["phases"].append(dict(row, receipt=proof, **kwargs))
            return probe.runner(doc, NOW, ZONE)
        report = result(receipt)
        self.assertTrue(report["last_ok"])
        self.assertIn("readarr_files", report["deferred"][NIGHT])
        self.assertNotIn("readarr_files", report["completed"][NIGHT])
        self.assertEqual(report["observed"]["readarr_files"]["decision"], "wait")
        for key in ("native_task", "state", "may_be_running", "scan_success_verified"):
            self.assertTrue(result({k:v for k,v in receipt.items() if k != key})["inflight"])
        for change in (dict(may_be_running=True), dict(scan_success_verified=0),
                       dict(command_id=42), dict(dispatch_attempted=True),
                       dict(native_task=dict(receipt["native_task"], previous_seconds=0))):
            self.assertFalse(result(dict(receipt, **change))["last_ok"])
        for change in (dict(name="bookshelf_files"), dict(may_be_running=True),
                       dict(command_id=42), dict(status="completed"), dict(reason="deadline_no_safe_cancel")):
            self.assertTrue(result(receipt, **change)["inflight"])
        for flag, reason in (("blocked", "deadline_no_safe_cancel"), ("failed", "error")):
            for label in (flag, "completed"):
                failed = result(dict(command_id=42, state=flag, reason=reason, may_be_running=False),
                                status=label)
                self.assertTrue(failed["inflight"])
                self.assertNotIn("readarr_files", failed["completed"][NIGHT])
                self.assertNotIn("readarr_files", failed["deferred"][NIGHT])

    def test_readarr_schedule_cannot_clear_a_previous_submission(self):
        state = "deferred_native_scheduled"
        row = phase("readarr_files", state, -28, -25)
        receipt = dict(stage="readarr_rescan", state=state, may_be_running=False)
        self.assertEqual(probe._phase_state(dict(row,receipt=receipt), True), "deferred")
        for change in (dict(submission_intent=True), dict(command_id=12), dict(may_be_running=True),
                       dict(reason="deadline_no_safe_cancel")):
            self.assertEqual(probe._phase_state(dict(row,receipt=receipt,**change),True), "unknown")
            self.assertEqual(probe._phase_state(dict(row,receipt=dict(receipt,**change)),True), "unknown")

    def test_continuation_does_not_republish_original_dispatch(self):
        doc = dict(media(), continued_from="older", started=iso(-700))
        doc["phases"][0]["reconciled_from"] = "older"
        result = probe.runner(doc, NOW, ZONE)
        self.assertTrue(result["last_ok"])
        self.assertNotIn("ta_metadata", result["observed"])
        for state in ("reconciled", "blocked_inflight", "running", "unsure"):
            self.assertTrue(probe.runner(dict(doc, status=state), NOW, ZONE)["inflight"])

    def test_invalid_times_and_duplicate_evidence_rejected(self):
        for change in (dict(finished=iso(5)), dict(started=iso(1)), dict(finished=iso(-80)),
                       dict(started="2026-12-26T22:00:00"), dict(started=float("nan")),
                       dict(phases=[phase("same"), phase("same")])):
            with self.assertRaises(ValueError):
                probe.runner(dict(media(), **change), NOW, ZONE)

    def test_neutarr_files_and_conditional_handoff(self):
        evening = dict(state="completed", open_jobs=0, started=iso(-22000), finished=iso(-19900))
        tail = dict(status="deferred", reason="outside_post_backup_window")
        self.data["active.json"]["neutarr"] = dict(night=NIGHT, evening=evening, tail=tail)
        self.data[f"neutarr-{NIGHT}.json"] = dict(night=NIGHT, evening=evening, handoff=dict(
            status="deferred", reason="engine_unavailable_journal_clear"))
        state = self.snapshot()
        self.assertIn("neutarr_evening", state["completed"][NIGHT])
        self.assertIn("neutarr_tail", state["deferred"][NIGHT])
        self.assertIn("neutarr_handoff", state["deferred"][NIGHT])
        self.assertNotIn("neutarr_handoff", state["observed"])
        self.assertEqual(state["media_finished"], NOW-5)
        self.data[f"neutarr-{NIGHT}.json"]["evening"] = {"status": "running"}
        with self.assertRaises(ValueError):
            self.snapshot()

    def test_completed_tail_must_not_supply_a_fake_primary_chain_finish(self):
        self.data["active.json"]["neutarr"] = dict(night=NIGHT, tail=dict(
            state="completed", started=iso(-30), finished=iso(-7), open_jobs=0))
        result = self.snapshot()
        self.assertNotIn("media_finished", result)
        self.assertEqual(result["observed"]["neutarr_tail"], dict(night=NIGHT, at=NOW-30, decision="start"))
        self.data["active.json"]["neutarr"]["tail"]["open_jobs"] = 1
        self.assertTrue(self.snapshot()["legacy_active"])

    def test_neutarr_host_summary_preserves_ledger_and_original_watch_timestamp(self):
        row = dict(phase="tail", finished=NOW-15, reason="window_closed")
        raw = dict(run_id=NIGHT, open_jobs=[], phases=[row], state="window_closed")
        wrapped = dict(raw, status="completed")
        doc = dict(media(), phases=[phase("ta_metadata", start=-900, end=-600)], status="completed",
                   neutarr=dict(night=NIGHT, tail=wrapped))
        hashes = {}
        host = SimpleNamespace(phase=lambda ctx,key: raw, before_main=lambda ctx: None,
                               inspect_engine=lambda mode: {}, night=lambda: NIGHT,
                               log_state=lambda *args: None)
        engine = SimpleNamespace(neutarr_night=host, Chain=SimpleNamespace(save=lambda _:None),
                                 main=lambda: host.phase(None,"tail"))
        watch.observe(engine,"c"*32,hashes.__setitem__,iter([NOW-33,NOW-12]).__next__)
        report = probe.runner(doc, NOW, ZONE, watch=hashes)
        self.assertTrue(report["last_ok"])
        self.assertIn("neutarr_tail", report["completed"][NIGHT])
        self.assertEqual(report["observed"]["neutarr_tail"]["at"], NOW-33)
        wrapped["more"] = "changed"
        self.assertNotIn("neutarr_tail", probe.runner(doc,NOW,ZONE,watch=hashes)["observed"])
        for change in (dict(status="deferred"), dict(open_jobs=[1]), dict(lidarr_before={"status":"deferred"}),
                       dict(status="blocked"), dict(state="lease_closed"), dict(phases=[])):
            doc["neutarr"]["tail"] = dict(raw, **{"status":"completed", **change})
            state = probe.runner(doc,NOW,ZONE)
            self.assertTrue(state["inflight"])
            self.assertNotIn("neutarr_tail", state["completed"][NIGHT])

    def test_only_neutarr_may_have_been_deferred_by_after_main(self):
        doc = dict(media(), phases=[phase("ta_metadata")])
        timeline = dict(run_id=NIGHT, open_jobs=[], phases=[], status="deferred")
        for name in ("evening", "tail"):
            for reason in ("outside_window", "lease_closed", "provider_wait", "window_closed"):
                receipt = dict(timeline, state=reason)
                if reason in ("provider_wait", "window_closed"):
                    receipt["phases"] = [dict(phase=name, finished=NOW-10, reason=reason)]
                if reason == "window_closed":
                    receipt["lidarr_after"] = {"status":"deferred"}
                doc["neutarr"] = {"night":NIGHT,name:receipt}
                report = probe.runner(doc,NOW,ZONE)
                self.assertTrue(report["last_ok"], (name, reason))
                self.assertIn("neutarr_"+name, report["deferred"][NIGHT])
                self.assertNotIn("neutarr_"+name, report["completed"][NIGHT])
                self.assertNotIn("neutarr_"+name, report["observed"])
                self.assertFalse(probe.runner(dict(doc,status="completed"),NOW,ZONE)["last_ok"])
                receipt["open_jobs"] = ["job"]
                self.assertFalse(probe.runner(doc,NOW,ZONE)["last_ok"])
        doc["neutarr"] = dict(night=NIGHT, tail=dict(timeline, state="outside_window", status="completed"))
        self.assertFalse(probe.runner(doc,NOW,ZONE)["last_ok"])
        doc["neutarr"] = dict(night=NIGHT, tail=dict(timeline, state="outside_window", status="blocked_inflight"))
        self.assertEqual(probe.runner(doc,NOW,ZONE)["phase_states"]["neutarr_tail"], "blocked")

    def test_prior_host_summary_does_not_authorize_unproved_work(self):
        night = "2026-12-25"
        previous = dict(media(), started=iso(-86000), finished=iso(-85800),
                        phases=[phase("ta_metadata", start=-85900, end=-85860)])
        after = dict(run_id=night, state="outside_window", status="deferred", phases=[], open_jobs=[])
        previous["neutarr"] = dict(night=night, tail=after)
        state = probe.runner(previous, NOW, ZONE)
        self.assertTrue(state["last_ok"])
        self.assertNotIn("neutarr_tail", state["phase_states"])
        self.assertNotIn("media_finished", state)
        for change in (dict(open_jobs=[42]), dict(status="blocked"), dict(run_id=NIGHT)):
            previous["neutarr"]["tail"] = dict(after, **change)
            self.assertTrue(probe.runner(previous,NOW,ZONE)["inflight"])

    def test_evening_sidecar_can_belong_to_new_night(self):
        previous = dict(media(), started=iso(-86000), finished=iso(-85800), status="completed",
                        phases=[phase("ta_metadata", start=-85900, end=-85860)])
        self.data["active.json"] = previous
        self.data[f"neutarr-{NIGHT}.json"] = dict(night=NIGHT, evening={"status": "running"})
        state = self.snapshot()
        self.assertTrue(state["legacy_active"])
        self.assertNotIn("ta_metadata", state["phase_states"])
        self.assertNotIn("media_finished", state)
        self.assertNotIn("neutarr_evening", state["observed"])

    def test_media_unit_must_have_finished_successfully(self):
        source = self.units["media-nightly.service"]
        for change in ({"LoadState": "not-found"}, {"ActiveState": "activating"}, {"Result": "failed"}):
            self.units["media-nightly.service"] = dict(source, **change)
            state = self.snapshot()
            self.assertFalse(state["last_ok"])
            self.assertTrue(state["legacy_active"])
            self.assertNotIn("media_finished", state)

    def test_running_media_has_real_observations_without_granting_a_handoff(self):
        current = self.data["active.json"]
        current.pop("finished")
        current.update(status="running", phases=[phase("ta_metadata", "running", -28, None)])
        self.units["media-nightly.service"]["ActiveState"] = "activating"
        state = self.snapshot()
        self.assertTrue(state["inflight"])
        self.assertEqual(state["observed"], {"ta_metadata": dict(night=NIGHT, decision="start", at=NOW-28)})
        self.assertEqual(state["phase_states"]["neutarr_handoff"], "unknown")
        self.assertNotIn("neutarr_handoff", state["completed"].get(NIGHT, []))

    def adapter(self):
        self.cfg["night36"] = True
        self.units["media-nightly.timer"] = dict(LoadState="loaded", ActiveState="inactive")
        self.data["active.json"] = dict(media(), started=iso(-86000), finished=iso(-85800), status="completed",
                                        phases=[phase("ta_metadata", start=-85900, end=-85860)])
        tasks = [row["id"] for row in preset()["tasks"]][1:-1]
        self.assertEqual(len(tasks), 26)
        jobs = {f"{index:064x}": dict(task=name, night=NIGHT, template="f"*64,
                                     started=NOW-1600+index*60, finished=NOW-1550+index*60,
                                     state="deferred" if index == 2 else "done")
                for index, name in enumerate(tasks)}
        jobs[f"{25:064x}"]["backup_at_end"] = True
        self.data["books-media36.json"] = dict(night=NIGHT, jobs=jobs)
        return jobs

    def test_adapter_completion_only_with_explicit_handover_and_all_receipts(self):
        jobs = self.adapter()
        result = self.snapshot()
        self.assertEqual(result["media_finished"], NOW-50)
        self.assertLess(result["backup_finished"], result["media_finished"])
        self.assertFalse(result["observed"])
        self.assertFalse(result["legacy_active"])
        self.assertNotIn(NIGHT, result["completed"])
        for flag in (1, "true", False):
            self.cfg["night36"] = flag
            self.assertNotIn("media_finished", self.snapshot())
        self.cfg["night36"] = True
        for flag in (1, False, None):
            jobs[f"{25:064x}"]["backup_at_end"] = flag
            self.assertNotIn("media_finished", self.snapshot())
        jobs[f"{25:064x}"]["backup_at_end"] = True
        del jobs[f"{1:064x}"]
        self.assertNotIn("media_finished", self.snapshot())

    def test_adapter_cannot_override_a_current_or_unresolved_legacy_run(self):
        self.adapter()
        self.units["media-nightly.timer"]["ActiveState"] = "active"
        self.assertNotIn("media_finished", self.snapshot())
        self.units["media-nightly.timer"]["ActiveState"] = "inactive"
        self.data["active.json"]["status"] = "blocked_inflight"
        self.assertNotIn("media_finished", self.snapshot())
        self.data["active.json"] = media()
        self.assertEqual(self.snapshot()["media_finished"], NOW-5)
        self.units["media-nightly.service"]["ActiveState"] = "active"
        self.assertNotIn("media_finished", self.snapshot())

    def test_adapter_duplicate_unfinished_foreign_and_overlapping_jobs_block(self):
        for update in (dict(state="unknown"), dict(task="chaptarr_files"), dict(finished=NOW+1),
                       dict(started=NOW-1599), dict(night="2026-12-25"), dict(state="failed")):
            jobs = self.adapter()
            jobs[f"{2:064x}"].update(update)
            result = self.snapshot()
            self.assertTrue(result["inflight"])
            self.assertFalse(result["last_ok"])
            self.assertNotIn("media_finished", result)

    def test_duplicate_json_keys_are_rejected(self):
        with self.assertRaises(ValueError):
            json.loads('{"state":"unknown","state":"done"}', object_pairs_hook=probe._unique)

    def test_watch_records_only_native_calls_and_exact_answers(self):
        events = []
        rows = {}
        invocation = "d" * 32
        reply = {"state": "completed", "open_jobs": 0}
        active = dict(media(), started=iso(-35), status="running", phases=[])
        active.pop("finished")

        class Chain:
            record = active

            def save(self):
                events.append("save")

        def before(ctx):
            events.append("handoff")
            host.inspect_engine("reconcile")

        def phase(ctx, name):
            events.append(name)
            host.log_state(ctx, name, {"status": "running"})
            return reply

        def main():
            host.phase(None, "evening")
            host.before_main(None)
            Chain().save()
            return 7

        host = SimpleNamespace(before_main=before, phase=phase, log_state=lambda *args: None,
                               inspect_engine=lambda mode: {"open_jobs": 0}, night=lambda: NIGHT)
        runner = SimpleNamespace(neutarr_night=host, Chain=Chain, main=main)
        times = iter((NOW-55, NOW-50, NOW-44, NOW-40))
        self.assertEqual(watch.observe(runner, invocation, rows.__setitem__, times.__next__), 7)
        self.assertEqual(events, ["evening", "handoff", "save"])
        self.assertIs(host.before_main, before)
        self.assertIs(host.phase, phase)
        self.data["active.json"] = active
        self.data[f"neutarr-{NIGHT}.json"] = dict(night=NIGHT, evening=reply)
        for key, value in rows.items():
            self.data["books-watch36-" + key + ".json"] = value
        self.units["media-nightly.service"].update(InvocationID=invocation, ActiveState="activating")
        self.assertFalse(self.snapshot()["observed"])
        self.cfg.update(night36=True, watch36=True)
        result = self.snapshot()
        self.assertTrue(result["inflight"])
        self.assertFalse(result["last_ok"])
        self.assertEqual(result["observed"]["neutarr_handoff"]["at"], NOW-44)
        self.assertEqual(result["observed"]["neutarr_evening"]["at"], NOW-55)
        self.units["media-nightly.service"]["InvocationID"] = "b"*32
        self.assertFalse(self.snapshot()["observed"])
        self.units["media-nightly.service"]["InvocationID"] = invocation
        active["run_id"] = "different"
        reply["additional"] = True
        self.assertFalse(self.snapshot()["observed"])

    def test_running_tail_and_failed_observer_do_not_change_dispatch(self):
        host = SimpleNamespace(before_main=lambda _: None, log_state=lambda *args: None,
                               inspect_engine=lambda _: {}, night=lambda: NIGHT)
        rows = []
        calls = []

        def phase(ctx, name):
            calls.append(name)
            host.log_state(ctx, name, {"status": "running"})
            return {"status": "deferred", "reason": "backup_storage_or_capacity"}

        host.phase = phase
        engine = SimpleNamespace(neutarr_night=host, Chain=SimpleNamespace(save=lambda _: None),
                                 main=lambda: host.phase(None, "tail"))
        clock = iter((NOW-33, NOW-20))
        answer = watch.observe(engine, "e"*32, lambda key, row: rows.append(row), clock.__next__)
        self.assertEqual(calls, ["tail"])
        self.assertEqual(len(rows), 2)
        self.assertEqual(probe._watched({"tail": rows[0]}, "tail", {"status": "running"}, NIGHT, ZONE, NOW),
                         (NOW-33, None))
        self.assertEqual(probe._watched({"tail": rows[1]}, "tail", answer, NIGHT, ZONE, NOW),
                         (NOW-33, NOW-20))
        self.assertIsNone(probe._watched({"tail": rows[1]}, "tail", answer, "2026-12-25", ZONE, NOW))
        def unavailable(*args):
            raise OSError
        self.assertEqual(watch.observe(engine, "f"*32, unavailable), answer)
        self.assertEqual(calls, ["tail", "tail"])

    def test_watch_does_not_replace_failure_with_an_observation(self):
        host = SimpleNamespace(before_main=lambda _: None, log_state=lambda *args: None,
                               inspect_engine=lambda _: {}, night=lambda: NIGHT)
        rows = {}
        def failed(ctx, name):
            raise RuntimeError("native failure")
        host.phase = failed
        engine = SimpleNamespace(neutarr_night=host, Chain=SimpleNamespace(save=lambda _: None),
                                 main=lambda: host.phase(None, "tail"))
        with self.assertRaises(RuntimeError):
            watch.observe(engine, "b"*32, rows.__setitem__)
        self.assertFalse(rows)
        self.assertIs(host.phase, failed)
        with self.assertRaises(PermissionError):
            watch.main()

    def test_full_backup_matches_unit_and_redacts_all_extra_data(self):
        self.data["last-success.json"]["comment"] = "private-details"
        state = self.snapshot()
        self.assertEqual(state["backup_ok"], NIGHT)
        self.assertEqual(state["backup_finished"], NOW-2699)
        for private in ("private-details", "sample-capture", "sample-run", "snapshot_ids", "/opt/stacks"):
            self.assertNotIn(private, json.dumps(state))

    def test_legacy_marker_partial_backups_and_bad_proofs_cannot_replace_success(self):
        for change in (dict(status="partial"), dict(snapshot_ids=[]), dict(nextcloud_snapshot_ids=[]),
                       dict(document_snapshot_ids=[]), dict(document_error="failure"),
                       dict(nextcloud_error="failed"), dict(nextcloud_technical_status="failed"),
                       dict(nextcloud_portable_status="failed"), dict(nextcloud_portable_status="unknown"),
                       dict(anytype_backup={"status": "failed"}), dict(anytype_initial_recovery_error="error"),
                       dict(containers=True), dict(export_manifest_sha256="short"), dict(source="/wrong"),
                       dict(started=iso(-6000)), dict(finished=iso(-8)), dict(finished=iso(1))):
            self.data["last-success.json"] = dict(backup(), **change)
            self.assertEqual(self.snapshot()["backup_ok"], "")
        self.data["last-success.json"] = dict(verified=True, snapshot_id="test", finished=iso(-20))
        self.assertNotIn("backup_finished", self.snapshot())

    def test_backup_unit_requires_timing_and_success(self):
        original = self.units["stacks-backup.service"]
        for change in (dict(LoadState="missing"), dict(Result="exit-code"), dict(ExecMainStatus="1"),
                       dict(ActiveState="active"), dict(ExecMainExitTimestamp=""),
                       dict(ExecMainStartTimestamp=iso(-2)), dict(ExecMainExitTimestamp=iso(60))):
            self.units["stacks-backup.service"] = dict(original, **change)
            self.assertNotIn("backup_finished", self.snapshot())
        with patch.object(probe, "call", return_value="Result=success\nExecMainExitTimestamp=@123\n") as call:
            self.assertEqual(probe.service("test.service")["ExecMainExitTimestamp"], "@123")
            self.assertIn("--timestamp=unix", call.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
