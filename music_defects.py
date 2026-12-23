"""Reversible quarantine of a proven release. Never remove originals at the client."""

from music_audio import Review, digest, inventory, relative, sha256_file
from music_lidarr import positive, origin, request


def matched(entries, row):
    return [
        b
        for b in entries
        if b.get('artistId') == row['artistId']
        and b.get('sourceTitle') == row['title']
        and b.get('indexer') == row['indexer']
        and (b.get('albumIds') == [row['albumId']] or b.get('albumId') == row['albumId'])
    ]


def delete(api, route, params):
    cfg = api.cfg
    request(
        origin(cfg['url']) + '/api/v1/' + route,
        params,
        {'X-Api-Key': api.ctx['unseal'](cfg['secret'])},
        method='DELETE',
    )


def quarantine(db, api, ctx, job, now):
    from music22 import STAGE, DOWNLOADS, refresh, require_window

    cfg = db.config
    row, defect, plan = job['row'], job['defect'], job['plan']
    if (
        not cfg['block_defects']
        or db.get('tested') != digest(cfg)
        or not db.get('auto')
        or job.get('config') != digest(cfg)
        or not row.get('indexer')
        or not row.get('title')
        or len(plan['history']) != 1
        or not plan.get('mbid')
        or job.get('block_requested')
    ):
        raise Review('Arbeitskopie isoliert. Eindeutiger Freigabe- oder Herkunftsnachweis fehlt.')
    require_window(ctx)
    refresh(api, cfg, row)
    history = list(api.pages('history', downloadId=row['downloadId']))
    if not any(
        h.get('id') == plan['history'][0]
        and h.get('sourceTitle') == row['title']
        and h.get('data', {}).get('indexer') == row['indexer']
        for h in history
    ):
        raise Review('Herkunft nicht eindeutig. Keine Sperre.')
    path = STAGE / job['work'] / defect['copy']
    if path.is_symlink() or path.stat().st_nlink != 1 or sha256_file(path) != defect['hash']:
        raise Review('Isolierte Datei verändert')
    entries = inventory(DOWNLOADS, relative(row['outputPath'], cfg['inbox']), cfg)
    if api.plan(row, entries)['revision'] != plan['revision']:
        raise Review('Download inzwischen geändert. Keine Sperre.')
    prior = list(api.pages('blocklist'))
    if matched(prior, row):
        raise Review('Bereits gesperrt. Keine zweite Sperre.')
    refresh(api, cfg, row)
    require_window(ctx)
    job.update(block_requested=now)
    db.save(job, 'quarantine', 'Eindeutig belegter Defekt. Veröffentlichung wird isoliert.')
    delete(
        api,
        'queue/' + str(positive(row['id'])),
        {
            'removeFromClient': 'false',
            'blocklist': 'true',
            'skipRedownload': 'true',
            'changeCategory': 'false',
        },
    )
    found = matched(list(api.pages('blocklist')), row)
    if len(found) != 1 or found[0]['id'] in [item['id'] for item in prior]:
        raise Review('Sperre nicht eindeutig bestätigt. Keine Wiederholung oder Ersatzsuche.')
    job.update(block_id=positive(found[0]['id']), block_signature=digest(found[0]))
    db.save(job, 'quarantine', 'Veröffentlichung gesperrt. Original in SABnzbd erhalten.')
    if cfg['searches']:
        replacement(db, ctx, job, now)


def replacement(db, ctx, job, now):
    cfg = db.config
    if not (
        cfg['enabled']
        and cfg['searches']
        and cfg['block_defects']
        and job.get('block_id')
        and not job.get('replacement')
        and db.get('auto')
        and db.get('tested') == job['config'] == digest(cfg)
        and ctx['media_allowed']()
    ):
        raise Review('Ersatzsuche nicht freigegeben')
    album = positive(job['row']['albumId'])
    mbid = job['plan']['mbid']
    k = 'budget:' + digest([cfg['url'], cfg['category'], album])
    attempts = [t for t in db.get(k, []) if now - 86400 < t <= now]
    if len(attempts) >= cfg['searches'] or attempts and now - max(attempts) < cfg['search_delay']:
        ctx['notify']('music-replacement-' + str(album), 'Suchbudget oder Wartezeit für das Album erreicht')
        raise Review('Suchbudget oder Wartezeit erreicht. Ersatzsuche angehalten.')
    db.put(k, attempts + [now])
    event = digest([job['id'], job['block_id'], job['plan']['revision']])
    job['replacement'] = {'state': 'unknown', 'event': event}
    db.save(job, 'quarantine', 'Ersatzsuche über NeutArr vorgemerkt')
    response = ctx['replacement'](album, mbid, event)
    job['replacement'] = {'state': response['state'], 'id': response['id'], 'event': event}
    reason = {
        'done': 'Ersatzsuche durchgeführt',
        'running': 'Ersatzsuche läuft',
        'blocked': 'Ersatzsuche durch Wartung gesperrt',
        'failed': 'Ersatzsuche fehlgeschlagen',
    }
    db.save(job, 'quarantine', reason.get(response['state'], 'Ersatzsuche unbestätigt'))


def restore(db, api, ctx, job, block_id):
    if (
        job['status'] != 'quarantine'
        or not job.get('block_id')
        or block_id != job['block_id']
        or not ctx['media_allowed']()
        or job['config'] != digest(db.config)
    ):
        raise Review('Wiederherstellung nicht möglich. Profil, Sperre und Zeitfenster prüfen.')
    row = job['row']
    current = matched(list(api.pages('blocklist')), row)
    if len(current) != 1 or current[0]['id'] != block_id or digest(current[0]) != job['block_signature']:
        raise Review('Sperre geändert oder nicht eindeutig')
    delete(api, 'blocklist/' + str(positive(block_id)), {})
    if matched(list(api.pages('blocklist')), row):
        raise Review('Entfernung der Sperre nicht bestätigt')
    job.pop('block_id')
    db.save(
        job, 'stopped', 'Sperre aufgehoben. Original erhalten und Automatik für diesen Auftrag angehalten.'
    )
