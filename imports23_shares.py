"""Opt-in share refresh based on Lidarr Cleaner's apps.py Slskd.rescan_shares contract.

A separate permission binds one slskd profile to one music library. Only confirmed
imports cause new work. Never start a scan just because this setting was enabled.
"""

from music_audio import Review, digest
import music_lidarr

KEY = 'imports23_shares'


def profile(db):
    cfg = db.get('discovery', {}).get('slskd') or {}
    return cfg, digest([cfg, db.config])


def settings(db, p=None):
    cfg, scope = profile(db)
    saved = db.get(KEY, {})
    ready = bool(
        cfg.get('secret') and cfg.get('url') and db.config['enabled'] and db.config['recommendations']
    )
    active = bool(ready and saved.get('scope') == scope)
    revision = digest([scope, saved])
    if p is None:
        return dict(
            ready=ready,
            enabled=active,
            revision=revision,
            delay=saved.get('delay', 900),
            state=saved.get('state', 'idle') if active else 'disabled',
            count=saved.get('count', 0) if active else 0,
            due=saved.get('due') if active else None,
            at=saved.get('at') if active else None,
        )
    if p.get('revision') != revision or type(p.get('enabled')) is not bool:
        raise Review('Freigaben oder Profil geändert, Einstellungen neu laden')
    if not p['enabled']:
        db.put(KEY, {})
    else:
        delay = p.get('delay')
        if type(delay) is not int or not 60 <= delay <= 86400:
            raise Review('Wartezeit von 60 bis 86.400 Sekunden eingeben')
        if not ready or p.get('confirm') is not True:
            raise Review('slskd unter Empfehlungen einrichten und Neuprüfung aller Freigaben bestätigen')
        new = dict(saved) if active else {'state': 'idle'}
        if new['state'] == 'waiting':
            new['due'] = new['imported'] + delay
        db.put(KEY, dict(new, scope=scope, delay=delay))
    return settings(db)


def mark_verified(db, job, now):
    saved = db.get(KEY, {})
    if not saved or job['status'] != 'verified' or job.get('config') != digest(db.config):
        return
    if not settings(db)['enabled']:
        db.put(KEY, {})
        return
    if saved.get('job') == job['id']:
        return
    count = saved['count'] + 1 if saved['state'] == 'waiting' else 1
    db.put(
        KEY,
        dict(saved, state='waiting', count=count, imported=now, due=now + saved['delay'], job=job['id']),
    )


def tick(db, ctx, now):
    current = db.get(KEY, {})
    if current.get('state') != 'waiting':
        return
    if not settings(db)['enabled']:
        db.put(KEY, {})
        return
    if now < current['due'] or db.pending() or not ctx['media_allowed']():
        return
    job = db.job(current['job'])
    if not job or job['status'] != 'verified' or job.get('config') != digest(db.config):
        db.put(KEY, dict(current, state='cancelled', due=None))
        return
    cfg, _ = profile(db)
    update = dict(current, state='unknown', due=None, at=now)
    db.put(KEY, update)
    try:
        code = music_lidarr.request(
            music_lidarr.origin(cfg['url']) + '/api/v0/shares',
            {},
            {'X-API-Key': ctx['unseal'](cfg['secret'])},
            method='PUT',
            status_only=True,
        )
        if code in (200, 201, 202, 204):
            update['state'] = 'requested'
        elif code == 409:
            update['state'] = 'busy'
        elif code in (401, 403):
            update['state'] = 'denied'
        else:
            update['state'] = 'failed'
        db.put(KEY, update)
    except Exception:
        # Never publish exception details, credentials or paths of shared media.
        pass
    if update['state'] not in ('requested', 'busy'):
        ctx['notify'](
            'music-shares', 'slskd · Neuprüfung nicht bestätigt. Freigabestatus in Musik prüfen.', 'info'
        )
