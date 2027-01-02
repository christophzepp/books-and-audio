"""Incremental, path-bound Arr / Jellyfin comparison. Never edit user data."""
import datetime
import os
import re
import secrets
import xml.etree.ElementTree as ET

from care24_seeker import TYPES,valid_id
from music_audio import Review,digest,norm,stamp
import media63_probe as video
from media63_services import ARR,finding,jelly,jelly_item,once,result,services

LANG={'deu':'de','ger':'de','german':'de','deutsch':'de','eng':'en','english':'en',
      'spa':'es','fre':'fr','fra':'fr','ita':'it'}


def language(s):
    k=norm(s).split('-')[0]
    return LANG.get(k,k)


def tracks(row,kind):
    return {language(s.get('Language')) for s in row.get('MediaStreams',[]) if s.get('Type')==kind}


def nfo(path):
    try:
        with video.read(path.with_suffix('.nfo')) as fd:
            raw=os.read(fd,1048577)
            proof=stamp(os.fstat(fd))
    except FileNotFoundError:
        return None,None
    if len(raw)>1048576 or b'<!' in raw or b'\x00' in raw:
        raise Review('NFO-Format prüfen')
    try:
        root=ET.fromstring(raw.decode('utf-8-sig'))
    except (UnicodeError,ET.ParseError):
        return None,proof
    return root,proof


def master(opts,kind):
    override=opts.get('master_'+kind,'inherit')
    value=os.getenv('BA_VIDEO_MASTER_'+kind.upper(),opts.get('master','arr') if override=='inherit' else override)
    if value not in ('arr','jellyfin','nfo'):
        raise Review('Führenden Katalog prüfen')
    return value


def issue(title,code,reason,ref,extra=None,action='review',proposal='Zuordnung prüfen'):
    key='catalog64.'+digest([code,ref])[:28]
    item=finding(key,title,reason,action,proposal,ref,dict(check=code,**(extra or {})),
                 'read' if action=='review' else 'write')
    if ref.get('kind') in ('episode','movie'):
        item['evidence']['kind']=ref['kind']
    return item


def parent_rows(api,arr):
    return api.call('episode',dict(seriesId=arr['id'],includeEpisodeFile='true')) if api.kind=='episode' else [arr]


def remote(parent,row,kind):
    f=row.get(kind+'File') or {}
    if f.get('path'):
        return f['path']
    if f.get('relativePath'):
        return parent['path'].rstrip('/')+'/'+f['relativePath']


def by_path(rows,opts):
    out={}
    for row in rows:
        try:
            path=video.locate(row.get('Path') or '',opts)
        except Review:
            continue
        out.setdefault(path,[]).append(row)
    return out


def jelly_rows(api,parent,episode,opts):
    if not episode:
        return jelly(api,searchTerm=parent['title'])['Items'],False
    series=api.call('Items',dict(recursive='true',includeItemTypes='Series',fields='Path,ProviderIds',
                                 searchTerm=parent['title'],limit=25))
    folders=[]
    for row in series['Items']:
        try:
            if video.locate(row['Path']+'/x.mkv',opts)==video.locate(parent['path']+'/x.mkv',opts):
                folders.append(row['Id'])
        except (KeyError,Review):
            continue
    if len(folders)!=1:
        return [],False
    # Keep only catalog fields. Large series can have hundreds of episodes.
    items={}
    total=None
    for _ in range(40):
        page=jelly(api,parentId=folders[0],start=len(items),limit=60)
        if total is None:
            total=page['TotalRecordCount']
        if total!=page['TotalRecordCount']:
            return [],False
        for item in page['Items']:
            if item['Id'] in items:
                return [],False
            row={k:item[k] for k in ('Id','Name','Type','Path','ProviderIds','ParentIndexNumber',
                                      'IndexNumber','LockData') if k in item}
            row['MediaStreams']=[dict(Type=s.get('Type'),Language=s.get('Language'))
                                 for s in item.get('MediaStreams') or []]
            items[row['Id']]=row
        if len(items)==total:
            return list(items.values()),True
        if not page['Items'] or len(items)>total:
            break
    return list(items.values()),False


def paths(parent,rows,kind,opts):
    # Keep ambiguous paths out of repair proposals even across scan batches.
    out={}
    for row in rows:
        try:
            path=video.locate(remote(parent,row,kind),opts)
        except Review:
            continue
        out.setdefault(path,[]).append(row['id'])
    return out


def compare(arr,jf,meta,kind):
    ids={k.lower():str(v) for k,v in (jf.get('ProviderIds') or {}).items() if v}
    if jf['Type'].lower()!=kind or not arr.get('title'):
        return 'conflict'
    if meta is not None and meta.tag!=('episodedetails' if kind=='episode' else 'movie'):
        return 'conflict'
    corroborated=False
    for k in ('imdb','tmdb','tvdb'):
        values=[arr.get(k+'Id'),ids.get(k)]
        corroborated |= bool(all(values))
        if meta is not None:
            values.extend(x.text for x in meta.findall('uniqueid') if x.get('type','').lower()==k)
            values.append(meta.findtext(k+'id'))
        if len({str(x) for x in values if x})>1:
            return 'conflict'
    if not corroborated:
        return 'uncertain'
    if meta is None or not meta.findtext('title'):
        return 'nfo'
    if kind=='episode':
        for key,dst,tag in [('seasonNumber','ParentIndexNumber','season'),('episodeNumber','IndexNumber','episode')]:
            if type(arr.get(key)) is not int:
                return 'uncertain'
            if str(arr[key])!=meta.findtext(tag):
                return 'nfo'
            if arr[key]!=jf.get(dst):
                return 'episode'
    if len({norm(s) for s in (arr['title'],jf.get('Name'),meta.findtext('title')) if s})>1:
        return 'title'
    return 'ok'


def inspect(ctx,opts,api,jf,arr,ref,path):
    title=path.name
    lead=master(opts,api.kind)
    video.gate(ctx)
    try:
        with video.read(path):
            pass
    except FileNotFoundError:
        yield issue(title,'absent','Datei oder Einbindung fehlt',ref)
        return
    try:
        meta,proof=nfo(path)
    except (Review,OSError):
        yield issue(title,'nfo','NFO nicht lesbar oder unsicher',ref)
        return
    status=compare(arr,jf,meta,api.kind)
    if status!='ok':
        labels=dict(conflict='Anbieterkennung oder Typ widersprüchlich',uncertain='Keine gemeinsame Anbieterkennung',
                    nfo='NFO fehlt, fehlerhaft oder unvollständig',episode='Staffel oder Folge weicht ab',title='Titel weicht ab')
        action='review'
        if lead=='arr' and status in ('episode','nfo') and not jf.get('LockData'):
            action='refresh'
        yield issue(title,status,labels[status],dict(ref,nfo=digest(proof)),dict(master=lead),action,
                    'NFO nach Arr prüfen und einzelnen Jellyfin-Eintrag aktualisieren' if action=='refresh' else 'Zuordnung prüfen')
        if status in ('conflict','uncertain','episode'):
            return
    if not jf.get('MediaStreams'):
        yield issue(title,'streams','Jellyfin meldet keine Spuren',ref)
        return
    for field,kind,label in [('audio','Audio','Tonspur'),('subtitles','Subtitle','Untertitel')]:
        want=language(opts.get(field,'de'))
        if not want or want in tracks(jf,kind):
            continue
        if field=='subtitles' and api.name in ('sonarr','radarr'):
            yield issue(title,field,label+' fehlen · '+want,dict(ref,language=want),dict(language=want),
                        'bazarr','Untertitel über Bazarr suchen')
        elif field=='audio' and status=='ok' and tracks(jf,kind) and not tracks(jf,kind).intersection({'','und'}):
            yield issue(title,field,label+' fehlt · '+want,dict(ref,language=want),dict(language=want),
                        'replace','Einzelsuche mit dem Sprachprofil des Arr-Dienstes ohne automatischen Import')
        else:
            yield issue(title,field,label+' fehlt oder Sprache unbekannt · '+want,ref,dict(language=want))


def confirmed(previous,ref,row,issues):
    # A missing scan page, a policy change or a new profile never proves a repair.
    if any(x['evidence']['check'] not in ('audio','subtitles') for x in issues):
        return
    for earlier in previous.get(ref['target'],[]):
        old=earlier['details']
        if any(old[k]!=ref[k] for k in ref if k in old):
            continue
        code=earlier['evidence']['check']
        if code in ('audio','subtitles'):
            kind='Audio' if code=='audio' else 'Subtitle'
            lang=old.get('language') or earlier['evidence'].get('language')
            if not lang or lang not in tracks(row,kind):
                continue
        elif code not in ('missing','absent','shared','unindexed','ambiguous','conflict','uncertain',
                          'nfo','episode','title','streams'):
            continue
        yield dict(earlier,state='resolved',reason='Durch aktuellen Katalogabgleich bestätigt')


def scan(db,ctx,opts):
    video.gate(ctx)
    sources=services(db,ctx)
    jf=sources.get('jellyfin')
    apps=[a for name,a in sources.items() if name in ARR]
    if not jf or not apps:
        return [issue('Katalogabgleich','config','Jellyfin und ein Arr-Dienst erforderlich',{})]
    cursor=db.get('catalog64.cursor',{})
    pos=cursor.get('service',0)%len(apps)
    api=apps[pos]
    episode=api.kind=='episode'
    parents=sorted(api.call('series' if episode else 'movie'),key=lambda p:p['id'])
    if not parents:
        db.put('catalog64.cursor',dict(service=pos+1))
        return []
    parent=parents[cursor.get(api.name,0)%len(parents)]
    rows=parent_rows(api,parent)
    videos,complete=jelly_rows(jf,parent,episode,opts)
    library=by_path(videos,opts)
    found=[]
    seen=paths(parent,rows,api.kind,opts)
    numbers=set()
    base=dict(service=api.name,profile=api.signature,jelly=jf.signature,parent=parent['id'])
    limit=max(1,min(100,int(opts.get('limit',20))))
    start=cursor.get('start',0)
    previous={}
    parent_issues={}
    for entry in db.get('problems68.ledger',{}).get('items',{}).values():
        if entry['area']=='catalog' and entry['state'] not in ('resolved','running'):
            item=entry['item']
            old=item.get('details',{})
            if 'target' in old and all(old.get(k)==v for k,v in base.items()):
                previous.setdefault(old['target'],[]).append(item)
            code=item['evidence'].get('check')
            if (code=='config' and not old or code in ('empty','folder','partial') and old==base):
                parent_issues[code]=item
    nonempty=False
    try:
        folder=video.locate(parent['path'].rstrip('/')+'/check.mkv',opts).parent
        with video.read(folder,True) as fd,os.scandir(fd) as entries:
            nonempty=next(entries,None) is not None
            if not nonempty:
                found.append(issue(parent['title'],'empty','Leeres Medienverzeichnis',base))
    except (Review,OSError):
        found.append(issue(parent['title'],'folder','Medienordner oder Einbindung prüfen',base))
    for i,arr in enumerate(rows):
        title=arr.get('title') or parent['title']
        ref=dict(base,target=arr['id'])
        number=(arr.get('seasonNumber'),arr.get('episodeNumber'))
        if episode and number in numbers:
            found.append(issue(title,'duplicate','Doppelte Staffel- und Folgennummer',ref))
        numbers.add(number)
        path=remote(parent,arr,api.kind)
        if not path:
            if (start<=i<start+limit and arr.get('monitored') is True and arr.get('hasFile') is False and
                    (arr.get('airDateUtc') or arr.get('digitalRelease') or '9999')[:10] <
                    datetime.date.today().isoformat()):
                found.append(issue(title,'missing','Überwachte Folge oder Film fehlt',ref))
            continue
        try:
            path=video.locate(path,opts)
        except Review:
            continue
        matches=library.get(path,[])
        if not start<=i<start+limit:
            continue
        if len(seen[path])!=1:
            found.append(issue(path.name,'shared','Mehrere Arr-Einträge je Datei',ref))
            continue
        if not matches:
            if complete or not episode:
                found.append(issue(path.name,'unindexed','Keine eindeutige Jellyfin-Zuordnung gefunden',ref))
            continue
        if len(matches)>1:
            found.append(issue(path.name,'ambiguous','Mehrere Jellyfin-Einträge je Datei',ref))
            continue
        row=matches[0]
        ref.update(item=row['Id'],path=digest(str(path)))
        issues=list(inspect(ctx,opts,api,row,arr,ref,path))
        found.extend(issues)
        found.extend(confirmed(previous,ref,row,issues))
    if complete and start==0:
        for path in sorted(set(library)-set(seen))[:limit]:
            found.append(issue(path.name,'orphan','Jellyfin-Datei ohne Zuordnung in diesem Arr-Katalog',
                               dict(base,path=digest(str(path)))))
    if not videos or episode and not complete:
        found.append(issue(parent['title'],'partial','Jellyfin-Zuordnung fehlt oder ist unvollständig',base))
    # Require positive observations of this exact profile and folder.
    # An empty page, another series or an incomplete request proves nothing.
    for code,item in parent_issues.items():
        valid_catalog=bool(rows and videos and (complete or not episode))
        if (code in ('empty','folder') and nonempty or code in ('config','partial') and valid_catalog):
            found.append(dict(item,state='resolved',reason='Durch aktuelle Katalogprüfung bestätigt'))
    cursor['start']=start+limit if start+limit<len(rows) else 0
    if not cursor['start']:
        cursor[api.name]=(cursor.get(api.name,0)+1)%len(parents)
        cursor['service']=(pos+1)%len(apps)
    db.put('catalog64.cursor',cursor)
    return found


def save_nfo(ctx,opts,path,arr,kind,root,proof):
    video.gate(ctx)
    dest=video.writer(path,opts)
    name=dest.with_suffix('.nfo').name
    if root is None:
        root=ET.Element('episodedetails' if kind=='episode' else 'movie')
        for k in ('tvdb','tmdb','imdb'):
            if arr.get(k+'Id'):
                ET.SubElement(root,'uniqueid',type=k).text=str(arr[k+'Id'])
    for k,v in [('title','title'),('season','seasonNumber'),('episode','episodeNumber')]:
        if v not in arr:
            continue
        if len(root.findall(k))>1:
            raise Review('Mehrdeutige NFO')
        elem=root.find(k)
        if elem is None:
            elem=ET.SubElement(root,k)
        if k!='title' or not elem.text:
            elem.text=str(arr[v])
    raw=ET.tostring(root,encoding='utf-8',xml_declaration=True)
    ET.fromstring(raw)
    with video.read(path) as src,video.read(dest.parent,True) as fd:
        if not video.same(fd,dest.name,stamp(os.fstat(src))):
            raise Review('Schreibpfad prüfen')
        tmp='.ba63-'+secrets.token_hex(16)
        with os.fdopen(os.open(tmp,video.FLAGS,0o644,dir_fd=fd),'wb') as out:
            out.write(raw)
            out.flush()
            os.fsync(out.fileno())
            staged=stamp(os.fstat(out.fileno()))
        video.gate(ctx)
        if not video.same(fd,tmp,staged):
            raise Review('NFO-Arbeitskopie verändert')
        if proof:
            if proof[-1]!=1 or not video.same(fd,name,proof):
                raise Review('NFO geändert oder mehrfach verknüpft')
            os.link(name,tmp+'.bak',src_dir_fd=fd,dst_dir_fd=fd,follow_symlinks=False)
            os.fsync(fd)
            if os.stat(name,dir_fd=fd,follow_symlinks=False).st_ino!=proof[1]:
                raise Review('NFO-Ziel geändert')
            os.replace(tmp,name,src_dir_fd=fd,dst_dir_fd=fd)
        else:
            os.link(tmp,name,src_dir_fd=fd,dst_dir_fd=fd,follow_symlinks=False)
            os.unlink(tmp,dir_fd=fd)
        os.fsync(fd)


def bazarr(api,ref):
    lang=ref['language']
    movie=ref['service']=='radarr'
    route='movies' if movie else 'episodes'
    field='radarrid[]' if movie else 'episodeid[]'
    data=api.call(route,{field:ref['target']})['data']
    if (len(data)!=1 or data[0].get('radarrId' if movie else 'sonarrEpisodeId')!=ref['target'] or
            not movie and data[0].get('sonarrSeriesId')!=ref['parent'] or
            not any(x.get('code2')==lang and not x.get('forced') and not x.get('hi')
                    for x in data[0].get('missing_subtitles',[]))):
        raise Review('Kein eindeutiger Untertitelbedarf in Bazarr')
    params=dict(radarrid=ref['target']) if movie else dict(seriesid=ref['parent'],episodeid=ref['target'])
    api.call(route+'/subtitles',dict(params,language=lang,forced='false',hi='false'),method='PATCH')


def execute(db,ctx,opts,item):
    video.gate(ctx)
    ref=item['details']
    action=item['action']
    if action not in ('bazarr','refresh','replace') or opts.get('allow_'+action) is not True:
        return result('review','Nur manuelle Prüfung oder fehlende Freigabe')
    sources=services(db,ctx)
    api=sources[ref['service']]
    jf=sources['jellyfin']
    if (api.signature!=ref['profile'] or jf.signature!=ref['jelly'] or
            not all(valid_id(ref[k]) for k in ('target','parent'))):
        raise Review('Zuordnung geändert')
    row=jelly_item(jf,ref['item'])
    path=video.locate(row['Path'],opts)
    parent=api.call(('series/' if api.kind=='episode' else 'movie/')+str(ref['parent']))
    rows=parent_rows(api,parent)
    hits=[r for r in rows if r.get('id')==ref['target']]
    if (parent.get('id')!=ref['parent'] or len(hits)!=1 or digest(str(path))!=ref['path'] or
            paths(parent,rows,api.kind,opts).get(path)!=[ref['target']] or row.get('LockData')):
        raise Review('Katalogzuordnung geändert')
    arr=hits[0]
    meta,proof=nfo(path)
    status=compare(arr,row,meta,api.kind)
    key='catalog64.attempt.'+digest([action,ref])
    if status in ('conflict','uncertain'):
        raise Review('Zuordnung unklar')
    if action=='replace':
        if language(opts.get('audio','de'))!=ref['language'] or status!='ok':
            raise Review('Sprachprofil oder Katalog geändert')
        if ref['language'] in tracks(row,'Audio'):
            return result('resolved','Gewünschte Tonspur bestätigt')
        if (not api.write or parent.get('monitored') is not True or arr.get('monitored') is not True
                or api.call('config/downloadclient').get('enableCompletedDownloadHandling') is not False):
            return result('review','Nur überwachte Einzelziele ohne automatischen Arr-Import freigegeben')
        name,field=TYPES[api.kind]
        def request_audio():
            if not valid_id(api.call('command',data={'name':name,field:[ref['target']]})['id']):
                raise Review('Suche nicht bestätigt')
        once(db,key,request_audio)
    elif action=='bazarr':
        if api.name not in ('radarr','sonarr') or language(opts.get('subtitles','de'))!=ref['language']:
            raise Review('Untertitelprofil geändert')
        if ref['language'] in tracks(row,'Subtitle'):
            return result('resolved','Untertitel in Jellyfin bestätigt')
        once(db,key,lambda:bazarr(sources['bazarr'],ref))
    else:
        if status=='ok':
            return result('resolved','NFO und Jellyfin-Zuordnung bestätigt')
        if master(opts,api.kind)!='arr' or status not in ('episode','nfo') or not jf.write or jf.user:
            raise Review('Führenden Katalog und Freigabe prüfen')
        def send():
            if ref['nfo']!=digest(proof):
                raise Review('NFO geändert')
            if status=='nfo':
                save_nfo(ctx,opts,path,arr,api.kind,meta,proof)
            jf.call('Items/'+ref['item']+'/Refresh',dict(metadataRefreshMode='Default',
                    replaceAllMetadata='false',replaceAllImages='false',recursive='false'),method='POST')
        once(db,key,send)
    if db.get(key)['status']!='sent':
        return result('review','Frühere Übertragung nicht bestätigt')
    return dict(result('waiting','Angefordert. Bestätigung durch Jellyfin steht aus.'),performed=True)
