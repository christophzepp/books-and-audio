"""Powarr scoring, import evidence and recommendation feedback, behind the music lock."""
from collections import Counter
from datetime import datetime, timezone
from types import SimpleNamespace
import math
import discovery23_catalogue as catalogue
import discovery23_manual as manual
import time

from third_party.discovery import powarr as engine

from music22 import require_window
from music_audio import Review, digest, norm
import music_care as care
from music_discovery import SOURCES, text
from music_lidarr import request
from music_sources22 import signature

WEIGHTS = dict(watch_history_weight=4, file_size_weight=3, file_age_weight=1.5, release_date_weight=1.5,
               never_watched_boost=1, max_size_gb_reference=50, max_age_days_reference=1825,
               max_release_age_years_reference=20, watch_half_life_days=365)
RANK = dict(weight_similarity=1, weight_agreement=.25, weight_tag_fit=.5, weight_obscurity=.2,
            weight_freshness=.2, weight_feedback=.4, close_fit=.5, wildcard_fit=.2, diversity=.3)


def bounded(value, low=0, high=1):
    if type(value) not in (float, int) or not math.isfinite(value) or not low <= value <= high:
        raise Review('Wert außerhalb des zulässigen Bereichs')
    return value


def params(data, defaults):
    if not isinstance(data, dict) or set(data) != set(defaults):
        raise Review('Bewertung neu laden')
    for key, value in data.items():
        if key.startswith('max_') or key.endswith('_days'):
            bounded(value, 1, 100000)
        else:
            bounded(value, 0, 100 if 'weight' in key else 1)
    if not any(value for k, value in data.items() if 'weight' in k):
        raise Review('Mindestens ein Gewicht angeben')
    if data.get('close_fit', 1) < data.get('wildcard_fit', 0):
        raise Review('Grenzen für die Ähnlichkeit prüfen')
    return SimpleNamespace(**data)


def iso(value):
    if type(value) in (float, int):
        return datetime.fromtimestamp(value, timezone.utc).isoformat()
    return value if isinstance(value, str) else None


def library(ctx, service, cfg, p, weights, rule=None, capture=None, engagement=None):
    kinds = dict(Audio=10, Episode=4, Movie=1, Series=2, MusicAlbum=9, MusicArtist=8)
    kind = p['kind']
    if kind not in kinds or service not in ('plex', 'jellyfin'):
        raise Review('Plex oder Jellyfin auswählen')
    page = p.get('page', 1)
    if type(page) is not int or not 1 <= page <= 10000:
        raise Review('Ungültige Seite')
    if cfg['users'] and (service == 'plex' or cfg['scope'] in cfg['users']):
        raise Review('Geschützte Wiedergabeverläufe')
    section=p.get('section','')
    start = (page-1)*100
    if service == 'plex':
        reply = care.api(cfg, service, '/library/sections/'+(section or cfg['scope'])+'/all',
                           {'X-Plex-Container-Start':start, 'X-Plex-Container-Size':100,
                            'type':kinds[kind]})['MediaContainer']
        records = reply.get('Metadata', [])
        total = reply.get('totalSize')
    else:
        reply = care.api(cfg, service, '/Items',
                           dict(userId=cfg['scope'], recursive='true', limit=100,
                                startIndex=start, enableUserData='true', includeItemTypes=kind,
                                fields='DateCreated,MediaSources,Tags,ProviderIds',**({'parentId':section} if section else {})))
        records = reply['Items']
        total = reply.get('TotalRecordCount')
    if not isinstance(records,list) or len(records)>100 or total is not None and (type(total) is not int
            or total<0 or (len(records)<100 and total>start + len(records))):
        raise Review('Seitengröße oder Umfang der Medienantwort prüfen')
    rows, families, counts = [], {k:iso(v) for k,v in p.get('_families',{}).items()}, Counter()
    for r in records[:100]:
        if care.protected(r, cfg):
            continue
        if service=='plex':
            if {str(t.get('tag')) for t in r.get('Label', [])} & set(cfg['tags']):
                continue
            label = r['title']
            family = r.get('parentRatingKey') if kind in ('Audio','MusicAlbum') else r.get('grandparentRatingKey')
            parent = (r.get('parentTitle') if kind in ('Audio','MusicAlbum') else r.get('grandparentTitle')) or ''
            key = r.get('guid')
            files = [part for media in r.get('Media', []) for part in media.get('Part', [])]
            added, released = r.get('addedAt'), r.get('originallyAvailableAt')
            count, last = r.get('viewCount', 0), r.get('lastViewedAt')
        else:
            if set(r.get('Tags') or []) & set(cfg['tags']):
                continue
            label, family, parent = r['Name'], r.get('AlbumId') or r.get('SeriesId'), r.get('Album') or r.get('SeriesName') or ''
            key = next((str(k)+'/'+str(v) for k,v in (r.get('ProviderIds') or {}).items() if v), None)
            files = r.get('MediaSources') or []
            added, released = r.get('DateCreated'), r.get('PremiereDate')
            user = r.get('UserData') or {}
            count = user.get('PlayCount') or int(bool(user.get('Played')))
            last = user.get('LastPlayedDate')
        size = sum(max(0, int(x.get('Size') or x.get('size') or 0)) for x in files)
        family = family if kind!='Movie' else None
        typ = {'Movie':'movie','MusicAlbum':'album','MusicArtist':'artist','Series':'show'}.get(kind)
        if typ:
            key = engine._group_key(SimpleNamespace(title=label, media_type=typ, year=r.get('ProductionYear') or r.get('year') or str(released or '')[:4]))
            if typ=='album':
                key += (norm(parent),)
        else:
            key = key or (norm(label), norm(parent), str(released)[:4])
        ident = r.get('Id') if service=='jellyfin' else r.get('ratingKey')
        from discovery25_library import held
        if str(ident) in p.get('_protected',()) or held(files,p.get('_paths',())):continue
        if family and (count or last):
            families[family] = max(families.get(family,''), iso(last) or '')
        if ident and capture is not None:
            capture[digest([service,kind,ident])]=(r,files)
        counts[key] += 1
        rows.append((key, family, ident, dict(title=care.safe(label), parent=care.safe(parent), watch_count=int(count or 0),
                     artwork=bool(r.get('thumb') or (r.get('ImageTags') or {}).get('Primary')),last_watched_at=iso(last), file_size=size, added_at=iso(added), release_date=iso(released))))
    if engagement is None and kind in ('Episode','Audio') and not p.get('section'):
        from discovery23_index import prior_engagement
        known = prior_engagement(ctx,service,kind,{r[1] for r in rows if r[1]})
        for family,last in known.items():
            families[family] = max(last,families.get(family) or '')
    output = []
    for key, family, ident, item in rows:
        if engagement is not None and family and ident and kind in ('Episode','Audio'):
            engagement[digest([service,kind,ident])] = (digest([service,kind,family]),
                {k:v for k,v in item.items() if k not in ('title','parent','artwork')})
        item.update(series_watched=family in families, series_last_watched_at=families.get(family))
        result = engine.score_breakdown(item, weights)
        if rule and not catalogue.applies(rule, item, result['score'], kind, service):
            continue
        output.append(dict(id=digest([service,kind,ident]) if ident else None,
                           group=digest([kind,key]), title=item['title'], parent=item['parent'], duplicate=counts[key]>1,
                           artwork=item['artwork'],plays=item['watch_count'], bytes=item['file_size'], **result))
    return dict(rows=sorted(output, key=lambda x:-x['score']), page=page,total=total,
                more=(start+len(records)<total) if total is not None else len(records)==100)


def match(service, row, library, history, queue, options):
    raw = row['title']
    if engine.queue_looks_like_quality_covered(engine._queue_messages(row)):
        return None, 0, ['Vorhandene Qualität prüfen']
    if service in ('lidarr', 'readarr'):
        _, label, score, notes = engine._lidarr_readarr_match(service, row, history, library)
        return label, score, notes
    if service == 'sonarr':
        series, episode = row.get('series') or {}, row.get('episode') or {}
        title = series.get('title', '')
        parsed = engine._parse_release_numbers(raw)
        absolute = parsed['absolute_range'] if series.get('seriesType')=='anime' else None
        if parsed['pack_seasons'] or parsed['complete'] or absolute:
            seasons = [(x.get('episode') or {}).get('seasonNumber') for x in queue
                       if row.get('downloadId') and x.get('downloadId')==row['downloadId']]
            score, numeric, notes, label = engine.score_pack_match(
                engine.title_similarity(raw, title), parsed['pack_seasons'], parsed['complete'],
                [s for s in seasons if type(s) is int], None, None, options, absolute_range=absolute)
            return title+' · '+label, score if numeric else min(.55, score), notes
        score, numeric, notes = engine.score_episode_match(raw, episode, series.get('seriesType'), options)
        return title+' · '+str(episode.get('title') or ''), score if numeric else min(.55, score), notes
    year = engine.extract_release_year(raw)
    hits = []
    for movie in library:
        candidate_year = engine.candidate_year(movie)
        if year and candidate_year and year != candidate_year:
            continue
        titles = [movie['title']] + [t['title'] for t in (movie.get('alternativeTitles') or [])[:8]]
        sim = max(engine.title_similarity(raw, title[:180]) for title in titles)
        hits.append((sim if year and candidate_year else min(.8,sim), movie['title']))
    hits.sort(reverse=True)
    if not hits or len(hits)>1 and hits[0][0]==hits[1][0]:
        return None, 0, ['Kein eindeutiger Film']
    return hits[0][1], hits[0][0], ['Titel und Erscheinungsjahr' if year else 'Titel ohne Jahr']


def imports(db,ctx, service, cfg, revision, p):
    if service not in care.ARR:
        raise Review('Kein unterstützter Importdienst')
    import discovery24_imports as audit
    settings=audit.settings(p)
    import discovery25_rules as policies
    policy=policies.get(db,service,revision)
    options = SimpleNamespace(title_weight=settings['title_weight'], number_weight=1-settings['title_weight'],
                              anime_absolute_numbering=settings['absolute'],
                              high_confidence_threshold=bounded(p.get('threshold', .9), .5),
                              llm_auto_threshold=bounded(p.get('ai_threshold', .85), .5),
                              auto_import_mode=settings['gate'])
    def get(route, **kw):
        require_window(ctx)
        return care.api(cfg, service, '/api/'+care.ARR[service][0]+'/'+route, kw)
    import discovery24_queue
    import discovery25_triage as triage
    raw = triage.pages(get)
    queue = raw['records']
    queue = [dict(x,title=care.title(x)) for x in queue if not manual.protected_item(x,cfg)
             and not manual.protected_item(x.get(manual.KINDS.get(service,"artist")) or {},cfg)]
    stuck = [x for x in queue if not policies.filtered(policy,x) and engine._is_stuck(x, include_stalled=settings['stalled'])
             and not engine._within_grace(x,settings['grace'])]
    if not stuck:
        discovery24_queue.observe(db,ctx,service,revision,raw,[])
        return dict(rows=[], total=0)
    history, library = [], []
    if service in ('readarr', 'lidarr'):
        history = [h for h in get('history', page=1, pageSize=200)['records'][:200] if not manual.protected_item(h,cfg)]
    if service != 'sonarr':
        catalogue = get(dict(lidarr='album',readarr='book',radarr='movie')[service])
        if len(catalogue)>5000:
            raise Review('Katalog für interaktiven Vergleich zu groß')
        parent_key = dict(lidarr='artist', readarr='author', radarr='movie')[service]
        library = [dict(x, title=care.title(x)) for x in catalogue if not manual.protected_item(x,cfg)
                   and not manual.protected_item(x.get(parent_key) or {},cfg)]
    output = []
    limit=min(20, max(1,6000//max(1,len(library))))
    offset=p.get('offset',0)
    scheduled=p.get('_worker') is audit.SCHEDULED
    if scheduled:
        # Use a stable queue key rather than a mutable page number. A new
        # arrival at the top or a completed job must not starve older cases.
        from bisect import bisect_right
        ordered=sorted(((manual.ref(service,r,revision),r) for r in stuck),key=lambda q:q[0])
        keys=[key for key,row in ordered]
        stuck=[row for key,row in ordered]
        offset=bisect_right(keys,p.get('_cursor',''))%len(keys)
        if settings['ai'] or settings['second']:limit=min(limit,settings['max_ai'])
        if p.get('_priority'):
            # Reuse the normal scanner and all current gates. Previously
            # suggested cases are looked up in the fresh queue only.
            eligible = {discovery24_queue.identify(service,revision,row):row for row in stuck}
            batch = [eligible[k] for k in p['_priority'] if k in eligible][:min(3,limit)]
            if batch:
                stuck=batch
                offset=0
    stamp=digest([service,revision,[manual.ref(service,r,revision) for r in stuck]])
    if type(offset) is not int or not 0<=offset<len(stuck) or offset and not scheduled and p.get('stamp')!=stamp:
        raise Review('Warteschlange geändert. Prüfung neu starten.')
    window=stuck[offset:offset+limit]
    for row in window:
        clean=dict(row,title=engine._strip_release_group(row['title'])) if policy['trim'] else row
        candidate, score, notes = match(service, clean, library, history, queue, options)
        parsed=engine._parse_release_numbers(row['title'])
        suspicious=policies.suspect(row,policy['deny_ext'])
        item = dict(title=care.title(row), candidate=care.safe(candidate), score=round(score,3),
                    package=bool(parsed['complete'] or parsed['pack_seasons'] or parsed['absolute_range']),
                    suspicious=bool(suspicious),
                    notes=[care.safe(t) for t in notes[:6]])
        item['alternatives']=triage.alternatives(service,clean,library,queue)
        if suspicious and policy.get('reject_unsafe'):
            item['auto_reject']=True
        policies.classify(item,service,policy)
        cause = engine.classify_root_cause(SimpleNamespace(
            status=row.get('status'), match_rationale=' '.join(notes) if candidate else 'no library match found',
            message=engine._queue_messages(row), raw_title=row['title'],source_app=service,
            quality_downgrade=engine.queue_looks_like_quality_covered(engine._queue_messages(row)),
            suspicious_files=bool(suspicious),partial_import=False,llm_agrees=None,confidence=score))
        item['cause']=cause.code
        item['case_id']=discovery24_queue.identify(service,revision,row)
        item['download']=digest(row.get('downloadId')) if row.get('downloadId') else ''
        if engine.queue_looks_like_quality_covered(engine._queue_messages(row)):
            item.update(candidate='',score=0,cause='not_an_upgrade')
        if not suspicious and service in manual.KINDS and row.get('downloadId') and row.get('status')=='completed':
            item['entry']=manual.ref(service,row,revision)
        output.append(item)
    audit.annotate(db,ctx,service,revision,settings,options,output)
    for item in output:
        if item['score']<policy['confidence_floor']:
            item['strong']=False
            item['notes'].append('Lokale Mindestübereinstimmung unterschritten')
    discovery24_queue.observe(db,ctx,service,revision,raw,zip(window,output))
    result=dict(rows=output, total=len(stuck))
    if scheduled and p.get('_priority'):
        # Discard removed or no longer eligible requests. Never reconstruct
        # a gone download from an old queue record.
        result['backlog']=[k for k in p['_priority'] if k in eligible]
    elif scheduled and offset+len(output)<len(stuck):
        result['resume']=keys[offset+len(output)-1]
    elif offset+len(output)<len(stuck):
        result.update(offset=offset+len(output),stamp=stamp)
    return result



def session_key(db):
    sources = db.get('discovery', {})
    return digest([signature(db), sources.get('lastfm'), sources.get('deezer')])


def adjust(votes):
    model = engine.FeedbackModel()
    for artist, item in votes.items():
        val = item['value']
        if val in ('skip', 'known'):
            model.known.add(artist)
            if val=='known':
                continue
        for collection, samples in ((model.tag_w, [engine.clean_tag(t) for t in item['tags'][:5]]),
                                    (model.seed_w, item['seeds'][:3])):
            for sample in samples:
                collection[sample] = collection.get(sample, 0) + (1 if val=='more' else -1)
    return model


def vote(db, p):
    scope = session_key(db)
    batch = db.get('powBatch23') or {}
    if (batch.get('scope')!=scope or p.get('batch')!=digest(batch)
            or p.get('value') not in ('more','skip','known','reset')):
        raise Review('Empfehlungen neu laden')
    votes = db.get('powVotes23:'+scope, {})
    if p['value']=='reset':
        votes = {}
    else:
        item = batch['options'].get(p['id'])
        if not item:
            raise Review('Unbekannter Künstler')
        votes[norm(item['artist'])] = dict(tags=item['tags'], seeds=item['seeds'], value=p['value'])
    db.put('powVotes23:'+scope, dict(list(votes.items())[-500:]))
    return dict(count=len(votes))


def radio(db, api, ctx, p, studio=None):
    import discovery25_radio as advisor
    opts=studio or {}
    size=opts.get('per_seed',8)
    profiles = db.get('discovery', {})
    if p.get('consent') is not True or 'lastfm' not in profiles or (
            p.get('deezer') and 'deezer' not in profiles):
        raise Review('Quellen einrichten und Weitergabe der Künstlernamen bestätigen')
    cfg = params(p.get('rank', RANK), RANK)
    if not isinstance(p['seeds'], list) or not 1<=len(p['seeds'])<=3:
        raise Review('Ein bis drei Ausgangskünstler angeben')
    seeds = [text(s,100) for s in p['seeds']]
    if len(set(map(norm, seeds)))!=len(seeds):
        raise Review('Doppelte Ausgangskünstler')
    token = ctx['unseal'](profiles['lastfm']['secret'])
    scope = session_key(db)
    model = adjust(db.get('powVotes23:'+scope, {}))
    ignored = model.known | set(map(norm, seeds))
    ignored.update(norm(x) for x in opts.get('exclude','').split(',') if x.strip())
    excluded = set()
    if db.config['enabled']:
        ignored.update(norm(x.get('artistName')) for x in api.get('artist'))
        excluded.update(x.get('foreignId','').lower() for x in api.get('importlistexclusion'))
    now = time.time()
    cache = {k:v for k,v in db.get('powCache23:'+scope, {}).items() if now-v['at']<opts.get('cache_hours',24)*3600}
    def read(provider, route, arg):
        key = digest([provider,route,arg,size,opts.get('algorithm')])
        if key in cache:
            return cache[key]['data']
        require_window(ctx)
        if provider=='lastfm':
            raw = request(SOURCES[provider][1]+'/2.0/', dict(method='artist.'+route, artist=arg,
                          format='json', api_key=token, limit=size), {'Accept':'application/json'})
            if route=='getInfo':
                artist = raw.get('artist') or {}
                tags = [care.safe(row['name']) for row in (artist.get('tags') or {}).get('tag',[])[:6]]
                listeners = (artist.get('stats') or {}).get('listeners')
                data = dict(tags=tags, listeners=int(listeners) if listeners else None,mbid=str(artist.get('mbid') or '')[:36])
            else:
                data = [dict(name=care.safe(x['name']), match=bounded(float(x.get('match',0))),
                             mbid=str(x.get('mbid') or '')[:36]) for x in raw['similarartists']['artist'][:size]]
        elif provider=='listenbrainz':
            import discovery24
            data=discovery24.similar(arg,opts['algorithm'],size)
        elif provider=='musicbrainz':
            import discovery24
            data=discovery24.latest_release(ctx,arg)
        else:
            if route=='find':
                url, params_ = '/search/artist', dict(q=arg,limit=5)
            else:
                url, params_ = '/artist/'+str(int(arg))+'/related', dict(limit=size)
            data = [dict(name=care.safe(x['name']), id=int(x['id']), match=1/(1+i/5), mbid='')
                    for i,x in enumerate(request(SOURCES['deezer'][1]+url, params_, {})['data'][:size])]
        cache[key] = dict(data=data,at=now)
        return data
    seed_tags = {}
    pool = {}
    for seed in seeds:
        seed_info=read('lastfm','getInfo',seed)
        seed_tags[seed] = seed_info['tags']
        sources = {'Last.fm':read('lastfm','getSimilar',seed)}
        seed_mbid=opts.get('seed_mbids',{}).get(seed) or seed_info['mbid']
        if opts.get('labs') and seed_mbid:
            sources['ListenBrainz']=read('listenbrainz','similar',seed_mbid)
        if p.get('deezer') is True:
            matches = [x['id'] for x in read('deezer','find',seed) if norm(x['name'])==norm(seed)]
            if len(matches)==1:
                sources['Deezer'] = read('deezer','related',matches[0])
        for source, rows in sources.items():
            for row in rows:
                key = norm(row['name'])
                if not key or key in ignored or row['name']=='Ausgeblendet':
                    continue
                if row['mbid'].lower() in excluded:
                    ignored.add(key)
                    pool.pop(key, None)
                    continue
                entry = pool.setdefault(key,dict(artist=row['name'], seeds=[], sources=[], similarity=0))
                if row.get('mbid'):
                    existing=entry.get('mbid')
                    if existing and existing.lower()!=row['mbid'].lower():
                        ignored.add(key)
                        pool.pop(key,None)
                        continue
                    entry['mbid']=row['mbid']
                if seed not in entry['seeds']:
                    entry['seeds'].append(seed)
                if source not in entry['sources']:
                    entry['sources'].append(source)
                entry['similarity'] = max(entry['similarity'], row['match'])
    profile = engine.tag_profile(seed_tags,opts.get('weights') or {s:1 for s in seeds})
    ranked = []
    order = sorted(pool.values(), key=lambda x:-(x['similarity']+cfg.weight_agreement*(len(x['sources'])-1)))
    for item in order[:opts.get('limit',8)]:
        info = read('lastfm','getInfo',item['artist'])
        tags = info['tags']
        if p.get('music_only') is True and engine.is_non_music_channel(
                item['artist'], tags=tags, blocked_channels=advisor.channels(opts))[0]:
            continue
        fresh=0
        if studio:
            import discovery24
            if not discovery24.eligible(item,info,opts,excluded):
                continue
            if opts['fresh_days'] and item.get('mbid'):
                item['latest']=read('musicbrainz','release',item['mbid'])
                fresh=engine.freshness(item['latest'],opts['fresh_days'])
        fit = engine.tag_fit(tags, profile)
        score, parts = engine.score_candidate(
            item['similarity'], len(item['sources']), fit, engine.obscurity(info['listeners'],1_000_000),
            fresh, model.adjust(tags,item['seeds']), cfg)
        ranked.append(dict(item, id=digest(item), tags=tags, bucket=engine.assign_bucket(fit,cfg),
                           score=round(score,3), parts=parts, shared=engine.shared_tags(tags,profile)))
    ranked = engine.diversify(ranked, cfg.diversity, 2)
    if studio:
        slots=opts['wildcards']
        selected=[]
        for r in ranked:
            if r['bucket']=='wildcard':
                if slots<=0:
                    continue
                slots-=1
            if r['bucket'] in opts['buckets'].split(','):
                selected.append(r)
        ranked=advisor.wildcard_cap(selected,opts)
        for rec in ranked:rec['moods']=advisor.moods(rec,opts)
    batch = dict(scope=scope, options={r['id']:r for r in ranked})
    db.put('powCache23:'+scope, dict(list(cache.items())[-200:]))
    db.put('powBatch23', batch)
    db.put('powRank23', vars(cfg))
    return dict(rows=ranked, batch=digest(batch))


def handle(db, api, ctx, action, p):
    if action=='state':
        return dict(services=care.profile_names(ctx), copy=manual.settings(db,ctx),weights=db.get('powWeights23', WEIGHTS),
                    rank=db.get('powRank23', RANK), enabled=db.config['enabled'],
                    filters=catalogue.rules(db,'list',{}),
                    mix=db.get('powPlex23:'+digest(db.get('discovery',{}).get('plex')), {}))
    if action.startswith('sections_'):
        import discovery25_library
        return discovery25_library.handle(db,ctx,action[9:],p)
    if action.startswith('auto_'):
        import discovery25_auto
        return discovery25_auto.handle(db,ctx,action[5:],p)
    if action.startswith('policy_'):
        import discovery25_rules
        return discovery25_rules.handle(db,ctx,action[7:],p)
    if action.startswith('packs_'):
        import discovery24_packs
        return discovery24_packs.handle(db,ctx,action[6:],p)
    if action.startswith('triage_'):
        import discovery25_triage
        return discovery25_triage.handle(db,ctx,action[7:],p)
    if action.startswith('queue_'):
        import discovery24_queue
        return discovery24_queue.handle(db,ctx,action[6:],p)
    if action.startswith('remove_'):
        import discovery24_cleanup
        return discovery24_cleanup.handle(db,ctx,action[7:],p)
    if action.startswith('audit_'):
        import discovery24_imports
        return discovery24_imports.handle(db,ctx,action[6:],p)
    if action.startswith('accuracy_'):
        import discovery23_accuracy
        return discovery23_accuracy.handle(db,ctx,action[9:],p)
    if action.startswith('batch_'):
        import discovery25_batch
        return discovery25_batch.handle(db,ctx,action[6:],p)
    if action.startswith('manual_'):
        return manual.handle(db,ctx,action[7:],p)
    if action.startswith('rule_'):
        return catalogue.rules(db,action[5:],p)
    if action.startswith('mix_'):
        import discovery23_playlists
        return discovery23_playlists.handle(db,api,ctx,action[4:],p)
    if action=='playlist':
        return catalogue.playlist(db,ctx,p)
    if action.startswith('index_'):
        import discovery23_index
        return discovery23_index.handle(db,ctx,action[6:],p)
    if action in ('vote', 'radio'):
        if not db.config['recommendations']:
            raise Review('Musikempfehlungen zuerst aktivieren')
        if action=='vote':
            return vote(db, p)
        require_window(ctx)
        return radio(db, api, ctx, p)
    require_window(ctx)
    service = p['service']
    cfg, rev = care._profile(ctx, service)
    if action=='library':
        weights = params(p.get('weights', WEIGHTS), WEIGHTS)
        rule = None
        if p.get('rule'):
            rule = next((r for r in db.get('powRules23',[]) if r['id']==p['rule']),None)
            if not rule:
                raise Review('Regel neu laden')
        proofs={}
        import discovery25_library as sections
        policy,skipped,families,paths=sections.assess(db,ctx,p)
        p=dict(p,_families=families,_protected=skipped,_paths=paths,_policy=policy)
        result = library(ctx,service,cfg,p,weights,rule,proofs)
        result['artwork']=sum(r['artwork'] for r in result['rows'])
        result['minimum']=policy['config']['minimum']
        if p.get('reasons') is True:
            import discovery24_cleanup
            discovery24_cleanup.explanations(db,ctx,result,service,p)
        if p.get('cleanup') is True:
            import discovery24_cleanup
            discovery24_cleanup.prepare(db,ctx,result,service,rev,p,proofs)
    elif action=='upgrades':
        result = catalogue.upgrades(ctx,service,cfg)
    elif action=='imports':
        result = imports(db,ctx, service, cfg, rev, p)
    else:
        raise Review('Funktion nicht verfügbar')
    if care.profile_scopes(ctx).get(service) != rev:
        raise Review('Profil wurde geändert')
    if action=='library' and p.get('simulate') is not True:
        db.put('powWeights23', vars(weights))
    if action=='imports':
        import discovery24_imports
        discovery24_imports.record(db,ctx,service,rev,result)
    return result
