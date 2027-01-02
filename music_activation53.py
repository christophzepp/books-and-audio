"""One explicit, receipt-bound WAV extension for an already tested intake.

Never replace the configuration or its hash. An import format is not an
approval to change an existing file, run a new source, or delete an original.
"""

import argparse
import contextlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3
import stat
import time

from music_audio import Review, digest, relative

KEY = 'music.wav53'
_SHA = re.compile('[0-9a-f]{64}')


class _IntakeProfile(dict):
    # This attribute is intentionally not a key in the stored configuration.
    # Watchers, source bindings, jobs and revocations retain their exact scopes.
    grant = None


def _positive(value):
    return type(value) is int and value > 0


def _hash(value):
    return isinstance(value, str) and _SHA.fullmatch(value) and value != '0' * 64


def _base(cfg):
    return (len(cfg.get('formats', ())) == 2 and set(cfg['formats']) == {'mp3', 'flac'}
            and all(cfg.get(k) is True for k in ('enabled', 'gate_confirmed', 'sole_owner'))
            and cfg.get('url') and cfg.get('secret'))


def bind(db):
    """Attach the grant only in memory. Loading a profile never scans media."""
    grant = db.get(KEY)
    cfg = db.config
    if not isinstance(grant, dict) or not _base(cfg):
        return
    scope = digest(cfg)
    if (grant.get('format') == 'wav' and grant.get('profile') == scope == db.get('tested')
            and _positive(grant.get('command')) and _positive(grant.get('at'))
            and _hash(grant.get('revision')) and _hash(grant.get('job'))
            and grant.get('seal') == digest({k: v for k, v in grant.items() if k != 'seal'})):
        db.config = _IntakeProfile(cfg)
        db.config.grant = grant


def revoke(db):
    if isinstance(db.config, _IntakeProfile):
        db.config.grant = None
    db.db.execute('DELETE FROM meta WHERE k=?', (KEY,))


def _grant(cfg):
    entry = getattr(cfg, 'grant', None)
    if entry and entry['profile'] == digest(cfg):
        return entry


def intake_formats(cfg):
    """Only import admission may use this. Writers and cleanup keep their rules."""
    base = cfg.get('formats', ())
    return [*base, 'wav'] if _grant(cfg) else base


def status(cfg):
    grant = _grant(cfg)
    return dict(active=bool(grant), command=grant['command'] if grant else None,
                formats=list(intake_formats(cfg)))


def _receipt(ctx, cfg, job):
    index = archive_receipt(ctx, cfg, job, '.wav')
    if index:
        return dict(job=job['id'], command=job['command'], evidence=digest([job, index['last_confirmed']]))


def copy_id72(method, checksum, recording, previous=None):
    base = digest([method, checksum, recording])
    if previous is None:
        return base
    if method != 'archive52' or not _hash(previous):
        raise Review('Ungültiger Verweis auf die frühere Übernahme')
    return digest(['resume72', base, previous])


def _copy_kind(job):
    if (job.get('archive52') is True) == ('queue60' in job):
        raise Review('Herkunft der Arbeitskopie unklar')
    return ('archive52', 'Lidarr-Archiv') if job.get('archive52') else ('queue60', 'Lidarr-Einzelimport')


def archive_receipt(ctx, cfg, job, extension):
    # A queue receipt never grants the WAV extension for the archive.
    if job.get('archive52') is True and 'queue60' not in job:
        return copy_receipt(ctx, cfg, job, extension)


def _copy_identity73(cfg, job, extension):
    """Validate the immutable copy identity, including on superseded jobs."""
    method, origin = _copy_kind(job)
    proof, = job['evidence']
    action, = job['plan']['actions']
    sent, = job['body']['files']
    track, command = proof['track'], job['command']
    link = job['receipt'][str(track)]
    fid, target = link['id'], link['path']
    item = '-'.join(map(str, (command, track, fid)))
    source = proof['source40']
    recording = proof['recording40']
    key = copy_id72(method, proof['original'], recording, job.get('previous72'))
    if not (
        job['status'] == 'verified' and job['config'] == digest(cfg)
        and key == job['id'] == job['manifest40'] == job['row']['downloadId']
        and all(_positive(n) for n in (track, command, fid, job['media52'], job['verified40']))
        and all(_hash(proof[k]) for k in ('original', 'copy', 'target40', 'pcm'))
        and isinstance(recording, str) and recording and len(job['receipt']) == 1
        and len(proof['stream40']) == 5 and proof['stream40'][0] == proof['pcm']
        and all(_positive(n) for n in proof['stream40'][1:])
        and job['body']['importMode'] == 'copy' and job['body']['replaceExistingFiles'] is False
        and 'downloadId' not in sent and sent['trackIds'] == [track]
        and action['track'] == track and action['old_id'] is None
        and action['file'] == proof['path'] == str(track) + extension
        and relative(sent['path'], cfg['stage']) == PurePosixPath(job['work']) / proof['path']
        and PurePosixPath(source).suffix.lower() == extension and not PurePosixPath(source).is_absolute()
        and '..' not in PurePosixPath(source).parts and relative(target, cfg['library']).suffix.lower() == extension
    ):
        return
    return method, origin, item, proof, track, command, fid, target, source, recording


def copy_receipt(ctx, cfg, job, extension, *, lookup=None):
    """Check both the physical receipt and the independent media index entry."""
    import media48
    import music22

    identity = _copy_identity73(cfg, job, extension)
    if not identity:
        return
    method, origin, item, proof, track, command, fid, target, source, recording = identity
    index = lookup(origin, item) if lookup else media48.get(ctx, 'music', origin, item)
    if not index:
        return
    receipt = index['last_confirmed']
    mapping = index['mapping']
    checks = index['checks']
    if (
        index['id'] == job['media52'] and index['present'] is True and index['confirmed'] is True
        and index['path'] == receipt['path'] == str(music22.LIBRARY / relative(target, cfg['library']))
        and index['fingerprint'] == receipt['fingerprint'] == proof['pcm']
        and index['checksum'] == receipt['checksum'] == proof['target40']
        and index['stamp'] == receipt['stamp'] and index['stamp'][2] > 0
        and checks['method'] == method and checks['pcm_equal'] is True
        and checks['sha256'] == proof['original'] and checks['source'] == source
        and receipt['state'] == dict(command=command, mode='copy', path=target, at=job['verified40'])
        and receipt['mapping'] == mapping and mapping['track'] == track and mapping['file'] == fid
        and mapping['recording'] == recording and mapping['release'] == job['plan']['release']
        and mapping['artistId'] == job['row']['artistId'] and mapping['albumId'] == job['row']['albumId']
    ):
        return index


@contextlib.contextmanager
def index_reader72(db):
    """One lazy, read-only index connection for a bounded page. Never open a media file."""
    import media48
    with contextlib.ExitStack() as stack:
        con = None

        def lookup(source, item, mid=None):
            nonlocal con
            if con is None:
                root = Path(db.index_root)
                path = root / 'media48' / 'media.sqlite'
                if not root.is_absolute() or root.is_symlink() or path.parent.is_symlink():
                    raise OSError('Unsicherer Indexpfad')
                try:
                    info = path.lstat()
                except FileNotFoundError:
                    return None
                if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                        or (path.parent.stat().st_mode | info.st_mode) & 0o077):
                    raise OSError('Ungültige Indexdatei')
                reader = stack.enter_context(contextlib.closing(
                    sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=.5)))
                reader.execute('PRAGMA trusted_schema=OFF')
                if reader.execute('PRAGMA user_version').fetchone()[0] != 1:
                    raise OSError('Indexversion prüfen')
                con = reader
            expected = media48.unpack(con.execute(
                media48.SELECT + 'WHERE kind=? AND source=? AND item=?', ('music', source, item)
            ).fetchone())
            if not expected and _positive(mid) and con.execute('SELECT 1 FROM media WHERE id=?', (mid,)).fetchone():
                raise Review('Indexnummer verweist auf einen anderen Eintrag')
            return expected
        yield lookup


def _direct_index72(db, job, lookup, *, include_purged=False):
    """Return a reason only for incomplete copy receipts. No write permission follows from this status."""
    import music22
    if (job.get('status') != 'verified' or (job.get('purged') and not include_purged)
            or not (job.get('archive52') or 'queue60' in job)):
        return ''
    if not music22.same_target71(db, job.get('config')):
        return 'profile_changed'
    try:
        _, origin = _copy_kind(job)
        proof, = job['evidence']
        track = proof['track']
        fid = job['receipt'][str(track)]['id']
        item = '-'.join(map(str, (job['command'], track, fid)))
        index = lookup(origin, item, job.get('media52'))
        if not index:
            return 'index_missing'
        if job.get('media52') and job['media52'] != index['id']:
            return 'index_conflict'
        # A missing pointer alone can be repaired, but never silently override
        # contradictory recording, file, or album evidence at that location.
        mapped = index.get('mapping') or {}
        expected = dict(track=track, recording=proof['recording40'], file=fid,
                        release=job['plan']['release'], artistId=job['row']['artistId'],
                        albumId=job['row']['albumId'])
        last = index.get('last_confirmed') or {}
        if any(k in binding and binding[k] != v for k, v in expected.items()
               for binding in (mapped, last.get('mapping') or {})):
            return 'index_conflict'
        if any(value and value != wanted for field, wanted in
               (('checksum', proof.get('target40')), ('fingerprint', proof.get('pcm')))
               for value in (index.get(field), last.get(field)) if wanted):
            return 'index_conflict'
        if not (index.get('present') and index.get('confirmed') and job.get('media52')):
            return 'index_missing'
        # Scheduling changes neither invalidate the read-only status nor extend cleanup grants.
        checked = dict(job, config=digest(db.config))
        if not copy_receipt(None, db.config, checked, Path(proof['path']).suffix,
                            lookup=lambda *_: index):
            return 'index_conflict'
        return ''
    except (OSError, sqlite3.Error):
        return 'index_unavailable'
    except (AttributeError, IndexError, TypeError, KeyError, ValueError):
        return 'index_conflict'


def _successor73(db, job, lookup):
    """Follow only confirmed archive retries pointing back to this exact job.

    File ID and tagged checksum can change. Audio, source digest, destination
    and edition must agree. Neither a loose recording match nor an unresolved
    retry is sufficient. Original evidence and retention dates are immutable.
    """
    proof, = job['evidence']
    base = copy_id72('archive52', proof['original'], proof['recording40'])
    pointer = db.get('music72.resume.' + base)
    if not _hash(pointer) or pointer == job['id']:
        return
    extension = Path(proof['path']).suffix

    def binding(item):
        # _direct_index72 already checked each job's same_target71 profile.
        # Scheduling changes are ignored only in this read-only comparison.
        checked = dict(item, config=digest(db.config))
        if (item.get('archive52') is not True or not _copy_identity73(db.config, checked, extension)
                or any(item.get(k) for k in ('rollback','defect','prep_error','undo','undo_for'))):
            raise Review('Archivbeleg nicht eindeutig')
        p, = item['evidence']
        return (p['original'], p['recording40'], p['pcm'], p['track'],
                item['row']['artistId'], item['row']['albumId'], item['plan']['release'],
                item['receipt'][str(p['track'])]['path'])

    expected = binding(job)
    latest = current = db.job(pointer)
    if not latest or latest.get('id') != pointer or _direct_index72(db, latest, lookup, include_purged=True):
        return
    seen = set()
    for _ in range(32):
        previous = current.get('previous72')
        if not _hash(previous) or previous in seen or binding(current) != expected:
            return
        seen.add(previous)
        prior = job if previous == job['id'] else db.job(previous)
        if (not prior or prior['id'] != previous or prior['command'] == current['command']
                or prior['work'] == current['work'] or prior['media52'] == current['media52']
                or not prior['verified40'] <= current['sent_at'] <= current['verified40']):
            return
        if previous == job['id']:
            return latest
        if _direct_index72(db, prior, lookup, include_purged=True) != 'index_missing':
            return
        current = prior


def index_details73(db, job, lookup=None, *, include_purged=False):
    if lookup is None:
        with index_reader72(db) as reader:
            return index_details73(db, job, reader, include_purged=include_purged)
    issue = _direct_index72(db, job, lookup, include_purged=include_purged)
    if issue == 'index_missing' and job.get('archive52') is True:
        try:
            replacement = _successor73(db, job, lookup)
            if replacement:
                return '', replacement
        except (OSError, sqlite3.Error):
            return 'index_unavailable', None
        except (AttributeError, IndexError, TypeError, KeyError, ValueError):
            return 'index_conflict', None
    return issue, None


def index_state72(db, job, lookup=None, *, include_purged=False):
    return index_details73(db, job, lookup, include_purged=include_purged)[0]


def _preview(db, ctx):
    import music_auto45
    import music_pipeline46
    import music_watch45
    from music_batch43 import policy

    cfg = db.config
    if not _base(cfg) or db.get('tested') != digest(cfg) or db.get('auto') is not True:
        raise Review('Aktives, getestetes MP3- und FLAC-Profil erforderlich')
    if reason := music_auto45._requirements(db):
        raise Review(reason)
    monitor = db.get(music_watch45.KEY, {})
    if monitor and monitor.get('scope') != music_watch45._environment(db):
        raise Review('Überwachungsprofil ist nicht mehr aktuell')
    if music_pipeline46.settings(db)[1] or db.get('imports25.run'):
        raise Review('Musikablauf prüfen oder offene Verarbeitung abwarten')
    for job in db.jobs("status='verified' AND json_extract(data,'$.media52') IS NOT NULL", limit=500):
        try:
            proof = _receipt(ctx, cfg, job)
        except (ValueError, KeyError, TypeError, IndexError, AttributeError):
            continue
        if proof:
            revision = digest([KEY, digest(cfg), proof, db.get('pause50'), monitor, policy(db),
                               db.get(music_pipeline46.KEY), db.get('inputs'), db.get('clients')])
            return dict(revision=revision, profile=digest(cfg), format='wav', **proof)
    raise Review('Kein bestätigter WAV-Import mit Tonvergleich für das aktuelle Profil')


def run(ctx, *, confirm=None):
    """Preview by default. Only the exact preview revision authorizes the additive grant."""
    import music22
    import pgmodules31

    root = Path(ctx['root'])
    if not root.is_absolute() or not pgmodules31.present(root / 'music.sqlite'):
        raise Review('Bestehenden Musikzustand prüfen')
    with music22.database(ctx) as db, db.db:
        db.db.execute('BEGIN IMMEDIATE')
        if db.config != music22.DEFAULT | db.get('config', {}):
            raise Review('Musikprofil hat sich geändert')
        active = _grant(db.config)
        if active:
            return dict(status(db.config), state='active', revision=active['revision'])
        plan = _preview(db, ctx)
        if confirm is None:
            return dict(state='preview', formats=[*db.config['formats'], 'wav'],
                        command=plan['command'], revision=plan['revision'])
        if not isinstance(confirm, str) or confirm != plan['revision']:
            raise Review('WAV-Vorschau veraltet, bitte erneut prüfen')
        grant = dict(plan, at=int(time.time()))
        db.put(KEY, dict(grant, seal=digest(grant)))
        bind(db)
        if not _grant(db.config):
            raise Review('WAV-Freigabe nicht bestätigt')
        return dict(status(db.config), state='activated', revision=plan['revision'])


def main():
    parser = argparse.ArgumentParser(description='WAV zusätzlich für bestätigte Musikimporte zulassen')
    parser.add_argument('--confirm', help='Revision der vorigen Vorschau')
    args = parser.parse_args()
    os.umask(0o077)
    try:
        # Keep the profile type identical when invoked with python -m.
        from music_activation53 import run as activate
        result = activate({'root': os.getenv('BA22_ROOT', '/admin-state/automation22')}, confirm=args.confirm)
        print(json.dumps(result, ensure_ascii=False))
    except Review as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
