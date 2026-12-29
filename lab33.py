"""Offline test harness, never imported by the HTTP service.

Interactive commands run only on a local Docker TTY in a separate disposable
container. No PTY bridge, listening shell, inherited service settings or volumes.
"""

import argparse
import os
import secrets
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import requests
from cryptography.fernet import Fernet

import admin_web
import catalogue33
from operations22 import Operations


def check(value, error):
    if not value:
        raise RuntimeError(error)


def accounts(folder):
    """Use the actual account controller on a short-lived, newly initialized local server."""
    address = "127.0.0.1"
    with admin_web.LocalAdminServer((address, 0), admin_web.AdminHandler) as server:
        server.cookie_secure = False
        server.allowed = admin_web.allowed_hosts(address)
        server.auth = admin_web.Auth(str(folder))
        server.static = Path(__file__).parent / "admin_static"
        server.operations = Operations(folder / "ops", Fernet.generate_key())
        server.store = None
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.04}, daemon=True)
        worker.start()
        try:
            url = f"http://{address}:{server.server_port}"
            with requests.Session() as s:
                s.trust_env = False

                def get():
                    r = s.get(url + "/api/session", timeout=3)
                    r.raise_for_status()
                    return r.json()

                def post(path, **values):
                    r = s.post(
                        url + path,
                        json=values,
                        headers={"Origin": url, "X-CSRF-Token": s.cookies["sync_admin_csrf"]},
                        timeout=5,
                    )
                    r.raise_for_status()

                check(not get()["initialized"], "Es ist nur ein leerer Speicher zulässig.")
                password = secrets.token_urlsafe(32)
                post(
                    "/api/setup",
                    username="testaccount",
                    password=password,
                    confirmation=password,
                    token=(folder / "web-auth/setup-token").read_text().strip(),
                )

                def mode(flag):
                    post(
                        "/api/account",
                        password=password,
                        confirm=True,
                        action="identity25",
                        minutes=10,
                        loopback32=flag,
                    )
                    s.cookies.clear()
                    return get()

                state = mode(True)
                check("automatic31" in state.get("providers", {}), "Lokale Anmeldung nicht verfügbar")
                post("/api/identity/start", kind="automatic31")
                check(get()["authenticated"], "Testzugang fehlgeschlagen")
                state = mode(False)
                check(
                    not state["authenticated"] and "automatic31" not in state.get("providers", {}),
                    "Passwortmodus nicht wieder aktiv",
                )
                post("/api/login", username="testaccount", password=password)
                check(get()["authenticated"], "Passwortanmeldung nach Abschalten fehlgeschlagen")
        finally:
            server.shutdown()
            worker.join(timeout=3)


def demo_library(folder):
    """The example media is generated locally. No fingerprinting or lookup plugins."""
    for name in ("config", "music", "inbox"):
        (folder / name).mkdir(mode=0o700)
    env = dict(
        PATH=os.environ["PATH"],
        HOME=str(folder),
        BEETSDIR=str(folder / "config"),
        LANG="C.UTF-8",
        TERM="xterm",
        PYTHONDONTWRITEBYTECODE="1",
    )
    (folder / "config/config.yaml").write_text(
        "directory: ~/music\nlibrary: ~/library.db\nplugins: [inline]\n"
        "item_fields:\n  track_label: 'str(track).zfill(2) + \" - \" + title.upper()'\n"
        "import:\n  write: no\n  copy: no\n  autotag: no\n",
        encoding="utf-8",
    )
    for number in (1, 2):
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency={330 * number}:duration=1",
                "-metadata",
                "artist=Audio Lab",
                "-metadata",
                "album=Preview",
                "-metadata",
                f"title=Probe {number}",
                "-metadata",
                f"track={number}",
                str(folder / f"music/{number}.flac"),
            ],
            env=env,
            check=True,
            timeout=20,
        )
    subprocess.run(
        ["beet", "import", "-A", "-C", "-W", str(folder / "music")],
        env=env,
        check=True,
        stdin=subprocess.DEVNULL,
        timeout=25,
        capture_output=True,
    )
    titles = subprocess.check_output(["beet", "ls", "-f", "$track_label"], env=env, text=True, timeout=10)
    check(sorted(titles.strip().splitlines()) == ["01 - PROBE 1", "02 - PROBE 2"], "Beets-Testdaten prüfen")
    return env


def terminal():
    # Terminal lifecycle from beets-flask terminal.py (MIT). Docker owns the
    # local PTY and its size. No browser or socket is connected to that PTY.
    check(sys.stdin.isatty() and sys.stdout.isatty(), "Lokales Terminal erforderlich")
    check(
        Path("/.dockerenv").is_file()
        and os.geteuid() != 0
        and Path("/sys/class/net").is_dir()
        and set(os.listdir("/sys/class/net")) == {"lo"}
        and os.statvfs("/").f_flag & os.ST_RDONLY
        and not Path("/var/run/docker.sock").exists(),
        "Nur im isolierten Testcontainer ohne Netzwerk verfügbar",
    )
    with tempfile.TemporaryDirectory(dir="/tmp") as name:
        env = demo_library(Path(name))
        print("Temporäre Beets-Bibliothek · beet ls · beet stats · exit", flush=True)
        return subprocess.call(["/bin/sh", "-i"], cwd=name, env=env)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("check", "terminal"), default="check", nargs="?")
    if parser.parse_args().mode == "terminal":
        return terminal()
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        accounts(folder)
        print("Lokaler Testzugang und Rückkehr zur Passwortanmeldung geprüft.")
        demo_library(folder)
        print("Beets und zwei lokal erzeugte Testsignale geprüft.")
        for row in catalogue33.run({}):
            check(row["passed"], row["name"])
            print(row["name"], "·", row["details"])
    if (Path(__file__).parent / "test_catalogue33.py").is_file():
        import unittest

        suite = unittest.defaultTestLoader.loadTestsFromNames(
            [
                "test_catalogue33",
                "test_inventory33",
                "test_library33",
                "test_music_blocks33",
                "test_care33",
                "test_providers32",
                "test_connections34",
                "test_care34",
                "test_library34",
                "test_ntfy35",
                "test_ntfy_host35",
                "test_ntfy_apps35",
                "test_ntfy_inputs35",
                "test_releases35",
                "test_night36",
                "test_media_plan36",
                "test_media_adapter36",
                "test_host36",
                "test_probe36",
                "test_protection36",
                "test_protected37",
                "test_host38",
                "test_images38",
                "test_ntfy_receipts38",
                "test_costs46",
                "test_music_pipeline46",
                "test_library47",
                "test_media48",
                "test_attention49",
                "test_safety50",
                "test_recovery50",
            ]
        )
        result = unittest.TextTestRunner(verbosity=1).run(suite)
        check(result.wasSuccessful() and not result.skipped, "Tests fehlgeschlagen oder ausgelassen.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
