"""Export-only codec probe and conversion guard.

Port of Tubifarry Metadata/Converter/AudioConverter.cs (TypNull, MIT). See
DISCOVERY24.md. An extension grants permission to probe, not proof of format.
"""

import hashlib
import codec25
import json
import subprocess
import threading
from types import SimpleNamespace

from discovery23_tubifarry import LOSSLESS
from music_audio import Review

# M4A and Ogg can carry different codecs. Match both before applying a rule.
INPUTS = {
    "webm": ("matroska", {"opus":"opus","vorbis":"vorbis"}),
    "aac": ("aac", {"aac": "aac"}),
    "eac3": ("eac3", {"eac3": "eac3"}),
    "m4a": ("mov", {"aac": "aac", "alac": "alac"}),
    "wav": ("wav", {f"pcm_s{bits}le": "wav" for bits in (16, 24, 32)}),
    "aif": ("aiff", {f"pcm_s{bits}be": "aiff" for bits in (16, 24, 32)}),
    "aiff": ("aiff", {f"pcm_s{bits}be": "aiff" for bits in (16, 24, 32)}),
    "opus": ("ogg", {"opus": "opus"}),
    "oga": ("ogg", {"opus": "opus", "vorbis": "vorbis"}),
    "ogg": ("ogg", {"opus": "opus", "vorbis": "vorbis"}),
    "wma": ("asf", {"wmav1": "wma", "wmav2": "wma", "wmapro": "wma"}),
    "ape": ("ape", {"ape": "ape"}),
    "amr": ("amr", {"amr_nb": "amr", "amr_wb": "amr"}),
}
GROUPS = ("mp3", "flac", "aac", "wav", "opus", "other")
DEFAULT = ["mp3", "flac"]
MAX_SECONDS = 14400
TAG_NAMES = (
    "title",
    "artist",
    "album",
    "albumartist",
    "genre",
    "track",
    "disc",
    "tracknumber",
    "discnumber",
    "musicbrainz_albumid",
    "musicbrainz_releasetrackid",
    "musicbrainz_trackid",
)


def allowed(codec, groups):
    return (codec if codec in GROUPS else "other") in groups


def accepts(ext, groups, formats):
    if ext in DEFAULT:
        return ext in groups and ext in formats
    return ext in INPUTS and any(allowed(codec, groups) for codec in INPUTS[ext][1].values())


def source_args(path, demux):
    args = ["-f", demux]
    if demux == "mov":
        args += ["-enable_drefs", "0", "-use_absolute_path", "0"]
    return [*args, "-i", str(path)]


def read(cmd, limit, seconds, hash_only=False):
    """Bound allocation even if a metadata field or a decoded stream is huge."""
    total = 0
    data = hashlib.sha256() if hash_only else bytearray()
    with subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL
    ) as proc:
        timer = threading.Timer(seconds, proc.kill)
        timer.start()
        try:
            while chunk := proc.stdout.read(131072):
                total += len(chunk)
                if total > limit:
                    proc.kill()
                    raise Review("Längen- oder Metadatenlimit der Audioprüfung überschritten")
                if hash_only:
                    data.update(chunk)
                else:
                    data.extend(chunk)
            if proc.wait() or not total:
                raise Review("Die Audiodatei ist nicht vollständig lesbar")
        finally:
            timer.cancel()
    return (data.hexdigest(), total) if hash_only else data


def probe(path, groups):
    demux, accepted = INPUTS[path.suffix[1:]]
    options = [
        "-hide_banner",
        "-v",
        "error",
        "-max_alloc",
        "33554432",
        "-threads",
        "1",
        "-protocol_whitelist",
        "file",
        *source_args(path, demux),
    ]
    fields = "stream=codec_type,codec_name,channels,sample_rate,bit_rate,bits_per_sample,bits_per_raw_sample"
    fields += (
        ":stream_disposition=attached_pic:format_tags="
        + ",".join(TAG_NAMES)
        + ":stream_tags="
        + ",".join(TAG_NAMES)
    )
    raw = read([codec25.program("ffprobe"), "-show_entries", fields, "-of", "json", *options], 1048576, 20)
    info = json.loads(raw)
    streams = info["streams"]
    primary = [s for s in streams if s["codec_type"] == "audio"]
    if len(primary) != 1 or any(
        s["codec_type"] != "audio" and not s.get("disposition", {}).get("attached_pic") for s in streams
    ):
        raise Review("Nur eine einzelne Tonspur mit optionalem Cover wird unterstützt")
    audio = primary[0]
    codec = accepted.get(audio["codec_name"])
    if not codec or not allowed(codec, groups):
        raise Review("Codec und Endung passen nicht zusammen oder das Format ist gesperrt")
    bits = (
        int(audio.get("bits_per_raw_sample") or audio.get("bits_per_sample") or 0)
        if codec in LOSSLESS | {"ape"}
        else 16
    )
    rate, channels = int(audio["sample_rate"]), int(audio["channels"])
    if not 8000 <= rate <= 192000 or not 1 <= channels <= 8 or bits not in (16, 24, 32):
        raise Review("Bittiefe, Sample-Rate oder Kanalzahl ungeeignet")
    # Decode the entire local copy into a hash with the same sample layout as music_audio.
    width = channels * bits // 8
    pcm, size = read(
        [
            codec25.program("ffmpeg"),
            "-nostdin",
            "-xerror",
            "-err_detect",
            "explode",
            *options,
            "-map",
            "0:a:0",
            "-f",
            f"s{bits}le",
            "-",
        ],
        width * rate * MAX_SECONDS,
        240,
        True,
    )
    if size % width:
        raise Review("Unvollständige PCM-Frames")
    samples = size // width
    tags = dict.fromkeys(TAG_NAMES, "")
    for origin in [info.get("format", {}), audio]:
        for label, value in origin.get("tags", {}).items():
            k = label.lower()
            if k in tags:
                tags[k] = str(value)[:512]
    tags["discnumber"] = tags["discnumber"] or tags["disc"]
    tags["tracknumber"] = tags["tracknumber"] or tags["track"]
    bitrate = int(audio.get("bit_rate") or 0)
    if not bitrate:
        bitrate = round(path.stat().st_size * 8 * rate / samples)
    return {
        "bits": bits,
        "rate": rate,
        "channels": channels,
        "samples": samples,
        "tags": tags,
        "pcm": pcm,
        "bitrate": round(bitrate / 1000),
        "codec": codec,
        "demux": demux,
    }


def guard(codec, quality, rule):
    """ShouldBlockConversion adapted to the local encoder defaults."""
    lossless = LOSSLESS | {"ape"}
    if codec not in lossless:
        if rule["output"] in lossless:
            raise Review("Verlustbehaftete Eingabe kann nicht verlustfrei verbessert werden")
        wanted = rule["quality"] or (192 if rule["output"] == "mp3" else 128)
        if wanted > quality:
            raise Review("Zielbitrate höher als Eingangsbitrate. Niedrigere Zielregel wählen.")
    if codec in lossless and rule["output"] in LOSSLESS and rule["quality"] and rule["quality"] > quality:
        raise Review("Zielbittiefe höher als Eingangsformat")


def sidecars(path):
    import mutagen

    if path.suffix == ".aac":
        return "", None
    media = mutagen.File(path)
    if not media or not media.tags:
        return "", None
    tags = media.tags
    if hasattr(tags, "getall"):
        return (
            next((x.text for x in tags.getall("USLT")), ""),
            next((x for x in tags.getall("APIC") if x.type == 3), None),
        )
    if path.suffix == ".m4a":
        art = (tags.get("covr") or [None])[0]
        return (tags.get("©lyr") or [""])[0], SimpleNamespace(data=bytes(art)) if art else None
    words = (tags.get("lyrics") or tags.get("WM/Lyrics") or [""])[0]
    artwork = (tags.get("metadata_block_picture") or [""])[0]
    if isinstance(artwork, str) and artwork and len(artwork) <= 7_000_000:
        import base64

        from mutagen.flac import Picture

        picture = Picture(base64.b64decode(artwork, validate=True))
        if picture.type == 3:
            return str(words), picture
    return str(words), None
