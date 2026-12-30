"""NVMe intake. Observe metadata on its own clock, write only inside the media gate."""
from collections import Counter
import os
from pathlib import Path, PurePosixPath
import secrets
import stat
import time

from music_activation53 import intake_formats
import music22
import music_blocks32
import music_pipeline46 as pipeline
from music_audio import (
    IMPORT_AUDIO as AUDIO, Review, Retry, digest, mounted, relative, opened, stamp, inventory,
    copy_checked, verify_copy, sha256_file, norm,
)
from music_batch43 import policy
from music_lidarr import positive
from music_orphans40 import compatible, need
from music_recovery import album_open, begin_work, remember, cleanup_failed

KEY = 'monitor45'
FIELDS = {'name', 'kind', 'folder', 'enabled', 'auto', 'interval', 'minimum_age'}
LIMIT = 4096


def overlap(a, b):
    a, b = PurePosixPath(a), PurePosixPath(b)
    return a.is_relative_to(b) or b.is_relative_to(a)


def _environment(db):
    cfg = db.config
    return digest([cfg, db.get('clients', {}).get(cfg['source']), policy(db)])


def _revision(db):
    return digest([_environment(db), db.get(KEY, {})])


def _safe(db, path):
    from imports24 import guard
    from imports25_held import protect_paths
    cfg = db.config
    need('.books-audio-trash50' not in PurePosixPath(path).parts, 'Papierkorb ist geschützt')
    blocked = [cfg['stage'], cfg['library'], *protect_paths(db)]
    blocked.extend(i['folder'] for i in db.get('inputs', {}).values())
    need(not guard(cfg, str(path)) and not any(overlap(path, p) for p in blocked),
         'Geschützter Pfad oder Überschneidung mit anderem Eingang')
    music_blocks32.guard_path(db, str(path))


def _validate(db, profiles):
    cfg = db.config
    need(isinstance(profiles, list) and len(profiles) <= 16, 'Höchstens 16 Eingänge')
    names, paths, kinds = set(), [], set()
    for p in profiles:
        need(isinstance(p, dict) and set(p) == FIELDS and p['kind'] in ('folder', 'sab', 'tidarr'),
             'Unvollständiges Eingangsprofil')
        name = p['name']
        need(isinstance(name, str) and name.isprintable() and 0 < len(name) <= 80 and name.strip() == name
             and name.casefold() not in names, 'Eindeutigen Namen angeben')
        names.add(name.casefold())
        need(all(type(p[k]) is bool for k in ('enabled', 'auto'))
             and all(type(p[k]) is int and minimum <= p[k] <= 604800
                     for k, minimum in [('interval', 300), ('minimum_age', 120)]),
             'Ungültiges Intervall oder Ruhezeit')
        folder = p['folder']
        if p['kind'] == 'sab':
            need('sab' not in kinds and folder == cfg['inbox'] and cfg['category'].strip()
                 and cfg['source'] and cfg.get('source_profile')
                 and cfg['source_profile'] == db.get('clients', {}).get(cfg['source'])
                 and cfg['source_profile'].get('kind') == 'sabnzbd', 'SABnzbd-Profil oder Kategorie prüfen')
        else:
            rel = relative(folder, cfg['inbox'])
            need(not any(overlap(folder, other) for other in paths), 'Musikeingänge überschneiden sich')
            need('tidarr' not in (v.casefold() for v in rel.parts) or p['kind'] == 'tidarr',
                 'Gemeinsamer Tidarr-Eingang erfordert einen Musikbeleg')
            need(p['kind'] != 'tidarr' or 'tidarr' not in kinds, 'Nur ein gemeinsamer Tidarr-Eingang')
            _safe(db, folder)
            if p['enabled']:
                with opened(music22.DOWNLOADS, rel, directory=True):
                    pass
            paths.append(folder)
        kinds.add(p['kind'])


def configure(db, payload):
    need(payload.get('confirmed') is True and payload.get('revision') == _revision(db),
         'Profile erneut laden und bestätigen')
    need(not db.pending(), 'Erst offene Importbelege abwarten')
    profiles = payload.get('profiles')
    try:
        _validate(db, profiles)
    except OSError:
        raise Review('Eingangsordner fehlt oder ist nicht zugänglich') from None
    if any(p['enabled'] and p['auto'] for p in profiles):
        _armed(db)
    # A new generation always needs two new observations. Content job identities
    # are independent of this generation so a UI save cannot replay a submission.
    db.put(KEY, dict(scope=_environment(db), profiles=profiles, generation=secrets.token_hex(8)))
    return status(db)


def _armed(db):
    cfg = db.config
    need(cfg['enabled'] and cfg.get('secret') and cfg['gate_confirmed'] and cfg['sole_owner'],
         'Lidarr-Zugang, Audioprüfung und Zuständigkeit zuerst bestätigen')
    if cfg['source']:
        need(cfg.get('source_profile') and cfg['source_profile'] == db.get('clients', {}).get(cfg['source']),
             'Downloadprofil erneut bestätigen')


def _state_key(p):
    return KEY + '.' + digest(p['name'].casefold())


def _state(db, p):
    s = db.get(_state_key(p), {})
    gen = db.get(KEY, {}).get('generation')
    return s if s.get('generation') == gen else dict(generation=gen, items={}, at=0)


def status(db):
    config = db.get(KEY, {})
    result = []
    for p in config.get('profiles', []):
        s = _state(db, p)
        counts = Counter(v['state'] for v in s['items'].values())
        verified = s.get('verified', 0)
        error = s.get('error', '')
        if config['scope'] != _environment(db):
            error = 'Geändertes Musikprofil neu bestätigen'
        trial = ('Aus' if not p['enabled'] else 'Nur beobachten' if not p['auto'] else
                 'Pausiert' if error or not db.config['enabled'] else
                 'Aktiv · Zielprüfung bestätigt' if verified else 'Bereit für ersten eindeutigen Import')
        examples = [dict(folder=v.get('rel', '')[:155], reason=v.get('reason', '')[:155])
                    for v in s['items'].values() if v['state']=='held'][:5]
        result.append(dict(p, at=s['at'], count=len(s['items']), verified=verified, examples=examples,
                           waiting=sum(counts[k] for k in ('seen', 'due', 'pending', 'quiet')),
                           held=counts['held'], error=error, trial=trial, reason=s.get('reason', '')))
    return dict(inbox=db.config['inbox'], profiles=result, revision=_revision(db))


def _packages(db, ctx, p):
    if p['kind'] != 'folder':
        from music_watch_sources45 import candidates
        yield from candidates(db, ctx, p)
        return
    base = relative(p['folder'], db.config['inbox'])
    with opened(music22.DOWNLOADS, base, directory=True) as fd, os.scandir(fd) as entries:
        for entry in entries:
            if entry.name == '.books-audio-trash50':
                continue
            if entry.is_file(follow_symlinks=False) and Path(entry.name).suffix.lower() not in AUDIO:
                continue
            yield base / entry.name, ''


def _snapshot(db, p, rel):
    cfg = db.config
    path = PurePosixPath(cfg['inbox']) / rel
    need(relative(str(path), cfg['inbox']) == rel and path.is_relative_to(p['folder']),
         'Paket außerhalb des bestätigten Eingangs')
    if p['kind'] == 'sab':
        need(not any(overlap(path, x['folder']) for x in db.get(KEY)['profiles'] if x['kind'] != 'sab')
             and 'tidarr' not in (v.casefold() for v in rel.parts), 'Paket gehört zu einem anderen Eingang')
    if p['kind'] != 'tidarr':
        need(all(norm(v) != 'tidarr' for v in rel.parts), 'Tidarr-Auftrag erfordert einen Musikbeleg')
    _safe(db, path)
    quiet = max(p['minimum_age'], cfg['quiet'])
    root = music22.DOWNLOADS
    loose = False
    if p['kind'] == 'folder' and rel.suffix.lower() in AUDIO:
        with opened(root, rel.parent, directory=True) as fd:
            loose = stat.S_ISREG(os.stat(rel.name, dir_fd=fd, follow_symlinks=False).st_mode)
    if loose:
        with opened(root, rel) as fd:
            folder = stamp(os.fstat(fd))
            if folder[3] / 1e9 > time.time() - quiet:
                raise Retry('Ruhezeit noch nicht erreicht')
            need(0 < folder[2] <= cfg['max_mb'] * 1048576, 'Einzeldatei zu groß oder leer')
            entries = {'': folder}
    else:
        with opened(root, rel, directory=True) as fd:
            folder = stamp(os.fstat(fd))
            entries = inventory(root, rel, dict(cfg, quiet=quiet), allow_empty=True)
            need(folder == stamp(os.fstat(fd)), 'Eingangsordner hat sich verändert')
    need(all(v[-1] == 1 for v in entries.values()), 'Verknüpfte Datei im Eingang')
    from imports24 import guard
    audio = {}
    for name, signature in entries.items():
        item = rel / name if name else rel
        need('.books-audio-trash50' not in item.parts, 'Papierkorb ist geschützt')
        need(not guard(cfg, str(PurePosixPath(cfg['inbox']) / item)), 'Ausgeschlossener Unterpfad')
        if p['kind'] != 'tidarr':
            need(all(norm(v) != 'tidarr' for v in item.parts), 'Tidarr-Auftrag erfordert einen Musikbeleg')
        if item.suffix.lower() in AUDIO:
            need(item.suffix.lower()[1:] in intake_formats(cfg), 'Format nicht aktiviert')
            audio[str(item)] = signature
    return digest([folder, entries]), audio


def _message(exc):
    return str(exc)[:180] if isinstance(exc, Review) else 'Prüfung unterbrochen (' + type(exc).__name__ + ')'


def _scan(db, ctx, p, s, now):
    current = {}
    for i, (rel, source) in enumerate(_packages(db, ctx, p)):
        need(i < LIMIT, 'Zu viele Pakete, Eingang aufteilen')
        if i % 25 == 0 and ctx.get('progress43'):
            ctx['progress43']()
        key = digest([str(rel), source])
        need(key not in current, 'Mehrdeutige Paketzuordnung')
        try:
            fingerprint, audio = _snapshot(db, p, rel)
            if not audio:
                continue
        except (OSError, Review) as exc:
            current[key] = dict(state='quiet' if isinstance(exc, Retry) else 'held', reason=_message(exc),
                                rel=str(rel))
            continue
        old = s['items'].get(key, {})
        ident = digest([KEY, str(rel), fingerprint])
        job = db.job(ident)
        if job:
            state = 'verified' if job.get('verified40') else 'pending' if job['status'] in music22.PENDING else 'held'
            current[key] = dict(state=state, job=ident, reason=job['reason'], rel=str(rel))
        elif old.get('job') == ident:
            current[key] = old
            if old['state'] == 'seen' and now - old['first'] >= p['minimum_age']:
                old['state'] = 'due'
        else:
            current[key] = dict(state='seen', first=now, rel=str(rel), job=ident, source=source)
    pipeline.expire_watch(db, s['items'], current, now)
    s.update(items=current, error='', reason=next((v['reason'] for v in current.values()
                                                   if v['state'] == 'held'), ''))


def observe(db, ctx, now):
    config = db.get(KEY)
    if not config or config['scope'] != _environment(db) or db.get('error'):
        return
    for p in config['profiles']:
        if not p['enabled']:
            continue
        s = _state(db, p)
        if s['at'] and 0 <= now - s['at'] < p['interval']:
            continue
        try:
            _scan(db, ctx, p, s, now)
            if s.get('error_seen'):
                ctx['notify'](KEY + p['name'], 'Musikeingang wieder erreichbar · ' + p['name'], 'recovered')
                s.pop('error_seen')
        except Exception as exc:
            s.update(error=_message(exc), items={})
            if not s.get('error_seen'):
                s['error_seen'] = True
                ctx['notify'](KEY + p['name'], 'Musikeingang prüfen · ' + p['name'], 'critical')
        s['at'] = now
        db.put(_state_key(p), s)



def _checkpoint(db, ctx, api, p, item, album=None):
    music22.require_window(ctx)
    _armed(db)
    profile = db.get(KEY)
    need(not db.pending() and not db.get('imports25.run') and not db.get('error')
         and p in profile['profiles'] and p['enabled'] and p['auto'] and profile['scope'] == _environment(db),
         'Musikprofil geändert oder Import gesperrt')
    rel = relative('/' + item['rel'], '/')
    if p['kind'] != 'folder':
        found = [sig for package, sig in _packages(db, ctx, p) if package == rel]
        need(found == [item['source']], 'Downloadnachweis fehlt oder hat sich geändert')
    fingerprint, files = _snapshot(db, p, rel)
    need(files and item['job'] == digest([KEY, str(rel), fingerprint]), 'Paket seit der Beobachtung geändert')
    path = PurePosixPath(db.config['inbox']) / rel
    if album:
        album_open(db, album)
    for row in api.queue():
        remote = row.get('outputPath') or '/'
        if (overlap(path, remote) or not remote.startswith('/') or norm(str(path)) == norm(remote)
                or (album and row.get('albumId') == album)
                or (item['source'] and norm(row.get('downloadId')) == norm(item['source']))):
            raise Retry('Lidarr verarbeitet das Album oder den Eingang noch')
    api.check_idle()
    return files


def _copy(job, directory, rel, signature, repairs):
    from music_repair43 import repair_copy, _tags
    path = directory / ('%04d' % (len(job['evidence']) + 1) + Path(rel).suffix.lower())
    original = copy_checked(music22.DOWNLOADS, rel, path, signature)
    remember(job, path, original)
    fixes = repair_copy(path, original, job) if repairs and path.suffix == '.flac' else {}
    if repairs and path.suffix == '.wav':
        fixes = repair_copy(path, original, job, intake=True)
    try:
        proof = verify_copy(path)
    except Review:
        if not repairs or path.suffix != '.mp3':
            raise
        fixes = repair_copy(path, original, job)
        if not fixes:
            raise
        proof = verify_copy(path)
    need(not proof.get('legacy_wave53'), 'WAV-Reparatur nicht bestätigt')
    if path.suffix == '.mp3':
        from music_bitrate54 import quality_name
        quality_name(path)
    record = job['prep']['files'][path.name]
    if path.suffix == '.wav':
        need(record['hash'] == proof['unchanged'], 'WAV-Arbeitskopie verändert')
    tags, _ = _tags(path, job, record['stamp'])
    need(all(norm(proof['tags'].get(k, '')) == norm(v) for k, v in tags.items()),
         'Uneindeutige Audio-Metadaten')
    from music_orphan_apply40 import stream_info
    job['evidence'].append(dict(original=original, copy=record['hash'], path=path.name, old=proof['tags'],
                                changes=fixes, stream40=stream_info(proof), pcm=proof['pcm'], source40=rel))


def canonical_copy(path, job, old, ms, target, release_title):
    from music_repair43 import _edit
    from music_tags45 import prepare_bytes, verify_prepared
    need(path.suffix == '.mp3' and path.lstat().st_size <= 64 * 1024**2, 'Keine passende MP3-Arbeitskopie')
    with _edit(path, job, music22.DOWNLOADS.resolve(strict=True)) as out:
        data, edits = prepare_bytes(out.read(), old, ms, target, release_title)
        need(edits, 'Kein eindeutiger Editionsnachweis')
        out.seek(0)
        need(out.write(data) == len(data), 'Unvollständige Arbeitskopie')
        out.truncate()
    return verify_prepared(path, edits), edits


def _choose(api, cfg, job, directory, repairs, hint=None):
    from music_repair43 import _position, IDS
    from music_orphan_apply40 import identify, stream_info
    remote = PurePosixPath(cfg['stage']) / job['work']
    params = {'artistId': positive(hint['artistId'])} if hint else {}
    proposed = api.get('manualimport', folder=str(remote), filterExistingFiles='true', replaceExistingFiles='false', **params)
    need(isinstance(proposed, list) and len(proposed) == len(job['evidence']), 'Unvollständige Lidarr-Vorschau')
    first = proposed[0]
    ref = dict(artistId=positive((first.get('artist') or {}).get('id')),
               albumId=positive((first.get('album') or {}).get('id')))
    album, release, tracks, _ = api.album(ref)
    if hint:
        need(ref['artistId'] == hint['artistId'] and ref['albumId'] == hint['albumId']
             and album.get('foreignAlbumId') == hint['group'] and release['id'] == hint['release']
             and release.get('foreignReleaseId') == hint['mbrelease'], 'Vorgemerkte Ausgabe nicht bestätigt')
    artist = api.get('artist/' + str(ref['artistId']))
    seen = set()
    choices = []
    for proof in job['evidence']:
        path = directory / proof['path']
        matches = [r for r in proposed if r.get('path') == str(remote / path.name)]
        need(len(matches) == 1, 'Uneindeutige Arbeitskopie in der Vorschau')
        hit = matches[0]
        need(hit.get('size') == job['prep']['files'][path.name]['stamp'][2]
             and (hit.get('artist') or {}).get('id') == ref['artistId']
             and (hit.get('album') or {}).get('id') == ref['albumId']
             and hit.get('albumReleaseId') == release['id'] and len(hit.get('tracks') or []) == 1,
             'Keine eindeutige aktive Ausgabe')
        tid = positive(hit['tracks'][0].get('id'))
        matches = [t for t in tracks if t['id'] == tid]
        need(len(matches) == 1 and tid not in seen, 'Trackposition doppelt oder fremd')
        t = matches[0]
        seen.add(tid)
        need(t.get('hasFile') is False and not t.get('trackFileId'), 'Titel bereits belegt')
        target = dict(ref, track=tid, number=t['trackNumber'], disc=t['mediumNumber'],
                      status=release.get('status'), file=t.get('trackFileId'), path=None,
                      recording=t['foreignRecordingId'], mbtrack=t['foreignTrackId'],
                      mbrelease=release['foreignReleaseId'], release=release['id'],
                      artist=artist['artistName'], album=album['title'], title=t['title'], ms=t['duration'])
        old = tags = proof['old']
        if proof['changes'].get('wav_legacy53'):
            need(old.get('musicbrainz_trackid') == target['recording'], 'WAV-Aufnahme passt nicht zum Ziel')
        full_ids = all(old.get(tag) and old[tag] == target[key] for tag, key in IDS.items())
        need(full_ids or (len(proposed) == len(tracks) and len(album.get('releases', [])) == 1),
             'Teilalbum oder mehrere Ausgaben ohne drei eindeutige MusicBrainz-Kennungen')
        ms = round(1000 * proof['stream40'][4] / proof['stream40'][1])
        tolerance = min(2000, cfg['tolerance_ms'])
        if not compatible(old, ms, target, tolerance):
            need(repairs and cfg['tags'] and full_ids, 'Titel, Ausgabe oder Laufzeit abweichend')
            after, edits = canonical_copy(path, job, old, ms, target, release.get('title', ''))
            need(stream_info(after) == proof['stream40'], 'Tonspur bei Metadatenreparatur verändert')
            proof['changes']['edition45'] = edits
            proof['copy'] = job['prep']['files'][path.name]['hash']
            tags = after['tags']
        need(compatible(tags, ms, target, tolerance), 'Trackdaten widersprüchlich')
        proof.update(track=tid, recording40=target['recording'])
        choices.append(dict(path=proof['source40'], target=target, tags=old))
    job['row'].update(ref)
    current = identify(api, cfg, choices[0]['target'], choices)
    need(all(_position(item['tags'], item['target'], current) for item in choices),
         'Tracknummer oder Ausgabe unbestätigt')
    return choices, current


def _submit(db, ctx, api, p, item, now=None):
    from music_orphan_apply40 import identify, preview
    cfg = db.config
    key = item['job']
    if now is None:
        now = int(time.time())
    files = _checkpoint(db, ctx, api, p, item)
    need(not db.job(key), 'Paket wurde bereits bearbeitet')
    token = secrets.token_hex(16)
    job = dict(id=key, config=digest(cfg), work=token, evidence=[], trial=False,
               monitor45=_state_key(p), monitor_generation=db.get(KEY)['generation'],
               row=dict(title=p['name'] + ' · ' + Path(item['rel']).name,
                        downloadClient='NVMe', downloadId=key))
    directory = mounted(music22.STAGE) / token
    directory.mkdir(mode=0o750)
    begin_work(job, directory)
    assessment = pipeline.Watch(db, api, ctx, p, job, files, now,
                                lambda: _checkpoint(db, ctx, api, p, item))
    try:
        repairs = policy(db)['repairs'] and pipeline.allowed(db, 'repair')
        for rel, signature in sorted(files.items()):
            music22.require_window(ctx)
            _copy(job, directory, rel, signature, repairs)
        choices, current = assessment.choose(directory, repairs and pipeline.allowed(db, 'rename'))
        job['prior40'] = current[0]
        plan, body = preview(api, cfg, job, choices, current)
        again = identify(api, cfg, choices[0]['target'], choices)
        need(current[0] == again[0] and (plan, body) == preview(api, cfg, job, choices, again),
             'Lidarr-Vorschau zwischenzeitlich geändert')
        for proof in job['evidence']:
            path = directory / proof['path']
            need(stamp(path.lstat()) == job['prep']['files'][path.name]['stamp']
                 and sha256_file(path) == proof['copy'], 'Arbeitskopie verändert')
        _checkpoint(db, ctx, api, p, item, job['row']['albumId'])
        need(pipeline.allowed(db, 'import'), 'Automatisches Importrecht fehlt oder Musikprofil geändert')
        import safety50
        safety50.library(db, ctx)
        music22.require_window(ctx)
        # Pin the complete source identity for an explicitly enabled, later
        # recovery run. The watcher itself never changes its intake files.
        job['recovery_source50'] = {'rel': item['rel'], 'source': item.get('source', ''), 'files': files}
        job.update(plan=plan, body=body, sent_at=int(time.time()))
        db.save(job, 'sending', 'Ordnerwächter übermittelt bestätigte Lücke')
        result = api.call('command', data=body)
        job['command'] = positive(result['id'])
        db.save(job, 'sent', 'Warte auf Zielbeleg und Tonvergleich')
    except Exception as exc:
        if job.get('sent_at'):
            db.save(job, 'uncertain', 'Antwort unklar, keine doppelte Übergabe')
        else:
            assessment.failure(exc)
        raise
    finally:
        if not job.get('sent_at'):
            cleanup_failed(job)
            if job.get('prep_error'):
                db.save(job, 'held', 'Zurückgebliebene Arbeitskopie prüfen')
        else:
            assessment.pending()


def verified(db, job):
    key = job['monitor45']
    s = db.get(key, {})
    if s.get('generation') != job['monitor_generation'] or s.get('last_verified') == job['id']:
        return
    for v in s['items'].values():
        if v.get('job') == job['id']:
            v.update(state='verified', reason='Tonspur und Zielbeleg bestätigt')
    s.update(last_verified=job['id'], verified=s.get('verified', 0) + 1)
    db.put(key, s)


def process_due(db, api, ctx, now):
    config = db.get(KEY)
    if (not config or not ctx['media_allowed']() or config['scope'] != _environment(db)
            or db.pending() or db.get('error') or db.get('imports25.run')):
        return False
    candidate = None
    held_due = None
    for p in config['profiles']:
        if not p['enabled'] or not p['auto']:
            continue
        s = _state(db, p)
        if s.get('error') or not s['at'] or not 0 <= now - s['at'] <= p['interval']:
            continue
        for item in s['items'].values():
            if item.get('next', 0) > now:
                continue
            if item['state'] != 'due':
                if item['state'] != 'held' or 'first' not in item or not item.get('job'):
                    continue
                if held_due is None:
                    held_due = pipeline.due_watch(db, now)
                if not held_due(item['job']):
                    continue
            # A busy client must not keep earlier packages at the head of
            # every tick and starve other profiles or newly arrived albums.
            priority = (item.get('next', 0), item['first'])
            if candidate is None or priority < candidate[0]:
                candidate = priority, p, s, item
    if candidate:
        _, p, s, item = candidate
        try:
            _submit(db, ctx, api, p, item, now)
            item.update(state='pending', reason='Zielprüfung steht aus')
        except Exception as exc:
            job = db.job(item['job'])
            reason = _message(exc)
            if job and job['status'] in music22.PENDING:
                item.update(state='pending', reason=job['reason'])
                ctx['notify']('music-check-' + job['id'], job['reason'], 'critical')
            elif not job and (isinstance(exc, Retry) or not ctx['media_allowed']()):
                item.update(next=now + p['interval'], reason=reason)
            elif not job and not isinstance(exc, Review) and item.get('attempts', 0) < len(db.config['retries']):
                attempt = item.get('attempts', 0)
                item.update(next=now + db.config['retries'][attempt], attempts=attempt + 1, reason=reason)
            else:
                item.update(state='held', reason=reason)
                # An exception at the first checkpoint cannot create an assessment.
                # Give that packet a bounded retry delay, too.
                if not job and pipeline.active(db):
                    assessment = db.get(pipeline.CASES+item['job']) or {}
                    if assessment.get('at') != now:
                        item['next'] = now + p['interval']
            s['reason'] = item['reason']
        db.put(_state_key(p), s)
        # A busy queue may defer many candidates. Do not starve other music
        # maintenance while no import has actually been sent.
        return item['state'] == 'pending' or not ctx['media_allowed']()
    return False
