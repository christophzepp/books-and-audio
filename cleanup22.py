"""Cleanuparr telemetry and queue safety. Never delegate a global destructive job to a category adapter."""
from fnmatch import fnmatchcase
import hashlib
import json
import os
from pathlib import PurePosixPath
import re
import secrets
import stat
import time

import ai22_providers
from ai22 import _clean
from music_audio import Review

DEFAULT = dict(enabled=False, url='', local=True, strikes=3, eta_hours=12, orphans_days=7,
               patterns=['*.exe','*.lnk','*.scr','*.bat','*.cmd','*.js'], exceptions=[])
ROUTES = {'queue_cleaner':'Warteschlange', 'download_cleaner':'Downloads und Seedregeln',
          'malware_blocker':'Dateimuster und Sperrlisten', 'seeker':'Lücken und Qualitätsverbesserungen',
          'lidarr':'Lidarr'}
DRY_JOBS = ('QueueCleaner','DownloadCleaner','MalwareBlocker')


def _digest(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True).encode()).hexdigest()


def _eta(row):
    raw = str(row.get('timeleft') or row.get('timeLeft') or '')
    match = re.fullmatch(r'(?:(\d{1,4})\.)?(\d{1,4}):([0-5]\d):([0-5]\d)',raw)
    if not match:
        return None
    d,h,m,s=(int(v or 0) for v in match.groups())
    return ((d*24+h)*60+m)*60+s


def _matches(title, patterns):
    return any(fnmatchcase(title.casefold(),p.casefold()) for p in patterns)


def _scope(config,options):
    return _digest([config,options])


def observe(db,ctx,rows,now):
    """One vote per real Lidarr poll. Duplicate or malformed queue IDs never become evidence."""
    options = db.get('cleanup.config',DEFAULT)
    if not options['enabled']:
        return
    config = db.config
    old = db.get('cleanup.observations',{})
    interval = config['interval']
    same = old.get('scope') == _scope(config,options)
    if same and now-old.get('at',0)<interval:
        return
    previous = old.get('items',{}) if same else {}
    import music22
    items, duplicate = {}, set()
    for row in rows:
        if not isinstance(row,dict) or row.get('downloadClient') != config['client']:
            continue
        if row.get('category') and row['category'] != config['category']:
            continue
        if not isinstance(row.get('downloadId'),str) or not row['downloadId']:
            continue
        key = _digest([config['client'],row['downloadId']])
        if key in items or key in duplicate:
            duplicate.add(key)
            items.pop(key,None)
            continue
        title = str(row.get('title') or '')[:250]
        if _matches(title,options['exceptions']):
            continue
        identity = _digest([row.get(k) for k in ('title','artistId','albumId','size','outputPath')])
        before = previous.get(key,{})
        if before.get('identity') != identity:
            before = {}
        stamp = _digest([row.get(k) for k in ('sizeleft','sizeLeft','status','trackedDownloadState')])
        changed = before.get('stamp') != stamp
        progress = now if changed else before['progress']
        eta = _eta(row)
        flags = []
        status = str(row.get('status','')).lower()
        tracked = str(row.get('trackedDownloadState','')).lower()
        if status in ('warning','failed','error') or tracked in ('importfailed','importblocked','failedpending'):
            flags.append('Importfehler')
        if status in ('downloading','queued') and now-progress >= config['stalled']:
            flags.append('Stillstand')
        if eta is not None and eta>options['eta_hours']*3600:
            flags.append('Hohe Restlaufzeit')
        if _matches(title,options['patterns']):
            flags.append('Dateimuster')
        count = (before.get('strikes',0)+1 if flags == before.get('flags') and not changed else 1) if flags else 0
        record=music22.queue_record(row)
        items[key] = dict(identity=identity,stamp=stamp,progress=progress,title=_clean(title),flags=flags,
                          strikes=count,eta=eta,category_verified=row.get('category')==config['category'],
                          id=music22.identity(config,record),row_hash=_digest(record))
    state = dict(at=now,items=items,duplicates=len(duplicate),scope=_scope(config,options))
    db.put('cleanup.observations',state)
    alerts = sum(x['strikes']>=options['strikes'] for x in items.values())
    if ctx.get('notify') and (alerts or old.get('items')):
        ctx['notify']('cleanup.queue', f'{alerts} auffällige Downloads zur Prüfung' if alerts else 'Warteschlange unauffällig',
                      'critical' if alerts else 'recovered')


def _config(payload,old,ctx):
    cfg = {**DEFAULT,**old}
    for key in ('enabled','local'):
        if type(payload.get(key)) is not bool:
            raise Review('Schalter prüfen')
        cfg[key]=payload[key]
    for key,low,high in [('strikes',1,100),('eta_hours',1,720),('orphans_days',1,365)]:
        n = payload.get(key)
        if type(n) is not int or not low<=n<=high:
            raise Review('Grenzwert prüfen')
        cfg[key]=n
    for key in ('patterns','exceptions'):
        arr=payload.get(key,[])
        if not isinstance(arr,list) or len(arr)>50 or any(not isinstance(v,str) or not 1<=len(v)<=100 for v in arr):
            raise Review('Maximal 50 Dateimuster je Liste')
        cfg[key]=arr
    try:
        cfg['url']=ai22_providers.validate_root(payload['url'], cfg['local']) if payload.get('url') else ''
    except Exception:
        raise Review('Basis-URL prüfen. Externe Dienste erfordern HTTPS.') from None
    if cfg['url']!=old.get('url') or cfg['local']!=old.get('local') or not cfg['url']:
        cfg.pop('secret',None)
    if payload.get('key'):
        key=payload['key']
        if not isinstance(key,str) or not key.isascii() or not key.isprintable() or len(key)>1024:
            raise Review('Ungültiger Zugang')
        cfg['secret']=ctx['seal'](key)
    if cfg['url'] and not cfg.get('secret'):
        raise Review('Für dieses Ziel den Cleanuparr-Schlüssel eingeben')
    return cfg


def _remote(cfg,ctx,path,body=None):
    if not cfg.get('url') or not cfg.get('secret'):
        raise Review('Cleanuparr-Zugang fehlt')
    try:
        key=ctx['unseal'](cfg['secret'])
        if not key:
            raise ValueError()
        return ai22_providers._request({**cfg,'protocol':'cleanuparr'},key,
                                       '/api/'+path,body,time.monotonic()+8)
    except Exception:
        raise Review('Cleanuparr nicht erreichbar oder Schnittstelle nicht bestätigt') from None


def _jobs(cfg,ctx):
    general=_remote(cfg,ctx,'configuration/general')
    jobs=_remote(cfg,ctx,'jobs')
    if not isinstance(general,dict) or not isinstance(jobs,list):
        raise Review('Unbekannte Cleanuparr-Version')
    safe=[]
    for job in jobs[:40]:
        if not isinstance(job,dict):
            continue
        safe.append({k:_clean(str(job.get(k) or ''))[:120] for k in
                     ('name','jobType','status','schedule','nextRunTime','previousRunTime','lastRunStatus')})
    return dict(dry=general.get('dryRun') is True,jobs=safe)


def _summary(data):
    """Configuration endpoints may contain credentials. Return counters and named settings only."""
    if not isinstance(data,dict):
        return {}
    result={}
    for key,value in data.items():
        if key in ('enabled','dryRun','useReleases','searchEnabled','maxStrikes','ignorePrivate',
                   'searchOnRemoval','maxRetries','minAge','deletePrivate','checkStalled',
                   'checkSlow','removeFailed','searchMissing','searchUpgrades','checkOrphanedFiles',
                   'unlinkedEnabled','stallDelay','strikeCount') and type(value) in (bool,int):
            result[key]=value
        if key in ('rules','instances','ignoredDownloads','categories','patterns','ignoredCategories',
                   'blocklist','whitelist','blacklist','seedingRules','ignoredTags') and isinstance(value,list):
            result[key]=len(value)
    return result


def _probe(cfg,ctx):
    state=_jobs(cfg,ctx)
    state['features']={}
    for route,label in ROUTES.items():
        try:
            state['features'][label]=_summary(_remote(cfg,ctx,'configuration/'+route))
        except Review:
            state['features'][label]=None
    for route in ['strikes/recent','events?pageSize=25']:
        try:
            response=_remote(cfg,ctx,route)
            items=response.get('items',[]) if isinstance(response,dict) else response
            if isinstance(items,list):
                state[route.split('?')[0]]=[{k:_clean(str(item[k]))[:100] for k in
                    ('timestamp','severity','eventType','strikeType','count','type') if k in item}
                    for item in items[:25] if isinstance(item,dict)]
        except Review:
            continue
    return state


def _preview(db,cfg,ctx,job):
    if job not in DRY_JOBS:
        raise Review('Dieser Auftrag ist nicht für einen Testlauf freigegeben')
    current=_jobs(cfg,ctx)
    matching=[r for r in current['jobs'] if r['jobType']==job or r['name']==job]
    if not current['dry'] or len(matching)!=1 or matching[0]['status'].lower() not in ('scheduled','ready','waiting','normal'):
        raise Review('Nur geplante Aufträge mit aktivem Cleanuparr-Testmodus zulässig')
    if db.pending() or not ctx['media_allowed']():
        raise Review('Import läuft oder Medienfenster geschlossen')
    previous=db.get('cleanup.sent',{}).get(job,{})
    if previous.get('state')=='unknown' or time.time()-previous.get('at',0)<300:
        raise Review('Vorheriger Auftrag noch offen oder innerhalb der Wartezeit')
    return _digest([cfg,db.config,matching[0]])


def _trigger(db,cfg,ctx,payload):
    job=payload.get('job')
    stored=db.get('cleanup.preview',{})
    if not stored or not stored.get('token') or payload.get('token')!=stored['token'] or time.time()-stored['at']>60:
        raise Review('Aktuelle Vorschau erforderlich')
    if stored['stamp']!=_preview(db,cfg,ctx,job):
        raise Review('Auftrag geändert. Erneut prüfen.')
    db.put('cleanup.preview',{})
    sent=db.get('cleanup.sent',{})
    sent[job]=dict(at=int(time.time()),state='unknown')
    # Persist before making the request. Lost acknowledgements must not cause duplicate runs.
    db.put('cleanup.sent',sent)
    result=_remote(cfg,ctx,'jobs/'+job+'/trigger',{})
    if not isinstance(result,dict) or not (result.get('message') or result.get('Message')):
        raise Review('Bestätigung unklar. In Cleanuparr prüfen.')
    sent[job]['state']='accepted'
    db.put('cleanup.sent',sent)
    return {'accepted':True}


def _strikes(cfg,ctx,row):
    """The strike API has no category field. Never clear strikes or widen the lookup."""
    if not cfg.get('url'):
        return None
    ident=row['downloadId']
    if not re.fullmatch(r'[A-Za-z0-9._-]{1,128}',ident):
        raise Review('Keine eindeutige Download-ID für die externe Prüfung')
    result=_remote(cfg,ctx,'strikes?page=1&pageSize=10&search='+ident)
    items=result.get('items') if isinstance(result,dict) else None
    if not isinstance(items,list) or len(items)!=result.get('totalCount') or len(items)>10:
        raise Review('Cleanuparr meldet eine unvollständige Trefferliste')
    exact=[i for i in items if isinstance(i,dict) and str(i.get('downloadId')).casefold()==ident.casefold()]
    if not exact:
        return {'count':0,'busy':False}
    if len(exact)!=1 or exact[0].get('title')!=row['title']:
        raise Review('Cleanuparr und Lidarr melden unterschiedliche Veröffentlichungen')
    item=exact[0]
    states=['isMarkedForRemoval','isRemoved','isReturning']
    if type(item.get('totalStrikes')) is not int or any(type(item.get(k)) is not bool for k in states):
        raise Review('Cleanuparr meldet keinen eindeutigen Zustand')
    return {'count':item['totalStrikes'],'busy':any(item[k] for k in states)}


def _handoff_check(db,cfg,ctx,key):
    import music22
    config=db.config
    data=db.get('cleanup.observations',{})
    if (not cfg['enabled'] or not config['enabled'] or not config['sole_owner']
            or not config['gate_confirmed'] or db.pending() or data.get('scope')!=_scope(config,cfg)
            or not config.get('secret') or not config.get('url') or not ctx['media_allowed']()):
        raise Review('Profil, alleinige Zuständigkeit, Audioprüfung, offene Importe und Medienfenster prüfen')
    matches=[v for v in data['items'].values() if v['id']==key and v['strikes']>=cfg['strikes']]
    job=db.job(key) if isinstance(key,str) else None
    if (len(matches)!=1 or not job or job['status'] not in ('waiting','review','retry','new','ready','stopped')
            or job.get('block_requested') or job.get('defect') or job.get('command') or job.get('body')
            or job.get('config')!=music22.digest(config) or _digest(job['row'])!=matches[0]['row_hash']):
        raise Review('Kein eindeutiger aktueller Musikauftrag zur Übergabe')
    item,row=matches[0],job['row']
    api=music22.Lidarr(config,ctx)
    try:
        version=api.get('system/status')
        if version.get('appName')!='Lidarr' or not str(version.get('version','')).startswith('3.'):
            raise Review('Lidarr-Version prüfen')
        rows=[r for r in api.queue() if str(r.get('downloadId')).casefold()==row['downloadId'].casefold()]
        if (len(rows)!=1 or music22.queue_record(rows[0])!=row or row['downloadClient']!=config['client']
                or rows[0].get('category') not in ('',None,config['category'])):
            raise Review('Warteschlange oder Kategorie geändert. Neu abrufen.')
        ready=music22.ready(config,row)
        if ready:
            # The normal importer also checks the client's category, path, seed policy and queue.
            music22.refresh(api,config,row)
        elif rows[0].get('category')!=config['category']:
            raise Review('Kategorie des laufenden Downloads nicht bestätigt')
        remote=_strikes(cfg,ctx,row)
    except Review:
        raise
    except Exception:
        raise Review('Einzelprüfung fehlgeschlagen. Dienst und Zugang prüfen.') from None
    options=[]
    if job['status']!='stopped':
        options.append('hold')
    if (ready and job['status'] in ('stopped','review','retry') and not (remote or {}).get('busy')
            and 'Dateimuster' not in item['flags']):
        options.append('retry')
    if not options:
        raise Review('Zurückgestellt. Eine erneute Übergabe ist derzeit gesperrt.')
    auto=bool(db.get('auto') and db.get('tested')==job['config'])
    result=dict(id=key,title=item['title'],status=job['status'],actions=options,external=remote,
                category=config['category'],client=config['client'],auto=auto,flags=item['flags'])
    return result,job,_digest([data['scope'],item,job,result])


def _handoff(db,cfg,ctx,payload,apply):
    """Only update the exact local music job. Never enqueue a second import."""
    key=payload.get('id')
    ticket=db.get('cleanup.ticket',{})
    if apply and (not ticket or ticket['id']!=key or ticket['token']!=payload.get('token')
                  or not 0<=time.time()-ticket['at']<=90):
        raise Review('Aktueller Übergabevorschlag erforderlich')
    result,job,stamp=_handoff_check(db,cfg,ctx,key)
    if not apply:
        token=secrets.token_hex(18)
        db.put('cleanup.ticket',dict(token=token,id=key,stamp=stamp,at=time.time()))
        return dict(result,token=token)
    action=payload.get('decision')
    if (stamp!=ticket['stamp'] or action not in result['actions']
            or not 0<=time.time()-ticket['at']<=90 or not ctx['media_allowed']()):
        raise Review('Einzelprüfung abgelaufen oder geändert. Vorschlag neu erstellen.')
    db.put('cleanup.ticket',{})
    if action=='hold':
        db.save(job,'stopped','Einzelfreigabe · lokale Musikverarbeitung zurückgestellt')
    else:
        job.update(attempts=0)
        job.pop('plan',None)
        db.put('last',0)
        db.save(job,'new','Einzelfreigabe · neue Prüfung durch den Musikimport')
    return {'status':job['status'],'id':key}


def storage(db,ctx):
    """Bounded, metadata-only inspection of the configured inbox, with no followed symlinks."""
    import music22
    if not ctx['media_allowed']():
        raise Review('Medienfenster geschlossen')
    cfg=db.get('cleanup.config',DEFAULT)
    if not db.config['enabled'] or not db.get('last'):
        raise Review('Zuerst Lidarr abrufen und den Eingang bestätigen')
    root=music22.DOWNLOADS
    flags=os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW
    retained=set()
    for row in db.jobs(limit=5000):
        path=PurePosixPath(row.get('row',{}).get('outputPath') or '')
        try:
            rel=path.relative_to(db.config['inbox'])
            if rel.parts:
                retained.add(rel.parts[0])
        except ValueError:
            continue
    report=dict(count=0,links=0,unlinked=0,excluded=0,volume=0,findings=[],partial=False)
    deadline=time.monotonic()+6
    cutoff=time.time()-86400*cfg['orphans_days']

    next_check=time.monotonic()+1
    def walk(fd,parent,depth):
        nonlocal next_check
        with os.scandir(fd) as entries:
            for entry in entries:
                now=time.monotonic()
                if report['count']>=5000 or now>deadline or (now>=next_check and not ctx['media_allowed']()):
                    report['partial']=True
                    return
                if now>=next_check:
                    next_check=now+1
                report['count']+=1
                path=parent+(entry.name,)
                if _matches(entry.name,cfg['exceptions']):
                    report['excluded']+=1
                    continue
                try:
                    info=entry.stat(follow_symlinks=False)
                    if stat.S_ISDIR(info.st_mode):
                        if depth>=6:
                            report['partial']=True
                            continue
                        sub=os.open(entry.name,flags,dir_fd=fd)
                        try:
                            walk(sub,path,depth+1)
                        finally:
                            os.close(sub)
                    elif stat.S_ISREG(info.st_mode):
                        report['volume']+=info.st_size
                        report['links' if info.st_nlink>1 else 'unlinked']+=1
                        reason=None
                        if _matches(entry.name,cfg['patterns']):
                            reason='Dateimuster'
                        elif path[0] not in retained and info.st_nlink==1 and info.st_mtime<cutoff:
                            reason='Ohne bekannte Zuordnung · prüfen'
                        if reason and len(report['findings'])<100:
                            report['findings'].append({'path':'/'.join(path),'reason':reason,'links':info.st_nlink})
                except OSError:
                    report['partial']=True
    fd=os.open(root,flags)
    try:
        usage=os.fstatvfs(fd)
        report['free']=usage.f_bavail*usage.f_frsize
        walk(fd,(),0)
    finally:
        os.close(fd)
    return report


def handle(action,payload,ctx):
    import music22
    with music22.database(ctx,write=action!='status') as db:
        cfg=db.get('cleanup.config',DEFAULT)
        if action=='save':
            cfg=_config(payload,cfg,ctx)
            db.put('cleanup.config',cfg)
            db.put('cleanup.preview',{})
            db.put('cleanup.observations',{})
            db.put('cleanup.ticket',{})
        elif action in ('proposal','handoff'):
            return _handoff(db,cfg,ctx,payload,action=='handoff')
        elif action=='inspect':
            return _probe(cfg,ctx)
        elif action=='storage':
            return storage(db,ctx)
        elif action=='preview':
            stamp=_preview(db,cfg,ctx,payload.get('job'))
            token=secrets.token_hex(18)
            db.put('cleanup.preview',dict(at=int(time.time()),token=token,stamp=stamp))
            return {'token':token}
        elif action=='trigger':
            return _trigger(db,cfg,ctx,payload)
        elif action=='ack':
            sent=db.get('cleanup.sent',{})
            job=payload.get('job')
            if job not in sent or sent[job]['state']!='unknown' or payload.get('at')!=sent[job]['at']:
                raise Review('Auftrag nicht mehr aktuell')
            sent[job]['state']='reviewed'
            db.put('cleanup.sent',sent)
        elif action!='status':
            raise Review('Unbekannte Warteschlangenaktion')
        data=db.get('cleanup.observations',{})
        if data.get('scope')!=_scope(db.config,cfg):
            data={}
        items=data.get('items',{})
        return {'config':{k:cfg[k] for k in DEFAULT},'has_key':bool(cfg.get('secret')),
                'jobs':list(DRY_JOBS),'sent':db.get('cleanup.sent',{}),
                'client':db.config['client'],'category':db.config['category'],'stalled':db.config['stalled'],
                'last':data.get('at'),'duplicates':data.get('duplicates',0),'count':len(items),
                'issues':[v for v in items.values() if v['flags']][:200]}
