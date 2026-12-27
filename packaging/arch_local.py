"""Build the portable Books & Audio ALPM v2 package without invoking a shell.

Layout follows PKGBUILD.in and Cleanuparr docs/docs/installation/detailed.mdx
(Arch user service). Manifest generation follows ALPM-MTREE(5) using bsdtar.
"""

import argparse
import gzip
import hashlib
import importlib.util
import io
import os
import re
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import tarfile
import tempfile
import time

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("ba_packaging", HERE / "bundle.py")
bundle = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bundle)

NAME = "books-audio-local"
BASE = "usr/share/books-audio"
LINK = "usr/share/licenses/" + NAME + "/third_party"
UNIT = "usr/lib/systemd/user/books-audio.service"
LAUNCH = b'#!/bin/sh\nexec /bin/sh /usr/share/books-audio/packaging/portable.sh "$@"\n'
BS = "bsdtar"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def source_files(source, recipe):
    if ("sha256sums=('" + digest(source.read_bytes()) + "')").encode() not in recipe:
        raise ValueError("Prüfsumme der Paketquellen abweichend")
    files = {}
    with tarfile.open(source, "r:gz") as src:
        for member in src:
            path = PurePosixPath(member.name)
            if (
                not member.isfile()
                or not path.is_relative_to("books-audio")
                or ".." in path.parts
                or len(path.parts) < 2
                or member.mode not in (0o644, 0o755)
            ):
                raise ValueError("Unzulässige Quelldatei")
            dest = str(PurePosixPath(BASE) / path.relative_to("books-audio"))
            if dest in files:
                raise ValueError("Doppelter Paketpfad")
            files[dest] = (member.mode, src.extractfile(member).read())
    unit = files[BASE + "/packaging/books-audio.service"][1]
    files[UNIT] = (
        0o644,
        unit.replace(b"%h/.local/share/books-audio", ("/" + BASE).encode()),
    )
    files["usr/bin/books-audio"] = (0o755, LAUNCH)
    return files


def package_files(files, recipe, version, epoch):
    """Use virtual builder paths. Never embed host paths, state or account names."""
    info = f"""pkgname = {NAME}
pkgbase = {NAME}
pkgver = {version}
packager = Books and Audio local builder <builder@localhost.invalid>
builddate = {epoch}
"""
    size = sum(len(data) for _, data in files.values())
    pkg = (
        info
        + f"""pkgdesc = Books and Audio, lokaler Docker-Compose-Starter
url = https://github.com/christophzepp/books-and-audio
size = {size}
arch = any
license = custom
depend = docker
depend = docker-compose
depend = sh
xdata = pkgtype=pkg
"""
    )
    build = (
        "format = 2\n"
        + info
        + f"""pkgarch = any
pkgbuild_sha256sum = {digest(recipe)}
builddir = /build/{NAME}
startdir = /build
buildtool = books-audio-local
buildtoolver = {version}-any
"""
    )
    entries = []

    def add(name, mode, body=b"", target=""):
        item = tarfile.TarInfo(name)
        item.mtime = epoch
        item.uname = item.gname = "root"
        item.mode = mode
        if target:
            item.type = tarfile.SYMTYPE
            item.linkname = target
        elif name.endswith("/"):
            item.type = tarfile.DIRTYPE
        item.size = len(body)
        entries.append((item, body))

    add(".PKGINFO", 0o644, pkg.encode())
    add(".BUILDINFO", 0o644, build.encode())
    dirs = {
        str(d) + "/"
        for name in (*files, LINK)
        for d in PurePosixPath(name).parents
        if str(d) != "."
    }
    for path in sorted([*files, *dirs, LINK]):
        if path in dirs:
            add(path, 0o755)
        elif path == LINK:
            add(path, 0o777, target="/" + BASE + "/third_party")
        else:
            add(path, *files[path])
    return entries


def archive(entries):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for item, body in entries:
            tar.addfile(item, io.BytesIO(body))
    return buf.getvalue()


def compress(data):
    buf = io.BytesIO()
    with gzip.GzipFile(filename="", fileobj=buf, mode="wb", mtime=0) as out:
        out.write(data)
    return buf.getvalue()


def build(root, dest, epoch):
    with tempfile.TemporaryDirectory() as work:
        stage = Path(work) / "stage"
        bundle.build(root, stage)
        arch = stage / "arch"
        source = next(arch.glob("*.tar.gz"))
        recipe = (arch / "PKGBUILD").read_bytes()
        version = (stage / "books-audio/VERSION").read_text().strip().replace(
            "-", "_"
        ) + "-1"
        files = source_files(source, recipe)
        entries = package_files(files, recipe, version, epoch)
        manifest = subprocess.run(
            [
                BS,
                "--format=mtree",
                "--options=!all,use-set,type,uid,gid,mode,time,size,sha256,link",
                "-cf",
                "-",
                "@-",
            ],
            input=archive(entries),
            capture_output=True,
            check=True,
        ).stdout
        if not manifest.startswith(b"#mtree") or b"sha256digest=" not in manifest:
            raise ValueError("MTREE konnte nicht erstellt werden")
        data = compress(manifest)
        item = tarfile.TarInfo(".MTREE")
        item.mtime = epoch
        item.size = len(data)
        item.uname = item.gname = "root"
        entries.insert(2, (item, data))
        pkg = compress(archive(entries))
        path = dest / f"{NAME}-{version}-any.pkg.tar.gz"
        candidate = Path(work) / path.name
        candidate.write_bytes(pkg)
        verify(candidate)
        dest.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as out:
            out.write(pkg)
        return path


def verify(path):
    """Read back via libarchive, compare all manifest records and content hashes."""
    with tarfile.open(path, "r:gz") as package:
        members = {m.name: m for m in package.getmembers()}
        if len(members) != len(package.getmembers()):
            raise ValueError("Doppelte Paketdateien")

        def read(name):
            return package.extractfile(name).read()

        for name in (
            ".PKGINFO",
            ".BUILDINFO",
            ".MTREE",
            BASE + "/Dockerfile",
            BASE + "/VERSION",
            UNIT,
            "usr/bin/books-audio",
        ):
            if not members[name].isfile():
                raise ValueError(name)
        attributes = read(".PKGINFO").decode().splitlines()
        version = read(BASE + "/VERSION").decode().strip().replace("-", "_") + "-1"
        size = sum(
            m.size for m in members.values() if m.isfile() and m.name.startswith("usr/")
        )
        build_info = dict(
            line.split(" = ", 1) for line in read(".BUILDINFO").decode().splitlines()
        )
        if (
            build_info["format"] != "2"
            or build_info["pkgname"] != NAME
            or build_info["pkgver"] != version
            or build_info["pkgarch"] != "any"
            or not re.fullmatch("[a-f0-9]{64}", build_info["pkgbuild_sha256sum"])
        ):
            raise ValueError("Abweichende Bauinformationen")
        for line in [
            "pkgver = " + version,
            "size = " + str(size),
            "arch = any",
            "pkgname = " + NAME,
            "xdata = pkgtype=pkg",
            "depend = docker",
            "depend = docker-compose",
            "depend = sh",
        ]:
            if line not in attributes:
                raise ValueError(line)
        if (
            read("usr/bin/books-audio") != LAUNCH
            or members["usr/bin/books-audio"].mode != 0o755
        ):
            raise ValueError("Falscher Starter")
        if (
            not members[LINK].issym()
            or members[LINK].linkname != "/" + BASE + "/third_party"
        ):
            raise ValueError("Ungültiges Lizenzziel")
        records = {}
        defaults = {}
        for line in gzip.decompress(read(".MTREE")).decode("ascii").splitlines():
            if not line or line.startswith("#"):
                continue
            field, *args = line.split()
            if field == "/unset":
                for key in args:
                    defaults.pop(key, None)
                continue
            attrs = dict(arg.split("=", 1) for arg in args)
            if field == "/set":
                defaults.update(attrs)
                continue
            name = os.fsdecode(
                re.sub(
                    rb"\\([0-7]{3})",
                    lambda m: bytes([int(m[1], 8)]),
                    field.removeprefix("./").encode(),
                )
            )
            records[name] = {**defaults, **attrs}
        if set(records) != set(members) - {".MTREE"}:
            raise ValueError("Abweichende MTREE-Dateien")
        for name, attrs in records.items():
            entry = members[name]
            if ".." in PurePosixPath(name).parts or (
                name not in {".PKGINFO", ".BUILDINFO", "usr"}
                and not name.startswith("usr/")
            ):
                raise ValueError("Abweichendes Ziel: " + name)
            if (
                entry.uid
                or entry.gid
                or attrs["uid"] != "0"
                or attrs["gid"] != "0"
                or int(attrs["mode"], 8) != entry.mode
                or int(float(attrs["time"])) != entry.mtime
            ):
                raise ValueError("Abweichende Rechte: " + name)
            if entry.isfile():
                if (
                    attrs["type"] != "file"
                    or attrs["sha256digest"] != digest(read(name))
                    or int(attrs["size"]) != entry.size
                ):
                    raise ValueError("Abweichender Inhalt: " + name)
            elif entry.isdir() and attrs["type"] == "dir":
                continue
            elif not (
                name == LINK
                and attrs["type"] == "link"
                and attrs["link"] == entry.linkname
            ):
                raise ValueError(name)
        listing = subprocess.check_output([BS, "-tf", str(path)]).decode().splitlines()
        if {s.rstrip("/") for s in listing} != set(members):
            raise ValueError("Abweichende Dateiliste")
        if shutil.which("pacman"):
            subprocess.run(["pacman", "-Qip", str(path)], check=True)
        return len(records)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    file = build(
        bundle.BASE,
        args.output.resolve(),
        int(os.getenv("SOURCE_DATE_EPOCH", int(time.time()))),
    )
    print(file, verify(file), "geprüfte Einträge", digest(file.read_bytes()))
