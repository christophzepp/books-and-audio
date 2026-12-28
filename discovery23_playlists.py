"""Named, profile-scoped Plex playlist drafts. Only the existing confirmation path publishes."""
from collections import defaultdict
import secrets
from types import SimpleNamespace
import time

from third_party.discovery import powarr as engine
from music22 import require_window
from music_audio import Review, digest
from music_care import safe
from music_discovery import SAFE, SOURCES, text
from music_lidarr import origin, request
from discovery23_lists import publish

STORE = 'musicMixes23'
ALARM = 'musicMixes23Due'
DEFAULT = dict(name='',catalogue='plex',genres=[],seed='',aliases={},blocked=[],excluded=[],
               min_artists=3,per_artist=3,limit=24,sonic=False,radius=25,nearby=50,vector_seed=False,hours=24,scheduled=False)


def validate(raw):
    if (not isinstance(raw,dict) or not set(raw)<=set(DEFAULT)
            or any(type(value) is not type(DEFAULT[key]) for key,value in raw.items())):
        raise Review('Vorlage und Einstellungen prüfen')
    cfg=DEFAULT|raw
    cfg['name']=text(cfg['name'],100)
    cfg['seed']=text(cfg['seed'],120,True)
    if (cfg['catalogue'] not in ('plex','lidarr','qdrant') or not 1<=cfg['min_artists']<=8
            or not 1<=cfg['per_artist']<=50 or not cfg['min_artists']<=cfg['limit']<=50
            or not 1<=cfg['radius']<=100 or not 1<=cfg['nearby']<=200
            or (cfg['vector_seed'] and (cfg['catalogue']!='qdrant' or not cfg['seed']))
            or not 1<=cfg['hours']<=8760 or len(cfg['aliases'])>40):
        raise Review('Quelle, Künstleranzahl, Titelgrenzen oder Intervall prüfen')
    for key,limit in [('genres',20),('excluded',40),('blocked',100)]:
        if len(cfg[key])>limit:
            raise Review('Zu viele Einträge für die Vorlage')
        cfg[key]=[text(x,120) for x in cfg[key]]
    cfg['aliases']={text(k,80):text(v,80) for k,v in cfg['aliases'].items()}
    if len({k.casefold() for k in cfg['aliases']})!=len(cfg['aliases']):
        raise Review('Alias doppelt angegeben')
    if bool(cfg['seed'])==bool(cfg['genres']):
        raise Review('Entweder Genres oder einen Ausgangskünstler angeben')
    if cfg['seed'] and engine._is_blacklisted(cfg['seed'],{engine._norm_artist(k) for k in cfg['blocked']}):
        raise Review('Ausgangskünstler steht auf der Ausschlussliste')
    return cfg


def scope(db,config):
    sources=db.get('discovery',{})
    # A worker interval or codec change should not orphan a playlist. Bind only the involved accounts.
    lidarr_profile=([db.config.get(k) for k in ('url','secret','library','protected_tags')]
                    if config['catalogue']=='lidarr' else None)
    return digest([lidarr_profile,sources.get('plex'),sources.get('qdrant') if config['catalogue']=='qdrant' else None,
                   sources.get('lastfm') if config['seed'] else None])


def revision(db,saved):
    import providers31
    return digest([db.config,providers31.scope_profiles(db.get('discovery',{})),saved])


def view(db,saved):
    rows=[]
    for key,item in saved.items():
        valid=scope(db,item['config'])==item['scope']
        rows.append(dict(id=key,valid=valid,config=item['config'] if valid else None,
                         at=item['at'],note=item['note'] if valid else 'Profil geändert',
                         publication=item.get('publication','off') if valid else 'off',
                         linked=bool(item.get('linked')) and valid,count=len(item['rows']) if valid else 0))
    return dict(rows=rows,revision=revision(db,saved),defaults=DEFAULT)


def persist(db,saved):
    due=min((row['at']+row['config']['hours']*3600 if row['at'] else 0 for row in saved.values()
             if row['config']['scheduled'] and row['scope']==scope(db,row['config'])),default=None)
    with db.db:
        db.db.execute('BEGIN IMMEDIATE')
        db.put(STORE,saved)
        db.put(ALARM,due)
        draft=db.get('suggestions',{})
        if draft.get('mix'):
            current=saved.get(draft['mix'])
            if not current or current['rows']!=draft['rows'] or current['scope']!=scope(db,current['config']):
                db.put('suggestions',{})


def check(db,cfg):
    sources=db.get('discovery',{})
    if not sources.get('plex') or not db.config['recommendations'] or not db.config['playlist']:
        raise Review('Plex, Empfehlungen und Wiedergabelisten aktivieren')
    if cfg['catalogue']=='lidarr' and not db.config['enabled']:
        raise Review('Lidarr zuerst aktivieren')
    if cfg['catalogue']=='qdrant' and not sources.get('qdrant'):
        raise Review('Qdrant mit Künstlerdaten einrichten')
    if cfg['seed'] and not cfg.get('vector_seed') and not sources.get('lastfm'):
        raise Review('Last.fm zuerst einrichten')
    return sources


def qdrant(profile,ctx):
    coll=profile['scope']
    if not SAFE.fullmatch(coll):
        raise Review('Ungültige Sammlung in Qdrant')
    headers={'Accept':'application/json'}
    if profile.get('secret'):
        headers['api-key']=ctx['unseal'](profile['secret'])
    body=dict(limit=256,with_payload=['artist_name','genres','is_monitored_lidarr','musicbrainz_id'],
              with_vector=False,filter={'must':[{'key':'is_monitored_lidarr','match':{'value':True}}]})
    for _ in range(40):
        require_window(ctx)
        data=request(origin(profile['url'])+'/collections/'+coll+'/points/scroll',{},headers,data=body)['result']
        for point in data['points'][:256]:
            payload=point.get('payload') or {}
            if payload.get('is_monitored_lidarr') is True:
                yield payload.get('artist_name'),payload.get('genres'),payload.get('musicbrainz_id')
        offset=data.get('next_page_offset')
        if offset is None:
            return
        if type(offset) not in (str,int) or offset==body.get('offset'):
            raise Review('Fortsetzung des Künstlerkatalogs in Qdrant unklar')
        body['offset']=offset
    raise Review('Künstlerkatalog in Qdrant über 10.240 Einträgen')


def lidarr(api,ctx,protected):
    require_window(ctx)
    for row in api.get('artist'):
        if row.get('monitored') is True and not set(row.get('tags') or []) & set(protected):
            yield row.get('artistName'),row.get('genres'),row.get('foreignArtistId')


def plex_artists(get,section):
    artists={}
    duplicates=set()
    for start in range(0,4000,200):
        batch=get('/all',{'type':8,'X-Plex-Container-Start':start,'X-Plex-Container-Size':200})
        rows=batch.get('Metadata',[])
        if int(batch.get('offset',start))!=start or len(rows)>200:
            raise Review('Unerwartete Plex-Seite')
        for artist in rows:
            ident=str(artist.get('ratingKey',''))
            name=safe(artist.get('title'))
            key=engine._norm_artist(name)
            if (not key or key in duplicates or name=='Ausgeblendet' or artist.get('type')!='artist'
                    or str(artist.get('librarySectionID',section))!=section or not ident.isdigit()):
                continue
            if key in artists:
                artists.pop(key)
                duplicates.add(key)
            else:
                genres=[g.get('tag') for g in (artist.get('Genre') or [])[:60]]
                artists[key]=(name,genres,ident)
        if start+len(rows)>=int(batch.get('totalSize',start+len(rows))) or not rows:
            return artists
    raise Review('Plex-Bibliothek über 4.000 Künstlern')


def choose(records,artists,cfg,related):
    aliases=cfg['aliases']
    def norm(label):
        return engine._normalize_genre_key(engine._resolve_genre_alias(label,aliases))
    excluded={norm(x) for x in cfg['excluded']}
    blocked={engine._norm_artist(x) for x in cfg['blocked']}
    names={norm(x) for x in cfg['genres']}-excluded
    monitored={}
    groups=defaultdict(list)
    collisions=set()
    for name,genres,ident in records:
        name=safe(name)
        key=engine._norm_artist(name)
        if (key not in artists or key in collisions or engine._is_blacklisted(name,blocked)):
            continue
        if key in monitored and monitored[key]['identity']!=ident:
            collisions.add(key)
            monitored.pop(key)
            continue
        info=monitored.setdefault(key,dict(artist_name=name,identity=ident))
        if not cfg['seed']:
            for genre in ([genres] if isinstance(genres,str) else genres or [])[:60]:
                if isinstance(genre,str) and norm(genre) in names:
                    groups[genre].append(info)
    if cfg['seed']:
        if engine._norm_artist(cfg['seed']) not in monitored:
            raise Review('Ausgangskünstler fehlt im gewählten Bestand oder ist nicht eindeutig')
        picked=engine.related_seed(cfg['seed'],monitored,related())
    else:
        merged=engine.merge_genre_groups(groups,aliases)
        selected={}
        for genre,items in merged.items():
            unique={engine._norm_artist(item['artist_name']):item for item in items}
            unique={k:v for k,v in unique.items() if k in monitored}
            if len(unique)>=cfg['min_artists']:
                selected[genre]=list(unique.values())
        picked=engine._artists_for_template(selected,cfg['genres'],aliases)
    keys=list(dict.fromkeys(engine._norm_artist(i['artist_name']) for i in picked))
    if len(keys)<cfg['min_artists']:
        raise Review('Mindestzahl geeigneter Künstler nicht erreicht')
    return keys


def generate(db,api,ctx,item):
    cfg=item['config']
    sources=check(db,cfg)
    profile=sources['plex']
    section=profile['scope']
    if not section.isdigit():
        raise Review('Plex-Musikbibliothek prüfen')
    base=origin(profile['url'])
    headers={'Accept':'application/json','X-Plex-Token':ctx['unseal'](profile['secret'])}
    def plex(path,params):
        require_window(ctx)
        return request(base+'/library/sections/'+section+path,params,headers)['MediaContainer']
    artists=plex_artists(plex,section)
    def related():
        require_window(ctx)
        if cfg.get('vector_seed'):
            from discovery25_vectors import neighbours
            return neighbours(ctx,sources['qdrant'],records,cfg['seed'])
        params=dict(method='artist.getSimilar',artist=cfg['seed'],limit=15,format='json',
                    api_key=ctx['unseal'](sources['lastfm']['secret']),autocorrect=1)
        result=request(SOURCES['lastfm'][1]+'/2.0/',params,{'Accept':'application/json'})
        return result['similarartists']['artist'][:15]
    if cfg['catalogue']=='qdrant':
        records=list(qdrant(sources['qdrant'],ctx))
    elif cfg['catalogue']=='lidarr':
        records=lidarr(api,ctx,db.config['protected_tags'])
    else:
        records=artists.values()
    keys=choose(records,artists,cfg,related)
    start=item['rotation']%len(keys) if not cfg['seed'] else 0
    chosen=(keys[start:]+keys[:start])[:8]
    tracks={}
    seen=set()
    for key in chosen:
        data=plex('/all',{'type':10,'artist':artists[key][2],'X-Plex-Container-Size':100})
        for row in data.get('Metadata',[])[:100]:
            ref=str(row.get('ratingKey',''))
            if (row.get('type')!='track' or str(row.get('librarySectionID'))!=section
                    or engine._norm_artist(safe(row.get('grandparentTitle')))!=key
                    or str(row.get('grandparentRatingKey',artists[key][2]))!=artists[key][2]
                    or not ref.isdigit() or ref in seen or ref in item.get('rejected',[])
                    or not safe(row.get('title'))):
                continue
            seen.add(ref)
            track=dict(kind='track',title=safe(row['title']),album=safe(row.get('parentTitle')),
                       artist=safe(row['grandparentTitle']),ref=ref)
            tracks.setdefault(key,[]).append(SimpleNamespace(plex_rating_key=ref,entry=dict(track,id=digest(track))))
    if cfg['seed'] and engine._norm_artist(cfg['seed']) not in tracks:
        raise Review('Ausgangskünstler ohne bestätigten Titel in Plex')
    if len(tracks)<cfg['min_artists']:
        raise Review('Zu wenige Künstler mit überprüfbaren Plex-Titeln')
    near=set()
    if cfg['sonic']:
        anchor=next((x['ref'] for x in reversed(item['rows']) if x['ref'] in seen),
                    next(iter(tracks.values()))[0].plex_rating_key)
        require_window(ctx)
        try:
            result=request(base+'/library/metadata/'+anchor+'/nearest',dict(limit=cfg.get('nearby',50),maxDistance=cfg.get('radius',25)/100),headers)
            near={str(r['ratingKey']) for r in result['MediaContainer']['Metadata'][:cfg.get('nearby',50)]
                  if str(r['ratingKey']) in seen}
        except (RuntimeError,ValueError,OSError,KeyError,AttributeError,TypeError):
            near=set()
    groups=[engine.sonic_bias(near,group)[:cfg['per_artist']] for group in tracks.values()]
    rows=[songs[i].entry for i in range(cfg['per_artist']) for songs in groups if i<len(songs)][:cfg['limit']]
    change=len({r['ref'] for r in rows}-{r['ref'] for r in item['rows']})
    note=f'{len(rows)} Titel, {change} neu im Entwurf'
    if cfg['sonic']:
        note+=' · '+('Klangähnlichkeit berücksichtigt' if near else 'Keine Klangdaten, normale Auswahl')
    now=int(time.time())
    history=([dict(at=now,new=change,count=len(rows),note=note)]+item.get('history',[]))[:32]
    return dict(item,rows=rows,rotation=start+len(chosen),at=now,note=note,history=history)


def handle(db,api,ctx,action,p):
    saved=db.get(STORE,{})
    if action=='list':
        return view(db,saved)
    if p.get('revision')!=revision(db,saved):
        raise Review('Vorlagen oder Verbindungen geändert. Neu laden')
    key=p.get('id')
    if action in ('save','bulk'):
        if action=='bulk':
            configs=p['configs']
            if key or not isinstance(configs,list) or not 1<=len(configs)<=25:
                raise Review('1 bis 25 neue Vorlagen auswählen')
        else:
            configs=[p['config']]
        for raw in configs:
            cfg=validate(raw)
            check(db,cfg)
            if cfg['seed'] and p.get('consent') is not True:
                raise Review('Abfrage des Ausgangskünstlers bei Last.fm bestätigen')
            if cfg['scheduled'] and (action=='bulk' or p.get('confirm') is not True):
                raise Review('Automatische Entwürfe einzeln bestätigen')
            ident=key or secrets.token_hex(16)
            if key and (key not in saved or saved[key]['scope']!=scope(db,saved[key]['config'])):
                raise Review('Vorlage gehört zu einer anderen Verbindung')
            for other,row in saved.items():
                if (other!=ident and row['scope']==scope(db,row['config']) and
                        engine._norm_title(cfg['name'])==engine._norm_title(row['config']['name'])):
                    raise Review('Vorlagenname bereits vergeben')
            if len(saved)>=25 and ident not in saved:
                raise Review('Maximal 25 Vorlagen gleichzeitig')
            saved[ident]=dict(config=cfg,scope=scope(db,cfg),at=0,note='Noch kein Entwurf',rows=[],rotation=0)
    elif key not in saved:
        raise Review('Unbekannte Vorlage')
    elif action=='remove' and p.get('confirm') is True:
        del saved[key]
    else:
        item=saved[key]
        if scope(db,item['config'])!=item['scope']:
            raise Review('Verbindung geändert')
        check(db,item['config'])
        if action=='generate':
            saved[key]=generate(db,api,ctx,item)
        elif action in ('manage_preview','manage_enable','manage_stop','manage_unlink','manage_unlink_preview'):
            import discovery24_plex
            reply=discovery24_plex.manage(db,ctx,key,item,action[7:],p)
            if reply:
                return reply
        elif action=='m3u':
            from discovery25_vectors import export
            return export(db,ctx,item)
        elif action=='review':
            return dict(rows=item['rows'],rejected=len(item.get('rejected',[])),history=item.get('history',[]))
        elif action=='name':
            if not item['rows']:
                raise Review('Zuerst einen Entwurf erstellen')
            reply=ctx['ai']('music.playlist',dict(title='Schlage nur einen kurzen Playlistnamen vor.',
                   candidates=[dict(id=str(n),title=x['artist']+' – '+x['title']) for n,x in enumerate(item['rows'][:3])]))
            if not reply.get('ok') or not safe(reply.get('reason')):
                raise Review('Kein Namensvorschlag verfügbar')
            return dict(name=safe(reply['reason']).splitlines()[0][:100])
        elif action=='select':
            chosen=p['keep']
            if (not isinstance(chosen,list) or len(chosen)>len(item['rows']) or len(chosen)!=len(set(chosen))
                    or not set(chosen)<={r['id'] for r in item['rows']} or p.get('confirm') is not True):
                raise Review('Titelauswahl prüfen und bestätigen')
            rejected=[] if p.get('restore') is True else item.get('rejected',[])
            if p.get('remember') is True:
                rejected.extend(r['ref'] for r in item['rows'] if r['id'] not in chosen)
            item['rows']=[r for r in item['rows'] if r['id'] in chosen]
            item['rejected']=list(dict.fromkeys(rejected))[-500:]
            item['note']=str(len(chosen))+' Titel übernommen'
        elif action=='open':
            if not item['rows']:
                raise Review('Zuerst einen Entwurf erstellen')
            with db.db:
                db.db.execute('BEGIN IMMEDIATE')
                reply=publish(db,'plex',item['rows'])
                db.put('suggestions',dict(db.get('suggestions'),mix=key))
            return dict(reply,name=item['config']['name'])
        else:
            raise Review('Unbekannte Vorlagenaktion oder Bestätigung fehlt')
    persist(db,saved)
    return view(db,saved)


def tick(db,api,ctx):
    if not (db.config['enabled'] and db.config['playlist'] and db.config['recommendations']
            and not db.pending() and ctx['media_allowed']()):
        return False
    saved=db.get(STORE,{})
    now=int(time.time())
    for key,item in sorted(saved.items(),key=lambda p:p[1]['at']):
        cfg=item['config']
        if not cfg['scheduled'] or item['scope']!=scope(db,cfg) or now-item['at']<cfg['hours']*3600:
            continue
        try:
            result=generate(db,api,ctx,item)
            if item.get('publication') in ('append','refresh'):
                import discovery24_plex
                discovery24_plex.dispatch(db,ctx,key,result)
            saved[key]=result
        except (KeyError,TypeError,AttributeError,OSError,ValueError,RuntimeError) as exc:
            detail=str(exc) if isinstance(exc,Review) else 'Zugriff oder Verbindung prüfen'
            item['publication']='off'
            item.update(at=now,note=detail+' · Letzter Entwurf bleibt erhalten')
        persist(db,saved)
        return True
    persist(db,saved)
    return False
