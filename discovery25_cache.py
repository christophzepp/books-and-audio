"""Scoped storage for Tubifarry's Directory settings, always below the app NVMe."""

import contextlib
import json
import os
import re
import secrets
import stat

from music_audio import Review

FLAGS = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY


def directory(value):
    if not isinstance(value, str) or value and not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}", value):
        raise Review("Einen Ordnernamen ohne Pfad angeben")
    return value


@contextlib.contextmanager
def folder(ctx, dirname):
    if not directory(dirname):
        raise Review("Cache-Ordner fehlt")
    try:
        fd = os.open(ctx["root"], FLAGS)
        try:
            for part in ("discovery-cache", dirname):
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
                opened = os.open(part, FLAGS, dir_fd=fd)
                os.close(fd)
                fd = opened
                info = os.fstat(fd)
                if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                    raise Review("Der Cache benötigt einen privaten Ordner")
            yield fd
        finally:
            os.close(fd)
    except OSError:
        raise Review("Privaten Cache auf der NVMe prüfen") from None


def content(ctx, dirname, name, value=None):
    if not directory(name):
        raise Review("Unbekannter Cache")
    with folder(ctx, dirname) as fd:
        dest = name + ".json"
        if value is not None:
            data = json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
            if len(data) > 8 * 1024**2:
                raise Review("Zwischenspeicher ist zu groß")
            tmp = name + "-" + secrets.token_hex(8)
            f = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
            try:
                with os.fdopen(f, "wb") as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(tmp, dest, src_dir_fd=fd, dst_dir_fd=fd)
            finally:
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(tmp, dir_fd=fd)
            return
        try:
            f = os.open(dest, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        except FileNotFoundError:
            return {}
        with os.fdopen(f, "rb") as stream:
            info = os.fstat(f)
            if (
                info.st_uid != os.geteuid()
                or info.st_mode & 0o077
                or info.st_nlink != 1
                or not stat.S_ISREG(info.st_mode)
                or info.st_size > 8 * 1024**2
            ):
                raise Review("Unerwartete Cache-Datei")
            try:
                data = json.loads(stream.read(8 * 1024**2))
            except ValueError:
                raise Review("Zwischenspeicher ist beschädigt") from None
            if not isinstance(data, dict):
                raise Review("Zwischenspeicher ist beschädigt")
            return data
