"""Read-only Powarr filters and quality reports, plus Plex playlist selection."""
from datetime import datetime
import math
import operator
import time

from third_party.discovery import powarr as engine
from music22 import require_window
from music_audio import Review, digest
from music_discovery import text
from music_lidarr import origin, request
from music_care import safe, protected, api

TESTS = dict(gt=operator.gt,gte=operator.ge,lt=operator.lt,lte=operator.le,eq=operator.eq,
             ne=operator.ne,contains=operator.contains)


def rules(db, action, p):
    entries = db.get('powRules23', [])
    if action=='list':
        return dict(rules=entries, revision=digest(entries), fields={k:v[0] for k,v in engine.FIELDS.items()},
                    operators=engine.OPS_BY_KIND)
    if p.get('revision')!=digest(entries):
        raise Review('Regeln neu laden')
    if action=='delete':
        entries = [r for r in entries if r['id']!=p['id']]
    elif action=='save':
        try:
            raw = p['rule']
            if not isinstance(raw,dict):
                raise Review('Ungültige Regel')
            ident = raw.get('id')
            if ident and not any(r['id']==ident for r in entries):
                raise Review('Regel wurde geändert')
            value = engine.clean_rule(dict(raw,id=ident or digest([time.time_ns(),raw])[:24]))
            for condition in value['conditions']:
                v = condition['value']
                if type(v) is float and (not math.isfinite(v) or abs(v)>1e12):
                    raise Review('Ungültiger Zahlenwert')
            entries = [r for r in entries if r['id']!=ident]+[value]
            if len(entries)>engine.MAX_RULES:
                raise Review('Maximal 50 Regeln')
        except engine.RuleError:
            raise Review('Name und bis zu zwölf vollständige Bedingungen erforderlich') from None
    else:
        raise Review('Regelaktion nicht unterstützt')
    db.put('powRules23', entries)
    return rules(db, 'list', {})


def applies(rule, item, score, kind, section):
    def days(value):
        date = engine._as_dt(value)
        return (engine._utcnow()-date).total_seconds()/86400 if date else None
    release = engine._as_dt(item['release_date'])
    data = dict(title=item['title'],parent_title=item['parent'],score=score,media_type=kind,
                library_section=section,size_gb=item['file_size']/engine.GB,
                watch_count=item['watch_count'],year=release.year if release else None,
                days_in_library=days(item['added_at']),protected=False,
                days_unwatched=days(item['last_watched_at'] or item['added_at']))
    def match(c):
        value, expected, op = data[c['field']], c['value'], c['op']
        if value is None:
            return False
        if isinstance(value,str):
            value, expected = value.casefold(), expected.casefold()
        if c['field'].startswith('days_') and op in ('eq','ne'):
            value = math.floor(value)
        return TESTS[op](value,expected)
    return (any if rule['match']=='any' else all)(match(c) for c in rule['conditions'])


def upgrades(ctx,service,cfg):
    if service not in ('radarr','sonarr'):
        raise Review('Radarr oder Sonarr auswählen')
    rows = []
    for page in range(1,6):
        require_window(ctx)
        options = dict(page=page,pageSize=200,monitored='true')
        if service=='sonarr':
            options.update(includeSeries='true')
        data = api(cfg,service,'/api/v3/wanted/cutoff',options)
        total = int(data['totalRecords'])
        batch = data['records'][:200]
        rows.extend(r for r in batch if not any(protected(dict(s,monitored=False),cfg)
                    for s in (r,r.get('series') or {})))
        if not batch or page*200>=total:
            break
    parsed = engine.parse_movies(rows) if service=='radarr' else engine.parse_episodes(rows)
    return dict(total=total,rows=[dict(title=safe(r['title']),quality=safe(r['quality']),size=r['size'],
                episodes=r['episodes'],id=r['id'],year=r.get('year'),monitored=r['monitored']) for r in sorted(parsed,key=lambda x:-x['size'])])


def playlist(db,ctx,p):
    cfg = db.get('discovery',{}).get('plex')
    if not cfg or not db.config['recommendations'] or not db.config['playlist']:
        raise Review('Plex, Empfehlungen und Wiedergabelisten aktivieren')
    genres = [text(s,80) for s in p['genres']]
    aliases = {text(k,80):text(v,80) for k,v in p.get('aliases',{}).items()}
    banned = {engine._norm_artist(text(v,120)) for v in p.get('blocked',[])}
    if not 1<=len(genres)<=5 or len(banned)>100 or len(aliases)>40:
        raise Review('1 bis 5 Genres, bis zu 40 Aliasse und 100 Ausschlüsse zulässig')
    base = origin(cfg['url'])+'/library/sections/'+cfg['scope']
    headers = {'Accept':'application/json','X-Plex-Token':ctx['unseal'](cfg['secret'])}
    require_window(ctx)
    categories = request(base+'/genre',dict(type=10),headers)['MediaContainer']['Directory']
    names = {engine._normalize_genre_key(engine._resolve_genre_alias(g,aliases)) for g in genres}
    selection = [s for s in categories if engine._normalize_genre_key(
                 engine._resolve_genre_alias(s['title'],aliases)) in names]
    if not 1<=len(selection)<=8:
        raise Review('Weniger oder eindeutigere Plex-Genres angeben')
    groups, candidates, seen = {}, {}, set()
    for group in selection:
        require_window(ctx)
        if not str(group['key']).isdigit():
            raise Review('Ungültige Genrekennung')
        tracks = request(base+'/all',{'type':10,'genre':group['key'],'X-Plex-Container-Size':100},
                         headers)['MediaContainer'].get('Metadata',[])
        for track in tracks[:100]:
            ref = str(track['ratingKey'])
            artist = safe(track.get('grandparentTitle'))
            name = engine._norm_artist(artist)
            if (not name or name in banned or not ref.isdigit() or ref in seen or
                    track['type']!='track' or str(track.get('librarySectionID'))!=cfg['scope']):
                continue
            seen.add(ref)
            groups.setdefault(group['title'],[]).append(dict(artist_name=artist))
            candidate = dict(ref=ref,kind='track',title=safe(track['title']),
                             artist=artist,album=safe(track.get('parentTitle')))
            candidates.setdefault(name,[]).append(dict(candidate,id=digest(candidate)))
    selected = engine._artists_for_template(engine.merge_genre_groups(groups,aliases),genres,aliases)
    rows = []
    for i in range(3):
        for artist in selected:
            songs = candidates[engine._norm_artist(artist['artist_name'])]
            if len(songs)>i and len(rows)<50:
                rows.append(songs[i])
    batch = digest([rows,cfg,db.config,time.time_ns()])
    db.put('suggestions',dict(source='plex',batch=batch,rows=rows,stamp=time.time(),
                              config=digest([cfg,db.config]),search=''))
    db.put('powPlex23:'+digest(cfg),dict(genres=genres,aliases=aliases,blocked=p.get('blocked',[])))
    return dict(batch=batch,rows=rows)
