"""Narrow Tubifarry service adapters. No implicit searches, no client grants."""
from difflib import SequenceMatcher
from pathlib import PurePosixPath
import re
import time
import uuid
import unicodedata

from music22 import require_window
from music_audio import Review, digest, norm
from music_lidarr import origin, request
from music_care import safe
from music_discovery import MBID, selection, text
from music_sources22 import MB, UA

# ArrSoundtrackImportParser.cs and SlskdRequestGenerator.cs, see third_party/discovery/NOTICE.md
TERMS = ('soundtrack','ost','score','original soundtrack','film score')
NUMBERS = dict(zip('one two three four five six seven eight nine ten'.split(), map(str,range(1,11))))
LIMITS = dict(files=(1,500), peers=(1,100), maxQueue=(0,500), minRate=(0,1000000000),
              tracks=(1,100), seconds=(5,60))


def normalized(title):
    words = re.findall(r'\w+',norm(title))
    return ' '.join(NUMBERS.get(w,w) for w in words if w not in ('soundtrack','ost','score'))


def soundtrack(db,ctx,p):
    source, rows = selection(db,p)
    if source not in ('sonarr','radarr') or len(rows)!=1 or p.get('consent') is not True:
        raise Review('Einen Film oder eine Serie für die MusicBrainz-Abfrage auswählen')
    return soundtracks(db,ctx,source,rows[0],p.get('strong') is True)


def soundtracks(db,ctx,source,row,strong,*,fresh=False):
    from discovery25_cache import content
    cfg=db.get('discovery',{})[source]
    folder=cfg.get('cache_dir','')
    ttl=cfg.get('cache_hours',24)*3600
    title = text(row['title'].removesuffix(' Soundtrack'),200)
    words = normalized(title)
    if not words:
        raise Review('Gültiger Medientitel fehlt')
    useful = [w for w in words.split() if len(w)>2 or w.isdigit()] or words.split()
    query = ('('+' AND '.join('release:"'+w+'"' for w in useful[:12])+
             ') AND primarytype:(Album OR Single) AND secondarytype:Soundtrack') if strong else words+' soundtrack'
    cache = content(ctx,folder,'ost-'+source) if folder else db.get('soundtracks23',{})
    key = digest([source,row['ref'],title,query])
    now = time.time()
    if not fresh and key in cache and 0<=now-cache[key]['at']<ttl:
        return dict(rows=cache[key]['results'],cached=True)
    require_window(ctx)
    if now-db.get('mbLast',0)<1.1:
        raise Review('MusicBrainz kurz warten lassen')
    db.put('mbLast',now)
    found = request(MB+'/ws/2/release',dict(query=query,limit=10,fmt='json'),
                    {'Accept':'application/json','User-Agent':UA})['releases']
    groups = {}
    for entry in found[:10]:
        group=entry.get('release-group') or {}
        mbid=group.get('id')
        types = {norm(t) for t in group.get('secondary-types') or []}
        if (not MBID.fullmatch(mbid or '') or 'soundtrack' not in types or 'compilation' in types or
                norm(group.get('primary-type')) not in ('album','single')):
            continue
        name=safe(group.get('title') or entry.get('title'))
        similarity = SequenceMatcher(None,words,normalized(name)).ratio()
        if similarity<=.8 and not (words in normalized(name) and any(t in norm(name) for t in TERMS)):
            continue
        artist=safe(''.join(x['name']+(x.get('joinphrase') or '') for x in entry.get('artist-credit',[])))
        groups.setdefault(mbid,dict(title=name,album=name,artist=artist,id=mbid,kind='album',
                                   score=round(similarity*100),year=safe(entry.get('date'))[:4]))
    result=sorted(groups.values(),key=lambda x:-x['score'])
    cache[key]=dict(at=now,results=result)
    if ttl:
        cache=dict(sorted(cache.items(),key=lambda x:-x[1]['at'])[:100])
        if folder:content(ctx,folder,'ost-'+source,cache)
        else:db.put('soundtracks23',cache)
    return dict(rows=result,cached=False)


def profile(db):
    cfg = db.get('discovery', {}).get('slskd')
    if not db.config['recommendations'] or not cfg or not cfg.get('secret'):
        raise Review('Empfehlungen und slskd zuerst einrichten')
    return cfg


def peer_state(db):
    cfg = db.get('discovery',{}).get('slskd')
    item = db.get('peerSearch23',{})
    if not cfg or not db.config['recommendations'] or item.get('scope')!=digest(cfg):
        return {}
    return {k:v for k,v in item.items() if k!='scope'}


# SlskdTextProcessor.cs, TemplateEngine.cs and Search/Strategies. See DISCOVERY24.md.
VOLUME=re.compile(r'(Vol(?:ume)?\.?|CD|Disc|Disk)\s*([0-9]+|[IVXLCDM]+)\b',re.I)
ROMAN='I II III IV V VI VII VIII IX X XI XII XIII XIV XV XVI XVII XVIII XIX XX'.split()
PLACE=re.compile(r'\{\{\s*([A-Za-z.]+)\s*\}\}')


def clean_term(raw):
    decomposed=unicodedata.normalize('NFD',raw)
    plain=''.join(c for c in decomposed if unicodedata.category(c) not in ('Mn','Mc','Me'))
    return ' '.join(re.sub(r'[^\w\s&-]',' ',unicodedata.normalize('NFC',plain)).split())


def variations(title):
    match=VOLUME.search(title)
    if not match:
        return
    key,value=match[1],match[2].upper()
    if value in ROMAN:
        yield title.replace(match[0],key+' '+str(ROMAN.index(value)+1))
    elif value.isdigit() and 1<=int(value)<=20:
        yield title.replace(match[0],key+' '+ROMAN[int(value)-1])
    for name in ('Vol.','Volume','CD','Disc'):
        if name.casefold()!=key.casefold():
            yield title.replace(match[0],name+' '+value)


def terms(p):
    term=text(p.get('term'),120)
    template=text(p.get('template',''),500,True)
    year=text(p.get('year',''),4,True)
    if year and not re.fullmatch(r'[12]\d{3}',year):
        raise Review('Vierstellige Jahreszahl angeben')
    fields={'AlbumTitle':term,'AlbumQuery':term,'AlbumYear':year,'CleanAlbumQuery':clean_term(term),
            'Artist.Name':text(p.get('singer',''),120,True)}
    patterns=[x.strip() for x in template.split(';') if x.strip() and not x.strip().startswith(('#','//'))]
    queries=[]
    for pattern in patterns or ['{{Artist.Name}} {{AlbumTitle}} {{AlbumYear}}']:
        matches=PLACE.findall(pattern)
        if not matches or not set(matches)<=set(fields):
            raise Review('Unbekannter oder fehlender Platzhalter')
        candidate=PLACE.sub(lambda m:fields[m[1]],pattern)
        if '{' in candidate or '}' in candidate:
            raise Review('Ungültige Suchvorlage')
        queries.append(' '.join(candidate.split()))
    if p.get('normalize') is True:
        queries=[clean_term(x) for x in queries]
    if p.get('discs') is True:
        queries.extend(variations(queries[0]))
    single=text(p.get('single',''),120,True)
    if single:
        queries.append((fields['Artist.Name']+' '+single).strip())
    queries=list(dict.fromkeys(queries))
    if (len(queries)>10 or any(not 3<=len(x)<=120 or safe(x)=='Ausgeblendet' for x in queries)):
        raise Review('Maximal zehn Suchbegriffe mit jeweils 3–120 Zeichen verwenden')
    return queries


def start(db,ctx,p,job=None):
    import discovery25_peer as multi
    cfg=profile(db)
    if p.get('consent') is not True:
        raise Review('Veröffentlichung des Suchbegriffs im Netzwerk bestätigen')
    options=terms(p)
    term=options.pop(0)
    minimum=p.get('minimum',1)
    exact=p.get('exact',0)
    if (type(minimum) is not int or not 1<=minimum<=50 or type(exact) is not int or not 0<=exact<=500):
        raise Review('Albumumfang und Mindestzahl prüfen')
    if len(term)<3 or safe(term)=='Ausgeblendet':
        raise Review('Einen freigegebenen Suchbegriff mit mindestens drei Zeichen angeben')
    for key,(low,high) in LIMITS.items():
        if type(p.get(key)) is not int or not low<=p[key]<=high:
            raise Review('Grenzen für die slskd-Suche prüfen')
    require_window(ctx)
    prev=peer_state(db)
    now=int(time.time())
    quota=db.get('discovery-limits',dict(count=3,seconds=3600))
    recent=[x for x in db.get('discovery-searches',[]) if now-x['stamp']<quota['seconds']]
    marker=digest(['peerSearch',norm(term)])
    if len(recent)>=quota['count'] or marker in {x['id'] for x in recent}:
        raise Review('Suchlimit oder Wartezeit für diesen Begriff erreicht')
    if job is None and (db.get(multi.ALARM) is not None or prev and now-prev['at']<prev['seconds'] and prev['status']!='Abgeschlossen'):
        raise Review('Eine Suche läuft bereits')
    ident=str(uuid.uuid4())
    current=dict(scope=digest(cfg),id=ident,term=term,at=now,status='Unbestätigt',minimum=minimum,exact=exact,
                 alternatives=options,template=p.get('template',''),
                 **multi.options(p),**{k:p[k] for k in LIMITS})
    data=dict(id=ident,searchText=term,fileLimit=p['files'],filterResponses=True,
              maximumPeerQueueLength=p['maxQueue'],minimumPeerUploadSpeed=p['minRate'],
              minimumResponseFileCount=p['tracks'], responseLimit=p['peers'],searchTimeout=p['seconds']*1000)
    token=ctx['unseal'](cfg['secret'])
    db.put('discovery-searches',recent+[dict(stamp=now,id=marker)])
    if job is None:db.put('peerSearch23',current)
    else:
        job['queries'].pop(0)
        job['requests'].append(current)
        multi.persist(db,job,now+current['seconds'])
    try:
        result=request(origin(cfg['url'])+'/api/v0/searches',{}, {'X-API-Key':token},data=data)
        if isinstance(result,dict) and result.get('id')==ident:
            current['status']='Angefragt'
            if job is None:db.put('peerSearch23',current)
    except (ValueError,TypeError,RuntimeError,OSError):
        pass
    return peer_state(db)


def results(db,ctx,p,record=None,publish=True):
    import discovery25_peer as multi
    cfg=profile(db)
    active=record or peer_state(db)
    if not active or not MBID.fullmatch(active['id']) or active['id']!=p.get('id'):
        raise Review('Die Suchkennung gehört nicht zum aktuellen Profil')
    require_window(ctx)
    search=active['id']
    data=request(origin(cfg['url'])+'/api/v0/searches/'+search,dict(includeResponses='true'),
                 {'X-API-Key':ctx['unseal'](cfg['secret'])})
    if data['id']!=search or data['searchText']!=active['term'] or data.get('isComplete') is not True:
        raise Review('Suche noch offen oder Suchbegriff geändert')
    import music_transfer24 as transfers
    restrictions=db.get('transfer-settings',{})
    offers={}
    for peer in data['responses'][:active['peers']]:
        if transfers.ignored(peer['username'],restrictions):
            continue
        queue=int(peer.get('queueLength') or 0)
        speed=int(peer.get('uploadSpeed') or 0)
        if queue>active['maxQueue'] or speed<active['minRate']:
            continue
        songs={}
        for entry in peer.get('files',[])[:active['files']]:
            path=entry.get('filename','')
            ext=PurePosixPath(path).suffix.lower().lstrip('.')
            if (not path or entry.get('isLocked') or ext not in db.config['formats']
                    or type(entry.get('size')) is not int or not 1<=entry['size']<=db.config['max_mb']*1048576):
                continue
            name=safe(re.split(r'[\\/]',path)[-1])
            ref=digest([search,peer['username'],path,entry['size']])
            bitrate=int(entry.get('bitRate') or 0)
            song=dict(kind='track',title=name,ref=ref,artist='',album='',bitrate=bitrate,
                      size=entry['size'],queue=queue,not_before=active.get('not_before',0))
            if not transfers.denied(song,'slskd',restrictions):
                songs.setdefault(multi.directory(path),[]).append(((not peer.get('hasFreeUploadSlot'),queue,-speed,ext!='flac',-bitrate),song))
        for group in songs.values():
            if not multi.match_count(active,len(group)):continue
            # Keep only the best distinct offers after each peer, even on very large responses.
            for score,song in group:
                song['album_count']=len(group)
                ref=song['ref']
                if ref not in offers or score<offers[ref][0]:
                    offers[ref]=(score,song)
            if len(offers)>50:
                offers=dict(sorted(offers.items(),key=lambda x:x[1][0])[:50])
    output={}
    for _,song in sorted(offers.values(),key=lambda r:r[0]):
        ident=digest(['slskd',song['ref']])
        output[ident]=dict(song,id=ident)
        if active.get('priority'):output[ident]['priority']=len(output)
        if len(output)>=50:
            break
    rows=list(output.values())
    if not publish:return dict(rows=rows)
    batch=digest([rows,cfg,db.config,time.time_ns()])
    db.put('suggestions',dict(source='slskd',batch=batch,rows=rows,stamp=time.time(),
                              config=digest([cfg,db.config]),search=search))
    if not record:db.put('peerSearch23',dict(db.get('peerSearch23'),status='Abgeschlossen'))
    fallback=active.get('alternatives',[]) if len(rows)<active.get('minimum',1) else []
    return dict(batch=batch,rows=rows,alternatives=fallback)
