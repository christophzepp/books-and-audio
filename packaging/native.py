"""Install or run Books & Audio as an unprivileged user process, without Docker.

The service lifecycle follows Cleanuparr docs/docs/installation/detailed.mdx.
See third_party/care/cleanuparr/LICENSE. Use a pre-provisioned Python, Node and
Beets toolchain. This installer never fetches code or runs package managers.
"""

import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import time

PACKAGE = Path(__file__).resolve().parent
CODE = PACKAGE.parent
ROOT = CODE.parent
UNIT = "books-audio-native.service"
NODE = Path("third_party/arr-mcp")
RUNTIME = "native-runtime.json"
TOOLS = ("node", "ffmpeg", "ffprobe", "rsgain")


def absolute(value):
    path = Path(value)
    if not path.is_absolute() or path == Path("/") or ".." in path.parts:
        raise ValueError(
            "Absoluten Pfad zu einem Unterverzeichnis oder Programm angeben"
        )
    # Keep unit syntax and the executable search path unambiguous. Never quote a shell command.
    if not str(path).isprintable() or re.search(r"""[%$"'\\:]|@[A-Z]+@""", str(path)):
        raise ValueError("Der Pfad enthält ein unzulässiges Sonderzeichen")
    return path


def trusted(value, *, directory=False, executable=False, private=False):
    """Check both the supplied executable and the destination of venv links."""
    path = absolute(value)
    if not executable and path.is_symlink():
        raise ValueError("Keine Verknüpfungen im Daten- oder Programmverzeichnis")
    for p in (path, path.resolve(strict=True)):
        info = p.stat()
        if info.st_uid not in (0, os.getuid()) or info.st_mode & 0o022:
            raise ValueError(
                "Nur eigene oder systemverwaltete Dateien ohne fremden Schreibzugriff verwenden"
            )
        if private and (info.st_uid != os.getuid() or info.st_mode & 0o077):
            raise ValueError(
                "Private Verzeichnisse und Dateien benötigen 0700 bzw. 0600"
            )
        if directory and not stat.S_ISDIR(info.st_mode):
            raise ValueError("Verzeichnis fehlt")
        if not directory and not stat.S_ISREG(info.st_mode):
            raise ValueError("Reguläre Datei fehlt")
        if executable and not os.access(p, os.X_OK):
            raise ValueError("Programm nicht ausführbar")
        # A writable parent allows another user to substitute the validated command.
        for parent in p.parents:
            s = parent.stat()
            if s.st_uid not in (0, os.getuid()):
                raise ValueError("Unbekannter Eigentümer im Programm- oder Datenpfad")
            if s.st_mode & 0o022 and not (s.st_uid == 0 and s.st_mode & stat.S_ISVTX):
                # Homebrew's admin group owns the Cellar on macOS. It is not a
                # systemd installation target, but can prepare and test a local tree.
                if (
                    sys.platform == "darwin"
                    and parent == Path("/opt/homebrew/Cellar")
                    and not s.st_mode & 0o002
                ):
                    continue
                raise ValueError(
                    f"Übergeordnetes Verzeichnis ist fremd beschreibbar ({parent})"
                )
    return path


def validate(cfg):
    if type(cfg.get("port")) is not int or not 1024 <= cfg["port"] <= 65535:
        raise ValueError("Port zwischen 1024 und 65535 wählen")
    for name in ("python", "node", "ffmpeg", "ffprobe"):
        trusted(cfg[name], executable=True)
    if cfg.get("rsgain"):
        trusted(cfg["rsgain"], executable=True)
    base = trusted(cfg["beets"], directory=True)
    trusted(base / "pyvenv.cfg")
    trusted(base / "bin", directory=True)
    trusted(base / "bin/python3", executable=True)
    trusted(base / "bin/beet", executable=True)
    return cfg


def environment(root, cfg, *, headless=False):
    """The service and probes share a fresh allowlist, never the caller's environment."""
    data = root / "data"
    state = data / "state"
    home = data / "home"
    env = dict(
        HOME=home,
        TMPDIR=data / "tmp",
        LANG="C.UTF-8",
        TZ="UTC",
        PATH=str(root / "tools") + ":/usr/bin:/bin",
        PYTHONNOUSERSITE="1",
        PYTHONDONTWRITEBYTECODE="1",
        PYTHONUNBUFFERED="1",
        OPENBLAS_NUM_THREADS="1",
        OMP_NUM_THREADS="1",
        ADMIN_HOST="127.0.0.1",
        ADMIN_ALLOWED_HOSTS=f"localhost:{cfg['port']},127.0.0.1:{cfg['port']}",
        ADMIN_PORT=cfg["port"],
        ADMIN_STATE_DIR=state,
        ADMIN_KEY_FILE=data / "keys/secret.key",
        BA22_CONFIG=data / "installation/current",
        BA22_STATE=state,
        BA22_ROOT=state / "automation22",
        BOOK_PROGRESS_ADMIN_CONTROL="1",
        BA22_HOST_SOCKET=data / "inactive/agent.sock",
        BA_MUSIC_STAGE=data / "music-stage",
        BA_BEETS_VENV=cfg["beets"],
        BEETSDIR=home / "beets",
        BEETSFLASKDIR=home / "beets-flask",
        SERIES_STATE=state / "series-status",
        SERIES_SETTINGS=state / "series-control/settings.json",
        SERIES_DRAMA_MOUNT=data / "series-write",
        SERIES_INTAKE_ROOT=data / "series-intake",
    )
    if headless:
        env["BA_HEADLESS"] = "1"
    return {k: str(v) for k, v in env.items()}


def execute(env, code, args, *, name, body=None):
    try:
        p = subprocess.run(
            args,
            cwd=code,
            env=env,
            input=body or b"",
            capture_output=True,
            timeout=35,
            check=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        # Never echo third-party stderr, the local environment or the setup code.
        raise ValueError("Prüfung fehlgeschlagen: " + name) from exc
    return p.stdout


def dependencies(root, cfg):
    """Exercise all runtimes offline, including arr-mcp's complete registry."""
    code = root / "code"
    env = environment(root, cfg)
    py = cfg["python"]
    venv = Path(cfg["beets"])

    def check(title, *args, body=None):
        return execute(env, code, args, name=title, body=body)

    check(
        "Python ab 3.12 mit Programmabhängigkeiten",
        py,
        "-I",
        "-B",
        "-c",
        "import sys,sqlite3,requests,cryptography,mutagen,yaml;sys.exit(0 if sys.version_info>=(3,12) else 1)",
    )
    check(
        "Beets-Modul",
        venv / "bin/python3",
        "-I",
        "-B",
        "-c",
        "import beets,beets.library",
    )
    check("Beets-Befehlszeile", venv / "bin/beet", "version")
    for name in ("ffmpeg", "ffprobe"):
        if not check(name, cfg[name], "-version").startswith(
            name.encode() + b" version "
        ):
            raise ValueError("Ungeeignete Audio-Laufzeit")
    if cfg.get("rsgain"):
        check("rsgain", cfg["rsgain"], "--version")
    version = check("Node.js", cfg["node"], "--version")
    major = re.fullmatch(rb"v([0-9]+)\.[0-9]+\.[0-9]+\s*", version)
    if not major or int(major[1]) < 24:
        raise ValueError("Node.js ab Version 24 verwenden")
    result = execute(
        dict(env, LOG_LEVEL="silent", NODE_ENV="production"),
        code,
        [cfg["node"], NODE / "books.mjs"],
        body=b'{"action":"info"}',
        name="arr-mcp",
    )
    if json.loads(result) != json.loads((code / NODE / "surface.json").read_text()):
        raise ValueError("Unerwartete Medienwerkzeuge")
    check("Originalquellen", py, "-B", "originals23.py")


def copy_modules(src, code):
    """Install only the production npm tree provisioned next to the identical lockfile."""
    src = trusted(src, directory=True)
    if (
        src.name != "node_modules"
        or (code / NODE / "package-lock.json").read_bytes()
        != trusted(src.parent / "package-lock.json").read_bytes()
    ):
        raise ValueError("Das Node-Paket passt nicht zum ausgelieferten Lockfile")
    expected = json.loads((code / NODE / "package-lock.json").read_text())["packages"]
    actual = json.loads(trusted(src / ".package-lock.json").read_text())["packages"]
    for key, pkg in actual.items():
        locked = expected.get(key, {})
        if (
            not key.startswith("node_modules/")
            or not locked.get("integrity")
            or any(locked.get(k) != pkg.get(k) for k in ("integrity", "version"))
        ):
            raise ValueError("Abweichende Node-Abhängigkeiten")
    if not all("node_modules/" + k in actual for k in expected[""]["dependencies"]):
        raise ValueError("Node-Abhängigkeiten fehlen")

    def skip(folder, names):
        for name in names:
            if name == ".bin":
                continue
            p = Path(folder) / name
            if p.is_symlink() or not (p.is_dir() or p.is_file()):
                raise ValueError("Keine fremden Verknüpfungen in den Node-Modulen")
            s = p.stat()
            if s.st_uid not in (0, os.getuid()) or s.st_mode & 0o022:
                raise ValueError("Nicht vertrauenswürdiges Node-Modul")
        return {".bin"}

    shutil.copytree(src, code / NODE / "node_modules", ignore=skip)


def service(root, cfg):
    template = (PACKAGE / (UNIT + ".in")).read_text()
    for k, path in (
        ("PYTHON", cfg["python"]),
        ("CODE", root / "code"),
        ("DATA", root / "data"),
    ):
        template = template.replace("@" + k + "@", str(absolute(path)))
    if re.search(r"@[A-Z]+@", template):
        raise ValueError("Dienstvorlage unvollständig")
    return template


def install(root, cfg, modules, *, mac=False):
    """Build a pristine installation. Never reset an existing installation on error."""
    import importlib.util

    root = absolute(root)
    if root.is_relative_to(CODE):
        raise ValueError("Neues Ziel außerhalb des Programmordners wählen")
    validate(cfg)
    root.parent.mkdir(parents=True, exist_ok=True)
    trusted(root.parent, directory=True)
    root.mkdir(mode=0o700)
    try:
        code = root / "code"
        data = root / "data"
        tools = root / "tools"
        tools.mkdir(mode=0o700)
        for folder in (
            "home/beets",
            "home/beets-flask",
            "tmp",
            "music-stage",
            "state/control",
            "keys",
            "installation",
            "series-write",
            "series-intake",
        ):
            (data / folder).mkdir(parents=True, mode=0o700)
        for binary in TOOLS:
            if cfg.get(binary):
                (tools / binary).symlink_to(cfg[binary])
        (tools / "beet").symlink_to(Path(cfg["beets"]) / "bin/beet")
        spec = importlib.util.spec_from_file_location(
            "ba_native_export", PACKAGE / "bundle.py"
        )
        bundle = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bundle)
        bundle.export(CODE, code)
        copy_modules(modules, code)
        dependencies(root, cfg)
        env = environment(root, cfg)
        execute(
            env,
            code,
            [cfg["python"], "-B", "versions25.py", "--build"],
            name="Programmdateien",
        )
        execute(
            env,
            code,
            [
                cfg["python"],
                "-B",
                "-c",
                "from pathlib import Path;from dockge_init import prepare;import os;"
                "prepare(Path(os.environ['BA22_CONFIG']).parent,Path(os.environ['ADMIN_KEY_FILE']).parent,Path(os.environ['BA22_STATE']))",
            ],
            name="Getrennter Erststart",
        )
        (root / RUNTIME).write_text(json.dumps(cfg, sort_keys=True))
        (root / RUNTIME).chmod(0o600)
        if not mac:
            (root / UNIT).write_text(service(root, cfg))
    except BaseException:
        # Only a new directory created by this invocation, before activation.
        shutil.rmtree(root)
        raise
    return root / ("code/packaging/native.py" if mac else UNIT)


def loaded():
    """Never recreate missing keys, state or configuration at runtime."""
    trusted(ROOT, directory=True, private=True)
    trusted(CODE, directory=True, private=True)
    cfg = validate(json.loads(trusted(ROOT / RUNTIME, private=True).read_text()))
    tools = trusted(ROOT / "tools", directory=True, private=True)
    for name in (*TOOLS, "beet"):
        expected = Path(cfg["beets"]) / "bin/beet" if name == "beet" else cfg.get(name)
        if (
            expected
            and trusted(tools / name, executable=True).resolve()
            != Path(expected).resolve()
        ):
            raise ValueError("Werkzeugpfade stimmen nicht mit der Installation überein")
    data = trusted(ROOT / "data", directory=True, private=True)
    for folder in (
        "home",
        "tmp",
        "music-stage",
        "state",
        "state/control",
        "installation",
        "installation/current",
        "keys",
    ):
        trusted(data / folder, directory=True, private=True)
    config = data / "installation/current"
    for file in ("config.json", "credentials.enc", "secret.key"):
        trusted(config / file, private=True)
    db = trusted(data / "state/control/admin.sqlite", private=True)
    if (
        db.stat().st_size == 0
        or trusted(data / "keys/secret.key", private=True).read_bytes()
        != (config / "secret.key").read_bytes()
    ):
        raise ValueError("Ungültige Datenbank oder abweichende Installationsschlüssel")
    return cfg


def active(headless):
    """Reject the previous supervisor's fresh-looking heartbeats after a restart."""
    try:
        with trusted(ROOT / "data/start.lock", private=True).open("rb") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                pass
            else:
                return False
            info = json.loads(f.read(256))
            if info["headless"] != headless or not 1 <= info["pid"] < 2**31:
                return False
            os.kill(info["pid"], 0)
            return (ROOT / "data/state/last-run.json").stat().st_mtime_ns >= info[
                "started"
            ]
    except (OSError, ValueError, TypeError, KeyError):
        return False


def start(command, headless):
    cfg = loaded()
    env = environment(ROOT, cfg, headless=headless)
    py = cfg["python"]
    if command in ("health", "wait-ready"):
        end = time.monotonic() + (65 if command == "wait-ready" else 0)
        while True:
            if active(headless):
                result = subprocess.run(
                    [py, "-B", "runtime22.py", "--health"],
                    cwd=CODE,
                    env=env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=20,
                )
                if result.returncode == 0 and active(headless):
                    return 0
            if time.monotonic() >= end:
                print("Funktionsprüfung noch nicht erfolgreich.", file=sys.stderr)
                return 1
            time.sleep(1)
    if command == "setup-code":
        if not sys.stdout.isatty():
            raise ValueError("Einrichtungscode nur im lokalen Terminal anzeigen")
        path = ROOT / "data/state/web-auth/setup-token"
        if not path.exists():
            raise ValueError("Keine ausstehende Einrichtung")
        data = trusted(path, private=True).read_text().strip()
        if not re.fullmatch(r"[a-zA-Z0-9_-]{43}", data):
            raise ValueError("Ungültiger Einrichtungscode")
        print(data)
        return 0
    execute(env, CODE, [py, "-B", "versions25.py", "--check"], name="Programmdateien")
    dependencies(ROOT, cfg)
    if command == "check":
        print("Programm-, Daten- und Werkzeugprüfung bestanden.")
        return 0
    # Guard the complete supervisor lifetime, including concurrent manual starts.
    fd = os.open(
        ROOT / "data/start.lock", os.O_RDWR | os.O_NOFOLLOW | os.O_CREAT, 0o600
    )
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
        ):
            raise ValueError("Ungültige Startsperre")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Benutzerdienst läuft bereits") from None
        os.ftruncate(fd, 0)
        os.write(
            fd,
            json.dumps(
                dict(pid=os.getpid(), started=time.time_ns(), headless=headless)
            ).encode(),
        )
        os.fsync(fd)
        os.set_inheritable(fd, True)
        os.chdir(CODE)
        os.execve(py, [py, "-B", "runtime22.py"], env)
    finally:
        os.close(fd)


def deploy(args):
    if args.command == "stage":
        target = absolute(args.destination)
        unit_path = None
    else:
        if sys.platform != "linux":
            raise ValueError("Die Benutzerinstallation erfordert Linux mit systemd")
        import pwd

        home = trusted(pwd.getpwuid(os.getuid()).pw_dir, directory=True)
        target = home / ".local/share/books-audio-native"
        config = absolute(os.getenv("XDG_CONFIG_HOME") or home / ".config")
        unit_path = config / "systemd/user" / UNIT
        if unit_path.exists() or unit_path.is_symlink():
            raise ValueError("Benutzerdienst bereits vorhanden")
        unit_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        trusted(unit_path.parent, directory=True)
        control = trusted("/usr/bin/systemctl", executable=True)
    cfg = {"python": args.python, "beets": args.beets_venv, "port": args.port}
    for name in TOOLS:
        value = getattr(args, name)
        if value:
            cfg[name] = value
    unit = install(target, cfg, args.node_modules)
    if unit_path is None:
        print(f"Lokales Paket vorbereitet ({unit}). Kein Dienst eingerichtet.")
        return 0
    with unit_path.open("xb") as file:
        file.write(unit.read_bytes())
        file.flush()
        os.fsync(file.fileno())
    # No automatic start. The user can inspect the unit before enabling it.
    subprocess.run([control, "--user", "daemon-reload"], check=True, timeout=30)
    print("Benutzerdienst installiert. Zum Starten ausführen:")
    print("systemctl --user enable --now " + UNIT)
    print("Adresse: http://127.0.0.1:" + str(args.port) + "/")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("install", "stage"):
        sub = commands.add_parser(
            name,
            help="Linux-Benutzerdienst installieren"
            if name == "install"
            else "Nur in ein neues Testverzeichnis kopieren",
        )
        if name == "stage":
            sub.add_argument("destination", type=Path)
        sub.add_argument("--python", default=sys.executable)
        sub.add_argument("--beets-venv", required=True)
        for tool in TOOLS:
            fallback = shutil.which(tool, path="/usr/local/bin:/usr/bin:/bin")
            sub.add_argument(
                "--" + tool,
                default=fallback,
                required=tool != "rsgain" and not fallback,
            )
        sub.add_argument(
            "--node-modules", default=CODE / NODE / "node_modules", type=Path
        )
        sub.add_argument("--port", default=8790, type=int)
    for name in ("check", "health", "wait-ready", "run", "setup-code"):
        sub = commands.add_parser(name)
        if name in ("health", "wait-ready", "run"):
            sub.add_argument(
                "--headless", action="store_true", help="Ohne Webserver ausführen"
            )
    args = parser.parse_args()
    if os.getuid() == 0 or os.getuid() != os.geteuid():
        parser.error("Benutzerkonto ohne sudo verwenden")
    try:
        os.umask(0o077)
        if args.command in ("stage", "install"):
            return deploy(args)
        return start(args.command, getattr(args, "headless", False))
    except (ValueError, OSError, KeyError, subprocess.SubprocessError) as exc:
        print(f"Books & Audio · {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
