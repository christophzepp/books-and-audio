"""Direct Mac launcher for the application bundle and portable ZIP.

Adapted from the Cleanuparr macOS bundle layout, GPLv3. No daemon registration,
Docker, privileged changes, startup items, or unconfirmed network installation.
"""

import argparse
import importlib.util
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("books_native", HERE / "native.py")
native = importlib.util.module_from_spec(spec)
spec.loader.exec_module(native)


def binary(name):
    value = os.getenv("BA_NATIVE_" + name.upper()) or shutil.which(name)
    if not value:
        raise ValueError(
            name
            + " fehlt. Bitte zuerst die Voraussetzungen in packaging/README.md prüfen."
        )
    # Homebrew exposes these binaries through symlinks in a shared bin folder.
    # Use the verified absolute target for all subsequent subprocess calls.
    target = native.absolute(value).resolve(strict=True)
    return str(native.trusted(target, executable=True))


def prepare(tools, node):
    """Build fresh, private environments once. Never modify a shared runtime."""
    if tools.exists() or tools.is_symlink():
        raise ValueError(
            "Unvollständige Laufzeit. Den vorhandenen Ordner zuerst prüfen: "
            + str(tools)
        )
    npm = binary("npm")
    if not sys.stdin.isatty() or input(
        "Python- und Node-Abhängigkeiten mit pip und npm herunterladen und privat einrichten? [j/N] "
    ).strip().lower() not in ("ja", "j"):
        raise ValueError(
            "Keine Pakete installiert. Lokale Laufzeiten gemäß README.md bereitstellen."
        )
    bootstrap = native.trusted(
        Path(sys.executable).resolve(strict=True), executable=True
    )
    tools.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    native.trusted(tools.parent, directory=True)
    tools.mkdir(mode=0o700)
    env = dict(
        os.environ,
        PATH=str(Path(node).parent) + ":" + os.environ["PATH"],
        PIP_DISABLE_PIP_VERSION_CHECK="1",
    )
    try:
        for folder, requirements in (
            ("app", ["-r", native.CODE / "requirements.txt"]),
            ("beets", ["beets>=2,<3", "pylast"]),
        ):
            target = tools / folder
            subprocess.run([bootstrap, "-I", "-m", "venv", target], env=env, check=True)
            subprocess.run(
                [target / "bin/python3", "-I", "-m", "pip", "install", *requirements],
                env=env,
                check=True,
            )
        engine = tools / "engine"
        engine.mkdir()
        for name in ("package.json", "package-lock.json"):
            shutil.copyfile(native.CODE / native.NODE / name, engine / name)
        subprocess.run(
            [npm, "ci", "--omit=dev", "--ignore-scripts", "--no-audit", "--no-fund"],
            cwd=engine,
            env=env,
            check=True,
        )
    except BaseException:
        shutil.rmtree(tools)
        raise


def setup(root):
    native.absolute(root)
    if not root.exists() and not root.is_symlink():
        tools = native.absolute(
            os.getenv("BA_MAC_TOOLS", str(root.parent / "Laufzeiten"))
        )
        python = os.getenv("BA_MAC_APP_PYTHON") or str(tools / "app/bin/python3")
        cfg = dict(
            port=int(os.getenv("BA_PORTABLE_PORT", "8790")),
            python=python,
            beets=os.getenv("BA_MAC_BEETS") or str(tools / "beets"),
        )
        for name in ("node", "ffmpeg", "ffprobe"):
            cfg[name] = binary(name)
        if shutil.which("rsgain"):
            cfg["rsgain"] = binary("rsgain")
        node_modules = Path(
            os.getenv("BA_MAC_MODULES", str(tools / "engine/node_modules"))
        )
        if (
            not Path(python).is_file()
            or not node_modules.is_dir()
            or not Path(cfg["beets"]).is_dir()
        ):
            prepare(tools, cfg["node"])
        native.install(root, cfg, node_modules, mac=True)
    native.trusted(root, directory=True, private=True)
    cfg = native.validate(
        json.loads(native.trusted(root / native.RUNTIME, private=True).read_text())
    )
    code = native.trusted(root / "code", directory=True, private=True)
    if (
        native.trusted(code / "VERSION").read_bytes()
        != (native.CODE / "VERSION").read_bytes()
    ):
        raise ValueError(
            "Hier ist eine andere Version eingerichtet. Vor einem Wechsel die privaten Daten sichern. Es wurde nichts überschrieben."
        )
    script = native.trusted(code / "packaging/native.py")
    return [cfg["python"], "-I", "-B", str(script)], cfg["port"]


def launch(root, headless=False, once=False):
    cmd, port = setup(root)
    option = ["--headless"] if headless else []
    if not headless:
        import socket

        with socket.socket() as test:
            try:
                test.bind(("127.0.0.1", port))
            except OSError:
                raise ValueError(
                    "Port belegt oder nicht verfügbar. Es wird keine fremde Oberfläche geöffnet."
                ) from None
    proc = subprocess.Popen([*cmd, "run", *option], start_new_session=True)
    try:
        end = time.monotonic() + 70
        while time.monotonic() < end:
            if proc.poll() is not None:
                raise ValueError(
                    "Start fehlgeschlagen. Programmdateien und Schlüssel prüfen."
                )
            health = subprocess.run(
                [*cmd, "health", *option],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=22,
            )
            if health.returncode == 0 and proc.poll() is None:
                break
            time.sleep(0.5)
        else:
            raise ValueError("Startprüfung fehlgeschlagen.")
        print("Books & Audio ist bereit.", flush=True)
        if once:
            return 0
        if not headless:
            url = f"http://127.0.0.1:{port}/"
            print(url, flush=True)
            subprocess.run(["/usr/bin/open", url], check=False)
            if (
                (root / "data/state/web-auth/setup-token").is_file()
                and sys.stdin.isatty()
                and sys.stdout.isatty()
            ):
                if input(
                    "Einmaligen Einrichtungscode hier anzeigen? [j/N] "
                ).strip().lower() in ("ja", "j"):
                    subprocess.run([*cmd, "setup-code"], check=True)
        print("Zum Beenden im Terminal Ctrl+C drücken.", flush=True)
        return proc.wait()
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=55)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--headless", action="store_true")
    parser.add_argument(
        "--once",
        action="store_true",
        help="Nach der Bereitschaftsprüfung ohne Browserfenster beenden",
    )
    args = parser.parse_args()
    if os.getuid() == 0 or os.getuid() != os.geteuid():
        parser.error("Ohne sudo starten")
    mode = os.getenv("BA_MAC_MODE", "Portabel")
    if mode not in ("App", "Portabel"):
        parser.error("Unbekannter Startmodus")
    location = Path.home() / "Library/Application Support/Books and Audio" / mode
    root = Path(os.getenv("BA_MAC_HOME", str(location)))
    os.umask(0o077)

    def stop(*_):
        raise KeyboardInterrupt

    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, stop)
    try:
        return launch(root, args.headless, args.once)
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as e:
        print(f"Books & Audio · {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
