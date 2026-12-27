"""Approved original files → NVMe → existing manual Beets / Lidarr review.
No media is requested from Spotify or YouTube. Their IDs identify separately held originals.
"""
import hashlib
import os
from pathlib import PurePosixPath
import re
import time
import uuid

import requests

from music_audio import Review, copy_checked, digest, norm, opened, relative, stamp, sha256_file
from music_discovery import MBID, SAFE, selection, text
from music_lidarr import origin, positive, request
import music_metadata as meta
import music_transfer24 as extra

SOURCES=('spotify','youtube','web','subsonic','slskd','lucida','streamrip',*extra.DIRECT)
DEFAULT=dict(enabled=[], count=3, seconds=3600, mb=100, folder='slskd')
BATCH='/api/v0/transfers/downloads/batches'


def public(job):
    return {"can_cleanup":bool(job.get("folder_proof"))}|{k:job[k] for k in ('id','title','source','state','reason','entry','size','created','removed_dir') if k in job}


def show(db):
    records=list(dict.fromkeys(db.get('transfer-open',[])+db.get('transfer-recent',[])))
    return dict(settings=extra.DEFAULT|db.get('transfer-settings',DEFAULT), sources=list(SOURCES),
                jobs=[public(db.get('transfer:'+key)) for key in records])


def save(db,j):
    db.put('transfer:'+j['id'],j)


def profile(db,source):
    cfg=db.get('transfer-settings',DEFAULT)
    if not db.config['enabled'] or not db.config['recommendations'] or source not in cfg['enabled']:
        raise Review('Übertragung für diese Quelle ist ausgeschaltet')
    connections=db.get('discovery',{})
    adapter='web' if source in ('spotify','youtube','lucida') else source
    if not connections.get(source) or not connections.get(adapter):
        raise Review('Zuerst die Quelle und bei Spotify, Lucida oder YouTube den eigenen Musik-Webdienst einrichten')
    remote=connections[adapter]
    return cfg,dict(remote,policy=cfg),digest([cfg,db.config,remote,connections[source]])


def client(profile,ctx,source):
    headers={'Accept':'application/json'}
    params={}
    key=ctx['unseal'](profile['secret']) if profile.get('secret') else ''
    if source=='subsonic':
        from music_discovery24 import subsonic
        params=subsonic(profile,key)
    elif source=='dabmusic' and profile.get('user'):
        from music_transfer25 import session
        headers['Cookie']=session(origin(profile['url']),profile['user'],key)
    elif source=='slskd':
        headers['X-API-Key']=key
    elif key:
        headers['Authorization']='Bearer '+key
    return origin(profile['url']),params,headers


def descriptor(row,source,search,remote,ctx,responses=None):
    base,params,headers=client(remote,ctx,source)
    ref=row['ref']
    if not SAFE.fullmatch(ref) or row['kind']!='track':
        raise Review('Einzelnen Titel mit eindeutiger Quellen-ID auswählen')
    if extra.denied(row,source,remote.get('policy',{})):
        raise Review('Titel steht auf der Sperrliste dieser Quelle')
    if source in extra.DIRECT:
        return extra.direct(row,source,base,headers,remote,ctx)[0]
    if source=='subsonic':
        body=request(base+'/rest/getSong.view',dict(params,id=ref,f='json'),headers)['subsonic-response']
        item=body['song']
        if (body.get('status')!='ok' or str(item['id'])!=ref or item.get('isVideo') or
                any(row[k] and norm(row[k])!=norm(item.get(k)) for k in ('title','artist','album'))):
            raise Review('Originaltitel in OpenSubsonic nicht bestätigt')
        return dict(size=positive(item['size']),ext=item['suffix'].lower(),identity=digest(
            [item.get(k) for k in ('id','title','artist','album','duration','path','created','musicBrainzId')]))
    if source=='slskd':
        if not MBID.fullmatch(search):
            raise Review('Titel aus einer vorhandenen slskd-Suche wählen')
        hits=[]
        for peer in (responses if responses is not None else request(base+'/api/v0/searches/'+search+'/responses',{},headers)):
            for file in peer.get('files',[]):
                if file.get('isLocked'):
                    continue
                path=file['filename']
                if digest([search,peer['username'],path,file['size']])!=ref:
                    continue
                names=re.split(r'[\\/]',text(path,1024))
                if (any(not n or n.startswith('.') or ':' in n for n in names)
                        or names[-1]!=row['title'] or path!=path.strip()):
                    raise Review('Unzulässiger Senderpfad')
                hits.append(dict(size=positive(file['size']),ext=PurePosixPath(names[-1]).suffix[1:].lower(),
                                 peer=text(peer['username']),filename=path,search=search))
        if len(hits)!=1:
            raise Review('Kein eindeutiger Treffer mehr bei slskd')
        return hits[0]
    # The operator's static collection lists only originals cleared for transfer.
    route='/originals/'+source+'/'+ref
    item=request(base+route+'.json',{},headers)
    if (item.get('authorized') is not True or item.get('source')!=source or item.get('id')!=ref
            or not re.fullmatch('[a-f0-9]{64}',item.get('sha256','')) or norm(item.get('title'))!=norm(row['title'])):
        raise Review('Kein freigegebenes Original mit passender Kennung und Prüfsumme')
    return dict(size=positive(item['size']),ext=item['suffix'].lower(),sha=item['sha256'],route=route)


def preview(db,ctx,p,confirm,group=False,responses=None):
    from music22 import require_window
    source,rows=selection(db,p)
    if len(rows)!=1 or source not in SOURCES:
        raise Review('Genau ein Original auswählen')
    row=rows[0]
    cfg,remote,scope=profile(db,source)
    require_window(ctx)
    if source=='slskd' and row.get('not_before',0)>time.time():
        raise Review('Freigabedatum für slskd noch nicht erreicht')
    search=db.get('suggestions').get('search','')
    desc=descriptor(row,source,search,remote,ctx,responses)
    if (desc['ext'] not in db.config['formats'] or desc['size']>min(cfg['mb'],db.config['max_mb'],1024)*1048576
            or any(norm(x) in norm(row['title']) for x in db.config['exclude'])):
        raise Review('Format, Ausschlussregeln oder Größenlimit verhindern diese Übernahme')
    key=digest([p['batch'],row,source,desc,scope])
    unique='transfer-id:'+digest([source,remote['url'],row['ref'] if source!='slskd'
                                  else [desc['peer'],desc['filename'],desc['size']]])
    now=time.time()
    if db.get(unique):
        raise Review('Dieses Original hat bereits einen Auftrag. Übertragungen prüfen.')
    peers=extra.quota(db,desc,cfg,now) if source=='slskd' else None
    if not confirm:
        if not group:db.put('transfer-preview',dict(key=key,at=now))
        return dict(key=key,title=row['title'],source=source,size=desc['size'],ext=desc['ext'],
                    host=remote['url'],peer=desc.get('peer',''))
    proof=db.get('transfer-preview',{})
    if not group and (p.get('authorized') is not True or p.get('key')!=key or proof.get('key')!=key or
            not 0<=now-proof['at']<=900):
        raise Review('Aktuelle Vorschau und Nutzungsbefugnis bestätigen')
    pending=db.get('transfer-open',[])
    recent=[a for a in db.get('transfer-quota',[]) if now-a<86400]
    if len(pending)>=25 or sum(now-a<cfg['seconds'] for a in recent)>=cfg['count']:
        raise Review('Übertragungslimit erreicht')
    ident=str(uuid.uuid4())
    job=dict(id=ident,scope=scope,source=source,row=row,desc=desc,size=desc['size'],title=row['title'],
             state='queued',created=now,reason='Im Medienfenster vorgemerkt')
    require_window(ctx)
    if not group:db.db.execute('BEGIN IMMEDIATE')
    try:
        if peers:
            db.put('peer24',peers)
        db.put(unique,ident)
        db.put('transfer-preview',{})
        db.put('transfer-open',pending+[ident])
        db.put('transfer-recent',([ident]+db.get('transfer-recent',[]))[:50])
        db.put('transfer-quota',recent+[now])
        save(db,job)
        if not group:db.db.commit()
    except Exception:
        if not group:db.db.rollback()
        raise
    return public(job)


def stream(remote,ctx,job,path):
    src=job['source']
    desc=job['desc']
    base,params,headers=client(remote,ctx,src)
    if src in extra.DIRECT:
        current,target=extra.direct(job['row'],src,base,headers,remote,ctx)
        if current!=desc:
            raise Review('Original seit Vorschau geändert')
        base,route,params,headers=target,'',{},{}
    elif src=='subsonic':
        route='/rest/download.view'
        params.update(id=job['row']['ref'])
    else:
        route=desc['route']+'.'+desc['ext']
    headers.update({'Accept':'audio/*, application/octet-stream','Accept-Encoding':'identity'})
    size=0
    check=hashlib.sha256()
    start=time.monotonic()
    with requests.Session() as session:
        session.trust_env=False
        if not ctx['media_allowed']():
            raise Review('Medienfenster geschlossen')
        with session.get(base+route,params=params,headers=headers,stream=True,allow_redirects=False,
                         timeout=(4,15)) as r:
            mime=r.headers.get('Content-Type','').split(';')[0].casefold()
            if (r.status_code!=200 or mime not in ('audio/mpeg','audio/flac','audio/x-flac','audio/mp3','application/octet-stream')
                    or r.headers.get('Content-Encoding','identity')!='identity'
                    or int(r.headers.get('Content-Length',job['size']))!=job['size']):
                raise Review('Dateiantwort unvollständig oder ungültig')
            with path.open('xb') as f:
                for chunk in r.iter_content(131072):
                    size+=len(chunk)
                    if not ctx['media_allowed']():
                        raise Review('Medienfenster geschlossen')
                    if size>job['size']:
                        raise Review('Größe oder Zeitlimit überschritten')
                    extra.throttle(remote.get('policy',{}),size,start)
                    f.write(chunk)
                    check.update(chunk)
                f.flush()
                os.fsync(f.fileno())
    if size!=job['size'] or (desc.get('sha') and desc['sha']!=check.hexdigest()):
        raise Review('Größe oder Prüfsumme der Übertragung abweichend')
    return check.hexdigest()


def slskd(db,api,ctx,j,cfg,remote):
    from music22 import DOWNLOADS,require_window
    from music_batch import check_overlap
    base,_,headers=client(remote,ctx,'slskd')
    d=j['desc']
    date=time.strftime('%Y-%m-%d',time.gmtime(j['created']))
    title=re.sub(r'[^A-Za-z0-9_-]+','-',j['title'])[:64].strip('-') or 'track'
    levels={'':'','type':d['ext']+'/','date':date+'/','date_type':date+'/'+d['ext']+'/','title':title+'/'}
    dest=cfg.get('subfolder','books-audio')+'/'+levels[cfg.get('peer_subdir','')]+j['id']
    folder=PurePosixPath(cfg['folder'])/dest
    absolute=PurePosixPath(db.config['inbox'])/folder
    for other in [db.config['stage'],db.config['library']]+[e['folder'] for e in db.get('inputs',{}).values()]:
        if absolute.is_relative_to(other) or PurePosixPath(other).is_relative_to(absolute):
            raise Review('Überlappender Eingangsordner für slskd')
    check_overlap(absolute,api.queue(),None,None)
    batch_id=j.get('remote_id',j['id'])
    if j['state']=='queued':
        require_window(ctx)
        with opened(DOWNLOADS,PurePosixPath(cfg['folder']),directory=True):
            pass
        if j.get('failed_transfers'):
            from discovery25_peer import empty_for_retry
            empty_for_retry(cfg,folder)
            if time.time()-j['created']>=cfg.get('peer_hours_limit',24)*3600:
                raise Review('Zeitlimit für erneute Übertragung überschritten')
        body=dict(id=batch_id,searchId=d['search'],username=d['peer'],files=[
            dict(filename=d['filename'],size=d['size'])],options=dict(destination=dest,externalId=j['id']))
        # Preserve the ID before dispatch. A lost response must lead only to a status GET.
        j.update(state='waiting',reason='Auftrag in slskd prüfen')
        save(db,j)
        reply=request(base+BATCH,{},headers,body)
        if reply.get('failures') or reply['batch']['id']!=batch_id:
            raise Review('slskd hat den Auftrag nicht eindeutig angenommen')
    record=request(base+BATCH+'/'+batch_id,{},headers)
    batch=record.get('batch',record)
    reported = str(batch.get('options',{}).get('destination',''))
    if cfg.get('peer_root') and (reported.startswith(('/', '\\')) or re.match(r'^[A-Za-z]:[\\/]',reported)):
        from discovery25_inclusive import remap
        batch['options']['destination']=str(remap(cfg['peer_root'],batch['options']['destination']))
    if (batch['id']!=batch_id or batch['username']!=d['peer'] or batch['searchId']!=d['search']
            or batch['options']['destination']!=dest or len(batch['transfers'])!=1):
        raise Review('slskd-Auftrag stimmt nicht überein')
    item=batch['transfers'][0]
    if (not MBID.fullmatch(item['id']) or item['batchId']!=batch_id or item['username']!=d['peer']
            or item['filename']!=d['filename'] or item['size']!=d['size']
            or j.get('transfer',item['id'])!=item['id'] or item.get('removed')):
        raise Review('slskd-Datei ist nicht eindeutig belegt')
    if item['id'] in j.get('failed_transfers',[]):
        raise Review('Wiederholter Auftrag hat seine alte Übertragungskennung behalten')
    j['transfer']=item['id']
    if (item['state'] in ('Completed, TimedOut','Completed, Errored') and
            type(item.get('bytesTransferred')) is int and item['bytesTransferred']==0 and
            len(j.get('failed_transfers',[])) < cfg.get('peer_retry',0)):
        from discovery25_peer import retry
        retry(db,ctx,j,cfg,remote,folder,item)
        return None
    j.pop('failure',None)
    if item['state']!='Completed, Succeeded':
        if 'Completed' in item['state'] or time.time()-j['created']>cfg.get('peer_hours_limit',24)*3600:
            raise Review('Abschluss in slskd prüfen')
        return None
    if item['bytesTransferred']!=d['size']:
        raise Review('Unvollständige Übertragung in slskd')
    require_window(ctx)
    rel=folder/j['title']
    with opened(DOWNLOADS,folder,directory=True) as batch_dir:
        st=os.fstat(batch_dir)
        j['folder_proof']=[str(folder),st.st_dev,st.st_ino]
    with opened(DOWNLOADS,rel) as fd:
        st=os.fstat(fd)
    if st.st_size!=d['size'] or st.st_nlink!=1:
        raise Review('Abweichende Datei im slskd-Eingang')
    if st.st_mtime>time.time()-db.config['quiet']:
        return None
    return DOWNLOADS,rel,stamp(st)


def advance(db,api,ctx,j):
    from music22 import require_window
    cfg,remote,scope=profile(db,j['source'])
    if scope!=j['scope']:
        raise Review('Profil seit der Freigabe geändert')
    require_window(ctx)
    if j['state']=='queued' and not j.get('local') and j['source'] not in extra.DIRECT and descriptor(j['row'],j['source'],j['desc'].get('search',''),remote,ctx)!=j['desc']:
        raise Review('Original seit Freigabe verändert')
    local=None
    if j['source']=='slskd':
        if j.get('local'):
            from discovery25_inclusive import verified
            local=verified(db,api,ctx,j)
        else:
            local=slskd(db,api,ctx,j,cfg,remote)
        if local is None:
            if j.get('failure') or j['state']=='queued':
                return
            j.update(state='waiting',reason='Warte auf Abschluss und Dateiruhe in slskd',next=time.time()+db.config['interval'])
            return
    require_window(ctx)
    name=j['title'].replace('/','-').replace('\\','-')[:212]
    ext='.'+j['desc']['ext']
    row=meta.create(db,name if name.lower().endswith(ext) else name+ext,j['size'])
    row.update(source=j['source'],transfer=j['id'])
    path=meta.path_of(row)
    j.update(entry=row['id'],state='copying')
    save(db,j)
    try:
        sha=copy_checked(local[0],local[1],path,local[2]) if local else stream(remote,ctx,j,path)
        if j.get('local'):
            from music_audio import verify_copy
            verify_copy(path)
        if path.is_symlink() or path.stat().st_nlink!=1 or path.stat().st_size!=j['size'] or sha256_file(path)!=sha:
            raise Review('Arbeitskopie weicht von der Übertragung ab')
    except Exception:
        # Keep unexpected files untouched; operator sees the receipt for interrupted writes.
        if not path.exists() and not path.is_symlink():
            path.parent.rmdir()
            j.pop('entry',None)
        else:
            row.update(status='interrupted',bytes=path.lstat().st_size)
            meta.store(db,row)
        raise
    row.update(status='ready',bytes=j['size'],hash=sha)
    meta.store(db,row)
    j.update(state='ready',reason='Unter Metadaten und Einzelimporte mit Beets prüfen')


def tick(db,api,ctx):
    if not db.config['enabled'] or not db.config['recommendations'] or not ctx['media_allowed']():
        return False
    pending=db.get('transfer-open',[])
    for key in pending:
        j=db.get('transfer:'+key)
        if j['state'] in ('ready','review'):
            # Recovery between receipt commit and removal from the NVMe work list.
            db.put('transfer-open',[k for k in pending if k!=key])
            return True
        if j.get('next',0)>time.time():
            continue
        try:
            if j['state']=='copying':
                row=db.get('audio-entry:'+j['entry'])
                if not row or row.get('transfer')!=j['id'] or row['status']!='ready':
                    raise Review('Unterbrochene Arbeitskopie prüfen')
                j.update(state='ready',reason='Kopie wiedergefunden')
            else:
                advance(db,api,ctx,j)
        except Exception as e:
            retries=db.get('transfer-settings',DEFAULT).get('retries',0)
            if (j['source']=='slskd' and j['state']=='waiting' and not j.get('entry')
                and isinstance(e,(requests.RequestException,RuntimeError,TimeoutError))
                and j.get('tries',0)<retries):
                tries=j.get('tries',0)+1
                j.update(tries=tries,next=time.time()+tries*60,reason='Antwort ausstehend. Stapelstatus erneut prüfen.')
            elif (isinstance(e,(requests.RequestException,RuntimeError,TimeoutError)) and j['source']!='slskd'
                    and not j.get('entry') and j.get('tries',0)<retries):
                tries=j.get('tries',0)+1
                j.update(state='queued',tries=tries,next=time.time()+60*tries,reason='Erneute Prüfung vorgemerkt')
            else:
                j.update(state='review',reason=str(e)[:160] if isinstance(e,Review) else 'Antwort unklar. Auftrag einzeln prüfen.')
        save(db,j)
        if j['state'] in ('ready','review'):
            db.put('transfer-open',[k for k in pending if k!=key])
        return True
    return False


def handle(db,api,ctx,action,p):
    if action.startswith('local_'):
        import discovery25_inclusive
        return discovery25_inclusive.handle(db,api,ctx,action[6:],p)
    if action=='status':
        return show(db)
    if action in ('group_preview','group_confirm'):
        from discovery25_peer import group
        return group(db,ctx,p,action=='group_confirm')
    if action in ('empty_preview','empty_confirm'):
        from discovery25_peer import empty
        return empty(db,api,ctx,p,action=='empty_confirm')
    if action=='settings':
        enabled=p.get('enabled')
        count,seconds,mb=(positive(p[k]) for k in ('count','seconds','mb'))
        folder=text(p['folder'])
        relative('/'+folder,'/')
        if (not isinstance(enabled,list) or not all(k in SOURCES for k in enabled)
                or count>25 or not 300<=seconds<=86400 or mb>1024
                or any(c.startswith('.') for c in folder.split('/'))):
            raise Review('Quellen, Eingang und Übertragungslimits prüfen')
        db.put('transfer-settings',dict(enabled=sorted(set(enabled)),count=count,seconds=seconds,mb=mb,folder=folder,
                                      **extra.validate(db.get('transfer-settings',{})|p,SOURCES)))
        db.put('slskd25Cleanup',0 if db.get('transfer-settings')['auto_empty'] and 'slskd' in enabled else None)
        return show(db)
    if action in ('preview','confirm'):
        return preview(db,ctx,p,action=='confirm')
    if action=='check':
        key=p.get('id')
        if not isinstance(key,str) or not MBID.fullmatch(key):
            raise Review('Ungültiger Auftrag')
        j=db.get('transfer:'+key)
        pending=db.get('transfer-open',[])
        if not j or j['state']!='review' or len(pending)>=25 or key in pending or j.get('entry'):
            raise Review('Nur ungeklärte Aufträge ohne Arbeitskopie erneut prüfen')
        j.update(state='waiting' if j['source']=='slskd' else 'queued',next=0,reason='Nachprüfung vorgemerkt')
        save(db,j)
        db.put('transfer-open',pending+[key])
        return public(j)
    raise Review('Unbekannte Übertragung')
