"""Beets-Flask launch options for the private music worker.
Inputs are service-owner mounted files. No startup code from the GUI.
"""

import hashlib
import logging
import os
import re
import shutil
import subprocess
import tempfile
from logging.handlers import RotatingFileHandler
from pathlib import Path


def root():
    return Path(os.environ.get("BA22_ROOT", "/admin-state/automation22")) / "beets25"


def trusted(value, *, directory=False, symlink=False):
    """Only the stack owner can designate an installation or configuration."""
    path = Path(value)
    if (
        not path.is_absolute()
        or ".." in path.parts
        or path == Path("/")
        or (path.is_symlink() and not symlink)
    ):
        raise ValueError("Absoluten, vertrauenswürdigen Hostpfad angeben")
    try:
        info = path.stat()
        if info.st_uid not in (0, os.getuid()) or info.st_mode & 0o022:
            raise ValueError("Nur vom Host verwaltete Dateien verwenden")
        if not (path.is_dir() if directory else path.is_file()):
            raise ValueError("Datei oder Ordner im Container fehlt")
    except OSError:
        raise ValueError("Freigegebenen Pfad im Container prüfen") from None
    return path


def runtime(key):
    """Tubifarry BeetsSettings/StreamripIndexerSettings.InstallDirectory.

    Select a pre-provisioned environment. No network installation, script
    download or command line arguments from the administration interface.
    """
    if key not in ("BA_BEETS_VENV", "BA_STREAMRIP_VENV"):
        raise ValueError("Laufzeit nicht zugelassen")
    base = trusted(os.environ.get(key, ""), directory=True)
    trusted(base / "pyvenv.cfg")
    tools = trusted(base / "bin", directory=True)
    python = trusted(tools / "python3", symlink=True)
    if not os.access(python, os.X_OK):
        raise ValueError("Keine ausführbare Python-Laufzeit")
    if key == "BA_BEETS_VENV":
        beet = trusted(tools / "beet")
        if not os.access(beet, os.X_OK):
            raise ValueError("Beets in der ausgewählten Umgebung fehlt")
    return python


def env():
    import beets31_packages
    result = beets31_packages.env()
    for key in ("BEETSDIR", "BEETSFLASKDIR", "BEETSFLASKLOG", "LOG_LEVEL_BEETSFLASK", "LOG_LEVEL_OTHERS"):
        if os.getenv(key):
            result[key] = os.environ[key]
    if os.getenv("BA_BEETS_CONFIG"):
        config = trusted(os.environ["BA_BEETS_CONFIG"])
        if config.suffix.lower() not in (".yaml", ".yml") or not 0 < config.stat().st_size <= 262144:
            raise ValueError("Beets-Konfiguration als YAML angeben")
        result["BA_BEETS_CONFIG"] = str(config)
    plugins = root() / "plugins"
    site = plugins / "current"
    if os.getenv("BA_BEETS_PLUGINS") == "1" and site.is_file() and not site.is_symlink():
        tag = site.read_text().strip()
        if re.fullmatch("[a-f0-9]{64}", tag) and (plugins / tag).is_dir():
            result["PYTHONPATH"] = str(plugins / tag)
    return result


def identity():
    uid = os.getenv("USER_ID", os.getenv("PUID"))
    gid = os.getenv("GROUP_ID", os.getenv("PGID"))
    groups = os.getenv("EXTRA_GROUPS", "")
    if not (uid or gid or groups):
        return {}
    if (
        not uid
        or not gid
        or not uid.isdecimal()
        or not gid.isdecimal()
        or not 1 <= int(uid) < 2**31
        or not 1 <= int(gid) < 2**31
    ):
        raise ValueError("USER_ID und GROUP_ID gemeinsam und ohne root angeben.")
    extra = []
    for group in groups.split(",") if groups else ():
        if not re.fullmatch(r"[\w-]+:[1-9]\d{0,8}", group):
            raise ValueError("Zusatzgruppe als Name:GID angeben.")
        extra.append(int(group.split(":")[1]))
    if (int(uid), int(gid)) == (os.getuid(), os.getgid()) and set(extra) <= set(os.getgroups()):
        return {}
    if os.getuid() != 0:
        raise ValueError("Im Container user und group_add auf die genehmigten Kennungen setzen.")
    return {"user": int(uid), "group": int(gid), "extra_groups": extra}


def install():
    # A host operator can mount a locked requirements file and trusted offline
    # wheelhouse. No unpinned network downloads, no elevated package manager.
    if os.getenv("BA_BEETS_PLUGINS") != "1":
        return
    base = Path(os.environ["BEETSFLASKDIR"])
    lock = base / "requirements.txt"
    if not lock.is_file() or lock.is_symlink() or lock.stat().st_size > 131072:
        raise ValueError("Pluginliste prüfen.")
    data = lock.read_text()
    for line in data.splitlines():
        if (
            line.strip()
            and not line.startswith("#")
            and not re.fullmatch(r"[A-Za-z0-9_.-]+==[A-Za-z0-9_.+-]+(?: --hash=sha256:[a-f0-9]{64})+", line)
        ):
            raise ValueError("Jedes Paket mit Version und SHA-256 angeben.")
    tag = hashlib.sha256(data.encode()).hexdigest()
    directory = root() / "plugins"
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    if directory.is_symlink():
        raise ValueError
    with tempfile.TemporaryDirectory(dir=directory) as work:
        work = Path(work)
        if not (directory / tag).exists():
            (work / "requirements.txt").write_text(data)
            subprocess.run(
                [
                    str(runtime("BA_BEETS_VENV"))
                    if os.getenv("BA_BEETS_VENV")
                    else shutil.which("python3") or "python3",
                    "-I",
                    "-m",
                    "pip",
                    "--isolated",
                    "install",
                    "--no-index",
                    "--only-binary=:all:",
                    "--require-hashes",
                    "--disable-pip-version-check",
                    "--no-deps",
                    "--find-links",
                    str(base / "wheels"),
                    "--target",
                    str(work / "libs"),
                    "-r",
                    str(work / "requirements.txt"),
                ],
                check=True,
                timeout=180,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            (work / "libs").rename(directory / tag)
        (work / "active").write_text(tag)
        os.replace(work / "active", directory / "current")


def initialize():
    import beets31_packages
    beets31_packages.install()
    install()
    logger = logging.getLogger("books.beets")
    logger.setLevel(os.getenv("LOG_LEVEL_BEETSFLASK", "INFO").upper())
    logging.getLogger().setLevel(os.getenv("LOG_LEVEL_OTHERS", "WARNING").upper())
    if os.getenv("BEETSFLASKLOG"):
        path = Path(os.environ["BEETSFLASKLOG"])
        if not path.is_absolute() or path.is_symlink() or path.suffix != ".log":
            raise ValueError("Protokollpfad prüfen.")
        h = RotatingFileHandler(path, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8")
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        logging.getLogger().addHandler(h)
        logger.info("Beets bereit")
