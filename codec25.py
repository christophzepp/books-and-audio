"""Tools for verified working copies, based on Tubifarry's FFmpeg and ReplayGain services."""

import math
import os
import re
import stat
import subprocess
from pathlib import Path

from music_audio import Review


def program(name, *, provision=True):
    if name not in ("ffmpeg", "ffprobe", "rsgain"):
        raise Review("Ungültiges Audioprogramm")
    prefix = "BA_RSGAIN" if name == "rsgain" else "BA_FFMPEG"
    mode = os.getenv(prefix + "_AUTO_DOWNLOAD", "0")
    if mode == "1":
        try:
            from codec25_tools import ensure
        except ImportError:
            raise Review("Automatische Bereitstellung auf diesem Worker nicht verfügbar") from None
        return ensure(name, provision=provision)
    if mode not in ("0", ""):
        raise Review("Automatische Bereitstellung mit 0 oder 1 konfigurieren")
    directory = os.getenv(prefix + "_DIR")
    if not directory:
        return name
    root = Path(directory)
    executable = root / name
    if not root.is_absolute() or not executable.is_file() or not os.access(executable, os.X_OK):
        raise Review("Absoluten Pfad zum installierten Audioprogramm prüfen")
    if executable.stat().st_mode & 0o022:
        raise Review("Audioprogramm ist für Gruppe oder andere schreibbar")
    return str(executable)


# Tubifarry/Notifications/ReplayGain/ReplayGainService.cs, BuildArguments.
def arguments(job, paths):
    cmd = [program("rsgain"), "custom", "--tagmode=i", "--output", "--quiet", "--album"]
    if job["peak"]:
        cmd.append("--true-peak")
    clip = {"off": "n", "positive": "p", "always": "a"}[job.get("clip", "positive")]
    opus = {"standard": "d", "r128": "r", "r128_23": "s", "header_track": "t", "header_album": "a"}[
        job.get("opus_mode", "standard")
    ]
    return [
        *cmd,
        "--clip-mode=" + clip,
        "--opus-mode=" + opus,
        "--loudness=" + str(job["loudness"]),
        "--",
        *map(str, paths),
    ]


def packet_hash(path, timeout):
    # Header gain intentionally changes PCM volume, so compare every encoded audio packet.
    cmd = [
        program("ffmpeg"),
        "-v",
        "error",
        "-nostdin",
        "-xerror",
        "-protocol_whitelist",
        "file",
        "-f",
        "ogg",
        "-i",
        str(path),
        "-map",
        "0:a:0",
        "-c",
        "copy",
        "-f",
        "hash",
        "-hash",
        "sha256",
        "-",
    ]
    out = subprocess.run(
        cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout
    ).stdout.strip()
    if not re.fullmatch(rb"SHA256=[a-f0-9]{64}", out):
        raise Review("Audiopakete konnten nicht geprüft werden")
    return out


def header(path):
    with path.open("rb") as src:
        head = src.read(320)
    if not head.startswith(b"OggS") or len(head) < 47:
        raise Review("Opus-Kopf fehlt")
    offset = 27 + head[26]
    if head[offset : offset + 8] != b"OpusHead" or len(head) < offset + 19:
        raise Review("Opus-Kopf nicht erkannt")
    return int.from_bytes(head[offset + 16 : offset + 18], "little", signed=True)


def apply(paths, job, timeout, check):
    from discovery23_gain import existing

    mode = job.get("opus_mode", "standard")
    headers = mode.startswith("header_")
    try:
        if headers and any(header(p) for p in paths):
            raise Review("Opus-Kopf enthält bereits einen Gain-Wert")
        signature = [packet_hash(p, timeout) for p in paths] if headers else None
        check()
        proc = subprocess.run(
            arguments(job, paths),
            check=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={**os.environ, "LC_ALL": "C"},
        )
        rows = [
            line.split("\t")
            for line in proc.stdout.decode(errors="replace").splitlines()
            if "\t" in line and not line.startswith("Filename\t")
        ]
        if len(rows) != len(paths) + 1 or rows[-1][0] != "Album":
            raise Review("Messbericht für Album unvollständig")
        gains = [float(r[2]) for r in rows]
        if not all(math.isfinite(g) and -128 <= g < 128 for g in gains):
            raise Review("Gain außerhalb des Wertebereichs")
        for path in paths:
            st = path.lstat()
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_uid != os.geteuid():
                raise Review("Unerwartete Ausgabe nach Gain-Messung")
        if headers:
            for i, path in enumerate(paths):
                check()
                expected = gains[-1] if mode == "header_album" else gains[i]
                if abs(header(path) / 256 - expected) > 0.02 or signature[i] != packet_hash(path, timeout):
                    raise Review("Opus-Kopf oder Audiodaten nach Messung verändert")
        elif not existing(paths, mode != "standard"):
            raise Review("Albumwerte nicht in allen Arbeitskopien bestätigt")
        return ["rsgain", mode, f"Album-Gain {gains[-1]:+.2f} dB"]
    except (OSError, subprocess.SubprocessError, IndexError, ValueError):
        raise Review("rsgain nicht verfügbar oder ungültiger Messbericht") from None
