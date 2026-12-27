"""Importarr tools operate on one verified queue item. The AI sees allowlisted fields only."""

import asyncio
import secrets
import time
from types import SimpleNamespace
from pathlib import PurePosixPath

from music22 import Review, require_window, queue_record
from music_lidarr import Lidarr, positive
from music_audio import digest, norm
from third_party.importarr.importarr import agent, triage


class Library:
    """An intentionally read-only implementation of the original agent's Lidarr interface."""

    def __init__(self, api, row):
        self.api, self.row = api, row

    async def manualimport(self, folder, artist_id, download_id):
        # Lidarr's ArtistResource uses artistName, Importarr's slim reader expects name.
        rows = self.api.preview(self.row)
        if not isinstance(rows, list) or len(rows) > 250:
            raise Review('Unvollständige Kandidatenliste.')
        result = []
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get('path'), str):
                raise Review('Ungültiger Lidarr-Dateieintrag.')
            artist = row.get('artist') or {}
            tracks = row.get('tracks') or []
            if (
                not isinstance(artist, dict)
                or not isinstance(row.get('album') or {}, dict)
                or not isinstance(tracks, list)
                or any(not isinstance(track, dict) for track in tracks)
            ):
                raise Review('Ungültige Lidarr-Titelzuordnung.')
            if artist:
                row = dict(row, artist=dict(artist, name=artist.get('artistName') or artist.get('name')))
            result.append(row)
        return result

    async def artist_albums(self, artist_id):
        return self.api.get('album', artistId=artist_id)

    async def get_album(self, album_id):
        return self.api.get(f'album/{album_id}')

    async def get_artist(self, artist_id):
        return self.api.get(f'artist/{artist_id}')

    async def find_library_artists(self, name):
        """Importarr lidarr.py find_library_artists, local client adapter."""
        if not isinstance(name, str):
            return []
        wanted = " ".join(name.split()).casefold()
        if not wanted:
            return []
        artists = self.api.get('artist') or []
        return [
            artist for artist in artists
            if wanted in {
                " ".join(str(artist.get(field) or "").split()).casefold()
                for field in ("artistName", "sortName", "name")
            }
        ]

    async def history(self, download_id):
        return self.api.pages('history', downloadId=download_id)


async def _analyse(api, row, ctx, use_ai, *, db=None, job=None):
    state = {'candidates': []}
    actions = []
    artist = positive(row['artistId'])
    event = SimpleNamespace(folder=row['outputPath'], artist_id=artist, downloadId=row['downloadId'])
    app = SimpleNamespace(state=SimpleNamespace(lidarr=Library(api, row)))

    async def tool(name, **args):
        reply = await agent._execute(app, event, name, args, state, actions, True)
        if isinstance(reply, dict) and 'error' in reply:
            raise Review('Importarr konnte die Zuordnung nicht prüfen.')
        return reply

    items = await tool('manualimport_get')
    if not isinstance(items, list) or len(items) > 250:
        raise Review('Unvollständige Kandidatenliste.')
    for item in items:
        path = PurePosixPath(item['path'])
        if (
            not path.is_absolute()
            or '..' in path.parts
            or not path.is_relative_to(event.folder)
            or item.get('downloadId') not in ('', None, event.downloadId)
        ):
            raise Review('Lidarr lieferte eine Datei außerhalb des Downloads.')
    verdict = triage.classify_candidates(items)
    result = dict(classification=verdict.cls, count=len(items), reason=verdict.reason, dry_run=True)
    if verdict.cls != 'mapping':
        return result
    if use_ai:
        from imports24_matching import same_library_file

        for item in items:
            if any(t.get('hasFile') or t.get('trackFileId') for t in item.get('tracks') or []):
                if same_library_file(api,item['path'],item):
                    result.update(classification='existing', reason='Diese Datei ist bereits am Ziel.')
                    return result
    albums = await tool('artist_albums', artistId=artist)
    candidates = {}
    for album in albums:
        if album.get('artistId') != artist:
            continue
        key = positive(album['id'])
        if key in candidates:
            raise Review('Mehrdeutige Album-ID.')
        candidates[key] = album
    evidence = [(c.get('album') or {}).get('title', '') for c in items]

    def rank(album):
        title = norm(album.get('title'))
        return (
            album['id'] != row.get('albumId'),
            not any(title and title == norm(t) for t in evidence),
            not (title and title in norm(row['title'])),
            album['id'],
        )

    ranked = sorted(candidates.values(), key=rank)[:25]
    choices = [
        dict(
            id=str(a['id']),
            title=str(a.get('title') or '')[:220],
            year=str(a.get('releaseDate') or '')[:4],
            tracks=a.get('trackCount') or (a.get('statistics') or {}).get('trackCount', 0),
        )
        for a in ranked
    ]
    result.update(albums=[x['title'] for x in choices], total=len(candidates))
    if not use_ai or not choices:
        return result
    from imports24_matching import reasons

    payload = dict(
        title=row['title'],
        warnings=list(dict.fromkeys(r for x in items for r in reasons(x)))[:8],
        artist=next(
            (
                x['artist']['name']
                for x in items
                if x.get('artist') and x['artist']['id'] == artist and x['artist']['name']
            ),
            '',
        ),
        context='Lidarr · widersprüchliche Trackzuordnung',
        album=next((x for x in evidence if x), ''),
        count=len(items),
        candidates=choices,
        tracks=[t['title'] for x in items[:25] for t in x['tracks'][:5] if t.get('title')][:25],
    )
    if db is not None:
        from imports24_agent import investigate

        reply = await investigate(db, ctx, job, app.state.lidarr, event, payload, result)
    else:
        reply = ctx['ai']('music.importarr', payload)
    result['advice'] = str(reply.get('reason') or reply.get('error') or 'Keine Zuordnung')[:1200]
    selected = reply.get('candidate_id')
    if not reply.get('ok') or not isinstance(selected, str) or selected not in {a['id'] for a in choices}:
        return result
    details = await tool('get_album', albumId=int(selected))
    if (
        details.get('id') != int(selected)
        or details.get('artistId') != artist
        or details.get('title') != candidates[int(selected)].get('title')
    ):
        raise Review('Die Ausgabe wurde inzwischen geändert.')
    result['suggestion'] = details['title']
    releases = [r for r in details.get('releases', []) if r.get('monitored') is True]
    if (
        len(releases) != 1
        or releases[0].get('trackCount') != len(items)
        or any(type(c.get('id')) is not int or c['id'] <= 0 for c in items)
        or len({c['id'] for c in items}) != len(items)
    ):
        result['manual'] = 'Ausgabe, Anzahl oder Zuordnung der Titel ist unklar.'
        return result
    release = positive(releases[0]['id'])
    await tool(
        'update_manual_import',
        items=[
            dict(id=c['id'], artistId=artist, albumId=int(selected), albumReleaseId=release) for c in items
        ],
    )
    result['proposal'] = dict(
        album=details['title'], edition=release, tracks=len(actions[0]['args']['items'])
    )
    result['_selection'] = dict(
        album=int(selected),
        title=details['title'],
        edition=release,
        mbid=releases[0].get('foreignReleaseId'),
        paths=[c['path'] for c in items],
    )
    return result


def _scope(job):
    return digest(
        [
            job['row'],
            job['config'],
            job.get('input_snapshot'),
            job.get('input_files'),
            job.get('plan', {}).get('revision'),
        ]
    )


def _eligible(job):
    plan = job.get('plan') or {}
    return (
        job['status'] == 'review'
        and job.get('input_snapshot')
        and job.get('input_files')
        and plan.get('triage') == 'mapping'
        and not plan.get('policy_block')
    )


def _handoff(db, api, ctx, job, p):
    import music_batch
    from imports23_matches import recovery_file

    choice = db.get('importarr23:' + job['id'])
    if (
        not choice
        or p.get('ticket') != choice['ticket']
        or choice['expires'] <= time.time()
        or not _eligible(job)
        or choice['scope'] != _scope(job)
    ):
        raise Review('Die Empfehlung ist abgelaufen oder der Download wurde geändert. Bitte erneut prüfen.')
    artist = positive(job['row']['artistId'])
    info = api.get(f'artist/{artist}')
    if info.get('id') != artist or set(info.get('tags') or []) & set(db.config['protected_tags']):
        raise Review('Geschützter oder geänderter Künstler.')
    album, release, tracks, _ = api.album(dict(artistId=artist, albumId=choice['album']))
    if (
        album['title'] != choice['title']
        or release['id'] != choice['edition']
        or release.get('foreignReleaseId') != choice['mbid']
        or len(tracks) != len(job['input_files'])
    ):
        raise Review('Die empfohlene Ausgabe wurde inzwischen geändert.')
    options = [
        dict(id=positive(t['id']), title=t['title'], number=t['trackNumber'], disc=t['mediumNumber'])
        for t in tracks
        if t.get('foreignTrackId')
        and t.get('hasFile') is False
        and not t.get('trackFileId')
        and t.get('albumReleaseId', release['id']) == release['id']
    ]
    if not options:
        raise Review('Keine freie Titelposition in dieser Ausgabe.')
    if p['handoff'] == 'tracks':
        return dict(
            artist=info['artistName'],
            album=album['title'],
            edition=release['id'],
            tracks=options,
            files=job['input_files'],
        )
    if p['handoff'] != 'preview' or positive(p.get('track')) not in {t['id'] for t in options}:
        raise Review('Bitte eine freie Titelposition auswählen.')
    source = recovery_file(db, api, ctx, job['id'], p.get('index'))
    key = digest(['Importfehler', source, digest(db.config), 'recovery', db.config])
    copy = db.get('staged', {}).get(key)
    if not copy:
        raise Review('Bitte zuerst die Arbeitskopie vormerken und die Audioprüfung abwarten.')
    row = db.get('audio-entry:' + copy)
    batch = (row or {}).get('batch') or {}
    if batch.get('id') != key or batch.get('file') != source or batch.get('source') != 'recovery':
        raise Review('Arbeitskopie gehört nicht mehr zu dieser Datei.')
    body = dict(
        ids=[copy],
        artist=artist,
        album=choice['album'],
        track=p['track'],
        edition=release['id'],
        release_mbid=choice['mbid'],
    )
    return dict(body=body, preview=music_batch.proposal(db, api, ctx, body))


def inspect(db, ctx, p):
    job = db.job(p.get('id'))
    if (
        not job
        or not db.config['enabled']
        or job['config'] != digest(db.config)
        or job['status'] not in ('review', 'ready', 'retry', 'waiting')
        or not job['row'].get('downloadId')
    ):
        raise Review('Bitte einen offenen Auftrag des aktuellen Profils wählen.')
    require_window(ctx)
    api = Lidarr(db.config, ctx)
    row = job['row']
    from imports24 import guard

    if guard(db.config, row.get('outputPath')) or (job.get('plan') or {}).get('policy_block'):
        raise Review('Geschützter Auftrag. Filter oder Freigabe prüfen.')
    current = [queue_record(r) for r in api.queue() if r.get('downloadId') == row['downloadId']]
    if current != [row] or row.get('status') != 'completed':
        raise Review('Lidarr hat den Download geändert oder noch nicht abgeschlossen.')
    import imports25_release as release
    if p.get('handoff')=='remove_release':
        return release.confirm(db,ctx,job,api,p)
    if 'handoff' in p:
        return _handoff(db, api, ctx, job, p)
    if db.get(release.KEY+job["id"]):
        db.put(release.KEY+job["id"],None)
    import imports25_results as results
    try:
        result = asyncio.run(_analyse(api, row, ctx, p.get('ai') is True, db=db, job=job))
    except Exception:
        results.emit(db,ctx,kind='Importarr',outcome='Analyse unterbrochen',title=row.get('title'),job=job['id'],error=True,dry=True)
        raise
    if result.get('advice'):
        from imports23_review import record

        state = 'Abgeschlossen' if result.get('finished') else ('Vorschlag' if result.get('proposal') else 'Prüfung')
        record(db, int(time.time()), 'Werkzeugprüfung', {'title': row.get('title') or ''},
               state, result['advice'], dict(tools=[t['tool'] for t in result.get('rounds', [])]))
    selected = result.pop('_selection', None)
    decision = result.pop('_remove',None)
    if decision:
        result['removal'] = release.propose(db,ctx,job,api,decision)
    if db.get('importarr23:' + job['id']):
        db.put('importarr23:' + job['id'], None)
    if selected and _eligible(job) and selected['mbid']:
        expected = [str(PurePosixPath(row['outputPath']) / name) for name in job['input_files']]
        if sorted(selected.pop('paths')) == sorted(expected) and len(set(expected)) == len(expected):
            ticket = secrets.token_urlsafe(24)
            db.put(
                'importarr23:' + job['id'],
                dict(selected, ticket=ticket, scope=_scope(job), expires=int(time.time()) + 1800),
            )
            result['proposal']['ticket'] = ticket
    results.analysis(db,ctx,job,result)
    return result
