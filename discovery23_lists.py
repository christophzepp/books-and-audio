"""Delta polling and cross-catalogue suggestions. No download or library writes."""
from difflib import SequenceMatcher
from itertools import islice
import re
import time
import discovery24_m3u as exports
import discovery25_lists as extra
import providers31

from third_party.discovery import powarr as engine
from music22 import require_window
from music_audio import Review, digest, norm

import music_discovery25 as streams
SOURCES = {
    'streamrip':('Musikkataloge · Streamrip-Auswahl',streams.DEFAULT,'Deezer · Alben',''),
    'invidious':('Invidious','','Album suchen',''),
    'dabmusic':('DAB Music','','Album suchen',''),
    'triple':('TripleTriple','','Album suchen','Ländercode (z. B. DE)'),
    'lucida':('Lucida mit JSON-Schnittstelle','','Titel oder Album suchen','Ländercode (z. B. DE)'),
}
MODES = {
    'streamrip':streams.MODES,
    'dabmusic':{'all':'Alben und Titel'},
    'invidious':{'video':'Video suchen','list':'Playlist-ID'},
    'triple':{'track':'Titel suchen'},
    'lucida':{'deezer':'Deezer','qobuz':'Qobuz','tidal':'Tidal','yandex':'Yandex',
              'soundcloud':'SoundCloud','amazon':'Amazon Music'}
}
WATCHABLE = ('lastfm','listenbrainz','spotify','youtube','subsonic','deezer','radarr','sonarr','plex',
             'jellyfin','tautulli','invidious','streamrip','lucida','triple','dabmusic','discogs')
PICK = {'subsonic':'search','youtube':'default','spotify':'track','deezer':'default','invidious':'video'}
WATCH = 'musicLists23'
NEXT = 'musicLists23Next'


def persist(db,saved):
    # The worker can skip thousands of NVMe-backed identifiers until a poll becomes due.
    due=min((row['at']+row['hours']*3600 if row['at'] else 0 for row in saved.values()),default=None)
    with db.db:
        db.db.execute('BEGIN IMMEDIATE')
        db.put(WATCH,saved)
        db.put(NEXT,due)


def due(db):
    alarm=db.get(NEXT,0)
    return alarm is not None and alarm<=time.time()



def feed(source,scope,term,mode,limit,read,item):
    if source in ('triple','lucida') and not re.fullmatch('[a-zA-Z]{2}',scope):
        raise Review('Ländercode aus zwei Buchstaben angeben')
    if source=='triple':
        kind='track' if mode=='track' else 'album'
        response=read('/api/amazon-music/search',dict(query=term,type=kind,country=scope.upper()))
        name='searchAlbums' if kind=='album' else 'searchTracks'
        for edge in (response['data'][name] or {}).get('edges',[])[:limit]:
            entry=edge['node']
            artist=entry.get('artistNames') or (entry.get('contributingArtists') or {}).get('concatenatedName')
            album=entry['title'] if kind=='album' else (entry.get('album') or {}).get('title')
            yield item(entry['title'],artist,album,entry['id'],kind)
    elif source=='dabmusic':
        data=read('/api/search',dict(q=term,type='all' if mode=='all' else 'album',limit=limit))
        for category in (('albums','tracks') if mode=='all' else ('albums',)):
            for row in (data.get(category) or [])[:limit]:
                album=row['title'] if category=='albums' else row.get('albumTitle') or row.get('album')
                if isinstance(album,dict):
                    album=album.get('title')
                yield item(row['title'],row.get('artist'),album,row['id'],category[:-1])
    elif source=='invidious':
        if mode=='list':
            if not re.fullmatch(r'[a-zA-Z0-9_-]{1,128}',term):
                raise Review('Gültige Playlist-ID angeben')
            data=read('/api/v1/playlists/'+term,dict(page=1))
            for video in data.get('videos',[])[:limit]:
                if video.get('title') and video.get('videoId'):
                    yield item(video['title'],video.get('author'),data.get('title'),video['videoId'])
        else:
            for page in (1,2):
                response=read('/api/v1/search',dict(q=term,type='video' if mode=='video' else 'album',
                                                   sort_by='relevance',features='',page=page))
                for row in response[:limit]:
                    if row.get('type') in ('playlist','album') and row.get('playlistId'):
                        yield item(row['title'],row.get('author'),row['title'],row['playlistId'],'album')
                    elif row.get('type')=='video' and row.get('videoId'):
                        yield item(row['title'],row.get('author'),ident=row['videoId'])
                if len(response)<limit:
                    break
    elif source=='lucida':
        data=read('/search',dict(query=term,service='deezer' if mode=='default' else mode,country=scope.upper()))
        wrapper=data.get('data',data)['results']
        if wrapper.get('success') is not True:
            raise Review('Keine bestätigte Katalogantwort')
        for category in ('albums','tracks'):
            for row in (wrapper['results'].get(category) or [])[:limit]:
                name=', '.join(x['name'] for x in (row.get('artists') or [])[:6] if x.get('name'))
                album=row['title'] if category=='albums' else (row.get('album') or {}).get('title')
                yield dict(item(row['title'],name,album,row['id'],category[:-1]),tracks=row.get('trackCount',0),release_date=row.get('releaseDate'))


def key(db,source):
    return digest([db.config,providers31.scope_profile(db.get('discovery',{}).get(source))])


def publish(db,source,rows):
    scope=digest([providers31.scope_profile(db.get('discovery',{})[source]),db.config])
    batch=digest([rows,time.time_ns(),scope])
    db.put('suggestions',dict(source=source,batch=batch,rows=rows,stamp=time.time(),config=scope))
    return dict(rows=rows,batch=batch)


def cross(db,ctx,p):
    import music_discovery as discovery
    source,rows=discovery.selection(db,p)
    to=p.get('target')
    cfg=db.get('discovery',{}).get(to)
    if (len(rows)!=1 or rows[0]['kind']!='track' or to==source or to not in PICK or
            not cfg or p.get('consent') is not True or not db.config['recommendations']):
        raise Review('Einzelnen Titel, Ziel und Freigabe prüfen')
    require_window(ctx)
    minimum=p.get("minimum",65)
    if type(minimum) is not int or not 50<=minimum<=100:raise Review("Ähnlichkeit zwischen 50 und 100 Prozent wählen")
    wanted=rows[0]
    def compact(value):
        return re.sub(r'\W','',re.sub(r'\b(official|lyric|lyrics|music video|audio|topic)\b','',norm(value)))
    title=compact(wanted['title'])
    artist=compact(wanted['artist'])
    if not title:
        raise Review('Kein eindeutiger Titel')
    term=(wanted['title'] if to=='subsonic' else wanted['artist']+' '+wanted['title']).strip()[:160]
    candidates={}
    for entry in islice(discovery.feed(to,cfg,ctx,term,10,PICK[to]),10):
        if not entry['title'] or entry['kind']!='track' or not entry.get('ref'):
            continue
        def fit(a,b):
            return SequenceMatcher(None,a,b).ratio() if a and b else 0
        name=compact(entry['title'])
        singer=compact(entry['artist'])
        titlefit=max(fit(title,name),fit(artist+title,name) if artist else 0)
        artistfit=fit(artist,singer) if artist else 0
        if titlefit<minimum/100 or (artist and artistfit<.5 and artist not in name):
            continue
        if artist and artist in name:
            artistfit=max(artistfit,.9)
        score=round(100*(.7*titlefit+.3*artistfit)) if artist else round(70*titlefit)
        if minimum==100 and (artistfit!=1 or titlefit!=1):continue
        ident=digest([to,entry['ref']])
        candidates[ident]=dict(entry,id=ident,similarity=score)
    ranked=sorted(candidates.values(),key=lambda x:-x['similarity'])
    return publish(db,to,ranked) if ranked else dict(rows=[])


def public(db):
    result=[]
    saved=db.get(WATCH,{})
    for ident,row in saved.items():
        valid=row['scope']==key(db,row['source'])
        result.append(dict(id=ident,valid=valid,source=row['source'],query=row['query'] if valid else '',
            hours=row['hours'],mode=row['mode'],at=row['at'],status=row['status'] if valid else 'Profil geändert',
            export={k:v for k,v in row.get('m3u',{}).items() if k not in ('file','profile')} if valid else {},
            count=len(row['new']) if valid else 0,current=row.get('latest_count',len(row['latest'])) if valid else 0))
    return dict(rows=result,revision=digest(saved),watchable=list(WATCHABLE))


def collect(db,ctx,row):
    import music_discovery as discovery
    source=row['source']
    require_window(ctx)
    if extra.cached(db,ctx,row):return
    if source=='streamrip' and row['mode'] in ('tidal_album','tidal_track'):
        providers31.refresh(db,ctx)
    profile=db.get('discovery',{})[source]
    query=discovery.feed(source,profile,ctx,row['query'],row['limit'],row['mode'],row['period'])
    if row.get('per_seed'):
        query=extra.lastfm(ctx,profile,query,row['per_seed'])
    if row.get('resolve'):
        query=extra.recordings(db,ctx,list(query))
    maximum=row['limit']*(row.get('per_seed') or 1)
    latest = {}
    seen=row['seen']
    if row.get('retention_days'):
        cutoff=time.time()-row['retention_days']*86400
        seen=[k for k in seen if row.get('seen_at',{}).get(k,0)>=cutoff]
    import music_transfer24 as transfers
    restrictions=db.get('transfer-settings',{})
    pending={x['id']:x for x in row['new']}
    for item in islice(query,max(50,maximum)):
        if not item['title'] or transfers.denied(item,source,restrictions):
            continue
        if row['music_only'] and item['artist'] and engine.is_non_music_channel(
                item['artist'],blocked_channels=engine.DEFAULT_BLOCKED_CHANNELS)[0]:
            continue
        ident=digest([source,item['kind'],item['ref'] or [norm(item[k]) for k in ('artist','album','title')]])
        latest[ident]=dict(item,id=ident)
        if ident not in seen:
            pending[ident]=latest[ident]
        if len(latest)>=maximum:
            break
    if len(pending)>200:
        raise Review('Zuerst offene Vorschläge bearbeiten')
    row['seen']=list(dict.fromkeys([*latest,*seen]))[:2000]
    if row.get('retention_days'):
        times=row.get('seen_at',{})
        now=int(time.time())
        row['seen_at']={k:now if k in latest else times[k] for k in row['seen']}
    row['latest']=list(latest.values())
    row['new']=list(pending.values())
    extra.store(ctx,row)
    row['status']='Aktualisiert'


def tick(db,ctx,api=None):
    if (not db.config['enabled'] or not db.config['recommendations'] or db.pending()
            or not ctx['media_allowed']()):
        return False
    saved=db.get(WATCH,{})
    now=int(time.time())
    for ident,row in sorted(saved.items(),key=lambda x:x[1]['at']):
        if row['scope']!=key(db,row['source']) or now-row['at']<row['hours']*3600:
            continue
        try:
            collect(db,ctx,row)
            exports.tick(db,api,ctx,ident,row)
        except (ValueError,TypeError,KeyError,OSError,RuntimeError,AttributeError) as exc:
            row['status']=str(exc) if isinstance(exc,Review) else 'Zugriff oder Konto prüfen'
        row['at']=now
        extra.freeze(row)
        persist(db,saved)
        return True
    # Upgrade legacy profiles with no alarm, and revisit invalid configurations hourly.
    db.put(NEXT,now+3600 if saved else None)
    return False


def handle(db,ctx,action,p,api=None):
    import music_discovery as discovery
    if action=='cross':
        return cross(db,ctx,p)
    if action=='list':
        return public(db)
    saved=db.get(WATCH,{})
    ident=p.get('id')
    if action=='save':
        source=p['source']
        cfg=db.get('discovery',{}).get(source)
        mode=p.get('mode','default')
        period=p.get('period','overall')
        term=discovery.text(p['query'])
        hours=p['hours']
        limit=p['limit']
        if (not db.config['enabled'] or not db.config['recommendations'] or source not in WATCHABLE
               or not cfg or p.get('consent') is not True or len(saved)>=15
               or type(hours) is not int or not 1<=hours<=8760 or type(limit) is not int or not 1<=limit<=(100 if source=='listenbrainz' and mode=='recommendations' else 50)
               or mode not in {'default',*discovery.MODES.get(source,{})}
               or period not in ('overall','7day','1month','3month','6month','12month','this_week','this_month','this_year')):
            raise Review('Musikprofil, Listenplatz, Abfrage und Einwilligung prüfen')
        ident=digest([source,key(db,source),mode,term,period])
        if ident in saved:
            raise Review('Abfrage bereits hinterlegt')
        ttl=p.get('retention_days',0)
        if type(ttl) is not int or not 0<=ttl<=3650:
            raise Review('Aufbewahrungsfrist für Listen-IDs prüfen')
        config=extra.setup(source,mode,p)
        saved[ident]=dict(**config,source=source,mode=mode,period=period,query=term,scope=key(db,source),retention_days=ttl,
                           hours=hours,limit=limit,music_only=p.get('music_only') is True,at=0,
                           status='Vorgemerkt',seen=[],latest=[],new=[])
    else:
        if ident not in saved or digest(saved)!=p.get('revision'):
            raise Review('Quellenliste erneut laden')
        row=saved[ident]
        if action=='remove':
            if row['scope']==key(db,row['source']):
                exports.remove(db,ctx,ident,row,p)
            del saved[ident]
        elif row['scope']!=key(db,row['source']) or not db.config['recommendations']:
            raise Review('Zugangsprofil oder Freigabe geändert')
        elif action in ('export_stop','export_preview','export_enable'):
            extra.latest(ctx,row)
            reply=exports.handle(db,api,ctx,action,ident,row,p)
            if reply:
                return reply
        elif action=='interval':
            if type(p['hours']) is not int or not 1<=p['hours']<=8760:
                raise Review('Intervall in Stunden prüfen')
            row['hours']=p['hours']
        elif action=='open':
            values=extra.latest(ctx,row) if p.get('latest') is True else row['new']
            return publish(db,row['source'],values[:50])
        elif action=='done':
            ids=p['ids']
            if (not isinstance(ids,list) or not ids or len(ids)>50 or
                    not all(isinstance(v,str) for v in ids) or
                    not set(ids)<={x['id'] for x in row['new']}):
                raise Review('Unbekannte oder nicht mehr offene Vorschläge')
            row['new']=[r for r in row['new'] if r['id'] not in ids]
        else:
            raise Review('Listenaktion nicht verfügbar')
    if ident in saved:extra.freeze(saved[ident])
    persist(db,saved)
    return public(db)
