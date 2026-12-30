"""Small, transaction-consistent views of the *current* Lidarr catalogue.

Mount the live SQLite directory (including WAL/SHM) read-only at /lidarr-catalog.
Never open it immutable: that would silently ignore uncheckpointed changes.
A missing mount retains the HTTP client. An invalid mount stops the preview.
No database handles or catalogue rows survive into a subsequent approval.
"""
import json
import os
import sqlite3
import stat
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from music_audio import Review
from music_catalog43 import _validate_source
from music_lidarr import positive
from music_orphans40 import need

ROOT = Path('/lidarr-catalog')
MAX_ARTISTS = 50000
MAX_AGE = 30


@dataclass
class Catalogue:
    artists: list
    albums: list


def _source():
    # A missing file inside a mounted directory is NOT a missing mount.
    try:
        root = ROOT.lstat()
    except FileNotFoundError:
        return None
    need(stat.S_ISDIR(root.st_mode) and ROOT.resolve(strict=True) == ROOT
         and os.statvfs(ROOT).f_flag & os.ST_RDONLY,
         'Lidarr-Katalogordner direkt und schreibgeschützt einbinden')
    path = ROOT/'lidarr.db'
    for suffix in ('', '-wal', '-shm', '-journal'):
        item = path.with_name(path.name + suffix)
        try:
            info = item.lstat()
        except FileNotFoundError:
            if suffix:
                continue
            raise Review('Lidarr-Datenbank im Katalogordner fehlt')
        need(stat.S_ISREG(info.st_mode) and info.st_dev == root.st_dev
             and item.resolve(strict=True) == item and os.statvfs(item).f_flag & os.ST_RDONLY,
             'Ungültige Lidarr-Datenbank oder SQLite-Begleitdatei')
    return path


def _artists(db):
    count, = db.execute('SELECT count(*) FROM src.Artists').fetchone()
    need(0 < count <= MAX_ARTISTS, 'Lidarr-Katalog ist leer oder zu groß')
    seen = set()
    rows = []
    for key, mid, name, path, tags, quality, metadata in db.execute("""
            SELECT a.Id, m.ForeignArtistId, m.Name, a.Path, a.Tags, a.QualityProfileId, a.MetadataProfileId
            FROM src.Artists a JOIN src.ArtistMetadata m ON m.Id=a.ArtistMetadataId ORDER BY a.Id"""):
        need(positive(key) not in seen and all(type(s) is str and 0 < len(s) <= 2048 for s in (mid, name, path))
             and type(tags) is str and len(tags) <= 65536, 'Lidarr-Künstlerangaben unvollständig')
        seen.add(key)
        tags = json.loads(tags)
        need(type(tags) is list and all(positive(t) for t in tags) and len(set(tags)) == len(tags),
             'Lidarr-Kennzeichnungen nicht eindeutig')
        rows.append(dict(id=key, foreignArtistId=mid, artistName=name, path=path, tags=tags,
                         qualityProfileId=positive(quality), metadataProfileId=positive(metadata)))
    need(len(rows) == count, 'Unvollständige Künstlerliste im Lidarr-Katalog')
    return rows


def _albums(db, row):
    # Check release and recording collisions across *all* assignments. A track
    # by a guest artist may only occur on a compilation under another album
    # artist. Inactive editions and recordings by unmonitored artists count too.
    need(not db.execute('SELECT 1 FROM src.Albums WHERE ForeignAlbumId=? LIMIT 1', (row['gid'],)).fetchone()
         and not db.execute('SELECT 1 FROM src.AlbumReleases WHERE ForeignReleaseId=? LIMIT 1',
                            (row['ver'],)).fetchone(), 'Album oder Ausgabe bereits vergeben')
    need(not db.execute("""SELECT 1 FROM src.Tracks WHERE ForeignTrackId=?
                       OR (ForeignRecordingId=? AND TrackFileId<>0) LIMIT 1""",
                        (row['tid'], row['rec'])).fetchone(), 'Titelposition oder Aufnahme bereits vorhanden')
    if not row['known']:
        return []
    key = positive(row['known'][0])
    rows = []
    for name, group in db.execute("""SELECT a.Title, a.ForeignAlbumId FROM src.Albums a
                                  JOIN src.Artists ar ON ar.ArtistMetadataId=a.ArtistMetadataId
                                  WHERE ar.Id=? ORDER BY a.Id""", (key,)):
        need(name and group and len(rows) < 50000, 'Albumangaben fehlen oder sind unvollständig')
        rows.append(dict(artistId=key, title=name, foreignAlbumId=group))
    return rows


def _read(db, row):
    db.execute('BEGIN')
    try:
        _validate_source(db)
        return Catalogue(_artists(db), _albums(db, row) if row is not None else [])
    finally:
        db.rollback()


def select(api, targets, row=None):
    """Project just the local fields needed for one preview or confirmation.

    Revalidate every relevant profile with the API. Also check a live anchor
    when both artists are new. Release SQLite locks before network requests.
    A concurrent DB commit prompts a fresh comparison of all relevant data.
    """
    try:
        path = _source()
        if path is None:
            return None
        original = path.stat()
        started = time.monotonic()
        with closing(sqlite3.connect(':memory:', uri=True, timeout=3)) as db:
            db.execute('PRAGMA trusted_schema=OFF')
            db.execute('ATTACH DATABASE ? AS src', (path.as_uri()+'?mode=ro',))
            db.execute('PRAGMA query_only=ON')
            version = db.execute('PRAGMA src.data_version').fetchone()
            view = _read(db, row)
            indices = [i for i, a in enumerate(view.artists) if a['foreignArtistId'] in targets]
            need(len(indices) == len({view.artists[i]['foreignArtistId'] for i in indices}),
                 'Doppelte Künstlerkennung im Lidarr-Katalog')
            checked = {}
            for i in indices or [-1]:
                artist = view.artists[i]
                live = api.get('artist/' + str(artist['id']))
                need(isinstance(live, dict) and all(live.get(k) == v for k,v in artist.items()),
                     'Lidarr-Profil und Katalog stimmen nicht überein')
                checked[i] = live
            if version != db.execute('PRAGMA src.data_version').fetchone():
                need(_read(db, row) == view, 'Lidarr-Katalog wurde während der Prüfung geändert')
            need(_source() == path and os.path.samestat(original, path.stat())
                 and 0 <= time.monotonic() - started < MAX_AGE, 'Lidarr-Katalog erneut prüfen')
            for i, profile in checked.items():
                view.artists[i] = profile
            return view
    except Review:
        raise
    except (OSError, sqlite3.Error, TypeError, ValueError, RecursionError) as exc:
        raise Review('Lidarr-Katalog nicht aktuell lesbar') from exc
