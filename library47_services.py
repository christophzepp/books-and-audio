"""Lidarr release evidence, read-only cross checks and scoped rescan receipts."""

import re
import time
from pathlib import PurePosixPath

import library47_files as files
import media48
from imports24 import guard
from music_audio import Review, digest, norm, relative
from music_lidarr import Lidarr, origin, request

SERVICES = ('jellyfin', 'subsonic')


def positive(value):
    if type(value) is not int or value <= 0:
        raise Review('Dienstkennung fehlt')
    return value


def authorized(db, ctx, source):
    from music_care import jellyfin_headers
    from music_discovery24 import subsonic

    cfg = db.get('discovery', {}).get(source, {})
    if not cfg.get('url') or not cfg.get('secret'):
        raise Review('Dienstzugang fehlt')
    endpoint = origin(cfg['url'])
    token = ctx['unseal'](cfg['secret'])
    if source == 'jellyfin':
        if not re.fullmatch('[a-fA-F0-9]{32}', cfg.get('scope', '')):
            raise Review('Jellyfin-Nutzer fehlt')
        return endpoint, {'userId': cfg['scope']}, jellyfin_headers(token)
    if source == 'subsonic':
        return endpoint, dict(subsonic(cfg, token), f='json'), {}
    raise Review('Unbekannter Musikdienst')


def nav(result):
    data = result['subsonic-response']
    if data.get('status') != 'ok':
        raise Review('Navidrome hat die Abfrage nicht bestätigt')
    return data


def matches(db, ctx, source, album, tracks, opts):
    """Match exact library paths or recording, title, album, artist and duration."""
    base, params, headers = authorized(db, ctx, source)
    if source == 'jellyfin':
        index = request(
            base + '/Items',
            dict(params, recursive='true', includeItemTypes='MusicAlbum', searchTerm=album, limit=101),
            headers,
        )
        albums = index['Items']
        if len(albums) > 100 or len(albums) < index.get('TotalRecordCount', 0):
            raise Review('Jellyfin-Albumliste nicht vollständig')
        selected = [x['Id'] for x in albums if norm(x.get('Name')) == norm(album)]
        if len(selected) > 4:
            raise Review('Jellyfin-Ausgabe nicht eindeutig')
        items = []
        for parent in selected:
            data = request(
                base + '/Items',
                dict(
                    params,
                    recursive='true',
                    includeItemTypes='Audio',
                    parentId=parent,
                    fields='Path,ProviderIds',
                    limit=501,
                ),
                headers,
            )
            rows = data['Items']
            if len(rows) > 500 or len(rows) < data.get('TotalRecordCount', 0):
                raise Review('Jellyfin-Ergebnis nicht vollständig')
            items.extend(rows)

        def same(t, x):
            return (
                x.get('Type') == 'Audio'
                and x.get('Path') == str(PurePosixPath(opts['jf_root']) / t['rel'])
                and norm(x.get('Name')) == norm(t['title'])
                and norm(x.get('Album')) == norm(album)
                and abs(x.get('RunTimeTicks', 0) / 10000 - t['ms']) <= 2000
            )
    else:
        data = nav(
            request(
                base + '/rest/search3.view',
                dict(params, query=album, songCount=0, albumCount=101, artistCount=0),
                headers,
            )
        )
        albums = data.get('searchResult3', {}).get('album', [])
        selected = [x['id'] for x in albums if norm(x.get('name') or x.get('title')) == norm(album)]
        if len(selected) > 4 or len(albums) > 100:
            raise Review('Navidrome-Ausgabe nicht eindeutig')
        items = []
        for album_id in selected:
            found = nav(request(base + '/rest/getAlbum.view', dict(params, id=album_id), headers))['album']
            rows = found.get('song', [])
            if found.get('id') != album_id or len(rows) > 500 or len(rows) != found.get('songCount', len(rows)):
                raise Review('Navidrome-Ergebnis nicht vollständig')
            items.extend(rows)

        def same(t, x):
            return (
                norm(x.get('title')) == norm(t['title'])
                and norm(x.get('album')) == norm(album)
                and norm(x.get('artist')) == norm(t['artist'])
                and abs(x.get('duration', 0) * 1000 - t['ms']) <= 2000
                and (
                    not x.get('musicBrainzId')
                    or not t['recording']
                    or norm(x['musicBrainzId']) == norm(t['recording'])
                )
            )

    return [t for t in tracks if sum(same(t, x) for x in items) != 1]


def suggested(m, album, release, artist, t):
    tags = m['metadata']
    date = str(release.get('releaseDate') or album.get('releaseDate') or '')[:4]
    genres = album.get('genres') or artist.get('genres') or []
    artist_name = artist.get('artistName')
    track_artist = t.get('artistName') or (t.get('artist') or {}).get('artistName')
    if not track_artist and not tags.get('artist') and norm(artist_name) != 'various artists':
        track_artist = artist_name
    expected = {
        'album': album.get('title'),
        'title': t.get('title'),
        'albumartist': artist_name,
        'artist': track_artist,
        'genre': genres[0] if isinstance(genres, list) and len(genres) == 1 else '',
        'date': date
        if re.fullmatch(r'[12]\d{3}', date) and not str(tags.get('date', '')).startswith(date)
        else '',
    }
    return {
        k: v
        for k, v in expected.items()
        if isinstance(v, str) and v and len(v) <= 300 and v.isprintable() and norm(tags.get(k)) != norm(v)
    }


def binding(album, release, t, f):
    return {
        'artistId': album['artistId'],
        'albumId': album['id'],
        'release': release['id'],
        'track': t['id'],
        'file': f['id'],
        'duration': t.get('duration'),
        'recording': t.get('foreignRecordingId'),
        'edition': release.get('foreignReleaseId'),
        'trackId': t.get('foreignTrackId'),
    }


def bound(sql, cfg, path):
    rel = relative(path, cfg['library'])
    return media48.unpack(
        sql.execute(
            media48.SELECT
            + """
        WHERE kind='music' AND source='music-library' AND item=? AND present=1""",
            (files.media_key('music-library', rel),),
        ).fetchone()
    )


def check_artist(sql, api, db, artist):
    albums = api.get('album', artistId=artist)
    if not isinstance(albums, list) or len(albums) > 5000:
        raise Review('Albumliste unvollständig')
    for album in albums:
        if positive(album['artistId']) != artist:
            raise Review('Künstlerzuordnung geändert')
        if (
            album.get('monitored')
            or (album.get('statistics') or {}).get('trackFileCount', 0) > 0
            or any(r.get('monitored') for r in album.get('releases', []) if isinstance(r, dict))
        ):
            files.enqueue(sql, 5, 'lidarr', positive(album['id']), {'artistId': artist})


def catalog(sql, api, db, ctx, opts, aid, artist_id, now):
    """Bind each change to the single monitored release and an exact file path."""
    album, release, tracks, rows = api.album({'albumId': aid, 'artistId': artist_id})
    artist = api.get('artist/' + str(artist_id))
    if artist['id'] != artist_id or len({positive(r['id']) for r in rows}) != len(rows):
        raise Review('Künstler oder Dateiliste nicht eindeutig')
    files_by_id = {r['id']: r for r in rows}
    name = album['title']
    scope = 'album/' + str(aid)
    medium = {x.get('mediumNumber', x.get('number')): x for x in release.get('media', []) or []}
    covers = []
    targets = []
    for t in tracks:
        f = files_by_id.get(t.get('trackFileId'))
        if f and t.get('hasFile') and f.get('path'):
            targets.append((t, f, bound(sql, db.config, f['path'])))
        else:
            targets.append((t, None, None))
    services = {}
    valid = [
        {
            'rel': str(files.path_of(m)),
            'artist': t.get('artistName') or artist.get('artistName'),
            'title': t['title'],
            'ms': t['duration'],
            'mid': m['id'],
            'recording': t.get('foreignRecordingId'),
        }
        for t, f, m in targets
        if m and m.get('confirmed') and t.get('duration')
    ]
    for source in SERVICES:
        if not opts[source] or not valid:
            sql.execute('DELETE FROM findings47 WHERE scope=?', (scope + '/' + source,))
            sql.execute('DELETE FROM services47 WHERE service=? AND album=?', (source, aid))
            continue
        key = digest([db.get('discovery', {}).get(source), opts['jf_root'], name, valid])
        cached = sql.execute(
            'SELECT stamp,at FROM services47 WHERE service=? AND album=?', (source, aid)
        ).fetchone()
        if cached and cached[0] == key and now - cached[1] < opts['service_hours'] * 3600:
            continue
        try:
            misses = matches(db, ctx, source, name, valid, opts)
            services[source] = (key, misses)
        except Exception as exc:  # noqa: BLE001 - isolate optional service and redact URL/headers
            services[source] = ('', type(exc).__name__)
    sql.execute('DELETE FROM findings47 WHERE scope=?', (scope,))
    for source, (key, missing) in services.items():
        branch = scope + '/' + source
        sql.execute('DELETE FROM findings47 WHERE scope=?', (branch,))
        if not key:
            files.issue(sql, branch, 'service_error', name, service=source, error=missing, album=aid)
        elif missing:
            for track in missing:
                files.issue(sql, branch, 'service', track['title'], mid=track['mid'], album=aid, service=source)
            sql.execute('DELETE FROM services47 WHERE service=? AND album=?', (source, aid))
        else:
            sql.execute('INSERT OR REPLACE INTO services47 VALUES(?,?,?,?)', (source, aid, key, now))
    for t, f, m in targets:
        disc = t.get('mediumNumber') or 1
        bonus = any(
            term
            in norm(str(medium.get(disc, {}).get('name', '')) + ' ' + str(medium.get(disc, {}).get('title', '')))
            for term in ('bonus', 'extra disc', 'zusatz')
        )
        single = norm(album.get('albumType')) in ('single', 'ep')
        if not f:
            code = 'bonus' if bonus else 'single' if single else 'missing_track'
            candidates = []
            if t.get('foreignRecordingId'):
                for (other,) in sql.execute(
                    'SELECT id FROM music47 WHERE recording=? LIMIT 20', (norm(t['foreignRecordingId']),)
                ):
                    candidates.append(other)
            files.issue(
                sql,
                scope,
                code,
                t['title'],
                artist=artist.get('artistName'),
                album=name,
                albumId=aid,
                release=release['id'],
                disc=disc,
                number=t.get('trackNumber'),
                alternatives=candidates,
                separate=single,
                bonus=bonus,
            )
            continue
        if not m or f.get('albumId', aid) != aid or f.get('artistId', artist_id) != artist_id:
            files.issue(sql, scope, 'unverified', t['title'], path=f.get('path'), album=aid)
            continue
        tags = m['metadata']
        match = binding(album, release, t, f)
        conflict = any(
            tags.get(k) and match.get(key) and norm(tags[k]) != norm(match[key])
            for k, key in (
                ('musicbrainz_albumid', 'edition'),
                ('musicbrainz_trackid', 'recording'),
                ('musicbrainz_releasetrackid', 'trackId'),
            )
        )
        bad_duration = not t.get('duration') or abs(tags.get('duration_ms', 0) - t['duration']) > db.config.get(
            'tolerance_ms', 2000
        )
        if m['checks'].get('result') == 'defect' and f.get('size') == m['stamp'][2]:
            media48._write(sql, 'music', m['source'], m['item'], mapping=match, confirmed=False)
            if match.get('recording') and match.get('edition') and match.get('trackId'):
                for (other,) in sql.execute(
                    'SELECT id FROM music47 WHERE recording=? LIMIT 20', (norm(match['recording']),)
                ):
                    other_m = media48.unpack(
                        sql.execute(
                            media48.SELECT + "WHERE id=? AND source='music-archive' AND present=1", (other,)
                        ).fetchone()
                    )
                    if (
                        other_m
                        and norm(other_m['metadata'].get('musicbrainz_albumid')) == norm(match['edition'])
                        and norm(other_m['metadata'].get('musicbrainz_releasetrackid')) == norm(match['trackId'])
                    ):
                        files.issue(sql, scope, 'replacement', t['title'], mid=m['id'], donor=other, album=aid)
            continue
        if conflict or bad_duration or not m.get('confirmed') or m['stamp'][2] != f.get('size'):
            files.issue(
                sql, scope, 'binding', t['title'], mid=m['id'], album=aid, identity=conflict, duration=bad_duration
            )
            continue
        media48._write(sql, 'music', m['source'], m['item'], mapping=match, confirmed=True)
        changed = suggested(m, album, release, artist, t)
        if changed:
            files.issue(sql, scope, 'tags', t['title'], mid=m['id'], album=aid, proposed=changed, path=m['path'])
        if tags.get('cover'):
            covers.append((min(tags['cover']['width'], tags['cover']['height']), m))
    if covers:
        quality, best = max(covers, key=lambda pair: pair[0])
        if quality >= opts['min_cover']:
            for size, m in covers:
                if size < opts['min_cover']:
                    files.issue(sql, scope, 'better_cover', name, mid=m['id'], donor=best['id'], pixels=quality)


def current(api, cfg, m, previous_size=None):
    """Require the same release and track, even after a manual GUI review."""
    b = m['mapping']
    album, release, tracks, rows = api.album(b)
    artist = api.get('artist/' + str(positive(b['artistId'])))
    if artist['id'] != b['artistId'] or set(artist.get('tags', [])) & set(cfg['protected_tags']):
        raise Review('Geschützter Künstler')
    ts = [t for t in tracks if t.get('trackFileId') == b['file'] and t.get('hasFile')]
    fs = [f for f in rows if f.get('id') == b['file']]
    if len(ts) != 1 or len(fs) != 1 or binding(album, release, ts[0], fs[0]) != b:
        raise Review('Ausgabe oder Titelzuordnung geändert')
    f = fs[0]
    if (
        relative(f['path'], cfg['library']) != files.path_of(m)
        or guard(cfg, f['path'])
        or f.get('size') not in (m['stamp'][2], previous_size or -1)
        or f.get('albumId', b['albumId']) != b['albumId']
        or f.get('artistId', b['artistId']) != b['artistId']
    ):
        raise Review('Pfad oder Bibliothekseintrag geändert')
    return f


def refresh(db, ctx, sql, opts, m, service):
    """Only operator-confirmed, bounded refresh. Result is re-checked by the next audit."""
    import os

    import imports25
    import safety50
    from music_audio import opened, stamp

    if (
        not imports25.permitted(db, imports25.settings(db))
        or not m.get('confirmed')
        or m['source'] != 'music-library'
    ):
        raise Review('Schreibfreigabe oder Musiknachweis fehlt')
    files.require(ctx)
    safety50.library(db, ctx)
    api = Lidarr(db.config, ctx)
    api.check_idle()
    rel = files.path_of(m)
    with opened(files.root_of(m['source']), rel) as fd:
        if stamp(os.fstat(fd)) != m['stamp']:
            raise Review('Datei geändert')
    if service not in ('lidarr', *SERVICES) or not opts[service]:
        raise Review('Dienst nicht aktiviert')
    if service != 'lidarr' or m['mapping'].get('file'):
        # Before the first rescan Lidarr can still list the pre-edit size.
        # Only a receipt bound to this exact installed file permits that case.
        import json

        previous_size = None
        last = sql.execute(
            "SELECT data FROM revisions47 WHERE mid=? AND state IN ('edited','replaced') ORDER BY rowid DESC LIMIT 1",
            (m['id'],),
        ).fetchone()
        if last:
            receipt = json.loads(last[0])
            if (
                receipt['config'] == digest(db.config)
                and receipt['mapping'] == m['mapping']
                and receipt['installed'] == m['stamp']
                and receipt['after'] == m['checksum']
            ):
                previous_size = receipt['size']
        current(api, db.config, m, previous_size)
    else:
        folder = PurePosixPath(db.config['library']) / rel.parent
        artists = [x for x in api.get('artist') if x.get('path') and folder.is_relative_to(x['path'])]
        if len(artists) != 1 or set(artists[0].get('tags', [])) & set(db.config['protected_tags']):
            raise Review('Künstler geschützt oder Ordner nicht eindeutig zugeordnet')
    if service != 'lidarr':
        base, params, headers = authorized(db, ctx, service)
    folder = PurePosixPath(db.config['library']) / rel.parent
    if not rel.parent.parts or guard(db.config, str(folder / rel.name)):
        raise Review('Wurzel oder geschützter Pfad')
    key = 'library47.refresh.' + digest([service, str(folder) if service != 'subsonic' else 'all'])
    previous = db.get(key, {})
    if previous.get('uncertain') or time.time() - previous.get('at', 0) < 3600:
        raise Review('Quittung fehlt oder Aktualisierung bereits angefordert')
    files.require(ctx)
    db.put(key, {'at': int(time.time()), 'uncertain': True})
    if service == 'lidarr':
        result = api.call(
            'command',
            data={
                'name': 'RescanFolders',
                'folders': [str(folder)],
                'filter': 'none',
                'addNewArtists': False,
                'artistIds': [],
            },
        )
        positive(result.get('id'))
    elif service == 'jellyfin':
        update = {'Updates': [{'Path': str(PurePosixPath(opts['jf_root']) / rel), 'UpdateType': 'Modified'}]}
        if request(base + '/Library/Media/Updated', {}, headers, data=update, status_only=True) not in (
            200,
            202,
            204,
        ):
            raise Review('Jellyfin hat den Hinweis nicht bestätigt')
    else:
        response = nav(
            request(base + '/rest/startScan.view', dict(params, fullScan='false'), headers, method='POST')
        )
        if 'scanStatus' not in response:
            raise Review('Navidrome hat die Aktualisierung nicht bestätigt')
    db.put(key, {'at': int(time.time()), 'uncertain': False})
    sql.execute('DELETE FROM services47 WHERE service=? AND album=?', (service, m['mapping'].get('albumId')))
    media48._write(
        sql,
        'music',
        m['source'],
        m['item'],
        repair={'action': 'rescan_requested', 'service': service, 'at': int(time.time())},
    )


def _objects(chunks):
    """Parse one array object at a time, keeping each response record bounded."""
    import codecs
    import json

    decoder = codecs.getincrementaldecoder('utf-8-sig')()
    reader = json.JSONDecoder()
    buf = ''
    state = 'start'
    count = 0
    size = 0
    pending = 0
    for block in chunks:
        size += len(block)
        if size > 256 * 1048576:
            raise Review('Lidarr-Liste über der Übertragungsgrenze')
        buf += decoder.decode(block)
        i = 0
        while i < len(buf):
            while i < len(buf) and buf[i] in ' \t\r\n':
                i += 1
            if i >= len(buf):
                break
            c = buf[i]
            if state == 'start' and c == '[':
                state = 'first'
            elif state in ('first', 'comma') and c == ']':
                state = 'end'
            elif state == 'comma' and c == ',':
                state = 'object'
            elif state in ('first', 'object') and c == '{':
                try:
                    value, end = reader.raw_decode(buf, i)
                except json.JSONDecodeError:
                    pending += len(block)
                    if pending > 2 * 1048576:
                        raise Review('Lidarr-Eintrag zu groß') from None
                    break
                pending = 0
                count += 1
                if count > 50000 or not isinstance(value, dict):
                    raise Review('Lidarr-Antwort zu groß')
                yield value
                state = 'comma'
                i = end
                continue
            else:
                raise Review('Ungültige Lidarr-Liste')
            i += 1
        buf = buf[i:]
    if state != 'end' or buf.strip() or decoder.decode(b'', final=True):
        raise Review('Unvollständige Lidarr-Liste')


def artist_rows(api):
    """Stream oversized catalogues. Consume to exhaustion before deciding."""
    try:
        rows = api.get('artist')
    except Review as exc:
        if str(exc) != 'API-Antwort zu groß für den begrenzten Arbeitsspeicher':
            raise
        # The shared adapter caps fully materialized JSON at 6 MiB. Keep
        # its session, credentials and timeout policy for a streamed retry.
        import requests

        import care25_transport

        with requests.Session() as session:
            care25_transport.configure(session, readonly=True)
            session.trust_env = False
            started = time.monotonic()
            with session.get(
                origin(api.cfg['url']) + '/api/v1/artist',
                allow_redirects=False,
                stream=True,
                headers={'X-Api-Key': api.ctx['unseal'](api.cfg['secret'])},
                timeout=(4, care25_transport.timeout(20)),
            ) as response:
                if response.status_code != 200:
                    raise Review('Künstlerliste nicht abrufbar')
                seen = set()
                for item in _objects(response.iter_content(chunk_size=65536)):
                    if time.monotonic() - started > 90:
                        raise Review('Künstlerliste nicht rechtzeitig empfangen')
                    ident = positive(item['id'])
                    if ident in seen or len(seen) >= 50000:
                        raise Review('Künstlerliste nicht eindeutig oder zu groß')
                    seen.add(ident)
                    yield item
    else:
        yield from rows


def artists(api):
    ids = []
    for row in artist_rows(api):
        if len(ids) >= 50000 or not isinstance(row, dict):
            raise Review('Künstlerliste nicht vollständig')
        ids.append(positive(row['id']))
    if len(set(ids)) != len(ids):
        raise Review('Doppelte Künstlerkennung')
    return ids
