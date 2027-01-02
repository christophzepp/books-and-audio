"""Private service adapters for video checks, with explicit per-profile grants."""
import hashlib
import os
from pathlib import Path
import re
import time

import music_care
from care24_rules import APPS
from care24_seeker import valid_id
from music_audio import Review, digest
from music_lidarr import origin,request
from media63_probe import gate,locate

ARR=('sonarr','radarr','whisparr2','whisparr3')
SERVICES=ARR+('jellyfin','bazarr')


class Service:
    def __init__(self,ctx,name,url,key,write=False,destructive=False,user=''):
        self.name,self.ctx,self.url=name,ctx,origin(url)
        self.write,self.destructive=write is True,destructive is True
        self.user=user
        self.signature=digest([name,self.url,user,key])
        self.kind=APPS[name][1] if name in ARR else name
        self.headers=music_care.jellyfin_headers(key) if name=='jellyfin' else {'X-Api-Key':key}

    def call(self,route,params=None,data=None,method=None):
        gate(self.ctx)
        if (method or data is not None) and not self.write or method=='DELETE' and not self.destructive:
            raise Review('Dienstprofil ohne entsprechende Schreibrechte')
        if self.name=='jellyfin' and self.user:
            if route!='Items' or method or data is not None:
                raise Review('Jellyfin-Nutzerprofil ist nur für Katalogabfragen freigegeben')
            params=dict(params or {},userId=self.user)
        prefix='/' if self.name=='jellyfin' else '/api/' if self.name=='bazarr' else '/api/v3/'
        return request(self.url+prefix+route,params or {},self.headers,data,method,read_timeout=5)


def services(db,ctx):
    gate(ctx)
    result={}
    for name in SERVICES:
        prefix='BA_VIDEO_'+name.upper()
        url=os.getenv(prefix+'_URL')
        if url:
            key=Path(os.environ[prefix+'_KEY_FILE']).read_text().strip()
            result[name]=Service(ctx,name,url,key,True,True)
    cfg=db.get('arr23.config',{})
    if cfg.get('enabled'):
        import arr23
        resolved=arr23._resolve(ctx,cfg)
        for name,profiles in resolved['services'].items():
            if name not in SERVICES+('whisparr',) or name in result:
                continue
            if name=='whisparr':
                name='whisparr2'
            if isinstance(profiles,list):
                if len(profiles)!=1:
                    continue
                profiles=profiles[0]
            rights=profiles.get('permissions',{})
            if name=='jellyfin' and not profiles.get('default_user') and not profiles.get('allow_other_users'):
                continue
            if profiles.get('api_key'):
                result.setdefault(name,Service(ctx,name,profiles['url'],profiles['api_key'],
                    rights.get('safe_write') and (name!='jellyfin' or profiles.get('allow_metadata_repair')),
                    rights.get('destructive'),
                    profiles.get('default_user') if not profiles.get('allow_other_users') else ''))
    if 'jellyfin' not in result and os.getenv('SERIES_JELLYFIN_ORIGIN') and os.getenv('SERIES_JELLYFIN_USER_ID'):
        key=Path(os.environ['SERIES_JELLYFIN_KEY_FILE']).read_text().strip()
        result['jellyfin']=Service(ctx,'jellyfin',os.environ['SERIES_JELLYFIN_ORIGIN'],key,
                                   user=os.environ['SERIES_JELLYFIN_USER_ID'])
    if ctx.get('root') and ctx.get('unseal'):
        import pgmodules31
        if pgmodules31.present(Path(ctx['root'])/'music.sqlite'):
            import music22
            with music22.database(ctx,write=False) as music:
                configs=music.get('care24.profiles',{}).values()
            for name in ARR:
                matches=[c for c in configs if c.get('enabled') and c['service']==name]
                if name not in result and len(matches)==1:
                    p=matches[0]
                    result[name]=Service(ctx,name,p['url'],ctx['unseal'](p['secret']))
        if pgmodules31.present(Path(ctx['root'])/'care22.sqlite'):
            for name in music_care.profile_names(ctx):
                if name in SERVICES and name not in result:
                    p,_=music_care._profile(ctx,name)
                    if not any(p.get(k) for k in ('users','tags','scope')):
                        result[name]=Service(ctx,name,p['url'],p['key'])
    return result


def finding(key,title,reason,action,proposal,details,evidence,risk='read',duration='Sekunden'):
    return dict(key=key,title=music_care.safe(title),reason=reason,action=action,proposal=proposal,
                details=details,evidence=evidence,risk=risk,cost='lokal',duration=duration)


def result(state,message):
    return dict(state=state,message=message)


def identity(path):
    return hashlib.sha256(path.encode()).hexdigest()[:24]


def jelly(api,start=0,limit=50,**params):
    params=dict(recursive='true',includeItemTypes='Episode,Movie',startIndex=start,limit=limit,
        fields='Path,ProviderIds,MediaStreams',sortBy='SortName',sortOrder='Ascending',**params)
    reply=api.call('Items',params)
    if not isinstance(reply['Items'],list) or len(reply['Items'])>limit:
        raise Review('Ungültige Katalogantwort')
    return reply


def exact(api,path,opts):
    """Match the server's own root and full file path. Reject multi-episode files."""
    episode=api.kind=='episode'
    parents=api.call('series' if episode else 'movie')
    matches=[]
    for parent in parents:
        try:
            root=locate(parent['path'].rstrip('/')+'/check.mkv',opts).parent
        except Review:
            continue
        if root in path.parents:
            matches.append(parent)
    if len(matches)!=1 or not valid_id(matches[0]['id']):
        return
    parent=matches[0]
    rows=api.call('episode',dict(seriesId=parent['id'],includeEpisodeFile='true')) if episode else matches
    hits=[]
    for row in rows:
        f=row.get(api.kind+'File') or {}
        if not valid_id(f.get('id')) or not valid_id(row.get('id')):
            continue
        remote=f.get('path') or parent['path'].rstrip('/')+'/'+(f.get('relativePath') or '')
        if locate(remote,opts)==path:
            hits.append(dict(target=row['id'],file=f['id'],parent=parent['id'],remote=remote,
                             duration=(row.get('runtime') or parent.get('runtime') or 0)*60,
                             scene=f.get('sceneName') or '',profile=api.signature,
                             monitored=parent.get('monitored') is True and row.get('monitored') is True))
    if len(hits)==1:
        return hits[0]


def once(db,key,action):
    """Commit a durable attempt before issuing a non-idempotent request."""
    with db.transaction() as con:
        if db.get(key,None,con):
            return False
        db.put(key,dict(at=int(time.time()),status='pending'),con)
    action()
    db.put(key,dict(at=int(time.time()),status='sent'))
    return True


def jelly_item(api,item_id):
    if not re.fullmatch('[a-fA-F0-9]{32}',item_id):
        raise Review('Ungültige Jellyfin-Kennung')
    hits=jelly(api,ids=item_id)['Items']
    if len(hits)!=1 or hits[0]['Id']!=item_id:
        raise Review('Jellyfin-Zuordnung geändert')
    return hits[0]
