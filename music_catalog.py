"""Read-only catalog comparison and folder-scoped Lidarr rescan with approval."""

from pathlib import PurePosixPath
import time

from music_activation53 import intake_formats
from music_audio import AUDIO, Review, digest, norm, relative
from music_lidarr import positive


def unassigned(cfg, api):
    groups = {}
    files = api.get('trackfile', unmapped='true')
    if not isinstance(files, list):
        raise Review('Lidarr liefert keine vollständige Liste')
    for f in files:
        if f.get('albumId') or f.get('tracks'):
            raise Review('Lidarr liefert trotz Filter bereits zugeordnete Dateien')
        path = PurePosixPath(f['path'])
        relative(f['path'], cfg['library'])
        if path.suffix.lower() not in AUDIO and not (path.suffix.lower() == '.wav' and 'wav' in intake_formats(cfg)):
            continue
        if str(path.parent) == cfg['library']:
            continue
        groups.setdefault(str(path.parent), []).append((positive(f['id']), path.name, f['size']))
    return {digest([k, sorted(v)]): {'folder': k, 'files': sorted(v)} for k, v in groups.items()}


def artists(api, payload):
    from library47_services import artist_rows
    query = norm(payload.get('term'))
    genre = norm(payload.get('genre'))
    if len(query) > 160 or len(genre) > 80:
        raise Review('Suchbegriff zu lang')
    for a in artist_rows(api):
        if query in norm(a['artistName']) and (not genre or genre in [norm(g) for g in a.get('genres', [])]):
            yield {'artist': a['artistName'], 'id': positive(a['id']), 'genres': a.get('genres', [])}


def catalog(db, api, ctx, action, p):
    cfg = db.config
    if action == 'diagnostics':
        version = api.get('system/status')['version']
        result = {'version': version}
        for source in ('downloadclient', 'indexer', 'notification', 'importlist'):
            result[source] = [
                {
                    'name': str(v.get('name', ''))[:100],
                    'implementation': v.get('implementation'),
                    'enabled': v.get('enable'),
                }
                for v in api.get(source)
            ]
        return result
    if action == 'catalog':
        return {'artists': list(artists(api, p))[:100]}
    if action == 'unmapped':
        groups = unassigned(cfg, api)
        db.put('unmapped', {'at': time.time(), 'digest': digest(sorted(groups)), 'count': len(groups)})
        return {
            'groups': [
                dict(id=k, folder=v['folder'], count=len(v['files'])) for k, v in list(groups.items())[:200]
            ],
            'total': len(groups),
        }
    if action == 'rescan':
        entry = unassigned(cfg, api).get(p.get('id'))
        if not entry or p.get('folder') != entry['folder']:
            raise Review('Dateien oder Pfad haben sich geändert. Neue Vorschau laden.')
        api.check_idle()
        if db.pending() or not ctx['media_allowed']():
            raise Review('Ein Auftrag läuft oder das Zeitfenster ist geschlossen')
        key = 'rescan:' + p['id']
        if db.get(key):
            raise Review('Dieser unveränderte Ordner wurde bereits zur Prüfung vorgemerkt')
        db.put(key, {'state': 'sending', 'folder': entry['folder']})
        row = api.call(
            'command',
            data=dict(
                name='RescanFolders',
                folders=[entry['folder']],
                filter='none',
                addNewArtists=False,
                artistIds=[],
            ),
        )
        db.put(key, {'state': 'sent', 'command': positive(row['id'])})
        return db.get(key)
    if action == 'discography':
        artist = positive(p['artist'])
        albums = api.get('album', artistId=artist)
        result = []
        for a in albums[:200]:
            if a['artistId'] != artist:
                raise Review('Künstler stimmt nicht überein')
            result.append(
                dict(
                    id=positive(a['id']),
                    title=a['title'],
                    type=a.get('albumType'),
                    date=(a.get('releaseDate') or '')[:10],
                    editions=[
                        {
                            'title': r.get('title'),
                            'format': r.get('format'),
                            'tracks': r['trackCount'],
                            'mbid': r.get('foreignReleaseId'),
                            'active': r.get('monitored'),
                        }
                        for r in a.get('releases', [])[:20]
                    ],
                )
            )
        return {'albums': result}
    if action == 'discover':
        term = p.get('term')
        if not cfg['recommendations'] or not isinstance(term, str) or not 1 <= len(term) <= 120:
            raise Review('Empfehlungen aktivieren und einen Titel eingeben')
        rows = api.get('album/lookup', term=term)
        candidates = [
            dict(
                id=a['foreignAlbumId'],
                title=a['title'],
                artist=(a.get('artist') or {}).get('artistName', ''),
                year=(a.get('releaseDate') or '')[:4],
                type=a.get('albumType', ''),
            )
            for a in rows[:25]
        ]
        result = {'candidates': candidates}
        if p.get('ai') is True and candidates:
            result['ai'] = ctx['ai']('music.recommend', dict(title=term, candidates=candidates))
        return result
    if action in ('playlist', 'aiPlaylist'):
        if not cfg['playlist']:
            raise Review('Wiedergabelisten zuerst aktivieren')
        artist = positive(p['artist'])
        tracks = api.get('track', artistId=artist)
        files = {f['id']: f for f in api.get('trackfile', artistId=artist)}
        items = []
        seen = set()
        for t in tracks:
            f = files.get(t.get('trackFileId'))
            if not f or f['path'] in seen:
                continue
            relative(f['path'], cfg['library'])
            seen.add(f['path'])
            items.append(
                {
                    'id': str(t['id']),
                    'title': t['title'],
                    'duration': int(t['duration'] / 1000),
                    'path': f['path'],
                }
            )
            if len(items) >= 250:
                break
        if action == 'aiPlaylist':
            return ctx['ai'](
                'music.playlist',
                dict(
                    title='Wiedergabeliste',
                    candidates=[{k: v for k, v in item.items() if k != 'path'} for item in items[:25]],
                ),
            )
        lines = ['#EXTM3U']
        for item in items:
            title = ' '.join(item['title'].split())
            lines.extend([f'#EXTINF:{item["duration"]},{title}', item['path']])
        return {'playlist': '\n'.join(lines) + '\n', 'count': len(items)}
    raise Review('Unbekannte Katalogaktion')


def gaps(db, api, ctx, job, ask_ai=False):
    """Report same recording on another release, without treating it as this CD position."""
    cfg = db.config
    artist = positive(job['row']['artistId'])
    target = positive(job['row']['albumId'])
    album, release, tracks, files = api.album(job['row'])
    known = {f['id'] for f in files if f.get('path')}
    albums = {a['id']: a for a in api.get('album', artistId=artist) if a.get('artistId') == artist}
    present = [
        t
        for t in api.get('track', artistId=artist)
        if t.get('albumId') in albums and t['albumId'] != target and t.get('trackFileId') and t.get('hasFile')
    ]
    results = []
    for track in tracks:
        if track.get('trackFileId') in known and track.get('hasFile'):
            continue
        choices = []
        for t in present:
            a = albums[t['albumId']]
            same = t.get('foreignRecordingId') and t['foreignRecordingId'] == track.get('foreignRecordingId')
            same_name = norm(t['title']) == norm(track['title'])
            if not (same or same_name):
                continue
            delta = abs(t['duration'] - track['duration'])
            # Same title never equates different mixes. These are candidates only.
            score = (
                (60 if same else 0) + (25 if same_name else 0) + (15 if delta <= cfg['tolerance_ms'] else 0)
            )
            choices.append(
                dict(
                    id=str(t['id']),
                    title=t['title'],
                    album=a['title'],
                    type=a.get('albumType'),
                    score=score,
                    difference=delta,
                    status='Gleiche Aufnahme' if same else 'Nur gleicher Titel',
                )
            )
        results.append(
            dict(
                id=track['id'],
                title=track['title'],
                disc=track['mediumNumber'],
                position=track['trackNumber'],
                alternatives=sorted(choices, key=lambda a: -a['score'])[:5],
            )
        )
    result = dict(at=int(time.time()), release=release['id'], album=album['title'], gaps=results)
    key = 'gaps:' + job['id']
    history = db.get(key, [])
    if not history or digest(history[-1]['gaps']) != digest(results):
        history.append(result)
    db.put(key, history[-5:])
    if ask_ai and results:
        candidates = {a['id']: a for item in results for a in item['alternatives']}
        result['ai'] = ctx['ai'](
            'music.gaps',
            {
                'title': album['title'],
                'tracks': [g['title'] for g in results[:40]],
                'candidates': list(candidates.values())[:25],
            },
        )
    return result


def watch(db, job, p):
    entries = db.get('gapWatches', {})
    interval = p.get('interval')
    key = job['id']
    if type(interval) is not int or (interval and not 900 <= interval <= 2592000):
        raise Review('Prüfintervall von 900 bis 2592000 Sekunden oder 0 zum Abschalten angeben')
    if not interval:
        entries.pop(key, None)
    else:
        positive(job['row'].get('artistId'))
        positive(job['row'].get('albumId'))
        if not db.config['enabled'] or job['config'] != digest(db.config):
            raise Review('Profil hat sich geändert. Erst erneut prüfen.')
        if key not in entries and len(entries) >= 100:
            raise Review('Höchstens 100 aktive Diskografieprüfungen')
        entries[key] = dict(interval=interval, config=job['config'], at=0)
    db.put('gapWatches', entries)
    return entries.get(key, {})


def scheduled_gaps(db, api, ctx, now):
    if db.pending() or not ctx['media_allowed']():
        return
    entries = db.get('gapWatches', {})
    for key, entry in sorted(entries.items(), key=lambda i: i[1]['at']):
        if now - entry['at'] < entry['interval']:
            continue
        job = db.job(key)
        entry['at'] = now
        if not job or entry['config'] != digest(db.config) or job['config'] != entry['config']:
            entry['error'] = 'Profil geändert. Prüfintervall erneut bestätigen.'
        else:
            try:
                result = gaps(db, api, ctx, job)
                entry['count'] = len(result['gaps'])
                entry.pop('error', None)
            except Exception:
                entry['error'] = 'Diskografie nicht verfügbar. Vorherigen Bericht beibehalten.'
        db.put('gapWatches', entries)
        return
