"""Local Beets writer for confirmed, unlinked import copies.

Adapted from TypNull/Tubifarry 962a07d4, Notifications/QueueCleaner/
QueueCleaner.cs RetagWithBeets and Core/Python/Scripts/beets_handler.py
retag, sync, _recordings_to_write. MIT, Copyright (c) 2026 TypNull.
See third_party/discovery/Tubifarry-LICENSE.txt.

Our import plan already has the confirmed release, position and recording.
Do not start a second online match or open the shared Beets database.
"""

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

FIELDS = {
    "title": "title",
    "album": "album",
    "artist": "artist",
    "albumartist": "albumartist",
    "tracknumber": "track",
    "discnumber": "disc",
    "musicbrainz_albumid": "mb_albumid",
    "musicbrainz_trackid": "mb_trackid",
    "musicbrainz_releasetrackid": "mb_releasetrackid",
}
IDS = ("musicbrainz_albumid", "musicbrainz_trackid", "musicbrainz_releasetrackid")
COMPAT = {
    "album_artist": "albumartist",
    "album artist": "albumartist",
    "track": "tracknumber",
    "disc": "discnumber",
}


def _recordings_to_write(confirmed, pinned):
    # Tubifarry's release-specific uniqueness check.
    recordings = {}
    for path, supported in confirmed.items():
        options = supported.get(pinned, set()) if pinned else set().union(*supported.values())
        if len(options) == 1:
            recordings[path] = next(iter(options))
    return recordings


def _worker():
    """Beets' interpreter, invoked with -I, a private directory and no plugins."""
    import beets
    from beets.library import Item
    from mediafile import MediaFile

    beets.config.read(user=False, defaults=True)
    beets.config["plugins"].set([])
    request = json.loads(sys.stdin.buffer.read(32768))
    path = Path.cwd() / ("work" + request["ext"])
    if request["ext"] not in (".mp3", ".flac") or path.is_symlink() or path.stat().st_nlink != 1:
        raise ValueError
    release, recording, position = request["ids"]
    updates = {}
    for field, value in request["changes"].items():
        name = FIELDS[field]
        if name in ("disc", "track"):
            value = int(value)
        updates[name] = value

    # Restrict the fields copied from the full model. Rewriting the whole model
    # would normalize unrelated multi-value metadata, comments or dates.
    class ApprovedItem(Item):
        pass

    item = ApprovedItem.from_path(os.fsencode(path))
    ApprovedItem._media_fields = frozenset()
    item.write(tags=updates, id3v23=False)

    # Re-open through both readers instead of trusting the model in memory.
    clean = Item.from_path(os.fsencode(path))
    media = MediaFile(str(path))
    for reader in (clean, media):
        if (reader.mb_albumid, reader.mb_trackid, reader.mb_releasetrackid) != (
            release,
            recording,
            position,
        ):
            raise ValueError
    print(json.dumps({"written": sorted(request["changes"]), "version": beets.__version__}))


def _python():
    from music_audio import Review

    if os.getenv("BA_BEETS_VENV"):
        import beets_runtime25

        return beets_runtime25.runtime("BA_BEETS_VENV")
    exe = shutil.which("beet")
    python = Path(exe).with_name("python3") if exe else None
    if not python or not python.is_absolute() or not python.is_file():
        raise Review("Beets-Laufzeit fehlt. Profil und Installation prüfen.")
    return python


def _run(home, temp, ids, edits):
    from music_audio import Review

    try:
        proc = subprocess.run(
            [str(_python()), "-I", "-B", str(Path(__file__).absolute())],
            cwd=home,
            env={
                "HOME": str(home),
                "BEETSDIR": str(home),
                "LANG": "C.UTF-8",
                "OMP_NUM_THREADS": "1",
                "OPENBLAS_NUM_THREADS": "1",
            },
            input=json.dumps(
                {"ids": ids, "changes": edits, "ext": temp.suffix}, ensure_ascii=False
            ).encode(),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=60,
            check=True,
        )
        result = json.loads(proc.stdout)
        if result["written"] != sorted(edits) or not result["version"]:
            raise ValueError
        return str(result["version"])[:40]
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError):
        raise Review(
            "Beets konnte die freigegebenen Tags nicht schreiben und zurücklesen. Kopie unverändert."
        ) from None


def _guard(path, stage):
    from music_audio import Review, stamp

    folder = path.parent
    if (
        folder.parent != stage
        or not re.fullmatch(r"[a-f0-9]{32}", folder.name)
        or not re.fullmatch(r"(?:[0-9]{4}|source)\.(?:mp3|flac)", path.name)
        or not stage.is_absolute()
        or not folder.is_dir()
        or folder.is_symlink()
        or folder.stat().st_uid != os.geteuid()
        or folder.stat().st_mode & 0o022
    ):
        raise Review("Beets schreibt nur in neu vorbereitete, private Importkopien.")
    file = path.lstat()
    if not stat.S_ISREG(file.st_mode) or file.st_nlink != 1 or file.st_uid != os.geteuid():
        raise Review("Verknüpfte oder fremde Arbeitskopie.")
    return stamp(file)


def _values(tags, edits, release, edition_change):
    from music_audio import Review

    if not edits or edits.keys() - FIELDS.keys() or not release:
        raise Review("Beets benötigt freigegebene Felder und eine bestätigte Ausgabe.")
    ids = tuple(edits.get(key) or tags.get(key) for key in IDS)
    if any(
        not isinstance(value, str) or not value.strip() or len(value) > 512 or not value.isprintable()
        for value in (*ids, *edits.values())
    ):
        raise Review("Unvollständige Aufnahme, Ausgabe oder Tagwerte.")
    if ids[0] != release:
        raise Review("Beets-Zuordnung weicht von der bestätigten Aufnahme ab.")
    if edition_change:
        if not all(tags.get(k) for k in IDS) or tags[IDS[0]] == release or tags[IDS[1]] != ids[1]:
            raise Review("Ausgabewechsel ohne identische Aufnahme.")
    # Release and position are fixed. Tubifarry's _recordings_to_write
    # resolves the recording candidates from source and requested metadata.
    elif any(tags.get(IDS[i]) and tags[IDS[i]] != ids[i] for i in (0, 2)):
        raise Review("Vorhandene MusicBrainz-Kennung widerspricht der bestätigten Ausgabe.")
    for key in ("tracknumber", "discnumber"):
        if key in edits and not re.fullmatch("[1-9][0-9]{0,4}", edits[key]):
            raise Review("Beets benötigt eine eindeutige numerische Titel- oder Datenträgernummer.")
    return ids


def _check_contents(path, before, edits):
    from music_audio import Review, verify_copy

    after = verify_copy(path)
    if any(after[k] != before[k] for k in ("pcm", "samples", "channels", "rate", "bits")):
        raise Review("Beets hat den Toninhalt verändert.")
    expected = before["tags"] | edits
    if any(after["tags"].get(key) != value for key, value in expected.items()):
        raise Review("Die geschriebenen Metadaten stimmen nicht mit der freigegebenen Auswahl überein.")


def _retained(path, edits):
    """Preserve secondary values and artwork outside the approved album fields."""
    import mutagen

    from music_audio import Review, digest

    tags = mutagen.File(path, easy=True)
    remaining = {}
    for key, values in tags.items():
        # MediaFile mirrors four FLAC keys for compatibility. Accept only
        # aliases with the exact selected value, never a conflicting old alias.
        if key in COMPAT and COMPAT[key] in edits:
            if list(values) != [edits[COMPAT[key]]]:
                raise Review("Zusätzliche Metadaten widersprechen der gewählten Ausgabe.")
            continue
        if key in edits:
            if len(values) > 1:
                raise Review("Ein zu änderndes Feld enthält weitere Werte. Einzeln prüfen.")
        else:
            remaining[key] = [str(x) for x in values]
    media = mutagen.File(path)
    if path.suffix == ".flac":
        pictures = media.pictures
    else:
        pictures = media.tags.getall("APIC") if media.tags else []
    artwork = [(p.type, p.desc, p.mime, hashlib.sha256(p.data).hexdigest()) for p in pictures]
    return digest([remaining, sorted(artwork)])


def select(db, release, original, *, edition_change=False):
    """The caller supplies a hash from copy_checked or the inspected source."""
    from imports25 import settings

    if not settings(db)["beets_write"]:
        return None

    def write(path, proof, edits):
        from music22 import STAGE
        from music_audio import Review, copy_checked, mounted, sha256_file

        ids = _values(proof["tags"], edits, release, edition_change)
        source = _guard(path, mounted(STAGE))
        # Pin the recording to the same album selected by the import planner.
        confirmed = {path: {ids[0]: {ids[1], proof["tags"].get(IDS[1]) or ids[1]}}}
        if _recordings_to_write(confirmed, release).get(path) != ids[1]:
            raise Review("Aufnahme nicht eindeutig.")
        with tempfile.TemporaryDirectory(prefix=".beets-retag-", dir=STAGE) as scratch:
            home = Path(scratch)
            temp = home / ("work" + path.suffix)
            if copy_checked(STAGE, path.relative_to(STAGE), temp, source) != original:
                raise Review("Die vorbereitete Kopie hat sich geändert.")
            retained = _retained(temp, edits)
            version = _run(home, temp, ids, edits)
            if temp.is_symlink() or not temp.is_file() or temp.stat().st_nlink != 1:
                raise Review("Beets-Ergebnis fehlt oder ist verknüpft.")
            _check_contents(temp, proof, edits)
            if _retained(temp, edits) != retained:
                raise Review("Beets hat weitere Tags oder Cover verändert. Kopie unverändert.")
            if source != _guard(path, STAGE) or sha256_file(path) != original:
                raise Review("Die Arbeitskopie wurde während der Prüfung geändert.")
            with temp.open("rb") as f:
                os.fchmod(f.fileno(), path.stat().st_mode & 0o660)
                os.fsync(f.fileno())
            os.replace(temp, path)
            return "Beets " + version

    return write


if __name__ == "__main__":
    _worker()
