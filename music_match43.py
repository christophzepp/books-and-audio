"""Album-level evidence for the detached NVMe importer.

The catalog is an isolated SQLite snapshot. No metadata service is queried and
no release is selected in Lidarr. Only a complete, uniquely identifiable set of
missing positions on the currently selected edition may gain new candidates.
The importer still needs the live artist, filters, queue, audio and preview.
"""

import re
import sqlite3
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath

from music_audio import IMPORT_AUDIO as AUDIO, Review, digest, norm

_IDS = (
    ('musicbrainz_albumid', 'mbrelease'),
    ('musicbrainz_releasetrackid', 'mbtrack'),
    ('musicbrainz_trackid', 'recording'),
)
_GUID = re.compile(r'[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}', re.IGNORECASE)
_STYLES = str.maketrans(
    {**dict.fromkeys('‐‑‒–—―﹘﹣－', '-'), **dict.fromkeys('‘’ʼ＇', "'"), '“': '"', '”': '"', '…': '...'}
)
_SEP = re.compile(r'(?<=\w)\s*[-:/|·•]\s*(?=\w)')
_WEB = re.compile(r'(?:\s*[-_.]\s*|\s+)(?:WEB|\(WEB\)|\[WEB\])$')
_KIND = re.compile(r'(?:\s*[-_.]\s*(SINGLE|EP)|\s*\((SINGLE|EP)\)|\s*\[(SINGLE|EP)\])$')
_MAX_RELEASES = 128
_MAX_TRACKS = 500
_WHY = {
    'matched': 'Alle freien Positionen der gewählten Ausgabe eindeutig zugeordnet',
    'edition_review': 'Andere offizielle Ausgabe erkannt. Kein automatischer Wechsel',
    'ambiguous': 'Mehrere mögliche Ausgaben, Alben oder Quelldateien',
    'present': 'Ausgabe belegt oder Aufnahme bereits vorhanden',
    'partial': 'Nicht alle offenen Positionen sind eindeutig abgedeckt',
    'active': 'Laufender Auftrag hat Vorrang',
    'unknown_artist': 'Künstler nicht eindeutig im vorhandenen Katalog',
    'missing_album': 'Keine passende Albumgruppe im vorhandenen Katalog',
    'blocked': 'Ausgabe, Tags oder Eingangsdateien nicht für die automatische Zuordnung freigegeben',
    'conflict': 'Titel, Positionen, Laufzeit oder Kennungen stimmen nicht überein',
}


def _guid(text):
    return bool(isinstance(text, str) and _GUID.fullmatch(text) and text.strip('0-'))


def _key(value, artist=False):
    """Keep lexical tokens, credits, version brackets, accents and numeric ranges."""
    if (
        not isinstance(value, str)
        or not 0 < len(value) <= 512
        or any(not c.isprintable() and c not in ' \t\xa0\u2009\u202f' for c in value)
    ):
        return ''
    text = ' '.join(unicodedata.normalize('NFC', value).lower().translate(_STYLES).split())
    if not any(c.isalnum() for c in text):
        return ''
    text = re.sub(r"\s*'\s*", "'", text)
    if artist:
        return text  # e.g. AC/DC and AC DC are distinct artist credits

    def separator(m):
        return m[0].strip() if text[m.start() - 1].isdigit() and text[m.end()].isdigit() else ' '

    return _SEP.sub(separator, text)


def _album(value, strip, kind=None):
    """Only treat explicitly delimited format labels as possible aliases."""
    if strip:
        if not isinstance(value, str) or len(value) > 512:
            return ''
        suffix = _WEB.search(value) or _KIND.search(value)
        if not suffix:
            return ''
        if suffix.re is _KIND and kind is not None and norm(kind) != norm(suffix[suffix.lastindex]):
            return ''
        value = value[: suffix.start()].strip()
        if sum(c.isalnum() for c in value) < 3:
            return ''
    return _key(value)


def _position(value):
    m = re.fullmatch(r'0*([1-9][0-9]{0,3})(?:/0*([1-9][0-9]{0,3}))?', str(value))
    return (int(m[1]), int(m[2] or 0)) if m else (0, 0)


def _positive(value):
    return type(value) is int and value > 0


def compatible43(tags, duration, row, tolerance):
    """Check original tags again after decoding. Missing IDs are never evidence."""
    proof = row['match43']
    if (
        not isinstance(proof, dict)
        or proof.get('version') != 1
        or proof.get('complete') is not True
        or type(proof.get('suffix')) is not bool
        or not _positive(duration)
        or not _positive(row.get('ms'))
        or abs(row['ms'] - duration) > min(tolerance, 2000)
        or not all(_positive(proof.get(k)) for k in ('discs', 'count', 'total'))
    ):
        return False
    artist = _key(row['artist'], True)
    title = _key(row['title'])
    album = _key(proof.get('release_title'))
    if proof.get('canonical45'):
        from music_tags45 import canonical_title
        if (proof['canonical45'] is not True or proof['suffix'] or not album
                or not canonical_title(tags, row, proof['release_title'])):
            return False
        album = _key(row['album'])
    if (
        not artist
        or not title
        or not album
        or _key(tags.get('artist'), True) != artist
        or _key(tags.get('title')) != title
        or _album(tags.get('album'), proof['suffix'], row['kind']) != album
        or tags.get('albumartist')
        and _key(tags['albumartist'], True) != artist
    ):
        return False
    for tag, field in _IDS:
        if not _guid(row.get(field)) or (
            tags.get(tag) and (not _guid(tags[tag]) or tags[tag].lower() != row[field].lower())
        ):
            return False
    disc, discs = _position(tags.get('discnumber') or (1 if proof['discs'] == 1 else ''))
    number, count = _position(tags.get('tracknumber'))
    return (
        0 < disc <= proof['discs']
        and 0 < number <= proof['count']
        and discs in (0, proof['discs'])
        and count in (0, proof['count'])
        and disc == _position(row['disc'])[0]
        and number == _position(row['number'])[0]
    )


def _skeleton(tracks):
    """Bind the entire track list, including occupied neighbours, to this scan."""
    return digest(
        sorted(
            [
                r['track'],
                str(r['disc']),
                str(r['number']),
                r['title'],
                r['ms'],
                r['mbtrack'],
                r['recording'],
                r['file'] or 0,
            ]
            for r in tracks
        )
    )


def _official(releases):
    """Only compare official editions. Lidarr may also expose promotional releases."""
    rows = []
    for rid, foreign, status, count in releases:
        if norm(status) == 'official':
            if not _positive(rid) or not _guid(foreign) or not _positive(count):
                raise Review('Unvollständige Angaben zur Ausgabe')
            rows.append((rid, foreign.lower(), count))
    return digest(sorted(rows))


def _describe(release):
    """Include just enough identifying public metadata to review an edition."""
    data = {
        'release': release['id'],
        'mbrelease': release['uid'],
        'title': release['title'],
        'tracks': release['n'],
        'monitored': release['enabled'] == 1,
    }
    fields = set(release.keys())
    for column, key in (('ReleaseDate', 'date'), ('Country', 'country'), ('Disambiguation', 'detail')):
        if column in fields and release[column]:
            value = ' '.join(str(release[column]).split())[:256]
            if value and value.isprintable():
                data[key] = value
    return data


def verify_live(choices, album, release, facts):
    """Never use a stale edition or pass a hand-picked subset as a full match."""
    if not any('match43' in x['target'] for x in choices):
        return
    try:
        tracks = [
            {
                'track': t['id'],
                'disc': t['mediumNumber'],
                'number': t['trackNumber'],
                'title': t['title'],
                'ms': t['duration'],
                'mbtrack': t['foreignTrackId'],
                'recording': t['foreignRecordingId'],
                'file': t.get('trackFileId'),
            }
            for t in facts.values()
        ]
        layout = _skeleton(tracks)
        releases = _official(
            (r['id'], r['foreignReleaseId'], r.get('status'), r.get('trackCount')) for r in album['releases']
        )
        counts = Counter(_position(t['disc'])[0] for t in tracks)
        free = {t['track'] for t in tracks if not t['file']}
        supplied = {x['target']['track'] for x in choices}
        if (
            len(supplied) != len(choices)
            or supplied != free
            or len(tracks) != release['trackCount']
            or not release['monitored']
            or norm(release['status']) != 'official'
        ):
            raise Review('Ausgabe oder offene Positionen seit dem Albumvergleich geändert')
        for x in choices:
            row = x['target']
            p = row['match43']
            if (
                p['layout'] != layout
                or p['editions'] != releases
                or p['group'] != album['foreignAlbumId']
                or p['release_title'] != release['title']
                or p.get('canonical45') and x.get('canonical_release45') != release['title']
                or row['album'] != album['title']
                or row['release'] != release['id']
                or row['mbrelease'] != release['foreignReleaseId']
                or row['albumId'] != album['id']
                or row['artistId'] != album['artistId']
                or p['count'] != counts[_position(row['disc'])[0]]
                or p['discs'] != len(counts)
                or p['total'] != len(tracks)
                or not compatible43(x['tags'], x['ms'], row, 2000)
            ):
                raise Review('Katalog oder Titelangaben seit dem Vergleich geändert')
    except (KeyError, TypeError, AttributeError) as exc:
        raise Review('Unvollständiger Albumbeleg') from exc


# Older minimal exports still support the existing exact, per-track comparison.
_FIELDS = {
    'Artists': 'Id ArtistMetadataId Monitored',
    'ArtistMetadata': 'Id Name ForeignArtistId',
    'Albums': 'Id ForeignAlbumId Title AlbumType SecondaryTypes Monitored ArtistMetadataId',
    'AlbumReleases': 'Id AlbumId ForeignReleaseId Title Status TrackCount Monitored',
    'Tracks': 'Id ArtistMetadataId AlbumReleaseId ForeignTrackId ForeignRecordingId Title '
    'MediumNumber TrackNumber Duration TrackFileId',
}


class Catalog:
    """One reader per scan. Cache names, not the million-row track catalog."""

    def __init__(self, path):
        self.path = Path(path)
        self.artists = {}
        self.albums = {}
        self.names = {}
        self.db = None
        self.ready = False

    def __enter__(self):
        if not self.path.is_file() or self.path.is_symlink():
            raise Review('Lidarr-Kopie fehlt')
        for extension in ('-wal', '-journal'):
            extra = Path(str(self.path) + extension)
            if extra.exists() and extra.stat().st_size:
                raise Review('Abgeschlossene Lidarr-Katalogkopie erforderlich')
        self.db = sqlite3.connect(self.path.resolve().as_uri() + '?mode=ro&immutable=1', uri=True)
        try:
            self.db.execute('PRAGMA trusted_schema=OFF')
            self.db.execute('PRAGMA cache_size=-4096')
            self.db.execute('PRAGMA temp_store=FILE')
            self.db.row_factory = sqlite3.Row
            for table, fields in _FIELDS.items():
                columns = {r[1].lower() for r in self.db.execute('PRAGMA table_info(' + table + ')')}
                if not set(fields.lower().split()) <= columns:
                    return self
            self._load()
            self.ready = True
            return self
        except BaseException:
            self.db.close()
            raise

    def __exit__(self, *exc):
        self.db.close()
        self.ready = False

    def _indexed(self, table, column):
        # An export may omit Lidarr's indices. Materialize the projected columns
        # only once in SQLite's private temp area, never rescan per source album.
        plan = self.db.execute(f'EXPLAIN QUERY PLAN SELECT * FROM {table} WHERE {column}=?', (1,))
        if any('SEARCH ' in row[3] for row in plan):
            return table
        name = 'by_' + table
        projection = ','.join(_FIELDS[table].split())
        if table == 'AlbumReleases':
            projection += self.optional
        self.db.execute(f'CREATE TEMP TABLE {name} AS SELECT {projection} FROM {table}')
        self.db.execute(f'CREATE INDEX ix_{table} ON {name}({column})')
        return name

    def _load(self):
        columns = {r[1].lower() for r in self.db.execute('PRAGMA table_info(AlbumReleases)')}
        self.optional = ''.join(
            ',' + col for col in ('ReleaseDate', 'Country', 'Disambiguation') if col.lower() in columns
        )
        self.releases = self._indexed('AlbumReleases', 'AlbumId')
        self.tracks = self._indexed('Tracks', 'AlbumReleaseId')
        self.db.execute('PRAGMA query_only=ON')
        for row in self.db.execute("""SELECT a.Id id,a.ArtistMetadataId meta,a.Monitored enabled,
                   m.Name name,m.ForeignArtistId uid FROM Artists a JOIN ArtistMetadata m
                   ON m.Id=a.ArtistMetadataId"""):
            key = _key(row['name'], True)
            if key:
                self.artists[key] = row if key not in self.artists else None
        for row in self.db.execute("""SELECT Id id,Title title,ArtistMetadataId meta,Monitored enabled,
                   ForeignAlbumId uid,AlbumType kind,SecondaryTypes secondary FROM Albums"""):
            key = _key(row['title'])
            if key:
                self.albums[row['id']] = row
                self._name(row, key)
        # A distinct official edition title may be the only title in the tags.
        # Such a match is useful for review, never a reason to switch edition.
        for aid, title in self.db.execute("""SELECT AlbumId,Title FROM AlbumReleases
                                            WHERE Status='Official' COLLATE NOCASE"""):
            album = self.albums.get(aid)
            if album and title != album['title'] and (key := _key(title)):
                self._name(album, key)
        self.present = {
            r[0].lower()
            for r in self.db.execute('SELECT ForeignRecordingId FROM Tracks WHERE TrackFileId<>0')
            if isinstance(r[0], str)
        }

    def _name(self, album, key):
        k = (album['meta'], key)
        prior = self.names.get(k, album['id'])
        self.names[k] = album['id'] if prior == album['id'] else None

    def _resolve(self, artist, raw):
        keys = {(artist['meta'], _album(raw, strip)): strip for strip in (True, False)}
        found = [(self.names[k], w) for k, w in keys.items() if k in self.names]
        if len(found) != 1 or not found[0][0]:
            return None, 'ambiguous' if found else 'missing_album'
        aid, strip = found[0]
        return self.albums[aid], strip

    def _edition(self, artist, album, release, files, strip, editions):
        if not _guid(release['uid']) or not _positive(release['id']) or not _key(release['title']):
            raise Review('Ausgabe unvollständig')
        rows = [
            dict(r)
            for r in self.db.execute(
                f"""SELECT Id track, ForeignTrackId mbtrack,
                ForeignRecordingId recording, Title title, MediumNumber disc, TrackNumber number,
                Duration ms, TrackFileId file, ArtistMetadataId performer
                FROM {self.tracks} WHERE AlbumReleaseId=? LIMIT 501""",
                (release['id'],),
            )
        ]
        if len(rows) != release['n'] or not 0 < len(rows) <= _MAX_TRACKS:
            raise Review('Titelliste unvollständig')
        tracks, seen, track_ids = {}, set(), set()
        counts = Counter()
        for row in rows:
            disc = _position(row['disc'])[0]
            number = _position(row['number'])[0]
            if (
                not disc
                or not number
                or (disc, number) in tracks
                or not _positive(row['track'])
                or row['track'] in track_ids
                or row.pop('performer') != artist['meta']
                or row['file']
                and not _positive(row['file'])
                or not _positive(row['ms'])
                or not _key(row['title'])
            ):
                raise Review('Titelangaben unvollständig')
            track_ids.add(row['track'])
            for k in ('mbtrack', 'recording'):
                if not _guid(row[k]) or row[k].lower() in seen:
                    raise Review('Kennung unklar')
                seen.add(row[k].lower())
            tracks[disc, number] = row
            counts[disc] += 1
        if set(counts) != set(range(1, len(counts) + 1)) or any(
            (d, n) not in tracks for d, length in counts.items() for n in range(1, length + 1)
        ):
            raise Review('Positionsfolge unklar')
        layout = _skeleton(rows)
        named = _album(files[0]['tags']['album'], strip, album['kind']) == _key(release['title'])
        # A previous isolated correction retains the exact edition in TXXX.
        # All three source IDs per track remain mandatory for this route.
        canonical = not named and not strip and all(
            item.get('canonical_release45') == release['title'] for item in files
        )
        matched = {}
        folders = {}
        for file in files:
            tags = file['tags']
            slot = (
                _position(tags.get('discnumber') or (1 if len(counts) == 1 else ''))[0],
                _position(tags.get('tracknumber'))[0],
            )
            # Keep each disc within its own source directory to avoid splicing
            # partial downloads of two editions into a fictitious full copy.
            folder = PurePosixPath(file['path']).parent
            if slot in matched or slot not in tracks or folders.setdefault(slot[0], folder) != folder:
                return
            evidence = {
                'version': 1,
                'group': album['uid'],
                'layout': layout,
                'editions': editions,
                'total': len(rows),
                'count': counts[slot[0]],
                'discs': len(counts),
                'suffix': strip,
                'release_title': release['title'],
                'complete': True,
            }
            row = dict(
                tracks[slot],
                albumId=album['id'],
                artistId=artist['id'],
                artist=artist['name'],
                album=album['title'],
                kind=album['kind'],
                release=release['id'],
                mbrelease=release['uid'],
                status=release['status'],
                path=None,
                bytes=None,
                match43=evidence,
            )
            # A generic album name may help the review of a deluxe edition,
            # but a distinct edition title must be explicit to authorize it.
            if canonical:
                evidence['canonical45'] = True
            check = row if named or canonical else dict(row, match43=dict(evidence, release_title=album['title']))
            if not compatible43(tags, file.get('ms'), check, 2000):
                return
            matched[slot] = row
        free = {slot for slot, r in tracks.items() if not r['file']}
        if not free.issubset(matched):
            return
        return {
            'rows': list(matched.values()),
            'release': release['id'],
            'monitored': release['enabled'] == 1,
            'same_title': named or canonical,
            'free': len(free),
        }

    def _group(self, items, guard, report):
        name = _key(report['artist'], True)
        if name not in self.artists:
            return 'unknown_artist'
        artist = self.artists[name]
        if artist is None:
            return 'ambiguous'
        album, strip = self._resolve(artist, report['album'])
        if album is None:
            return strip
        report.update(albumId=album['id'])
        if album['id'] in guard['albums']:
            return 'active'
        if (
            artist['enabled'] != 1
            or album['enabled'] != 1
            or not _guid(artist['uid'])
            or not _guid(album['uid'])
            or not _positive(album['id'])
            or not _positive(artist['id'])
            or norm(album['kind']) not in ('album', 'single', 'ep')
            or album['secondary'] is None
            or norm(album['secondary']).replace(' ', '') not in ('', '[]')
        ):
            return 'blocked'
        releases = list(
            self.db.execute(
                f"""SELECT Id id, ForeignReleaseId uid, Title title, Status status,
            TrackCount n, Monitored enabled{self.optional}
            FROM {self.releases} WHERE AlbumId=? LIMIT 129""",
                (album['id'],),
            )
        )
        if len(releases) > _MAX_RELEASES:
            return 'ambiguous'
        try:
            editions = _official((r['id'], r['uid'], r['status'], r['n']) for r in releases)
        except Review:
            return 'ambiguous'
        options = []
        active = [r for r in releases if r['enabled'] == 1]
        for release in releases:
            if norm(release['status']) != 'official':
                continue
            if (
                release['n'] > _MAX_TRACKS
                or release['n'] < len(items)
                or release['n'] != len(items)
                and not release['enabled']
            ):
                continue
            if any(
                x['tags'].get('musicbrainz_albumid')
                and norm(x['tags']['musicbrainz_albumid']) != norm(release['uid'])
                for x in items
            ):
                continue
            try:
                result = self._edition(artist, album, release, items, strip, editions)
            except Review:
                return 'ambiguous'
            if result:
                options.append(result)
        if not options:
            return 'partial' if any(_positive(r['n']) and r['n'] > len(items) for r in active) else 'conflict'
        if len(active) == 1:
            report.update(release=active[0]['id'])
        alternatives = sorted(x['release'] for x in options if not x['monitored'])
        if alternatives:
            report.update(alternatives=alternatives)
        if alternatives or any(not option['same_title'] for option in options):
            ids = {option['release'] for option in options}
            report['editions43'] = [
                _describe(r) for r in sorted(releases, key=lambda x: x['id']) if r['id'] in ids
            ][:8]
        if len(options) != 1 or len(active) > 1:
            return 'ambiguous'
        best = options[0]
        if not best['monitored'] or not best['same_title']:
            return 'edition_review'
        if not best['free']:
            return 'present'
        pairs = list(zip(items, best['rows'], strict=True))
        for item, target in pairs:
            if target['file']:
                if item['action'] != 'occupied' or item.get('target', {}).get('track') != target['track']:
                    return 'conflict'
            elif target['recording'].lower() in self.present or item['action'] == 'existing_recording':
                return 'present'
            elif item['action'] not in ('unmatched', 'size_hint', 'candidate'):
                return 'blocked'
            if item['action'] == 'candidate' and any(
                item['target'].get(k) != target[k]
                for k in ('artistId', 'albumId', 'track', 'release', 'mbtrack', 'recording', 'mbrelease')
            ):
                return 'conflict'
        for item, target in pairs:
            if not target['file']:
                if item['action'] != 'candidate':
                    report['promoted'] += 1
                item.update(action='candidate', target=target, original_action=item['action'])
        return 'matched'

    def improve(self, doc, guard):
        if not self.ready or doc.get('status') != 'scanned' or not doc.get('files'):
            return doc
        if norm(doc['folder']) in guard.get('active', ()) or (
            'scope' in guard and doc['folder'] not in guard['scope']
        ):
            return dict(doc, status='active_folder', files=[])
        rows = [dict(x) for x in doc['files']]
        groups = defaultdict(list)
        unresolved = set()
        reports = []
        paths = Counter(x['path'] for x in rows)
        for row in rows:
            tags = row.get('tags') or {}
            key = (_key(tags.get('albumartist') or tags.get('artist'), True), _key(tags.get('album')))
            path = PurePosixPath(row['path'])
            if (
                not all(key)
                or path.suffix.lower() not in AUDIO
                or path.is_absolute()
                or '..' in path.parts
                or '\\' in row['path']
                or str(path) != row['path']
                or paths[row['path']] != 1
            ):
                unresolved.add(path.parent)
                if row['action'] == 'candidate':
                    row.pop('target', None)
                    row['action'] = 'blocked'
                continue
            groups[key].append(row)
        by_album = Counter()
        checks = []
        for items in groups.values():
            tags = items[0]['tags']
            report = {
                'artist': tags.get('albumartist') or tags['artist'],
                'album': tags['album'],
                'tracks': len(items),
                'promoted': 0,
            }
            reports.append(report)
            checks.append((report, items))
            if any(PurePosixPath(x['path']).parent in unresolved for x in items):
                report['status'] = 'blocked'
            else:
                report['status'] = self._group(items, guard, report)
            if report.get('albumId'):
                by_album[report['albumId']] += 1
        for report, items in checks:
            if by_album[report.get('albumId')] > 1 and report['status'] != 'active':
                report.update(status='ambiguous', promoted=0)
            status = report['status']
            report['reason'] = _WHY[status]
            if status in ('ambiguous', 'edition_review', 'active', 'conflict', 'blocked', 'unknown_artist'):
                for item in items:
                    if status == 'unknown_artist' and item['action'] != 'candidate':
                        continue
                    if item['action'] in ('candidate', 'unmatched'):
                        item.pop('target', None)
                        item['action'] = {'active': 'active_album', 'unknown_artist': 'blocked'}.get(
                            status, status
                        )
        return dict(doc, files=rows, album_groups43=reports)
