"""Local user-observer protocol tests. The systemd and ntfy probes are never run."""

import json
import os
from pathlib import Path
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from host_ntfy35 import observer36
import night_host36
import ntfy_host35
import maintenance22


HERE = Path(__file__).absolute().parent


def dispatch(observer, **request):
    return observer36.dispatch(observer, json.dumps(request).encode())


class ObservationProtocol(unittest.TestCase):
    def setUp(self):
        self.observer = ntfy_host35.Observer({"ntfy35": {"enabled": ["disk"]}})
        self.observer.night36 = None

    def test_exact_status_does_not_expose_execution_capabilities(self):
        self.assertEqual(dispatch(self.observer, op="status"), {})
        self.assertEqual(dispatch(self.observer, op="night36"), {})
        self.observer.night36 = Mock(return_value={"version": 1})
        status = dispatch(self.observer, op="status")
        self.assertEqual(status, {"night36": True})
        self.assertFalse(maintenance22.safe(status, 1000))
        self.observer.night36.assert_not_called()
        self.assertEqual(dispatch(self.observer, op="night36"), {"version": 1})
        self.observer.night36.assert_called_once_with()
        self.assertFalse(self.observer.work)

    def test_malformed_frames_and_command_arguments_have_no_effect(self):
        self.observer.night36 = Mock()
        self.observer.request = Mock()
        for req in (
            {"op": "status", "id": 0}, {"op": "night36", "path": "any"},
            {"op": "night36", "key": "docker"}, {"op": "night36", "since": 0},
            {"op": "execute"}, {"op": "result"}, {"op": "replacement"},
            {"op": "ntfy35", "key": "night36"}, {"op": "ntfy35", "key": "disk", "since": 0},
            {"op": "ntfy35", "key": "storage", "since": True},
        ):
            self.assertEqual(dispatch(self.observer, **req), {})
        with self.assertRaises(ValueError):
            observer36.dispatch(self.observer, b'{"op":"status","op":"night36"}')
        self.observer.request.assert_not_called()
        self.observer.night36.assert_not_called()

    def test_ntfy_retains_its_own_allowlist(self):
        self.assertEqual(dispatch(self.observer, op="ntfy35", key="docker"), {"state": "disabled"})
        self.observer.request = Mock(return_value={"state": "pending"})
        self.assertEqual(dispatch(self.observer, op="ntfy35", key="disk"), {"state": "pending"})
        self.observer.request.assert_called_once_with({"op": "ntfy35", "key": "disk"})

    def test_private_socket_accepts_a_single_same_user_request(self):
        self.observer.night36 = Mock(return_value={"version": 1, "timers": {}})
        server, client = socket.socketpair()
        with server, client, patch.object(observer36, "peer_uid", return_value=os.getuid()):
            client.settimeout(1)
            client.sendall(b'{"op":"night36"}\n')
            observer36.handle(server, self.observer)
            self.assertEqual(json.loads(client.recv(1024)), {"version": 1, "timers": {}})
        self.observer.night36.assert_called_once_with()

    def test_foreign_uid_multiple_frames_and_truncation_are_rejected(self):
        self.observer.night36 = Mock()
        peer = Mock()
        with patch.object(observer36, "peer_uid", return_value=os.getuid() + 1):
            observer36.handle(peer, self.observer)
        peer.recv.assert_not_called()
        with patch.object(observer36, "peer_uid", return_value=os.getuid()):
            for frame in (b'{"op":"night36"}\n{}\n', b'{"op":"night36"}', b"x"*512):
                peer.recv.side_effect = [frame, b""]
                observer36.handle(peer, self.observer)
        peer.sendall.assert_not_called()
        self.observer.night36.assert_not_called()

    def test_root_cannot_start_service(self):
        with patch.object(observer36, "UID", 0), self.assertRaises(PermissionError):
            observer36.load(HERE)


class ObserverSettings(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        (self.base / "socket").mkdir(mode=0o700)
        for src in (HERE / "host_ntfy35" / "observer36.py", HERE / "ntfy_host35.py",
                    HERE / "ntfy_apps35.py", HERE / "ntfy_inputs35.py", HERE / "night_host36.py"):
            target = self.base / src.name
            shutil.copyfile(src, target)
            target.chmod(0o600)
        self.file = self.base / "host.json"
        self.config = {"ntfy35": {"enabled": ["disk"]}}
        self.enterContext(patch.object(sys, "path", sys.path.copy()))
        if os.getuid() == 0:
            # Run these fixtures without changing account or actual file ownership.
            lstat = Path.lstat

            def simulated_user(path):
                info = list(lstat(path))
                info[stat.ST_UID] = 1000
                return os.stat_result(info)

            self.enterContext(patch.object(observer36, "UID", 1000))
            self.enterContext(patch.object(os, "getuid", return_value=1000))
            self.enterContext(patch.object(os, "geteuid", return_value=1000))
            self.enterContext(patch.object(Path, "lstat", simulated_user))

    def load(self):
        self.file.write_text(json.dumps(self.config))
        self.file.chmod(0o600)
        return observer36.load(self.base)

    def test_explicit_opt_in_only_and_no_result_files(self):
        self.config["ntfy35"]["night36"] = True
        self.assertEqual(dispatch(self.load(), op="status"), {})
        self.config["night36"] = True
        with patch.object(night_host36, "snapshot", return_value={"version": 1}) as reader:
            observer = self.load()
            before = set(self.base.iterdir())
            self.assertEqual(dispatch(observer, op="status"), {"night36": True})
            self.assertEqual(dispatch(observer, op="night36"), {"version": 1})
            reader.assert_called_once_with()
            self.assertEqual(set(self.base.iterdir()), before)
        for value in (1, "true", None, []):
            self.config["night36"] = value
            with self.assertRaises(ValueError):
                self.load()

    def test_optional_reader_must_be_private_when_enabled(self):
        path = self.base / "night_host36.py"
        self.config["night36"] = True
        path.chmod(0o644)
        with self.assertRaises(PermissionError):
            self.load()
        path.unlink()
        with self.assertRaises(FileNotFoundError):
            self.load()
        path.symlink_to(self.base / "ntfy_apps35.py")
        with self.assertRaises(PermissionError):
            self.load()
        self.config["night36"] = False
        self.assertEqual(dispatch(self.load(), op="night36"), {})

    def test_existing_protected_ntfy_sources_come_from_local_configuration(self):
        self.config["ntfy35"] = dict(enabled=["kopia", "sabnzbd", "storage"], kernel_summary=True,
                                     kopia=dict(protected_summary=True, sources={"/data": "A"},
                                                summary_sources=["/data"], discover_extra=True),
                                     sabnzbd=dict(container_history=True))
        observer = self.load()
        self.assertEqual(observer.cfg["kopia"], self.config["ntfy35"]["kopia"])
        self.assertTrue(observer.cfg["sabnzbd"]["container_history"])
        self.assertTrue(observer.cfg["kernel_summary"])
        self.config["ntfy35"]["kopia"]["protected_summary"] = False
        with self.assertRaises(ValueError):
            self.load()

    @unittest.skipIf(os.getuid() == 0, "CLI requires a real unprivileged user")
    def test_isolated_cli_checks_files_without_opening_a_listener(self):
        self.config["night36"] = True
        self.load()
        check = subprocess.run([sys.executable, "-ISB", "observer36.py", "--check"],
                               cwd=self.base, capture_output=True, text=True, check=True)
        self.assertEqual(check.stdout.strip(), "Konfiguration OK")
        self.assertFalse(list((self.base / "socket").iterdir()))


if __name__ == "__main__":
    unittest.main()
