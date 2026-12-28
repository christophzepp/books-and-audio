"""Manual gap fills. Package-only folder fallback and move require separate checks."""
from datetime import datetime
from pathlib import PurePosixPath
import secrets
import time

from third_party.discovery import powarr as engine
from music22 import require_window
from music_audio import Review, digest, relative
from music_care import ARR, _profile, api, profile_scopes, protected, safe, title
from music_lidarr import origin, positive, request
from music_discovery import SAFE, text

KINDS = dict(sonarr='series', radarr='movie', readarr='author')
SUFFIXES = dict(sonarr={'.mkv','.mp4','.avi','.m4v','.ts'}, radarr={'.mkv','.mp4','.avi','.m4v','.ts'},
                readarr={'.epub','.pdf','.mobi','.azw3'})
DENY = ['exe','cmd','com','bat','scr','js','ps1','lnk','msi','sh','vbs','app','dmg','url','iso']


def target(row, name):
    nested = (row.get(name) or {}).get('id')
    direct = row.get(name+'Id')
    if nested and direct and nested!=direct:
        raise Review('Widersprüchliche Zielkennung')
    return positive(nested or direct)


def protected_item(item,cfg):
    # A monitored target may be read or filled if missing, never replaced.
    return protected(dict(item,monitored=False),cfg)


def ref(service,row,revision):
    return digest([service,revision,title(row),[row.get(k) for k in ('id','downloadId','outputPath',
                                                       'movieId','episodeId','seriesId','authorId','bookId')]])


def route(service):
    if service not in KINDS:
        raise Review('Für Musik ist ausschließlich die geprüfte Importwarteschlange zuständig')
    return '/api/'+ARR[service][0]+'/'


def settings(db,ctx):
    revisions = profile_scopes(ctx)
    configured = {}
    for service in KINDS:
        if service not in revisions:
            continue
        entry = db.get('manual23:'+service) or {}
        configured[service] = dict(active=entry.get('scope')==revisions[service],
                                   verify_minutes=entry.get('verify_minutes',60),
                                   root=entry.get('root','') if entry.get('scope')==revisions[service] else '',
                                   revision=digest([entry,revisions[service]]))
    history = [r for r in db.get('manualLog23',[]) if revisions.get(r['service'])==r['scope']]
    return dict(profiles=configured, history=[{k:v for k,v in row.items() if k not in ('scope','ids','download')}
                                              for row in history[:20]])


def allow(db,ctx,p):
    service = p['service']
    route(service)
    current = settings(db,ctx)['profiles'].get(service)
    if not current or p.get('revision')!=current['revision']:
        raise Review('Dienstprofil zuerst laden')
    val = {}
    if p.get('active') is True:
        if p.get('confirm') is not True:
            raise Review('Einzelimporte ausdrücklich erlauben')
        cfg, scope = _profile(ctx,service)
        root = text(p.get('root'),300).rstrip('/')
        relative(root,'/')
        if current['revision']!=digest([db.get('manual23:'+service) or {},scope]):
            raise Review('Profil wurde geändert')
        if root in ('/mnt','/media','/data','/storage','/volume1','/home','/opt','/config','/tmp','/var','/srv'):
            raise Review('Einen eigenen Downloadordner angeben')
        minutes=p.get('verify_minutes',60)
        if type(minutes) is not int or not 5<=minutes<=1440:
            raise Review('Nachprüfzeit zwischen 5 und 1.440 Minuten wählen')
        val = dict(root=root,scope=scope,grant=secrets.token_hex(16),verify_minutes=minutes)
    elif p.get('active') is not False:
        raise Review('Freigabe prüfen')
    db.put('manual23:'+service,val)
    db.put('copyAuto25:'+service,{})
    db.put('manualPreview23',None)
    return settings(db,ctx)


def roots(get,root):
    outputs = []
    for info in get('rootfolder'):
        other = info['path'].rstrip('/')
        relative(other,'/')
        if (PurePosixPath(root).is_relative_to(other) or PurePosixPath(other).is_relative_to(root)):
            raise Review('Download- und Bibliotheksordner überschneiden sich')
        outputs.append(other)
    if not outputs:
        raise Review('Zielbibliothek unbekannt')
    return outputs


def identity(ctx,service,cfg):
    def get(path,**params):
        require_window(ctx)
        return api(cfg,service,route(service)+path,params)
    if get('system/status')['appName'].lower()!=service:
        raise Review('Dienstidentität prüfen')
    return get


def missing_entry(get,service,cfg,parent,ident):
    resource = dict(sonarr='episode',radarr='movie',readarr='book')[service]
    record = get(resource+'/'+str(ident))
    if (record['id']!=ident or protected_item(record,cfg) or record.get('monitored') is not True
            or service!='radarr' and target(record,KINDS[service])!=parent):
        raise Review('Ziel geändert, geschützt oder unbeobachtet')
    if service=='readarr':
        if get('bookfile',bookId=ident)!=[]:
            raise Review('Buchdatei bereits vorhanden oder unbekannt')
    elif (record.get('hasFile') is not False or record.get(resource+'FileId') or record.get(resource+'File')):
        raise Review('Vorhandene Datei wird nicht ersetzt')
    return title(record)


def plan(service,get,cfg,scope,root,entry,edits=None,deny_ext='',*,package31=False):
    from discovery25_rules import suspect
    from discovery25_triage import pages
    queue = pages(get)
    records = queue['records']
    if queue['totalRecords']!=len(records) or len(records)>2000:
        raise Review('Für die Einzelprüfung eine vollständige Warteschlange mit bis zu 2.000 Einträgen laden')
    matches = [r for r in records if ref(service,r,scope)==entry]
    if len(matches)!=1:
        raise Review('Warteschlange erneut laden')
    current = matches[0]
    download = text(current.get('downloadId'),128)
    if not SAFE.fullmatch(download):
        raise Review('Download-ID fehlt oder ist uneindeutig')
    siblings = [x for x in records if x.get('downloadId')==download]
    kind = KINDS[service]
    parent = target(current,kind)
    output = current['outputPath'].rstrip('/')
    relative(output,root)
    for r in siblings:
        if suspect(r,deny_ext):
            raise Review('Verdächtige Dateiendung im Download')
        if (r['outputPath'].rstrip('/')!=output or target(r,kind)!=parent
                or r.get('status')!='completed' or not engine._is_stuck(r) or engine._within_grace(r,5)
                or protected_item(r,cfg) or protected_item(r.get(kind) or {},cfg)):
            raise Review('Nur abgeschlossene, eindeutige und ungeschützte Downloads sind zulässig')
    outputs = roots(get,root)
    container = get(kind+'/'+str(parent))
    if (container['id']!=parent or container.get('monitored') is not True or protected_item(container,cfg)
            or not any(container['path'].startswith(out+'/') for out in outputs)):
        raise Review('Zielbibliothek nicht bestätigt oder unbeobachtet')
    relative(container['path'],'/')
    # Never include seriesId/movieId or scan the known library path in this GET.
    try:
        source = get('manualimport',downloadId=download,filterExistingFiles='true')
    except RuntimeError as err:
        if not package31 or str(err) != 'Dienst meldet HTTP 500':
            raise
        source = []
    if package31 and source == [] and output != root:
        # Powarr BaseIntegration._fetch_manual_import. The only possible
        # fallback is the bound queue folder, never the Arr library.
        source = get('manualimport',folder=output,filterExistingFiles='true')
        if any(f.get('downloadId') != download for f in source):
            raise Review('Ordnerprüfung ohne eindeutige Download-ID')
    if not isinstance(source,list) or not 1<=len(source)<=100 or suspect(dict(files=source),deny_ext):
        raise Review('Kein eindeutiges Paket oder verdächtiges Dateiformat')
    candidates, covered = engine.partition_import_candidates(source)
    if not 1<=len(candidates)<=20 or (service!='sonarr' and len(candidates)!=1
                                     and not (package31 and service=='readarr')):
        raise Review('Keine eindeutige Lücke oder Paket mit zu vielen Dateien')
    ids, files, evidence, display = set(), [], [], []
    if edits is None:
        edits={}
    if (not isinstance(edits,dict) or len(edits)>20 or edits and service!='sonarr'):
        raise Review('Nur Sonarr erlaubt geprüfte Dateikorrekturen')
    from discovery25_auto import find_corroborating_episodes
    override={}
    for item in candidates:
        path = item['path']
        relative(path,root)
        if path!=output:
            relative(path,output)
        if (PurePosixPath(path).suffix.lower() not in SUFFIXES[service] or item.get('rejections') or
                item.get('downloadId') not in ('',None,download) or target(item,kind)!=parent or
                not item.get('quality',{}).get('quality',{}).get('id') or protected_item(item,cfg)):
            raise Review('Ablehnung, Dateityp, Qualität oder Zuordnung prüfen')
        size = positive(item['size'])
        if service=='sonarr':
            episode_ids = item.get('episodeIds') or [x['id'] for x in item.get('episodes',[])]
            nested = [x['id'] for x in item.get('episodes',[])]
            if nested and episode_ids!=nested:
                raise Review('Widersprüchliche Folgenkennungen')
            if not isinstance(episode_ids,list) or not 1<=len(episode_ids)<=5:
                raise Review('Folgenzuordnung fehlt')
            targets = [positive(i) for i in episode_ids]
            allowed = {target(x,'episode') for x in siblings}
            if len(targets)>1 and (not nested or any(find_corroborating_episodes([item],ep) is None for ep in targets)):
                raise Review('Paarfolge ist in Sonarr nicht vollständig bestätigt')
            handle=digest([scope,download,item['path'],item['size'],episode_ids])
            if handle in edits:
                replacement=positive(edits[handle])
                if len(targets)!=1 or replacement not in allowed:
                    raise Review('Nur eine einzelne offene Episode aus diesem Paket wählen')
                targets=[replacement]
                override[path]={'episode_id':replacement}
        elif service=='readarr':
            targets = [target(item,'book')]
            allowed = {target(x,'book') for x in siblings}
        else:
            targets, allowed = [parent], {parent}
        if (len(set(targets))!=len(targets) or not set(targets)<=allowed or ids.intersection(targets)
                or len(ids)+len(targets)>30):
            raise Review('Nicht alle Ziele sind im Paket offen und eindeutig')
        names = [missing_entry(get,service,cfg,parent,i) for i in targets]
        ids.update(targets)
        display.append(dict(file=safe(PurePosixPath(path).name),targets=names,size=size,ids=targets))
        if service=='sonarr' and len(targets)==1:
            display[-1].update(handle=handle,allowed=sorted(allowed))
        evidence.append((path,size))
        if service=='readarr':
            row = dict(path=path,authorId=parent,bookId=targets[0],quality=item['quality'],downloadId=download)
            if item.get('foreignEditionId'):
                row['foreignEditionId'] = item['foreignEditionId']
            files.append(row)
    if service=='sonarr':
        if len(override)!=len(edits):
            raise Review('Freigegebene Dateizuordnung hat sich geändert')
        files = engine.build_sonarr_files(candidates,parent,download,override)
    if service=='radarr':
        files = engine.build_radarr_files(candidates,parent,download)
    if len(files)!=len(candidates) or len({f['path'] for f in files})!=len(files):
        raise Review('Doppelte Datei oder unvollständiges Paket')
    command = dict(name='ManualImport',files=files,importMode='copy',replaceExistingFiles=False)
    summary = dict(title=title(current),parent=title(container),files=display,covered=len(covered))
    proof = digest([scope,root,command,evidence,summary])
    unique = digest([cfg['url'],service,download])
    return command,summary,proof,unique,sorted(ids),download


def log(db,item):
    records = [item]+[r for r in db.get('manualLog23',[]) if r['key']!=item['key']]
    db.put('manualLog23',records[:100])


def dispatch(db,ctx,p,send,*,inspect_only=False,direct=None,package31=False,move31=False):
    service = p['service']
    route(service)
    cfg, scope = _profile(ctx,service)
    entry = db.get('manual23:'+service) or {}
    if entry.get('scope')!=scope:
        raise Review('Kopierimporte für dieses Dienstprofil nicht freigegeben')
    current = p['entry']
    get = identity(ctx,service,cfg)
    from discovery25_rules import get as policy
    body,summary,proof,key,ids,download = plan(service,get,cfg,scope,entry['root'],current,p.get('edits'),
                                             policy(db,service,scope)['deny_ext'], package31=package31)
    if move31:
        from arr31 import movement
        evidence = movement(db, ctx, get, service, scope, current, download, body, summary)
        body['importMode'] = 'move'
        proof = digest([proof, 'move', evidence])
    if db.get('manualSent23:'+key):
        raise Review('Paket bereits eingereicht. Verlauf prüfen.')
    if profile_scopes(ctx).get(service)!=scope:
        raise Review('Dienstprofil wurde geändert')
    if not send:
        if inspect_only:
            return dict(summary,key=proof)
        token = secrets.token_hex(16)
        db.put('manualPreview23',dict(at=time.time(),proof=proof,key=token,entry=current,receipt=key))
        return dict(summary,key=token)
    saved = db.get('manualPreview23') or {}
    if direct is not None:
        if p.get('confirm') is not True or p.get('key')!=proof or direct()['plan']!=proof:
            raise Review('Datei oder Ziel geändert. Bitte den Vorschlag erneut prüfen.')
    elif (p.get('confirm') is not True or not saved or saved['key']!=p.get('key')
            or saved['entry']!=current or not 0<=time.time()-saved['at']<=300 or saved['proof']!=proof):
        raise Review('Datei oder Ziel geändert. Vorschau erneut prüfen.')
    if any(c.get('status') not in ('completed','failed','aborted','cancelled') for c in get('command')):
        raise Review('Dienst führt bereits einen Auftrag aus')
    require_window(ctx)
    if profile_scopes(ctx).get(service)!=scope:
        raise Review('Profil vor Übermittlung geändert')
    stamp = int(time.time())
    item = dict(stamp=stamp,service=service,scope=scope,key=key,ids=ids,download=digest(download),entry=current,
                status='Unbestätigt',title=summary['title'])
    if package31:
        item.update(mode=body['importMode'],covered=summary['covered'],partial=bool(summary['covered']))
    if direct is not None:
        direct()
    else:
        db.put('manualPreview23',None)
    db.put('manualSent23:'+key,stamp)
    db.put('manualVerifyDue25',min(stamp+60,db.get('manualVerifyDue25') or stamp+60))
    log(db,item)
    try:
        result = request(origin(cfg['url'])+route(service)+'command',{}, {'X-Api-Key':cfg['key']},data=body)
        if result.get('name')=='ManualImport' and result.get('status') in ('queued','started','completed'):
            item.update(command=positive(result['id']),status='Eingereicht')
            log(db,item)
    except (OSError,ValueError,TypeError,AttributeError,RuntimeError,KeyError):
        pass
    return settings(db,ctx)


def verify_due(db,ctx,now):
    """Powarr import_matcher._verify_resolved, with an independent destination check."""
    due=db.get('manualVerifyDue25')
    if not due or due>now or not ctx['media_allowed']():return False
    active={j['receipt'] for j in db.get('copyQueue25',[]) if j['status'] in ('Wartet','Prüfe Ergebnis')}
    scopes=profile_scopes(ctx)
    pending=[r for r in db.get('manualLog23',[]) if r['key'] not in active
             and r['status'] in ('Unbestätigt','Eingereicht') and scopes.get(r['service'])==r['scope']]
    if not pending:
        db.put('manualVerifyDue25',None)
        return False
    row=min(pending,key=lambda r:r.get('last_check',r['stamp']))
    db.put('manualVerifyDue25',now+60)
    try:
        verify(db,ctx,{'key':row['key']})
    except (ValueError,TypeError,KeyError,AttributeError,OSError,RuntimeError,IndexError):
        row['last_check']=now
        minutes=db.get('manual23:'+row['service'],{}).get('verify_minutes',60)
        if now>=row['stamp']+minutes*60:
            row['status']='Prüfung nötig'
            from discovery24_queue import STORE
            cases=db.get(STORE+row['service'],{})
            for case in cases.values():
                if (case['scope']==row['scope'] and case.get('entry')==row.get('entry') and
                    case.get('download')==row['download'] and case.get('status') in ('suggested','orphan_pending')):
                    case.update(status='resolve_failed',resolved=int(now),verified=False)
            db.put(STORE+row['service'],cases)
        log(db,row)
    return True


def verify(db,ctx,p):
    row = next((r for r in db.get('manualLog23',[]) if r['key']==p['key']),None)
    if not row:
        raise Review('Auftrag nicht bekannt')
    service = row['service']
    cfg, scope = _profile(ctx,service)
    if row['scope']!=scope:
        raise Review('Dienstprofil geändert')
    get = identity(ctx,service,cfg)
    if row.get('command'):
        status = get('command/'+str(row['command']))
        if status.get('id')!=row['command'] or status.get('name')!='ManualImport':
            raise Review('Auftrag wurde nicht bestätigt')
        if status['status']!='completed':
            raise Review('Auftrag noch offen oder fehlgeschlagen. Verlauf im Dienst prüfen.')
    resource = dict(radarr='movie',sonarr='episode',readarr='book')[service]
    confirmed = set()
    for page in range(1,11):
        raw = get('history',page=page,pageSize=200,sortKey='date',sortDirection='descending')
        for event in raw['records'][:200]:
            if (event.get('eventType') not in ('downloadFolderImported','bookFileImported','episodeFileImported','movieFileImported')
                    or digest(event.get('downloadId'))!=row['download']
                    or datetime.fromisoformat(event['date'].replace('Z','+00:00')).timestamp()<row['stamp']):
                continue
            ident = event.get(resource+'Id')
            if type(ident) is int and ident in row['ids']:
                confirmed.add(ident)
        if len(raw['records'])<200 or page*200>=raw.get('totalRecords',200) or confirmed==set(row['ids']):break
    if confirmed!=set(row['ids']):
        raise Review('Erfolgsbeleg im aktuellen Verlauf fehlt')
    for ident in row['ids']:
        if service=='readarr':
            if not any(r.get('bookId')==ident for r in get('bookfile',bookId=ident)):
                raise Review('Buchdatei noch nicht bestätigt')
        else:
            media=get(resource+'/'+str(ident))
            if media['id']!=ident or media.get('hasFile') is not True:
                raise Review('Zieldatei noch nicht bestätigt')
    if profile_scopes(ctx).get(service)!=scope:
        raise Review('Profil während der Überprüfung geändert')
    row['status']='Bestätigt'
    if row.get('entry'):
        import activity25
        activity25.confirm(db,service,row['scope'],row['entry'],row['download'],bool(db.get('assessments25:'+row['key'])))
    log(db,row)
    from discovery25_auto import reference
    reference(db,ctx,row)
    return settings(db,ctx)


def handle(db,ctx,action,p):
    if action=='settings':
        return settings(db,ctx)
    if action=='allow':
        return allow(db,ctx,p)
    if action in ('preview','copy'):
        return dispatch(db,ctx,p,action=='copy')
    if action=='verify':
        return verify(db,ctx,p)
    raise Review('Unbekannte Aktion für den Einzelimport')
