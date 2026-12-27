"""Host-only provisioning. Based on TypNull/Tubifarry, Core/FFmpeg and Core/Rsgain.

Port of EnsureReadyAsync, EnsureInstalledAsync and InstallAsync. A Linux/macOS
file lock and pinned, immutable generations replace the in-process install gate,
mutable release lookup and system package operations. See CODECTOOLS25.md.
"""

import fcntl
import hashlib
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

import requests

from music_audio import Review

LIMIT = 256 * 1024 * 1024
RETRY = 15 * 60


def _config(name):
    if name not in ("ffmpeg", "ffprobe", "rsgain"):
        raise Review("Ungültiges Audioprogramm")
    tools = ("rsgain",) if name == "rsgain" else ("ffmpeg", "ffprobe")
    prefix = "BA_" + tools[0].upper()
    if os.getenv(prefix + "_AUTO_DOWNLOAD") != "1":
        raise Review("Bereitstellung nicht freigegeben")
    root = Path(os.getenv(prefix + "_DIR", ""))
    if not root.is_absolute() or not root.name or ".." in root.parts:
        raise Review("Privater Installationsordner als absoluter Pfad erforderlich")
    sources = {}
    for binary in tools:
        stem = "BA_" + binary.upper()
        url = os.getenv(stem + "_URL", "")
        pin = os.getenv(stem + "_SHA256", "").lower()
        # The host provides direct versioned paths. No release discovery or
        # bearer credentials, redirects, shell commands or archive extraction.
        if not re.fullmatch(r"https://[A-Za-z0-9.-]+(?::443)?/[A-Za-z0-9._+~/\-]{1,2048}", url):
            raise Review("Direkte HTTPS-Quelle des Audioprogramms prüfen")
        split = urlsplit(url)
        if (
            not split.hostname
            or any(part.lower() in ("", ".", "..", "latest", "current") for part in split.path.split("/")[1:])
            or not re.fullmatch("[a-f0-9]{64}", pin)
            or any(url == old_url or pin == old_pin for old_url, old_pin in sources.values())
        ):
            raise Review("Feste Programmversion und getrennte SHA-256-Prüfsummen erforderlich")
        sources[binary] = url, pin
    return root, sources


def _private(path):
    uid = os.geteuid()
    for part in reversed(path.parents):
        st = part.lstat()
        sticky = st.st_uid == 0 and st.st_mode & stat.S_ISVTX
        if not stat.S_ISDIR(st.st_mode) or st.st_uid not in (0, uid) or (st.st_mode & 0o022 and not sticky):
            raise Review("Unsicherer übergeordneter Installationsordner")
    st = path.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != uid or stat.S_IMODE(st.st_mode) != 0o700:
        raise Review("Privater Installationsordner des Dienstkontos mit Modus 0700 erforderlich")


def _stamp(st):
    if (
        not stat.S_ISREG(st.st_mode)
        or st.st_uid != os.geteuid()
        or st.st_nlink != 1
        or not 0 < st.st_size <= LIMIT
    ):
        raise Review("Keine zulässige Programmdatei")
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns, stat.S_IMODE(st.st_mode)


@lru_cache(maxsize=32)
def _verify(path, pin, stamp):
    # Check before granting execute permission. Re-hash only after an inode or
    # metadata change, not per title. Never follow an unexpected link or FIFO.
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as src:
        if _stamp(os.fstat(src.fileno())) != stamp:
            raise Review("Programmdatei wurde ausgetauscht")
        magic = src.read(4)
        src.seek(0)
        allowed = (
            (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf")
            if sys.platform == "darwin"
            else (b"\x7fELF",)
        )
        if magic not in allowed:
            raise Review("Ein natives Programm für diese Plattform ist erforderlich")
        digest = hashlib.sha256()
        for block in iter(lambda: src.read(131072), b""):
            digest.update(block)
        if (
            digest.hexdigest() != pin
            or _stamp(os.fstat(src.fileno())) != stamp
            or _stamp(path.lstat()) != stamp
        ):
            raise Review("SHA-256-Prüfung des Audioprogramms fehlgeschlagen")


def _fetch(path, url, pin):
    deadline = time.monotonic() + 180
    with requests.Session() as session:
        session.trust_env = False
        with session.get(
            url,
            headers={"Accept-Encoding": "identity"},
            stream=True,
            timeout=(5, 15),
            allow_redirects=False,
            verify=True,
        ) as response:
            if (
                response.status_code != 200
                or response.headers.get("Content-Encoding", "identity").lower() != "identity"
            ):
                raise Review("HTTPS-Quelle lieferte keine direkte Programmdatei")
            length = response.headers.get("Content-Length")
            if length is not None and (
                not re.fullmatch("[0-9]{1,10}", length) or not 0 < int(length) <= LIMIT
            ):
                raise Review("Unzulässige Programmgröße")
            size = 0
            with path.open("xb") as target:
                for part in response.iter_content(chunk_size=65536):
                    size += len(part)
                    if size > LIMIT or time.monotonic() > deadline:
                        raise Review("Programmabruf überschreitet das Limit")
                    target.write(part)
                target.flush()
                os.fsync(target.fileno())
            if length is not None and int(length) != size:
                raise Review("Unvollständige Programmdatei")
    _verify(path, pin, _stamp(path.lstat()))


def _ready(directory, sources):
    try:
        directory.lstat()
    except FileNotFoundError:
        return False
    _private(directory)
    for name, (_, pin) in sources.items():
        path = directory / name
        stamp = _stamp(path.lstat())
        if stamp[-1] != 0o500 or not os.access(path, os.X_OK):
            raise Review("Ausführungsrechte des Audioprogramms prüfen")
        _verify(path, pin, stamp)
    return True


def _check_account():
    if os.geteuid() == 0:
        raise Review("Automatische Bereitstellung benötigt ein unprivilegiertes Dienstkonto")


def _install(root, final, sources):
    # Tubifarry's install gate, re-check and failed install cooldown, shared
    # across workers. An already published bundle is never edited in place.
    with os.fdopen(
        os.open(
            root / ("." + final.name + ".lock"), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600
        ),
        "r+b",
    ) as lock:
        st = os.fstat(lock.fileno())
        if (
            not stat.S_ISREG(st.st_mode)
            or st.st_uid != os.geteuid()
            or st.st_nlink != 1
            or stat.S_IMODE(st.st_mode) != 0o600
        ):
            raise Review("Unsichere Installationssperre")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Review("Audioprogramm wird bereits eingerichtet") from None
        if _ready(final, sources):
            return
        st = os.fstat(lock.fileno())
        if st.st_size and (st.st_size != 1 or lock.read(1) != b"!"):
            raise Review("Unbekannte Installationssperre")
        if st.st_size and time.time() - st.st_mtime < RETRY:
            raise Review("Nach fehlgeschlagener Bereitstellung 15 Minuten warten")
        lock.seek(0)
        lock.write(b"!")
        lock.flush()
        with tempfile.TemporaryDirectory(prefix=".codec-", dir=root) as tmp:
            stage = Path(tmp)
            for name, (url, pin) in sources.items():
                _fetch(stage / name, url, pin)
            # Validate the entire pair before executing even one binary.
            for name in sources:
                (stage / name).chmod(0o500)
            _ready(stage, sources)
            for name in sources:
                subprocess.run(
                    [str(stage / name), "--version" if name == "rsgain" else "-version"],
                    cwd=stage,
                    env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
                    timeout=15,
                    check=True,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            _ready(stage, sources)
            stage.rename(final)
        lock.truncate(0)


def ensure(name, *, provision=True):
    try:
        root, sources = _config(name)
        _check_account()
        _private(root)
        key = hashlib.sha256(" ".join(pin for _, pin in sources.values()).encode()).hexdigest()
        final = root / (next(iter(sources)) + "-" + key)
        if not _ready(final, sources):
            if not provision:
                raise Review("Audioprogramm vor der zeitbegrenzten Prüfung bereitstellen")
            _install(root, final, sources)
            if not _ready(final, sources):
                raise Review("Bereitstellung unvollständig")
        return str(final / name)
    except Review:
        raise
    except (OSError, ValueError, requests.RequestException, subprocess.SubprocessError):
        raise Review(
            "Bereitstellung des Audioprogramms fehlgeschlagen. Quelle, Plattform und Rechte prüfen."
        ) from None


if __name__ == "__main__":
    for group in ("ffmpeg", "rsgain"):
        if os.getenv("BA_" + group.upper() + "_AUTO_DOWNLOAD") == "1":
            ensure(group)
            print(group + " bereit")
