"""Isolated Beets library, bounded uploads and one-track approval for mixed packages."""

import base64
import json
import re
import stat
import os
from pathlib import Path, PurePosixPath
import secrets
import shutil
import subprocess
import tempfile
import time

from music_activation53 import intake_formats
from music_audio import (
    AUDIO,
    Review,
    copy_checked,
    digest,
    edit_copy,
    norm,
    relative,
    mounted,
    sha256_file,
    verify_copy,
)
from music_lidarr import command, compare_audio, positive, upgrade


def beet(path, timeout=60):
    exe = shutil.which('beet')
    if not exe:
        raise Review('Beets nicht installiert. Image und Werkzeugprofil prüfen.')
    with tempfile.TemporaryDirectory(prefix='beets-') as home:
        env = {
            'HOME': home,
            'BEETSDIR': home,
            'LANG': 'C.UTF-8',
            'PATH': os.environ.get('PATH', '/usr/bin:/bin'),
            'OPENBLAS_NUM_THREADS': '1',
            'OMP_NUM_THREADS': '1',
        }

        # The installed CLI always uses its own empty library and configuration.
        def run(*args):
            result = subprocess.run(
                [exe, '-l', home + '/db', '-d', home, *args],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=timeout,
                env=env,
                cwd=home,
            )
            if result.returncode:
                raise Review('Beets konnte die unabhängige Kopie nicht einlesen')
            return result.stdout[:8192].decode(errors='replace').strip()

        version = run('version').splitlines()[0]
        run('import', '-A', '-C', '-W', '-P', '-q', '-s', str(path))
        title = run('list', '-f', '$artist · $album · $disc-$track · $title · $format · $bitrate')
        if not title:
            raise Review('Keine verwertbaren Beets-Metadaten')
        return dict(version=version, description=title[:1024])


def stage():
    from music22 import STAGE

    return mounted(STAGE)


def destination_parts(destination):
    if not isinstance(destination,str) or len(destination)>240:
        raise Review('Ungültiger Zielordner')
    if not destination:return ()
    parts=destination.split('/')
    if len(parts)>5 or any(not re.fullmatch(r'[\w-][\w .-]{0,59}',part) or part.endswith((' ','.')) for part in parts):
        raise Review('Bis zu fünf relative Ordnernamen ohne Punktsegmente angeben')
    return ('deliveries',*parts)


def destination_root(destination,create=False):
    root=stage()
    for part in destination_parts(destination):
        root=root/part
        if create: root.mkdir(mode=0o700,exist_ok=True)
        s=root.lstat()
        if not stat.S_ISDIR(s.st_mode) or s.st_mode & 0o077 or s.st_uid!=os.geteuid():
            raise Review('Ziel muss ein privater Unterordner im Arbeitsbereich sein')
    return root


def relative_entry(row):
    return Path(*destination_parts(row.get('destination','')),row['id'])


def create(db, name, limit, *, destination=''):
    from imports25_audio import allowed
    ext = Path(name).suffix.lower()
    if (ext not in AUDIO and ext[1:] not in intake_formats(db.config) and ext not in allowed(db)
            or not 1 <= limit <= min(db.config['max_mb'] * 1048576, 2**30)):
        raise Review('Ein freigegebenes Audioformat bis zum konfigurierten Limit wählen')
    if shutil.disk_usage(stage()).free < 2 * limit + 128 * 1048576:
        raise Review('Nicht genügend freier Speicher für unabhängige Kopien')
    pending = list(db.db.execute("SELECT k FROM meta WHERE k LIKE 'audio-entry:%' OR k LIKE 'trash23:%'"))
    if sum(db.get(k)['size'] for (k,) in pending) + limit > db.config['max_mb'] * 1048576:
        raise Review('Gesamtes Uploadlimit erreicht. Arbeitskopien zuerst entfernen.')
    if len(pending) >= 250:
        raise Review('Höchstens 250 offene Einzelprüfungen. Bestand zuerst bearbeiten.')
    key = secrets.token_hex(16)
    (destination_root(destination,create=True) / key).mkdir(mode=0o750)
    row=dict(id=key, ext=ext, size=limit, name=name, created=time.time(), bytes=0, status='upload')
    if destination:row['destination']=destination
    return row


def path_of(row):
    folder = destination_root(row.get('destination','')) / row['id']
    if folder.is_symlink() or not folder.is_dir():
        raise Review('Arbeitsverzeichnis geändert')
    return folder / ('source' + row['ext'])


def store(db, row):
    db.put('audio-entry:' + row['id'], row)
    return row


def add_chunk(db, row, p):
    if row['status'] != 'upload' or p.get('offset') != row['bytes']:
        raise Review('Uploadposition nicht mehr aktuell')
    data = base64.b64decode(p['chunk'], validate=True)
    if not 0 < len(data) <= 45000 or row['bytes'] + len(data) > row['size']:
        raise Review('Ungültiger Uploadabschnitt')
    path = path_of(row)
    flags = os.O_NOFOLLOW | os.O_WRONLY | os.O_APPEND | os.O_NONBLOCK
    if not row['bytes']:
        flags |= os.O_CREAT | os.O_EXCL
    fd = os.open(path, flags, 0o640)
    try:
        if (
            os.fstat(fd).st_nlink != 1
            or os.fstat(fd).st_size != row['bytes']
            or os.write(fd, data) != len(data)
        ):
            raise Review('Uploadziel nicht mehr eindeutig')
        os.fsync(fd)
    finally:
        os.close(fd)
    row['bytes'] += len(data)
    if row['bytes'] == row['size']:
        row['status'] = 'ready'
    return store(db, row)


def inspect(db, row):
    if row['status'] not in ('ready', 'inspected'):
        raise Review('Eingang ist noch nicht vollständig oder bereits übergeben')
    path = path_of(row)
    if path.is_symlink() or path.stat().st_nlink != 1 or path.stat().st_size != row['size']:
        raise Review('Arbeitskopie verändert')
    before = sha256_file(path)
    if row.get('hash') and before != row['hash']:
        raise Review('Kopie stimmt nicht mehr mit der Quelle überein')
    proof = verify_copy(path)
    from imports24 import options
    preferences = options(db)
    if proof.get('unchanged'):
        result=dict(version='FFmpeg',description=proof['codec']+' · unveränderte Arbeitskopie')
    elif preferences['inspect_beets']:
        result = beet(path, timeout=preferences['beet_timeout'])
    else:
        result = dict(version='Aus', description='Technische Audioprüfung ohne Beets')
    from care23_media import identifiers
    refs=identifiers(path)
    if refs:
        result['refs']=refs
    if sha256_file(path) != before:
        raise Review('Metadatenprüfung hat die Quelle verändert')
    row.update(status='inspected', proof=proof, beets=result, hash=before)
    if row.get('auto24'):
        row['inspected24']=int(time.time())
    return store(db, row)


def candidates(api, row, p):
    profile = {'artistId': positive(p['artist']), 'albumId': positive(p['album'])}
    album, release, tracks, files = api.album(profile)
    tag = row['proof']['tags']
    matches = []
    for track in tracks:
        score = 0
        if tag['musicbrainz_trackid'] and tag['musicbrainz_trackid'] == track.get('foreignRecordingId'):
            score += 40
        if tag['musicbrainz_albumid'] and tag['musicbrainz_albumid'] == release.get('foreignReleaseId'):
            score += 20
        if norm(tag['title']) == norm(track['title']):
            score += 20
        if abs(row['proof']['samples'] / row['proof']['rate'] * 1000 - track['duration']) <= 2000:
            score += 10
        if tag['tracknumber'].split('/')[0] == track['trackNumber']:
            score += 10
        matches.append(
            dict(
                track=track['id'],
                title=track['title'],
                disc=track['mediumNumber'],
                position=track['trackNumber'],
                seconds=round(track['duration'] / 1000),
                exists=bool(track.get('hasFile')),
                score=score,
            )
        )
    return dict(
        artist=profile['artistId'],
        album=profile['albumId'],
        title=album['title'],
        release=release['foreignReleaseId'],
        entries=sorted(matches, key=lambda t: -t['score']),
    )


def library_target(db, api, row, artist, tags):
    """Only hand a corrected, independently identified copy to a separate existing artist root."""
    from music22 import LIBRARY
    from music_audio import opened
    from music_batch import verify_row

    task = row.get('batch') or {}
    original = db.get('audio-entry:' + row.get('parent', ''))
    if (
        task.get('source') != 'library'
        or not original
        or original.get('derived') != row['id']
        or original.get('batch') != task
        or original['proof']['pcm'] != row['proof']['pcm']
    ):
        raise Review('Nur korrigierte Kopien aus „Ohne Zuordnung“ sind für eine Neuzuordnung geeignet')
    verify_row(db, api, api.ctx, original)
    file = task['file']
    primary = original['proof']['tags']
    if not any(
        primary.get(k) == tags[k] for k in ('musicbrainz_trackid', 'musicbrainz_releasetrackid')
    ) or any(row['proof']['tags'].get(k) != tags[k] for k in tags if k.startswith('musicbrainz_')):
        raise Review('Ursprüngliche Aufnahme und korrigierte Ausgabe sind nicht durch MusicBrainz belegt')
    root = db.config['library']
    dest = artist.get('path')
    artist_path = relative(dest, root)
    original_path = relative(file['path'], root)
    if PurePosixPath(file['path'].casefold()).is_relative_to(dest.casefold()):
        raise Review('Original liegt im Zielordner des Künstlers. Kein sicher getrennter Import möglich.')
    # Compare every source ancestor by device/inode to detect mount aliases.
    with opened(LIBRARY, artist_path, directory=True) as fd:
        st = os.fstat(fd)
        identity = (st.st_dev, st.st_ino)
    for folder in original_path.parents:
        if not folder.parts:
            continue
        with opened(LIBRARY, folder, directory=True) as fd:
            st = os.fstat(fd)
            if identity == (st.st_dev, st.st_ino):
                raise Review('Ziel und Quelle verwenden denselben Ordner')
    return dict(
        directory=dest, identity=identity, source=file['path'], stamp=file['stamp'], id=file['file_id']
    )


def check_library_receipt(cfg, job):
    from music22 import LIBRARY
    from music_audio import opened, stamp

    target = job.get('plan', {}).get('reimport')
    if not target:
        return
    with opened(LIBRARY, relative(target['source'], cfg['library'])) as fd:
        if stamp(os.fstat(fd)) != target['stamp']:
            raise Review('Original seit Übergabe verändert')
    with opened(LIBRARY, relative(target['directory'], cfg['library']), directory=True) as fd:
        st = os.fstat(fd)
        if [st.st_dev, st.st_ino] != list(target['identity']):
            raise Review('Zielordner geändert')
    for track, item in job['receipt'].items():
        relative(item['path'], target['directory'])
        if item['id'] == target['id']:
            raise Review('Die ursprüngliche Datei wurde neu verwendet')
        with opened(LIBRARY, relative(item['path'], cfg['library'])) as fd:
            st = os.fstat(fd)
            if [st.st_dev, st.st_ino] == target['stamp'][:2] or st.st_size <= 0:
                raise Review('Neue Trackdatei nicht unabhängig vom Original')
        expected = next(e['pcm'] for e in job['evidence'] if str(e['track']) == track)
        state = stamp(st)
        cached = job.get('receipt_check', {})
        if cached.get('stamp') != state:
            rel = relative(item['path'], cfg['library'])
            tmp = stage() / ('target-' + secrets.token_hex(16) + rel.suffix)
            sha = copy_checked(LIBRARY, rel, tmp, state)
            try:
                cached = {'stamp': state, 'pcm': verify_copy(tmp)['pcm']}
                job['receipt_check'] = cached
            finally:
                if not tmp.is_symlink() and tmp.stat().st_nlink == 1 and sha256_file(tmp) == sha:
                    tmp.unlink()
        if cached.get('pcm') != expected:
            raise Review('Toninhalt am Ziel stimmt nicht mit der freigegebenen Kopie überein')


def propose(db, api, row, p):
    cfg = db.config
    source = path_of(row)
    if source.is_symlink() or source.stat().st_nlink != 1 or sha256_file(source) != row['hash']:
        raise Review('Arbeitskopie verändert')
    ref = {'artistId': positive(p['artist']), 'albumId': positive(p['album'])}
    album, release, tracks, files = api.album(ref)
    artist = api.get('artist/' + str(ref['artistId']))
    if artist['id'] != ref['artistId'] or set(artist.get('tags', [])) & set(cfg['protected_tags']):
        raise Review('Künstler geschützt oder geändert')
    track = next((t for t in tracks if t['id'] == positive(p['track'])), None)
    if not track or track.get('trackFileId') or track.get('hasFile'):
        raise Review('Nur tatsächliche Lücken in dieser Ausgabe belegen')
    path = str(PurePosixPath(cfg['stage']) / relative_entry(row) / source.name)
    preview = api.get(
        'manualimport',
        folder=str(PurePosixPath(path).parent),
        artistId=artist['id'],
        filterExistingFiles='true',
        replaceExistingFiles='false',
    )
    matching = [t for t in preview if t['path'] == path and t.get('size') == row['size']]
    from imports23 import filter_reason, partial_allowed

    if (cfg.get('imports24',{}).get('recalculate') and len(matching)==1
            and row.get('source') in ('download','recovery','manual','upload','reassign','tagroot')):
        item = matching[0]
        if (item.get('rejections') or (item.get('artist') or {}).get('id')!=artist['id']
                or (item.get('album') or {}).get('id')!=album['id']
                or item.get('albumReleaseId')!=release['id']
                or [t['id'] for t in item.get('tracks') or []]!=[track['id']]):
            from imports24_matching import remap

            matching = [remap(api,item,artist['id'],album['id'],release['id'])]
    from imports25_resolution import soft_match,prevent_duplicate,single_track
    if len(matching) != 1 or (
        matching[0].get('rejections') and not partial_allowed(db, row, matching[0], track, release)
        and not soft_match(db,row,matching[0],track,release)
    ):
        raise Review('Lidarr kann die gewählte Datei nicht ohne Einwände importieren')
    choice = matching[0]
    if (
        (choice.get('artist') or {}).get('id') != artist['id']
        or (choice.get('album') or {}).get('id') != album['id']
        or choice.get('albumReleaseId') != release['id']
        or [t['id'] for t in choice.get('tracks', [])] != [track['id']]
    ):
        raise Review('Lidarr meldet eine andere Albumfassung oder Trackposition')
    quality = api.get('qualityprofile/' + str(positive(artist['qualityProfileId'])))
    upgrade(quality, None, choice['quality'])
    if source.suffix.lower() == '.mp3':
        from music_bitrate54 import quality_name
        quality_name(source)
    from imports25_audio import allowed
    if (row['ext'][1:] not in intake_formats(cfg) and row['ext'] not in allowed(db)) or any(
        norm(term) in norm(row['name'] + ' ' + track['title']) for term in cfg['exclude']
    ):
        raise Review('Datei entspricht einem Ausschlussfilter')
    problem = filter_reason(cfg, artist, album, [row['name'], track['title']], len(tracks))
    if problem:
        raise Review(problem)
    tags = {
        'title': track['title'],
        'artist': artist['artistName'],
        'albumartist': artist['artistName'],
        'album': album['title'],
        'discnumber': str(track['mediumNumber']),
        'tracknumber': track['trackNumber'],
        'musicbrainz_trackid': track['foreignRecordingId'],
        'musicbrainz_albumid': release['foreignReleaseId'],
        'musicbrainz_releasetrackid': track['foreignTrackId'],
    }
    if not all(tags.values()):
        raise Review('In der gewählten Ausgabe fehlen Pflichtangaben')
    prevent_duplicate(db,api,row,track,artist)
    action = dict(
        file=source.name,
        track=track['id'],
        duration=track['duration'],
        tags=tags,
        old_id=None,
        quality=choice['quality'],
        releaseGroup=choice.get('releaseGroup', ''),
        indexerFlags=0,
    )
    # Missing tags may be filled after an explicit preview, contradicting tags never silently replaced.
    current = row['proof']['tags']
    if (not current['title'] or not current['artist']) and not (
        cfg.get('imports24',{}).get('expanded') and current.get('artist')
        and single_track(row,album,release,tracks)):
        raise Review('Titel und Künstler der Aufnahme müssen belegt sein')
    verified = dict(row['proof'], tags={k: current.get(k) or v for k, v in tags.items()})
    compare_audio(action, verified, cfg)
    plan = dict(
        album=album['title'],
        artist=artist['artistName'],
        release=release['id'],
        mbid=release['foreignReleaseId'],
        actions=[action],
        issues=[],
        incoming=[row['name']],
        missing=[],
        tracks=[],
    )
    if row.get('source') == 'library':
        plan['reimport'] = library_target(db, api, row, artist, tags)
    plan['revision'] = digest([row['id'], cfg, ref, quality, plan, row['hash']])
    if 'artwork' in row:
        plan['revision'] = digest([plan['revision'], row['artwork']])
    return plan


def submit(db, api, ctx, row, p, *, automatic=False):
    from music22 import require_window
    from music_batch import automatic_allowed

    cfg = db.config
    if automatic and (not db.get('auto') or not automatic_allowed(db)):
        raise Review('Automatische Übernahme nicht freigegeben')
    if (
        not cfg['enabled']
        or not cfg['sole_owner']
        or not cfg['gate_confirmed']
        or db.pending()
        or db.get('tested') != digest(cfg)
        or not p.get('revision')
        or row.get('preview') != p['revision']
    ):
        raise Review('Erfolgreicher Testimport und aktuelle Vorschau erforderlich')
    if row.get('derived'):
        raise Review('Bearbeitete Fassung auswählen')
    if row.get('batch'):
        from music_batch import validate

        validate(db, api, ctx, row['batch'])
    if row.get('source') == 'library' and p.get('reimport') is not True:
        raise Review('Getrennte Neuzuordnung ausdrücklich bestätigen')
    from music_recovery import album_open

    album_open(db, p['album'])
    plan = propose(db, api, row, p)
    if plan['revision'] != p['revision']:
        raise Review('Vorschau verändert')
    if db.job(digest(['beets', row['id']])):
        raise Review('Einzelimport bereits vorgemerkt')
    source = path_of(row)
    key = secrets.token_hex(16)
    dest = stage() / key
    dest.mkdir(mode=0o750)
    work = dest / source.name
    try:
        if copy_checked(stage(), relative_entry(row) / source.name, work) != row['hash']:
            raise Review('Originaldatei verändert')
        checked = row['proof']
        if row['ext'] == '.wav':
            from music_batch43 import policy
            from music_pipeline46 import allowed
            from music_repair43 import repair_legacy_wave

            repaired = repair_legacy_wave(
                work, row['hash'], plan['actions'][0]['tags']['musicbrainz_trackid'],
                enabled=policy(db)['repairs'] and allowed(db, 'repair'),
            )
            if repaired:
                before, checked = repaired
                if any(before.get(k) != row['proof'].get(k)
                       for k in ('pcm', 'rate', 'channels', 'samples', 'tags', 'unchanged')):
                    raise Review('WAV-Vorschau veraltet, bitte erneut prüfen')
        import music_sources22

        report = {}
        external = music_sources22.prepare(db, ctx, report, plan)
        from music_evidence22 import confirm_artwork

        selected = external.setdefault(str(p['track']), {})
        confirm_artwork(db, ctx, row, plan, selected)
        import discovery25_beets

        changes = edit_copy(
            work,
            plan['actions'][0],
            cfg,
            checked,
            dest,
            Path(),
            {},
            external=external.get(str(p['track'])),
            writer=discovery25_beets.select(db, plan['mbid'], row['hash']),
        )
        if checked is not row['proof']:
            changes['wav_legacy53'] = 1
        api.check_idle()
        require_window(ctx)
        if propose(db, api, row, p)['revision'] != plan['revision']:
            raise Review('Ziel vor Übergabe verändert')
        ref = dict(
            albumId=p['album'],
            artistId=p['artist'],
            title=row['name'],
            downloadClient='Beets',
            downloadId=row['id'],
        )
        body = command(ref, plan, [str(PurePosixPath(cfg['stage']) / key / work.name)])
        job = dict(
            id=digest(['beets', row['id']]),
            **report,
            config=digest(cfg),
            row=ref,
            plan=plan,
            body=body,
            sent_at=int(time.time()),
            trial=False,
            work=key,
            evidence=[
                dict(
                    track=p['track'],
                    old=row['proof']['tags'],
                    changes=changes,
                    copy=sha256_file(work),
                    path=work.name,
                    pcm=row['proof']['pcm'],
                )
            ],
        )
        require_window(ctx)
        if row.get('batch'):
            validate(db, api, ctx, row['batch'])
        require_window(ctx)
        import safety50
        safety50.library(db, ctx)
        if work.is_symlink() or work.stat().st_nlink != 1 or sha256_file(work) != job['evidence'][0]['copy']:
            raise Review('Kopie vor Übergabe verändert')
        if automatic and (not db.get('auto') or not automatic_allowed(db)):
            raise Review('Automatische Übernahme nicht freigegeben')
    except Exception:
        if dest.is_dir() and not dest.is_symlink():
            for created in [work, work.with_suffix('.new.flac')]:
                if created.is_file() and not created.is_symlink() and created.stat().st_nlink == 1:
                    created.unlink()
            if not any(dest.iterdir()):
                dest.rmdir()
        raise
    task = row.get('batch') or {}
    profile = db.get('inputs', {}).get(task.get('channel'), {})
    if task.get('source') == 'download' and profile.get('kind') == 'takeout':
        job['takeout23'] = dict(channel=task['channel'], revision=task['revision'])
    if plan.get('reimport') and p.get('rescan') is True:
        job['rescan23'] = True
    db.save(job, 'sending', 'Bestätigter Einzelimport aus Beets')
    row.update(status='sent', job=job['id'])
    store(db, row)
    result = api.call('command', data=body)
    job['command'] = positive(result['id'])
    db.save(job, 'sent', 'Warte auf Auftrag, Historie und Trackdatei')
    return {'id': job['id'], 'status': 'sent'}


def handle(db, api, ctx, action, p):
    from music22 import DOWNLOADS, LIBRARY, require_window

    if not db.config['enabled']:
        raise Review('Musikprofil aktivieren')
    import music_trash23
    if action in ('trash','recover','purge_trash'):
        return music_trash23.handle(db,action,p)
    if action == 'list':
        items = []
        busy = db.pending()
        batch = json.dumps(db.get('batch', []))
        removed = {key for (key,) in db.db.execute("SELECT k FROM meta WHERE k LIKE 'trash23:%'")}
        for (k,) in db.db.execute("SELECT k FROM meta WHERE k LIKE 'audio-entry:%' LIMIT 250"):
            item = db.get(k)
            if (music_trash23.eligible(item) and not busy and item['id'] not in batch
                    and music_trash23.TRASH + item['id'] not in removed):
                item['trash_id']=digest(item)
            elif item.get('status')=='inspected' and not any(item.get(k) for k in ('derived','batch','parent')):
                item['protected_trash73']=True
            item['editable'] = bool(item.get('batch')) or item.get('source') != 'library'
            items.append(
                {
                    key: item.get(key)
                    for key in (
                        'id',
                        'name',
                        'size',
                        'bytes',
                        'created',
                        'status',
                        'source',
                        'parent',
                        'derived',
                        'editable',
                        'auto_reason',
                        'trash_id',
                        'protected_trash73',
                    )
                }
            )
        return {'entries': sorted(items, key=lambda i: -i['created']), 'trash':music_trash23.listing(db)}
    if action == 'start':
        name = p['name']
        if (
            not isinstance(name, str)
            or len(name) > 240
            or not name.isprintable()
            or '/' in name
            or '\\' in name
        ):
            raise Review('Ungültiger Dateiname')
        return store(db, create(db, name, positive(p['size'])))
    if action == 'take':
        require_window(ctx)
        cfg = db.config
        library = p.get('source') == 'library'
        root = LIBRARY if library else DOWNLOADS
        rel = relative(p['path'], cfg['library'] if library else cfg['inbox'])
        if PurePosixPath(p['path']).is_relative_to(cfg['stage']):
            raise Review('Keine zweite Arbeitskopie als Quelle zulässig')
        import music_batch

        return music_batch.manual(db, api, ctx, p, root, rel)
    ident = p.get('id')
    if not isinstance(ident, str) or len(ident) != 32:
        raise Review('Ungültige Eingangskennung')
    row = db.get('audio-entry:' + ident)
    if not row:
        raise Review('Unbekannter Eingang')
    if action == 'chunk':
        return add_chunk(db, row, p)
    if action == 'inspect':
        return inspect(db, row)
    if action == 'discard':
        if row.get('derived') or (row.get('parent') and row['status'] != 'sent'):
            raise Review('Zuerst die Korrektur zurücknehmen')
        if row.get('status') == 'inspected' and not row.get('batch'):
            raise Review('Geprüfte Einzelkopien nur über den Papierkorb entfernen')
        path = path_of(row)
        if path.exists():
            if path.is_symlink() or path.stat().st_nlink != 1 or path.stat().st_size != row['bytes']:
                raise Review('Arbeitskopie geändert')
            if row.get('hash') and sha256_file(path) != row['hash']:
                raise Review('Inhalt der Arbeitskopie geändert')
            path.unlink()
        path.parent.rmdir()
        if row.get('parent'):
            parent = db.get('audio-entry:' + row['parent'])
            if parent:
                parent.pop('derived', None)
                store(db, parent)
        db.db.execute('DELETE FROM meta WHERE k=?', ('audio-entry:' + ident,))
        return {'ok': True}
    if row['status'] != 'inspected':
        raise Review('Zuerst die Datei vollständig prüfen')
    require_window(ctx)
    if action == 'candidates':
        return candidates(api, row, p)
    if action == 'suggest':
        import music_batch

        local = music_batch.verify_row(db, api, ctx, row)
        comparison = candidates(api, row, p)
        tags = row['proof']['tags']
        events = [
            dict(status=str(e.get('eventType', ''))[:60])
            for e in api.pages('history', albumId=p['album'])
            if e.get('albumId') == p['album'] and e.get('artistId') == p['artist']
        ]
        choices = [
            dict(
                id=str(c['track']),
                title=c['title'],
                disc=c['disc'],
                number=c['position'],
                duration=c['seconds'],
                score=c['score'],
            )
            for c in comparison['entries'][:25]
        ]
        if not choices or not tags.get('title') or comparison['entries'][0]['score'] < 20:
            from music_routes52 import staged
            result = staged(db, api, ctx, row, local, explicit=True)
            if result:
                hint = result['identity']
                score = hint.get('confidence')
                return dict(ok=hint['status'] != 'error', reason=result['description'],
                            confidence=score / 100 if type(score) in (int, float) else None,
                            mode='review', recognition52=result)
        if not choices:
            raise Review('Keine Kandidaten für diesen Titel vorhanden')
        from ai22 import service_ai
        return service_ai(
            ctx, 'music.match',
            dict(
                artist=tags.get('artist', ''),
                album=tags.get('album', ''),
                title=tags.get('title', ''),
                number=tags.get('tracknumber', ''),
                duration=round(row['proof']['samples'] / row['proof']['rate'], 2),
                evidence=events[:12],
                count=len(events),
                candidates=choices,
            ),
        )
    if action == 'preview':
        from music_evidence22 import artwork_preview

        if row.get('batch'):
            import music_batch

            music_batch.validate(db, api, ctx, row['batch'])
        row.pop('artwork', None)
        preview = propose(db, api, row, p)
        art = artwork_preview(db, ctx, row, preview)
        row['artwork'] = {k: v for k, v in art.items() if k != 'thumbnail'}
        preview['revision'] = digest([preview['revision'], row['artwork']])
        preview['artwork'] = art
        row['preview'] = preview['revision']
        store(db, row)
        return preview
    if action == 'submit':
        import music_batch

        return music_batch.submit(db, ctx, row, p)
    raise Review('Unbekannte Metadatenaktion')
