"""Local fixtures only. No journal, Docker daemon, live credentials or network."""
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
import http.client
from io import StringIO
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

if os.name != "posix":
    raise unittest.SkipTest("The optional host probes require POSIX file descriptors.")

import ntfy_apps35 as apps
import ntfy_host35 as host
import ntfy_inputs35 as inputs

NOW = 1770000000
END = NOW - 15


class ProtectedFile(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder.chmod(0o750)
        self.path = self.folder / "summary.json"
        self.path.write_text(json.dumps(dict(v=1, end=END)))
        self.path.chmod(0o640)
        self.base = self.enterContext(patch.object(inputs, "Path", return_value=self.folder))
        self.user = self.enterContext(patch.object(inputs.pwd, "getpwnam"))
        self.user.return_value.pw_uid = os.geteuid()

    def test_fixed_source_owner_and_freshness(self):
        self.assertEqual(inputs.report("kernel", END + 90), {"v": 1, "end": END})
        self.base.assert_called_once_with("/var/lib/books-kernel35")
        self.user.assert_called_once_with("books-kernel35")
        for now in (END + 91, END - 1):
            with self.assertRaises(ValueError):
                inputs.report("kernel", now)
        self.user.return_value.pw_uid += 1
        with self.assertRaises(ValueError):
            inputs.report("kernel", NOW)
        with self.assertRaises(ValueError):
            inputs.report("../other", NOW)

    def test_private_modes_and_no_links(self):
        for path, mode in ((self.folder, 0o755), (self.path, 0o644), (self.path, 0o660)):
            path.chmod(mode)
            with self.assertRaises(ValueError):
                inputs.report("kernel", NOW)
            path.chmod(0o750 if path == self.folder else 0o640)
        other = self.folder / "second"
        other.hardlink_to(self.path)
        with self.assertRaises(ValueError):
            inputs.report("kernel", NOW)
        self.path.unlink()
        self.path.symlink_to(other)
        with self.assertRaises(OSError):
            inputs.report("kernel", NOW)

    def test_invalid_or_oversized_document(self):
        for raw in ("", "broken", "[]", '{"v":2}', '{"v":1,"end":true}', json.dumps(dict(v=True, end=END)),
                    self.path.read_text() + " " * 131072):
            self.path.write_text(raw)
            with self.assertRaises(ValueError):
                inputs.report("kernel", NOW)

    def test_metadata_uses_root_ownership_and_publication_time(self):
        self.path.write_text(json.dumps(dict(v=1, time=END, retired=[], receipts={}, running={})))
        real_stat = os.fstat

        def stat_as_root(fd):
            st = real_stat(fd)
            return SimpleNamespace(st_uid=0, st_mode=st.st_mode, st_nlink=st.st_nlink,
                                   st_size=st.st_size, st_ctime_ns=st.st_ctime_ns)

        with patch.object(os, "fstat", side_effect=stat_as_root):
            self.assertEqual(inputs.kopia_meta(NOW), (set(), {}, {}))
            self.base.assert_called_once_with("/var/lib/books-meta35")
            self.user.assert_not_called()
            with self.assertRaises(ValueError):
                inputs.kopia_meta(END + 91)


class Kernel(unittest.TestCase):
    def setUp(self):
        self.doc = dict(v=1, start=END - 360, end=END, rows=[
            [END - 301, 1, 0], [END - 300, 0, 3], [END - 1, 2, 1],
        ])
        self.report = self.enterContext(patch.object(inputs, "report", return_value=self.doc))

    def test_first_five_minutes_exact_boundaries_and_partial_coverage(self):
        self.assertEqual(inputs.kernel(0, NOW), dict(critical=2, usb=4, gap=False, journal_end=END))
        self.report.assert_called_once_with("kernel", NOW)
        self.assertFalse(inputs.kernel(self.doc["start"], NOW)["gap"])
        self.assertEqual(inputs.kernel(END - 361, NOW), dict(critical=3, usb=4, gap=True, journal_end=END))
        self.assertEqual(inputs.kernel(END, NOW), dict(critical=0, usb=0, gap=False, journal_end=END))
        with self.assertRaises(ValueError):
            inputs.kernel(END + 1, NOW)

    def test_invalid_windows_and_rows(self):
        row = [END - 2, 1, 0]
        for start in (END, END - 86401, False):
            self.report.return_value = dict(self.doc, start=start)
            with self.assertRaises(ValueError):
                inputs.kernel(0, NOW)
        for rows in ([row, row], [row, [END - 3, 0, 1]], [[END - 361, 0, 1]], [[END, 1, 0]],
                     [[END - 2, True, 0]], [[END - 2, 0, 0]], [[END - 2, -1, 2]], [[END - 2, 4096, 1]]):
            self.report.return_value = dict(self.doc, rows=rows)
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                inputs.kernel(0, NOW)

    def observe(self, previous, mounts):
        cfg = dict(enabled=["storage"], kernel_summary=True, mounts={"test": {"path": "/test", "fstype": "ext4"}})
        observer = host.Observer({"ntfy35": cfg}, run=Mock())
        task = {"since": previous.get("since", 0)}
        with patch.object(host, "mount_table", return_value=mounts), patch.object(host.time, "time", return_value=NOW):
            observer._collect("storage", task)
        observer.run.assert_not_called()
        reply = task["result"]
        self.assertEqual(reply["state"], "ready")
        self.assertNotIn("journal_end", reply["data"])
        self.assertNotIn("rows", reply["data"])
        return reply, host.poll(lambda req: reply, "storage", {}, previous)

    def test_resume_from_actual_end_and_keep_mount_checks_on_failure(self):
        mounted = {"/test": ("4:5", "ext4", {"rw"})}
        reply, (previous, events, _) = self.observe({}, mounted)
        self.assertEqual(reply["stamp"], END)
        self.assertEqual(previous["since"], END)
        self.assertEqual([e["priority"] for e in events], [5])
        self.report.side_effect = PermissionError("private journal")
        reply, (failed, events, _) = self.observe(previous, {})
        self.assertTrue(reply["data"]["journal_error"])
        self.assertNotIn("private journal", json.dumps([reply, events]))
        self.assertEqual(failed["since"], END)
        self.assertEqual(set(failed["issues"]), {"test", "kernel"})
        self.report.side_effect = None
        self.doc.update(end=NOW, rows=[[END - 1, 2, 1], [END, 0, 1]])
        reply, (recovered, events, _) = self.observe(failed, mounted)
        self.assertEqual(recovered["since"], NOW)
        self.assertEqual((reply["data"]["critical"], reply["data"]["usb"]), (0, 1))
        self.assertEqual([e["kind"] for e in events], ["recovery", "recovery"])


def iso(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat()


def snapshot(ref, path="/private", **fields):
    row = dict(id=ref, source=dict(userName="fixture-user", host="fixture-host", path=path),
               startTime=iso(NOW - 90), endTime=iso(NOW - 20), stats={}, rootEntry={"summ": {}})
    return dict(row, **fields)


class Kopia(unittest.TestCase):
    def setUp(self):
        self.cfg = dict(protected_summary=True, sources={"/private": "Backup", "/retired": "Alt"})
        self.meta = dict(v=1, time=NOW, retired=[inputs.digest("/retired")], receipts={}, running={})
        self.report = self.enterContext(patch.object(inputs, "report", return_value=self.meta))

    def read(self, rows, *systemd):
        run = Mock(side_effect=[*systemd, json.dumps(rows)])
        data = apps.host_snapshot("kopia", self.cfg, 0, NOW, run)
        self.assertEqual(run.call_args.args[0][:6], ["docker", "exec", "kopia", "kopia", "snapshot", "list"])
        for private in ("/private", "fixture-user", "fixture-host", "secret-ref", "private-error"):
            self.assertNotIn(private, json.dumps(data))
        return data

    def test_retired_missing_and_extra_sources(self):
        rows = [snapshot("secret-ref"), snapshot("extra", "/other")]
        self.assertEqual(self.read(rows)["latest"], {"Backup": NOW - 20})
        self.report.assert_called_once_with("meta", NOW)
        self.cfg["discover_extra"] = True
        self.meta["retired"].append(inputs.digest("fixture-user@fixture-host:/old"))
        data = self.read(rows + [snapshot("drop", "/old")])
        self.assertFalse(data["configured"])
        self.assertEqual(len(data["retired"]), 2)
        self.assertIn("Alt", data["retired"])
        self.assertEqual(len(data["latest"]), 2)
        previous, events, _ = apps.poll("kopia", {}, {}, data)
        self.assertFalse(events)
        state, events, _ = apps.poll("kopia", {}, previous, self.read(rows[:1]))
        self.assertEqual([e["kind"] for e in events], ["problem"])
        self.assertTrue(state["issues"][0].startswith("Quelle-"))

    def test_exact_receipts_live_parent_and_failures(self):
        previous = apps.poll("kopia", {}, {}, self.read([snapshot("base")]))[0]
        self.cfg["summary_sources"] = ["/private"]
        self.meta["running"] = dict(owner_pid=25, invocation_id="a" * 32, started=iso(NOW - 120))
        self.meta["receipts"] = {inputs.digest(ref): NOW for ref in ("secret-ref", "failed")}
        rows = [snapshot("secret-ref"), snapshot("pending"), snapshot("failed", incompleteReason="private-error")]
        live = "ActiveState=active\nMainPID=25\nInvocationID=" + "a" * 32
        data = self.read(rows, live)
        self.assertCountEqual([row["summary"] for row in data["rows"]], ["reported", "pending", ""])
        previous, events, _ = apps.poll("kopia", {}, previous, data)
        self.assertEqual([e["kind"] for e in events], ["problem"])
        data = self.read(rows, live.replace("MainPID=25", "MainPID=26"))
        state, events, _ = apps.poll("kopia", {}, previous, data)
        self.assertEqual([e["kind"] for e in events], ["success"])
        self.assertFalse(apps.poll("kopia", {}, state, data)[1])

    def test_reject_unverified_metadata_before_cli(self):
        run = Mock()
        for changes in (dict(unverified=True), dict(retired=["/private"]), dict(receipts={"plain": NOW}),
                        dict(receipts={inputs.digest("id"): True}), dict(receipts={inputs.digest("id"): NOW + 61})):
            self.report.return_value = dict(self.meta, **changes)
            with self.assertRaisesRegex(ValueError, "^Anwendungsprüfung"):
                apps.host_snapshot("kopia", self.cfg, 0, NOW, run)
        run.assert_not_called()

    def test_no_access_to_raw_files_in_protected_mode(self):
        run = Mock()
        with patch.object(apps, "_file") as read:
            for field in ("receipt_file", "running_file", "retired_file"):
                with self.assertRaises(ValueError):
                    apps.host_snapshot("kopia", {**self.cfg, field: "/private"}, 0, NOW, run)
            read.assert_not_called()
        run.assert_not_called()
        self.report.assert_not_called()

    def test_reject_incomplete_statistics(self):
        for field in ("rootEntry", "stats"):
            row = snapshot("secret-ref")
            for value in (False, "", [], None):
                row[field] = value
                with self.assertRaises(ValueError):
                    self.read([row])
            del row[field]
            with self.assertRaises(ValueError):
                self.read([row])
        with self.assertRaises(ValueError):
            self.read([snapshot("secret-ref", rootEntry=dict(summ=False))])


class SabContainer(unittest.TestCase):
    def setUp(self):
        self.cfg = dict(container="sabnzbd", container_history=True)
        self.secret = "fixture-secret-for-local-test"
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "fixture.ini"
        self.path.write_text(f'[misc]\napi_key = "{self.secret}"\n')
        self.path.chmod(0o600)
        self.client = self.enterContext(patch.object(http.client, "HTTPConnection"))
        self.conn = self.client.return_value
        self.response = self.conn.getresponse.return_value.__enter__.return_value
        self.response.status = 200
        self.job = dict(nzo_id="private-id", status="Failed", completed=NOW, name="private-name",
                        category=self.secret.upper(), fail_message="private-error", storage="/private/path")

    def simulate(self, slots, fail=False):
        """Exercise the actual container program with a redirected file and a fake HTTP reply."""
        self.response.read.return_value = json.dumps({"history": {"slots": slots}}).encode()
        real_open = os.open

        def fixture(path, flags):
            self.assertEqual(path, "/config/sabnzbd.ini")
            self.assertEqual(flags, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
            return real_open(self.path, flags)

        output = StringIO()
        with patch.object(os, "open", side_effect=fixture), redirect_stdout(output), redirect_stderr(output):
            if fail:
                with self.assertRaises(SystemExit) as exc:
                    exec(inputs.SAB_HISTORY, {})
                self.assertEqual(exc.exception.code, 1)
                self.assertEqual(output.getvalue(), "")
                return
            exec(inputs.SAB_HISTORY, {})
        return output.getvalue()

    def test_loopback_history_request_and_projection(self):
        wire = self.simulate([self.job, dict(self.job, nzo_id="other", status="Repairing", category="media")])
        self.client.assert_called_once_with("127.0.0.1", 8080, timeout=7)
        self.conn.close.assert_called_once_with()
        self.assertEqual(self.conn.request.call_args.args, ("POST", "/api"))
        self.assertEqual(parse_qs(self.conn.request.call_args.kwargs["body"]), dict(
            mode=["history"], output=["json"], start=["0"], limit=["200"], apikey=[self.secret]))
        run = Mock(return_value=wire)
        data = apps.host_snapshot("sabnzbd", self.cfg, 0, NOW, run)
        run.assert_called_once_with(["docker", "exec", "--user", "1000:1000", "sabnzbd",
                                     "/lsiopy/bin/python3", "-ISB", "-c", inputs.SAB_HISTORY], 20)
        self.assertEqual([r["status"] for r in data["rows"]], ["Failed", "running"])
        self.assertTrue(data["rows"][0]["category"].startswith("Kategorie-"))
        self.assertEqual(data["rows"][1]["category"], "media")
        old, notices, _ = apps.poll("sabnzbd", {}, {}, data)
        self.assertFalse(notices)
        wire2 = self.simulate([dict(self.job, status="Completed")])
        data2 = apps.host_snapshot("sabnzbd", self.cfg, NOW, NOW, Mock(return_value=wire2))
        state, notices, _ = apps.poll("sabnzbd", {}, old, data2)
        self.assertEqual([e["kind"] for e in notices], ["recovery"])
        combined = (wire + wire2 + str(run.call_args) + json.dumps([data, state, notices])).lower()
        for private in (self.secret, "private-id", "private-name", "private-error", "/private/path"):
            self.assertNotIn(private, combined)

    def test_bad_credentials_stop_before_transport(self):
        self.path.chmod(0o640)
        self.simulate([], fail=True)
        self.path.chmod(0o600)
        self.path.write_text(self.path.read_text() * 2)
        self.simulate([], fail=True)
        self.path.write_text("api_key = short\n")
        self.simulate([], fail=True)
        self.client.assert_not_called()

    def test_no_redirect_or_error_output(self):
        self.response.status = 302
        self.simulate([], fail=True)
        self.assertEqual(self.client.call_count, 1)
        self.response.status = 200
        self.simulate([self.job, dict(self.job, status="Completed")], fail=True)
        self.simulate([self.job] * 201, fail=True)
        self.response.read.side_effect = OSError(self.secret)
        self.simulate([], fail=True)
        self.assertEqual(self.conn.close.call_count, 4)

    def test_no_overrides_or_fallback(self):
        run = Mock()
        for changes in (dict(container="other"), dict(port=8081), dict(api_key_file="/private"),
                        dict(url="http://127.0.0.1/api"), dict(include_names=True)):
            with self.assertRaises(ValueError):
                apps.host_snapshot("sabnzbd", dict(self.cfg, **changes), 0, NOW, run)
        run.assert_not_called()
        self.client.assert_not_called()

    def test_invalid_container_projection(self):
        row = dict(id="c" * 32, status="Completed", category="ok", name="", end=NOW)
        for data in (dict(rows=[row], limited=False, extra=self.secret), dict(rows=[row], limited=1),
                     dict(rows=[row] * 201, limited=True)):
            with self.assertRaises(ValueError):
                apps.host_snapshot("sabnzbd", self.cfg, 0, NOW, Mock(return_value=json.dumps(data)))
        for rows in ([row, row], [dict(row, id="clear")], [dict(row, name=self.secret)], [dict(row, end=True)],
                     [dict(row, status="unexpected")], [dict(row, category="/path")], [dict(row, end=NOW + 61)],
                     [dict(row, extra=self.secret)], [dict(row, name=None)]):
            run = Mock(return_value=json.dumps(dict(rows=rows, limited=False)))
            with self.assertRaises(ValueError) as exc:
                apps.host_snapshot("sabnzbd", self.cfg, 0, NOW, run)
            self.assertEqual(str(exc.exception), apps.FAILURE)
