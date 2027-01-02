"""Read-only, capability-scoped service views for library care and MCP.

Only fixed routes and whitelisted projections leave this module. No arbitrary
provider paths, raw responses, headers, URLs or local storage paths in MCP.
"""
import pgmodules31
import csv
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import re
import sqlite3
import time
from contextlib import contextmanager, closing

from music_audio import Review, digest, norm
from music_lidarr import origin, request

SERVICES = {'sonarr':'Sonarr','radarr':'Radarr','readarr':'Readarr','lidarr':'Lidarr',
            'seerr':'Seerr','plex':'Plex','jellyfin':'Jellyfin','bazarr':'Bazarr'}
ARR = {'sonarr':('v3','series','Serien'),'radarr':('v3','movie','Filme'),
       'readarr':('v1','author','Autoren'),'lidarr':('v1','artist','Künstler')}
COMMON = dict(status='Status',history='Verlauf',storage='Speicher und Prognose',queue='Warteschlange',
              profiles='Qualitätsprofile',indexers='Indexer',diagnostics='Systemprüfung',tags='Tags',
              recommendations='Importe nach Prüfbedarf',packages='Pakete und Lücken',weekly='Wochenübersicht')
MCP_ACTIONS = {service:dict(COMMON, library=label) for service,(_,_,label) in ARR.items()}
for name in ('sonarr','radarr'):
    MCP_ACTIONS[name]['calendar']='Kalender'
MCP_ACTIONS.update(seerr=dict(status='Status',requests='Anfragen'),
                   plex=dict(status='Status',history='Wiedergabeverlauf',library='Bibliothek'),
                   jellyfin=dict(status='Status',history='Wiedergabeverlauf',library='Bibliothek'),
                   bazarr=dict(status='Status',diagnostics='Systemprüfung'))
SCOPE = {'plex':'Nummer der Bibliothek','jellyfin':'Nutzer-ID'}
SECRET_PATTERN = re.compile(r'https?://|bearer\s+|api[ _-]?key|token[=:]|password|passwort|[\\/](?:data|mnt|opt|config|home)/',re.I)


@contextmanager
def database(ctx):
    parent=Path(ctx['root'])
    path=parent/'care22.sqlite'
    if parent.is_symlink() or path.is_symlink():
        raise Review('Ungültiger Speicherort')
    parent.mkdir(parents=True,mode=0o700,exist_ok=True)
    if not pgmodules31.present(path):
        path.touch(mode=0o600,exist_ok=True)
    with closing(pgmodules31.open_db(path,timeout=8,isolation_level=None)) as db:
        db.execute('CREATE TABLE IF NOT EXISTS profiles(service TEXT PRIMARY KEY, payload TEXT)')
        db.execute('CREATE TABLE IF NOT EXISTS samples(service TEXT, signature TEXT, disk TEXT, day INTEGER, free INTEGER, total INTEGER, PRIMARY KEY(service, signature, disk, day))')
        db.execute('CREATE TABLE IF NOT EXISTS backup(service TEXT PRIMARY KEY, payload TEXT, stamp INTEGER)')
        db.execute('CREATE TABLE IF NOT EXISTS decisions(service TEXT, signature TEXT, reference TEXT, note TEXT, stamp INTEGER, PRIMARY KEY(service, signature, reference))')
        db.execute('CREATE TABLE IF NOT EXISTS series(service TEXT, signature TEXT, day INTEGER, checked INTEGER, flagged INTEGER, PRIMARY KEY(service, signature, day))')
        yield db


def _profile(ctx,service, *, resolve_links=True):
    if service not in SERVICES:
        raise Review('Unbekannter Dienst')
    with database(ctx) as db:
        row=db.execute('SELECT payload FROM profiles WHERE service=?',(service,)).fetchone()
        if not row:
            raise Review('Dienstprofil nicht eingerichtet')
        profile = json.loads(ctx['unseal'](row[0]))
    if resolve_links and isinstance(profile.get('key'), dict):
        from music_lidarr import bound_secret
        profile['key'] = bound_secret(ctx, profile['key']['ref74'], 'care', service, profile['url'],
                                      scope=profile.get('scope', ''))
    return profile,digest(row[0])


def profile_scopes(ctx):
    with database(ctx) as db:
        return {service:digest(payload) for service,payload in db.execute('SELECT service,payload FROM profiles')
                if service in SERVICES}


def profile_names(ctx):
    return sorted(profile_scopes(ctx))


def public(ctx):
    saved={}
    for name in profile_names(ctx):
        profile,revision=_profile(ctx,name,resolve_links=False)
        saved[name]={k:v for k,v in profile.items() if k!='key'}
        saved[name]['revision']=revision
    with database(ctx) as db:
        for name,value,stamp in db.execute('SELECT service,payload,stamp FROM backup'):
            if name in saved:
                prior=json.loads(ctx['unseal'](value))
                saved[name]['snapshot']=dict(stamp=stamp,revision=digest(value),url=prior['url'],scope=prior['scope'])
    return dict(services=SERVICES,profiles=saved,scopes=SCOPE,actions=MCP_ACTIONS)


def configure(ctx,p):
    service=p.get('service')
    if service not in SERVICES:
        raise Review('Dienstprofil prüfen')
    with database(ctx) as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('SELECT payload FROM profiles WHERE service=?',(service,)).fetchone()
        if (digest(row[0]) if row else None) != p.get('revision'):
            raise Review('Profil wurde inzwischen geändert. Neu laden.')
        if p.get('remove') is True:
            from discovery23_index import clear
            clear(db,service)
            db.execute('DELETE FROM profiles WHERE service=?',(service,))
            for table in ('samples','backup','decisions','series'):
                db.execute('DELETE FROM '+table+' WHERE service=?',(service,))
            db.commit()
            return
        old=json.loads(ctx['unseal'](row[0])) if row else {}
        endpoint=origin(p['url'])
        key=p.get('key') or (old.get('key') if old.get('url')==endpoint else None)
        if isinstance(key,dict):
            if p.get('key') or old.get('scope') != p.get('scope',''):
                raise Review('Für einen anderen Bereich die Verknüpfung erneut freigeben.')
        elif not isinstance(key,str) or not key or not key.isascii() or not key.isprintable() or len(key)>4096:
            raise Review('Beim Einrichten oder Adresswechsel ist ein gültiger Schlüssel erforderlich')
        scope=p.get('scope','')
        if service=='plex' and not re.fullmatch('[0-9]{1,10}',scope):
            raise Review('Nummer der Plex-Bibliothek fehlt')
        if service=='jellyfin' and not re.fullmatch('[0-9a-fA-F]{32}',scope):
            raise Review('Die Jellyfin-Nutzer-ID muss 32 Stellen haben')
        tags,users=p.get('tags',[]),p.get('users',[])
        for values in (tags,users):
            if (not isinstance(values,list) or len(values)>100 or
                    any(not isinstance(v,str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}',v) for v in values)):
                raise Review('Als Schutzregeln nur Tag- oder Nutzer-IDs verwenden')
        days=p.get('days',14)
        if type(days) is not int or not 1<=days<=365:
            raise Review('Tage bis zur Speicherwarnung zwischen 1 und 365 wählen')
        config=dict(url=endpoint,key=key,scope=scope if service in SCOPE else '',
                    tags=sorted(set(tags)),users=sorted(set(users)),days=days)
        if old!=config:
            from discovery23_index import clear
            clear(db,service)
            sealed=ctx['seal'](json.dumps(config,sort_keys=True))
            db.execute('INSERT OR REPLACE INTO profiles VALUES (?,?)',(service,sealed))
        db.commit()


def safe(value):
    value=' '.join(str(value or '').split())
    return 'Ausgeblendet' if SECRET_PATTERN.search(value) else value[:160]


def title(row):
    return safe(row.get('title') or row.get('artistName') or row.get('authorName') or row.get('name')
                or row.get('sourceTitle') or row.get('label') or (row.get('series') or {}).get('title')
                or (row.get('movie') or {}).get('title') or (row.get('album') or {}).get('title')
                or (row.get('book') or {}).get('title') or 'Ohne Titel')


def jellyfin_headers(token):
    """Same MediaBrowser authorization as the bundled Jellyfin adapter."""
    if (not isinstance(token, str) or not re.fullmatch(r'[!-~]{1,4096}', token)
            or any(c in token for c in ('"', '\\', ','))):
        raise Review('Ungültiger Jellyfin-Zugang')
    return {'Authorization': 'MediaBrowser Token="' + token + '"'}


def api(cfg,service,path,params=None):
    if service=='plex':
        headers={'Accept':'application/json','X-Plex-Token':cfg['key']}
    elif service=='jellyfin':
        headers=jellyfin_headers(cfg['key'])
    else:
        headers={'X-Api-Key':cfg['key']}
    return request(origin(cfg['url'])+path,params or {},headers)


def storage(ctx,service,signature,items,days):
    """Sample each distinct provider-reported volume once a UTC day; no OS disk probe."""
    day=int(time.time()//86400)
    rows=[]
    with database(ctx) as db:
        for i,item in enumerate(items[:100],1):
            free,total=item['freeSpace'],item['totalSpace']
            if (type(free) is not int or type(total) is not int or
                    not 0<=free<=total<2**63 or not total or not item.get('path')):
                continue
            disk=digest([item['path'],item.get('label'),total])
            db.execute('INSERT OR REPLACE INTO samples VALUES(?,?,?,?,?,?)',
                       (service,signature,disk,day,free,total))
            history=db.execute('SELECT day,free FROM samples WHERE service=? AND signature=? AND disk=? AND day>=? ORDER BY day',
                               (service,signature,disk,day-30)).fetchall()
            record=dict(title='Datenträger '+str(i),status='Messreihe im Aufbau',free=free,total=total,
                        days=len(history),trend=[{'day':d,'free':f} for d,f in history])
            if len(history)>=2:
                rate=(history[0][1]-free)/(day-history[0][0])
                record.update(bytesPerDay=round(rate),status='Kein Nettoverbrauch')
                if rate>0:
                    left=int(free/rate)
                    record.update(daysLeft=left,status=('Speicher knapp' if left<=days else 'Prognose')+
                                  ' · ca. '+str(left)+' Tage')
            rows.append(record)
        db.execute('DELETE FROM samples WHERE day<?',(day-91,))
    return rows


def protected(row,profile):
    if {str(t) for t in (row.get('tags') or [])} & set(profile['tags']):
        return 'Geschützter Tag'
    user = row.get('userId') or row.get('accountID') or (row.get('requestedBy') or {}).get('id')
    if user is not None and str(user) in profile['users']:
        return 'Geschützter Nutzer'
    if row.get('requestedBy') or row.get('requests'):
        return 'Angeforderter Titel'
    if row.get('monitored') is True:
        return 'Überwacht'
    return ''


def score(row,history,profile):
    """Review score, no permission to block, remove, retry or change an item."""
    matched=[h for h in history if h.get('downloadId') and h['downloadId']==row.get('downloadId')]
    evidence=[]
    risk=0
    def add(amount,reason):
        nonlocal risk
        risk+=amount
        evidence.append(reason)
    if not row.get('downloadId'):
        add(35,'Download-ID fehlt')
    elif not matched:
        add(15,'Kein Treffer im letzten Verlaufsabschnitt')
    if row.get('trackedDownloadState') in ('importFailed','importBlocked') or row.get('status')=='failed':
        add(30,'Import blockiert')
    if any(h.get('eventType')=='downloadFailed' for h in matched):
        add(20,'Fehler im Verlauf')
    if matched and any(h.get('sourceTitle') and norm(h['sourceTitle'])!=norm(row.get('title')) for h in matched):
        add(10,'Titel weicht ab')
    q=(row.get('quality') or {}).get('quality') or {}
    if q and any(((h.get('quality') or {}).get('quality') or {}).get('id') not in (None,q.get('id')) for h in matched):
        add(10,'Abweichende Qualität')
    if any(row.get('year') and h.get('year') and h['year']!=row['year'] for h in matched):
        add(10,'Jahr abweichend')
    if any(h.get('eventType') in ('downloadFolderImported','trackFileImported') for h in matched):
        add(15,'Datei bereits als importiert gemeldet')
    protection=protected(row,profile) or next((protected(h,profile) for h in matched if protected(h,profile)), '')
    return dict(title='Geschützter Eintrag' if protection else title(row),score=min(100,risk),
                status=protection or ('Prüfen' if risk else 'Kein auffälliges Signal'),
                evidence=evidence if not protection else [],protected=bool(protection))


def arr(ctx,cfg,service,action,signature):
    version,library,_=ARR[service]
    def get(route,**params):
        return api(cfg,service,'/api/'+version+'/'+route,params)
    if action=='status':
        data=get('system/status')
        if norm(data.get('appName'))!=service:
            raise Review('Dienst antwortet mit unerwartetem Namen')
        return [dict(title=SERVICES[service],version=safe(data['version']),status='Erreichbar')]
    if action=='storage':
        return storage(ctx,service,signature,get('diskspace'),cfg['days'])
    if action=='weekly':
        today=int(time.time()//86400)
        with database(ctx) as db:
            days=db.execute('SELECT day,checked,flagged FROM series WHERE service=? AND signature=? AND day>=? ORDER BY day',
                            (service,signature,today-6)).fetchall()
        return [dict(title=datetime.fromtimestamp(d*86400,timezone.utc).date().isoformat(),
                     status=f'{count} Pakete · {issues} zu prüfen') for d,count,issues in days]
    if action in ('recommendations','packages'):
        queue=get('queue',page=1,pageSize=100)['records'][:100]
        history=get('history',page=1,pageSize=200,sortKey='date',sortDirection='descending')['records'][:200]
        if action=='packages':
            return packages(ctx,cfg,service,signature,queue,history)
        return sorted([score(q,history,cfg) for q in queue],key=lambda r:-r['score'])
    if action in ('queue','history'):
        items=get(action,page=1,pageSize=100)['records']
    elif action=='calendar':
        now=datetime.now(timezone.utc)
        items=get('calendar',start=now.date().isoformat(),end=(now+timedelta(days=7)).date().isoformat())
    else:
        route={'tags':'tag','diagnostics':'health','library':library,
               'profiles':'qualityprofile','indexers':'indexer'}[action]
        items=get(route)
    rows=[]
    for item in items[:100]:
        reason=protected(item,cfg)
        if action=='diagnostics':
            rows.append(dict(title=safe(item.get('source')),status=safe(item.get('type'))))
            continue
        row=dict(title='Geschützter Eintrag' if reason and reason!='Überwacht' else title(item),
                 status=reason or safe(item.get('eventType') or item.get('status') or item.get('implementation')),
                 protected=bool(reason))
        if action=='tags' and type(item.get('id')) is int:
            row['id']=item['id']
        if type(item.get('monitored')) is bool:
            row['monitored']=item['monitored']
        if item.get('date') or item.get('airDate'):
            row['date']=safe(item.get('date') or item.get('airDate'))[:19]
        rows.append(row)
    return rows


def extra(cfg,service,action):
    def get(path,**params):
        return api(cfg,service,path,params)
    if service=='seerr':
        if action=='status':
            return [dict(title='Seerr',version=safe(get('/api/v1/status')['version']),status='Erreichbar')]
        items=get('/api/v1/request',take=50,skip=0)['results']
        return [dict(title='Geschützte Anfrage' if protected(item,cfg)=='Geschützter Nutzer'
                      else safe(item.get('type'))+' · '+str(int(item['id'])),
                      status={1:'Offen',2:'Bestätigt',3:'Abgelehnt',4:'Fehlgeschlagen'}.get(item.get('status'),'Zu prüfen'),
                      protected=True) for item in items[:50]]
    if service=='plex':
        if action=='status':
            return [dict(title='Plex',version=safe(get('/')['MediaContainer']['version']),status='Erreichbar')]
        if action=='history':
            source=get('/status/sessions/history/all',librarySectionID=cfg['scope'],**{'X-Plex-Container-Size':100})
        else:
            source=get('/library/sections/'+cfg['scope']+'/all',**{'X-Plex-Container-Size':100})
        items=source['MediaContainer'].get('Metadata',[])
        return [dict(title=title(item),status=safe(item.get('type'))) for item in items[:100]
                if not protected(item,cfg) and (action!='history' or str(item.get('librarySectionID'))==cfg['scope'])]
    if service=='jellyfin':
        if action=='status':
            user=get('/Users/'+cfg['scope'])
            if user.get('Id')!=cfg['scope'] or user.get('Policy',{}).get('IsDisabled'):
                raise Review('Jellyfin-Konto stimmt nicht überein')
            return [dict(title='Jellyfin',version=safe(get('/System/Info/Public')['Version']),status='Erreichbar')]
        if cfg['scope'] in cfg['users']:
            return [dict(title='Geschützter Nutzer',status='Verlauf nicht freigegeben',protected=True)]
        params=dict(userId=cfg['scope'],recursive='true',limit=100,enableUserData='true')
        if action=='history':
            params.update(filters='IsPlayed',sortBy='DatePlayed',sortOrder='Descending')
        items=get('/Items',**params)['Items']
        return [dict(title=safe(item['Name']),type=safe(item['Type']),
                     date=safe(item.get('UserData',{}).get('LastPlayedDate'))[:19],
                     count=int(item.get('UserData',{}).get('PlayCount') or 0),
                     status='Abgespielt' if item.get('UserData',{}).get('Played') else 'Ohne Abschluss')
                for item in items[:100] if action!='history' or item.get('UserData',{}).get('Played') is True]
    if action=='status':
        return [dict(title='Bazarr',version=safe(get('/api/system/status')['data']['bazarr_version']),
                     status='Erreichbar')]
    return [dict(title='Systemprüfung',status=safe(r.get('type') or r.get('severity') or 'Hinweis'))
            for r in get('/api/system/health')['data'][:100]]


def read_profile(ctx,service,action='status',*,private=False):
    from music22 import require_window
    if service not in MCP_ACTIONS or action not in MCP_ACTIONS[service]:
        raise Review('Nicht unterstützte Leseaktion')
    require_window(ctx)
    try:
        cfg,signature=_profile(ctx,service)
        tracks=arr(ctx,cfg,service,action,signature) if service in ARR else extra(cfg,service,action)
        if not private:
            for track in tracks:
                track.pop('decision',None)
        if signature!=profile_scopes(ctx).get(service):
            raise Review('Dienstprofil wurde zwischenzeitlich geändert')
        return dict(service=service,status='ok',count=len(tracks),tracks=tracks,
                    summary=SERVICES[service]+' · '+MCP_ACTIONS[service][action]+' · '+str(len(tracks)))
    except Review:
        raise
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError):
        raise Review('Dienst, Konto oder Antwortformat prüfen') from None


def handle(action,payload,ctx):
    if action=='care_list':
        return public(ctx)
    if action=='care_save':
        configure(ctx,payload)
        return public(ctx)
    if action in ('care_backup','care_restore'):
        snapshot(ctx,payload,action=='care_restore')
        return public(ctx)
    if action=='care_mark':
        return mark(ctx,payload)
    if action not in ('care_read','care_csv','care_ai'):
        raise Review('Unbekannte Bibliotheksaktion')
    result=read_profile(ctx,payload.get('service'),payload.get('view'),private=action in ('care_read','care_csv'))
    if action=='care_read':
        return result
    if action=='care_ai':
        selected=payload.get('selection')
        allowed=[r for r in result['tracks'] if not r.get('protected')
                 and (not selected or r.get('ref') in selected)][:25]
        if not allowed:
            raise Review('Keine freigegebenen Einträge zur Bewertung')
        from ai22 import service_ai
        return service_ai(ctx, 'music.cleanup',dict(title=result['summary'],
                   candidates=[dict(id=str(i),title=row['title'],status=row['status'],
                                    score=row.get('score'),evidence=row.get('evidence',[]))
                               for i,row in enumerate(allowed)]), service=payload.get('service'))
    out=io.StringIO()
    writer=csv.writer(out,delimiter=';')
    writer.writerow(['Dienst','Titel','Stand','Wert','Gründe','Datum','Anzahl','Frei in Bytes','Gesamt in Bytes','Resttage','Entscheidung'])
    for row in result['tracks']:
        cells=[result['service'],row['title'],row['status'],str(row.get('score','')),' · '.join(row.get('evidence',[]))]
        cells.extend(str(row.get(k,'')) for k in ('date','count','free','total','daysLeft','decision'))
        writer.writerow([("'"+v if v.lstrip().startswith(('=','+','-','@')) else v) for v in cells])
    return {'csv':out.getvalue()}


def snapshot(ctx,p,restore):
    name=p.get('service')
    if name not in SERVICES:
        raise Review('Dienstprofil fehlt')
    with database(ctx) as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('SELECT payload FROM profiles WHERE service=?',(name,)).fetchone()
        if not row or digest(row[0])!=p.get('revision'):
            raise Review('Profil inzwischen geändert')
        old=db.execute('SELECT payload FROM backup WHERE service=?',(name,)).fetchone()
        if (digest(old[0]) if old else None)!=p.get('snapshot'):
            raise Review('Sicherung inzwischen geändert')
        if restore:
            if not old:
                raise Review('Keine Sicherung gefunden')
            # Restoring a previous connection always invalidates earlier MCP grants.
            current=ctx['seal'](ctx['unseal'](old[0]))
            db.execute('UPDATE profiles SET payload=? WHERE service=?',(current,name))
        db.execute('INSERT OR REPLACE INTO backup VALUES (?,?,?)',(name,row[0],int(time.time())))
        db.commit()


def packages(ctx,profile,service,signature,queue,history):
    by_key={}
    for i,entry in enumerate(queue):
        key=entry.get('downloadId') or ('unknown',i)
        by_key.setdefault(key,[]).append(entry)
    output=[]
    day=int(time.time()//86400)
    with database(ctx) as db:
        for key,batch in by_key.items():
            ratings=[score(q,history,profile) for q in batch]
            if any(r['protected'] for r in ratings):
                output.append(dict(title='Geschütztes Paket',protected=True,status='Ausgenommen'))
                continue
            reasons=sorted({e for r in ratings for e in r['evidence']})
            known=[h for h in history if h.get('downloadId')==key]
            names=[str(q.get('title','')) for q in batch]
            for label in ('episodeId','albumId','movieId','bookId'):
                units=[q.get(label) for q in batch if q.get(label)]
                if len(set(units))<len(units):
                    reasons.append('Mehrfachzuordnung im Paket')
            if any(re.search(r'\.(exe|bat|cmd|scr|com|msi|vbs|ps1|sh)$',n,re.I) for n in names):
                reasons.append('Auffällige Dateiendung')
            if any(q.get('sizeleft',0) or q.get('size')==0 for q in batch):
                reasons.append('Paket noch unvollständig')
            expected={q.get('episodeId') for q in batch if q.get('episodeId')}
            found={h.get('episodeId') for h in known if h.get('eventType')=='downloadFolderImported'}
            if found and expected-found:
                reasons.append(f'{len(expected-found)} Folgen ohne Importnachweis')
            risk=min(100,max(r['score'] for r in ratings)+10*max(0,len(reasons)-len(ratings[0]['evidence'])))
            ref=digest([signature,key,batch,known])
            prior=db.execute('SELECT note FROM decisions WHERE service=? AND signature=? AND reference=?',
                             (service,signature,ref)).fetchone()
            output.append(dict(title=title(batch[0]),status='Prüfen' if reasons else 'Keine Auffälligkeit',
                             evidence=reasons,score=risk,count=len(batch),ref=ref,decision=prior[0] if prior else ''))
        db.execute('INSERT OR REPLACE INTO series VALUES(?,?,?,?,?)',(service,signature,day,len(output),
                           sum(bool(r.get('evidence')) for r in output)))
        db.execute('DELETE FROM series WHERE day<?',(day-91,))
    return sorted(output,key=lambda r:-r.get('score',0))


def mark(ctx,p):
    service=p.get('service')
    decisions={'keep':'Behalten','review':'Manuell prüfen','isolate':'Zur Isolierung prüfen','remove':'Zur Löschung prüfen'}
    value=p.get('decision')
    refs=p.get('selection')
    reason=p.get('reason','').strip()
    if (service not in ARR or not isinstance(refs,list) or not 1<=len(refs)<=100 or value not in decisions
            or not reason or len(reason)>140 or not reason.isprintable() or SECRET_PATTERN.search(reason)):
        raise Review('Pakete auswählen und die Entscheidung kurz begründen')
    result=read_profile(ctx,service,'packages')
    valid={row.get('ref') for row in result['tracks'] if not row.get('protected')}
    with database(ctx) as db:
        db.execute('BEGIN IMMEDIATE')
        current=db.execute('SELECT payload FROM profiles WHERE service=?',(service,)).fetchone()
        if (not current or digest(current[0])!=p.get('revision') or len(set(refs))!=len(refs)
                or not set(refs)<=valid):
            raise Review('Paket oder Dienstprofil geändert. Erneut prüfen.')
        db.executemany('INSERT OR REPLACE INTO decisions VALUES(?,?,?,?,?)',
                       [(service,p['revision'],ref,decisions[value]+' · '+reason,int(time.time())) for ref in refs])
        db.commit()
    return {'saved':len(refs)}
