"""Verify the bundled engines off-line against the locked source manifest."""

from hashlib import sha256
import json
from pathlib import Path
import tarfile

VENDOR = Path(__file__).resolve().parent / 'third_party'
LOCK = VENDOR / 'originals.json'
# Provenance is kept separate from the operational workflow.
FEATURES = {
    'lidarr-cleaner': (
        'Lidarr Cleaner',
        'Filter, Warteschlange und Einzeltitel',
        'Zurückstellungen mit Gruppen, Fristen und erneuter Prüfung im Musikprofil.',
    ),
    'importarr': (
        'Importarr',
        'Fehlerklassen, Webhook und Zuordnungswerkzeuge',
        'Die KI liefert eine Vorschau. Die Übernahme durchläuft die Audioprüfung.',
    ),
    'lidarr-ai-import': (
        'Lidarr AI Import',
        'Diskografie, Ausgabenvergleich und Lückenbericht',
        'Lidarr und ein für die Aufgabe freigegebenes Modell verwenden.',
    ),
    'powarr': (
        'Powarr',
        'Bewertung, Importabgleich, Entdeckung und Playlists',
        'Katalog und Entscheidungen werden direkt im Programm gespeichert.',
    ),
    'arr-mcp': (
        'arr-mcp',
        'Medienwerkzeuge, Vorlagen und Ressourcen',
        'Unter KI → Werkzeuge einrichten. Externe Konten benötigen eigene Freigaben.',
    ),
    'beets-flask': (
        'Beets-Flask',
        'Eingänge, Kandidaten und Metadaten',
        'Beets verarbeitet die Arbeitskopien. Fortschritt und Auswahl bleiben hier sichtbar.',
    ),
    'beets-lidarr-mapper': (
        'Beets-Lidarr-Mapper',
        'Ordner ohne Zuordnung, Tags und Wiederaufnahme',
        'Frühere Listen können mit dem aktuellen Importplan abgeglichen werden.',
    ),
    'Tubifarry': (
        'Tubifarry',
        'Anbieterabgleich, Suchläufe und Nachbearbeitung',
        'Eigene Quellen und lokale Ausgaben unter Musik bearbeiten.',
    ),
    'Cleanuparr': (
        'Cleanuparr',
        'Filterlisten, Seedregeln und Verlauf',
        'Quellen und Aufbewahrung verwenden die Musikprofile und Downloadclients.',
    ),
}


def checksum(path):
    if path.is_symlink() or not path.is_file():
        return None
    h = sha256()
    with path.open('rb') as binary:
        for chunk in iter(lambda: binary.read(128 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def verify(folder=VENDOR, archives=None):
    """Reads only bundled files and optional explicit original archives, never media or app settings."""
    data = json.loads((folder / 'originals.json').read_text('utf8'))
    if data.keys() != FEATURES.keys():
        raise ValueError('Unvollständige Quellenliste.')
    checks = []
    for name, (title, feature, scope) in FEATURES.items():
        project = data[name]
        ref = None
        if archives:
            archive = archives / (name + '.tar.gz')
            if checksum(archive) != project['archive_sha256']:
                raise ValueError('Abweichendes Originalarchiv für ' + title)
            ref = {}
            with tarfile.open(archive, mode='r:gz') as tar:
                for m in tar:
                    if m.isfile():
                        ref[m.name.split('/', 1)[1]] = sha256(tar.extractfile(m).read()).hexdigest()
            if len(ref) != project['files']:
                raise ValueError('Unvollständiges Originalarchiv für ' + title)
        failed = []
        for path, metadata in project['bundled'].items():
            file = folder / path
            if (
                not file.resolve().is_relative_to(folder.resolve())
                or checksum(file) != metadata['sha256']
                or (
                    ref is not None
                    and 'origin' in metadata
                    and ref.get(metadata['origin']) != metadata['sha256']
                )
            ):
                failed.append(path)
        matched = sum('origin' in meta for meta in project['bundled'].values())
        files = [
            folder / p
            for p, m in project['bundled'].items()
            if 'origin' in m and Path(p).suffix in ('.py', '.ts', '.js', '.cs') and p not in failed
        ]
        lines = sum(len(file.read_bytes().splitlines()) for file in files)
        checks.append(
            dict(
                name=name,
                title=title,
                source=project['source'],
                revision=project['source'].rsplit('/', 1)[-1],
                identical=matched,
                adapted=len(project['bundled']) - matched,
                original_code_files=len(files),
                original_code_lines=lines,
                feature=feature,
                scope=scope,
                files=len(project['bundled']),
                failed=failed,
                ok=bool(project['bundled']) and not failed,
            )
        )
    return {'checks': checks, 'ok': all(row['ok'] for row in checks)}


if __name__ == '__main__':
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument('--archives', type=Path, help='Ordner mit den neun unveränderten GitHub-Archiven')
    parser.add_argument('--stats', action='store_true', help='Umfang unveränderter Quelldateien')
    options = parser.parse_args()
    result = verify(archives=options.archives)
    for check in result['checks']:
        print(check['title'], check['files'], 'OK' if check['ok'] else check['failed'])
        if options.stats:
            print(
                '  ',
                check['original_code_files'],
                'unveränderte Quelldateien,',
                check['original_code_lines'],
                'Zeilen,',
                check['adapted'],
                'Auszüge oder Anpassungen',
            )
    if options.stats:
        for key in ('files', 'original_code_files', 'original_code_lines', 'adapted'):
            print(key, sum(r[key] for r in result['checks']))
    raise SystemExit(0 if result['ok'] else 1)
