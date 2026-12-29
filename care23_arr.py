"""Read-only, serialized queue diagnostics across the configured Arr services.

Each step runs under the existing music lock. No Arr runtime, progress record,
search, download, blocklist or import is changed by a diagnostic sweep.
"""
import pgmodules31
from collections import Counter
import contextlib
import os
from pathlib import Path
import secrets
import stat
import time
from urllib.parse import urlsplit

import care23
import cleanup22
import music_care as care
from music_audio import Review, digest, norm
from music_lidarr import origin

PLAN = 'care.arr.plan'
LAST = 'care.arr.samples'
MAX_AGE = 600
LIMIT = 500
TOTAL = 2000
CATEGORY_FIELDS = dict(
    lidarr=('musiccategory',), sonarr=('tvcategory', 'seriescategory'),
    radarr=('moviecategory', 'moviescategory'), readarr=('bookcategory', 'bookscategory'),
)


def _sources(db, ctx):
    """Revision-bound handles. Preserve the ACL and avoid duplicating API keys."""
    candidates = {}
    if pgmodules31.present(Path(ctx['root'])/'care22.sqlite'):
        for service, stamp in care.profile_scopes(ctx).items():
            if service in care.ARR:
                candidates['care/' + service] = (service, 'Bibliothekspflege', stamp, None)
    cfg = db.config
    if cfg.get('enabled') and cfg.get('url') and cfg.get('secret'):
        candidates['music/lidarr'] = ('lidarr', 'Musikimport', digest(cfg), cfg)
    if 'care/readarr' not in candidates:
        # Reuse the series import access only when no scoped media-care account exists.
        base = os.getenv('SERIES_READARR_ORIGIN')
        location = os.getenv('SERIES_READARR_KEY_FILE')
        if base and location and Path(location).is_absolute():
            try:
                address = origin(base)
                st = Path(location).lstat()
                if stat.S_ISREG(st.st_mode) and 0 < st.st_size <= 4096:
                    stamp = digest([address, location, st.st_dev, st.st_ino, st.st_ctime_ns, st.st_size])
                    candidates['series/readarr'] = ('readarr', 'Hörspielimport', stamp,
                                                     dict(url=address, key_file=location))
            except (OSError, ValueError):
                pass
    if ctx.get('ops') is not None:
        import arr23
        settings = ctx['ops'].get(arr23.CONFIG, arr23.DEFAULT)
        if settings.get('enabled'):
            for ident, profile in arr23._instances(settings['services']):
                service, _, name = ident.partition('/')
                if (service in care.ARR and profile.get('api_key') and
                        service not in settings.get('links', {})):
                    candidates['tool/' + ident] = (service, 'Werkzeuge' + (' · ' + name if name else ''),
                                                   settings['revision'], profile)
    return candidates


def _resolve(ctx, selected):
    service, source, stamp, item = selected
    if item is None:
        result, rev = care._profile(ctx, service)
        if rev != stamp:
            raise Review('Dienstprofil geändert')
        return result
    if source == 'Musikimport':
        return dict(url=item['url'], key=ctx['unseal'](item['secret']), users=[],
                    tags=[str(t) for t in item.get('protected_tags', [])])
    if source == 'Hörspielimport':
        with os.fdopen(os.open(item['key_file'], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as f:
            st = os.fstat(f.fileno())
            if digest([item['url'], item['key_file'], st.st_dev, st.st_ino, st.st_ctime_ns, st.st_size]) != stamp:
                raise Review('Readarr-Zugang geändert')
            key = f.read(4096).decode('ascii').strip()
            if not _valid(key, 4096):
                raise Review('Readarr-Zugang prüfen')
        return dict(url=item['url'],key=key,users=[],tags=[])
    import arr23
    arr23._media(ctx, dict(enabled=True, services={service: item}))
    return dict(url=item['url'], key=item['api_key'], users=[], tags=[])


def _revision(db, sources):
    profile_ids = {k: v[2] for k, v in sources.items()}
    return digest([profile_ids, db.config['stalled'], db.config['interval'],
                   db.get('care.rules', care23.RULES), db.get('cleanup.config', cleanup22.DEFAULT)])


def _label(entry):
    return care.SERVICES[entry[0]] + ' · ' + entry[1]


def _listing(db, sources, revision):
    prior = db.get(LAST, {})
    categories = prior.get('categories', {}) if prior.get('revision') == revision else {}
    rows = []
    for key, entry in sorted(sources.items()):
        default = db.config['category'] if key == 'music/lidarr' else ''
        rows.append(dict(id=key, title=_label(entry), category=categories.get(key, default)))
    result = dict(sources=rows, revision=revision, interval=db.config['interval'])
    active = db.get(PLAN, {})
    if active and active['revision'] == revision and 0 <= time.time()-active['at'] <= MAX_AGE:
        result['pending'] = _progress(active, sources)
    return result


def _gate(ctx):
    if not ctx['media_allowed']():
        raise Review('Die Warteschlangenprüfung wartet auf das Medienfenster')


def _valid(value, limit=120):
    return isinstance(value, str) and value.strip() == value and 0 < len(value) <= limit and value.isprintable()


def _start(db, ctx, p, sources, revision, now):
    if p.get('revision') != revision:
        raise Review('Profile oder Prüfregeln geändert. Quellen neu laden.')
    existing = db.get(PLAN, {})
    if existing and existing['revision'] == revision and 0 <= now - existing['at'] <= MAX_AGE:
        raise Review('Eine Arr-Prüfung läuft bereits. Der Auftrag endet nach spätestens zehn Minuten.')
    selection = p.get('selection')
    if not isinstance(selection, list) or not 1 <= len(selection) <= 8:
        raise Review('Ein bis acht Dienstprofile auswählen')
    categories = {}
    for pick in selection:
        if not isinstance(pick, dict):
            raise Review('Profil prüfen')
        key, category = pick.get('id'), pick.get('category')
        if not _valid(key) or key in categories or key not in sources or not _valid(category):
            raise Review('Pro Dienstprofil genau eine Kategorie angeben')
        if key == 'music/lidarr' and category != db.config['category']:
            raise Review('Für den Musikimport gilt die dort eingestellte Kategorie')
        categories[key] = category
    _gate(ctx)
    ticket = secrets.token_hex(18)
    plan = dict(at=now, token=ticket, revision=revision, categories=categories, batches=[])
    db.put(PLAN, plan)
    return _progress(plan, sources)


def _progress(plan, sources):
    names = list(plan['categories'])
    done = len(plan['batches'])
    return dict(done=False, token=plan['token'], index=done, total=len(names), current=_label(sources[names[done]]))


def _categories(fetch, service, *, read_only=False):
    """Fallback for Arr versions omitting category in QueueResource."""
    result = {}
    profiles = fetch('downloadclient')
    if not isinstance(profiles, list) or len(profiles) > 200:
        return {}
    wanted = ('category', *CATEGORY_FIELDS[service])
    for profile in profiles:
        name = profile.get('name')
        if not _valid(name) or profile.get('enable') is False:
            continue
        fields = wanted
        # Bookshelf, Readarr and Chaptarr may expose SAB categories under
        # different media labels. Never expand a live action's scope this way.
        if read_only and service == 'readarr' and profile.get('enable') is True:
            fields += ('musiccategory', 'audiobookcategory', 'ebookcategory')
        choices = [f.get('value') for f in profile.get('fields', [])
                   if str(f.get('name', '')).casefold() in fields and f.get('value') not in ('', None)]
        if not all(_valid(value) for value in choices):
            result[name] = None
            continue
        result[name] = choices[0] if name not in result and len(set(choices)) == 1 else None
    return result


def _queue(fetch):
    size, seen = None, set()
    for page in range(1, LIMIT // 100 + 1):
        obj = fetch('queue', page=page, pageSize=100, sortKey='id', sortDirection='ascending')
        rows, total = obj['records'], obj['totalRecords']
        if (not isinstance(rows, list) or len(rows) > 100 or type(total) is not int
                or not 0 <= total <= LIMIT or size is not None and total != size or obj.get('page', page) != page):
            raise Review('Liste zu groß oder während der Prüfung geändert')
        size = total
        for row in rows:
            if type(row.get('id')) is not int or row['id'] <= 0 or row['id'] in seen:
                raise Review('Instabile Warteschlange')
            seen.add(row['id'])
            yield row
        if len(seen) == total:
            return
        if len(seen) > total or not rows:
            break
    raise Review('Unvollständige Warteschlange')


def _shielded(row, cfg):
    entries = [row] + [row[key] for key in ('artist', 'series', 'movie', 'author', 'album', 'episode', 'book')
                       if isinstance(row.get(key), dict)]
    if cfg.get('tags') and not any('tags' in e for e in entries):
        return True
    if cfg.get('users') and not any(e.get('userId') is not None or e.get('accountID') is not None
                                    or e.get('requestedBy') for e in entries):
        return True
    return any(care.protected(e, cfg) for e in entries)


def _sample(row, cfg, category, fallback, rules, options):
    """Strip raw IDs, filesystem paths and all client fields before local persistence."""
    download_id, client, path = row.get('downloadId'), row.get('downloadClient'), row.get('outputPath')
    item = {}
    if _valid(download_id, 512):
        item['claim'] = digest(download_id.casefold())
    if _valid(path, 2048):
        item['path'] = digest(path.rstrip('/').casefold())
    if not item.get('claim') or not _valid(client):
        return dict(item, skip='unknown')
    actual = row.get('category') or fallback.get(client)
    if not _valid(actual):
        return dict(item, skip='unknown')
    if actual != category:
        return dict(item, skip='other')
    if _shielded(row, cfg) or care23.muted(row, rules):
        return dict(item, skip='protected')
    title = row.get('title')
    if not _valid(title, 2048):
        return dict(item, skip='unknown')
    if cleanup22._matches(title, options['exceptions']):
        return dict(item, skip='excluded')
    title = title.replace(cfg['key'], '[entfernt]') if cfg['key'] in title else title
    status = norm(row.get('status'))
    tracked = norm(row.get('trackedDownloadState'))
    flags = []
    if (status in ('warning', 'failed', 'error') or norm(row.get('trackedDownloadStatus')) in ('warning','error')
            or tracked in ('importfailed', 'importblocked', 'failedpending', 'importfailedpending')):
        flags.append('Importfehler')
    eta = cleanup22._eta(row)
    if eta is not None and eta > options['eta_hours'] * 3600:
        flags.append('Hohe Restlaufzeit')
    if cleanup22._matches(title, options['patterns']):
        flags.append('Dateimuster')
    if care23.caution(title[:250], rules):
        flags.append('Cleanuparr-Muster')
    identity = digest([client, title, item.get('path'), row.get('size')] + [row.get(k) for k in
                      ('seriesId','episodeId','movieId','artistId','albumId','authorId','bookId')])
    sample = dict(title=care.safe(title), status=status if status in
                  ('downloading', 'queued', 'completed', 'warning', 'failed', 'error', 'paused',
                   'downloadingmetadata', 'metadl') else 'unknown',
                  trackedDownloadState='downloadingmetadata' if tracked == 'downloadingmetadata' else '')
    size, left = row.get('size'), row.get('sizeleft', row.get('sizeLeft'))
    if type(size) is int and type(left) is int and 0 < size < 2**63 and 0 <= left <= size:
        sample.update(size=size, sizeleft=left)
    return dict(item, identity=identity, flags=flags, eta=eta, data=sample)


def _scan(ctx, selected, category, options, rules, budget):
    service = selected[0]
    cfg = _resolve(ctx, selected)
    parsed = urlsplit(origin(cfg['url']))
    endpoint = digest([parsed.scheme, parsed.hostname, parsed.port or (443 if parsed.scheme=='https' else 80),
                       parsed.path.rstrip('/')])

    def fetch(route, **kw):
        _gate(ctx)
        return care.api(cfg, service, '/api/' + care.ARR[service][0] + '/' + route, kw)

    status = fetch('system/status')
    if norm(status.get('appName')) != service or not status.get('version'):
        raise Review('Unerwarteter Dienst')
    rows = []
    fallback = None
    for row in _queue(fetch):
        if len(rows) >= budget:
            raise Review('Gemeinsames Prüflimit erreicht')
        if not row.get('category') and fallback is None:
            fallback = _categories(fetch, service, read_only=True)
        rows.append(_sample(row, cfg, category, fallback or {}, rules, options))
    return dict(endpoint=endpoint, rows=rows)


def _analyze(item, prev, now, cfg, rules, options):
    data = item['data']
    if prev.get('identity') != item['identity']:
        prev = {}
    stamp = digest([data.get('sizeleft'), data['status'], data['trackedDownloadState']])
    progress = prev['progress'] if prev.get('stamp') == stamp else now
    flags = item['flags'][:]
    if (data['status'] in ('downloading', 'queued') and 'sizeleft' in data
            and data['sizeleft'] > 0 and now-progress >= cfg['stalled']):
        flags.append('Stillstand')
    fresh = not prev or now - prev.get('last', 0) >= cfg['interval']
    if fresh:
        evidence = care23.votes(data, prev, now, dict(rules, community=False), flags)
        sample = dict(identity=item['identity'], stamp=stamp, progress=progress, **evidence)
    else:
        sample = dict(prev)
        if prev['stamp'] == stamp and 'Langsame Übertragung' in prev['votes']:
            flags.append('Langsame Übertragung')
        sample['votes'] = {reason: n for reason,n in prev['votes'].items() if reason in flags}
        sample['progress'] = progress
    score = max((sample['votes'].get(reason, 0) for reason in flags), default=0)
    percent = round(100*(1-data['sizeleft']/data['size']), 1) if 'size' in data else None
    detail = dict(title=data['title'], status=data['status'], progress=percent, eta=item['eta'],
                  flags=flags, strikes=score, alert=score >= options['strikes'],
                  speed=sample.get('speed') if sample['stamp'] == stamp else None, fresh=fresh)
    return sample, detail


def _finish(db, plan, options, rules, sources, now):
    batches = plan['batches']
    failed = any('error' in b for b in batches)
    counts = {k: Counter(item[k] for b in batches for item in b['rows'] if k in item)
              for k in ('claim', 'path')}
    endpoints = Counter(b.get('endpoint') for b in batches)
    previous = db.get(LAST, {})
    old = previous.get('items', {}) if plan['revision'] == previous.get('revision') else {}
    samples, results = {}, []
    for key, batch in zip(plan['categories'], batches):
        category = plan['categories'][key]
        summary = Counter()
        details = []
        duplicate = endpoints.get(batch.get('endpoint'), 0) > 1
        for item in batch['rows']:
            if item.get('skip') in ('protected', 'excluded', 'other'):
                summary[item['skip']] += 1
                continue
            if duplicate or any(counts[k][item[k]] > 1 for k in counts if k in item):
                summary['collision'] += 1
                continue
            if item.get('skip'):
                summary[item['skip']] += 1
                continue
            ident = digest([key, category, item['claim']])
            sample, detail = _analyze(item, old.get(ident, {}), now, db.config, rules, options)
            samples[ident] = dict(sample, slot=key)
            details.append(detail)
            summary['hits'] += bool(detail['flags'])
            summary['alerts'] += detail['alert']
        results.append(dict(title=_label(sources[key]), category=category, total=len(batch['rows']),
                            inspected=len(details), counts=dict(summary), error=batch.get('error'),
                            duplicate=duplicate and 'error' not in batch,
                            rows=sorted(details, key=lambda x: (-x['alert'], -len(x['flags'])))[:100]))
    if not failed:
        # A subset sweep does not replace unrelated recent observations.
        for ident, sample in old.items():
            if len(samples) >= TOTAL:
                break
            if sample.get('slot') not in plan['categories'] and 0 <= now - sample['last'] <= 86400:
                samples[ident] = sample
        categories = previous.get('categories', {}) if previous.get('revision') == plan['revision'] else {}
        categories.update(plan['categories'])
        db.put(LAST, dict(items=samples, categories=categories, revision=plan['revision'], at=now))
    db.put(PLAN, {})
    return dict(done=True, partial=failed, at=now, results=results, total=len(results))


def handle(db, ctx, action, p):
    now = int(time.time())
    if action == 'cancel':
        plan = db.get(PLAN, {})
        if not plan or p.get('token') != plan['token']:
            raise Review('Dieser Auftrag ist nicht mehr aktiv')
        db.put(PLAN, {})
        return dict(cancelled=True)
    sources = _sources(db, ctx)
    revision = _revision(db, sources)
    if action == 'sources':
        return _listing(db, sources, revision)
    if action == 'start':
        return _start(db, ctx, p, sources, revision, now)
    plan = db.get(PLAN, {})
    if (action != 'step' or not plan or p.get('token') != plan['token'] or type(p.get('index')) is not int
            or p['index'] != len(plan['batches']) or not 0 <= now-plan['at'] <= MAX_AGE):
        raise Review('Auftrag abgelaufen oder Schritt bereits ausgeführt')
    if revision != plan['revision']:
        db.put(PLAN, {})
        raise Review('Dienstprofile oder Prüfregeln geändert. Neu starten.')
    _gate(ctx)
    key = list(plan['categories'])[p['index']]
    options, rules = db.get('cleanup.config', cleanup22.DEFAULT), db.get('care.rules', care23.RULES)
    # runtime22.execute already holds import.lock for a queued music operation. Direct
    # callers use the same lock here. Reacquiring flock on a second fd would deadlock.
    lock = ctx.get('import_lock') if not ctx.get('job_id') else None
    with lock() if lock else contextlib.nullcontext(True) as free:
        if not free or db.pending():
            raise Review('Laufende Importe abwarten')
        try:
            budget = TOTAL - sum(len(b['rows']) for b in plan['batches'])
            batch = _scan(ctx, sources[key], plan['categories'][key], options, rules, budget)
        except Exception:
            batch = dict(rows=[], error='Dienst, Berechtigungen oder Vollständigkeit prüfen.')
    plan['batches'].append(batch)
    _gate(ctx)
    if revision != _revision(db, _sources(db, ctx)) or not 0 <= int(time.time()) - plan['at'] <= MAX_AGE:
        db.put(PLAN, {})
        raise Review('Dienstprofil geändert oder Auftrag abgelaufen. Neu starten.')
    if len(plan['batches']) == len(plan['categories']):
        return _finish(db, plan, options, rules, sources, now)
    db.put(PLAN, plan)
    return _progress(plan, sources)
