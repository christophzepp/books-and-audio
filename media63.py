"""Beta 63 targeted log → proof → repair / exact Arr replacement → verification."""
import json
import os
from pathlib import Path
import re
import time

from care23_arr import _queue
from care24_seeker import TYPES,valid_id
from music_audio import Review,digest,stamp
import media63_probe as video
from media63_services import ARR,exact,finding,identity,jelly,jelly_item,once,result,services

REASONS={'ok':'Bild und Ton vollständig geprüft','zero':'Datei hat 0 Byte','container':'Container nicht lesbar',
         'cut':'Dateiende vorzeitig erreicht','short':'Laufzeit ungewöhnlich kurz','decode':'Dekodierfehler',
         'index':'Containerindex oder Zeitstempel fehlerhaft'}
CONFIRMED=('container','cut','decode','zero')


def suspects(db,ctx,opts):
    pending=db.get('video63.suspects',{})
    for path in json.loads(os.getenv('BA_VIDEO_SUSPECTS63','[]')):
        pending.setdefault(identity(path),dict(path=path,name=Path(path).name,at=0))
    for row in db.get('media62',{}).get('files',[]):
        if Path(row['name']).suffix.lower() not in video.FORMATS:
            continue
        key=row['key']
        pending[key]=dict(pending.get(key,{}),name=row['name'],at=row['at'])
    missing=[k for k,v in pending.items() if not v.get('path')]
    if missing:
        api=services(db,ctx).get('jellyfin')
        if api:
            # Search only a few titles per pass. The name is never a path proof.
            for key in sorted(missing,key=lambda k:pending[k].get('tried',0))[:2]:
                v=pending[key]
                v['tried']=int(time.time())
                title=re.split(r'(?i)\s+-\s+|\bS\d+E\d+|\(\d{4}\)',Path(v['name']).stem)[0].strip()
                if not title:
                    continue
                rows=jelly(api,searchTerm=title)['Items']
                ids=jelly_series(api,title) if re.search(r'(?i)S\d+E\d+',v['name']) else []
                for ident in ids[:1]:
                    rows.extend(jelly(api,parentId=ident,limit=200)['Items'])
                for row in rows:
                    remote=row.get('Path') or ''
                    if identity(remote) in pending:
                        pending[identity(remote)].update(path=remote,item=row.get('Id'))
    pending=dict(sorted(pending.items(),key=lambda x:-x[1]['at'])[:200])
    db.put('video63.suspects',pending)
    return pending


def jelly_series(api,title):
    items=api.call('Items',dict(recursive='true',includeItemTypes='Series',searchTerm=title,limit=2))['Items']
    return [s['Id'] for s in items if re.fullmatch('[a-fA-F0-9]{32}',s['Id'])]


def scan(db,ctx,opts):
    video.gate(ctx)
    rows=[]
    for key,v in suspects(db,ctx,opts).items():
        proof=db.get('video63.'+key,{})
        details=dict(ref=key)
        action,risk,reason,proposal='probe','read','Jellyfin meldet einen Dateifehler','FFprobe, SHA-256 und vollständige Dekodierung'
        evidence={}
        state='open'
        if not v.get('path'):
            action,proposal='review','Pfad anhand des Protokollschlüssels zuordnen'
        elif proof and proof['at']>=v['at']:
            status=proof['status']
            reason=REASONS[status]
            details['proof']=digest(proof)
            evidence=dict(bytes=proof['size'],sha256=proof['sha'],seconds=round(proof['decoded'],2),
                          streams=len(proof['streams']),repeat=proof.get('repeat',False))
            evidence.update(check=status, duration_seconds=round(proof.get('duration',0),2),
                            audio_tracks=[f'{s[1]}:{s[6]}:{s[4]}' for s in proof['streams']
                                          if len(s)>6 and s[0]=='audio'][:12])
            if status=='ok':
                state='resolved'
                proposal='Keine weiteren Schritte'
            elif status=='index':
                action,risk,proposal='remux','replace','Container verlustfrei erneuern und prüfen'
            elif status=='short':
                action,proposal='review','Laufzeit und erwartetes Dateiende vergleichen'
            elif status in CONFIRMED:
                action,risk,proposal='replace','replace','Einzelveröffentlichung sperren und geprüften Ersatz übernehmen'
            if status!='ok' and time.time()-proof['at']>86400:
                action,risk,proposal='probe','read','Aktuellen Dateizustand prüfen'
        item=finding('video63.'+key,v['name'],reason,action,proposal,details,evidence,risk,'je nach Laufzeit')
        if state=='resolved':
            item['state']=state
        rows.append(item)
    return rows


def remember(db,key,proof):
    if proof['status'] in CONFIRMED and proof['size']:
        bad='video63.bad.'+proof['sha']
        proof['repeat']=bool(db.get(bad))
        db.put(bad,True)
    db.put('video63.'+key,dict(proof,at=int(time.time())))


def queue(api,target):
    rows=list(_queue(lambda route,**p:api.call(route,p)))
    hits=[r for r in rows if r.get(api.kind+'Id')==target]
    if not hits:
        return
    row=hits[0]
    download=row.get('downloadId')
    if (len(hits)!=1 or not download or sum(r.get('downloadId')==download for r in rows)!=1 or
            not valid_id(row.get('id')) or row.get('episodeIds',[target])!=[target]):
        raise Review('Mehrfachauftrag oder unklare Veröffentlichung')
    return row


def block(api,db,target,row,path,opts):
    download=row['downloadId']
    history=api.call('history',dict(downloadId=download,eventType=1,page=1,pageSize=10))
    if history['totalRecords']!=1 or len(history['records'])!=1:
        raise Review('Kein eindeutiger Abrufbeleg')
    grab=history['records'][0]
    if (grab.get('eventType')!='grabbed' or grab.get('downloadId')!=download or
            grab.get(api.kind+'Id')!=target or queue(api,target)!=row or
            candidate(api,row,target,opts)!=path):
        raise Review('Abrufbeleg oder Warteschlange geändert')
    def send():
        api.call('queue/'+str(row['id']),dict(blocklist='true',skipRedownload='true',
                 removeFromClient='false',changeCategory='false'),method='DELETE')
    if not once(db,'video63.block.'+digest([api.signature,download]),send):
        return result('review','Frühere Sperre prüfen')
    return result('waiting','Sperre angefordert. Original und Download bleiben erhalten.')


def candidate(api,row,target,opts):
    files=api.call('manualimport',dict(downloadId=row['downloadId'],filterExistingFiles='true'))
    if len(files)!=1 or files[0].get('downloadId')!=row['downloadId']:
        raise Review('Kein eindeutiger Einzelimport')
    f=files[0]
    ids=([f.get('movieId') or (f.get('movie') or {}).get('id')] if api.kind=='movie'
         else f.get('episodeIds') or [e.get('id') for e in f.get('episodes',[])])
    if ids!=[target] or f.get('rejections') or not f.get('quality'):
        raise Review('Import nicht eindeutig freigegeben')
    path=f['path']
    if path!=row.get('outputPath') and not path.startswith(row['outputPath'].rstrip('/')+'/'):
        raise Review('Datei außerhalb des Auftrags')
    return video.locate(path,opts)


def replace(db,ctx,opts,path,before):
    video.writer(path,opts)
    matches=[]
    for api in services(db,ctx).values():
        if api.name in ARR:
            binding=exact(api,path,opts)
            if binding:
                matches.append((api,binding))
    if len(matches)!=1:
        raise Review('Kein eindeutiges Arr-Profil')
    api,bind=matches[0]
    target=bind['target']
    if not api.destructive or not api.write or not bind['monitored']:
        raise Review('Arr-Freigabe oder Überwachung fehlt')
    info=api.call('system/status')
    if (info['appName'].lower()!=api.name.rstrip('23') or
            api.name.startswith('whisparr') and info['version'].split('.')[0]!=api.name[-1]):
        raise Review('Arr-Version prüfen')
    if api.call('config/downloadclient').get('enableCompletedDownloadHandling') is not False:
        raise Review('Ersatz erfordert getrennte Warteschlange ohne automatischen Import')
    row=queue(api,target)
    key='video63.search.'+digest([bind,before['sha']])
    if not row:
        if not db.get(key):
            name,field=TYPES[api.kind]
            def search():
                if not valid_id(api.call('command',data={'name':name,field:[target]})['id']):
                    raise Review('Suchauftrag unbestätigt')
            once(db,key,search)
        if db.get(key)['status']!='sent':
            return result('review','Status des früheren Suchauftrags prüfen')
        return result('waiting','Einzelsuche angefordert. Ersatz noch offen.')
    if row.get('status')!='completed':
        return result('waiting','Download noch nicht abgeschlossen')
    src=candidate(api,row,target,opts)
    if src==path or src.suffix.lower()!=path.suffix.lower():
        raise Review('Kein unabhängiger, formatgleicher Ersatz')
    with video.read(src) as fd:
        proof=video.check(ctx,fd,src.suffix.lower(),bind['duration'])
    if proof['status'] in CONFIRMED or db.get('video63.bad.'+proof['sha']):
        if proof['size']:
            db.put('video63.bad.'+proof['sha'],True)
        with video.read(src) as fd:
            if stamp(os.fstat(fd))!=proof['stamp']:
                raise Review('Download geändert')
        reply=block(api,db,target,row,src,opts)
        if reply['state']=='waiting':
            db.put(key,None)
        return reply
    if (proof['status']!='ok' or not bind['duration'] or not any(s[0]=='audio' for s in proof['streams'])
            or abs(proof['decoded']-bind['duration'])>max(90,bind['duration']*.1)
            or exact(api,path,opts)!=bind or queue(api,target)!=row or candidate(api,row,target,opts)!=src):
        raise Review('Ersatz unvollständig oder Zuordnung geändert')
    return install(db,ctx,opts,path,before,src,proof)


def playback(api,item,path,opts):
    row=jelly_item(api,item)
    if video.locate(row['Path'],opts)!=path:
        raise Review('Jellyfin-Pfad geändert')
    data=row.get('UserData') or {}
    return {k:data[k] for k in ('PlaybackPositionTicks','Played','PlayCount') if k in data}


def install(db,ctx,opts,path,before,*args):
    # Keep path, item and user state intact. Never overwrite more recent playback.
    items=[v['item'] for v in db.get('video63.suspects',{}).values()
           if v.get('item') and v.get('path') and Path(v['path']).name==path.name]
    api=services(db,ctx).get('jellyfin') if items else None
    if api and len(items)!=1:
        raise Review('Mehrere Jellyfin-Einträge prüfen')
    snapshot=playback(api,items[0],path,opts) if api else {}
    if snapshot:
        db.put('video63.progress.'+before['sha'],dict(item=items[0],data=snapshot))
    receipt=video.swap(ctx,opts,path,before,*args)
    db.put('video63.receipt.'+before['sha'],receipt)
    if api and playback(api,items[0],path,opts)!=snapshot:
        return result('review','Datei ersetzt. Geänderten Wiedergabestand prüfen.')
    return result('resolved','Arbeitskopie vollständig geprüft. Original und Begleitdateien gesichert.')


def execute(db,ctx,opts,item):
    video.gate(ctx)
    key=item['details']['ref']
    v=db.get('video63.suspects',{}).get(key,{})
    if not v.get('path') or identity(v['path'])!=key:
        return result('review','Exakte Pfadzuordnung fehlt')
    path=video.locate(v['path'],opts)
    action=item['action']
    before=db.get('video63.'+key)
    try:
        with video.read(path):
            pass
    except OSError:
        return result('waiting','Einbindung, Dateityp oder Zugriff prüfen')
    with video.read(path) as fd:
        if action=='probe' or not before or stamp(os.fstat(fd))!=before['stamp']:
            try:
                proof=video.check(ctx,fd,path.suffix.lower())
            except Review:
                return result('waiting','Datei noch nicht stabil oder Decoderprüfung unvollständig')
            remember(db,key,proof)
            if proof['status']=='ok':
                return result('resolved',REASONS['ok'])
            return result('waiting',REASONS[proof['status']])
        if item['details'].get('proof')!=digest(before) or video.checksum(ctx,fd)!=before['sha']:
            return result('review','Dateinachweis geändert')
    if action in ('remux','replace') and opts.get('allow_'+action) is True:
        try:
            video.writer(path,opts)
        except Review:
            return result('review','Schreibpfad für das geprüfte Video fehlt')
    if action=='remux' and opts.get('allow_remux') is True and before['status']=='index':
        reply=install(db,ctx,opts,path,before)
    elif action=='replace' and opts.get('allow_replace') is True and before['status'] in CONFIRMED:
        reply=replace(db,ctx,opts,path,before)
    else:
        return result('review','Freigabe fehlt oder Dateischaden nicht bestätigt')
    if reply['state']=='resolved':
        receipt=db.get('video63.receipt.'+before['sha'])
        with video.read(path) as fd:
            if video.checksum(ctx,fd)!=receipt['sha']:
                return result('review','Ziel nach Austausch geändert')
            remember(db,key,dict(receipt['proof'],stamp=stamp(os.fstat(fd)),size=os.fstat(fd).st_size,
                                 status='ok',sha=receipt['sha']))
            reply.update(performed=True,evidence=dict(check="ok",bytes=os.fstat(fd).st_size,
                         seconds=round(receipt["proof"]["decoded"],2),streams=len(receipt["proof"]["streams"])))
    return reply
