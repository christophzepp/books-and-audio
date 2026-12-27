"""Read-only Beets commands on verified, private Books & Audio working copies."""

import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile

from music_audio import Review, sha256_file
import music_metadata


COMMANDS = {
    'version': ('version',),
    'fields': ('fields',),
    'list': ('list', '-f', '$artist · $album · $disc-$track · $title · $format · $bitrate'),
    'stats': ('stats',),
    'artists': ('list', '-f', '$artist'),
    'albums': ('list', '-f', '$albumartist · $album'),
    'tags': ('list', '-f', '$title · $year · $genre · $mb_trackid · $mb_albumid'),
}


def _copy_path(row):
    if (
        row.get('status') != 'inspected'
        or row.get('ext') not in ('.flac', '.mp3')
        or not re.fullmatch('[a-f0-9]{32}', row.get('id', ''))
    ):
        raise Review('Nur geprüfte, gespeicherte MP3- und FLAC-Arbeitskopien sind zulässig.')
    path = music_metadata.path_of(row)
    info = path.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or info.st_size != row['size']
        or sha256_file(path) != row.get('hash')
    ):
        raise Review('Die Arbeitskopie wurde verändert. Auswahl bitte neu prüfen.')
    return path


def run(db, ctx, p):
    from care23_beets import source, rows

    if p.get('op') == 'list_copies':
        return dict(
            choices=[
                dict(id=r['id'], label=r['name'], album=r['album'])
                for r in rows(db)
                if r['status'] == 'inspected'
            ],
            commands=list(COMMANDS),
        )
    op = p.get('op')
    ids = p.get('ids', [])
    if not isinstance(op, str) or op not in COMMANDS:
        raise Review('Unbekannter Beets-Befehl.')
    if (
        not isinstance(ids, list)
        or len(ids) > 20
        or any(not isinstance(i, str) for i in ids)
        or len(set(ids)) != len(ids)
    ):
        raise Review('Bis zu 20 unterschiedliche Kopien auswählen.')
    if op in ('version', 'fields'):
        ids = []
    elif not ids:
        raise Review('Mindestens eine geprüfte Arbeitskopie markieren.')
    if ids and not ctx['media_allowed']():
        raise Review('Das Medienfenster ist geschlossen.')
    beet = shutil.which('beet')
    if not beet:
        raise Review('Die Beets-Bibliothek ist nicht installiert.')
    with tempfile.TemporaryDirectory(prefix='ba-beets-') as tmp:
        env = dict(
            HOME=tmp,
            BEETSDIR=tmp,
            LANG='C.UTF-8',
            PATH=os.environ.get('PATH', '/usr/bin:/bin'),
            OPENBLAS_NUM_THREADS='1',
            OMP_NUM_THREADS='1',
        )

        def invoke(*args):
            try:
                result = subprocess.run(
                    [beet, '-l', str(Path(tmp) / 'session.db'), '-d', tmp, *args],
                    cwd=tmp,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    timeout=60,
                    check=True,
                )
            except (OSError, subprocess.SubprocessError):
                raise Review('Beets konnte die Auswahl nicht auswerten.') from None
            return result.stdout[:32768].decode('utf8', 'replace').strip()

        choice = [source(db, i) for i in ids]
        if choice:
            paths = [str(_copy_path(r)) for r in choice]
            invoke('import', '-A', '-C', '-W', '-P', '-q', '-s', *paths)
        result = invoke(*COMMANDS[op])
        for r in choice:
            _copy_path(r)
        if op in ('albums', 'artists'):
            result = '\n'.join(sorted(set(result.splitlines())))
        return dict(output=result, count=len(ids), op=op)
