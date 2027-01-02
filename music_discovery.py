"""Read-only recommendation feeds. Explicit catalogue and Plex commits use fresh previews."""
import json
import math
import re
import time

import discovery23_lists as lists
from providers31 import scope_profile
import discovery25_spotify as spotify
import discovery24_metadata as metadata

from music_audio import Review, digest, norm, relative
from music_lidarr import Lidarr, origin, positive, request

# label, endpoint, query hint, optional per-instance scope
SOURCES = {
    'lastfm': ('Last.fm', 'https://ws.audioscrobbler.com', 'Ähnliche Künstler zu …', ''),
    'listenbrainz': ('ListenBrainz', 'https://api.listenbrainz.org', 'Playlist-MBID', ''),
    'spotify': ('Spotify', 'https://api.spotify.com', 'Playlist-ID', ''),
    'deezer': ('Deezer', 'https://api.deezer.com', 'Künstler oder Titel', ''),
    'discogs': ('Discogs', 'https://api.discogs.com', 'Künstler oder Album', ''),
    'youtube': ('YouTube', 'https://www.googleapis.com', 'Musikvideo oder Künstler', ''),
    'plex': ('Plex', '', 'Titel suchen', 'Nummer der Musikbibliothek'),
    'tautulli': ('Tautulli', '', 'Künstler oder Titel im Verlauf', 'Nutzer-ID'),
    'jellyfin': ('Jellyfin', '', 'Künstler oder Titel im Verlauf', 'Nutzer-ID'),
    'subsonic': ('OpenSubsonic', '', 'Ähnliche Titel zur Song-ID', ''),
    'qdrant': ('Qdrant', '', 'Punkt-ID oder Embedding als JSON-Liste', 'Collection'),
    'sonarr': ('Sonarr', '', 'Serie für Soundtrack', ''),
    'radarr': ('Radarr', '', 'Film für Soundtrack', ''),
    'slskd': ('slskd', '', 'Titel in eigenen Downloads', ''),
    **lists.SOURCES,
    'web': ('Musik-Webdienst', '', 'Suchbegriff', ''),
}
MBID = re.compile(r'[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}', re.I)
SAFE = re.compile(r'[a-zA-Z0-9_-]{1,128}')
from music_discovery24 import MIXES as _JAMS
MODES = {
    **lists.MODES,
    'lastfm': {'albums':'Beliebte Alben eines Künstlers', 'top_artists':'Lieblingskünstler · Nutzername',
               'top_albums':'Lieblingsalben · Nutzername', 'top_tracks':'Lieblingstitel · Nutzername'},
    'listenbrainz': {'artists':'Künstler · Nutzername', 'releases':'Alben · Nutzername',
                      'release-groups':'Albumgruppen · Nutzername', 'recommendations':'Empfohlene Aufnahmen · Nutzername',
                      'lists':'Playlists · Nutzername', 'created':'Für dich erstellt · Nutzername',
                      'suggested':'Empfohlene Playlists · Nutzername', **_JAMS},
    'spotify': {'lists':'Playlists · Nutzername oder me', 'track':'Titel suchen', 'album':'Alben suchen', 'artist':'Künstler suchen'},
    'youtube': {'all':'Alle Videos durchsuchen','playlist':'Videos einer Playlist · Playlist-ID'},
    'subsonic': {'artist':'Künstler suchen','album':'Alben suchen','search':'Titel suchen', 'playlist':'Playlist-ID'},
    'slskd': {'responses':'Vorhandene Suchergebnisse · Such-ID'},
    'deezer': {'album':'Alben suchen', 'artist':'Künstler suchen', 'playlist':'Playlist-ID'},
}


def text(value, limit=160, empty=False):
    if (not isinstance(value, str) or not value.isprintable() or len(value) > limit
            or not empty and not value.strip()):
        raise Review('Eingabe fehlt oder enthält ungültige Zeichen')
    return value.strip()


def configure(db, ctx, p):
    key = p.get('source')
    if key not in SOURCES:
        raise Review('Unbekannte Quelle')
    config = db.get('discovery', {})
    previous = config.get(key, {})
    if 'profile_revision' in p and p['profile_revision'] != digest([key, scope_profile(previous)]):
        raise Review('Diese Quelle wurde inzwischen geändert. Gespeicherten Stand neu laden.')
    if p.get('forget') is True:
        config.pop(key, None)
    else:
        _, fixed, _, scope_label = SOURCES[key]
        endpoint = fixed or origin(text(p.get('url'), 400))
        secret = text(p.get('key', ''), 4096, True)
        if not secret and previous.get('secret') and previous.get('url') != endpoint:
            raise Review('Beim Adresswechsel den Schlüssel neu eingeben')
        if not secret and not previous.get('secret') and key not in ('deezer','listenbrainz','qdrant','web',*lists.SOURCES):
            raise Review('Schlüssel oder Zugriffstoken fehlt')
        scope = text(p.get('scope', ''), 128, True)
        if (key in ('plex', 'jellyfin') and not secret and scope != previous.get('scope')
                and str(previous.get('secret', '')).startswith('ref74:')):
            raise Review('Für einen anderen Bereich die Verknüpfung erneut freigeben.')
        if scope_label and (not SAFE.fullmatch(scope) or key in ('plex','tautulli') and not scope.isdigit()):
            raise Review('Gültige Kennung für „'+scope_label+'“ angeben')
        from music_discovery24 import settings
        extra=settings(key,endpoint,p)
        if key in ('streamrip','lucida'):
            extra.update(lists.streams.validate(key,p,previous,ctx))
        if key=='dabmusic' and extra.get('user') and not secret and not previous.get('secret'):
            raise Review('DAB-Anmeldung erfordert ein Passwort')
        if 'read_timeout' in p:
            timeout=p['read_timeout']
            if type(timeout) is not int or not 1<=timeout<=90:
                raise Review('Lesezeitlimit zwischen 1 und 90 Sekunden wählen')
            extra['read_timeout']=timeout
        if (key in ('spotify','subsonic','dabmusic') and not secret and
                any(previous.get(k,default)!=extra.get(k,default) for k,default in [('user',''),('auth','api'),('client','')])):
            raise Review('Beim Anmeldewechsel das Geheimnis erneut eingeben')
        config[key] = dict(url=endpoint,scope=scope,secret=ctx['seal'](secret) if secret else previous.get('secret'),**extra)
    if key=='web' and key in config and previous.get('session31') and config.get(key,{}).get('url')==previous.get('url') and not secret:
        config[key]['session31']=previous['session31']
    if key=='youtube':
        if key in config and previous.get("google32") and not secret:
            config[key]["google32"]=previous["google32"]
        if previous!=config.get(key):
            db.put("youtube32.pending",{})
            if ctx.get("ops"):
                ctx["ops"].put("youtube32.cache",{})
    if key=='streamrip' and previous!=config.get(key):
        db.put('tidal31.pending',{})
        db.put('deezer33.pending',{})
    if key in metadata.CATALOGUES and previous!=config.get(key):
        metadata.flush(db,key,ctx,previous)
    db.put('discovery', config)
    if previous and config.get(key)!=previous:
        watches=db.get(lists.WATCH,{})
        retained={k:v for k,v in watches.items() if v['source']!=key}
        if len(retained)!=len(watches):
            lists.persist(db,retained)
        if db.get('suggestions',{}).get('source')==key:
            db.put('suggestions',{})


def profiles(db):
    import discovery25_proxy
    saved = db.get('discovery', {})
    return {'proxy':discovery25_proxy.get(db),'sources': {key:dict(title=title,url=saved.get(key,{}).get('url',fixed),fixed=bool(fixed),
                                  hint=hint,modes={'default':hint,**MODES.get(key,{})},
                                  scopeLabel=label,scope=saved.get(key,{}).get('scope',''),
                                  configured=key in saved,secret=bool(saved.get(key,{}).get('secret')),
                                  profile_revision=digest([key, scope_profile(saved.get(key, {}))]),
                                  options=lists.streams.public(saved.get(key,{}))|{k:v for k,v in saved.get(key,{}).items() if k in ('include','monitored','auth','user','client','read_timeout',*spotify.DEFAULT,*metadata.FIELDS)})
                        for key,(title,fixed,hint,label) in SOURCES.items()},
            'enabled':db.config['enabled'],'recommendations':db.config['recommendations'],
            'playlist':db.config['playlist'], 'limits':db.get('discovery-limits',dict(count=3,seconds=3600))}


def feed(key, cfg, ctx, query, limit, mode='default', period='overall'):
    if mode!='default' and mode not in MODES.get(key,{}):
        raise Review('Unbekannter Abfragetyp für diese Quelle')
    _, fixed, _, _ = SOURCES[key]
    base = fixed or origin(cfg['url'])
    from music_lidarr import bound_secret
    token = bound_secret(ctx, cfg['secret'], 'discovery', key, base,
                         scope=cfg.get('scope', '') if key in ('plex', 'jellyfin') else '') if cfg.get('secret') else ''
    scope = cfg['scope']
    headers = {'Accept':'application/json','User-Agent':'Books-and-Audio/0.1'}
    if key in metadata.CATALOGUES:
        headers['User-Agent']=cfg.get('user_agent',headers['User-Agent'])
        limit=min(limit,cfg.get('page_size',50))
    def read(route, params=None, body=None):
        if 'media_allowed' in ctx and not ctx['media_allowed']():
            raise Review('Medienfenster abgelaufen')
        if key in metadata.CATALOGUES and 'first_page' in cfg and not (key=='lastfm' and mode=='default'):
            params=metadata.page(key,cfg,params)
        timeout=cfg.get('read_timeout',20)
        options={'read_timeout':timeout} if timeout!=20 else {}
        if key=='web' and route=='/search':
            import providers31
            if cfg.get('session31') or providers31.pause(ctx,cfg):
                return providers31.catalogue(cfg,ctx,params,headers)
        return request(base+route, params or {}, headers, body,**options)
    def item(title, artist='', album='', ident='', kind='track'):
        return dict(title=' '.join(str(title or '').split())[:240],
                    artist=' '.join(str(artist or '').split())[:160],
                    album=' '.join(str(album or '').split())[:240],
                    ref=str(ident or '')[:128],kind=kind)
    import music_discovery24 as extra
    if key=='spotify' and cfg.get('client'):
        token=extra.spotify(cfg['client'],token)
    if key=='streamrip':
        yield from lists.streams.feed(cfg,ctx,query,mode,limit,item)
    elif key=='lucida':
        if token:headers['Authorization']='Bearer '+token
        yield from lists.streams.lucida(cfg,query,mode,limit,read,item)
    elif key in lists.SOURCES:
        if key=='dabmusic' and cfg.get('user'):
            from music_transfer25 import session
            headers['Cookie']=session(base,cfg['user'],token)
        elif token:
            headers['Authorization']='Bearer '+token
        yield from lists.feed(key,scope,query,mode,limit,read,item)
    elif key=='lastfm' and mode.startswith('top_'):
        if not SAFE.fullmatch(query):
            raise Review('Last.fm-Nutzername statt URL angeben')
        types={'top_artists':('topartists','artist'), 'top_albums':('topalbums','album'),
               'top_tracks':('toptracks','track')}
        group,kind=types[mode]
        if period not in ('overall','7day','1month','3month','6month','12month'):
            raise Review('Zeitraum für Last.fm prüfen')
        data=read('/2.0/',dict(method='user.get'+group,user=query,period=period,api_key=token,
                               format='json',limit=limit))
        for row in data[group][kind][:limit]:
            name=row['name']
            creator=name if kind=='artist' else row['artist']['name']
            yield item(name,creator,name if kind=='album' else '',row.get('mbid'),kind=kind)
    elif key=='listenbrainz' and (mode=='default' or mode in extra.MIXES):
        if token:
            headers['Authorization']='Token '+token
        yield from extra.jams(query,mode,limit,read,item)
    elif key=='listenbrainz':
        if not SAFE.fullmatch(query):
            raise Review('ListenBrainz-Nutzername statt URL angeben')
        if token:
            headers['Authorization']='Token '+token
        if mode in ('artists','releases','release-groups'):
            if period not in ('overall','this_week','this_month','this_year','all_time'):
                raise Review('Zeitraum für ListenBrainz prüfen')
            result=read('/1/stats/user/'+query+'/'+mode,
                        dict(count=limit,offset=0,range='all_time' if period=='overall' else period))['payload']
            if result.get('user_id') and norm(result['user_id'])!=norm(query):
                raise Review('ListenBrainz-Konto hat sich geändert')
            prefix=mode.replace('-','_')[:-1]
            for row in result[prefix+'s'][:limit]:
                name=row[prefix+'_name']
                yield item(name,row['artist_name'],'' if prefix=='artist' else name,row.get(prefix+'_mbid'),
                           kind='artist' if prefix=='artist' else 'album')
        elif mode=='recommendations':
            # Recording IDs differ from album release-group IDs. Resolve only on explicit request.
            result=read('/1/cf/recommendation/user/'+query+'/recording',dict(count=limit,offset=0))['payload']
            if result.get('user_name') and norm(result['user_name'])!=norm(query):
                raise Review('ListenBrainz-Konto hat sich geändert')
            for row in result['mbids'][:limit]:
                ident=row.get('recording_mbid')
                if MBID.fullmatch(ident or ''):
                    yield item('Aufnahme '+ident,ident=ident,kind='recording')
        else:
            suffix={'lists':'','created':'/createdfor','suggested':'/recommendations'}[mode]
            result=read('/1/user/'+query+'/playlists'+suffix,dict(count=limit,offset=0))
            for info in result['playlists'][:limit]:
                playlist=info['playlist']
                ident=playlist['identifier'].rstrip('/').split('/')[-1]
                if MBID.fullmatch(ident):
                    yield item(playlist['title'],ident=ident,kind='playlist')
    elif key=='spotify' and mode=='lists':
        if not SAFE.fullmatch(query):
            raise Review('Spotify-Nutzerkennung statt URL angeben')
        headers['Authorization']='Bearer '+token
        route='/v1/me/playlists' if query=='me' else '/v1/users/'+query+'/playlists'
        for playlist in read(route,dict(limit=limit))['items']:
            if playlist and SAFE.fullmatch(playlist.get('id') or ''):
                yield item(playlist['name'],ident=playlist['id'],kind='playlist')
    elif key == 'lastfm' and mode=='albums':

        data = read('/2.0/', dict(method='artist.getTopAlbums', artist=query, api_key=token,
                                  format='json', limit=limit))
        for row in data['topalbums']['album']:
            yield item(row['name'],row['artist']['name'],row['name'],row.get('mbid'),'album')
    elif key == 'lastfm':
        offset=(cfg.get('first_page',1)-1)*limit
        if offset+limit>1000:raise Review('Bei ähnlichen Künstlern nur die ersten 1.000 Treffer abrufen')
        data = read('/2.0/', dict(method='artist.getSimilar', artist=query, api_key=token,
                                  format='json', limit=offset+limit))
        for row in data['similarartists']['artist'][offset:offset+limit]:
            yield item(row['name'], row['name'], ident=row.get('mbid'),kind='artist')
    elif key == 'spotify' and mode!='default':
        headers['Authorization'] = 'Bearer '+token
        for row in spotify.search(mode,query,cfg,read,limit):
            if not row or row.get('type')!=mode:
                continue
            artist=row['name'] if mode=='artist' else row['artists'][0]['name']
            album=row['name'] if mode=='album' else (row.get('album') or {}).get('name')
            entry=item(row['name'],artist,album,row['id'],mode)
            if mode=='album':
                entry.update(release_date=spotify.year(row.get('release_date')),tracks=spotify.count(row.get('total_tracks')))
            yield entry
    elif key == 'spotify':
        if not SAFE.fullmatch(query):
            raise Review('Playlist-ID ohne URL eingeben')
        headers['Authorization'] = 'Bearer '+token
        for entry in read('/v1/playlists/'+query+'/items',dict(limit=limit))['items']:
            row = entry.get('item') or entry.get('track')
            if row and row.get('type')=='track' and row.get('artists'):
                yield item(row['name'],row['artists'][0]['name'],(row.get('album') or {}).get('name'),row['id'])
    elif key == 'deezer' and mode in ('album','artist'):
        for row in read('/search/'+mode,dict(q=query,limit=limit))['data']:
            if mode=='artist':
                yield item(row['name'],row['name'],ident=row['id'],kind='artist')
            else:
                yield item(row['title'],row['artist']['name'],row['title'],row['id'],'album')
    elif key == 'deezer':
        if mode=='playlist':
            if not re.fullmatch('[1-9][0-9]{0,18}', query):
                raise Review('Numerische Deezer-Playlist-ID eingeben')
            data=read('/playlist/'+query+'/tracks',dict(limit=limit))
        else:
            data=read('/search',dict(q=query,limit=limit))
        for row in data['data']:
            yield item(row['title'],row['artist']['name'],row['album']['title'],row['id'])
    elif key == 'discogs':
        headers['Authorization'] = 'Discogs token='+token
        for row in read('/database/search',dict(type='release',q=query,per_page=limit))['results']:
            artist, _, title = row['title'].partition(' - ')
            yield item(title or artist,artist if title else '',title,row['id'],'album')
    elif key == 'youtube' and mode=='playlist':
        if not SAFE.fullmatch(query):
            raise Review('Playlist-ID ohne URL eingeben')
        params=dict(part='snippet',playlistId=query,key=token,maxResults=limit)
        if cfg.get('google32'):
            import youtube32
            if 'media_allowed' in ctx and not ctx["media_allowed"]():
                raise Review('Medienfenster abgelaufen')
            headers['Authorization']='Bearer '+youtube32.authorization(cfg,ctx)
            params.pop("key")
        for row in read('/youtube/v3/playlistItems',params)['items']:
            snippet=row['snippet']
            if snippet.get('videoOwnerChannelTitle') and snippet.get('resourceId',{}).get('videoId'):
                yield item(snippet['title'],snippet['videoOwnerChannelTitle'],ident=snippet['resourceId']['videoId'])
    elif key == 'youtube':
        params=dict(part='snippet',type='video',videoCategoryId=10,q=query,key=token,maxResults=limit)
        if mode=='all':params.pop('videoCategoryId')
        for row in read('/youtube/v3/search',params)['items']:
            yield item(row['snippet']['title'],row['snippet']['channelTitle'],ident=row['id']['videoId'])
    elif key == 'plex':
        headers['X-Plex-Token'] = token
        params = dict(type=10, title=query, **{'X-Plex-Container-Size':limit})
        for row in read('/library/sections/'+scope+'/all',params)['MediaContainer'].get('Metadata',[]):
            if row.get('type')=='track' and str(row.get('ratingKey','')).isdigit():
                yield item(row['title'],row.get('grandparentTitle'),row.get('parentTitle'),row['ratingKey'])
    elif key == 'tautulli':
        params = dict(apikey=token,cmd='get_history',media_type='track',user_id=scope,search=query,length=limit)
        for row in read('/api/v2',params)['response']['data']['data']:
            if str(row.get('user_id')) == scope and row.get('media_type')=='track':
                yield item(row['title'],row.get('grandparent_title'),row.get('parent_title'),row.get('rating_key'))
    elif key == 'jellyfin':
        from music_care import jellyfin_headers
        headers.update(jellyfin_headers(token))
        params = dict(userId=scope,recursive='true',includeItemTypes='Audio',filters='IsPlayed',limit=limit,
                      sortBy='DatePlayed',sortOrder='Descending',searchTerm=query)
        for row in read('/Items',params)['Items']:
            if row.get('Type')=='Audio' and row.get('UserData',{}).get('Played') is True:
                yield item(row['Name'],(row.get('Artists') or [''])[0],row.get('Album'),row['Id'])
    elif key == 'subsonic':
        params = dict(extra.subsonic(cfg,token),f='json')
        if mode in ('search','artist','album'):
            route,section,field='search3','searchResult3','song' if mode=='search' else mode
            params.update(query=query,artistCount=0,albumCount=0,songCount=0)
            params[field+'Count']=limit
        elif mode=='playlist':
            route,section,field='getPlaylist','playlist','entry'
            params.update(id=query)
        else:
            route,section,field='getSimilarSongs2','similarSongs2','song'
            params.update(id=query,count=limit)
        result = read('/rest/'+route+'.view',params)['subsonic-response']
        if result.get('status')!='ok':
            raise Review('OpenSubsonic lehnt die Anfrage ab')
        for row in result.get(section,{}).get(field,[])[:limit]:
            if field=='album':yield item(row['name'],row.get('artist'),row['name'],row['id'],'album')
            elif field=='artist':yield item(row['name'],row['name'],ident=row['id'],kind='artist')
            else:yield item(row['title'],row.get('artist'),row.get('album'),row['id'])
    elif key == 'qdrant':
        if token:
            headers['api-key'] = token
        if query.startswith('['):
            point = json.loads(query)
            if (not isinstance(point,list) or not 1<=len(point)<=4096 or
                    not all(type(v) in (float,int) and math.isfinite(v) for v in point)):
                raise Review('Embedding als Liste endlicher Zahlen eingeben')
        elif query.isdigit() and len(query)<20:
            point = int(query)
        elif MBID.fullmatch(query):
            point = query
        else:
            raise Review('Punkt-ID oder Embedding fehlt')
        for row in read('/collections/'+scope+'/points/query',
                        body=dict(query=point,limit=limit,with_payload=True))['result']['points']:
            meta=row.get('payload') or {}
            if meta.get('artist_name'):
                yield item(meta['artist_name'],meta['artist_name'],ident=row['id'],kind='artist')
            else:
                yield item(meta.get('title'),meta.get('artist'),meta.get('album'),row['id'])
    elif key in ('sonarr','radarr'):
        headers['X-Api-Key'] = token
        for row in read('/api/v3/'+('series' if key=='sonarr' else 'movie')):
            if norm(query) in norm(row['title']) and extra.soundtrack_allowed(row,cfg):
                yield item(row['title']+' Soundtrack',album=row['title']+' Soundtrack',ident=row['id'],kind='album')
    elif key == 'slskd' and mode=='responses':
        if not MBID.fullmatch(query):
            raise Review('Gültige slskd-Such-ID eingeben')
        headers['X-API-Key'] = token
        for response in read('/api/v0/searches/'+query+'/responses'):
            for row in response.get('files',[]):
                if row.get('isLocked'):
                    continue
                name=re.split(r'[\\/]',row.get('filename',''))[-1]
                if name:
                    # Reference the selected peer result without exposing names or full paths in suggestions.
                    yield item(name,ident=digest([query,response.get('username'),row['filename'],row.get('size')]))
    elif key == 'slskd':
        headers['X-API-Key'] = token
        for owner in read('/api/v0/transfers/downloads'):
            for folder in owner.get('directories',[]):
                for row in folder.get('files',[]):
                    name = re.split(r'[\\/]',row.get('filename',''))[-1]
                    if norm(query) in norm(name):
                        yield item(name, ident=row.get('id'))
    elif key == 'web':
        if token:
            headers['Authorization'] = 'Bearer '+token
        for row in read('/search',dict(q=query,limit=limit))['items']:
            yield item(row.get('title'),row.get('artist'),row.get('album'),row.get('id'))


def fetch(db, ctx, p):
    source = p.get('source')
    if source=='streamrip' and p.get('mode') in ('tidal_album','tidal_track'):
        import providers31
        providers31.refresh(db,ctx)
    cfg = db.get('discovery',{}).get(source)
    if not cfg or source not in SOURCES:
        raise Review('Quelle zuerst einrichten')
    limit = positive(p.get('limit',20))
    if limit>50:
        raise Review('Maximal 50 Vorschläge pro Abruf')
    query = text(p.get('query'), 48000 if source=='qdrant' else 160)
    import music_transfer24 as transfers
    restrictions=db.get('transfer-settings',{})
    criteria=lists.streams.requested(p,cfg) if source in ('streamrip','lucida') else {}
    seen, rows = set(), []
    for row in metadata.browse(db,source,cfg,ctx,query,limit,p.get('mode','default'),p.get('period','overall')):
        key = digest([source,row])
        if not row['title'] or key in seen or transfers.denied(row,source,restrictions) or not lists.streams.accepted(row,cfg,criteria):
            continue
        seen.add(key)
        rows.append(dict(row,id=key))
        if len(rows)>=limit:
            break
    batch = digest([rows, cfg, db.config, time.time_ns()])
    db.put('suggestions',dict(source=source,batch=batch,rows=rows,stamp=time.time(),config=digest([scope_profile(cfg), db.config]),
                              search=query if source=='slskd' and p.get('mode')=='responses' else ''))
    return dict(batch=batch,rows=rows)


def selection(db, p):
    batch = db.get('suggestions',{})
    cfg = db.get('discovery',{}).get(batch.get('source'))
    if (not cfg or batch.get('batch')!=p.get('batch') or time.time()-batch['stamp']>1800
            or batch['config']!=digest([scope_profile(cfg), db.config])):
        raise Review('Vorschläge neu abrufen')
    if batch.get('mix'):
        import discovery23_playlists as mixes
        row=db.get(mixes.STORE,{}).get(batch['mix'])
        if not row or row['scope']!=mixes.scope(db,row['config']) or row['rows']!=batch['rows']:
            raise Review('Vorlage wurde geändert. Entwurf erneut öffnen')
    ids = p.get('ids')
    if not isinstance(ids,list) or not 1<=len(ids)<=50 or not all(isinstance(s,str) for s in ids):
        raise Review('Mindestens einen Vorschlag wählen')
    rows = [r for r in batch['rows'] if r['id'] in ids]
    if len(rows)!=len(ids):
        raise Review('Unbekannte oder doppelte Auswahl')
    return batch['source'], rows


def lookup(api, term, kind):
    if kind not in ('artist','album'):
        raise Review('Künstler oder Album wählen')
    options=[]
    for row in api.get(kind+'/lookup', term=term)[:25]:
        artist = row if kind=='artist' else row.get('artist') or {}
        mbid = row.get('foreignAlbumId' if kind=='album' else 'foreignArtistId','')
        aid = artist.get('foreignArtistId','')
        if not MBID.fullmatch(mbid or '') or not MBID.fullmatch(aid or ''):
            continue
        options.append(dict(id=mbid, artistId=aid, artist=text(artist.get('artistName'),240),
                            title=text((row.get('title') if kind=='album' else artist.get('artistName')),240),
                            year=str(row.get('releaseDate') or '')[:4],exists=bool(row.get('id')),
                            localId=positive(row['id']) if row.get('id') else None,kind=kind))
    return options


def lidarr_preview(api, cfg, p):
    from library47_services import artist_rows
    kind=p.get('kind')
    matches=[r for r in lookup(api,text(p.get('term'),240),kind) if r['id']==p.get('id')]
    if len(matches)!=1 or matches[0]['exists']:
        raise Review('Kein eindeutiger neuer Eintrag')
    record=matches[0]
    artist_id=record['artistId']
    # Keep custom discovery adapters in charge of their own validation.
    # In particular the archive adapter checks every artist path and release.
    from music_lookup54 import select
    from music_lidarr import Lidarr as LiveClient
    catalogue = select(api, {artist_id}) if isinstance(api, LiveClient) else None
    rows = catalogue.artists if catalogue else artist_rows(api)
    known=[a for a in rows if a.get('foreignArtistId')==artist_id]
    if len(known)>1 or (known and kind=='artist'):
        raise Review('Künstler bereits vorhanden oder Zuordnung unklar')
    # Lidarr removes a matching list exclusion during manual additions. Never override it.
    if any(entry['foreignId'].casefold() in (artist_id.casefold(),record['id'].casefold())
           for entry in api.get('importlistexclusion')):
        raise Review('Künstler oder Album in Lidarr von Importlisten ausgeschlossen')
    if not any(r.get('path')==cfg['library'] for r in api.get('rootfolder')):
        raise Review('Musikbibliothek nicht als Lidarr-Stamm bestätigt')
    artist=dict(artistName=record['artist'],foreignArtistId=artist_id)
    if known:
        existing=known[0]
        relative(existing['path'],cfg['library'])
        if set(existing.get('tags',[])) & set(cfg['protected_tags']):
            raise Review('Geschützter Künstler')
        # AlbumController validates both profile IDs and root even for a known artist.
        artist.update(id=positive(existing['id']),qualityProfileId=positive(existing['qualityProfileId']),
                      metadataProfileId=positive(existing['metadataProfileId']),rootFolderPath=cfg['library'])
    else:
        quality=positive(p.get('quality'))
        meta=positive(p.get('metadata'))
        if (not any(q['id']==quality for q in api.get('qualityprofile'))
                or not any(m['id']==meta for m in api.get('metadataprofile'))):
            raise Review('Profile haben sich geändert')
        artist.update(qualityProfileId=quality,metadataProfileId=meta,rootFolderPath=cfg['library'],
                      monitored=False,monitorNewItems='none',addOptions=dict(monitor='none',searchForMissingAlbums=False))
    body = artist if kind=='artist' else dict(title=record['title'],artist=artist,
                foreignAlbumId=record['id'],monitored=False,addOptions={'searchForNewAlbum':False})
    if kind=='album' and known:
        body['artistId']=artist['id']
    preview=dict(record=record,body=body,newArtist=not known,kind=kind)
    if kind=='artist' and any(k in p for k in ('monitor','root','tag','search')):
        import discovery25_artist
        preview['tag']=discovery25_artist.select(api,p,cfg,artist)
    return preview


def native_album(album,cfg):
    artist=album['artist']
    if (not MBID.fullmatch(album.get('foreignAlbumId','')) or
            not MBID.fullmatch(artist.get('foreignArtistId','')) or
            positive(album['artistId'])!=positive(artist['id']) or
            set(artist.get('tags',[])) & set(cfg['protected_tags'])):
        raise Review('Geschützter Künstler oder unklare Zuordnung')
    relative(artist['path'],cfg['library'])
    statistics=album.get('statistics') or {}
    return dict(localId=positive(album['id']),id=album['foreignAlbumId'],artistId=artist['foreignArtistId'],
                title=text(album['title'],240),artist=text(artist['artistName'],240),
                monitored=album.get('monitored') is True and artist.get('monitored') is True,
                tracks=statistics.get('trackFileCount'),total=statistics.get('totalTrackCount'),
                year=str(album.get('releaseDate') or '')[:4])


def wanted(api,cfg,p):
    kind=p.get('kind')
    page=positive(p.get('page',1))
    if kind not in ('missing','cutoff') or page>1000:
        raise Review('Liste und Seite prüfen')
    data=api.get('wanted/'+kind,page=page,pageSize=25,includeArtist='true',monitored='true')
    rows=[]
    for album in data['records'][:25]:
        try:
            row=native_album(album,cfg)
            if row['monitored']:
                rows.append(row)
        except (ValueError,TypeError,KeyError):
            continue
    return dict(rows=rows,page=page,more=data['totalRecords']>page*25,skipped=len(data['records'])-len(rows))


def releases(db,api,ctx,p,confirmed):
    """Only Lidarr's interactive GET. No grabs, commands or direct client access."""
    from music22 import require_window
    cfg=db.config
    album=positive(p.get('localId'))
    record=native_album(api.get('album/'+str(album)),cfg)
    if record['localId']!=album or record['id']!=p.get('id'):
        raise Review('Album wurde ausgetauscht')
    indexers=sorted((positive(i['id']),text(i['name'],160),text(i['implementation'],160))
                    for i in api.get('indexer') if i.get('enableInteractiveSearch') is True)
    if not indexers:
        raise Review('In Lidarr ist kein Indexer für interaktive Suchen aktiviert')
    now=time.time()
    limits=db.get('discovery-limits',dict(count=3,seconds=3600))
    past=[e for e in db.get('discovery-searches',[]) if now-e['stamp']<limits['seconds']]
    if len(past)>=limits['count'] or any(e['id']==record['id'] for e in past):
        raise Review('Suchlimit oder Wartezeit für dieses Album erreicht')
    key=digest([record,indexers,cfg,limits])
    if not confirmed:
        db.put('discovery-release-preview',dict(stamp=now,key=key))
        return dict(record=record,indexers=[i[1] for i in indexers],key=key,
                    remaining=limits['count']-len(past))
    proof=db.get('discovery-release-preview',{})
    if (proof.get('key')!=key or p.get('key')!=key or not 0<=now-proof['stamp']<=900):
        raise Review('Suchvorschau aktualisieren')
    api.check_idle()
    require_window(ctx)
    # A timeout may already have consumed provider quota. Count it before dispatch.
    db.put('discovery-release-preview',{})
    db.put('discovery-searches',past+[dict(stamp=now,id=record['id'])])
    allowed={i[0]:i[1] for i in indexers}
    import music_blocks32
    blocked=music_blocks32.active(db)
    rows=[]
    for r in api.get('release',albumId=album):
        if r.get('indexerId') not in allowed:
            continue
        if music_blocks32.matches(blocked, dict(r,indexer=allowed[r['indexerId']])):
            continue
        rows.append(dict(title=' '.join(str(r.get('title') or '').split())[:240],
                         indexer=allowed[r['indexerId']],quality=str(((r.get('quality') or {}).get('quality')
                             or {}).get('name') or '')[:80],size=r.get('size') if type(r.get('size')) is int else None,
                         approved=r.get('approved') is True and not r.get('temporarilyRejected') and not r.get('rejected')))
        if len(rows)>=50:
            break
    return dict(rows=rows)


def plex_preview(cfg,ctx,rows,title,strict=False,managed=None):
    headers = {'Accept':'application/json','X-Plex-Token':ctx['unseal'](cfg['secret'])}
    base=origin(cfg['url'])
    server=request(base+'/',{},headers)['MediaContainer']['machineIdentifier']
    ids=','.join(r['ref'] for r in rows)
    if not SAFE.fullmatch(server) or not re.fullmatch('[0-9]+(,[0-9]+)*',ids):
        raise Review('Ungültige Plex-Bibliothek')
    actual=request(base+'/library/metadata/'+ids,{},headers)['MediaContainer']['Metadata']
    facts={str(r['ratingKey']):r['title'] for r in actual if r.get('type')=='track'}
    if len(facts)!=len(rows) or any(facts.get(r['ref'])!=r['title'] for r in rows):
        raise Review('Plex-Titelliste wurde geändert')
    if strict:
        from music22 import require_window
        from music_care import safe
        from third_party.discovery import powarr as engine
        identities={str(r['ratingKey']):r for r in actual if r.get('type')=='track'}
        for row in rows:
            track=identities[row['ref']]
            if (str(track.get('librarySectionID'))!=cfg['scope']
                    or safe(track.get('grandparentTitle'))!=row['artist']
                    or safe(track.get('parentTitle'))!=row['album']):
                raise Review('Bibliothek, Künstler oder Album haben sich geändert')
        require_window(ctx)
        existing=request(base+'/playlists',dict(playlistType='audio',title=title),headers)['MediaContainer']
        same=[r for r in existing.get('Metadata',[]) if engine._norm_title(r.get('title'))==engine._norm_title(title)]
        if managed:
            if (managed['server']!=server or len(same)!=1 or str(same[0].get('ratingKey'))!=managed['key']
                    or same[0].get('title')!=title or same[0].get('smart') or same[0].get('playlistType')!='audio'):
                raise Review('Plex-Server oder Liste haben sich geändert')
        elif same:
            raise Review('In Plex existiert bereits eine Liste mit diesem Namen. Anderen Namen wählen')
    return dict(title=title,type='audio',smart=0,
                uri='server://'+server+'/com.plexapp.plugins.library/library/metadata/'+ids)


def m3u(api, cfg, rows, local=False):
    artists = api.get('artist')
    tracks, seen, lines = {}, set(), ['#EXTM3U']
    skipped = []
    for row in rows:
        matches = [a for a in artists if norm(a['artistName'])==norm(row['artist'])]
        if (len(matches)!=1 or row['kind']!='track' or
                set(matches[0].get('tags',[])) & set(cfg.get('protected_tags',[]))):
            skipped.append(row['title'])
            continue
        artist = positive(matches[0]['id'])
        if artist not in tracks:
            if len(tracks)>=8:
                raise Review('Maximal acht Künstler pro lokaler Playlist')
            files = {f['id']:f['path'] for f in api.get('trackfile',artistId=artist)}
            albums = {a['id']:a['title'] for a in api.get('album',artistId=artist)}
            tracks[artist] = [(t,files[t['trackFileId']],albums.get(t.get('albumId')))
                              for t in api.get('track',artistId=artist)
                              if t.get('trackFileId') in files]
        hits = [(t,path) for t,path,album in tracks[artist] if norm(t['title'])==norm(row['title'])
                and (not row['album'] or norm(album)==norm(row['album']))]
        if len(hits)!=1 or hits[0][1] in seen:
            skipped.append(row['title'])
            continue
        t,path=hits[0]
        rel=relative(path,cfg['library'])
        seen.add(path)
        lines.extend(['#EXTINF:'+str(int(t['duration']/1000))+','+row['artist']+' - '+row['title'],'./'+str(rel) if local else path])
    return dict(playlist='\n'.join(lines)+'\n',count=len(seen),skipped=skipped)


FEATURES = {
    'MetaMix':('metamix',), 'Discogs':('discogs',),
    'Deezer':('deezer',), 'Last.fm':('lastfm',), 'Liedtexte':('lyrics','lrclib','genius'),
    'Spotify':('spotify',), 'YouTube':('youtube','ytdlp'), 'Slskd':('slskd','soulseek'),
    'Subsonic':('subsonic',), 'ListenBrainz':('listenbrainz',),
    'Lautstärke':('replaygain',), 'Konvertierung':('ffmpeg','audioconverter'),
}


def capabilities(api):
    """Only GET registered provider contracts and schemas. Never return credentials."""
    status = api.get('system/status')
    if status.get('appName') != 'Lidarr':
        raise Review('Lidarr konnte nicht bestätigt werden')
    signals = {name:dict(available=[],configured=[],enabled=[]) for name in FEATURES}
    unknown=[]
    for category in ('indexer','downloadclient','importlist','metadata','metadataprovider','notification'):
        for schema in (False, True):
            route=category+('/schema' if schema else '')
            try:
                items=api.get(route)
            except (OSError,ValueError,RuntimeError):
                unknown.append(route)
                continue
            if not isinstance(items,list):
                unknown.append(route)
                continue
            for item in items:
                if not isinstance(item,dict):
                    continue
                names = [str(item.get(k) or '') for k in ('implementation','implementationName','configContract')]
                # Only field identifiers, no values, display names or help text.
                names += [str(f.get('name') or '') for f in item.get('fields') or [] if isinstance(f,dict)]
                evidence = ' '.join(re.sub('[^a-z0-9]','',n.casefold()) for n in names)
                for label,tokens in FEATURES.items():
                    if not any(token in evidence for token in tokens):
                        continue
                    signal=signals[label]
                    if category not in signal['available']:
                        signal['available'].append(category)
                    if not schema and category not in signal['configured']:
                        signal['configured'].append(category)
                    if not schema and category not in signal['enabled'] and any(item.get(k) is True for k in
                            ('enable','enabled','enableRss','enableAutomaticSearch','enableInteractiveSearch')):
                        signal['enabled'].append(category)
    return dict(version=str(status['version'])[:64],features=signals,unknown=unknown)


def execute(db, api, action, p, ctx):
    if action.startswith('provider31_'):
        import providers31
        return providers31.handle(db,ctx,action[len('provider31_'):],p)
    if action.startswith('arr31_'):
        import arr31
        return arr31.handle(db, api, ctx, action[6:], p)
    if action=='lastfm_portrait':
        from discovery25_samples import previews
        if not db.config["recommendations"]:
            raise Review("Musikvorschläge aktivieren")
        artist=text(p.get("artist"),160)
        return previews(db,ctx,[{"artist":artist}],{"provider":"lastfm","consent":p.get("consent")})
    if action=='spotify_compare':return spotify.compare(db,ctx,p)
    if action.startswith('score_'):
        import discovery25_scores
        return discovery25_scores.handle(db,ctx,api,action[6:],p)
    if action.startswith('delivery_'):
        import music_transfer25
        return music_transfer25.handle(db,ctx,action[9:],p)
    if action.startswith('lists_'):
        return lists.handle(db,ctx,action[6:],p,api)
    if action.startswith('plus_'):
        import discovery23
        return discovery23.handle(db, api, ctx, action[5:], p)
    from music22 import require_window
    if action.startswith('transfer_'):
        import music_transfer22
        return music_transfer22.handle(db, api, ctx, action[9:], p)
    if action=='list':
        return profiles(db)
    if action=='proxy_save':
        import discovery25_proxy
        return discovery25_proxy.save(db,p)
    if action=='save':
        configure(db,ctx,p)
        return profiles(db)
    if action=='limits':
        count,seconds=positive(p.get('count')),positive(p.get('seconds'))
        if count>10 or not 300<=seconds<=86400:
            raise Review('1–10 Suchen je 300–86.400 Sekunden einstellen')
        db.put('discovery-limits',dict(count=count,seconds=seconds))
        return profiles(db)
    cfg = db.config
    if action in ('enrichment','enrich_save','metamix','smart_preview','smart_create'):
        import music_sources22 as external
        if action=='enrichment':
            return external.settings(db)
        if action=='enrich_save':
            return external.save(db,p)
        if not cfg['recommendations']:
            raise Review('Empfehlungen zuerst aktivieren')
        require_window(ctx)
        if action=='metamix' and cfg['enabled']:
            return external.metamix(db,ctx,api,p)
        if action in ('smart_preview','smart_create') and cfg['playlist']:
            return external.smart(db,ctx,p,action=='smart_create')
        raise Review('Lidarr oder Wiedergabelisten zuerst aktivieren')
    if action=='capabilities':
        if not cfg['enabled']:
            raise Review('Lidarr-Profil zuerst aktivieren')
        require_window(ctx)
        return capabilities(api)
    if not cfg['recommendations']:
        raise Review('Musikempfehlungen zuerst aktivieren')
    require_window(ctx)
    if action=='proxy_artist':
        import discovery25_proxy
        return discovery25_proxy.artist(db,api,ctx,p)
    if action=='soundtrack':
        import discovery23_sources
        return discovery23_sources.soundtrack(db,ctx,p)
    if action=='recording':
        from music_sources22 import MB, UA
        source, rows = selection(db,p)
        if (p.get('consent') is not True or source!='listenbrainz' or len(rows)!=1
                or rows[0]['kind']!='recording' or not MBID.fullmatch(rows[0]['ref'])):
            raise Review('Eine Aufnahme für MusicBrainz freigeben')
        if time.time()-db.get('mbLast',0)<1.1:
            raise Review('MusicBrainz kurz warten lassen')
        db.put('mbLast',time.time())
        ident=rows[0]['ref']
        result=request(MB+'/ws/2/recording/'+ident,dict(inc='artist-credits+releases',fmt='json'),
                       {'User-Agent':UA,'Accept':'application/json'})
        if result['id']!=ident:
            raise Review('Aufnahmekennung hat sich geändert')
        creator=''.join(c['name']+(c.get('joinphrase') or '') for c in result['artist-credit'])
        return dict(title=text(result['title'],240),artist=text(creator,240),kind='track',
                    albums=list(dict.fromkeys(text(r['title'],240) for r in result.get('releases',[])[:20])))
    if action=='compare_albums':
        return metadata.compare(db,ctx,p)
    if action=='fetch':
        import discovery25_proxy
        result=fetch(db,ctx,p)
        if discovery25_proxy.get(db)['auto']:
            names={r['artist'] for r in result['rows'] if r.get('artist')}
            if len(names)==1:
                try:
                    result['artists']=discovery25_proxy.artist(db,api,ctx,{'query':names.pop()},auto=True)
                except (ValueError,TypeError,KeyError,OSError,RuntimeError,AttributeError):
                    result['artist_error']=True
        return result
    if action in ('m3u','ai','plex_preview','plex_create'):
        source, rows = selection(db,p)
        if action!='ai' and not cfg['playlist']:
            raise Review('Wiedergabelisten zuerst aktivieren')
        if action=='ai':
            if source=='spotify':
                raise Review('Spotify-Daten sind für KI-Anfragen gesperrt')
            return ctx['ai']('music.playlist' if p.get('playlist') else 'music.recommend',
                dict(title=text(p.get('prompt'),240), candidates=[
                    {k:r[k] for k in ('id','title','artist','album')} for r in rows]))
        if action=='m3u':
            if not cfg['enabled']:
                raise Review('Lidarr-Verbindung zuerst aktivieren')
            return m3u(api,cfg,rows,local=p.get('relative') is True)
        if source!='plex':
            raise Review('Nur geprüfte Plex-Titel auswählen')
        profile=db.get('discovery')['plex']
        params=plex_preview(profile,ctx,rows,text(p.get('title')),bool(db.get('suggestions',{}).get('mix')))
        key=digest([params,p['batch']])
        if action=='plex_preview':
            db.put('plex-preview',key)
            return {'key':key,'count':len(rows),'title':params['title']}
        if (db.get('plex-preview')!=key or p.get('key')!=key or db.get('plex:'+key)):
            raise Review('Plex-Vorschau veraltet oder Auftrag bereits gesendet')
        require_window(ctx)
        db.put('plex:'+key,'sending')
        result=request(origin(profile['url'])+'/playlists',params,
                       {'Accept':'application/json','X-Plex-Token':ctx['unseal'](profile['secret'])},method='POST')
        saved=result['MediaContainer']['Metadata']
        if len(saved)!=1 or saved[0].get('title')!=params['title']:
            raise Review('Ergebnis in Plex prüfen. Auftrag nicht wiederholen.')
        db.put('plex:'+key,'created')
        db.put('createdPlaylists25',([int(time.time())]+db.get('createdPlaylists25',[]))[:2000])
        return {'created':True}
    if not cfg['enabled']:
        raise Review('Lidarr-Profil zuerst aktivieren')
    if action=='wanted':
        return wanted(api,cfg,p)
    if action in ('release_preview','releases'):
        return releases(db,api,ctx,p,action=='releases')
    if action=='lookup':
        import discovery25_artist
        return dict(roots=discovery25_artist.folders(api) if p.get('kind')=='artist' else [],defaultRoot=cfg['library'],
                    options=lookup(api,text(p.get('term'),240),p.get('kind')),
                    quality=[dict(id=q['id'],name=q['name']) for q in api.get('qualityprofile')],
                    metadata=[dict(id=m['id'],name=m['name']) for m in api.get('metadataprofile')])
    if action in ('preview','add'):
        preview=lidarr_preview(api,cfg,p)
        key=digest([cfg,preview])
        if action=='preview':
            db.put('discovery-preview',{'stamp':time.time(),'key':key})
            return dict(key=key,**preview)
        old=db.get('discovery-preview',{})
        marker='discovery-add:'+key
        if (old.get('key')!=key or time.time()-old['stamp']>900 or p.get('key')!=key or db.get(marker)):
            raise Review('Lidarr-Vorschau veraltet oder Auftrag bereits gesendet')
        api.check_idle()
        require_window(ctx)
        db.put(marker,'sending')
        import discovery25_artist
        saved=discovery25_artist.apply(api,ctx,cfg,preview)
        discovery25_artist.verify(preview,saved)
        db.put(marker,'created')
        return {'created':True,'id':positive(saved['id'])}
    raise Review('Unbekannte Entdeckungsfunktion')


def transfer_tick(db, api, ctx):
    if not db.get('transfer-open', []):
        due = db.get('arr31.due')
        if due is not None and time.time() >= due:
            import arr31
            if arr31.tick(db, api, ctx): return True
        copies=db.get('copyQueueDue25')
        if copies is not None and time.time()>=copies:
            import discovery25_batch
            if discovery25_batch.tick(db,ctx):return True
        advice=db.get('pendingAdviceDue25')
        if advice is not None and time.time()>=advice:
            import discovery24_cleanup
            if discovery24_cleanup.review_pending(db,ctx):return True
        if db.get('delivery25-open',[]):
            import music_transfer25
            if music_transfer25.tick(db,ctx):
                return True
        alarm=db.get('score25Due')
        if alarm is not None and time.time()>=alarm:
            import discovery25_scores
            if discovery25_scores.tick(db,api,ctx):return True
        alarm=db.get('samples25Due')
        if alarm is not None and time.time()>=alarm:
            import discovery25_samples
            if discovery25_samples.tick(db):return True
        alarm=db.get('slskd25Cleanup')
        if alarm is not None and time.time()>=alarm:
            import discovery25_peer
            if discovery25_peer.sweep(db,api,ctx):return True
        alarm=db.get('slskd25Due')
        if alarm is not None and time.time()>=alarm:
            import discovery25_peer
            if discovery25_peer.tick(db,ctx):return True
        if db.get('audioExportPending23'):
            import discovery23_export
            if discovery23_export.tick(db,api,ctx):
                return True
        if db.get('sniper23', {}).get('plan', {}).get('enabled'):
            import discovery23
            if discovery23.tick(db, api, ctx):
                return True
        if lists.due(db) and lists.tick(db,ctx,api):
            return True
        alarm=db.get('musicMixes23Due')
        if alarm is not None and time.time()>=alarm:
            import discovery23_playlists
            if discovery23_playlists.tick(db,api,ctx):
                return True
        alarm=db.get('audit24Due')
        if alarm is not None and time.time()>=alarm:
            import discovery24_imports
            if discovery24_imports.tick(db,ctx):
                return True
        alarm=db.get('musicPackAudit24Due')
        if alarm is not None and time.time()>=alarm:
            import discovery24_packs
            if discovery24_packs.tick(db,ctx):
                return True
        if db.get('studio25planDue') is not None:
            import discovery25_radio
            if discovery25_radio.tick(db,api,ctx):return True
        alarm=db.get('studio24Due')
        if alarm is not None and time.time()>=alarm:
            import discovery24
            if discovery24.tick(db,api,ctx):
                return True
        if db.get('librarySchedule23'):
            import discovery23_index
            return discovery23_index.tick(db,ctx)
        return False
    import music_transfer22
    return music_transfer22.tick(db,api,ctx)


def handle(action,payload,ctx):
    from music22 import database
    try:
        if action.startswith('care_'):
            import music_care
            return music_care.handle(action,payload,ctx)
        with database(ctx, action not in ('list','provider31_state')) as db:
            return execute(db,Lidarr(db.config,ctx),action,payload,ctx)
    except Review:
        raise
    except (ValueError,TypeError,KeyError,AttributeError,OverflowError,RuntimeError,OSError):
        if action in ('add','plex_create'):
            raise Review('Antwort unklar. Bibliothek vor erneutem Auftrag prüfen.') from None
        raise Review('Quelle, Zugriff und Antwortformat prüfen.') from None
