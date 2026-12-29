"""Export only music metadata to an independent NVMe snapshot for the operator."""
import argparse
import contextlib
import os
import sqlite3
import tempfile
from pathlib import Path

from music_orphans40 import need, path_root

FIELDS = {
'Tracks':'Id ForeignTrackId Title TrackFileId Duration MediumNumber AbsoluteTrackNumber TrackNumber ForeignRecordingId AlbumReleaseId ArtistMetadataId',
'AlbumReleases':'Id ForeignReleaseId AlbumId Title Status Duration Disambiguation Country ReleaseDate TrackCount Monitored',
'Albums':'Id ForeignAlbumId Title CleanTitle Monitored ReleaseDate AlbumType SecondaryTypes Disambiguation ArtistMetadataId AnyReleaseOk',
'Artists':'Id CleanName Path Monitored QualityProfileId Tags MetadataProfileId ArtistMetadataId MonitorNewItems',
'ArtistMetadata':'Id ForeignArtistId Name Disambiguation Type Status',
'TrackFiles':'Id AlbumId Quality Size Path'}


def _validate_source(db):
    """Require actual Lidarr columns, never a view or a computed substitute."""
    tables = {name.casefold() for schema, name, kind, *_ in db.execute('PRAGMA src.table_list')
              if schema == 'src' and kind == 'table'}
    for name, fields in FIELDS.items():
        need(name.casefold() in tables, 'Lidarr-Tabelle fehlt oder ist keine Tabelle: ' + name)
        columns = {row[1].casefold() for row in db.execute(f'PRAGMA src.table_xinfo({name})') if row[6] == 0}
        need(all(field.casefold() in columns for field in fields.split()),
             'Lidarr-Spalten fehlen oder sind berechnet: ' + name)


def _unused(output):
    # Never associate a fresh snapshot with an orphaned journal or WAL.
    return not any(os.path.lexists(str(output) + suffix) for suffix in ('', '-journal', '-wal', '-shm'))


def export(source, output):
    source, output = Path(source), Path(output)
    parent = path_root(output.parent)
    need(source.is_absolute() and source.is_file() and source.resolve(strict=True)==source
         and _unused(output) and not parent.is_relative_to(source.parent)
         and not parent.samefile(source.parent),
         'Lidarr-Datenbank und neuen Ablageort trennen')
    with tempfile.TemporaryDirectory(dir=parent) as temp:
        dest = Path(temp)/'snapshot.sqlite'
        with contextlib.closing(sqlite3.connect(dest.as_uri()+'?mode=rwc',uri=True)) as db:
            db.execute('PRAGMA trusted_schema=OFF')
            db.execute('PRAGMA temp_store=FILE')
            db.execute('ATTACH DATABASE ? AS src', (source.as_uri()+'?mode=ro',))
            db.execute('BEGIN')
            _validate_source(db)
            for table, names in FIELDS.items():
                cols = ','.join(names.split())
                db.execute(f'CREATE TABLE main.{table} AS SELECT {cols} FROM src.{table}')
            db.commit()
            db.execute('DETACH DATABASE src')
            for table, names in [('Tracks','Id AlbumReleaseId ForeignRecordingId'),
                                 ('Albums','Id ArtistMetadataId ForeignAlbumId'), ('AlbumReleases','Id AlbumId'),
                                 ('Artists','Id ArtistMetadataId'), ('ArtistMetadata','Id'), ('TrackFiles','Id')]:
                for k in names.split():
                    unique = 'UNIQUE' if k == 'Id' else ''
                    db.execute(f'CREATE {unique} INDEX ix{table}{k} ON {table}({k})')
            db.commit()
            need(db.execute('PRAGMA quick_check').fetchall()==[('ok',)], 'Katalogprüfung fehlgeschlagen')
            counts = {table:db.execute(f'SELECT count(*) FROM {table}').fetchone()[0] for table in FIELDS}
            need(all(counts[name] for name in FIELDS if name != 'TrackFiles'), 'Katalog ist leer oder unvollständig')
        dest.chmod(0o600)
        need(_unused(output), 'Ziel inzwischen belegt')
        os.link(dest, output)
    return counts


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description='Lidarr-Katalog ohne Zugangsdaten exportieren')
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    print(export(args.source, args.out))
