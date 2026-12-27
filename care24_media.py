"""NVMe-only streaming adapted from Beets-Flask library/audio.py (MIT, see CARE24.md)."""

import base64
import collections
import hashlib
import os
import re
import stat
import threading
from contextlib import contextmanager

from care23_beets import source
from music_audio import Review
import music_metadata

_slots = threading.BoundedSemaphore(4)
_guard = threading.Lock()
_verified = collections.OrderedDict()


def stamp(fd):
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise Review("Arbeitskopie nicht mehr unabhängig")
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


@contextmanager
def audio(row, managed=False, *, extra_formats=()):
    """Use a pinned descriptor for hash and range reads, never a request-supplied path."""
    if (
        row.get("status") != "inspected"
        or (row.get("ext") not in (".flac", ".mp3") and row.get("ext") not in extra_formats)
        or not row.get("hash")
        or not row.get("proof", {}).get("pcm")
        or not re.fullmatch("[a-f0-9]{32}", row["id"])
    ):
        raise Review("Nur geprüfte Aufnahmen abspielen")
    flags = os.O_NOFOLLOW | os.O_NONBLOCK | os.O_RDONLY
    if managed:
        from pathlib import Path
        if (not re.fullmatch('[a-f0-9]{32}',row['folder']) or Path(row['name']).name!=row['name']
            or not row['name'].endswith(row['ext'])):raise Review('Ungültiger Beets-Pfad')
    stage = os.open(row['root'] if managed else music_metadata.destination_root(row.get('destination','')), flags | os.O_DIRECTORY)
    try:
        folder = os.open(row["folder"] if managed else row["id"], flags | os.O_DIRECTORY, dir_fd=stage)
        try:
            fd = os.open(row['name'] if managed else "source" + row["ext"], flags, dir_fd=folder)
        finally:
            os.close(folder)
    finally:
        os.close(stage)
    with os.fdopen(fd, "rb") as f:
        ident = stamp(fd)
        if ident[2] != row["size"] or not 1 <= ident[2] <= 2**30:
            raise Review("Arbeitskopie geändert")
        key = (ident, row["hash"])
        with _guard:
            cached = key in _verified
        if not cached:
            check = hashlib.sha256()
            for chunk in iter(lambda: f.read(128 * 1024), b""):
                check.update(chunk)
            if check.hexdigest() != row["hash"] or stamp(fd) != ident:
                raise Review("Inhalt der Arbeitskopie geändert")
            with _guard:
                _verified[key] = True
                if len(_verified) > 250:
                    _verified.popitem(last=False)
        f.seek(0)
        yield f, ident


def bounds(header, size):
    if header is None:
        return 0, size - 1
    match = re.fullmatch(r"bytes=(\d{0,14})-(\d{0,14})", header, re.ASCII)
    if not match or not any(match.groups()):
        return None
    lo, hi = match.groups()
    if not lo:
        return (max(0, size - int(hi)), size - 1) if int(hi) else None
    start, end = int(lo), min(size - 1, int(hi or size - 1))
    return (start, end) if 0 <= start <= end else None


def stream(handler, path, ops):
    """Only invoked after the main admin server authenticates this GET."""
    match = re.fullmatch("/api/care-audio/([a-f0-9]{32})", path)
    sample = re.fullmatch("/api/care-audio/radio/(preview|picture)/([a-f0-9]{32})", path)
    if (
        not ops
        or not (match or sample)
        or handler.headers.get("Sec-Fetch-Site", "same-origin")
        not in ("same-origin", "none")
    ):
        return handler.respond(404, {"error": "Aufnahme nicht verfügbar"})
    if not _slots.acquire(blocking=False):
        return handler.respond(
            429, {"error": "Maximale Zahl gleichzeitiger Wiedergaben erreicht"}
        )
    started = False
    try:
        if sample:
            import discovery25_samples
            return discovery25_samples.serve(handler, sample[1], sample[2], ops)
        import music22

        with music22.database({"root": ops.root}, write=False) as db:
            managed=False
            try:row = source(db, match[1])
            except Review:
                from care25_library import media
                row=media(db,{"root":ops.root},match[1])
                managed=True
        with audio(row,managed) as (f, ident):
            size = ident[2]
            header = handler.headers.get("Range")
            part = bounds(header, size)
            started = True
            handler.send_response(416 if not part else 206 if header else 200)
            handler.send_header("Cache-Control", "private, no-store")
            handler.send_header(
                "Content-Type", "audio/mpeg" if row["ext"] == ".mp3" else "audio/flac"
            )
            handler.send_header("X-Content-Type-Options", "nosniff")
            handler.send_header("Cross-Origin-Resource-Policy", "same-origin")
            handler.send_header(
                "Content-Security-Policy", "default-src 'none'; sandbox"
            )
            handler.send_header("Accept-Ranges", "bytes")
            if not part:
                handler.send_header("Content-Range", f"bytes */{size}")
                handler.send_header("Content-Length", "0")
                handler.end_headers()
                return
            lo, hi = part
            remaining = hi - lo + 1
            if header:
                handler.send_header("Content-Range", f"bytes {lo}-{hi}/{size}")
            handler.send_header("Content-Length", str(remaining))
            handler.end_headers()
            f.seek(lo)
            while remaining:
                chunk = f.read(min(128 * 1024, remaining))
                if not chunk or stamp(f.fileno()) != ident:
                    handler.close_connection = True
                    return
                handler.wfile.write(chunk)
                remaining -= len(chunk)
    except (OSError, ValueError, KeyError, TypeError):
        if not started:
            return handler.respond(404, {"error": "Aufnahme nicht verfügbar"})
        handler.close_connection = True
    finally:
        _slots.release()


def resume(db, payload):
    """Verify every prior chunk against the newly selected file, even over plain LAN HTTP."""
    item = source(db, payload.get("id"))
    if (
        item["status"] not in ("upload", "ready")
        or item.get("source", "upload") != "upload"
        or item["size"] != payload.get("size")
        or item["name"] != payload.get("name")
        or item.get("parent")
        or item.get("batch")
        or item.get("derived")
    ):
        raise Review("Datei passt nicht zum Upload")
    count, at = item["bytes"], payload.get("offset")
    if at is None:
        return dict(bytes=count)
    raw = base64.b64decode(payload["chunk"], validate=True)
    if (
        type(at) is not int
        or at < 0
        or not 0 < len(raw) <= 45000
        or at + len(raw) > count
    ):
        raise Review("Abschnitt außerhalb des Uploads")
    fd = os.open(
        music_metadata.path_of(item), os.O_NOFOLLOW | os.O_RDONLY | os.O_NONBLOCK
    )
    with os.fdopen(fd, "rb") as f:
        before = stamp(fd)
        f.seek(at)
        if before[2] != count or f.read(len(raw)) != raw or stamp(fd) != before:
            raise Review("Dateien weichen voneinander ab. Upload bleibt unverändert.")
    return dict(bytes=count, verified=at + len(raw))
