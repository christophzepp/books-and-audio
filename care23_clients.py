"""Preserve client-owned paths and inspect media manifests without opening media."""
from pathlib import PurePosixPath
import re

from ai22 import _clean
from music_audio import Review,relative,digest
import music_clients
from care23 import muted, caution, RULES


def claimed(db,ctx):
    """Top-level folders used by clients, the current Arr queue, importers or NVMe stage."""
    import music22
    active=set()
    config=db.config
    def add(path,root):
        if not path:
            return False
        try:
            active.add(relative(path,root).parts[0])
            return True
        except Review:
            return False
    count,partial=0,False
    add(config['stage'],config['inbox'])
    for item in db.get('inputs',{}).values():
        add(item.get('folder'),config['inbox'])
    for item in db.get('batch',[]):
        add(item.get('file',{}).get('path'),config['inbox'])
    if config.get('secret') and config.get('url'):
        for row in music22.Lidarr(config,ctx).queue():
            if not add(row.get('outputPath'),config['inbox']):
                partial=True
    else:
        partial=True
    clients=list(db.get('clients',{}).values())
    if not config.get('source') and config.get('sab_secret') and config.get('sab_url'):
        clients.append(dict(kind='sabnzbd',user='',secret=config['sab_secret'],prefix=config['sab_path'],
                            category=config['category'],url=config['sab_url']))
    if len(clients)>8:
        raise Review('Je Prüfung höchstens acht Clientprofile verwenden')
    for client in clients:
        if not ctx['media_allowed']():
            raise Review('Medienfenster geschlossen')
        items=music_clients.inspect(client,ctx)
        count+=len(items)
        if len(items)>=500:
            partial=True
        for item in items:
            if not add(item['path'],client['prefix']):
                partial=True
    return active,count,partial or not clients


def files(session, kind, key):
    if not re.fullmatch('[a-fA-F0-9]{40}',key):
        raise Review('Keine eindeutige Torrent-Kennung')
    if kind=='utorrent':
        # Port of Cleanuparr UTorrentRequestFactory and UTorrentResponseParser.ParseFileList.
        auth=(session.user,session.key)
        login=session.fetch('/gui/token.html',raw=True,auth=auth)
        token=re.search(rb'<div[^>]*id=["\x27]token["\x27][^>]*>([A-Za-z0-9._-]+)</div>',login)
        if not token:
            raise Review('µTorrent-Sitzung nicht verfügbar')
        data=session.fetch('/gui/',params=dict(action='getfiles',hash=key,token=token[1].decode()),auth=auth)
        raw=data.get('files')
        if (not isinstance(raw,list) or len(raw)!=2 or str(raw[0]).casefold()!=key.casefold()
                or not isinstance(raw[1],list) or len(raw[1])>5000):
            raise Review('Unvollständige µTorrent-Dateiliste')
        rows=[]
        for i,file in enumerate(raw[1]):
            if not isinstance(file,list) or len(file)<4:
                raise Review('Datei unvollständig')
            rows.append(dict(index=i,name=file[0],size=file[1],downloaded=file[2],priority=file[3]))
    elif kind=='rtorrent':
        from care23_profiles import rt_files
        rows=rt_files(session,key)
    elif kind=='qbittorrent':
        rows=session.fetch('/api/v2/torrents/files',params={'hash':key})
    elif kind=='transmission':
        request=dict(method='torrent-get',arguments=dict(ids=[key],fields=['hashString','files']))
        result=session.fetch('/transmission/rpc',json=request,auth=(session.user,session.key))
        items=result.get('arguments',{}).get('torrents',[])
        if result.get('result')!='success' or len(items)!=1 or items[0].get('hashString')!=key:
            raise Review('Dateiliste nicht eindeutig')
        rows=items[0]['files']
    elif kind=='deluge':
        request=dict(method='core.get_torrent_status',params=[key,['files']],id=4)
        result=session.fetch('/json',json=request)
        if result.get('id')!=4 or result.get('error'):
            raise Review('Keine aktuelle Dateiliste')
        rows=result['result']['files']
    else:
        raise Review('Keine Dateiliste für diesen Client')
    if not isinstance(rows,list) or len(rows)>5000:
        raise Review('Dateiliste ungültig oder zu groß')
    return rows


def review(db,ctx,p):
    from care23_seeding import _samples
    import cleanup22
    cfg=db.get('clients',{}).get(str(p.get('name')))
    if (not cfg or cfg['kind'] not in music_clients.PEER_CLIENTS or not cfg['category']
            or not ctx['media_allowed']()):
        raise Review('Clientprofil, Kategorie und Medienfenster prüfen')
    rules=db.get('care.rules',RULES)
    options=db.get('cleanup.config',cleanup22.DEFAULT)
    def assess(items,session):
        rows=[]
        for item in items:
            if item.get('category')!=cfg['category']:
                continue
            key=item['id']
            if muted(dict(item,downloadId=key,isPrivate=item.get('private')),rules):
                continue
            ticket=digest([cfg,key,item.get('name'),item.get('path')])
            if p.get('ticket') and ticket==p['ticket']:
                if sum(t['id'].casefold()==key.casefold() for t in items)!=1:
                    raise Review('Mehrdeutige Torrent-Kennung')
                entries=([{'name': item['name']}] if cfg['kind']=='amule' else files(session,cfg['kind'],key))
                findings=[]
                for ent in entries:
                    path=ent.get('name') or ent.get('path')
                    if not isinstance(path,str) or not path:
                        raise Review('Dateiname fehlt')
                    base=PurePosixPath(path.replace(chr(92),'/')).name
                    if cleanup22._matches(base,options['exceptions']):
                        continue
                    reason=None
                    if cleanup22._matches(base,options['patterns']):
                        reason='Dateimuster'
                    elif caution(base,rules):
                        reason='Cleanuparr-Muster'
                    if reason:
                        findings.append(dict(name=_clean(base)[:200],reason=reason))
                return dict(rows=findings[:100],hits=len(findings),count=len(entries))
            status=item['state']
            issue={'metaDL':'Metadaten fehlen','forcedMetaDL':'Metadaten fehlen','stalledDL':'Stillstand',
                   'missingFiles':'Dateien fehlen','error':'Clientfehler','Error':'Clientfehler'}.get(status)
            rows.append(dict(name=_clean(item['name'])[:200],state=status,reason=issue,
                             ticket=ticket))
        if p.get('ticket'):
            raise Review('Auswahl nicht mehr verfügbar')
        return dict(rows=rows[:200],total=len(rows),
                    unresolved=sum(not i['category'] or not i['path'] for i in items)
                    if cfg['kind']=='amule' else 0)
    return _samples(cfg,ctx,assess)
