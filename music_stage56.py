"""Archive work copies and explicit single-track purges. Called with the import and music locks held.

No directory discovery. Old imports, original downloads, repaired source files,
backups and jobs without both receipts never qualify. An interrupted release
stays on hold for manual inspection, even across a container replacement.
"""

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import time

from library47_services import binding
import music22
from music_activation53 import copy_receipt, index_details73, index_state72
from music_audio import digest, mounted, opened, relative, stamp
from music_orphans40 import need
from music_recovery import album_open
import safety50


SWITCH = 'BA_MUSIC_STAGE_PURGE56'
STATE = 'music.stage56'
BATCH = 3
INTERVAL = 120
FORMATS = {'.mp3', '.wav', '.wma', '.flac', '.m4a'}


def _enabled(db, *, manual=False):
    cfg = db.config
    return ((manual or os.getenv(SWITCH) == '1') and cfg.get('url') and cfg.get('secret')
            and all(cfg.get(k) is True for k in ('enabled', 'gate_confirmed', 'sole_owner'))
            and (manual or db.get('auto') is True) and db.get('tested') == digest(cfg)
            and not db.get('error') and not db.pending() and not db.get('imports25.run'))


def _window(ctx):
    # The normal import guard also permits awake disks during the day.
    # Require the narrower, scheduled media window in addition.
    music22.require_window(ctx)
    if ctx.get('production50'):
        schedule = ctx['ops'].get('schedule', {})
        need(schedule.get('mode') == 'active' and schedule.get('paused') is False, 'Wartung nicht aktiv')
    need(ctx['maintenance']() is True, 'Außerhalb der Medienwartung')


def _live_receipt73(db, ctx, job, ext):
    if job.get('config') != digest(db.config):
        return
    direct = copy_receipt(ctx, db.config, job, ext)
    if direct:
        return direct
    issue, replacement = index_details73(db, job)
    if not issue and replacement:
        return copy_receipt(ctx, db.config, replacement, ext)


def _receipt(db, ctx, job, now):
    cfg = db.config
    token = job['work']
    proof, = job['evidence']
    sent, = job['body']['files']
    name = proof['path']
    ext = Path(name).suffix
    days = cfg['retention_days']
    need(type(days) is int and 1 <= days <= 365 and type(job['expires']) is int
         and type(job['verified40']) is int and type(job['sent_at']) is int
         and 0 < job['sent_at'] <= job['verified40'] <= job['expires'] <= min(now, int(time.time()))
         and job['verified40'] + days * 86400 <= job['expires'], 'Rücknahmefrist oder Zeitbeleg prüfen')
    need(re.fullmatch('[a-f0-9]{32}', token) and ext in FORMATS and not job.get('purged')
         and 'release56' not in job and job['backups'] == [] and job['trial'] is False
         and not any(job.get(k) for k in ('rollback', 'defect', 'prep_error', 'undo', 'undo_for'))
         and job['row']['downloadClient'] == ('Archiv' if job.get('archive52') else 'Einzelübernahme')
         and job['body']['name'] == 'ManualImport'
         and sent['artistId'] == job['row']['artistId'] and sent['albumId'] == job['row']['albumId']
         and sent['albumReleaseId'] == job['plan']['release']
         and set(job['prep']['files']) == {name}
         and job['prep']['files'][name]['hash'] == proof['copy'], 'Keine einzelne belegte Arbeitskopie')
    index = _live_receipt73(db, ctx, job, ext)
    need(index and len(index['stamp']) == 6 and len(job['archive_stamp']) == 6,
         'Unvollständiger Bibliotheksnachweis')
    return index


def _idle(db, api, job):
    album = job['row']['albumId']
    album_open(db, album)
    other = db.db.execute("""SELECT 1 FROM jobs WHERE id<>? AND (
        json_extract(data,'$.work')=? OR status='preparing' OR
        (CAST(json_extract(data,'$.row.albumId') AS TEXT)=? AND status IN
         ('new','retry','trial','approved','held'))) LIMIT 1""", (job['id'], job['work'], str(album)))
    need(not other.fetchone(), 'Weitere Nutzung der Arbeitskopie oder des Albums')
    work = PurePosixPath(db.config['stage']) / job['work']
    for row in api.queue():
        path = PurePosixPath(row.get('outputPath') or '/')
        need(type(row.get('albumId')) is int and row['albumId'] > 0 and row['albumId'] != album
             and path.is_absolute() and '..' not in path.parts
             and not path.is_relative_to(work) and not work.is_relative_to(path),
             'Lidarr-Warteschlange nicht eindeutig frei')
    api.check_idle()


def _hash(ctx, fd, expected, checksum):
    need(expected[2] > 0 and stamp(os.fstat(fd)) == expected, 'Dateistand abweichend')
    h = hashlib.sha256()
    remaining = expected[2]
    while remaining:
        _window(ctx)
        data = os.read(fd, min(remaining, 8 * 1024**2))
        need(data, 'Datei unvollständig')
        h.update(data)
        remaining -= len(data)
    need(stamp(os.fstat(fd)) == expected and h.hexdigest() == checksum, 'Prüfsumme abweichend')


def _check_stage(root, directory, token, name, job, expected):
    identity = job['prep']['directory']
    info = os.fstat(directory)
    need(stamp(info)[:2] == identity == stamp(os.stat(token, dir_fd=root, follow_symlinks=False))[:2]
         and info.st_dev == os.fstat(root).st_dev and info.st_uid == os.geteuid()
         and not info.st_mode & 0o022 and os.listdir(directory) == [name]
         and stamp(os.stat(name, dir_fd=directory, follow_symlinks=False)) == expected,
         'Arbeitsordner oder Belegung geändert')


def _release(db, ctx, job, root, directory, copy_fd, target_fd, index):
    token = job['work']
    name = job['evidence'][0]['path']
    expected = job['prep']['files'][name]['stamp']
    # Claim in a new private directory on the same filesystem. A concurrent
    # pathname replacement must never trick unlink into deleting a different file.
    claim = '.release56-' + secrets.token_hex(16)
    job['release56'] = dict(claim=claim, at=int(time.time()))
    db.save(job, 'verified', 'Arbeitskopie zur Entfernung vorgemerkt')
    _window(ctx)
    _check_stage(root, directory, token, name, job, expected)
    os.mkdir(claim, mode=0o700, dir_fd=directory)
    private = os.open(claim, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
    try:
        os.rename(name, name, src_dir_fd=directory, dst_dir_fd=private)
        os.fsync(private)
        os.fsync(directory)
        _window(ctx)
        with opened(music22.LIBRARY, relative(index['path'], str(music22.LIBRARY))) as live:
            need(stamp(os.fstat(live)) == index['stamp'] == stamp(os.fstat(target_fd)),
                 'Bibliothek vor Entfernung geändert')
        # Rename updates ctime. All other fields including link count must
        # match the still open file and the independently recorded copy.
        moved = stamp(os.fstat(copy_fd))
        need(moved[:4] + moved[5:] == expected[:4] + expected[5:]
             and moved == stamp(os.stat(name, dir_fd=private, follow_symlinks=False)),
             'Arbeitsdatei beim Umbenennen geändert')
        need(_live_receipt73(db, ctx, job, Path(name).suffix) == index,
             'Medienindex während der Bereinigung geändert. Arbeitskopie bleibt geschützt.')
        os.unlink(name, dir_fd=private)
        os.fsync(private)
    finally:
        os.close(private)
    os.rmdir(claim, dir_fd=directory)
    os.fsync(directory)
    if stamp(os.stat(token, dir_fd=root, follow_symlinks=False))[:2] == job['prep']['directory']:
        os.rmdir(token, dir_fd=root)
        os.fsync(root)
    job.update(purged=True, purged_at=int(time.time()))
    if index['last_confirmed']['state']['command'] != job['command']:
        job['superseded73'] = index['last_confirmed']['state']['command']
    db.save(job, 'verified', 'Belegte Arbeitskopie nach Rücknahmefrist entfernt')


def _one(db, api, ctx, job, now, *, manual=False):
    index = _receipt(db, ctx, job, now)
    proof, = job['evidence']
    token, name = job['work'], proof['path']
    expected = job['prep']['files'][name]['stamp']
    need(expected[-1] == 1 and len(expected) == 6 and expected[:2] != job['archive_stamp'][:2]
         and expected[:2] != index['stamp'][:2] and max(expected[2], index['stamp'][2]) <=
         db.config['max_mb'] * 1024**2, 'Keine unabhängige Arbeitskopie')
    _idle(db, api, job)
    _window(ctx)
    root = os.open(mounted(music22.STAGE), os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        with (opened(music22.STAGE, token, directory=True) as directory,
              opened(music22.STAGE, Path(token) / name) as copy_fd):
            _check_stage(root, directory, token, name, job, expected)
            _hash(ctx, copy_fd, expected, proof['copy'])
            _window(ctx)
            safety50.library(db, ctx)
            target = relative(index['path'], str(music22.LIBRARY))
            with opened(music22.LIBRARY, target) as dest:
                # The verified replacement can have a different tagged file
                # checksum. The staged file always uses its own original proof.
                _hash(ctx, dest, index['stamp'], index['checksum'])
                album, release, tracks, files = api.album(job['row'])
                track, = [t for t in tracks if t['id'] == proof['track']]
                f, = [f for f in files if f['id'] == track['trackFileId']]
                need(track.get('hasFile') is True and f['size'] == index['stamp'][2]
                     and f['path'] == job['receipt'][str(proof['track'])]['path']
                     and binding(album, release, track, f) == index['mapping'],
                     'Lidarr-Ziel nicht mehr eindeutig bestätigt')
                _idle(db, api, job)
                _window(ctx)
                need(_enabled(db, manual=manual) and db.job(job['id']) == job and _receipt(db, ctx, job, now) == index
                     and stamp(os.fstat(dest)) == index['stamp'], 'Nachweis nicht mehr aktuell')
                _check_stage(root, directory, token, name, job, expected)
                _release(db, ctx, job, root, directory, copy_fd, dest, index)
    finally:
        os.close(root)


def manual(db, api, ctx, job, now):
    """Same stage, index, physical target and Lidarr proof under the ordinary import locks."""
    need(ctx and api and not index_state72(db, job), 'Medienindex prüfen. Arbeitskopie bleibt geschützt.')
    need(_enabled(db, manual=True) and ctx.get('maintenance'), 'Musikprofil und Wartungsfenster prüfen')
    _window(ctx)
    try:
        _one(db, api, ctx, job, now, manual=True)
    except (KeyError, TypeError, IndexError, AttributeError, OSError):
        raise music22.Review('Arbeitskopie oder Zielbeleg nicht vollständig. Bitte prüfen.') from None


def tick(db, api, ctx, now):
    """Keyset pagination so a held record cannot starve the next eligible one."""
    if not _enabled(db):
        return False
    state = db.get(STATE, {})
    if now < state.get('next', 0) or not ctx.get('maintenance'):
        return False
    cursor = state.get('cursor', '')
    rows = db.db.execute("""SELECT id,data FROM jobs WHERE status='verified'
        AND id>? AND json_extract(data,'$.archive52') IS NOT NULL
        AND json_extract(data,'$.media52') IS NOT NULL AND json_extract(data,'$.purged') IS NULL
        AND json_extract(data,'$.release56') IS NULL AND CAST(json_extract(data,'$.expires') AS BIGINT)<=?
        ORDER BY id LIMIT ?""", (cursor, now, BATCH)).fetchall()
    if not rows:
        if cursor:
            db.put(STATE, dict(state, cursor='', next=now + INTERVAL))
        return False
    if ctx['maintenance']() is not True:
        return False
    done = 0
    for key, raw in rows:
        job = None
        try:
            _window(ctx)
            job = json.loads(raw)
            need(job['id'] == key, 'Auftragskennung abweichend')
            _one(db, api, ctx, job, now)
            done += 1
        except (ValueError, KeyError, TypeError, IndexError, AttributeError, OSError):
            if isinstance(job, dict) and job.get('release56'):
                ctx['notify']('music-stage56-' + key, 'Unterbrochene Arbeitskopienbereinigung prüfen', 'critical')
    db.put(STATE, dict(at=now, next=now + INTERVAL, cursor=rows[-1][0] if len(rows) == BATCH else '',
                       released=done, held=len(rows) - done))
    return True
