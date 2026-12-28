"""Opt-in discovery and library care. Scheduling consumes only the music worker's idle slot."""
from datetime import datetime, timezone
import discovery25_cache as files
import random
import time

from music22 import require_window
from music_audio import Review, digest
from music_lidarr import positive
from music_discovery import native_album
from music_sources22 import signature

DEFAULT = dict(enabled=False, missing=True, partial=True, cutoff=False, count=1, minutes=180,
               cache_days=7, queue_limit=10, recent_days=30, cache='persistent', queue_status='all', cache_dir='')
BOUNDS = dict(count=(1, 10), minutes=(5, 43200), cache_days=(1, 365),
              queue_limit=(1, 2000), recent_days=(0, 365))
_memory = {}


def auto(db):
    return bool(db.config['enabled'] and db.config['gate_confirmed'] and db.config['sole_owner']
                and db.get('tested') == digest(db.config) and db.get('auto') is True)


def state(db):
    raw = db.get('sniper23', {})
    active = raw.get('scope') == digest(db.config)
    return dict(plan=DEFAULT|raw['plan'] if active else DEFAULT, revision=digest([db.config, raw, db.get('sniperLast23')]),
                last=db.get('sniperLast23') if active else None, enabled=db.config['enabled'],
                changed=bool(raw and not active), ready=auto(db))


def configure(db, p):
    cfg = p.get('plan')
    if isinstance(cfg,dict):
        cfg={'cache_dir':'',**cfg}
        files.directory(cfg['cache_dir'])
    if not isinstance(cfg, dict) or set(cfg) != set(DEFAULT) or p.get('revision') != state(db)['revision']:
        raise Review('Suchplan erneut laden')
    for key, value in cfg.items():
        if type(value) is not type(DEFAULT[key]) or (
                key in BOUNDS and not BOUNDS[key][0] <= value <= BOUNDS[key][1]):
            raise Review('Ungültiger Suchplan')
    if cfg['queue_status'] not in ('active', 'all','downloading','queued','warning','incomplete','albums','downloads') or cfg['cache'] not in ('memory', 'persistent'):
        raise Review('Zählweise und Speicherart prüfen')
    if cfg['enabled']:
        if not (p.get('confirm') is True and auto(db) and any(cfg[k] for k in ('missing', 'partial', 'cutoff'))):
            raise Review('Audioprüfung, alleinige Zuständigkeit, Testimport und Automatik erforderlich')
    last = db.get('sniperLast23') or {}
    if last.get('uncertain') and cfg['enabled'] and p.get('checked') is not True:
        raise Review('Unbestätigten Auftrag zuerst in Lidarr prüfen')
    db.put('sniper23', dict(plan=cfg, scope=digest(db.config)))
    if not last.get('uncertain') or p.get('checked') is True:
        db.put('sniperLast23', None)
    return state(db)


def candidate(row, cfg, kind, plan, excluded, queued, now):
    album = native_album(row, cfg)
    if (not album['monitored'] or album['localId'] in queued or album['id'].lower() in excluded
            or album['artistId'].lower() in excluded):
        return
    try:
        age = now - datetime.fromisoformat(row['releaseDate'][:10]).replace(tzinfo=timezone.utc).timestamp()
    except (KeyError, TypeError, ValueError):
        return
    if age < 0:
        return
    if kind == 'missing':
        total, count = album['total'], album['tracks']
        if type(count) is not int or type(total) is not int or not 0 <= count < total:
            return
        kind = 'partial' if count else 'missing'
    if plan[kind]:
        return dict(album, kind=kind, recent=age < plan['recent_days'] * 86400)


def history(db,ctx,plan,key,cache=None):
    if plan['cache']=='memory':
        if cache is not None:_memory[key]=cache
        return _memory.get(key,{})
    if plan.get('cache_dir'):
        return files.content(ctx,plan['cache_dir'],'search-'+digest(key)[:32],cache)
    if cache is not None:db.put(key,cache)
    return db.get(key,{})


def plan_search(db, api, ctx, plan, now):
    require_window(ctx)
    if not db.config['enabled']:
        raise Review('Lidarr zuerst aktivieren')
    queue = api.queue()
    queued = {row.get('albumId') for row in queue}
    import music_blocks32
    queued.update(music_blocks32.reserved(db))
    n = len(queue) if plan['queue_status'] == 'all' else sum(
        str(row.get('status', '')).lower() in ('queued', 'downloading') for row in queue)
    if plan['queue_status'] in ('downloading','queued'):
        n=sum(str(r.get('status','')).lower()==plan['queue_status'] for r in queue)
    if plan['queue_status']=='warning':
        n=sum(str(r.get('status','')).lower()=='warning' or str(r.get('trackedDownloadStatus','')).lower()=='warning' for r in queue)
    if plan['queue_status']=='incomplete':
        n=sum(str(r.get('status','')).lower()!='completed' for r in queue)
    if plan['queue_status'] in ('albums','downloads'):
        field='albumId' if plan['queue_status']=='albums' else 'downloadId'
        n=len({r.get(field) or ('unknown',i) for i,r in enumerate(queue)})
    if n >= plan['queue_limit']:
        return [], 'Warteschlange voll'
    quota = db.get('discovery-limits', dict(count=3, seconds=3600))
    recent = [r for r in db.get('discovery-searches', []) if now-r['stamp'] < quota['seconds']]
    available = min(plan['count'], quota['count'] - len(recent), plan['queue_limit'] - n)
    if available <= 0:
        return [], 'Gemeinsames Suchlimit erreicht'
    waiting = {r['id'].lower() for r in recent}
    cache_key = 'sniperCache23:' + signature(db)
    cache = history(db,ctx,plan,cache_key)
    waiting.update(k.lower() for k, stamp in cache.items() if now - stamp < 86400*plan['cache_days'])
    waiting.update(x['foreignId'].lower() for x in api.get('importlistexclusion'))
    pool = {}
    for kind in ('missing', 'cutoff'):
        if not (plan[kind] or kind == 'missing' and plan['partial']):
            continue
        require_window(ctx)
        # One first and one rotating page, with duplicate suppression across lists.
        page_size = 100
        def page(number):
            return api.get('wanted/'+kind, page=number, pageSize=page_size, includeArtist='true',
                           monitored='true', sortKey='releaseDate', sortDirection='descending')
        first = page(1)
        pages = [first]
        total = min(1000, (first['totalRecords'] + page_size - 1) // page_size)
        if total > 1:
            pages.append(page(2 + int(now // (plan['minutes']*60)) % (total-1)))
        for section in pages:
            for row in section['records'][:page_size]:
                try:
                    record = candidate(row, db.config, kind, plan, waiting, queued, now)
                    if record:
                        pool[record['id']] = record
                except (ValueError, KeyError, TypeError, AttributeError):
                    continue
    choices = list(pool.values())
    random.SystemRandom().shuffle(choices)
    choices.sort(key=lambda x: not x['recent'])
    return choices[:available], 'Geeignete Alben' if choices else 'Keine geeigneten Alben'


def tick(db, api, ctx):
    """No background scan when disabled or outside the maintenance window. No blind resend."""
    current = state(db)
    plan = current['plan']
    if not plan['enabled'] or not current['ready'] or db.pending() or not ctx['media_allowed']():
        return False
    now = int(time.time())
    last = current['last'] or {}
    if last.get('uncertain') or now-last.get('at', 0) < plan['minutes']*60:
        return False
    record = dict(at=now, note='Suche wird geprüft', rows=[])
    db.put('sniperLast23', record)
    try:
        choices, note = plan_search(db, api, ctx, plan, now)
        record.update(note=note, rows=choices)
        if choices:
            ids = [row['localId'] for row in choices]
            if len(set(ids)) != len(ids):
                raise Review('Albumkennung nicht eindeutig')
            for row in choices:
                actual = native_album(api.get('album/'+str(row['localId'])), db.config)
                if any(row[k] != v for k, v in actual.items()):
                    raise Review('Album wurde geändert')
            api.check_idle()
            require_window(ctx)
            # Charge before dispatch. Include the same quota as interactive release searches.
            cache_key = 'sniperCache23:' + signature(db)
            cache = history(db,ctx,plan,cache_key)
            cache = {k:v for k,v in cache.items() if now-v < 86400*plan['cache_days']}
            cache.update({r['id']:now for r in choices})
            history(db,ctx,plan,cache_key,cache)
            recent = [e for e in db.get('discovery-searches', []) if now-e['stamp'] < 86400]
            db.put('discovery-searches', recent+[dict(id=r['id'], stamp=now) for r in choices])
            record.update(uncertain=True, note='Lidarr-Auftrag unbestätigt. Verlauf vor Fortsetzung prüfen.')
            db.put('sniperLast23', record)
            response = api.call('command', data=dict(name='AlbumSearch', albumIds=ids))
            command = positive(response['id'])
            if response.get('status') not in ('queued','started','completed'):
                raise Review('Lidarr-Auftrag unbestätigt')
            record.update(uncertain=False, command=command, note='Suchauftrag an Lidarr übergeben')
    except (OSError, RuntimeError, TypeError, KeyError, AttributeError, ValueError) as exc:
        if not record.get('uncertain'):
            record['note'] = str(exc) if isinstance(exc, Review) else 'Lidarr oder Suchkriterien prüfen'
    db.put('sniperLast23', record)
    return True


def handle(db, api, ctx, action, p):
    if action=='state':
        return state(db)
    if action=='save':
        return configure(db, p)
    if action=='preview':
        rows, note = plan_search(db, api, ctx, state(db)['plan'], int(time.time()))
        return dict(rows=rows, note=note)
    if action.startswith('peer_'):
        import discovery23_sources as sources
        if action.startswith('peer_batch_'):
            import discovery25_peer
            return discovery25_peer.handle(db,ctx,action[11:],p)
        if action=='peer_state':
            return sources.peer_state(db)
        if action=='peer_terms':
            return dict(terms=sources.terms(p))
        if action=='peer_start':
            return sources.start(db,ctx,p)
        if action=='peer_results':
            return sources.results(db,ctx,p)
    if action.startswith('studio_'):
        import discovery24
        return discovery24.handle(db,api,ctx,action[7:],p)
    if action.startswith('pow_'):
        import discovery23_powarr
        return discovery23_powarr.handle(db, api, ctx, action[4:], p)
    if action.startswith('tubi_'):
        import discovery23_tubifarry
        return discovery23_tubifarry.handle(db, api, ctx, action[5:], p)
    raise Review('Unbekannte Funktion für Musik')
