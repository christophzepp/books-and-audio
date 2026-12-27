"""Beets-Flask disk.py/allowed_archive_extensions, adapted to libarchive.
Headers are untrusted metadata. Data only goes into generated regular files on
the NVMe, never to an archive-supplied path. The decoder runs in a child.
"""

import ctypes as C
import hashlib
import json
import os
import secrets
import stat
import subprocess
import sys
import tempfile
import time
from ctypes.util import find_library
from pathlib import Path, PurePosixPath


def allowed_archive_extensions():
    ext = [".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz"]
    ext += [".zip", ".rar", ".7z"]
    return ext


def decode(fd, limit, dest):
    lib = C.CDLL(find_library("archive") or "libarchive.so.13")
    ptr = C.c_void_p

    def function(attr, ret, *args):
        f = getattr(lib, "archive_" + attr)
        f.restype = ret
        f.argtypes = args
        return f

    archive = function("read_new", ptr)()
    if not archive:
        raise ValueError
    try:
        # Restrict to formats and in-process decompression supported by the image.
        for mode in (
            "filter_gzip",
            "filter_bzip2",
            "filter_xz",
            "format_tar",
            "format_zip",
            "format_rar",
            "format_rar5",
            "format_7zip",
        ):
            f = "read_support_" + mode
            if hasattr(lib, "archive_" + f):
                function(f, C.c_int, ptr)(archive)
        if function("read_open_fd", C.c_int, ptr, C.c_int, C.c_size_t)(archive, fd, 65536) != 0:
            raise ValueError
        next_header = function("read_next_header", C.c_int, ptr, C.POINTER(ptr))
        read = function("read_data", C.c_ssize_t, ptr, ptr, C.c_size_t)
        name = function("entry_pathname", C.c_char_p, ptr)
        kind = function("entry_filetype", C.c_uint, ptr)
        hardlink = function("entry_hardlink", C.c_char_p, ptr)
        length = function("entry_size", C.c_longlong, ptr)
        entry = ptr()
        buf = C.create_string_buffer(65536)
        found = []
        seen = set()
        totals = 0
        for index in range(500):
            rc = next_header(archive, C.byref(entry))
            if rc == 1:
                break
            if rc != 0:
                raise ValueError
            path = name(entry).decode("utf-8")
            parts = PurePosixPath(path)
            if (
                parts.is_absolute()
                or ".." in parts.parts
                or "\\" in path
                or len(parts.parts) > 16
                or len(path) > 512
                or not path.isprintable()
                or hardlink(entry) is not None
            ):
                raise ValueError
            if stat.S_ISDIR(kind(entry)):
                continue
            if not stat.S_ISREG(kind(entry)):
                raise ValueError
            size = length(entry)
            if size < 0 or totals + size > limit or str(parts).casefold() in seen:
                raise ValueError
            seen.add(str(parts).casefold())
            totals += size
            audio = parts.suffix.lower() in (
                ".mp3",
                ".flac",
                ".m4a",
                ".ogg",
                ".opus",
                ".wav",
                ".aac",
                ".alac",
            )
            if not audio and parts.suffix.lower() not in (
                ".jpg",
                ".jpeg",
                ".png",
                ".nfo",
                ".cue",
                ".txt",
                ".m3u",
                ".log",
                ".pdf",
                ".lrc",
                ".webp",
                ".sfv",
            ):
                raise ValueError
            if audio and (not size or len(found) >= 200):
                raise ValueError
            if audio:
                found.append(dict(name=str(parts), index=index, size=size))
            if not dest or not audio:
                continue
            with open(str(index), "xb") as file:
                total = 0
                while True:
                    count = read(archive, buf, len(buf))
                    if count == 0:
                        break
                    total += count
                    if count < 0 or total > size:
                        raise ValueError
                    file.write(buf.raw[:count])
                if size != total:
                    raise ValueError
        else:
            raise ValueError
        if not found:
            raise ValueError
        return found
    finally:
        function("read_free", C.c_int, ptr)(archive)


def inspect(db, ctx, p, apply):
    import shutil

    import music22
    import music_metadata as meta
    from imports25_audio import allowed
    from music_audio import AUDIO, Review, digest, opened, relative, stamp

    path = p.get("path")
    rel = relative(path, db.config["inbox"])
    if not path.lower().endswith(tuple(allowed_archive_extensions())):
        raise Review("Archivformat prüfen")
    if not ctx["media_allowed"]():
        raise Review("Medienfenster geschlossen")
    staging = meta.stage()
    limit = min(db.config["max_mb"] * 1048576, 2**32)
    if apply and shutil.disk_usage(staging).free < limit + 128 * 1048576:
        raise Review("Speicherplatz auf der NVMe prüfen.")
    with tempfile.TemporaryDirectory(dir=staging) as work, opened(music22.DOWNLOADS, rel) as fd:
        before = stamp(os.fstat(fd))
        if not 0 < before[2] <= limit:
            raise Review("Archivgröße prüfen.")
        proof = digest([before, path, db.config])
        if apply:
            pending = db.get("archive25.preview", {})
            if (
                pending.get("hash") != proof
                or not pending.get("proof")
                or pending["proof"] != p.get("proof")
                or not 0 <= time.time() - pending.get("at", 0) < 180
                or p.get("confirm") is not True
            ):
                raise Review("Archivvorschau abgelaufen oder geändert.")
            db.put("archive25.preview", {})
        try:
            proc = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    str(Path(__file__).resolve()),
                    str(fd),
                    str(limit),
                    str(int(apply)),
                ],
                pass_fds=(fd,),
                capture_output=True,
                env={"LANG": "C.UTF-8"},
                cwd=work,
                timeout=120,
                check=True,
            )
            rows = json.loads(proc.stdout)
        except (subprocess.SubprocessError, OSError, ValueError):
            raise Review("Archiv nicht lesbar oder enthält unzulässige Einträge.") from None
        if before != stamp(os.fstat(fd)):
            raise Review("Archiv hat sich geändert.")
        formats = set(AUDIO) | set(allowed(db))
        if any(Path(row["name"]).suffix.lower() not in formats for row in rows):
            raise Review("Audioformat im Profil nicht zugelassen.")
        if not apply:
            token = secrets.token_hex(18)
            db.put("archive25.preview", dict(at=time.time(), proof=token, hash=proof, entries=digest(rows)))
            return dict(files=rows, proof=token)
        if digest(rows) != pending["entries"] or not ctx["media_allowed"]():
            raise Review("Archiv oder Medienfenster geändert.")
        keys = []
        db.db.execute("SAVEPOINT archive25")
        try:
            for info in rows:
                row = meta.create(db, PurePosixPath(info["name"]).name, info["size"])
                keys.append(row["id"])
                dest = meta.path_of(row)
                (Path(work) / str(info["index"])).rename(dest)
                with dest.open("rb") as raw:
                    row.update(
                        hash=hashlib.file_digest(raw, "sha256").hexdigest(),
                        bytes=info["size"],
                        status="ready",
                        source="archive",
                    )
                meta.store(db, row)
            db.db.execute("RELEASE archive25")
        except BaseException:
            db.db.execute("ROLLBACK TO archive25")
            db.db.execute("RELEASE archive25")
            for key in keys:
                shutil.rmtree(staging / key, ignore_errors=True)
            raise
        return dict(ids=keys)


if __name__ == "__main__":
    import resource

    resource.setrlimit(resource.RLIMIT_CPU, (90, 90))
    resource.setrlimit(resource.RLIMIT_FSIZE, (int(sys.argv[2]), int(sys.argv[2])))
    if sys.platform == "linux":
        resource.setrlimit(resource.RLIMIT_AS, (300 * 1024**2, 300 * 1024**2))
    print(json.dumps(decode(int(sys.argv[1]), int(sys.argv[2]), bool(int(sys.argv[3])))))
