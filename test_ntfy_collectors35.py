"""Local fixtures only. No journal, service manager, network or elevated permissions."""

import ast
from configparser import ConfigParser
from io import BytesIO
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from host_ntfy35 import collector, backup_meta


HERE = Path(__file__).absolute().parent / "host_ntfy35"
BOOT = "a" * 32
END = 1_800_000_000


def record(offset, message="ok", boot=BOOT, usec=0):
    return json.dumps({
        "__REALTIME_TIMESTAMP": str((END + offset) * 1_000_000 + usec),
        "_BOOT_ID": boot,
        "MESSAGE": message,
    }).encode() + b"\n"


def window(*lines, end=END):
    return collector.summarize(BytesIO(b"".join(lines)), end, BOOT)


class CollectorTests(unittest.TestCase):
    def test_patterns_match_host_source_without_import(self):
        source = HERE.parent / "ntfy_host35.py"
        tree = ast.parse(source.read_text())
        patterns = {
            node.targets[0].id: node.value.args[0].value
            for node in tree.body
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id in ("USB", "CRITICAL")
        }
        self.assertEqual(patterns, {"USB": collector.USB.pattern, "CRITICAL": collector.CRITICAL.pattern})

    def test_windows_aggregate_and_respect_half_open_bounds(self):
        result = window(
            record(-90000, boot="b"*32),
            record(-86401, "I/O error"),
            record(-86400, "EXT4-fs error"),
            record(-4, "USB disconnect and I/O error"),
            record(-4, list(b"USB disconnect\x00")),
            record(-4, "reset SuperSpeed USB device", usec=999999),
            record(-1, "harmless"),
            record(0, "I/O error"),
        )
        self.assertEqual(result, {
            "v": 1, "start": END - 86400, "end": END,
            "rows": [[END - 86400, 1, 0], [END - 4, 1, 2]],
        })

    def test_restart_rebuilds_history_and_boundary_counts_once(self):
        history = [record(-100, "I/O error"), record(-100, "USB disconnect"),
                   record(-1, "device offline"), record(0, "USB disconnect")]
        first = window(*history)
        self.assertEqual(first["start"], END - 99)
        self.assertEqual(first["rows"], [[END - 1, 1, 0]])
        next_run = window(*history, end=END + 20)
        self.assertEqual([r for r in next_run["rows"] if r[0] >= first["end"]],
                         [[END, 0, 1]])
        self.assertEqual(window(record(-1000))["rows"], [])

    def test_no_permission_no_live_boot_and_malformed_input_fail_closed(self):
        for invalid in (
            b"", b"No journal files were opened.\n", record(-10, boot="c"*32),
            record(-1), record(-20) + record(-21), record(-20) + record(1),
            record(-20) + record(-10, None), record(-20) + record(-10, [300]),
            record(-20) + record(-10).rstrip(), b"X" * (collector.MAX_LINE + 1),
            record(-100) * (collector.LIMIT + 1),
        ):
            with self.subTest(sample=invalid[:80]), self.assertRaises((ValueError, KeyError)):
                window(invalid)

    def test_journal_program_is_fixed_and_failure_never_commits_partial_results(self):
        with patch.object(collector.subprocess, "Popen") as start:
            proc = start.return_value.__enter__.return_value
            proc.stdout = BytesIO(record(-200))
            proc.wait.return_value = 1
            with self.assertRaises(ValueError):
                collector.collect(END, BOOT)
            self.assertEqual(start.call_args.args[0], [
                "/usr/bin/journalctl", "--system", "--no-pager", "--output=json", "--all",
                "--output-fields=MESSAGE,_BOOT_ID", "--lines=4097", f"--until=@{END}",
                "_TRANSPORT=kernel",
            ])
            self.assertEqual(start.call_args.kwargs["stderr"], collector.subprocess.STDOUT)
            self.assertFalse(start.call_args.kwargs.get("shell"))
            proc.stdout = BytesIO(b"warning\n" + record(-10))
            proc.wait.return_value = 0
            proc.poll.return_value = None
            with self.assertRaises(ValueError):
                collector.collect(END, BOOT)
            proc.kill.assert_called_once()

    def test_atomic_snapshot_bounded_even_at_capacity(self):
        rows = [record(t, "USB disconnect") for t in range(-collector.LIMIT, 0)]
        report = window(*rows)
        self.assertEqual(len(report["rows"]), 4096)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "summary.json"
            path.write_bytes(b"old")
            with path.open("rb") as old:
                collector.publish(path, report)
                self.assertEqual(old.read(), b"old")
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o640)
            self.assertLessEqual(path.stat().st_size, 128 * 1024)
            self.assertEqual(json.loads(path.read_bytes()), report)
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_user_guard_and_failed_query_invalidate_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            directory.chmod(0o750)
            path = directory / "summary.json"
            path.touch()
            with (
                patch.object(collector, "DIRECTORY", directory),
                patch.object(collector.sys, "argv", ["collector.py"]),
                patch.object(collector.os, "geteuid", return_value=0) as geteuid,
                patch.object(collector.os, "getuid", return_value=777),
                patch.object(collector.pwd, "getpwnam") as account,
                patch.object(Path, "lstat") as info,
                patch.object(Path, "read_text", return_value=BOOT),
                patch.object(collector, "collect", side_effect=ValueError) as collect,
            ):
                info.return_value.st_uid = account.return_value.pw_uid = 777
                info.return_value.st_mode = stat.S_IFDIR | 0o750
                with self.assertRaises(PermissionError):
                    collector.main()
                collect.assert_not_called()
                self.assertTrue(path.exists())
                geteuid.return_value = 777
                with self.assertRaises(ValueError):
                    collector.main()
                collect.assert_called_once()
                self.assertFalse(path.exists())

    def test_fixed_system_unit(self):
        config = ConfigParser()
        config.read([HERE / "books-kernel35.service", HERE / "books-kernel35.timer"])
        service = config["Service"]
        self.assertEqual(service["User"], "books-kernel35")
        self.assertEqual(service["SupplementaryGroups"], "systemd-journal")
        self.assertEqual(service["ReadWritePaths"], os.fspath(collector.DIRECTORY))
        self.assertEqual(service["ExecStart"],
                         "/usr/bin/python3 -I -S -B /usr/local/lib/books-kernel35/collector.py")
        self.assertEqual(config["Timer"]["Unit"], "books-kernel35.service")
        self.assertEqual(config["Timer"]["OnUnitActiveSec"], "20s")


class MetadataTests(unittest.TestCase):
    def test_hash_paths_and_scope_receipts(self):
        state = dict(started="2026-01-10T09:00:00Z", owner_pid=45, invocation_id="a"*32,
                     private="private-text")
        doc = backup_meta.make(["/private/path"], {
            "private-snapshot": {"enqueued_at": END-20.5, "comment": "private-text"},
            "expired": {"enqueued_at": END-604800}}, state, END)
        self.assertNotIn("private", json.dumps(doc))
        self.assertEqual(doc["retired"], [backup_meta.identity("/private/path")])
        self.assertEqual(doc["receipts"], {backup_meta.identity("private-snapshot"): END-21})
        self.assertEqual(doc["running"]["owner_pid"], 45)
        self.assertNotIn("unverified", doc)

    def test_invalid_proof_never_marks_a_backup_as_reported(self):
        for v in (float("nan"), True, -1, END+61, "yesterday"):
            with self.subTest(stamp=v), self.assertRaises(ValueError):
                backup_meta.make([], {"id":{"enqueued_at":v}}, {}, END)
        self.assertTrue(backup_meta.make([], {}, {"owner_pid": "abc"}, END)["unverified"])

    def test_no_access_to_media_or_docker(self):
        config = ConfigParser()
        config.read([HERE / "books-meta35.service", HERE / "books-meta35.timer"])
        self.assertIn("-/run/docker.sock", config["Service"]["InaccessiblePaths"].split())
        self.assertIn("/mnt", config["Service"]["InaccessiblePaths"].split())
        self.assertEqual(config["Service"]["ReadWritePaths"], str(backup_meta.OUT.parent))
        self.assertEqual(config["Timer"]["OnUnitActiveSec"], "30s")


if __name__ == "__main__":
    unittest.main()
