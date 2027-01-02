"""Artist-wide suggestions and restartable reconciliation for Lidarr v1.

Only metadata is read during a gap scan. A recommendation has no capability to
execute an import, switch an edition or alter a missing track.
"""

from collections import defaultdict
from pathlib import PurePosixPath
import re
import secrets
import time

from music_activation53 import intake_formats
from imports23 import OPTIONS
import imports24
import music_routes52 as routes
from imports24_upstream import Decision
from music_audio import Review, digest, norm
from music_batch import check_window, verify_row
from music_lidarr import positive
from third_party.imports import candidates, matching, lidarr_api, loose_tracks

VARIANTS = re.compile(
    r'\b(?:live|remix|mix|instrumental|radio|demo|acoustic|extended|remaster(?:ed)?|karaoke|mono|stereo|edit|version)\b',
    re.I,
)


def scope(db):
    return digest([db.config, db.get('imports23_options', OPTIONS)])


def title(t):
    return str(t.get('title') or '')[:180]


def seconds(t):
    ms = t.get('duration')
    return round(ms / 1000, 3) if type(ms) in (float, int) and 0 < ms <= 86400000 else None


def catalog(api, artist):
    albums = api.get('album', artistId=artist)
    tracks = api.get('track', artistId=artist)
    if not isinstance(albums, list) or not isinstance(tracks, list):
        raise Review('Diskografie nicht vollständig abrufbar')
    by_album = {positive(a['id']): a for a in albums if a.get('artistId') == artist}
    if (
        len(by_album) != len(albums)
        or len({positive(t['id']) for t in tracks}) != len(tracks)
        or any(t.get('artistId', artist) != artist or t.get('albumId') not in by_album for t in tracks)
    ):
        raise Review('Diskografie nicht eindeutig diesem Künstler zugeordnet')
    return by_album, tracks


def choices(target, tracks, albums, threshold, *, limit=12, tolerance=4, per_type=0):
    original = title(target)
    uid = target.get('foreignRecordingId')
    # The upstream function drops non-Latin characters. Keep exact Unicode
    # matches and recording IDs as independent signals, never override a version.
    scores = {
        t['id']: score
        for t, score in matching.find_similar_tracks(
            original, [dict(t, title=title(t)) for t in tracks], threshold=threshold / 100
        )
    }
    out = []
    for t in tracks:
        score = scores.get(t['id'], 0)
        if original and norm(title(t)) == norm(original):
            score = 1
        elif (
            original
            and not score
            and lidarr_api.normalize(original)
            and lidarr_api.normalize(original) == lidarr_api.normalize(title(t))
        ):
            score = 1
        same = bool(uid and uid == t.get('foreignRecordingId'))
        if score <= 0 and not same:
            continue
        close = matching.duration_close(seconds(t), seconds(target), tolerance)
        variant = sorted(VARIANTS.findall(norm(title(t)))) != sorted(VARIANTS.findall(norm(original)))
        numbers = re.findall(r'\d+', original) != re.findall(r'\d+', title(t))
        other = bool(uid and t.get('foreignRecordingId') and not same)
        a = albums[t['albumId']]
        tier = loose_tracks.album_tier(
            dict(
                a,
                title=title(a),
                albumType=norm(a.get('albumType')),
                secondaryTypes=[norm(x) for x in a.get('secondaryTypes') or []],
            )
        )
        excluded = bool(
            set(norm(x) for x in a.get('secondaryTypes') or []) & loose_tracks.EXCLUDED_SECONDARY
        )
        preferred = bool(target.get('album') and loose_tracks.same_name(target['album'], title(a)))
        status = 'Gleiche Aufnahme-ID' if same else 'Ähnlicher Titel'
        if other:
            status = 'Andere Aufnahme-ID'
        if variant or numbers:
            status += ' · Versions- oder Nummernunterschied'
        if not close:
            status += ' · Laufzeit fehlt oder weicht ab'
        if excluded:
            status += ' · Abweichende Aufnahmeart'
        if preferred:
            status += ' · Albumname stimmt überein'
        out.append(
            dict(
                id=str(t['id']),
                album_id=a['id'],
                title=title(t),
                album=title(a),
                type=str(a.get('albumType') or 'Unbekannt')[:50],
                disc=t.get('mediumNumber'),
                number=str(t.get('trackNumber') or '')[:12],
                duration=seconds(t),
                status=status,
                score=round(score * 100, 1),
                same=same,
                tier=tier,
                preferred=preferred,
                conflict=other or variant or numbers or not close or excluded,
                existing=bool(t.get('hasFile') or t.get('trackFileId')),
            )
        )
    out.sort(
        key=lambda c: (
            not c['same'],
            c['conflict'],
            not c['preferred'],
            -c['score'],
            c['tier'] or 4,
            c['existing'],
            c['album_id'],
            c['id'],
        )
    )
    best = []
    included = defaultdict(set)
    for candidate in out:
        chosen = included[norm(candidate['type'])]
        if per_type and len(chosen)>=per_type and candidate['album_id'] not in chosen:
            continue
        chosen.add(candidate['album_id'])
        best.append(candidate)
        if len(best)==limit:
            break
    wanted = {c['id'] for c in best}
    compact = [
        (dict(t, duration=t['duration'] if seconds(t) else None), scores.get(t['id'], 0))
        for t in tracks
        if str(t['id']) in wanted
    ]
    releases, _ = candidates.build_candidates(compact, albums)
    evidence = {str(c.track_id): c.to_prompt_dict(seconds(target)) for c in releases}
    for c in best:
        info = evidence[c['id']]
        c.update(
            edition=str(info['release_title'] or '')[:180],
            year=str(info['release_date'] or '')[:4],
            duration_delta=info['duration_delta_seconds'],
        )
    return best


def question(ctx, task, item, options):
    if item.get('complete_set') and len(item.get('choices',[]))>49:
        from imports25_ai import model_pages
        return model_pages(ctx,task,item,options,question)
    if not item.get('choices'):
        raise Review('Keine geeigneten Vergleichstitel für die KI')
    if item.get('filename') and not item.get('source_context'):
        raise Review('Keine KI-Anfrage mit Dateinamen. Titel zuerst prüfen.')
    payload = {
        k: item[k] for k in ('title', 'artist', 'album', 'number', 'duration', 'type', 'warnings', 'quality') if item.get(k)
    }
    if item.get('source_context'):
        payload['name']=item['source_context']
    if item.get('tag_identity'):
        payload['edition']=item['tag_identity']
    candidates = [
        {
            k: c.get(k)
            for k in (
                'id',
                'title',
                'album',
                'type',
                'edition',
                'year',
                'duration_delta',
                'disc',
                'number',
                'duration',
                'status',
                'score',
            )
        }
        for c in item['choices']
    ]
    if len(candidates)<50:
        candidates.append(dict(id='skip',title='Überspringen',type='Keine passende Aufnahme'))
    from ai22 import service_ai
    answer = service_ai(ctx, task, dict(payload, candidates=candidates))
    selected = next((c for c in item['choices'] if c['id'] == answer.get('candidate_id')), None)
    recommended = bool(
        answer.get('ok')
        and selected
        and not selected['conflict']
        and (task == 'music.gaps' or not selected['existing'])
        and answer.get('confidence', 0) >= options['confidence'] / 100
    )
    action = ('skip' if answer.get('ok') and answer.get('candidate_id')=='skip' and len(item['choices'])<50
              else 'apply' if recommended else 'needs_review')
    decision = Decision(action, item['choices'].index(selected) if recommended else None,
                        answer.get('confidence') or 0, answer.get('reason') or 'Keine Einschätzung')
    return dict(
        decision=decision.action,
        reason=decision.reasoning,
        confidence=answer.get('confidence'),
        mode=answer.get('mode'),
        recommended=selected['id'] if recommended else None,
        cached=answer.get('cached') is True,
    )


def recovery_file(db, api, ctx, key, index):
    from music22 import folder_of, refresh, DOWNLOADS
    from music_audio import inventory

    check_window(ctx)
    job = db.job(key)
    if (
        not job
        or job['status'] != 'review'
        or job.get('config') != digest(db.config)
        or not job.get('input_snapshot')
        or job.get('plan', {}).get('triage') == 'env'
        or job.get('plan', {}).get('policy_block')
        or imports24.guard(db.config, job['row'].get('outputPath'))
        or type(index) is not int
        or not 0 <= index < len(job.get('input_files', []))
        or db.pending()
    ):
        raise Review('Keine geeignete Datei aus einem blockierten Import')
    refresh(api, db.config, job['row'])
    check_window(ctx)
    entries = inventory(DOWNLOADS, folder_of(job['row'], db.config), db.config)
    name = job['input_files'][index]
    if digest(entries) != job['input_snapshot'] or name not in entries:
        raise Review('Der fehlgeschlagene Download hat sich geändert')
    if PurePosixPath(name).suffix.lower()[1:] not in intake_formats(db.config):
        raise Review('Dateiformat nicht freigegeben')
    folder = job['row']['outputPath']
    return dict(
        job=key, index=index, folder=folder, path=str(PurePosixPath(folder) / name), stamp=entries[name]
    )


def lone_track(folder, albums, tracks, tags, length, tolerance_ms):
    """Only suggest a nameless song from a unique numbered album and a single active track."""
    if not length or not folder:
        return []
    hint = PurePosixPath(folder).name
    active = {}
    for key, album in albums.items():
        if not loose_tracks.same_name(hint, title(album)):
            continue
        monitored = [r for r in album.get('releases', []) if r.get('monitored') is True]
        if len(monitored) == 1 and monitored[0].get('trackCount') == 1:
            active[key] = monitored[0]
    matches = []
    for track in tracks:
        release = active.get(track['albumId'])
        if not release or not seconds(track) or abs(length * 1000 - track['duration']) > tolerance_ms:
            continue
        if track.get('albumReleaseId') and track['albumReleaseId'] != release['id']:
            continue
        if any(
            tags.get(k) and tags[k] != v
            for k, v in (
                ('musicbrainz_trackid', track.get('foreignRecordingId')),
                ('musicbrainz_albumid', release.get('foreignReleaseId')),
                ('musicbrainz_releasetrackid', track.get('foreignTrackId')),
            )
        ):
            continue
        matches.append(track)
    if len(matches) != 1 or not title(matches[0]):
        return []
    target = dict(matches[0], duration=length * 1000, album=hint)
    result = choices(target, matches, albums, 100)
    for option in result:
        option.update(
            status='Eindeutiges Einzeltitelalbum und passende Laufzeit. Titel manuell prüfen.',
            score=None,
            same=False,
        )
    return result


def resolve(db, api, ctx, p, *, automatic_review=False):
    allow_ai = p.get('ai') is True or automatic_review
    infer_artist = not p.get('job') and not p.get('artist') and allow_ai
    artist = None if infer_artist else positive(p.get('artist'))
    local = None
    check_window(ctx)
    warnings = []
    catalog_title = False
    bitrate = None
    if p.get('job'):
        from music_evidence22 import evidence

        job = db.job(p['job'])
        if (
            not job
            or job['status'] != 'review'
            or job['row']['artistId'] != artist
            or job.get('plan', {}).get('triage') == 'env'
            or job.get('plan', {}).get('policy_block')
            or imports24.guard(db.config, job['row'].get('outputPath'))
            or type(p.get('index')) is not int
        ):
            raise Review('Zuerst einen zuordenbaren Importfehler mit Dateivorschau auswählen')
        tags = evidence(db, api, ctx, job, p['index'], include_ids=True)['tracks'][0]
        filename = job['input_files'][p['index']]
        folder = job['row']['outputPath']
        length = tags.get('duration')
        bitrate = tags.get('bitrate')
        warnings.extend(job.get('plan',{}).get('rejections24',{}).get(filename,[]))
        if job.get('plan', {}).get('triage') == 'mapping':
            warnings.append('Lidarr meldet einen Zuordnungskonflikt.')
        if not tags.get('title'):
            check_window(ctx)
            preview = [x for x in api.preview(job['row'])
                       if x.get('path')==str(PurePosixPath(folder)/filename)
                       and x.get('downloadId')==job['row']['downloadId']
                       and (x.get('artist') or {}).get('id')==artist and not x.get('additionalFile')]
            if len(preview)==1 and len(preview[0].get('tracks') or [])==1:
                track = preview[0]['tracks'][0]
                if title(track):
                    tags = dict(tags, title=title(track))
                    warnings.append('Titel aus Lidarr ergänzt. Quelltag fehlt, manuell prüfen.')
                    catalog_title = True
    else:
        row = db.get('audio-entry:' + str(p.get('id')))
        if not row or row.get('derived'):
            raise Review('Geprüfte Arbeitskopie auswählen')
        local = verify_row(db, api, ctx, row)
        proof = row['proof']
        filename = row['name']
        folder = (row.get('batch') or {}).get('file', {}).get('folder')
        tags = proof['tags']
        length = round(proof['samples'] / proof['rate'], 3)
        bitrate = 8 * (row.get('size') or 0) / length if length else None
    from imports24_matching import folder_album_hint

    hint = folder_album_hint(PurePosixPath(folder).name,tags.get('artist') or '') if folder else ''
    name = loose_tracks.song_title(dict(path=filename, audioTags=tags), tags.get('artist') or '')
    check_window(ctx)
    recognized = None

    def discover():
        source = None
        if p.get('job'):
            from music22 import folder_of
            current = recovery_file(db, api, ctx, p['job'], p['index'])
            source = dict(rel=folder_of(job['row'], db.config) / filename, stamp=current['stamp'])
        result = routes.single(
            db, ctx, tags, (length or 0) * 1000, filename, folder, path=local, source=source,
        )
        warnings.append(routes.description(result))
        return result

    if infer_artist:
        recognized = discover()
        artists = routes.artists(api, db.config, [recognized], monitored=False)
        if len(artists) != 1:
            return dict(title=recognized.get('title') or 'Zuordnung offen', choices=[],
                        warnings=warnings + ['Künstler in Lidarr nicht eindeutig.'], recognition=routes.display(recognized))
        artist = artists[0]['id']
        catalog_title = True

    albums, tracks = catalog(api, artist)
    if p.get('ai') is True:
        from imports25_resolution import existing
        original=(str(PurePosixPath(folder)/filename) if p.get('job') else
                  ((row.get('batch') or {}).get('file') or {}).get('path'))
        found=[t for t in tracks if t.get('hasFile') and (
            tags.get('musicbrainz_trackid') and t.get('foreignRecordingId')==tags['musicbrainz_trackid']
            or tags.get('musicbrainz_releasetrackid') and t.get('foreignTrackId')==tags['musicbrainz_releasetrackid']
            or name and norm(t.get('title'))==norm(name))]
        if len(found)>25:
            raise Review('Zu viele gleichnamige Bibliothekstitel. Vor der KI-Zuordnung manuell prüfen.')
        if existing(api,original,found):
            return dict(title=name or 'Bekannte Datei',choices=[],existing=True,ai=dict(
                decision='skip',mode='local',recommended=None,confidence=1,cached=False,
                reason='Genau diese Datei ist bereits in Lidarr zugeordnet. Keine KI-Anfrage.'))
    if not name or not any(ch.isalpha() for ch in name) and not tags.get('title'):
        selected = lone_track(hint or folder, albums, tracks, tags, length, db.config['tolerance_ms'])
        if not allow_ai:
            if not selected:
                raise Review('Kein lesbarer Titel oder keine eindeutige Einzeltitel-Ausgabe')
            return dict(title='Titel fehlt', choices=selected, filename=True, folder_match=True)
    options = db.get('imports23_options', OPTIONS)
    tuning = imports24.options(db)
    from imports25 import settings as care_settings
    import imports25_ai
    care=care_settings(db)
    target = dict(
        title=name,
        album=tags.get('album') or hint,
        foreignRecordingId=tags.get('musicbrainz_trackid'),
        duration=length * 1000 if length else None,
    )
    item = dict(
        title=title(target),
        artist=tags.get('artist'),
        album=tags.get('album'),
        duration=length,
        filename=not tags.get('title'),
        number=tags.get('tracknumber') or tags.get('number'),
        warnings=warnings,
        catalog_title=catalog_title,
        choices=choices(target, tracks, albums, options['similarity'], limit=None if care['full_list'] else tuning['match_size'],
                        tolerance=tuning['duration'], per_type=tuning['albums_per_type']),
    )
    if allow_ai and (recognized or not tags.get('title') or not any(
        not x['existing'] and not x['conflict'] for x in item['choices']
    )):
        recognized = recognized or discover()
        item.update(recognition=routes.display(recognized), artist_id=artist)
        # Re-rank on the already fetched catalogue, retaining conflicts with
        # any source ID. This is a review path, not a synthetic source tag.
        if routes.usable(recognized) and recognized.get('title'):
            revised = dict(target, title=recognized['title'], album=recognized.get('album') or target['album'])
            alternatives = choices(revised, tracks, albums, options['similarity'],
                                   limit=None if care['full_list'] else tuning['match_size'],
                                   tolerance=tuning['duration'], per_type=tuning['albums_per_type'])
            if alternatives:
                item.update(title=revised['title'], choices=alternatives, catalog_title=True)
        if not item['choices'] or item['filename'] and not care['names_ai']:
            item['ai'] = dict(decision='needs_review', mode='review', recommended=None,
                              confidence=None, reason=routes.description(recognized))
            return item
    if care['names_ai']:
        item['source_context']=imports25_ai.source_name(folder,filename)
    if care['full_list']:
        item['complete_set']=True
    if tuning['tags']:
        item['tag_identity']=imports25_ai.identity(tags)
    if type(bitrate) in (float,int) and 0<bitrate<1e8:
        item['quality']=(f'{round(bitrate/1000)} kbit/s' if p.get('job') else
                         f'Ø {round(bitrate / 1000)} kbit/s einschließlich Metadaten')
    if p.get('ai') is True:
        from imports23_review import record

        item['ai'] = question(ctx, 'music.match', item, options)
        record(
            db, int(time.time()), 'Import', item, 'Manueller Vergleich', item['ai']['reason'], item['ai'],ctx=ctx
        )
    return item


def begin(db, api, ctx, now, automatic=False):
    run = dict(
        revision=secrets.token_hex(12),
        scope=scope(db),
        start=now,
        automatic=automatic,
        cached=0,
        completed=0,
        tracks=0,
        errors=[],
        reported=0,
        results=[],
        remaining=0,
        artists=0,
        finished=None,
        loading=True,
        received=0,
        cursor=0,
        page=1,
    )
    load_missing(db, api, ctx, run, now)
    return run


def load_missing(db, api, ctx, run, now):
    """Persist just one page at a time. Never reconcile a partial or changing wanted list."""
    import sqlite3

    check_window(ctx)
    result = api.get('wanted/missing', page=run['page'], pageSize=100, includeArtist='true')
    total, rows = result.get('totalRecords'), result.get('records')
    if (
        type(total) is not int
        or not 0 <= total <= 50000
        or run.get('wanted', total) != total
        or not isinstance(rows, list)
        or len(rows) > 100
        or total
        and not rows
        or run['received'] + len(rows) > total
    ):
        raise Review('Lidarr-Wunschliste unvollständig, zu groß oder während der Prüfung geändert')
    values = []
    for row in rows:
        artist = positive(row.get('artistId') or (row.get('artist') or {}).get('id'))
        # Some providers return album rows, others return individual tracks.
        album = positive(row.get('albumId') or row['id'])
        values.append(
            (positive(row['id']), artist, album, positive(row['id']) if row.get('albumId') else None)
        )
    db.db.execute(
        'CREATE TABLE IF NOT EXISTS imports23_wanted(id INTEGER PRIMARY KEY,artist INTEGER,album INTEGER,track INTEGER)'
    )
    db.db.execute('CREATE INDEX IF NOT EXISTS imports23_artist_idx ON imports23_wanted(artist,id)')
    db.db.execute('SAVEPOINT missing_page')
    try:
        if run['page'] == 1:
            db.db.execute('DELETE FROM imports23_wanted')
        db.db.executemany('INSERT INTO imports23_wanted VALUES(?,?,?,?)', values)
        run.update(received=run['received'] + len(rows), wanted=total, page=run['page'] + 1,
                   attempts=0, next_retry=0)
        if run['received'] == total:
            run['loading'] = False
            run['artists'] = db.db.execute(
                'SELECT COUNT(DISTINCT artist) FROM imports23_wanted'
            ).fetchone()[0]
            if not total:
                run['finished'] = now
            db.db.execute("""DELETE FROM meta WHERE
                   (k GLOB 'imports23_page:*' OR k GLOB 'imports23_artist:*')
                   AND CAST(substr(k,instr(k,':')+1) AS INTEGER) NOT IN (SELECT artist FROM imports23_wanted)""")
        db.put('imports23_run', run)
    except Exception as exc:
        db.db.execute('ROLLBACK TO missing_page')
        if isinstance(exc, sqlite3.IntegrityError):
            raise Review('Doppelte Position in der Wunschliste. Neu vergleichen.') from None
        raise
    finally:
        db.db.execute('RELEASE missing_page')


def artist_gaps(artist, albums, tracks, selection, threshold, offset, tuning=None):
    tuning = tuning or imports24.START
    owned = [t for t in tracks if t.get('hasFile') and t.get('trackFileId')]
    targets = defaultdict(set)
    for album, track in selection:
        targets[album].add(track)
    if not targets.keys() <= albums.keys():
        raise Review('Katalog seit der Auswahl geändert')
    missing = [
        t
        for t in tracks
        if t['albumId'] in targets
        and not (t.get('hasFile') or t.get('trackFileId'))
        and (None in targets[t['albumId']] or t['id'] in targets[t['albumId']])
    ]
    missing.sort(key=lambda t: t['id'])
    if offset and offset >= len(missing):
        raise Review('Trackliste während der Prüfung geändert')
    signature = digest([(t['id'], t['albumId']) for t in missing])
    # Bound one worker pass on artists with unusually extensive catalogs.
    chunk = max(1, min(100, 30000 // max(1, len(owned))))
    results = []
    for target in missing[offset : offset + chunk]:
        a = albums[target['albumId']]
        matches = choices(
            target, [t for t in owned if t['albumId'] != target['albumId']], albums, threshold,
            limit=tuning['gap_size'], tolerance=tuning['duration'], per_type=tuning['albums_per_type']
        )
        if matches:
            result = dict(
                artist_id=artist,
                track_id=target['id'],
                album=title(a),
                title=title(target),
                type=str(a.get('albumType') or '')[:50],
                duration=seconds(target),
                number=str(target.get('trackNumber') or '')[:12],
                choices=matches,
            )
            result['key'] = digest(result)
            results.append(result)
    count = min(chunk, len(missing) - offset)
    return results, count, len(missing) - offset - count, signature


def step(db, api, ctx, run, now):
    if ctx.get('progress43'):
        ctx['progress43']()
    check_window(ctx)
    if not run or run['scope'] != scope(db) or run.get('finished'):
        raise Review('Kein offener Durchlauf für diese Einstellungen')
    if run['loading']:
        load_missing(db, api, ctx, run, now)
        return
    artist = db.db.execute(
        'SELECT MIN(artist) FROM imports23_wanted WHERE artist>?', (run['cursor'],)
    ).fetchone()[0]
    if artist is None:
        raise Review('Kein offener Künstler. Neu vergleichen.')
    selection = db.db.execute(
        'SELECT album,track FROM imports23_wanted WHERE artist=? ORDER BY id', (artist,)
    ).fetchall()
    options = db.get('imports23_options', OPTIONS)
    key = 'imports23_artist:' + str(artist)
    fingerprint = digest([run['scope'], selection])
    cache = db.get(key, {})
    reuse = (
        run.get('automatic')
        and not run.get('offset')
        and cache.get('fingerprint') == fingerprint
        and 0 <= now - cache['at'] < options['cooldown'] * 60
    )
    try:
        if reuse:
            run['cached'] += 1
            run['reported'] += sum(size for _, size in cache['results'])
            run['tracks'] += cache['tracks']
            run['results'].extend(cache['results'])
        else:
            albums, tracks = catalog(api, artist)
            results, count, remaining, signature = artist_gaps(
                artist, albums, tracks, selection, options['similarity'], run.get('offset', 0), imports24.options(db)
            )
            if run.get('signature') and run['signature'] != signature:
                raise Review('Katalog während der Prüfung geändert')
            prefix = 'imports23_page:' + str(artist) + ':'
            if not run.get('offset'):
                db.db.execute('DELETE FROM meta WHERE k=? OR k LIKE ?', (key, prefix + '%'))
                run['artist_start'] = len(run['results'])
            run['reported'] += len(results)
            run['tracks'] += count
            # Disk results are paged by artist. Do not retain large arrays in worker RAM.
            if results:
                page = prefix + str(run.get('offset', 0))
                db.put(page, results)
                run['results'].append([page, len(results)])
            if remaining:
                run.update(signature=signature, offset=run.get('offset', 0) + count, remaining=remaining)
                db.put('imports23_run', run)
                return
            db.put(
                key,
                dict(
                    fingerprint=fingerprint,
                    at=now,
                    tracks=run.get('offset', 0) + count,
                    results=run['results'][run['artist_start'] :],
                ),
            )
    except Exception:
        # A partial artist is never reported as a successful set. Keep other
        # artists' completed pages and continue independently as in reconcile.py.
        if run.get('offset'):
            partial = run['results'][run['artist_start']:]
            run['reported'] -= sum(count for _, count in partial)
            run['tracks'] -= run['offset']
            del run['results'][run['artist_start']:]
            db.db.executemany("DELETE FROM meta WHERE k=?", [(page,) for page,_ in partial])
        run['errors'].append(artist)
    run['cursor'] = artist
    run.update(offset=0, signature=None, remaining=0)
    run['completed'] += 1
    if run['completed'] == run['artists']:
        run['finished'] = now
    db.put('imports23_run', run)


def schedule(db, api, ctx, now):
    options = db.get('imports23_options', OPTIONS)
    if not options['interval']:
        return
    run = db.get('imports23_run', {})
    if run and run['scope'] != scope(db):
        return
    if not run or run['finished'] and now - run['finished'] >= options['interval']:
        if now - db.get('imports23_last_start', 0) < min(options['interval'], 900):
            return
        db.put('imports23_last_start', now)
        run = begin(db, api, ctx, now, automatic=True)
        if run['loading']:
            return
    if not run['finished'] and now >= run.get('next_retry', 0):
        try:
            step(db, api, ctx, run, now)
        except Exception as exc:
            # Preserve the last successfully stored page. Avoid retrying every worker cycle.
            run = db.get('imports23_run')
            cfg=imports24.options(db)
            if run.get('loading') and not isinstance(exc, Review) and run.get('attempts',0)<cfg['max_retries']:
                run.update(attempts=run.get('attempts',0)+1,next_retry=now+cfg['retry_delay'])
                db.put('imports23_run',run)
                return
            run['finished'] = now
            run['errors'].append('Wunschliste')
            db.put('imports23_run', run)
            raise


def annotate(db, item, answer, now):
    """Keep gap assessments attached to the exact source and candidate versions."""
    verdict = 'uncertain'
    if answer.get('recommended'):
        verdict = 'likely_duplicate'
    elif all(c['conflict'] for c in item['choices']):
        verdict = 'different_version'
    db.put(
        'imports23_assessment:' + str(item['track_id']),
        dict(
            key=item['key'],
            scope=scope(db),
            at=now,
            verdict=verdict,
            title=next(
                (
                    c['album'] + ' · ' + c['title']
                    for c in item['choices']
                    if c['id'] == answer.get('recommended')
                ),
                None,
            ),
            **answer,
        ),
    )


def report(db, p):
    run = db.get('imports23_run', {})
    if not run or run['scope'] != scope(db):
        return {'total': 0, 'items': []}
    if p.get('revision') and p['revision'] != run.get('revision'):
        raise Review('Lückenbericht seit der Auswahl geändert')
    page = positive(p.get('page', 1))
    first = (page - 1) * 25
    items = []
    i = 0
    for key, size in run['results']:
        if i >= first + 25:
            break
        if i + size > first:
            part = db.get(key)
            items += part[max(0, first - i) : first + 25 - i]
        i += size
    for item in items:
        assessment = db.get('imports23_assessment:' + str(item['track_id']), {})
        if assessment.get('key') == item['key'] and assessment.get('scope') == run['scope']:
            item['assessment'] = {k: v for k, v in assessment.items() if k not in ('key', 'scope')}
    return dict(
        items=items,
        revision=run.get('revision'),
        total=run['reported'],
        page=page,
        **{
            k: run[k]
            for k in (
                'artists',
                'completed',
                'tracks',
                'start',
                'finished',
                'errors',
                'remaining',
                'cached',
                'received',
                'wanted',
                'loading',
            )
        },
    )


def handle(db, api, ctx, action, p):
    from library47_services import artist_rows
    now = int(time.time())
    if action == 'artists':
        term = p.get('term')
        if not isinstance(term, str) or not 1 <= len(term.strip()) <= 120:
            raise Review('Bitte einen Künstler oder Veröffentlichungsnamen eingeben')
        guesses = [term, *[a for a, _ in lidarr_api.split_candidates(term)]]
        keys = {lidarr_api.artist_key(s) for s in guesses} - {''}
        result = []
        for row in artist_rows(api):
            name = str(row.get('artistName') or '')[:180]
            token = lidarr_api.artist_key(name)
            exact = token in keys or norm(name) == norm(term)
            if name and (
                exact
                or norm(term) in norm(name)
                or (lidarr_api.artist_key(term) and lidarr_api.artist_key(term) in token)
            ):
                result.append(
                    dict(
                        id=positive(row['id']),
                        name=name,
                        exact=exact,
                        protected=bool(set(db.config['protected_tags']) & set(row.get('tags') or [])),
                    )
                )
        return {'artists': sorted(result, key=lambda r: (not r['exact'], r['name']))[:50]}
    if action == 'stage':
        from music_batch import queue

        selected = recovery_file(db, api, ctx, p.get('job'), p.get('index'))
        if p.get('confirm') is not True:
            raise Review('Arbeitskopie ausdrücklich bestätigen')
        return queue(db, [selected], 'Importfehler', digest(db.config), 'recovery')
    if action == 'sources':
        page = positive(p.get('page', 1))
        if page > 10000:
            raise Review('Ungültige Seite')
        rows = []
        for (k,) in db.db.execute(
            "SELECT k FROM meta WHERE k LIKE 'audio-entry:%' ORDER BY rowid DESC LIMIT 250"
        ):
            item = db.get(k)
            if (
                item.get('status') == 'inspected'
                and not item.get('derived')
                and (item.get('source') != 'library' or item.get('batch'))
            ):
                rows.append(
                    dict(
                        id=item['id'],
                        name=item['name'],
                        source=item.get('source'),
                        parent=bool(item.get('parent')),
                        local=(item.get('batch') or {}).get('source') == 'unindexed',
                    )
                )
        where = """status='review' AND json_array_length(data,'$.input_files')>0
                 AND json_extract(data,'$.config')=? AND json_extract(data,'$.plan.triage')!='env'
                 AND COALESCE(json_extract(data,'$.plan.policy_block'),0)=0"""
        args = (digest(db.config),)
        if p.get('job'):
            if not isinstance(p['job'],str):
                raise Review('Ungültiger Auftrag')
            where += ' AND id=?'
            args += (p['job'],)
            rows = []
        total = db.db.execute('SELECT COUNT(*) FROM jobs WHERE ' + where, args).fetchone()[0]
        jobs = [
            dict(
                id=j['id'],
                title=str(j['row']['title'] or '')[:180],
                artist=j['row']['artistId'],
                files=[name[-180:] for name in j['input_files']],
            )
            for j in db.jobs(where, args, limit=4, offset=(page - 1) * 4)
        ]
        return dict(entries=rows, jobs=jobs, page=page, total=total)
    if action == 'resolve':
        return resolve(db, api, ctx, p)
    if action == 'gaps.start':
        run = begin(db, api, ctx, now)
        if not run['loading'] and run['artists']:
            step(db, api, ctx, run, now)
        p = {}
    elif action == 'gaps.next':
        run=db.get('imports23_run', {})
        if p.get('revision') and p['revision']!=run.get('revision'):
            raise Review('Lückenbericht seit der Auswahl geändert')
        step(db, api, ctx, run, now)
    elif action == 'gaps.ai':
        from imports23_review import record
        from imports25_ai import full_gap

        item = next((r for r in report(db, p)['items'] if r['key'] == p.get('key')), None)
        if not item:
            raise Review('Vorschlag nicht mehr aktuell')
        item = full_gap(db,api,ctx,item)
        answer = question(ctx, 'music.gaps', item, db.get('imports23_options', OPTIONS))
        annotate(db, item, answer, now)
        record(db, now, 'Albumlücke', item, 'Manueller Vergleich', answer['reason'], answer,ctx=ctx)
        return answer
    elif action != 'gaps':
        raise Review('Unbekannte Importaktion')
    return report(db, p)
