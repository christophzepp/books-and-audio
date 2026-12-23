"""One catalogue snapshot per changed batch. Never modify a listener's progress."""
import os
from pathlib import Path, PurePosixPath
from collections import defaultdict
from contextlib import closing

from abs_client import ABSClient
from jellyfin_client import JellyfinClient
import series_listenarr as n
from series22_rules import AUDIO, digest


def enabled():
    return [label for name, label in (('SERIES_ABS_DRAMA_LIBRARY_ID','Audiobookshelf'),
                                     ('SERIES_JELLYFIN_LIBRARY_ID','Jellyfin')) if os.environ.get(name)]


def local_path(path, root):
    root = n.exact_path(root)
    current = n.exact_path(path)
    if root == PurePosixPath('/') or root not in current.parents:
        return None
    return n.ROOT / current.relative_to(root)


def abs_rows(client, library, root):
    progress = {}
    for item in client.allprogress():
        if item.get('episodeId'):
            continue
        key = item.get('libraryItemId')
        if not key or key in progress:
            raise n.Defer('Audiobookshelf meldet mehrdeutige Hörstände')
        progress[key] = (item.get('isFinished') is True, item.get('currentTime') or 0)
    for book in client.inventory(library):
        if (book.get('libraryId') != library or book.get('isMissing') or book.get('isInvalid')
                or book.get('mediaType') != 'book'):
            continue
        path = local_path(book.get('path'), root)
        if path:
            yield path, progress.get(book['id'], (False, 0))


def jellyfin_rows(client, library, root):
    # Avoid loading tens of thousands of complete MediaSources into the Python heap.
    seen, total = set(), None
    active = client.active_ids()
    while total is None or len(seen) < total:
        response = client.request('GET', '/Items', dict(userId=client.user, parentId=library,
            recursive='true', includeItemTypes='AudioBook,Audio', fields='Path', enableUserData='true',
            startIndex=len(seen), limit=500, sortBy='SortName', sortOrder='Ascending'))
        if total is None:
            total = response['TotalRecordCount']
        items = response['Items']
        if (type(total) is not int or not 0 <= total <= 200000 or total != response['TotalRecordCount']
                or len(items) > 500 or len(seen) + len(items) > total or not items and total):
            raise n.Defer('Jellyfin-Katalog während der Prüfung geändert')
        for book in items:
            key = book['Id']
            if not key or key in seen:
                raise n.Defer('Mehrdeutige Jellyfin-Kapitel')
            seen.add(key)
            path = local_path(book.get('Path'), root)
            if path:
                state = book['UserData']
                yield path, (state.get('Played') is True, state.get('PlaybackPositionTicks') or 0,
                             state.get('PlayCount') or 0, key in active)


class Library:
    """Compare by exact scoped path. Re-key by relative chapter for a post-move comparison."""
    def __init__(self):
        self.items = {}

    def add(self, name, entries):
        grouped = defaultdict(dict)
        for path, state in entries:
            for parent in (path, *path.parents):
                if parent == n.ROOT:
                    break
                rel = str(path.relative_to(parent))
                if rel in grouped[parent]:
                    raise n.Defer(name + ' meldet doppelte Pfade')
                grouped[parent][rel] = state
        self.items[name] = grouped

    def snapshot(self, path, names):
        proof = {}
        for name, items in self.items.items():
            rows = items.get(path)
            if not rows:
                raise n.Defer(name + ' hat die Folge noch nicht eindeutig erfasst')
            if name == 'Jellyfin':
                if any(state[-1] for state in rows.values()):
                    raise n.Defer('Jellyfin spielt diese Folge gerade ab')
                audio = {name for name in names if PurePosixPath(name).suffix.casefold() in AUDIO}
                if '.' not in rows and set(rows) != audio:
                    raise n.Defer('Jellyfin-Kapitel weichen vom Listenarr-Katalog ab')
            proof[name] = digest(rows)
        return proof

    def compare(self, source, target, names):
        if source != target:
            for name, items in self.items.items():
                if target in items:
                    raise n.Defer(name + ' hat den Zielpfad bereits belegt')
        return self.snapshot(source, names)


def load():
    snapshot = Library()
    sources = enabled()
    if 'Audiobookshelf' in sources:
        token = Path(os.environ['SERIES_ABS_KEY_FILE']).read_text().strip()
        with closing(ABSClient(os.environ['SERIES_ABS_ORIGIN'], token)) as client:
            snapshot.add('Audiobookshelf', abs_rows(client, os.environ['SERIES_ABS_DRAMA_LIBRARY_ID'],
                os.getenv('SERIES_ABS_DRAMA_ROOT') or '/audio-dramas'))
    if 'Jellyfin' in sources:
        token = Path(os.environ['SERIES_JELLYFIN_KEY_FILE']).read_text().strip()
        client = JellyfinClient(os.environ['SERIES_JELLYFIN_ORIGIN'], token,
                                os.environ['SERIES_JELLYFIN_USER_ID'], None, None)
        with closing(client.s):
            snapshot.add('Jellyfin', jellyfin_rows(client, os.environ['SERIES_JELLYFIN_LIBRARY_ID'],
                os.getenv('SERIES_JELLYFIN_ROOT') or '/audio-dramas'))
    return snapshot
