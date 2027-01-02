"""Shared recognition inputs for failed downloads, watch folders and manual review.

Only original evidence may bind a job to an artist, recording or release. A
model can supply text for a second catalogue search, never a catalogue ID.
"""

from pathlib import Path
import sqlite3

from music_audio import norm, stamp

ERRORS = (ValueError, TypeError, LookupError, RuntimeError, ImportError, OSError, sqlite3.Error)


def consent(db):
    from imports25 import settings
    from music_batch43 import policy
    from music_pipeline46 import settings as pipeline_settings

    options, stale = pipeline_settings(db)
    return {
        'names': settings(db)['names_ai'],
        'audio': not stale and policy(db)['fingerprints'] and options['fingerprints'],
    }


def item(prefs, key, tags, ms, *, root=None, rel=None, signature=None,
         filename='', folder='', candidates=(), sha256=None, pcm=None):
    artist = tags.get('artist') or tags.get('albumartist') or tags.get('album_artist') or ''
    aliases = [a for a in (tags.get('albumartist'), tags.get('album_artist')) if a and a != artist]
    entry = {
        'id': str(key), 'artist': artist, 'title': tags.get('title') or '',
        'album': tags.get('album') or '', 'aliases': aliases,
        'duration': round(ms or 0), 'candidates': list(candidates)[:12],
        'recording': tags.get('musicbrainz_trackid') or (tags.get('ids') or [''])[-1],
        'filename': Path(filename).name if prefs['names'] and filename else '',
        'folder': Path(folder).name if prefs['names'] and folder else '',
    }
    if sha256:
        entry.update(sha256=sha256, pcm=pcm)
    if prefs['audio'] and root and rel and signature:
        entry.update(root=Path(root), rel=Path(rel), signature=signature)
    return entry


def recognize(ctx, entries, *, openai_only=False, checkpoint=None):
    """Stop polling a failed provider, preserve errors as review evidence."""
    import music_recognition52

    result = {}
    for start in range(0, len(entries), 16):
        part = entries[start:start + 16]
        if checkpoint:
            checkpoint()
        try:
            answer = music_recognition52.recognize(ctx, part, openai_only=openai_only)
        except ERRORS:
            answer = {}
        for track in part:
            result[track['id']] = answer.get(track['id']) or {
                'status': 'error', 'reason': 'Musikerkennung nicht bestätigt',
            }
        if checkpoint:
            checkpoint()
        if all(result[t['id']].get('status') == 'error' for t in part):
            break
    return result


def _search_hint(hint):
    """Local search terms do not count as a second independent AI prediction."""
    correction = hint.get('correction69')
    if not correction:
        return hint
    return dict(hint, artist=correction['artist'], title=correction['title'], aliases=[],
                confirmed_aliases=[], status='corrected', model='', confidence=None, cached=False)


def display(entry):
    """A view for the UI, never re-use model fields as a trusted path or ID."""
    keys = ('status', 'model', 'artist', 'title', 'album', 'reason', 'confidence', 'cached')
    brief = {k: entry[k] for k in keys if k in entry}
    fp = entry.get('acoustic', {})
    brief['corrected'] = bool(entry.get('correction69'))
    brief['external'] = fp.get('external', 'off')
    brief['sound'] = fp.get('status', 'off')
    brief['matches'] = len(fp.get('matches') or [])
    brief['recordings'] = len(fp.get('recordings') or [])
    return brief


def description(entry):
    label = ' · '.join(v for v in (entry.get('artist'), entry.get('title'), entry.get('album')) if v)
    prefix = 'Bestätigte Korrektur · ' if entry.get('status') == 'corrected' else 'KI-Hinweis · '
    return prefix + (label or entry.get('reason') or 'Keine sichere Erkennung')[:300]


def usable(entry):
    return entry.get('status') in ('ok', 'corrected') and (entry.get('artist') or entry.get('title'))


def names(artist):
    for k in ('artistName', 'sortName', 'name'):
        if artist.get(k):
            yield artist[k]
    for k in ('aliases', 'alternateTitles', 'alternateNames'):
        for alias in artist.get(k) or []:
            if isinstance(alias, str):
                yield alias
            elif isinstance(alias, dict):
                yield alias.get('name') or alias.get('title') or ''


def normalized_artists(hints):
    from music_recognition52 import normalize
    return {normalize(a) for h in hints if usable(h)
            for a in (h.get('artist'), *h.get('aliases', []), *h.get('confirmed_aliases', []))} - {''}


def artists(api, cfg, hints, *, monitored):
    from library47_services import artist_rows
    from music_audio import relative
    from music_lidarr import positive
    from music_recognition52 import normalize

    terms = normalized_artists(hints)
    if not terms:
        return []
    found = []
    for artist in artist_rows(api):
        if monitored and artist.get('monitored') is not True:
            continue
        if set(artist.get('tags') or []).intersection(cfg['protected_tags']):
            continue
        if terms.intersection(normalize(a) for a in names(artist)):
            try:
                positive(artist['id'])
                relative(artist['path'], cfg['library'])
            except (KeyError, ValueError, TypeError):
                continue
            found.append(artist)
    return found


def track_hints(api, artist, inputs, hints, tolerance):
    from imports23_matches import catalog

    albums, tracks = catalog(api, artist['id'])
    index = {}
    for track in tracks:
        if track.get('trackFileId') or track.get('hasFile') or not track.get('duration'):
            continue
        album = albums[track['albumId']]
        if not album.get('monitored'):
            continue
        releases = [r for r in album.get('releases', []) if r.get('monitored')]
        if len(releases) != 1 or releases[0].get('id') != track.get('albumReleaseId'):
            continue
        if norm(releases[0].get('status')) == 'official':
            index.setdefault(norm(track['title']), []).append(track)
    results = []
    for item_ in inputs:
        hint = hints.get(item_['id'], {})
        if not usable(hint) or not item_['duration']:
            continue
        for match in index.get(norm(hint.get('title')), []):
            if abs(item_['duration'] - match['duration']) > tolerance:
                continue
            results.append(dict(source=item_['id'], title=match['title'], artist=artist['artistName'],
                                album=albums[match['albumId']]['title'], track=match['id']))
            if len(results) >= 20:
                return results
    return results


def pipeline(db, api, ctx, row, tracks, options, checkpoint):
    """On a missing/weak match, retry using locally resolved artist names.

    An album manually pinned to a different edition remains pinned. Never
    substitute a predicted name for the original 'binding' or source tags.
    """
    import music22
    import music_pipeline46 as pipe

    row.pop('recognition', None)
    if not options['ai'] or row['kind'] == 'watch' and any(c['exact'] for c in row.get('candidates', ())):
        return
    prefs = consent(db)
    suggestions = [c['artist'] + ' – ' + c['title'] for c in row.get('candidates', [])]
    inputs = []
    for n, t in enumerate(tracks):
        ref = t.get('input52', {})
        rel = ref.get('rel')
        tags = dict(t, artist=ref['artist'], albumartist=t.get('artist')) if ref.get('artist') else t
        inputs.append(item(
            prefs, n, tags, t.get('duration'), root=music22.DOWNLOADS, rel=rel,
            signature=ref.get('stamp'), filename=rel, folder=Path(rel).parent.name if rel else '',
            candidates=suggestions, sha256=ref.get("sha256"), pcm=ref.get("pcm"),
        ))
    if not inputs and prefs['names'] and row.get('queueName52'):
        inputs.append(item(prefs, '0', row, 0, filename=row['queueName52']))
    if not inputs:
        return
    hints = recognize(ctx, inputs, checkpoint=checkpoint)
    search = {k: _search_hint(h) for k, h in hints.items()}
    usable_hints = [h for h in search.values() if usable(h)]
    row['recognition'] = {
        'requested': len(inputs), 'processed': sum(h.get('status') in ('unknown', 'ok') for h in hints.values()),
        'identified': len(usable_hints), 'examples': [display(h) for h in list(hints.values())[:10]],
    }
    if not usable_hints:
        return
    found = artists(api, db.config, usable_hints, monitored=True)
    evidence = row['recognition']
    evidence['artists'] = len(found)
    if len(found) != 1:
        return
    artist = found[0]
    albums = {norm(h.get('album')): h['album'] for h in usable_hints if h.get('album')}
    probe = dict(row, title=next(iter(albums.values())) if len(albums) == 1 else row['title'])
    # The original evidence is still required. A non-exact model hint
    # remains visible for manual review and cannot become an automatic rule.
    fresh = pipe._local(db, api, probe, found)
    existing = {c['id'] for c in row['candidates']}
    for candidate in fresh:
        if candidate['id'] in existing or len(row['candidates']) >= 20:
            continue
        candidate['exact'] = bool(
            row.get('binding') and norm(candidate['title']) == norm(row['title'])
            and candidate['mbrelease'] == row['release']
            and norm(row['artist']) in {norm(v) for v in names(artist)}
            and tracks and all(len(track['ids']) == 3 and all(pipe._guid(v) for v in track['ids']) for track in tracks)
        )
        row['candidates'].append(candidate)
    evidence['albums'] = len(fresh)
    if not any(c['exact'] for c in row['candidates']):
        try:
            checkpoint()
            evidence['tracks'] = track_hints(api, artist, inputs, search, db.config['tolerance_ms'])
        except ERRORS:
            evidence['catalogue_error'] = True


def single(db, ctx, tags, ms, filename, folder, *, path=None, source=None, suggestions=(), sha256=None, pcm=None):
    from music_batch import check_window
    from music22 import DOWNLOADS

    opts = consent(db)
    args = {}
    if source and opts['audio']:
        args.update(root=DOWNLOADS, rel=source['rel'], signature=source['stamp'])
    elif path and opts['audio']:
        args.update(root=path.parent, rel=path.name, signature=stamp(path.lstat()))
    entry = item(opts, '1', tags, ms, filename=filename, folder=folder, candidates=suggestions, sha256=sha256, pcm=pcm, **args)
    return _search_hint(recognize(ctx, [entry], checkpoint=lambda: check_window(ctx))['1'])


def catalog_matches(db, hint, ms, guard):
    """Resolve to local suggestions only. Do not edit the detached manifest."""
    if not usable(hint) or not ms or not hint.get('title'):
        return []
    from music_recognition52 import normalize
    artists_ = normalized_artists([hint])
    if not artists_:
        return []
    matches = []
    for artist in db.execute('SELECT m.Name,m.Id FROM Artists s JOIN ArtistMetadata m ON s.ArtistMetadataId=m.Id'):
        if normalize(artist[0]) not in artists_:
            continue
        for aid, album, title, duration, pos in db.execute("""
            SELECT a.Id,a.Title,t.Title,t.Duration,t.Id
            FROM Albums a JOIN AlbumReleases e ON e.AlbumId=a.Id
            JOIN Tracks t ON t.AlbumReleaseId=e.Id
            WHERE a.ArtistMetadataId=? AND e.Monitored=1 AND e.Status='Official' COLLATE NOCASE
            AND coalesce(t.TrackFileId,0)=0 AND abs(t.Duration-?)<=2000
        """, (artist[1], ms)):
            if aid not in guard['albums'] and norm(title) == norm(hint['title']):
                matches.append({'albumId': aid, 'album': album, 'track': pos, 'duration': duration})
                if len(matches) >= 20:
                    return matches
    return matches


def detached(ctx, prefs, doc, catalog, guardfile, *, root=None, openai_only=False, page=16,
             skip=(), checkpoint=None, reserve=None):
    """Recognize unassigned files independently of any album-group candidate.

    The report may contain track IDs but is never passed to the apply command.
    Only a pinned, current input in the detached scope may be fingerprinted.
    """
    from music_audio import digest, relative
    from music_orphans40 import check_folder, snapshot

    folder = check_folder(doc['folder'])

    def permitted():
        if checkpoint:
            checkpoint()
        guard = snapshot(guardfile, 600)
        if folder in guard['scope'] and norm(folder) not in guard['active']:
            return guard

    files = [x for x in doc.get('files', []) if x.get('action') in (
        'ambiguous', 'edition_review', 'unknown_artist', 'blocked', 'unmatched',
        'missing_album', 'conflict', 'size_hint', 'partial',
    )]
    for start in range(0, len(files), page):
        guard = permitted()
        if not guard:
            return
        inputs = []
        chosen = {}
        for x in files[start:start+page]:
            if (x.get('target') or {}).get('albumId') in guard['albums']:
                continue
            name = x['path']
            child = relative('/' + name, '/')
            sig = doc.get('entries', {}).get(name)
            if sig and sig[-1] != 1:
                continue
            key = digest(['detached52', folder, name, sig, x.get('tags'), x.get('ms')])
            if key in skip:
                continue
            chosen[key] = x
            inputs.append(item(prefs, key, x.get('tags') or {}, x.get('ms'), filename=name,
                               folder=folder, root=root, rel=Path(folder) / child, signature=sig,
                               sha256=x.get('sha256'), pcm=x.get('pcm')))
        if not inputs:
            continue
        if reserve and not reserve():
            return
        hints = recognize(ctx, inputs, openai_only=openai_only, checkpoint=checkpoint)
        guard = permitted()
        if not guard:
            return
        for key, hint in hints.items():
            track = chosen[key]
            if (track.get('target') or {}).get('albumId') in guard['albums']:
                continue
            yield {
                'folder': folder, 'key': key, 'identity52': display(hint), 'review_only': True,
                'candidates52': catalog_matches(catalog, _search_hint(hint), track.get('ms'), guard),
                'path': track['path'],
            }


def staged(db, api, ctx, row, path, *, explicit=False):
    """Requery the local catalogue by recognized aliases in a staged copy."""
    from music_pipeline46 import active
    from imports23_matches import catalog, choices
    from imports23 import OPTIONS
    from music_batch import check_window
    from imports24 import guard

    if not explicit and not (active(db) or {}).get('ai'):
        return None
    original = (row.get('batch') or {}).get('file') or {}
    if any(guard(db.config, original.get(k)) for k in ('path', 'folder')):
        return None
    proof = row['proof']
    tags = proof['tags']
    ms = round(1000 * proof['samples'] / proof['rate'])
    hint = single(db, ctx, tags, ms, row['name'], original.get('folder'), path=path,
                  sha256=row.get('hash'), pcm=proof.get('pcm'))
    suggestion = dict(identity=display(hint), description=description(hint), choices=[])
    potential = artists(api, db.config, [hint], monitored=not explicit)
    if len(potential) == 1 and hint.get('title'):
        artist = potential[0]['id']
        check_window(ctx)
        albums, tracks = catalog(api, artist)
        target = dict(title=hint['title'], album=hint.get('album'), duration=ms,
                      foreignRecordingId=tags.get('musicbrainz_trackid'))
        matches = choices(target, tracks, albums, db.get('imports23_options', OPTIONS)['similarity'])
        suggestion.update(artist=artist, choices=matches)
    return suggestion


def direct(db, api, ctx, sources, tracks):
    import music22
    from music_batch import check_window

    prefs = consent(db)
    batch = []
    for i, (src, tags) in enumerate(zip(sources, tracks, strict=True)):
        rel, sig = src
        batch.append(item(
            prefs, i, tags, 1000 * (tags.get('duration') or 0),
            filename=rel.name, folder=rel.parent.name, root=music22.DOWNLOADS,
            rel=rel, signature=sig,
        ))
    hints = recognize(ctx, batch, checkpoint=lambda: check_window(ctx))
    search = {k: _search_hint(h) for k, h in hints.items()}
    matches = artists(api, db.config, search.values(), monitored=False)
    songs = []
    if len(matches) == 1:
        songs = track_hints(api, matches[0], batch, search, db.config['tolerance_ms'])
    return {
        'ok': any(h.get('status') in ('ok', 'unknown', 'corrected') for h in search.values()),
        'mode': 'review',
        'reason': ' · '.join(description(v) for v in search.values()),
        'recognition52': [display(v) for v in search.values()],
        'songs52': songs,
    }
