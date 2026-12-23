"""Read-only recommendation feeds. Explicit catalogue and Plex commits use fresh previews."""
import json
import math
import re
import time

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
    'web': ('Musik-Webdienst', '', 'Suchbegriff', ''),
}
MBID = re.compile(r'[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}', re.I)
SAFE = re.compile(r'[a-zA-Z0-9_-]{1,128}')
MODES = {
    'lastfm': {'albums':'Beliebte Alben eines Künstlers'},
    'spotify': {'track':'Titel suchen', 'album':'Alben suchen', 'artist':'Künstler suchen'},
    'youtube': {'playlist':'Videos einer Playlist · Playlist-ID'},
    'subsonic': {'search':'Titel suchen', 'playlist':'Playlist-ID'},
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
    if p.get('forget') is True:
        config.pop(key, None)
    else:
        _, fixed, _, scope_label = SOURCES[key]
        endpoint = fixed or origin(text(p.get('url'), 400))
        secret = text(p.get('key', ''), 4096, True)
        if not secret and previous.get('secret') and previous.get('url') != endpoint:
            raise Review('Beim Adresswechsel den Schlüssel neu eingeben')
        if not secret and not previous.get('secret') and key not in ('deezer','listenbrainz','qdrant','web'):
            raise Review('Schlüssel oder Zugriffstoken fehlt')
        scope = text(p.get('scope', ''), 128, True)
        if scope_label and (not SAFE.fullmatch(scope) or key in ('plex','tautulli') and not scope.isdigit()):
            raise Review('Gültige Kennung für „'+scope_label+'“ angeben')
        config[key] = dict(url=endpoint,scope=scope,secret=ctx['seal'](secret) if secret else previous.get('secret'))
    db.put('discovery', config)


def profiles(db):
    saved = db.get('discovery', {})
    return {'sources': {key:dict(title=title,url=saved.get(key,{}).get('url',fixed),fixed=bool(fixed),
                                  hint=hint,modes={'default':hint,**MODES.get(key,{})},
                                  scopeLabel=label,scope=saved.get(key,{}).get('scope',''),
                                  configured=key in saved,secret=bool(saved.get(key,{}).get('secret')))
                        for key,(title,fixed,hint,label) in SOURCES.items()},
            'enabled':db.config['enabled'],'recommendations':db.config['recommendations'],
            'playlist':db.config['playlist'], 'limits':db.get('discovery-limits',dict(count=3,seconds=3600))}


def feed(key, cfg, ctx, query, limit, mode='default'):
    if mode!='default' and mode not in MODES.get(key,{}):
        raise Review('Unbekannter Abfragetyp für diese Quelle')
    _, fixed, _, _ = SOURCES[key]
    base = fixed or origin(cfg['url'])
    token = ctx['unseal'](cfg['secret']) if cfg.get('secret') else ''
    scope = cfg['scope']
    headers = {'Accept':'application/json','User-Agent':'Books-and-Audio/0.1'}
    def read(route, params=None, body=None):
        return request(base+route, params or {}, headers, body)
    def item(title, artist='', album='', ident='', kind='track'):
        return dict(title=' '.join(str(title or '').split())[:240],
                    artist=' '.join(str(artist or '').split())[:160],
                    album=' '.join(str(album or '').split())[:240],
                    ref=str(ident or '')[:128],kind=kind)
    if key == 'lastfm' and mode=='albums':
        data = read('/2.0/', dict(method='artist.getTopAlbums', artist=query, api_key=token,
                                  format='json', limit=limit))
        for row in data['topalbums']['album']:
            yield item(row['name'],row['artist']['name'],row['name'],row.get('mbid'),'album')
    elif key == 'lastfm':
        data = read('/2.0/', dict(method='artist.getSimilar', artist=query, api_key=token,
                                  format='json', limit=limit))
        for row in data['similarartists']['artist']:
            yield item(row['name'], row['name'], ident=row.get('mbid'),kind='artist')
    elif key == 'listenbrainz':
        if not MBID.fullmatch(query):
            raise Review('Gültige Playlist-MBID eingeben')
        if token:
            headers['Authorization'] = 'Token '+token
        data = read('/1/playlist/'+query, dict(fetch_metadata='true'))
        for row in data['playlist'].get('track', []):
            yield item(row.get('title'),row.get('creator'),row.get('album'))
    elif key == 'spotify' and mode!='default':
        headers['Authorization'] = 'Bearer '+token
        data = read('/v1/search',dict(type=mode,q=query,limit=min(limit,10)))
        for row in data[mode+'s']['items']:
            if not row or row.get('type')!=mode:
                continue
            artist=row['name'] if mode=='artist' else row['artists'][0]['name']
            album=row['name'] if mode=='album' else (row.get('album') or {}).get('name')
            yield item(row['name'],artist,album,row['id'],mode)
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
        for row in read('/youtube/v3/playlistItems',params)['items']:
            snippet=row['snippet']
            if snippet.get('videoOwnerChannelTitle') and snippet.get('resourceId',{}).get('videoId'):
                yield item(snippet['title'],snippet['videoOwnerChannelTitle'],ident=snippet['resourceId']['videoId'])
    elif key == 'youtube':
        params=dict(part='snippet',type='video',videoCategoryId=10,q=query,key=token,maxResults=limit)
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
        headers['X-Emby-Token'] = token
        params = dict(userId=scope,recursive='true',includeItemTypes='Audio',filters='IsPlayed',limit=limit,
                      sortBy='DatePlayed',sortOrder='Descending',searchTerm=query)
        for row in read('/Items',params)['Items']:
            if row.get('Type')=='Audio' and row.get('UserData',{}).get('Played') is True:
                yield item(row['Name'],(row.get('Artists') or [''])[0],row.get('Album'),row['Id'])
    elif key == 'subsonic':
        params = dict(apiKey=token,v='1.16.1',c='BooksAndAudio',f='json')
        if mode=='search':
            route,section,field='search3','searchResult3','song'
            params.update(query=query,artistCount=0,albumCount=0,songCount=limit)
        elif mode=='playlist':
            route,section,field='getPlaylist','playlist','entry'
            params.update(id=query)
        else:
            route,section,field='getSimilarSongs2','similarSongs2','song'
            params.update(id=query,count=limit)
        result = read('/rest/'+route+'.view',params)['subsonic-response']
        if result.get('status')!='ok':
            raise Review('OpenSubsonic lehnt die Anfrage ab')
        for row in result.get(section,{}).get(field,[]):
            yield item(row['title'],row.get('artist'),row.get('album'),row['id'])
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
            yield item(meta.get('title'),meta.get('artist'),meta.get('album'),row['id'])
    elif key in ('sonarr','radarr'):
        headers['X-Api-Key'] = token
        for row in read('/api/v3/'+('series' if key=='sonarr' else 'movie')):
            if norm(query) in norm(row['title']):
                yield item(row['title']+' Soundtrack',album=row['title']+' Soundtrack',ident=row['id'],kind='album')
    elif key == 'slskd' and mode=='responses':
        if not MBID.fullmatch(query):
            raise Review('Gültige slskd-Such-ID eingeben')
        headers['X-API-Key'] = token
        for response in read('/api/v0/searches/'+query+'/responses'):
            for row in response.get('files',[]):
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
    cfg = db.get('discovery',{}).get(source)
    if not cfg or source not in SOURCES:
        raise Review('Quelle zuerst einrichten')
    limit = positive(p.get('limit',20))
    if limit>50:
        raise Review('Maximal 50 Vorschläge pro Abruf')
    query = text(p.get('query'), 48000 if source=='qdrant' else 160)
    seen, rows = set(), []
    for row in feed(source,cfg,ctx,query,limit,p.get('mode','default')):
        key = digest([source,row])
        if not row['title'] or key in seen:
            continue
        seen.add(key)
        rows.append(dict(row,id=key))
        if len(rows)>=limit:
            break
    batch = digest([rows, cfg, db.config, time.time_ns()])
    db.put('suggestions',dict(source=source,batch=batch,rows=rows,stamp=time.time(),config=digest([cfg, db.config]),
                              search=query if source=='slskd' and p.get('mode')=='responses' else ''))
    return dict(batch=batch,rows=rows)


def selection(db, p):
    batch = db.get('suggestions',{})
    cfg = db.get('discovery',{}).get(batch.get('source'))
    if (not cfg or batch.get('batch')!=p.get('batch') or time.time()-batch['stamp']>1800
            or batch['config']!=digest([cfg, db.config])):
        raise Review('Vorschläge neu abrufen')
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
    kind=p.get('kind')
    matches=[r for r in lookup(api,text(p.get('term'),240),kind) if r['id']==p.get('id')]
    if len(matches)!=1 or matches[0]['exists']:
        raise Review('Kein eindeutiger neuer Eintrag')
    record=matches[0]
    artist_id=record['artistId']
    known=[a for a in api.get('artist') if a.get('foreignArtistId')==artist_id]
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
    return dict(record=record,body=body,newArtist=not known,kind=kind)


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
    rows=[]
    for r in api.get('release',albumId=album):
        if r.get('indexerId') not in allowed:
            continue
        rows.append(dict(title=' '.join(str(r.get('title') or '').split())[:240],
                         indexer=allowed[r['indexerId']],quality=str(((r.get('quality') or {}).get('quality')
                             or {}).get('name') or '')[:80],size=r.get('size') if type(r.get('size')) is int else None,
                         approved=r.get('approved') is True and not r.get('temporarilyRejected') and not r.get('rejected')))
        if len(rows)>=50:
            break
    return dict(rows=rows)


def plex_preview(cfg,ctx,rows,title):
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
    return dict(title=title,type='audio',smart=0,
                uri='server://'+server+'/com.plexapp.plugins.library/library/metadata/'+ids)


def m3u(api, cfg, rows):
    artists = api.get('artist')
    tracks, seen, lines = {}, set(), ['#EXTM3U']
    skipped = []
    for row in rows:
        matches = [a for a in artists if norm(a['artistName'])==norm(row['artist'])]
        if len(matches)!=1 or row['kind']!='track':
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
        relative(path,cfg['library'])
        seen.add(path)
        lines.extend(['#EXTINF:'+str(int(t['duration']/1000))+','+row['artist']+' - '+row['title'],path])
    return dict(playlist='\n'.join(lines)+'\n',count=len(seen),skipped=skipped)


FEATURES = {
    'Tubifarry':('tubifarry',), 'MetaMix':('metamix',), 'Discogs':('discogs',),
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
    from music22 import require_window
    if action.startswith('transfer_'):
        import music_transfer22
        return music_transfer22.handle(db, api, ctx, action[9:], p)
    if action=='list':
        return profiles(db)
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
    if action=='fetch':
        return fetch(db,ctx,p)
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
            return m3u(api,cfg,rows)
        if source!='plex':
            raise Review('Nur geprüfte Plex-Titel auswählen')
        profile=db.get('discovery')['plex']
        params=plex_preview(profile,ctx,rows,text(p.get('title')))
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
        return {'created':True}
    if not cfg['enabled']:
        raise Review('Lidarr-Profil zuerst aktivieren')
    if action=='wanted':
        return wanted(api,cfg,p)
    if action in ('release_preview','releases'):
        return releases(db,api,ctx,p,action=='releases')
    if action=='lookup':
        return dict(options=lookup(api,text(p.get('term'),240),p.get('kind')),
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
        saved=api.call(preview['kind'],data=preview['body'])
        field='foreignArtistId' if preview['kind']=='artist' else 'foreignAlbumId'
        if saved.get(field)!=preview['record']['id'] or saved.get('monitored') is not False:
            raise Review('Ergebnis in Lidarr prüfen. Auftrag nicht wiederholen.')
        db.put(marker,'created')
        return {'created':True,'id':positive(saved['id'])}
    raise Review('Unbekannte Entdeckungsfunktion')


def transfer_tick(db, api, ctx):
    if not db.get('transfer-open', []):
        return False
    import music_transfer22
    return music_transfer22.tick(db,api,ctx)


def handle(action,payload,ctx):
    from music22 import database
    try:
        if action.startswith('care_'):
            import music_care
            return music_care.handle(action,payload,ctx)
        with database(ctx, action!='list') as db:
            return execute(db,Lidarr(db.config,ctx),action,payload,ctx)
    except Review:
        raise
    except (ValueError,TypeError,KeyError,AttributeError,OverflowError,RuntimeError,OSError):
        if action in ('add','plex_create'):
            raise Review('Antwort unklar. Bibliothek vor erneutem Auftrag prüfen.') from None
        raise Review('Quelle, Zugriff und Antwortformat prüfen.') from None
