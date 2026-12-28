"""Books & Audio queue checks with local Cleanuparr rules. Never delegate a global destructive job to a category adapter."""
from fnmatch import fnmatchcase
import hashlib
import json
import os
from pathlib import PurePosixPath
import re
import secrets
import stat
import time

from ai22 import _clean
from music_audio import Review

DEFAULT = dict(enabled=False, strikes=3, eta_hours=12, orphans_days=7,
               patterns=['*.exe','*.lnk','*.scr','*.bat','*.cmd','*.js'], exceptions=[])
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
    import care23
    rules = db.get('care.rules',care23.RULES)
    config = db.config
    old = db.get('cleanup.observations',{})
    interval = config['interval']
    same = old.get('scope') == _scope(config,options)
    if same and now-old.get('at',0)<interval:
        return
    previous = old.get('items',{}) if same else {}
    import music22
    items, duplicate, seen = {}, set(), set()
    for row in rows:
        if not isinstance(row,dict) or row.get('downloadClient') != config['client']:
            continue
        if not isinstance(row.get('downloadId'),str) or not row['downloadId']:
            continue
        key = _digest([config['client'],row['downloadId'].casefold()])
        if key in seen:
            duplicate.add(key)
            items.pop(key,None)
            continue
        seen.add(key)
        if row.get('category') and row['category'] != config['category']:
            continue
        if care23.muted(row, rules):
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
        evidence = care23.votes(row, before, now, rules, flags)
        record=music22.queue_record(row)
        items[key] = dict(identity=identity,stamp=stamp,progress=progress,title=_clean(title),flags=flags,
                          eta=eta,category_verified=row.get('category')==config['category'],
                          id=music22.identity(config,record),row_hash=_digest(record),**evidence)
    state = dict(at=now,items=items,duplicates=len(duplicate),scope=_scope(config,options))
    care23.record(db, state, previous, options)
    db.put('cleanup.observations',state)
    alerts = sum(x['strikes']>=options['strikes'] for x in items.values())
    if ctx.get('notify') and (alerts or old.get('items')):
        ctx['notify']('cleanup.queue', f'{alerts} auffällige Downloads zur Prüfung' if alerts else 'Warteschlange unauffällig',
                      'critical' if alerts else 'recovered')


def _config(payload,old,ctx):
    cfg = {**DEFAULT,**old}
    for key in ('enabled',):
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
    # Legacy helper credentials remain sealed at rest and are never used or returned.
    return cfg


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
    music22.blocks.check(db,row,api=api)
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

    except Review:
        raise
    except Exception:
        raise Review('Einzelprüfung fehlgeschlagen. Dienst und Zugang prüfen.') from None
    options=[]
    if job['status']!='stopped':
        options.append('hold')
    if (ready and job['status'] in ('stopped','review','retry')
            and not {'Dateimuster','Cleanuparr-Muster'}.intersection(item['flags'])):
        options.append('retry')
    auto=bool(db.get('auto') and db.get('tested')==job['config'])
    result=dict(id=key,title=item['title'],status=job['status'],actions=options,
                category=config['category'],client=config['client'],auto=auto,flags=item['flags'])
    if (ready and job['status'] in ('stopped','review','retry') and row.get('indexer')
            and job.get('config')==db.get('tested') and db.get('auto') and config['block_defects']):
        from music_defects import release_offer
        try:
            result['offer']=release_offer(db,api,ctx,job)
            options.append('block')
        except Exception:
            result['block_review']=True
    if not options:
        raise Review('Zurückgestellt. Eine erneute Übergabe ist derzeit gesperrt.')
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
    if action=='block':
        import music22
        from music_defects import manual_block
        if payload.get('confirm') is not True:
            raise Review('Sperre ausdrücklich bestätigen')
        manual_block(db,music22.Lidarr(db.config,ctx),ctx,job,result['offer'],int(time.time()))
    elif action=='hold':
        db.save(job,'stopped','Einzelfreigabe · lokale Musikverarbeitung zurückgestellt')
    else:
        job.update(attempts=0)
        job.pop('plan',None)
        db.put('last',0)
        db.save(job,'new','Einzelfreigabe · neue Prüfung durch den Musikimport')
    return {'status':job['status'],'id':key}


def storage(db,ctx,live=False):
    """Bounded, metadata-only inspection of the configured inbox, with no followed symlinks."""
    import music22
    import care23
    if not ctx['media_allowed']():
        raise Review('Medienfenster geschlossen')
    cfg=db.get('cleanup.config',DEFAULT)
    rules=db.get('care.rules',care23.RULES)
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
    if live:
        import care23_clients
        claimed,count,partial=care23_clients.claimed(db,ctx)
        retained.update(claimed)
        report.update(client_entries=count,protected=len(retained),partial=partial)
        if not ctx['media_allowed']():
            raise Review('Medienfenster geschlossen')
    music22.mounted(root)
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
                        elif care23.caution(entry.name,rules):
                            reason='Cleanuparr-Muster'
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
    with music22.database(ctx,write=action not in ('status','care_status')) as db:
        cfg=db.get('cleanup.config',DEFAULT)
        if action.startswith('care_'):
            import care23
            return care23.handle(db,ctx,cfg,action[5:],payload)
        if action=='save':
            cfg=_config(payload,cfg,ctx)
            db.put('cleanup.config',cfg)
            db.put('cleanup.preview',{})
            db.put('cleanup.observations',{})
            db.put('cleanup.ticket',{})
        elif action in ('proposal','handoff'):
            return _handoff(db,cfg,ctx,payload,action=='handoff')
        elif action in ('storage','storage_live'):
            return storage(db,ctx,action=='storage_live')
        elif action!='status':
            raise Review('Unbekannte Warteschlangenaktion')
        data=db.get('cleanup.observations',{})
        if data.get('scope')!=_scope(db.config,cfg):
            data={}
        items=data.get('items',{})
        return {'config':{k:cfg[k] for k in DEFAULT},
                'client':db.config['client'],'category':db.config['category'],'stalled':db.config['stalled'],
                'last':data.get('at'),'duplicates':data.get('duplicates',0),'count':len(items),
                'issues':[v for v in items.values() if v['flags']][:200]}
