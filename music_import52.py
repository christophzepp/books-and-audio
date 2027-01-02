"""Guarded copy of one independently confirmed archive track into an empty slot."""
from collections import Counter
import contextlib
import os
import re
import subprocess
import secrets
import time
from pathlib import Path, PurePosixPath

import mutagen
import library47_services
import media48
import music22
import music_copy52
import music_orphan_apply40 as imports
import music_pipeline46 as pipeline
import safety50
from music_archive44 import _source_name
from music_recognition52 import normalize
from music_lidarr import command, positive, upgrade
from music_audio import Review, copy_checked, digest, mounted, opened, relative, sha256_file, stamp
from music_activation53 import copy_id72, copy_receipt, index_state72
from music_orphans40 import need
from music_recovery import album_open, begin_work, remember, cleanup_failed


def _quality(path, definitions):
    if path.suffix == '.mp3':
        from music_bitrate54 import quality_name
        name = quality_name(path)
    else:
        audio = mutagen.File(path, easy=True)
        kb = round(getattr(audio.info, 'bitrate', 0) / 1000)
        if path.suffix == '.wav':
            name = 'WAV'
        elif path.suffix == '.flac':
            name = 'FLAC 24bit' if audio.info.bits_per_sample == 24 else 'FLAC'
        elif path.suffix == '.wma' and kb >= 128:
            name = 'WMA'
        elif path.suffix == '.m4a' and audio.info.codec == 'alac':
            name = 'ALAC'
        elif path.suffix == '.m4a' and audio.info.codec.startswith('mp4a') and kb >= 124:
            if kb < 180:
                from music_audio import tool
                sizes = subprocess.check_output(
                    [tool('ffprobe'), '-v', 'error', '-protocol_whitelist', 'file', '-f', 'mov',
                     '-select_streams', 'a:0', '-read_intervals', '%+#256', '-show_entries',
                     'packet=size', '-of', 'csv=p=0', str(path)],
                    stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
                need(len(set(sizes.splitlines())) >= 20, 'Variable AAC-Datenrate nicht belegt')
            name = 'AAC-VBR' if kb < 180 else 'AAC-' + str(min((192,256,320), key=lambda x: abs(x-kb)))
        else:
            raise Review('Format oder Qualität prüfen')
    available = [d['quality'] for d in definitions if d['quality']['name'] == name]
    need(len(available) == 1 and positive(available[0]['id']), 'Qualitätsdefinition fehlt')
    return dict(quality=available[0], revision=dict(version=1,real=0,isRepack=False))


def position(z, tracks=None):
    """Use the verified absolute ordinal for side labels, never guess from letters."""
    label = str(z['pos'])
    if re.fullmatch('0*[1-9][0-9]{0,3}', label):
        return str(int(label))
    need(re.fullmatch('[A-Za-z]{1,2}[0-9]{0,3}', label)
         and type(z.get('num')) is int and 0 < z['num'] <= 9999, 'Ungültige Seitenposition')
    if tracks is not None:
        ids = [t['id'] for t in tracks if t.get('absoluteTrackNumber') == z['num']]
        need(ids == [z['tid']], 'Absolute Reihenfolge der Ausgabe nicht eindeutig')
    return str(z['num'])


def _slot(ctx, db, api, ref, z, *, intake=None):
    music22.require_window(ctx)
    cfg = db.config
    need(cfg['enabled'] and cfg['sole_owner'] and cfg['gate_confirmed'] and cfg['tags']
         and not db.pending() and not db.get('imports25.run') and pipeline.allowed(db,'import')
         and pipeline.allowed(db,'rename'), 'Import oder Zuordnung gesperrt')
    safety50.library(db, ctx)
    album_open(db, z['aid'])
    api.check_idle()
    if intake is None:
        need(all(type(v.get('albumId')) is int and v['albumId'] > 0 and v['albumId'] != z['aid']
                 for v in api.queue()), 'Album ist reserviert')
    else:
        intake.check(db, api, ctx, z)
    artist = api.get('artist/' + str(positive(z['arid'])))
    relative(artist['path'],cfg['library'])
    need(artist['id'] == z['arid'] and artist['foreignArtistId'] == z['artid']
         and not set(artist.get('tags', [])).intersection(cfg['protected_tags']), 'Künstler geändert oder geschützt')
    info = api.album(ref)
    album, rel, tracks, files = info
    taken = imports.assignments(info)
    need(len(files) == len({v[0] for v in taken.values()}) and album['foreignAlbumId'] == z['gid']
         and rel['id'] == z['rid'] and rel['foreignReleaseId'] == z['rel']
         and rel['status'].casefold() == 'official', 'Ausgabe oder Belegung prüfen')
    selection = [t for t in tracks if t['id'] == z['tid']]
    need(len(selection) == 1 and not any(t.get('trackFileId') and t.get('foreignRecordingId') == z['rec']
                                         for t in tracks), 'Aufnahme bereits vorhanden')
    track = selection[0]
    position(z, tracks)
    need(not track.get('trackFileId') and not track.get('hasFile') and track['foreignRecordingId'] == z['rec']
         and track['foreignTrackId'] == z['ft'] and track['title'] == z['title']
         and str(track['trackNumber']) == str(z['pos']) and track['mediumNumber'] == z['disc']
         and track['duration'] == z['ms'] and album['title'] == z['album']
         and artist['artistName'] == z['artist'], 'Belegung oder Titel geändert')
    from imports23 import filter_reason
    # Apply the current policy to the actual destination, also after a redirect.
    for label in dict.fromkeys((album['title'], rel.get('title'), z.get('edition'))):
        if label:
            reason = filter_reason(cfg, artist, dict(album, title=label), [track['title']], len(tracks))
            if reason:
                raise Review(reason)
    return taken, artist['qualityProfileId'], album.get('anyReleaseOk')


def _resume_preview(ctx, db, api, saved, entry, z):
    """Revalidate only a stale archive receipt. Never use a stale success as a new write grant."""
    need(saved.get('archive52') is True and music22.same_target71(db, saved.get('config')),
         'Früheres Zielprofil überprüfen. Keine erneute Übernahme.')
    issue = index_state72(db, saved, include_purged=True)
    if not issue:
        return dict(state='previously_verified', command=saved['command'])
    music22.require_window(ctx)
    safety50.library(db, ctx)
    ref = saved['row']
    album, release, tracks, files = api.album(ref)
    if issue != 'index_missing':
        return dict(state='held', reason='Medienindex widersprüchlich oder nicht lesbar. Keine Wiederholung.')
    try:
        proof, = saved['evidence']
        tid = positive(proof['track'])
        record = saved['receipt'][str(tid)]
        track, = (t for t in tracks if t['id'] == tid)
        path = relative(record['path'], db.config['library'])
        same = (saved['command'] and proof['original'] == entry['sha256']
                and saved['id'] == copy_id72('archive52', proof['original'], proof['recording40'],
                                              saved.get('previous72')) == saved['manifest40'] == ref['downloadId']
                and ref['albumId'] == album['id'] == z['aid'] and ref['artistId'] == album['artistId'] == z['arid']
                and saved['plan']['release'] == release['id'] == z['rid'] and tid == z['tid']
                and track['foreignRecordingId'] == proof['recording40'] == z['rec'])
        vacant = (track['hasFile'] is False and not track['trackFileId']
                  and not any(f['id'] == record['id'] or f['path'] == record['path'] for f in files)
                  and not any(t.get('trackFileId') and t.get('foreignRecordingId') == z['rec'] for t in tracks))
    except (ValueError, KeyError, TypeError, AttributeError):
        same = vacant = False
    if not same or not vacant:
        return dict(state='held', reason='Lidarr-Ziel belegt oder Zuordnung geändert. Auftrag einzeln prüfen.')
    # An unindexed file or a replaced symlink in the library must never be overwritten.
    music22.require_window(ctx)
    try:
        with opened(music22.LIBRARY, path):
            return dict(state='held', reason='Frühere Zieldatei noch vorhanden. Keine Wiederholung.')
    except FileNotFoundError:
        music22.mounted(music22.LIBRARY)
    except OSError:
        raise Review('Frühere Zieldatei nicht sicher prüfbar.') from None
    return dict(state='resume_required', command=saved['command'], track=tid,
                resume_proof=digest(['resume72', saved, entry, z, db.config, issue, track, release, files]),
                reason='Ziel fehlt. Nur diesen Titel mit --track, --resume-proof und --confirm neu übernehmen.')


def import_one(ctx, db, api, entry, match, *, confirm=False, accept_lower=False, previous=None,
               intake=None, resume_proof=None):
    """Call only from an operator holding the media lock. Nothing is deleted from the source."""
    need(type(confirm) is bool and type(accept_lower) is bool, 'Freigaben prüfen')
    need(match.get('state') == 'candidate' and entry['status']=='audio', 'Unbestätigte Zuordnung')
    cfg, z = db.config, match['target']
    path = _source_name(entry['path'])
    root = mounted(Path('/music-archive') if intake is None else music22.DOWNLOADS)
    from music_archive44 import _eligible, HASH, _source
    need(_eligible(entry, root.stat().st_dev, cfg['quiet']) and HASH.fullmatch(str(entry.get('sha256'))),
         'Vollständige Archivprüfung mit SHA-256 erforderlich')
    with _source(root, path, entry['stamp']):
        pass
    need(os.statvfs(root).f_flag & os.ST_RDONLY and entry['stamp'][-1] == 1 and
         entry['size'] <= cfg['max_mb']*1048576 and not entry.get('ambiguous'), 'Archivschutz prüfen')
    tags = entry.get('tags') or {}
    terms = [z['title'], z['album'], z.get('edition') or '', tags.get('title') or '',
             tags.get('album') or '', path.stem]
    need(not any(normalize(v) and any(normalize(v) in normalize(t) for t in terms)
                 for v in cfg['exclude']), 'Ausschlussfilter')
    if intake is not None:
        need(intake.source == digest([entry,z]) and not accept_lower and not previous,
             'Datei oder Ziel der Einzelübernahme geändert')
    base = copy_id72('archive52' if intake is None else 'queue60',entry['sha256'],z['rec'])
    pointer = 'music72.resume.' + base
    key = db.get(pointer, base) if intake is None else base
    saved = db.job(key)
    need(key == base or (saved and saved['id'] == key), 'Beleg der Wiederaufnahme fehlt')
    resume = None
    if saved and saved.get('status') == 'verified' and intake is None:
        preview = _resume_preview(ctx, db, api, saved, entry, z)
        if not resume_proof:
            return preview
        need(confirm and preview['state'] == 'resume_required' and preview['resume_proof'] == resume_proof,
             'Wiederaufnahme nicht mehr aktuell. Neue Vorschau erforderlich.')
        resume = key
        key = copy_id72('archive52', entry['sha256'], z['rec'], resume)
        need(not db.job(key), 'Diese Wiederaufnahme ist schon vorgemerkt')
    else:
        need(not saved and not resume_proof, 'Vorige Übertragung offen oder Wiederaufnahme nicht belegt')
    ref = dict(artistId=z['arid'], albumId=z['aid'], title=z['title'], downloadClient='Archiv', downloadId=key)
    def slot():
        if intake is None:
            return _slot(ctx, db, api, ref, z)
        return _slot(ctx, db, api, ref, z, intake=intake)

    prior, profile_id, switching = slot()
    token = secrets.token_hex(16)
    work = mounted(music22.STAGE) / token
    job = dict(id=key, config=digest(cfg), row=ref, work=token, evidence=[], prior40=prior, trial=False,
               archive52=True, archive_stamp=entry['stamp'], manifest40=key, backups=[])
    if resume:
        job['previous72'] = resume
    if intake is not None:
        job.pop('archive52')
        job['queue60'] = intake.parent
        ref['downloadClient'] = 'Einzelübernahme'
    work.mkdir(mode=0o750)
    begin_work(job, work)
    try:
        name = str(z['tid']) + path.suffix.lower()
        piece = work/name
        original = copy_checked(root, path, piece, entry['stamp'])
        remember(job, piece, original)
        need(original==entry['sha256'], 'Archivdatei geändert')
        from music_pool44 import _metadata
        with piece.open('rb') as handle:
            readback = _metadata(handle, piece.suffix)
        need(not readback['ambiguous'] and readback['tags'] == entry['tags'],
             'Archiv-Metadaten seit der Inventur verändert')
        tags = dict(title=z['title'],artist=z['tart'] or z['artist'],album=z['album'],albumartist=z['artist'],
                    tracknumber=position(z),discnumber=str(z['disc']),musicbrainz_trackid=z['rec'],
                    musicbrainz_albumid=z['rel'],musicbrainz_releasetrackid=z['ft'],
                    musicbrainz_albumartistid=z['artid'],musicbrainz_releasegroupid=z['gid'])
        before, after = music_copy52.prepare(piece, original, tags, verified_previous=previous)
        if intake is not None:
            need(after['pcm']==before['pcm']==entry['pcm'], 'Tonspur der Einzelübernahme abweichend')
        checksum = sha256_file(piece)
        remember(job,piece,checksum)
        ms = round(1000*before['samples']/before['rate'])
        need(before['rate']>=32000 and before['channels'] in (1,2) and
             abs(ms-z['ms'])<=min(6500,max(2400,.02*z['ms'])), 'Laufzeit oder Kanäle unklar')
        job['evidence'].append(dict(track=z['tid'],path=name,copy=checksum,original=original,
                                    stream40=imports.stream_info(after),source40=str(path),recording40=z['rec'],
                                    pcm=after['pcm'],old=before.get('tags',{})))
        quality = _quality(piece,api.get('qualitydefinition'))
        profile = api.get('qualityprofile/'+str(positive(profile_id)))
        try:
            upgrade(profile,None,quality)
        except Review:
            need(accept_lower is True and quality['quality']['name'].startswith(('MP3-', 'WAV','WMA','AAC-')),
                 'Qualität ist im Profil gesperrt')
        actions = [dict(track=z['tid'],file=name,duration=z['ms'],old_id=None,quality=quality,
                        releaseGroup='',indexerFlags=0)]
        plan = dict(release=z['rid'],mbid=z['rel'],group=z['gid'],actions=actions)
        body = command(ref, plan, [str(PurePosixPath(cfg['stage'])/token/name)])
        # Preserve the album's existing release policy. Only its active edition is targeted.
        need(isinstance(switching,bool), 'Ausgabenwahl unbekannt')
        body['files'][0]['disableReleaseSwitching'] = not switching
        need(body['importMode']=='copy' and body['replaceExistingFiles'] is False
             and 'downloadId' not in body['files'][0], 'Nur Kopie ohne Ersetzung')
        if not confirm:
            return dict(state='ready', track=z['tid'])
        need((prior,profile_id,switching)==slot()
             and stamp((root/path).stat()) == entry['stamp'] and piece.resolve()==piece
             and piece.stat().st_nlink==1 and sha256_file(piece)==checksum, 'Ziel oder Kopie geändert')
        music22.require_window(ctx)
        with _source(root, path, entry['stamp']):
            pass
        if resume:
            need(db.job(resume) == saved and _resume_preview(ctx, db, api, saved, entry, z) == preview,
                 'Nachweis für die Wiederaufnahme geändert')
            music22.require_window(ctx)
            # Keep the old job, receipt and work folder intact. Publish the retry
            # pointer and sending state atomically before issuing any command.
            need(not db.db.in_transaction, 'Freigabe erfordert einen abgeschlossenen Prüfstand')
            with db.db:
                db.db.execute('BEGIN IMMEDIATE')
                need(db.get(pointer, base) == resume and not db.job(key), 'Andere Wiederaufnahme vorgemerkt')
                claimed = dict(job,plan=plan,body=body,sent_at=int(time.time()),artist71=tags['artist'])
                db.save(claimed,'sending','Bestätigte Wiederaufnahme einer fehlenden Archivdatei')
                db.put(pointer, key)
            job = claimed
        else:
            job.update(plan=plan,body=body,sent_at=int(time.time()),artist71=tags['artist'])
            db.save(job,'sending','Geprüfte Archivkopie')
        job['command'] = positive(api.call('command',data=body)['id'])
        db.save(job,'sent','Warte auf Zielbeleg und Tonvergleich')
        until = time.monotonic()+120
        while not api.verify(job):
            need(time.monotonic()<until,'Zielbestätigung ausstehend')
            time.sleep(1)
        result = finalize71(api, ctx, job)
        db.save(job,'verified','Archivimport mit Tonvergleich bestätigt' if intake is None else 'Einzelimport mit Tonvergleich bestätigt')
        return result
    except Exception:
        if job.get('sent_at'):
            db.save(job,'uncertain','Archivübernahme erst nach Zielprüfung fortsetzen')
        raise
    finally:
        if not job.get('sent_at'):
            cleanup_failed(job)



def _copy_proof71(job, cfg):
    """Check durable preparation evidence before touching any media or recording success."""
    archive = job.get('archive52') is True
    method = 'archive52' if archive else 'queue60'
    need(archive != ('queue60' in job), 'Herkunft der Arbeitskopie unklar')
    try:
        proof, = job['evidence']
        action, = job['plan']['actions']
        sent, = job['body']['files']
        ref, tid = job['row'], positive(proof['track'])
        link = job['receipt'][str(tid)]
        from music_activation53 import copy_id72
        key = copy_id72(method, proof['original'], proof['recording40'], job.get('previous72'))
        name = proof['path']
        source = _source_name(proof['source40'])
        checks = (
            job['id'] == job['manifest40'] == ref['downloadId'] == key
            and all(isinstance(proof[k], str) and re.fullmatch('[0-9a-f]{64}', proof[k]) and proof[k] != '0'*64
                    for k in ('pcm', 'original', 'copy'))
            and len(proof['stream40']) == 5 and proof['stream40'][0] == proof['pcm']
            and all(type(i) is int and i > 0 for i in proof['stream40'][1:])
            and isinstance(proof['recording40'], str) and proof['recording40']
            and positive(job['command']) and positive(link['id']) and len(job['receipt']) == 1
            and tid == action['track'] and action['old_id'] is None
            and action['file'] == name == str(tid) + source.suffix.lower()
            and re.fullmatch('[0-9a-f]{32}', job['work'])
            and job['prep']['files'][name]['hash'] == proof['copy']
            and sent['trackIds'] == [tid] and sent['albumReleaseId'] == job['plan']['release']
            and sent['albumId'] == ref['albumId'] and sent['artistId'] == ref['artistId']
            and sent['path'] == str(PurePosixPath(cfg['stage']) / job['work'] / name)
            and type(sent['disableReleaseSwitching']) is bool and 'downloadId' not in sent
            and job['body']['replaceExistingFiles'] is False and job['body']['importMode'] == 'copy'
            and job['body']['name'] == 'ManualImport' and isinstance(job['prior40'], dict)
        )
    except (KeyError, ValueError, TypeError, IndexError, AttributeError):
        checks = False
    need(checks, 'Dateinachweis fehlt oder widerspricht dem Kopierauftrag. Arbeitskopie bleibt erhalten.')
    return method, proof, sent, link


def finalize71(api, ctx, job):
    """One idempotent physical and index receipt for live and recovered copies."""
    cfg = api.cfg
    method, proof, sent, link = _copy_proof71(job, cfg)
    original_time = job.get('verified40')
    original_target = proof.get('target40')
    music22.require_window(ctx)
    imports.physical(api, job, lambda: music22.require_window(ctx))
    ref, tid = job['row'], proof['track']
    a, r, ts, fs = api.album(ref)
    tracks = [v for v in ts if v['id'] == tid and v.get('trackFileId') == link['id']]
    files = [v for v in fs if v['id'] == link['id'] and v['path'] == link['path']]
    need(len(tracks) == len(files) == 1 and a['artistId'] == ref['artistId'] and a['id'] == ref['albumId']
         and r['id'] == job['plan']['release'] and a.get('anyReleaseOk') is (not sent['disableReleaseSwitching'])
         and tracks[0].get('foreignRecordingId') == proof['recording40'],
         'Ausgabenwahl oder Aufnahme am Ziel geändert')
    t, f = tracks[0], files[0]
    artist = job.get('artist71') or (a.get('artist') or {}).get('artistName')
    if not artist:
        author = api.get('artist/' + str(positive(ref['artistId'])))
        need(author.get('id') == ref['artistId'], 'Künstler geändert')
        artist = author.get('artistName')
    need(artist and a.get('title') and t.get('title'), 'Metadaten für den Medienindex unvollständig')
    music22.require_window(ctx)
    target = music22.LIBRARY / relative(link['path'], cfg['library'])
    identity = stamp(target.stat())
    need(target.resolve() == target and sha256_file(target) == proof['target40']
         and stamp(target.stat()) == identity, 'Zieldatei seit dem Tonvergleich geändert')
    item = '-'.join(map(str, (job['command'], tid, f['id'])))
    source = 'Lidarr-Archiv' if method == 'archive52' else 'Lidarr-Einzelimport'
    binding = library47_services.binding(a, r, t, f)
    checks = dict(source=proof['source40'], sha256=proof['original'], pcm_equal=True, method=method)
    confirmed = dict(command=job['command'], at=job['verified40'], mode='copy', path=f['path'])
    prior = media48.get(ctx, 'music', source, item)
    if prior and (prior.get('confirmed') or prior.get('last_confirmed')):
        previous = prior.get('last_confirmed') or {}
        need(prior['mapping'] == binding and prior['checksum'] == proof['target40']
             and prior['fingerprint'] == proof['pcm'] and prior['path'] == str(target)
             and previous.get('mapping') == binding and previous.get('checksum') == proof['target40']
             and previous.get('fingerprint') == proof['pcm'] and previous.get('path') == str(target)
             and all(prior['checks'].get(k) == v for k, v in checks.items()), 'Abweichender früherer Medienbeleg')
        checks = dict(prior['checks'])
        # A repeat verification can cross a wall-clock second. Preserve the
        # original receipt only after independently rechecking the same bytes,
        # file identity, command, index and complete signed-off job.
        if (job.get('status') == 'verified' and job.get('media52') and
                type(original_time) is int and 0 < original_time <= job['verified40']
                and original_target == proof['target40'] and prior.get('stamp') == identity
                and copy_receipt(ctx, cfg, dict(job, verified40=original_time), Path(proof['path']).suffix,
                                 lookup=lambda source, item: prior)):
            confirmed['at'] = job['verified40'] = original_time
    mid = media48.record(ctx, 'music', source, item, path=str(target), stamp=identity,
                         checksum=proof['target40'], fingerprint=proof['pcm'],
                         metadata=dict(artist=artist, album=a['title'], title=t['title']),
                         checks=checks, mapping=binding, present=True, confirmed=confirmed)
    index = media48.get(ctx, 'music', source, item)
    need(index and index['id'] == mid and index['confirmed'] and index['checks'] == checks
         and index['mapping'] == binding and index['checksum'] == proof['target40']
         and index['last_confirmed']['state'] == confirmed, 'Medienindex nicht vollständig bestätigt')
    job.update(expires=job['verified40'] + cfg['retention_days'] * 86400, media52=positive(mid))
    return dict(state='verified', command=job['command'], mid=mid, tid=tid, fid=f['id'], rec=proof['recording40'],
                pcm=proof['pcm'], sha=proof['target40'], aid=a['id'], target=f['path'], timestamp=job['verified40'])


def _pairs(args):
    """Validate all inputs and exhaust both protected iterators before any submission."""
    from music_archive44 import _lines
    seen = set()
    rows = (r for r in _lines(args.inventory, args.proof) if r.get('status') == 'audio')
    pairs = []
    for row, hint in zip(rows, _lines(args.hints, args.hint_proof), strict=True):
        rel = _source_name(row['path'])
        need(rel not in seen and row['path'] == hint['path'] and row['stamp'] == hint['stamp'],
             'Doppelte Quelle oder abweichende KI-Zuordnung')
        seen.add(rel)
        pairs.append((row, hint['result']))
    return pairs


def apply(args, ctx):
    """Operator-only, dry run by default. Never trust a supplied write plan."""
    from music_archive44 import _inactive
    from music_archive52 import resolve
    from music_orphans40 import snapshot, write_line

    selected = set(args.track or ())
    retry = getattr(args, 'resume_proof', None)
    if retry is not None:
        need(args.confirm and len(selected) == 1 and re.fullmatch('[a-f0-9]{64}', retry),
             'Wiederaufnahme nur für eine einzelne Titel-ID mit aktueller Vorschau und Bestätigung.')
    need((args.limit is None or args.limit > 0) and all(t > 0 for t in selected),
         'Positive Titelnummern und Grenzen erforderlich')
    for path in (args.inventory, args.hints, args.catalog, args.guard):
        need(path.is_absolute() and path.resolve(strict=True) == path and path.is_file(),
             'Eindeutige, absolute Prüfpfade erforderlich')
    need(args.out.is_absolute() and args.out.resolve() == args.out
         and not args.out.is_relative_to(Path('/music-archive')), 'Ungültiges Prüfziel')
    ctx['production50'] = True
    ctx = imports.operator_context(args, ctx)
    guard = snapshot(args.guard, manual_proof=args.proof if args.manual_window else None)
    pairs = _pairs(args)
    with music22.database(ctx, False) as db:
        exclusions = db.config['exclude']
    results = resolve(args.catalog, pairs, guard['albums'], exclusions)
    counts, recordings, attempts = Counter(), set(), 0
    with args.out.open('x') as out:
        os.fchmod(out.fileno(), 0o600)
        for (row, hint), match in zip(pairs, results, strict=True):
            if match['state'] != 'candidate':
                counts[match['state']] += 1
                continue
            z = match['target']
            if selected and z['tid'] not in selected:
                continue
            if args.limit and attempts >= args.limit:
                break
            if z['rec'] in recordings:
                counts['duplicate'] += 1
                continue
            if hint.get('status') not in ('ok', 'unknown') or not hint.get('model'):
                counts['incomplete'] += 1
                continue
            attempts += 1
            rel = _source_name(row['path'])

            def allowed():
                current = snapshot(args.guard, manual_proof=args.proof if args.manual_window else None)
                return (_inactive(rel, current) and z['aid'] not in current['albums']
                        and ctx['media_allowed']())

            scoped = dict(ctx, media_allowed=allowed)
            with ctx['import_lock']() as acquired, music22.database(scoped) as db:
                need(acquired and not db.pending(), 'Importprozess belegt oder Nachweis ausstehend')
                ctx['checked50'] = db.get(safety50.KEY, {})
                need(safety50.ensure(db, ctx, int(time.time())), 'Startprüfung fehlt')
                scoped['checked50'] = ctx['checked50']
                music22.require_window(scoped)
                api = music22.Lidarr(db.config, scoped)
                try:
                    result = import_one(scoped, db, api, row, match, confirm=args.confirm,
                                        accept_lower=args.accept_lower, **({'resume_proof': retry} if retry else {}))
                except Review as exc:
                    if db.pending() or not allowed():
                        write_line(out, dict(path=row['path'], state='interrupted', track=z['tid']))
                        os.fsync(out.fileno())
                        raise
                    result = dict(state='held', reason=str(exc)[:180])
                if result['state'] in ('verified', 'previously_verified', 'ready'):
                    recordings.add(z['rec'])
                counts[result['state']] += 1
                write_line(out, dict({'path': row['path'], 'track': z['tid']}, **result))
                os.fsync(out.fileno())
    return dict(counts)
