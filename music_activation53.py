"""One explicit, receipt-bound WAV extension for an already tested intake.

Never replace the configuration or its hash. An import format is not an
approval to change an existing file, run a new source, or delete an original.
"""

import argparse
import json
import os
from pathlib import Path, PurePosixPath
import re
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


def archive_receipt(ctx, cfg, job, extension):
    """Check both the physical receipt and the independent media index entry."""
    import media48
    import music22

    proof, = job['evidence']
    action, = job['plan']['actions']
    sent, = job['body']['files']
    track, command = proof['track'], job['command']
    link = job['receipt'][str(track)]
    fid, target = link['id'], link['path']
    item = '-'.join(map(str, (command, track, fid)))
    source = proof['source40']
    recording = proof['recording40']
    key = digest(['archive52', proof['original'], recording])
    if not (
        job['status'] == 'verified' and job['archive52'] is True and job['config'] == digest(cfg)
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
    index = media48.get(ctx, 'music', 'Lidarr-Archiv', item)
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
        and checks['method'] == 'archive52' and checks['pcm_equal'] is True
        and checks['sha256'] == proof['original'] and checks['source'] == source
        and receipt['state'] == dict(command=command, mode='copy', path=target, at=job['verified40'])
        and receipt['mapping'] == mapping and mapping['track'] == track and mapping['file'] == fid
        and mapping['recording'] == recording and mapping['release'] == job['plan']['release']
        and mapping['artistId'] == job['row']['artistId'] and mapping['albumId'] == job['row']['albumId']
    ):
        return index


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
