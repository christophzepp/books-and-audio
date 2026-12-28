"""Build the portable code package and platform build inputs. Never install or launch.
The app bundle and installer layout are adapted from Cleanuparr's macOS workflow
and installers/windows/cleanuparr-installer.iss. See packaging/README.md.
"""

import argparse
import gzip
import hashlib
from pathlib import Path
import plistlib
import re
import shutil
import stat
import subprocess
import tarfile
import zipfile

HERE = Path(__file__).resolve().parent
BASE = HERE.parent
LAUNCH = (
    "portable.sh",
    "Start.command",
    "Native.command",
    "mac_native.py",
    "portable.ps1",
    "Start.cmd",
    "local.env",
    "compose.local.yaml",
    "books-audio.service",
    "install-systemd.sh",
    "native.py",
    "books-audio-native.service.in",
    "bundle.py",
    "README.md",
)
UNIX = ("portable.sh", "Start.command", "Native.command", "install-systemd.sh")


def select(root):
    for name in (".dockerignore", "Dockerfile", "requirements.txt", "VERSION"):
        yield root / name
    for src in sorted(root.glob("*.py")):
        if not src.name.startswith(("test_", ".")):
            yield src
    for part in ("admin_static", "third_party", "cardcal26_engine", "dav26_engine", "lidarr29_engine"):
        top = root / part
        if part.endswith("_engine") and not top.exists() and not top.is_symlink():
            continue
        if not top.is_dir() or top.is_symlink():
            raise ValueError("Programmverzeichnis prüfen")
        for src in sorted(top.rglob("*")):
            if {"__pycache__", "node_modules"} & set(src.relative_to(root).parts):
                continue
            if src.is_symlink():
                raise ValueError("Keine Verknüpfungen im Programmverzeichnis")
            if (
                not src.is_file()
                or src.name.startswith(".")
                or src.suffix.casefold()
                in {".pyc", ".db", ".sqlite", ".log", ".enc", ".key", ".pem"}
            ):
                continue
            yield src
    for name in LAUNCH:
        yield HERE / name


def export(root, directory):
    directory.mkdir(mode=0o700)
    for src in select(root):
        if src.is_symlink() or not src.is_file():
            raise ValueError("Nur reguläre Quelldateien verwenden.")
        dest = directory / (
            "packaging/" + src.name if src.parent == HERE else src.relative_to(root)
        )
        dest.parent.mkdir(parents=True, exist_ok=True)
        data = src.read_bytes()
        if dest.parent.name == "packaging":
            data = data.replace(b"\r\n", b"\n")
            if src.suffix.lower() in (".cmd", ".ps1"):
                data = data.replace(b"\n", b"\r\n")
            if src.suffix.lower() == ".ps1" and not data.startswith(b"\xef\xbb\xbf"):
                data = b"\xef\xbb\xbf" + data
        dest.write_bytes(data)
        dest.chmod(0o755 if dest.name in UNIX else 0o644)
    shutil.copyfile(
        directory / "VERSION", directory / "packaging" / "bundle-version.txt"
    )


def archives(code, output, version):
    files = sorted(p for p in code.rglob("*") if p.is_file())
    with zipfile.ZipFile(
        output / f"books-audio-portable-{version}.zip", "x", zipfile.ZIP_DEFLATED
    ) as z:
        for path in files:
            meta = zipfile.ZipInfo(path.relative_to(output).as_posix())
            meta.create_system = 3
            meta.external_attr = (
                stat.S_IFREG | (0o755 if path.name in UNIX else 0o644)
            ) << 16
            z.writestr(meta, path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
    arch = output / "arch"
    arch.mkdir()
    pkgver = version.replace("-", "_")
    name = arch / f"books-audio-local-{pkgver}.tar.gz"
    with (
        name.open("xb") as raw,
        gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as compressed,
        tarfile.open(fileobj=compressed, mode="w") as archive,
    ):
        for path in files:
            info = tarfile.TarInfo(path.relative_to(output).as_posix())
            info.size = path.stat().st_size
            info.mode = 0o755 if path.name in UNIX else 0o644
            with path.open("rb") as f:
                archive.addfile(info, f)
    digest = hashlib.sha256(name.read_bytes()).hexdigest()
    (arch / "PKGBUILD").write_text(
        (HERE / "PKGBUILD.in")
        .read_text("utf-8")
        .replace("@PKGVER@", pkgver)
        .replace("@DIGEST@", digest),
        encoding="utf-8",
    )
    (output / "windows.iss").write_text(
        (HERE / "windows.iss").read_text("utf-8").replace("@VERSION@", version),
        encoding="utf-8-sig",
    )


def macos(code, output, version, compile_pkg):
    root = output / "macos"
    contents = root / "Applications" / "Books and Audio.app" / "Contents"
    exe = contents / "MacOS" / "BooksAudio"
    exe.parent.mkdir(parents=True)
    shutil.copyfile(HERE / "mac-launcher", exe)
    exe.chmod(0o755)
    shutil.copytree(code, contents / "Resources" / "books-audio")
    ident = "com.github.christophzepp.books-audio"
    numeric = version.split("-")[0]
    with (contents / "Info.plist").open("wb") as f:
        plistlib.dump(
            dict(
                CFBundleExecutable="BooksAudio",
                CFBundleIdentifier=ident,
                CFBundleName="Books and Audio",
                CFBundleVersion=numeric,
                CFBundleShortVersionString=numeric,
                CFBundlePackageType="APPL",
                CFBundleInfoDictionaryVersion="6.0",
            ),
            f,
        )
    if compile_pkg:
        subprocess.run(
            [
                "/usr/bin/pkgbuild",
                "--root",
                str(root),
                "--identifier",
                ident,
                "--version",
                version,
                "--install-location",
                "/",
                str(output / f"books-audio-{version}.pkg"),
            ],
            check=True,
        )


def build(root, output, compile_pkg=False):
    if output == root or root in output.parents:
        raise ValueError("Ziel außerhalb des Quellbaums wählen")
    version = (root / "VERSION").read_text("utf-8").strip()
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:-[a-zA-Z0-9._]+)?", version):
        raise ValueError("Versionsnummer prüfen")
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    code = output / "books-audio"
    export(root, code)
    archives(code, output, version)
    macos(code, output, version, compile_pkg)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    cli.add_argument(
        "--macos-pkg",
        action="store_true",
        help="Zusätzlich mit pkgbuild ein unsigniertes macOS-Paket erzeugen",
    )
    args = cli.parse_args()
    build(BASE, args.output.resolve(), args.macos_pkg)
