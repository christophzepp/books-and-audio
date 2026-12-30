"""Resumable, advice-only comparisons against an isolated Lidarr catalogue.

A run has no overall deadline. Each group uses the normal scoped music.match
policy including its grants, model checks, timeout, cost ledger and cache.
No audio, paths, provider settings, source IDs or raw rows go to the model.
"""

import argparse
import contextlib
import fcntl
import json
import os
import re
import sqlite3
import stat
from collections import Counter
from pathlib import Path

import ai22
from music_audio import Review, digest, norm
from music_batch43 import read_rows
from music_match43 import _album, _guid, _key, _position, _positive
from music_orphans40 import need, snapshot, write_line, path_root

TASK = 'music.match'
SERVICE = 'lidarr'
MAX_LIMIT = 50
DEFAULT_LIMIT = 12
STATES = ('ambiguous', 'edition_review')
SCHEMA = 'edition_advice43.v1'


def _public(text):
    """Allow only individual, bounded display tags. Reject suspect tags wholesale."""
    need(
        isinstance(text, str)
        and text.isprintable()
        and 0 < len(text.strip()) <= 240
        and ai22._clean(text) == text
        and not re.search(
            r'(?i)\\|://|(?:^|\s)[~/]|\.(?:mp3|flac|m4a|ape|wav|ogg|rar|zip)\b|[<>]|(?:^|\s)\S+=\S+',
            text,
        ),
        'Metadaten unvollständig oder nicht öffentlich',
    )
    return text.strip()


def _policy(ctx, *, openai_only=False):
    with ai22.database(ctx) as conn:
        task = ai22.scoped_task(conn, TASK, SERVICE)
        options = ai22._task(conn, task)
        profiles = ai22._profiles(conn)
        routes = ai22._destinations(options, profiles)
        if openai_only and options['effective']:
            # Validate the actual destination, not a user-selected display name.
            # The normal preview binds this profile revision for each request.
            profile = profiles.get(options['effective']['profile'], {})
            if (
                options['fallback'] or options['second']
                or set(options['fields']) != {'metadata'}
                or profile.get('provider') != 'OpenAI'
                or profile.get('protocol') != 'openai'
                or profile.get('url') != 'https://api.openai.com/v1'
                or profile.get('local') is not False
                or not profile.get('secret')
            ):
                return None, 'provider'
    if not options['effective']:
        return None, 'off'
    if 'metadata' not in options['fields'] or options['tools']:
        return None, 'fields'
    roles = {r['role'] for r in routes}
    if 'primary' not in roles or (options['second'] and 'second' not in roles):
        return None, 'denied'
    return (task, options, routes), ''


def _track(disc, number, title, ms):
    need(
        _positive(ms) and ms < 86400000 and _positive(disc) and _positive(number),
        'Unvollständige Titelposition',
    )
    return (disc, number, _public(title), ms)


def _countries(country):
    if isinstance(country, str) and country.lstrip().startswith('['):
        try:
            parts = json.loads(country)
        except ValueError:
            return ''
        if not isinstance(parts, list) or len(parts) > 12:
            return ''
        country = ', '.join(_public(x) for x in parts)
    return country


def _source(doc, group):
    artist = _key(group['artist'], True)
    album = _key(group['album'])
    tracks = []
    for item in doc['files']:
        tags = item.get('tags') or {}
        if (_key(tags.get('albumartist') or tags.get('artist'), True), _key(tags.get('album'))) != (
            artist,
            album,
        ):
            continue
        tracks.append(
            _track(
                _position(tags.get('discnumber') or '1')[0],
                _position(tags.get('tracknumber'))[0],
                tags.get('title'),
                item.get('ms'),
            )
        )
    need(
        0 < len(tracks) <= 500
        and len(tracks) == group['tracks']
        and len({t[:2] for t in tracks}) == len(tracks),
        'Mehrdeutige Titelpositionen',
    )
    return sorted(tracks)


def _catalog(db, group, source):
    aid = group['albumId']
    need(_positive(aid), 'Keine eindeutige Albumgruppe')
    rows = db.execute(
        """SELECT b.Title, m.Name, b.AlbumType, b.SecondaryTypes
        FROM Albums b JOIN Artists a ON a.ArtistMetadataId=b.ArtistMetadataId
        JOIN ArtistMetadata m ON m.Id=a.ArtistMetadataId
        WHERE b.Id=? AND a.Monitored=1 AND b.Monitored=1 LIMIT 2""",
        (aid,),
    ).fetchall()
    need(
        len(rows) == 1
        and _key(rows[0][1], True) == _key(group['artist'], True)
        and norm(rows[0][2]) in ('album', 'single', 'ep')
        and rows[0][3] is not None
        and norm(rows[0][3]).replace(' ', '') in ('', '[]'),
        'Kataloggruppe nicht bestätigt',
    )
    title = _public(rows[0][0])
    cols = {c[1].lower() for c in db.execute('PRAGMA table_info(AlbumReleases)')}
    optional = ','.join(
        k if k.lower() in cols else 'NULL' for k in ('ReleaseDate', 'Country', 'Disambiguation')
    )
    editions = list(
        db.execute(
            f"""SELECT Id,ForeignReleaseId,Title,TrackCount,{optional}
        FROM AlbumReleases WHERE AlbumId=? AND Status='Official' COLLATE NOCASE
        ORDER BY Id LIMIT 129""",
            (aid,),
        )
    )
    need(0 < len(editions) <= 128, 'Ausgabenzahl unklar')
    names = {_key(title)} | {_key(row[2]) for row in editions}
    need(
        _key(group['album']) in names or _album(group['album'], True) in names,
        'Albumtitel nicht im Katalog bestätigt',
    )
    # Read candidate IDs and tracks from the catalogue. Never trust display
    # metadata or track lists embedded in a scan's review cards.
    ids = set(group.get('alternatives') or [])
    ids.update(x['release'] for x in group.get('editions43', []))
    need(
        all(_positive(i) for i in ids) and ids <= {r[0] for r in editions},
        'Ausgaben haben sich geändert',
    )
    candidates = []
    for rid, uid, name, count, date, country, detail in editions:
        if ids and rid not in ids or count != len(source):
            continue
        need(_positive(rid) and _guid(uid), 'Ausgabenkennung fehlt')
        tracks = sorted(
            _track(t[0], _position(t[1])[0], t[2], t[3])
            for t in db.execute(
                """SELECT MediumNumber,TrackNumber,Title,Duration FROM Tracks
            WHERE AlbumReleaseId=? LIMIT 501""",
                (rid,),
            )
        )
        need(len(tracks) == count and len({t[:2] for t in tracks}) == count, 'Titelliste unvollständig')
        row = {'id': str(rid), 'title': _public(name or title), 'album': title, 'number': count}
        if date and re.match(r'^\d{4}', str(date)):
            row['year'] = int(str(date)[:4])
        day = str(date)[:10] if re.match(r'^\d{4}-\d{2}-\d{2}', str(date)) else ''
        descr = ' · '.join(_public(x) for x in (day, _countries(country), detail) if x)
        if descr:
            row['edition'] = descr
        candidates.append((row, tracks))
    need(candidates, 'Keine vergleichbare offizielle Ausgabe')
    return candidates


def _payload(group, source, candidates, batch):
    # Show the most discriminating positions first, bounded independently of
    # album length, and apply the exact same excerpt to every edition.
    def distinct(i):
        return len({source[i]} | {tracks[i] for _, tracks in candidates})

    positions = sorted(sorted(range(len(source)), key=lambda i: -distinct(i))[: min(6, batch)])

    def sample(tracks):
        return ['{}.{:02d} {} ({} ms)'.format(*tracks[i]) for i in positions]

    # Keep equivalent public descriptions together. Picking a cluster never
    # picks a particular release from it, even at full confidence.
    by_label = {}
    by_id = {}
    for entry, tracks in candidates:
        info = {**entry, 'tracks': sample(tracks)}
        rid = info.pop('id')
        label = digest(info)
        choice = by_label.setdefault(label, {**info, 'id': rid})
        by_id.setdefault(choice['id'], []).append(int(rid))
    need(len(by_label) <= batch, 'Mehr Kandidaten als im KI-Profil zugelassen')
    need(
        len(by_label) > 1 or len(candidates) == 1,
        'Ausgaben anhand freigegebener Metadaten ununterscheidbar',
    )
    artist, album = _public(group['artist']), _public(group['album'])
    payload = {
        'artist': artist,
        'album': album,
        'number': len(source),
        'tracks': sample(source),
        'candidates': list(by_label.values()),
    }
    label = 'Ausgabenvergleich · ' + artist + ' · ' + album
    if all(norm(label) != norm(c['title']) for c in by_label.values()):
        payload['title'] = label
    return payload, by_id


@contextlib.contextmanager
def _journal(path, scan=None):
    need(path.absolute() == path.resolve(), 'Verlinktes Berichtsziel')
    fd = os.open(path, os.O_CREAT | os.O_APPEND | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, 'a+', encoding='utf-8') as out:
        stat0 = os.fstat(fd)
        need(
            stat.S_ISREG(stat0.st_mode)
            and stat0.st_uid == os.geteuid()
            and not stat0.st_mode & 0o077
            and stat0.st_nlink == 1,
            'Privates Berichtsziel erforderlich',
        )
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        done = set()
        out.seek(0)
        for line in out:
            row = json.loads(line)
            need(
                row.get('schema') == SCHEMA and (scan is None or row.get('scan')==scan)
                and row.get('review_only') is True and line.endswith('\n'),
                'Unbekannter oder unvollständiger Bericht',
            )
            if not row.get('retry'):
                done.add(row['key'])
        yield out, done


def _advice(group, doc, catalog, ctx, policy, args, done, summary):
    task, options, routes = policy
    base = {
        'schema': SCHEMA,
        'scan': args.proof,
        'review_only': True,
        'folder': doc['folder'],
        'artist': group['artist'],
        'album': group['album'],
        'albumId': group.get('albumId'),
        'release': None,
        'confidence': 0.0,
        'cached': False,
        'status': 'held',
    }
    key = digest([SCHEMA, task, options, routes, doc['folder'], group, args.proof])
    try:
        source = _source(doc, group)
        choices = _catalog(catalog, group, source)
        base['editions'] = [int(c['id']) for c, _ in choices]
        key = digest(
            [
                SCHEMA,
                task,
                options,
                routes,
                doc['folder'],
                group['albumId'],
                group['album'],
                group['artist'],
                source,
                choices,
            ]
        )
        if key in done:
            return None
        payload, by_id = _payload(group, source, choices, options['batch'])
    except Review as exc:
        if key in done:
            return None
        return {**base, 'key': key, 'reason': str(exc)}
    reserved = len(routes)
    if summary['limit'] is not None and summary['reserved'] + reserved > summary['limit']:
        summary['stopped'] = 'limit'
        return None
    prepared = ai22._prepare(task, options, payload, ctx)
    preview = ai22._preview_id(task, options, prepared, routes)
    summary['reserved'] += reserved
    result = ai22.invoke(TASK, payload, ctx, service=SERVICE, preview_id=preview)
    if not result.get('ok'):
        code = result.get('code', 'failed')
        if code not in ('context', 'schema', 'unknown_id', 'batch'):
            summary['stopped'] = code
        return {
            **base,
            'key': key,
            'reason': ai22.ERRORS.get(code, 'KI-Anfrage fehlgeschlagen'),
            'retry': True,
        }
    selected = by_id.get(result.get('candidate_id'), [])
    rid = selected[0] if len(selected) == 1 else None
    if len(selected) > 1:
        base['indistinguishable'] = selected
    return {
        **base,
        'key': key,
        'status': 'suggestion' if rid else 'uncertain',
        'release': rid,
        'reason': ai22._clean(result['reason']),
        'confidence': result['confidence'],
        'cached': bool(result.get('cached')),
    }


def _reserve(policy, summary):
    count = len(policy[2])
    if summary['limit'] is not None and summary['reserved'] + count > summary['limit']:
        summary['stopped'] = 'limit'
        return False
    summary['reserved'] += count
    return True


def _discover(ctx, doc, catalog, args, root, done, policy, summary):
    import music22
    from music_routes52 import consent, detached
    from music_pipeline46 import active

    with music22.database(ctx, False) as store:
        if not (active(store) or {}).get('ai'):
            return
        prefs = consent(store)

    yield from detached(
        ctx, prefs, doc, catalog, args.guard, root=root, openai_only=getattr(args, 'openai_only', False),
        skip=done, page=1, checkpoint=(lambda: music22.require_window(ctx)) if root else None,
        reserve=lambda: _reserve(policy, summary),
    )


def run(args, ctx):
    limit = getattr(args, 'limit', DEFAULT_LIMIT)
    if getattr(args, 'all', False) is True:
        limit = None
    else:
        need(type(limit) is int and 1 <= limit <= MAX_LIMIT, 'Ungültiges KI-Kontingent')
    need(
        args.catalog.is_file()
        and not args.catalog.is_symlink()
        and len({p.resolve() for p in (args.manifest, args.guard, args.catalog, args.out)}) == 4,
        'Katalog und Bericht getrennt halten',
    )
    counts = Counter()
    summary = {'review_only': True, 'counts': counts, 'limit': limit, 'reserved': 0, 'stopped': ''}
    policy, summary['stopped'] = _policy(ctx, openai_only=getattr(args, 'openai_only', False))
    if policy is None:
        return summary
    root = path_root(args.root) if getattr(args, 'root', None) else None
    with (
        contextlib.closing(
            sqlite3.connect(args.catalog.resolve().as_uri() + '?mode=ro&immutable=1', uri=True)
        ) as catalog,
        _journal(args.out, args.proof) as (out, done),
    ):
        catalog.execute('PRAGMA trusted_schema=OFF')
        catalog.execute('PRAGMA query_only=ON')
        for doc in read_rows(args.manifest, args.proof):
            if doc.get('status') != 'scanned' or doc.get('expanded43') is not True:
                continue
            # Previously detached files without an album ID never reached
            # the model. Ask independently; keep the release chooser separate.
            if any(f.get('action') for f in doc.get('files', ())):
                for hint in _discover(ctx, doc, catalog, args, root, done, policy, summary):
                    result = hint['identity52']
                    failed = result.get('status') == 'error'
                    status = 'held' if failed else 'uncertain'
                    hint.pop('path', None)
                    write_line(out, dict(
                        hint, schema=SCHEMA, scan=args.proof, status=status, retry=failed,
                        release=None, albumId=None, artist=result.get('artist', ''), album=result.get('album', ''),
                        confidence=(result.get('confidence') or 0) / 100, cached=bool(result.get('cached')),
                    ))
                    os.fsync(out.fileno())
                    counts['identity_' + result['status']] += 1
                    if failed:
                        summary['stopped'] = 'identity'
                        return summary
                    done.add(hint['key'])
                if summary['stopped']:
                    return summary
            for group in doc.get('album_groups43', []):
                if group['status'] not in STATES:
                    continue
                guard = snapshot(args.guard, 600)
                if (
                    doc['folder'] not in guard['scope']
                    or norm(doc['folder']) in guard['active']
                    or group.get('albumId') in guard['albums']
                ):
                    counts['active'] += 1
                    continue
                if not group.get('albumId'):
                    counts['unanchored'] += 1
                    continue
                row = _advice(group, doc, catalog, ctx, policy, args, done, summary)
                if row:
                    write_line(out, row)
                    os.fsync(out.fileno())
                    counts[row['status']] += 1
                    if not row.get('retry'):
                        done.add(row['key'])
                    if row['cached']:
                        counts['cached'] += 1
                elif not summary['stopped']:
                    counts['resumed'] += 1
                if summary['stopped']:
                    return summary
    return summary


def main():
    from operations22 import Operations
    from runtime22 import context

    parser = argparse.ArgumentParser(
        description='Books & Audio · KI-Vergleich offizieller Lidarr-Ausgaben'
    )
    for flag in ('manifest', 'guard', 'catalog', 'out'):
        parser.add_argument('--' + flag, type=Path, required=True)
    parser.add_argument('--proof', required=True)
    parser.add_argument('--root', type=Path, help='Geprüfter Eingang für lokale Klangtreffer im Medienfenster')
    parser.add_argument(
        '--openai-only', action='store_true',
        help='Nur direktes OpenAI-Profil für Metadaten ohne Zweitanbieter und Ausweichmodell zulassen',
    )
    quota = parser.add_mutually_exclusive_group()
    quota.add_argument('--limit', type=int, default=DEFAULT_LIMIT)
    quota.add_argument('--all', action='store_true')
    args = parser.parse_args()
    os.umask(0o077)
    print(json.dumps(run(args, context(Operations()))))


if __name__ == '__main__':
    main()
