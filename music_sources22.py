"""Opt-in metadata for verified working copies and bounded catalogue searches."""
import json
import re
import time
import unicodedata
from urllib.parse import urljoin, urlsplit, urlencode

import requests

from music_audio import Review, digest
from music_lidarr import origin, request

MBID = re.compile(r'[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}')
UA = 'Books-and-Audio/0.1 (https://github.com/christophzepp/books-and-audio)'
DEFAULT = dict(cover=False, lyrics=False, limit=10)
COVER = 'https://coverartarchive.org'
LYRICS = 'https://lrclib.net'
MB = 'https://musicbrainz.org'
ALLOWED = {'coverartarchive.org','archive.org','lrclib.net'}


def norm(s):
    return ' '.join(unicodedata.normalize('NFC',str(s or '')).casefold().split())


def signature(db):
    return digest([db.config.get(k) for k in ('url','secret','library','client','category')])


def settings(db):
    cfg=db.get('providers22',{})
    valid=cfg.get('scope')==signature(db)
    return dict(config=cfg['values'] if valid else DEFAULT,revision=digest(cfg),
                last=db.get('sourceStatus',{}) if valid else {})


def save(db,p):
    current=settings(db)
    cfg=p.get('config')
    if (p.get('revision')!=current['revision'] or not isinstance(cfg,dict)
            or set(cfg)!=set(DEFAULT) or type(cfg['limit']) is not int or not 1<=cfg['limit']<=25
            or any(type(cfg[k]) is not bool for k in ('lyrics','cover'))):
        raise Review('Quelleneinstellungen oder Versionsstand prüfen')
    if (cfg['cover'] or cfg['lyrics']) and (p.get('consent') is not True or not db.config['enabled']):
        raise Review('Aktives Lidarr-Profil und Bestätigung der Datenweitergabe erforderlich')
    db.put('providers22',dict(scope=signature(db),values=cfg))
    db.put('sourceStatus',{})
    return settings(db)


def download(url,params=None):
    """Fixed destinations only. Never forward provider credentials or follow arbitrary URLs."""
    image=url.startswith(COVER+'/')
    with requests.Session() as session:
        session.trust_env=False
        for _ in range(4):
            addr=urlsplit(url)
            if (addr.scheme!='https' or addr.port not in (443,None) or addr.username is not None
                    or not addr.hostname or not (addr.hostname in ALLOWED or addr.hostname.endswith('.archive.org'))
                    or ('\\' in url) or (image==(addr.hostname=='lrclib.net'))):
                raise Review('Unbekannter Metadatenserver')
            with session.get(url, params=params, headers={'User-Agent':UA}, stream=True,
                             allow_redirects=False,timeout=(2,4)) as res:
                if image and res.status_code in (301,302,307,308):
                    url=urljoin(url,res.headers['Location'])
                    continue
                if res.status_code==404:
                    return None
                if res.status_code!=200:
                    raise Review('Metadatenquelle nicht verfügbar')
                content=bytearray()
                for part in res.iter_content(chunk_size=65536):
                    content.extend(part)
                    if len(content)>(2*1048576 if image else 262144):
                        raise Review('Antwort der Metadatenquelle ist zu groß')
                if image:
                    mime=res.headers.get('Content-Type','').split(';')[0]
                    if ((mime=='image/jpeg' and content.startswith(b'\xff\xd8\xff') and content.endswith(b'\xff\xd9'))
                        or (mime=='image/png' and content.startswith(b'\x89PNG\r\n\x1a\n') and content.endswith(b'IEND\xaeB`\x82'))):
                        return bytes(content)
                    raise Review('Ungültiges Titelbild')
                return json.loads(content)
    raise Review('Zu viele Umleitungen')


def lyric(action):
    tags=action['tags']
    if not all(isinstance(tags.get(k),str) and 0<len(tags[k])<=250 and tags[k].isprintable()
               for k in ['artist','album','title']):
        return
    duration=round(action['duration']/1000)
    if not 0<duration<=86400:
        return
    result=download(LYRICS+'/api/get',dict(artist_name=tags['artist'],album_name=tags['album'],
                                           track_name=tags['title'],duration=duration))
    if (not result or result.get('instrumental') or not abs(result['duration']-duration)<=1 or
            any(norm(tags[k])!=norm(result.get(r)) for k,r in
                [('artist','artistName'),('album','albumName'),('title','trackName')])):
        return
    value=result.get('syncedLyrics') or result.get('plainLyrics')
    if isinstance(value,str) and '\x00' not in value and 0<len(value.encode())<=131072:
        return value


def prepare(db,ctx,job,plan):
    """Return transient sidecars, never store artwork, lyrics or raw provider URLs."""
    cfg=settings(db)['config']
    art=cfg['cover'] and db.config['cover']
    lyrics=cfg['lyrics'] and db.config['lyrics']
    if (not db.config['enabled'] or not (art or lyrics) or plan.get('issues')
            or not plan.get('actions') or not ctx['media_allowed']()):
        return {}
    result={}
    blocked=0
    cover=None
    started=time.monotonic()
    failures=(OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError)
    if art and MBID.fullmatch(plan.get('mbid') or ''):
        try:
            cover=download(COVER+'/release/'+plan['mbid']+'/front-500')
        except failures:
            blocked+=1
    count=0
    for i,action in enumerate(plan.get('actions',[])[:250]):
        record={}
        tags=action['tags']
        if (cover and tags.get('musicbrainz_albumid')==plan['mbid']
                and norm(tags.get('album'))==norm(plan.get('album'))):
            record['cover']=cover
        if lyrics and i<cfg['limit'] and time.monotonic()-started<35 and ctx['media_allowed']():
            try:
                # The worker is serialized. Respect a minimum one-second gap between calls.
                wait=db.get('lastLRCLib',0)+1.2-time.time()
                if wait>0:
                    time.sleep(min(wait,1.2))
                db.put('lastLRCLib',time.time())
                import care24_lyrics
                if care24_lyrics.settings(db)['enabled']:
                    value=care24_lyrics.automatic(db,ctx,action)
                else:
                    value=lyric(action)
                if value:
                    record['lyrics']=value
                    count+=1
            except failures:
                blocked+=1
                lyrics=False
        if record:
            result[str(action['track'])]=record
    status=dict(cover=bool(cover),lyrics=count,unavailable=blocked,stamp=int(time.time()))
    db.put('sourceStatus',status)
    job['enrichment']=status
    return result


def metamix(db,ctx,api,p):
    from library47_services import artist_rows
    artist=p.get('artist','').lower()
    sources=db.get('discovery',{})
    if not MBID.fullmatch(artist) or not any(k in sources for k in ('deezer','discogs')):
        raise Review('Künstler-MBID und mindestens eine konfigurierte Quelle erforderlich')
    known=[a for a in artist_rows(api) if a.get('foreignArtistId')==artist]
    if len(known)!=1:
        raise Review('Künstler ist in Lidarr nicht eindeutig vorhanden')
    albums=api.get('album',artistId=known[0]['id'])
    if time.time()-db.get('mbLast',0)<1.1:
        raise Review('MusicBrainz kurz warten lassen')
    db.put('mbLast',time.time())
    headers={'User-Agent':UA,'Accept':'application/json'}
    data=request(MB+'/ws/2/artist/'+artist,dict(inc='url-rels',fmt='json'),headers)
    if data.get('id')!=artist:
        raise Review('MusicBrainz-Kennung stimmt nicht überein')
    result=[]
    info=[]
    for source in ('deezer','discogs'):
        if source not in sources:
            continue
        pattern=(r'https?://(?:www\.)?deezer\.com/(?:[a-z]{2}/)?artist/(\d{1,20})/?'
                 if source=='deezer' else r'https?://(?:www\.)?discogs\.com/artist/(\d{1,20})(?:-[^/?]+)?/?')
        refs={m[1] for r in data['relations'] if not r.get('ended')
              and (m:=re.fullmatch(pattern,r.get('url',{}).get('resource','')))}
        if len(refs)!=1:
            info.append(source+' · kein eindeutiger aktiver Künstlerlink')
            continue
        ident=refs.pop()
        if source=='deezer':
            entries=request('https://api.deezer.com/artist/'+ident+'/albums',dict(limit=100),headers)['data']
        else:
            secret=ctx['unseal'](sources['discogs']['secret'])
            releases=request('https://api.discogs.com/artists/'+ident+'/releases',dict(per_page=100),
                             dict(headers,Authorization='Discogs token='+secret))['releases']
            entries=[r for r in releases if r.get('role')=='Main']
        for item in entries[:100]:
            title=' '.join(item['title'].split())[:220]
            if not title:
                continue
            existing=[a for a in albums if norm(a['title'])==norm(title)]
            year=str(item.get('year') or item.get('release_date') or '')[:4]
            result.append(dict(title=title,artist=known[0]['artistName'],album=title,kind='album',
                               year=year if year.isdigit() else '',provider=source,ref=str(int(item['id'])),
                               status='Titel bereits im Katalog' if existing else 'Mögliche Kataloglücke'))
    return dict(rows=result,notes=info)


def smart(db,ctx,p,commit):
    profile=db.get('discovery',{}).get('plex')
    if not profile:
        raise Review('Plex zuerst einrichten')
    scope=profile['scope']
    base=origin(profile['url'])
    headers={'Accept':'application/json','X-Plex-Token':ctx['unseal'](profile['secret'])}
    name=p.get('title','').strip()
    limit=p.get('limit')
    if not name or len(name)>120 or not name.isprintable() or type(limit) is not int or not 1<=limit<=100:
        raise Review('Playlist mit Titel und 1 bis 100 Stücken anlegen')
    section='/library/sections/'+scope
    params=dict(type=10,limit=limit)
    for key in ('genre','mood'):
        requested=p.get(key,'').strip()
        if requested:
            choices=request(base+section+'/'+key,{'type':10},headers)['MediaContainer']['Directory']
            match=[str(x['key']) for x in choices if norm(x.get('title'))==norm(requested)]
            if len(match)!=1 or not match[0].isdigit():
                raise Review('Genre oder Stimmung in Plex nicht eindeutig')
            params[key]=match[0]
    if len(params)==2:
        raise Review('Genre oder Stimmung angeben')
    host=request(base+'/',{},headers)['MediaContainer']['machineIdentifier']
    if not re.fullmatch('[a-zA-Z0-9_-]{1,128}',host):
        raise Review('Plex-Server nicht eindeutig')
    path=section+'/all'
    tracks=request(base+path,params,headers)['MediaContainer']['Metadata']
    if not 0<len(tracks)<=limit or any(t.get('type')!='track' or str(t.get('librarySectionID'))!=scope for t in tracks):
        raise Review('Treffer der Musikbibliothek prüfen')
    uri='server://'+host+'/com.plexapp.plugins.library'+path+'?'+urlencode(params)
    key=digest([profile,name,uri,[(t['ratingKey'],t['title']) for t in tracks]])
    marker='smart:'+digest([host,name,uri])
    if not commit:
        db.put('smartPreview',dict(key=key,at=time.time()))
        return dict(key=key,titles=[str(t['title'])[:160] for t in tracks])
    saved=db.get('smartPreview',{})
    if (saved.get('key')!=key or p.get('key')!=key or time.time()-saved['at']>900
            or db.get(marker) or not ctx['media_allowed']()):
        raise Review('Playlist-Vorschau veraltet, gesperrt oder bereits übermittelt')
    db.put(marker,'sending')
    rows=request(base+'/playlists',dict(type='audio',title=name,smart=1,uri=uri),
                 headers,method='POST')['MediaContainer']['Metadata']
    if len(rows)!=1 or rows[0]['title']!=name or rows[0].get('smart')!=1:
        raise Review('Antwort unklar. Playlist in Plex prüfen.')
    db.put(marker,'created')
    return {'created':True}
