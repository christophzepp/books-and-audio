"""Resolve targeted searches against the monitored groups in the local catalogue."""
import json
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class EditionTarget:
    album_id: Optional[int]
    kind: str
    counts: Optional[frozenset]
    artist: str
    title: str
    artist_id: int
    release_id: Optional[int]


def selected_release_id(album, album_id):
    rows = album.get('releases')
    if not album_id or not isinstance(rows, list) or not all(
            isinstance(r, dict) and type(r.get('monitored')) is bool for r in rows):
        return None
    active = [r for r in rows if r['monitored']]
    if len(active) != 1 or active[0].get('albumId') != album_id:
        return None
    ident = active[0].get('id')
    return ident if type(ident) is int and ident > 0 else None


def selected_counts(album):
    releases = album.get('releases')
    if album.get('anyReleaseOk') is not False or not isinstance(releases, list):
        return None
    counts = set()
    for release in releases:
        if not isinstance(release, dict) or type(release.get('monitored')) is not bool:
            return None
        if release['monitored']:
            count = release.get('trackCount')
            if type(count) is not int or count <= 0:
                return None
            counts.add(count)
    return frozenset(counts) or None


def catalogue_counts(album):
    """Keep selected editions fixed. For flexible groups permit all official editions.

    An incomplete or unknown catalogue is not proof of a track-count mismatch.
    Never exclude an offer just because all current track positions are occupied:
    Lidarr still needs to evaluate quality upgrades.
    """
    if album.get('anyReleaseOk') is not True:
        return selected_counts(album)
    releases = album.get('releases')
    if not isinstance(releases, list):
        return None
    counts = set()
    for row in releases:
        if not isinstance(row, dict) or not isinstance(row.get('status'), str):
            return None
        status = row['status'].casefold()
        if status in ('promotion', 'bootleg', 'pseudo-release', 'withdrawn', 'cancelled'):
            continue
        count = row.get('trackCount')
        if status != 'official' or type(count) is not int or count < 1:
            return None
        counts.add(count)
    return frozenset(counts) or None


class FixedEditions:
    def __init__(self, get, canon, forms, unavailable):
        self.get, self.canon, self.forms = get, canon, forms
        self.errors = (unavailable, ValueError, TypeError, KeyError, AttributeError)
        self.lock = threading.Lock()
        self.artists, self.refresh_at = {}, 0
        self.albums = OrderedDict()

    def _read(self, path, params):
        rows = json.loads(self.get('/api/v1/' + path, params))
        if not isinstance(rows, list):
            raise ValueError('Incomplete Lidarr list')
        return rows

    def _artist_names(self, now):
        if now >= self.refresh_at:
            names = {}
            try:
                for row in self._read('artist', {}):
                    if type(row['monitored']) is not bool or type(row['id']) is not int or not isinstance(row['artistName'], str):
                        raise ValueError('Incomplete artist')
                    if row['monitored']:
                        for name in self.forms(row['artistName']):
                            names.setdefault(name, set()).add(row['id'])
            except self.errors:
                names = {}
            self.artists, self.refresh_at = names, now + (3600 if names else 600)
            self.albums.clear()
        return self.artists

    def _album_titles(self, artist, now):
        cached = self.albums.get(artist)
        if cached and cached[0] > now:
            self.albums.move_to_end(artist)
            return cached[1]
        titles = {}
        try:
            for row in self._read('album', {'artistId': artist}):
                if row['artistId'] != artist or type(row['monitored']) is not bool or not isinstance(row['title'], str):
                    raise ValueError('Incomplete album')
                if row['monitored']:
                    album_id = row.get('id')
                    if type(album_id) is not int or album_id <= 0:
                        album_id = None
                    kind = self.canon(row.get('albumType'))
                    if kind not in ('album', 'ep', 'single'):
                        kind = ''
                    counts = catalogue_counts(row)
                    release_id = selected_release_id(row, album_id)
                    for title in self.forms(row['title']):
                        # Keep each type/count pair intact. A single and a studio
                        # album sharing a title do not permit every possible size.
                        titles.setdefault(title, []).append((album_id, kind, counts, release_id))
        except self.errors:
            titles = {}
        self.albums[artist] = (now + 300, titles)
        self.albums.move_to_end(artist)
        if len(self.albums) > 512:
            self.albums.popitem(last=False)
        return titles

    def targets(self, params):
        artist, album, query = (self.canon(params.get(k)) for k in ('artist', 'album', 'q'))
        if (artist and not album) or (not artist and (not query or query == album)):
            return ()
        with self.lock:
            now = time.monotonic()
            names = self._artist_names(now)
            if artist:
                pairs = {(ident, artist, album) for ident in names.get(artist, ())}
            else:
                if query in names:
                    return ()
                pairs = set()
                words = query.split()
                for n in range(1, len(words)):
                    left, right = ' '.join(words[:n]), ' '.join(words[n:])
                    for name, title in ((left, right), (right, left)):
                        if not album or album == title:
                            pairs.update((ident, name, title) for ident in names.get(name, ()))
            if len(pairs) != 1:
                return ()
            ident, name, title = pairs.pop()
            return tuple(EditionTarget(aid, kind, counts, name, title, ident, rid)
                         for aid, kind, counts, rid in self._album_titles(ident, now).get(title, ()))

    def counts(self, params):
        """Compatibility for callers needing a count alone, without a media type."""
        targets = self.targets(params)
        if not targets or any(t.counts is None for t in targets):
            return None
        return frozenset().union(*(t.counts for t in targets))
