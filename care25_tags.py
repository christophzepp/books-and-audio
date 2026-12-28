"""Tagging and media post-processing for independent Beets working copies.
Based on Beets-Flask plugin profiles (articles, albumtypes, scrub, zero, fromfilename,
inline, convert, edit, keyfinder) and Tubifarry's metadata and lyrics workflow.
No shell execution. Unrecognized or unsafe templates are rejected.
"""

import array
import math
from pathlib import Path
import re
import subprocess
import sys
import mutagen
import care24_lyrics
import music_audio
from music_audio import Review

FIELDS = (
    "title",
    "artist",
    "album",
    "albumartist",
    "genre",
    "tracknumber",
    "discnumber",
    "date",
    "musicbrainz_albumid",
    "musicbrainz_trackid",
    "musicbrainz_releasetrackid",
    "musicbrainz_albumtype",
)
MODES = {"as_is", "edit", "convert"}
ACTIONS = dict(
    articles=False,
    albumtype=False,
    scrub=False,
    zero=[],
    derive=False,
    expression="",
    key=False,
    embed=False,
    lrc=False,
    replace=False,
    cover="",
    cover_size=500,
    convert=False,
    mp3_quality=0,
    flac_level=-1,
    rename=False,
    gain=False,
)


def validate(values):
    import care32_inline
    if type(values) is not dict:
        raise Review("Plugin-Auswahl prüfen")
    values={"mp3_quality":0,"flac_level":-1,**values}
    rules = care32_inline.validate(values.pop("rules32", []))
    if (
        set(values) != set(ACTIONS)
        or any(type(values[k]) is not type(v) for k, v in ACTIONS.items())
        or any(k not in FIELDS for k in values["zero"])
        or len(values["expression"]) > 250
        or len(values["cover"]) > 800
        or not 0<=values["mp3_quality"]<=9
        or not -1<=values["flac_level"]<=12
        or values["cover_size"] not in (128, 256, 500, 800, 1024, 1500)
    ):
        raise Review("Plugin-Auswahl prüfen")
    if rules:
        values["rules32"] = rules
    return values


def expression(src, tags):
    if type(src) is not str or len(src) > 250:
        raise Review("Ausdruck zu lang")
    if src.startswith("@"):
        from beets31 import named
        return named(src[1:],safe_tags(tags))

    import care32_inline
    return care32_inline.evaluate(src, care32_inline.projected(tags))


def analyze(path, duration=25):
    # Chroma with normalized Krumhansl-Schmuckler major/minor templates.
    step = max(1, math.ceil(duration * 2 / 120))
    # Sample through the entire recording, at most 120 half-second windows.
    filt = (
        r"aresample=4096,asetnsamples=n=2048:p=0,aselect=not(mod(n\,%d)),asetpts=N/SR/TB"
        % step
    )
    raw = subprocess.run(
        [
            music_audio.tool("ffmpeg"),
            "-hide_banner",
            "-nostdin",
            "-v",
            "error",
            "-threads",
            "1",
            "-protocol_whitelist",
            "file",
            "-f",
            path.suffix[1:],
            "-i",
            str(path),
            "-map",
            "0:a:0",
            "-af",
            filt,
            "-t",
            "60",
            "-ac",
            "1",
            "-ar",
            "4096",
            "-f",
            "s16le",
            "pipe:1",
        ],
        check=True,
        capture_output=True,
        timeout=90,
    ).stdout
    samples = array.array("h", raw)
    if sys.byteorder != "little":
        samples.byteswap()
    chroma = [0.0] * 12
    if len(samples) < 2048:
        raise Review("Für die Tonart ist eine längere Aufnahme nötig")
    for midi in range(36, 84):
        weight = 2 * math.cos(2 * math.pi * 440 * (2 ** ((midi - 69) / 12)) / 4096)
        for start in range(0, len(samples) - 2047, 2048):
            a = b = 0
            for sample in samples[start : start + 2048]:
                a, b = sample + weight * a - b, a
            chroma[midi % 12] += math.sqrt(max(0, a * a + b * b - a * b * weight))

    def normalize(x):
        mean = sum(x) / 12
        scale = math.sqrt(sum((i - mean) ** 2 for i in x))
        if not scale:
            raise Review("Keine eindeutige Tonart")
        return [(i - mean) / scale for i in x]

    chroma = normalize(chroma)
    names = "C C# D Eb E F F# G Ab A Bb B".split()
    results = []
    for suffix, profile in [
        ("", [6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88]),
        ("m", [6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17]),
    ]:
        weights = normalize(profile)
        for root, note in enumerate(names):
            results.append(
                (
                    sum(x * weights[(i - root) % 12] for i, x in enumerate(chroma)),
                    note + suffix,
                )
            )
    best, note = max(results)
    if best < 0.45:
        raise Review("Keine sichere Tonart")
    return note


def safe_tags(values):
    if (
        not isinstance(values, dict)
        or not set(values) <= set(FIELDS)
        or any(
            type(s) is not str or len(s) > 500 or (s and not s.isprintable())
            for s in values.values()
        )
    ):
        raise Review("Metadatenfelder prüfen")
    return {k: v.strip() for k, v in values.items()}


def validate_plan(sources, outputs):
    """Run the same identity checks before both previews and the actual import."""
    albums, editions, positions = set(), set(), set()
    collision = renumbered = False
    for old, new in zip(sources, outputs, strict=True):
        # Match care25_beets.jobs() exactly, including album-artist fallback.
        albums.add(tuple(v.casefold() for v in
                         (new.get("album", ""), new.get("albumartist") or new.get("artist", ""),
                          new.get("musicbrainz_albumid", ""))))
        release_track = new.get("musicbrainz_releasetrackid", "").casefold()
        if release_track:
            if release_track in editions:
                raise Review("MusicBrainz-Ausgabetitel mehrfach zugeordnet")
            editions.add(release_track)
        position = []
        for field in ("discnumber", "tracknumber"):
            raw = new.get(field, "")
            changed = raw != old.get(field, "")
            renumbered |= changed
            match = re.fullmatch(r"([0-9]{1,6})(?:/([0-9]{1,6}))?", raw)
            if changed and raw and (not match or not int(match[1])
                                   or match[2] and int(match[2]) < int(match[1])):
                raise Review("Disc- und Titelnummer als positive Zahl oder Nummer/Gesamtzahl angeben")
            position.append(int(match[1]) if match else 0)
        disc, track = position
        if track:
            key = (disc or 1, track)
            collision |= key in positions
            positions.add(key)
    if len(albums) != 1:
        raise Review("Je Auftrag ein Album mit einheitlichem Albuminterpreten und Ausgabe wählen")
    if collision and renumbered:
        raise Review("Die Änderung würde eine Disc- und Titelnummer mehrfach vergeben")


def tags(entry, opts, extra=None):
    raw = entry["proof"]["tags"]
    t = {k: v for k, v in raw.items() if k in FIELDS and v}
    if opts["derive"]:
        fields = Path(entry["name"]).stem.split(" - ")
        if len(fields) == 4:
            for k, v in zip(("artist", "album", "tracknumber", "title"), fields):
                t.setdefault(k, v)
        elif len(fields) == 2:
            t.setdefault("tracknumber" if fields[0].isdigit() else "artist", fields[0])
            t.setdefault("title", fields[1])
    if opts["articles"]:
        for k in ("artist", "albumartist"):
            if t.get(k):
                t[k] = re.sub(
                    r"^(The|A|An|Die|Der|Das|Ein|Eine)\s+(.+)$",
                    r"\2, \1",
                    t[k],
                    flags=re.I,
                )
    if opts["albumtype"] and not t.get("musicbrainz_albumtype"):
        match = re.search(
            r"\b(EP|Single|Compilation|Soundtrack|Live)\b", t.get("album", ""), re.I
        )
        t["musicbrainz_albumtype"] = match[1].lower() if match else "album"
    t.update(safe_tags(extra or {}))
    if opts["expression"]:
        t["title"] = expression(opts["expression"], t)
    t.update({k: "" for k in opts["zero"]})
    return safe_tags(t)


def apply(db, ctx, path, entry, opts, values, cover=None, automatic=False):
    proof = entry["proof"]
    # The audio proof retains only the first value of several fields. It is not
    # sufficient to reconstruct a multivalued tag after a format conversion.
    preserve = {}
    item = None
    if path.suffix in music_audio.AUDIO:
        item = mutagen.File(path, easy=True)
        if item is None:
            raise Review("Metadaten der Arbeitskopie nicht lesbar")
        for key in FIELDS:
            if opts["scrub"] and key not in values:
                continue
            current = item.get(key, [])
            if not current:
                continue
            first = str(current[0])
            if key not in values or values[key] == first or values[key] and values[key] == first.strip():
                if len(current) > 80 or any(len(str(v)) > 2048 for v in current):
                    raise Review("Zu viele oder zu lange Tagwerte für die sichere Übernahme")
                preserve[key] = [values.get(key, first), *map(str, current[1:])]
        if path.suffix == ".flac" and (opts["convert"] or opts.get("flac_level", -1) >= 0):
            item = None
    if path.suffix not in music_audio.AUDIO:
        from care26_playback import convert
        from imports25_audio import allowed
        if path.suffix not in allowed(db):
            raise Review("Zusätzliche Formate bitte in der Importprüfung freigeben")
        path,proof=convert(path,proof,min(2**30,db.config['max_mb']*1048576))
    if path.suffix==".flac" and not opts["convert"] and opts.get("flac_level",-1)>=0:
        # Convert on the work file only. A lossless import must preserve every sample.
        new=path.with_suffix(".compressed.flac")
        subprocess.run([music_audio.tool("ffmpeg"),"-v","error","-nostdin","-n","-threads","1","-protocol_whitelist","file",
                        "-f","flac","-i",str(path),"-map","0:a:0","-map_metadata","0","-c:a","flac",
                        "-compression_level",str(opts["flac_level"]),str(new)],
                       check=True,timeout=180,stderr=subprocess.DEVNULL)
        current=music_audio.verify_copy(new)
        if any(current[k]!=proof[k] for k in ("channels","samples","rate","pcm")):
            raise Review("Audiodaten nach FLAC-Komprimierung verändert")
        new.replace(path)
        proof=current
    if opts["convert"] and path.suffix == ".flac":
        new = path.with_suffix(".mp3")
        if new.exists():
            raise Review("Konvertierungsziel belegt")
        subprocess.run(
            [
                music_audio.tool("ffmpeg"),
                "-hide_banner",
                "-nostdin",
                "-v",
                "error",
                "-threads",
                "1",
                "-protocol_whitelist",
                "file",
                "-f",
                "flac",
                "-i",
                str(path),
                "-map",
                "0:a:0",
                "-map_metadata",
                "0",
                "-c:a",
                "libmp3lame",
                "-q:a",
                str(opts.get('mp3_quality',0)),
                str(new),
            ],
            check=True,
            timeout=180,
            stderr=subprocess.DEVNULL,
        )
        check = music_audio.verify_copy(new)
        if (
            proof["channels"] != check["channels"]
            or abs(proof["samples"] / proof["rate"] - check["samples"] / check["rate"])
            > 0.15
        ):
            raise Review("Laufzeit nach Konvertierung verändert")
        path.unlink()
        path = new
        proof = check
    if item is None:
        item = mutagen.File(path, easy=True)
    if item is None:
        raise Review("Metadaten der Zieldatei nicht lesbar")
    if opts["scrub"]:
        item.delete()
        item = mutagen.File(path, easy=True)
        if item is None:
            raise Review("Arbeitskopie nach Tagbereinigung nicht lesbar")
    if item.tags is None:
        item.add_tags()
    expected = {key: [value] if value else [] for key, value in values.items()} | preserve
    changed = False
    try:
        for key, wanted in expected.items():
            if list(map(str, item.get(key, []))) == wanted:
                continue
            if wanted:
                item[key] = wanted
            else:
                del item[key]
            changed = True
        if changed:
            item.save()
    except (ValueError, KeyError, TypeError, mutagen.MutagenError):
        raise Review("Tagwerte werden vom Zielformat nicht unterstützt") from None
    del item
    if opts["key"]:
        note = analyze(path, proof["samples"] / proof["rate"])
        item = mutagen.File(path)
        if path.suffix == ".mp3":
            from mutagen.id3 import TKEY

            item.tags.add(TKEY(encoding=3, text=note))
        else:
            item["initialkey"] = note
        item.save()
    ext = dict(cover=cover)
    if opts["embed"] or opts["lrc"]:
        data = dict(values, duration=round(proof["samples"] / proof["rate"]))
        quality, lines, _, _ = care24_lyrics.select(db, ctx, data, automatic)
        if not quality and opts["lrc"]:
            raise Review("Für LRC fehlen Zeitstempel")
        ext["lyrics"] = care24_lyrics.export(lines, "lrc" if quality else "txt", data)
        if opts["lrc"]:
            sidecar = path.with_suffix(".lrc")
            if sidecar.exists() and not opts["replace"]:
                raise Review("LRC bereits vorhanden")
            with sidecar.open("w" if opts["replace"] else "x", encoding="utf-8") as f:
                f.write(ext["lyrics"])
    settings = dict(
        tags=False,
        gain=opts["gain"],
        lyrics=opts["embed"],
        cover=bool(cover),
        convert=False,
    )
    if opts["embed"] or opts["gain"] or cover:
        music_audio.edit_copy(
            path,
            dict(file=path.name),
            settings,
            proof,
            path.parent,
            Path("."),
            {},
            external=ext,
        )
    verified = music_audio.verify_copy(path)
    if proof["pcm"] != verified["pcm"]:
        raise Review("Audio nach Verschlagwortung verändert")
    final = mutagen.File(path, easy=True)
    if final is None or any(list(map(str, final.get(k, []))) != wanted for k, wanted in expected.items()):
        raise Review("Gespeicherte Tags weichen von der Vorschau ab")
    return path, verified


def filename(name, values, ext, rename):
    track = (values.get("tracknumber", "").split("/")[0] or "0").zfill(2)
    raw = (
        (track + " - " + values["title"])
        if rename and values.get("title")
        else Path(name).stem
    )
    clean = re.sub(r"[^\w \-+.,&()]", "_", raw).strip(" .")
    # Leave room for an optional collision prefix and extension on UTF-8 filesystems.
    stem = clean[:80].encode("utf-8")[:240].decode("utf-8", "ignore").rstrip(" .")
    return (stem or "Titel") + ext
