"""Reversible quarantine of a proven release. Never remove originals at the client."""

from music_audio import Review, digest, inventory, relative, sha256_file
from music_lidarr import positive, origin, request, Lidarr
import music_blocks32 as blocks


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


def release_offer(db,api,ctx,job):
    """Only one exact failed Lidarr release with retained client data may be blocked."""
    from music22 import refresh, require_window
    cfg,row = db.config,job['row']
    if (not cfg['block_defects'] or db.get('tested')!=digest(cfg) or not db.get('auto')
            or job.get('config')!=digest(cfg) or db.pending() or job.get('work')
            or job.get('block_requested') or job.get('command') or job.get('body')
            or not row.get('indexer') or not row.get('title') or not row.get('downloadId')):
        raise Review('Freigabe, Testimport und Herkunft der Veröffentlichung prüfen')
    require_window(ctx)
    blocks.check(db, row, api=api)
    refresh(api,cfg,row)
    history=[e for e in api.pages('history',downloadId=row['downloadId'])
             if e.get('eventType')=='grabbed' and e.get('downloadId')==row['downloadId']]
    if (len(history)!=1 or history[0].get('artistId')!=row['artistId'] or history[0].get('albumId')!=row['albumId']
            or history[0].get('sourceTitle')!=row['title'] or (history[0].get('data') or {}).get('indexer')!=row['indexer']):
        raise Review('Keine eindeutige Downloadhistorie')
    if matched(list(api.pages('blocklist')),row):
        raise Review('Veröffentlichung bereits gesperrt')
    artist=api.get('artist/'+str(positive(row['artistId'])))
    if artist.get('id')!=row['artistId'] or set(artist.get('tags',[])) & set(cfg['protected_tags']):
        raise Review('Geschützter Künstler')
    album,release,_,_=api.album(row)
    if not release.get('foreignReleaseId') or not album.get('foreignAlbumId'):
        raise Review('Kennung der Ausgabe fehlt')
    api.check_idle()
    offer=dict(album=str(album['title'])[:200],artist=str(artist['artistName'])[:200],
               indexer=str(row['indexer'])[:120],history=[positive(history[0]['id'])],
               tracks=[],issues=[],incoming=[],actions=[],missing=[],
               release=positive(release['id']),mbid=release['foreignReleaseId'],group=album['foreignAlbumId'])
    return dict(offer,revision=digest([cfg,row,offer]))


def manual_block(db,api,ctx,job,offer,now):
    from music22 import refresh, require_window
    current=release_offer(db,api,ctx,job)
    if current!=offer:
        raise Review('Sperrvorschlag hat sich geändert')
    row=job['row']
    queue_id=positive(row['id'])
    refresh(api,db.config,row)
    require_window(ctx)
    job.update(block_requested=now,manual_block=True,plan=offer)
    db.save(job,'quarantine','Manuelle Sperre angefordert. Empfang noch unbestätigt.')
    try:
        delete(api,'queue/'+str(queue_id),dict(removeFromClient='false',blocklist='true',
                                             skipRedownload='true',changeCategory='false'))
        found=matched(list(api.pages('blocklist')),row)
        if len(found)!=1:
            raise Review('Sperre nicht bestätigt')
        job.update(block_id=positive(found[0]['id']),block_signature=digest(found[0]))
    except Exception:
        raise Review('Sperrstatus unklar. In Lidarr prüfen. Keine automatische Wiederholung.') from None
    db.save(job,'quarantine','Manuelle Sperre bestätigt. Die Dateien bleiben im Client erhalten.')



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
    blocks.check(db, row, api=api)
    if blocks.local_policy(db, ctx, row, defect=True, api=api):
        raise Review('Lokale Sperrregel aktiv. Defekt bis zur Importpflege isoliert.')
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
        replacement(db, ctx, job, now, api=api)


def replacement(db, ctx, job, now, *, api=None):
    cfg = db.config
    if not (
        cfg['enabled']
        and cfg['searches']
        and cfg['sole_owner']
        and cfg['gate_confirmed']
        and job['status']=='quarantine'
        and not db.pending()
        and cfg['block_defects']
        and job.get('block_id')
        and not job.get('replacement')
        and db.get('auto')
        and db.get('tested') == job['config'] == digest(cfg)
        and ctx['media_allowed']()
    ):
        raise Review('Ersatzsuche nicht freigegeben')
    album = positive(job['row']['albumId'])
    if album in blocks.reserved(db):
        raise Review('Ersatzsuche kann eine lokal gesperrte Veröffentlichung erneut laden.')
    release_id = job['plan']['mbid']
    group = job['plan'].get('group')
    if not group or not release_id:
        raise Review('Fehlende Kennung der Albumgruppe oder Ausgabe')
    k = 'budget:' + digest([cfg['url'], cfg['category'], album])
    attempts = [t for t in db.get(k, []) if now - 86400 < t <= now]
    if len(attempts) >= cfg['searches'] or attempts and now - max(attempts) < cfg['search_delay']:
        ctx['notify']('music-replacement-' + str(album), 'Suchbudget oder Wartezeit für das Album erreicht')
        raise Review('Suchbudget oder Wartezeit erreicht. Ersatzsuche angehalten.')
    quota = db.get('discovery-limits', dict(count=3, seconds=3600))
    recent = [r for r in db.get('discovery-searches', []) if now-r['stamp'] < max(quota['seconds'],86400)]
    running = [r for r in recent if now-r['stamp'] < quota['seconds']]
    if (len(running) >= quota['count'] or any(r['id']==group for r in running)
            or (db.get('sniperLast23') or {}).get('uncertain')):
        raise Review('Gemeinsames Suchlimit oder ungeklärter Suchauftrag')
    api = api or Lidarr(cfg,ctx)
    row = job['row']
    current = matched(list(api.pages('blocklist')),row)
    if (len(current)!=1 or current[0].get('id')!=job['block_id']
            or digest(current[0])!=job.get('block_signature')):
        raise Review('Sperre geändert oder nicht eindeutig')
    record, release, tracks, _ = api.album(row)
    artist = api.get('artist/'+str(positive(row['artistId'])))
    if (artist.get('id')!=row['artistId'] or artist.get('monitored') is not True
            or set(artist.get('tags',[])) & set(cfg['protected_tags'])
            or record.get('monitored') is not True or record.get('foreignAlbumId')!=group
            or release.get('foreignReleaseId')!=release_id or release.get('id')!=job['plan']['release']
            or not any(t.get('hasFile') is False and not t.get('trackFileId') for t in tracks)):
        raise Review('Ausgabe, fehlende Titel oder Überwachung nicht bestätigt')
    excluded = {e['foreignId'].lower() for e in api.get('importlistexclusion')}
    if (not artist.get('foreignArtistId') or artist['foreignArtistId'].lower() in excluded or group.lower() in excluded
            or any(t.get('albumId')==album or t.get('downloadId')==row['downloadId'] for t in api.queue())):
        raise Review('Suchausschluss oder laufender Download für dieses Album')
    api.check_idle()
    if not ctx['media_allowed']():
        raise Review('Medienfenster geschlossen')
    # Commit the attempt first. A timeout, process loss or missing receipt cannot be retried implicitly.
    db.put(k, attempts + [now])
    db.put('discovery-searches',recent+[dict(stamp=now,id=group)])
    event = digest([job['id'], job['block_id'], job['plan']['revision']])
    job['replacement'] = {'state': 'unknown', 'event': event}
    db.save(job, 'quarantine', 'Ersatzsuche an Lidarr vorgemerkt. Empfang noch unbestätigt.')
    try:
        response = api.call('command', data=dict(name='AlbumSearch',albumIds=[album]))
        command = positive(response['id'])
    except Exception:
        raise Review('Ersatzsuche unbestätigt. Lidarr prüfen. Keine automatische Wiederholung.') from None
    job['replacement'] = dict(state='sent',id=command,event=event)
    db.save(job, 'quarantine', f'Lidarr hat den Suchauftrag {command} angenommen.')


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
