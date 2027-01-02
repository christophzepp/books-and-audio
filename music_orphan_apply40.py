"""Operator-only music jobs with a pinned inventory, isolated trial and independent receipts.

No queue mutation, search, replacement, catalogue edit, source move, release switch or
automatic enablement. Only the distinct, explicitly mounted cleanup stage can unlink
an original, and only if a verified byte-for-byte, currently mapped copy still exists.
"""
import argparse
from collections import Counter
import contextlib
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import secrets
import sqlite3
import time

from music_activation53 import intake_formats
import music22
from music_audio import (
    IMPORT_AUDIO as AUDIO, Review, copy_checked, digest, mounted, norm, opened, relative, sha256_file, stamp,
    verify_copy, inventory,
)
from music_lidarr import Lidarr, command, positive, upgrade
from music_orphans40 import (
    LIMITS, check_folder, compatible, manifest_hash, need, path_root, snapshot, write_line,
)
from music_recovery import album_open, begin_work, cleanup_failed, remember


def rows(args):
    with args.manifest.open('rb') as src:
        need(hashlib.file_digest(src, 'sha256').hexdigest() == args.proof, 'Bestandsliste geändert')
        before = stamp(os.fstat(src.fileno()))
        src.seek(0)
        seen = set()
        for line in src:
            need(len(line) <= 16 * 1024**2 and stamp(os.fstat(src.fileno())) == before,
                 'Bestandsliste geändert oder Zeile zu groß')
            doc = json.loads(line)
            name = check_folder(doc['folder'])
            need(name not in seen, 'Doppelter Quellordner')
            seen.add(name)
            if doc['status'] != 'scanned':
                continue
            if doc.get('expanded43') or doc.get('collection43'):
                need(doc.get('selection43') and args.action in ('trial','preview','import','reconcile'),
                     'Erweiterte Prüfung zuerst auswählen. Keine Bereinigung mit einem Sammelauftrag')
            originals = set()
            for item in doc['files']:
                rel = relative('/' + item['path'], '/')
                need(item['path'] in doc['entries'] and item['path'] not in originals
                     and rel.suffix.lower() in AUDIO, 'Ungültiges Original')
                originals.add(item['path'])
            yield doc


def source(args, doc, albums, *, deleting=False):
    guard = snapshot(args.guard, 120,
                     manual_proof=args.proof if getattr(args,'manual_window',False) else None,
                     cleanup_proof=args.proof if deleting else None)
    folder = doc['folder']
    need(folder in guard['scope'] and norm(folder) not in guard['active']
         and not set(albums).intersection(guard['albums']), 'Aktiver oder nicht freigegebener Auftrag')
    if deleting:
        need(guard.get('cleanup'), 'Aktueller Leerlauf- und Zugriffsnachweis für Löschung fehlt')
    with opened(args.root, folder, directory=True) as fd:
        need(stamp(os.fstat(fd)) == doc['directory'], 'Quellordner geändert')
    policy = dict(LIMITS, quiet=3600 if deleting else LIMITS['quiet'])
    if doc.get('collection43'):
        from music_batch43 import collection_inventory
        need(not deleting and doc.get('selection43'), 'Sammelordner nicht für diese Aktion zugelassen')
        entries = collection_inventory(args.root, folder)
    else:
        entries = inventory(args.root, folder, policy, allow_empty=True)
    need(entries == doc['entries'] and all(s[-1] == 1 for s in entries.values()),
         'Paket geändert oder verknüpft')


def eligible(db, api, ctx, doc, target, args):
    from imports24 import guard
    from imports25_held import protect_paths
    cfg = db.config
    music22.require_window(ctx)
    source(args, doc, [target['albumId']])
    album_open(db, target['albumId'])
    need(cfg['enabled'] and cfg['gate_confirmed'] and cfg.get('secret')
         and not db.pending() and not db.get('imports25.run'), 'Profil oder Importsperre prüfen')
    path = PurePosixPath(args.inbox) / doc['folder']
    need(path.is_relative_to(cfg['inbox']) and not guard(cfg, str(path))
         and not any(path.is_relative_to(p) or PurePosixPath(p).is_relative_to(path)
                     for p in (cfg['stage'], cfg['library'], *protect_paths(db))),
         'Eingang ist geschützt oder überschneidet sich')
    for item in api.queue():
        remote = PurePosixPath(item.get('outputPath') or '/')
        need(item.get('albumId') != target['albumId'] and not remote.is_relative_to(path)
             and not path.is_relative_to(remote) and norm(str(remote)) != norm(str(path)),
             'Lidarr verarbeitet diesen Eingang oder dieses Album')
    api.check_idle()


def assignments(info):
    album, release, tracks, files = info
    targets = {f['id']: (f['path'], f['size']) for f in files}
    existing = {}
    for track in tracks:
        file_id = track.get('trackFileId') or 0
        need(bool(track.get('hasFile')) == bool(file_id) and (not file_id or file_id in targets),
             'Zielbelegung unklar')
        if file_id:
            existing[str(track['id'])] = [file_id, *targets[file_id]]
    return existing


def identify(api, cfg, target, choices):
    from imports23 import filter_reason
    ref = dict(artistId=target['artistId'], albumId=target['albumId'])
    info = api.album(ref)
    album, release, tracks, files = info
    artist = api.get('artist/' + str(positive(ref['artistId'])))
    need(artist['id'] == ref['artistId'] and artist.get('monitored') is True
         and not set(artist.get('tags') or []).intersection(cfg['protected_tags'])
         and album.get('monitored') is True and norm(album['albumType']) in ('album','single','ep')
         and not album.get('secondaryTypes') and norm(release.get('status')) == 'official'
         and release['id'] == target['release'] and release['foreignReleaseId'] == target['mbrelease']
         and album.get('foreignAlbumId') and norm(album['title']) == norm(target['album'])
         and norm(artist['artistName']) == norm(target['artist']),
         'Kein freigegebenes offizielles Studioalbum, keine freigegebene EP oder Single')
    relative(artist['path'], cfg['library'])
    known = assignments(info)
    facts = {t['id']: t for t in tracks}
    if any(v['target'].get('match43') for v in choices):
        from music_match43 import verify_live
        verify_live(choices, album, release, facts)
    recordings = set()
    for item in choices:
        data = item['target']
        t = facts.get(data['track'])
        need(t and all(data[k] == target[k] for k in ('artistId', 'albumId', 'release', 'mbrelease'))
             and str(t['id']) not in known and t.get('hasFile') is False
             and t.get('foreignRecordingId') == data['recording']
             and t.get('foreignTrackId') == data['mbtrack']
             and t.get('artistId', artist['id']) == artist['id']
             and norm(t['title']) == norm(data['title'])
             and str(t['mediumNumber']) == str(data['disc']) and str(t['trackNumber']) == str(data['number'])
             and t.get('duration') == data['ms'] and data['recording'] not in recordings,
             'Titel oder bisher freie Position geändert')
        recordings.add(data['recording'])
        tags = item.get('tags', {})
        terms = [v for v in (album['title'], t['title'], item['path'], tags.get('album'), tags.get('title'),
                             data.get('match43',{}).get('release_title')) if v]
        need(Path(item['path']).suffix.lower()[1:] in intake_formats(cfg)
             and not any(norm(term) in norm(' '.join(terms)) for term in cfg['exclude'])
             and not filter_reason(cfg, artist, album, terms, len(tracks)),
             'Importfilter der Anwendung')
    found = api.get('track', artistId=artist['id'])
    need(isinstance(found, list) and all(any(t.get('id') == item['target']['track'] for t in found)
                                       for item in choices)
         and not any(t.get('foreignRecordingId') in recordings and (t.get('trackFileId') or t.get('hasFile'))
                     for t in found), 'Aufnahme bereits vorhanden oder Künstlerkatalog unvollständig')
    return known, artist, album, release, facts


def stream_info(proof):
    return [proof[x] for x in ('pcm', 'rate', 'bits', 'channels', 'samples')]


def prepare_one(args, doc, item, path, job, cfg, current):
    from music_repair43 import prepare
    proof, original, copied, changes = prepare(args, doc, item, path, job, cfg, current, verify_copy)
    # Never use newly added IDs as evidence for exceptions in preview().
    return dict(track=item['target']['track'], original=original, copy=copied,
                path=path.name, old=proof['tags'], changes=changes, pcm=proof['pcm'],
                stream40=stream_info(proof), source40=item['path'])


def preview(api, cfg, job, choices, current):
    previous, artist, album, release, tracks = current
    remote = PurePosixPath(cfg['stage']) / job['work']
    proposed = api.get('manualimport', folder=str(remote), artistId=artist['id'],
                       filterExistingFiles='true', replaceExistingFiles='false')
    profile = api.get('qualityprofile/' + str(positive(artist['qualityProfileId'])))
    actions, paths = [], []
    for item, proof in zip(choices, job['evidence'], strict=True):
        t = tracks[proof['track']]
        path = str(remote / proof['path'])
        matches = [r for r in proposed if r.get('path') == path]
        need(len(matches) == 1, 'Keine eindeutige Vorschau')
        choice, = matches
        need(choice.get('size') == job['prep']['files'][proof['path']]['stamp'][2]
             and (choice.get('artist') or {}).get('id') == artist['id']
             and (choice.get('album') or {}).get('id') == album['id']
             and choice.get('albumReleaseId') == release['id']
             and [row['id'] for row in choice.get('tracks') or []] == [t['id']],
             'Lidarr bestätigt Ausgabe oder Position nicht')
        # A partial import is allowed only with identical release, track and
        # recording IDs in the original. Never dismiss a quality or edition veto.
        for warning in choice.get('rejections') or []:
            need(norm(warning.get('reason')) == 'has missing tracks'
                 and proof['old'].get('musicbrainz_albumid') == release['foreignReleaseId']
                 and proof['old'].get('musicbrainz_releasetrackid') == t['foreignTrackId']
                 and proof['old'].get('musicbrainz_trackid') == t['foreignRecordingId'],
                 'Lidarr meldet einen Einwand gegen den Import')
        upgrade(profile, None, choice['quality'])
        actions.append(dict(track=t['id'], file=proof['path'], old_id=None,
                            duration=t['duration'], tags=proof['old'], quality=choice['quality'],
                            releaseGroup=choice.get('releaseGroup') or '', indexerFlags=0))
        paths.append(path)
    plan = dict(artist=artist['artistName'], album=album['title'], release=release['id'],
                mbid=release['foreignReleaseId'], group=album['foreignAlbumId'], actions=actions,
                issues=[], missing=[], tracks=[], incoming=[x['path'] for x in choices])
    plan['revision'] = digest([cfg, plan, previous, job['evidence']])
    return plan, command(job['row'], plan, paths)


def physical(api, job, require_window):
    """Native command/history receipt must already be present. Recheck each target on disk."""
    info = api.album(job['row'])
    after = assignments(info)
    before = job['prior40']
    wanted = {str(a['track']) for a in job['plan']['actions']}
    need(info[1]['id'] == job['plan']['release'] and set(after) == set(before) | wanted
         and all(after.get(k) == v for k, v in before.items()), 'Nachbarbelegung geändert')
    tracks = {t['id']: t for t in info[2]}
    with contextlib.ExitStack() as stack:
        import tempfile
        tmp = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=music22.STAGE)))
        for proof in job['evidence']:
            require_window()
            tid = str(proof['track'])
            record = job['receipt'][tid]
            need(tracks[proof['track']].get('foreignRecordingId') == proof['recording40']
                 and after[tid][:2] == [record['id'], record['path']], 'Aufnahme oder Zieldatei geändert')
            rel = relative(record['path'], api.cfg['library'])
            path = tmp / (tid + rel.suffix)
            copied = copy_checked(music22.LIBRARY, rel, path)
            need(stream_info(verify_copy(path)) == proof['stream40'], 'Abweichende Tonspur am Ziel')
            proof['target40'] = copied
            path.unlink()
    job['verified40'] = int(time.time())


def submit(args, doc, group, db, api, ctx):
    cfg = db.config
    target = group[0]['target']
    key = digest(['orphan40', args.proof, doc['folder'], target['albumId']])
    trial = 'orphan40.' + digest([cfg, args.proof])
    prior = db.job(key)
    if args.action=='reconcile' and prior and prior['status'] in music22.PENDING:
        need(music22.same_target71(db, prior.get('config')) and prior['manifest40']==args.proof,'Profil geändert')
        music22.require_window(ctx)
        if not prior.get('command'):
            prior['command'] = api.recover(prior['body'], prior.get('sent_at'), job=prior)
            need(prior.get('command'),'Unklarer Auftrag bleibt gesperrt')
        need(api.verify(prior),'Zielbestätigung ausstehend')
        physical(api,prior,lambda:music22.require_window(ctx))
        prior['expires'] = int(time.time())+cfg['retention_days']*86400
        db.save(prior,'verified','Import nach Unterbrechung bestätigt')
        if prior['config'] == digest(cfg):
            db.put(trial, dict(job=key,time=prior['verified40']))
        return dict(state='reconciled',tracks=len(prior['evidence']))
    if args.action=='reconcile':
        return dict(state='not_pending',tracks=0)
    if prior and prior.get('verified40') and prior.get('status')=='verified' and prior['config']==digest(cfg):
        if args.action != 'preview' and not db.get(trial):
            db.put(trial, dict(job=key,time=prior['verified40']))
        return dict(state='previously_verified', tracks=len(prior['evidence']))
    need(not prior, 'Vorige Übergabe offen. Keine automatische Wiederholung')
    need(args.action != 'import' or db.get(trial), 'Bestätigter Probelauf für diesen Bestand fehlt')
    from music_batch43 import policy
    options = policy(db)
    if doc.get('selection43'):
        need(doc.get('policy43') == options and doc.get('config43') == digest(cfg), 'Einstellungen geändert. Auswahl erneuern')
    else:
        doc['policy43'] = options
    if any(Path(item['path']).suffix.lower() == '.wav' for item in group):
        from music_pipeline46 import allowed

        if not allowed(db, 'repair'):
            doc = dict(doc, policy43=dict(options, repairs=False))
    eligible(db, api, ctx, doc, target, args)
    need(len(group) <= cfg['max_tracks']
         and sum(doc['entries'][i['path']][2] for i in group) <= cfg['max_mb'] * 1024**2,
         'Paket zu groß')
    current = identify(api, cfg, target, group)
    remote = dict(title=doc['folder'], albumId=target['albumId'], artistId=target['artistId'],
                  downloadClient='NVMe', downloadId=key)
    token = secrets.token_hex(16)
    job = dict(id=key, config=digest(cfg), row=remote, work=token, evidence=[], prior40=current[0],
               manifest40=args.proof, trial=False)
    directory = mounted(music22.STAGE) / token
    directory.mkdir(mode=0o750)
    begin_work(job, directory)
    try:
        for i, item in enumerate(group):
            music22.require_window(ctx)
            path = directory / (str(i+1).zfill(3) + Path(item['path']).suffix.lower())
            evidence = prepare_one(args, doc, item, path, job, cfg, current)
            if path.suffix == '.mp3':
                from music_bitrate54 import quality_name
                quality_name(path)
            evidence['recording40'] = item['target']['recording']
            job['evidence'].append(evidence)
        plan, body = preview(api, cfg, job, group, current)
        if args.action == 'preview':
            return dict(state='ready', tracks=len(group))
        again = identify(api, cfg, target, group)
        need(current[0] == again[0] and (plan, body) == preview(api, cfg, job, group, again),
             'Vorschau während Prüfung geändert')
        for proof in job['evidence']:
            path = directory / proof['path']
            need(not path.is_symlink() and path.stat().st_nlink == 1 and sha256_file(path) == proof['copy'],
                 'Arbeitskopie geändert')
        eligible(db, api, ctx, doc, target, args)
        import safety50
        safety50.library(db, ctx)
        music22.require_window(ctx)
        job.update(plan=plan, body=body, sent_at=int(time.time()))
        db.save(job, 'sending', 'NVMe-Import mit bestätigter Lücke')
        result = api.call('command', data=body)
        job['command'] = positive(result['id'])
        db.save(job, 'sent', 'Warte auf Zielbeleg und Tonvergleich')
        deadline = time.monotonic() + 180
        while not api.verify(job):
            need(time.monotonic() < deadline, 'Zielbestätigung ausstehend')
            time.sleep(2)
        physical(api, job, lambda: music22.require_window(ctx))
        job['expires'] = int(time.time()) + cfg['retention_days'] * 86400
        db.save(job, 'verified', 'NVMe-Import und dekodierte Tonspuren bestätigt')
        db.put(trial, dict(job=key, time=job['verified40']))
        return dict(state='verified', tracks=len(group), command=job['command'])
    except Exception:
        if job.get('sent_at') and not job.get('verified40'):
            db.save(job, 'uncertain', 'NVMe-Import noch ohne vollständige Bestätigung')
        raise
    finally:
        if not job.get('sent_at'):
            cleanup_failed(job)



def checked_hash(fd):
    before = stamp(os.fstat(fd))
    with os.fdopen(os.dup(fd), 'rb') as f:
        checksum = hashlib.file_digest(f, 'sha256').hexdigest()
    need(stamp(os.fstat(fd)) == before, 'Datei während des Vergleichs geändert')
    return checksum


def unlink_same(root, rel, first, library, library_path, proof):
    """All ancestors opened with O_NOFOLLOW. Never recursively remove a tree."""
    with opened(root, rel.parent, directory=True) as src, opened(library, library_path) as dst:
        need(first[-1] == 1 and stamp(os.stat(rel.name, dir_fd=src, follow_symlinks=False)) == first
             and stamp(os.fstat(dst)) == proof and first[:2] != proof[:2], 'Datei seit Vergleich geändert')
        os.unlink(rel.name, dir_fd=src)
        os.fsync(src)


def binding(api, target):
    """Verify that the live library has an independent, indexed copy at this exact path."""
    file = api.get('trackfile/' + str(positive(target['file'])))
    need(file['id'] == target['file'] and file['albumId'] == target['albumId']
         and file['path'] == target['path'] and file['size'] == target['bytes'],
         'Lidarr-Datei geändert')
    tracks = api.get('track', albumReleaseId=positive(target['release']))
    need(len([t for t in tracks if t.get('id') == target['track']
              and t.get('trackFileId') == file['id'] and t.get('hasFile') is True
              and t.get('foreignRecordingId') == target['recording']]) == 1, 'Zielzuordnung fehlt')
    album = api.get('album/' + str(positive(target['albumId'])))
    need(album['id'] == target['albumId']
         and [r['id'] for r in album['releases'] if r.get('monitored')] == [target['release']],
         'Zielausgabe verändert')


def retained_copy(db, args, doc, item):
    target = item['target']
    if item['action'] == 'candidate':
        key = digest(['orphan40', args.proof, doc['folder'], target['albumId']])
        job = db.job(key)
        if not job or job['status'] != 'verified' or not job.get('verified40'):
            return None
        proof = next((x for x in job['evidence'] if x['source40'] == item['path']), None)
        if not proof or proof['track'] != target['track'] or proof['target40'] != proof['original']:
            return None
        rec = job['receipt'][str(target['track'])]
        return dict(target, file=rec['id'], path=rec['path'], bytes=doc['entries'][item['path']][2])
    if item['action'] in ('occupied', 'size_hint') and target.get('file') and target.get('path'):
        return target


def duplicate(args, doc, item, db, api, ctx, log):
    if Path(item['path']).suffix.lower() == '.wav':
        # A broader intake profile is not consent to remove WAV originals.
        return 'hold'
    chosen = retained_copy(db, args, doc, item)
    if not chosen or not chosen.get('recording'):
        return 'hold'
    name = item['path']
    first = doc['entries'][name]
    if first[2] != chosen['bytes'] or first[2] <= 0 or first[-1] != 1:
        return 'preserve'
    rel = Path(doc['folder']) / name
    lib = relative(chosen['path'], db.config['library'])
    need(lib.suffix.lower() == rel.suffix.lower(), 'Format verändert')
    music22.require_window(ctx)
    source(args, doc,[chosen['albumId']],deleting=args.action=='clean')
    with opened(args.root, rel) as left, opened(music22.LIBRARY, lib) as right:
        second = stamp(os.fstat(right))
        need(first == stamp(os.fstat(left)) and first[:2] != second[:2]
             and first[2] == second[2], 'Keine unabhängige Zielkopie')
        value = checked_hash(left)
        if checked_hash(right) != value:
            return 'different'
        binding(api, chosen)
        data = dict(folder=doc['folder'], path=name, target=chosen['path'], file=chosen['file'],
                    sha256=value, size=first[2], track=chosen['track'])
        write_line(log, dict(state='identical', **data))
        if args.action == 'clean':
            os.fsync(log.fileno())
            eligible(db, api, ctx, doc, chosen, args)
            source(args, doc, [chosen['albumId']], deleting=True)
            music22.require_window(ctx)
            unlink_same(args.root, rel, first, music22.LIBRARY, lib, second)
            doc['entries'].pop(name)
            with opened(args.root, doc['folder'], directory=True) as fd:
                doc['directory'] = stamp(os.fstat(fd))
            write_line(log, dict(state='removed', **data))
            os.fsync(log.fileno())
            return 'removed'
    return 'identical'


def retire_empty(args, doc):
    if doc['entries'] or not doc['files']:
        return
    guard = snapshot(args.guard, 120, cleanup_proof=args.proof)
    folder = doc['folder']
    need(guard.get('cleanup') and folder in guard['scope'] and norm(folder) not in guard['active'],
         'Ordner nicht mehr freigegeben')
    fd = os.open(args.root, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        if stamp(os.stat(folder, dir_fd=fd, follow_symlinks=False)) == doc['directory']:
            with opened(args.root, folder, directory=True) as handle:
                if not os.listdir(handle):
                    os.rmdir(folder, dir_fd=fd)
                    os.fsync(fd)
    finally:
        os.close(fd)


def process(args, ctx, log):
    counts = Counter()
    seen = 0
    seeking = getattr(args,'start_at',None)
    for doc in rows(args):
        if seeking:
            if doc['folder'] != seeking:
                continue
            seeking=None
        if args.folder and doc['folder'] != args.folder:
            continue
        groups = {}
        for item in doc['files']:
            if args.action in ('verify','clean') and item.get('target'):
                groups[item['path']] = [item]
            elif item['action'] == 'candidate':
                groups.setdefault(item['target']['albumId'], []).append(item)
        for group in groups.values():
            if args.limit and seen >= args.limit:
                return dict(counts)
            target = group[0]['target']
            try:
                with ctx['import_lock']() as acquired, music22.database(ctx) as db:
                    need(acquired, 'Importprozess belegt')
                    api = Lidarr(db.config, ctx)
                    if args.action in ('verify','clean'):
                        outcome = duplicate(args, doc, group[0], db, api, ctx, log)
                        counts[outcome] += 1
                        if outcome == 'removed' and not doc['entries']:
                            retire_empty(args, doc)
                        seen += 1
                        continue
                    report = submit(args, doc, group, db, api, ctx)
                    if report['state']=='not_pending':
                        continue
                    if report['state'] != 'previously_verified':
                        seen += 1
                    counts[report['state']] += report['tracks']
                    write_line(log, dict(folder=doc['folder'], album=target['albumId'], **report))
                    if args.action == 'trial' and report['state'] == 'verified':
                        return dict(counts)
            except Exception as exc:
                why = str(exc)[:220] if type(exc) is Review else type(exc).__name__
                write_line(log, dict(folder=doc['folder'], album=target['albumId'], state='held', error=why))
                counts['held'] += 1
                seen += 1
                if isinstance(exc, Review) and ('Warteschlangennachweis' in why
                        or 'Medienfenster' in why or 'Importsperre' in why
                        or 'Importprozess belegt' in why or 'Probelauf' in why
                        or 'Leerlauf-' in why):
                    raise
                if not isinstance(exc, (Review, FileNotFoundError)):
                    raise
    return dict(counts)


def operator_context(args, ctx):
    if not getattr(args,'manual_window',False):
        return ctx
    from runtime22 import pressure
    import maintenance22

    def allowed():
        snapshot(args.guard, manual_proof=args.proof)
        schedule = ctx['ops'].get('schedule', maintenance22.DEFAULTS)
        return not pressure()['busy'] and schedule.get('paused') is False

    need(allowed(), 'Medienfenster geschlossen')
    return dict(ctx, media_allowed=allowed)


def main():
    from operations22 import Operations
    from runtime22 import context
    parser = argparse.ArgumentParser(description='Books & Audio · geprüfte Musiklücken im Altbestand')
    parser.add_argument('action', choices=['preview','trial','import','reconcile','verify','clean','verify-packages','clean-packages'])
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--inbox', default='/ssd_downloads/complete')
    parser.add_argument('--guard', type=Path, required=True)
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--proof', required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--limit', type=int)
    parser.add_argument('--folder')
    parser.add_argument('--start-at',help='Ab diesem genauen Paketnamen fortsetzen')
    parser.add_argument('--manual-window', action='store_true',
                       help='Verlangt einen kurzlebigen, schreibgeschützten Hostbeleg für die Bestandsliste')
    parser.add_argument('--confirm', action='store_true')
    args = parser.parse_args()
    if args.action in ('trial','import','reconcile','clean','clean-packages') and not args.confirm:
        parser.error('Diese Aktion benötigt --confirm')
    if args.start_at and (args.folder or args.action.endswith('-packages')):
        parser.error('Ungültiger Startpunkt')
    if args.limit is not None and args.limit < 1:
        parser.error('Ungültige Obergrenze')
    os.umask(0o077)
    path_root(args.root)
    relative(args.inbox, '/')
    if args.action in ('clean','clean-packages'):
        need(args.root.name == 'complete' and PurePosixPath(args.inbox).name == 'complete',
             'Nur abgeschlossene Pakete entfernen')
    snapshot(args.guard)
    with args.out.open('x') as out:
        if args.action in ('clean-packages','verify-packages'):
            from music_orphan_packages40 import packages
            print(json.dumps(packages(args,rows,unlink_same,out)))
            return
        print(json.dumps(process(args, operator_context(args, context(Operations())), out)))


if __name__ == '__main__':
    main()
