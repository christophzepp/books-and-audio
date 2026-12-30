"""Non-destructive Takeout intake for Importarr's remaining formats.
Adapted from depau/importarr takeout.py and agent.py non_flac, GPL-3.
Never pass this evidence to the MP3 → FLAC replacement path.
"""

import hashlib
import json
import subprocess
import threading

from music_audio import Review, sha256_file, tool

DEMUX = {
    ".m4a": "mov",
    ".mp4": "mov",
    ".ogg": "ogg",
    ".opus": "ogg",
    ".wav": "wav",
    ".aif": "aiff",
    ".aiff": "aiff",
    ".wma": "asf",
    ".ape": "ape",
    ".wv": "wv",
    ".mka": "matroska",
    ".aac": "aac",
    ".eac3": "eac3",
}
TAGS = {
    "title": "title",
    "artist": "artist",
    "album": "album",
    "albumartist": "albumartist",
    "genre": "genre",
    "disc": "discnumber",
    "discnumber": "discnumber",
    "track": "tracknumber",
    "tracknumber": "tracknumber",
    "musicbrainzalbumid": "musicbrainz_albumid",
    "musicbrainztrackid": "musicbrainz_trackid",
    "musicbrainzreleasetrackid": "musicbrainz_releasetrackid",
}


def allowed(db):
    from imports25 import settings

    if settings(db)["convert_extra"]:
        return set(DEMUX)
    return {".wav"} if "wav" in db.config.get("formats", ()) else set()


def wave_metadata(stream):
    """One bounded interpretation of the active ID3 for preview and intake."""
    import mutagen
    from music_pool44 import _metadata

    try:
        result = _metadata(stream, ".wav")
    except (OSError, ValueError, TypeError, mutagen.MutagenError) as exc:
        raise Review("WAV-Metadaten nicht lesbar.") from exc
    if result["ambiguous"]:
        raise Review("Widersprüchliche WAV-Metadaten.")
    return result


def proof(path):
    fmt = DEMUX[path.suffix.lower()]
    args = [
        "-v",
        "error",
        "-protocol_whitelist",
        "file",
        "-format_whitelist",
        "mov,mp4,m4a,3gp,3g2,mj2" if fmt == "mov" else "matroska,webm" if fmt == "matroska" else fmt,
        "-f",
        fmt,
    ]
    probe = subprocess.run(
        [
            tool("ffprobe"),
            *args,
            "-show_entries",
            "stream=codec_type,codec_name,sample_rate,channels,bits_per_raw_sample:stream_tags:format_tags:stream_disposition=attached_pic",
            "-of",
            "json",
            str(path),
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=30,
    )
    if probe.returncode != 0 or len(probe.stdout) > 262144:
        raise Review("Weitere Audiodatei ohne verwertbare Streamdaten.")
    data = json.loads(probe.stdout)
    streams = data.get("streams", [])
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    if len(audio) != 1 or any(
        s not in audio
        and not (s.get("codec_type") == "video" and s.get("disposition", {}).get("attached_pic") == 1)
        for s in streams
    ):
        raise Review("Genau eine Audiospur ohne Videoinhalt erforderlich.")
    stream = audio[0]
    channels = int(stream["channels"])
    rate = int(stream["sample_rate"])
    if not 1 <= channels <= 8 or not 8000 <= rate <= 384000:
        raise Review("Nicht unterstützte Kanalzahl oder Abtastrate.")
    tags = {k: "" for k in TAGS.values()}
    for group in (stream.get("tags", {}), data.get("format", {}).get("tags", {})):
        for name, value in group.items():
            k = TAGS.get(name.lower().replace(" ", "").replace("_", ""))
            if not k or not isinstance(value, str):
                continue
            if len(value) > 512 or tags[k] and tags[k] != value:
                raise Review("Widersprüchliche Tags in den Audiostreams.")
            tags[k] = value
    legacy = False
    if fmt == "wav":
        # ffprobe may miss a UFID, read an older LIST, or see only the first
        # damaged chunk. Never combine IDs from different legacy tag sets.
        with path.open("rb") as source:
            native = wave_metadata(source)
        legacy = native.get("legacy_wave53", False)
        for key, value in native["tags"].items():
            if (key.startswith("musicbrainz_") and tags[key] and value
                    and tags[key].lower() != value.lower()):
                raise Review("Widersprüchliche WAV-Kennungen.")
            if value or legacy:
                tags[key] = value
    command = [
        tool("ffmpeg"),
        "-nostdin",
        "-xerror",
        "-err_detect",
        "explode",
        "-threads",
        "1",
        *args,
        "-i",
        str(path),
        "-map",
        "0:a:0",
        "-f",
        "s32le",
        "-",
    ]
    pcm = hashlib.sha256()
    total = 0
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        timer = threading.Timer(180, proc.kill)
        timer.start()
        try:
            while chunk := proc.stdout.read(262144):
                pcm.update(chunk)
                total += len(chunk)
                if total > 8 * 3600 * channels * 4 * rate:
                    proc.kill()
                    raise Review("Mehr als acht Stunden pro Aufnahme.")
            if proc.wait() != 0 or not total or total % (channels * 4):
                raise Review("Unvollständige Audiodekodierung.")
        finally:
            timer.cancel()
    return dict(
        tags=tags,
        pcm=pcm.hexdigest(),
        samples=total // (channels * 4),
        bits=32,
        rate=rate,
        channels=channels,
        codec=stream["codec_name"],
        unchanged=sha256_file(path),
        **({"legacy_wave53": True} if legacy else {}),
    )
