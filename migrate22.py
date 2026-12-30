"""Build a local Beta 22 Compose candidate. No pull, stop, start or state mutation."""
import argparse
import base64
import copy
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3
import stat
import subprocess
import sys

import yaml
from cryptography.fernet import Fernet

IMAGE = 'ghcr.io/christophzepp/books-and-audio:0.1.0-beta.51'
CANDIDATE, RECORD = 'compose.beta22.yaml', 'rollback.json'
MEDIA = {'/audio-dramas','/audiobooks','/ebooks','/podcasts','/music-library','/music-downloads','/series-intake'}
SENSITIVE = re.compile(r'(?i)passwd|password|token|secret|api_?key|authorization|access_?key|credential|private_?key|(?:^|_)key(?:_|$)')
REF = re.compile(r'\$\{[A-Za-z_][A-Za-z0-9_]*(?:(?::-|-)|:\?[^{}]*)?\}|\$[A-Za-z_][A-Za-z0-9_]*')
NO_LEAK = 'Direkte Zugangsdaten vor der Migration auslagern. Nur Dateipfade oder Compose-Verweise verwenden.'


class Refuse(ValueError):
    pass


class QuietParser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, 'Ungültige Parameter. Syntax mit --help prüfen.\n')


class Loader(yaml.SafeLoader):
    def construct_mapping(self,node,deep=False):
        names=set()
        for key,_ in node.value:
            if key.value in names:
                raise Refuse('Doppelter YAML-Schlüssel.')
            names.add(key.value)
        return super().construct_mapping(node,deep=deep)


def read(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size>1048576:
        raise Refuse('Ungültige Eingabedatei.')
    return path.read_bytes()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def load(data):
    try:
        model=yaml.load(data, Loader=Loader)
        if not isinstance(model,dict) or not isinstance(model.get('services'),dict):
            raise Refuse('Compose-Dienste fehlen.')
        seen=0
        def visit(item,depth):
            nonlocal seen
            seen+=1
            if depth>40 or seen>50000:
                raise Refuse('Compose-Datei zu komplex.')
            if isinstance(item,dict):
                for key,value in item.items():
                    if not isinstance(key,str):
                        raise Refuse('Ungültiger Schlüssel.')
                    visit(value,depth+1)
            elif isinstance(item,list):
                for value in item:
                    visit(value,depth+1)
        visit(model,0)
        return model
    except Refuse:
        raise
    except Exception:
        raise Refuse('YAML ungültig. Keine Eingabedaten ausgegeben.') from None


def environment(raw):
    if raw is None:
        return {}
    if isinstance(raw,dict):
        return dict(raw)
    if not isinstance(raw,list):
        raise Refuse('Ungültige Umgebungsvariablen.')
    result={}
    for entry in raw:
        k,sep,v=entry.partition('=')
        if not k or k in result:
            raise Refuse('Doppelte Umgebungsvariable.')
        result[k]=v if sep else None
    return result


def secret_guard(obj):
    if isinstance(obj,dict):
        for key,val in obj.items():
            if key.lower() in ('environment','labels'):
                for name,v in environment(val).items():
                    if SENSITIVE.search(name) and v and not REF.fullmatch(str(v)):
                        if not (name.endswith('_FILE') and (str(v).startswith('/') or
                                re.fullmatch(r'\$\{[A-Z_0-9]+(?::-|-)/[A-Za-z0-9/_.-]+\}',str(v)))):
                            raise Refuse(NO_LEAK)
            elif key.lower() in ('content','password','token','authorization','api_key') and val and not REF.fullmatch(str(val)):
                raise Refuse(NO_LEAK)
            secret_guard(val)
    elif isinstance(obj,list):
        for v in obj:
            secret_guard(v)
    elif isinstance(obj,str):
        if re.search(r'(?i)://[^/ \n]*@|[?&](?:key|token|api_?key)=|bearer\s+|-----BEGIN [\w ]*PRIVATE KEY|'
                     r'--(?:api[-_]?key|token|password|secret)(?:=|\s|$)|/api/webhooks/|hooks\.slack\.com/',obj):
            raise Refuse(NO_LEAK)


def volume(value):
    if isinstance(value,str):
        m=re.fullmatch(r'(.+):(/[^:]+)(?::([^:]+))?',value)
        if not m:
            raise Refuse('Anonymes oder ungültiges Volume.')
        source,target,opts=m.groups()
        flags=(opts or 'rw').split(',')
        if set(flags)-{'ro','rw','z','Z','cached','delegated','consistent'} or {'ro','rw'}<=set(flags):
            raise Refuse('Unbekannte Mount-Option.')
        item=dict(type='bind' if source.startswith(('/','.','~','$')) else 'volume',
                  source=source,target=target,read_only='ro' in flags)
        for flag in flags:
            if flag in ('z','Z'):
                item['bind']={'selinux':flag}
            if flag in ('cached','delegated','consistent'):
                item['consistency']=flag
    elif isinstance(value,dict):
        item=copy.deepcopy(value)
        if item.get('type') not in ('volume','bind') or not isinstance(item.get('read_only',False),bool):
            raise Refuse('Nur Volumes und Bind-Mounts mit eindeutigen Rechten zulässig.')
        item.setdefault('read_only',False)
    else:
        raise Refuse('Ungültiges Volume.')
    source,target=item.get('source'),item.get('target')
    if not isinstance(source,str) or not source or not isinstance(target,str) or not target.startswith('/'):
        raise Refuse('Mount-Quelle oder Ziel fehlt.')
    if str(PurePosixPath(target))!=target or '..' in PurePosixPath(target).parts or '$' in target:
        raise Refuse('Mount-Ziel muss ein eindeutiger absoluter Pfad sein.')
    if item['type']=='bind':
        item.setdefault('bind',{})['create_host_path']=False
        if source in ('/', '/run', '/var/run', '/var/lib/docker','/proc','/sys','/dev') or '..' in PurePosixPath(source).parts:
            raise Refuse('Zu weitreichender Host-Mount.')
    return item


def index(service):
    mounts={}
    for val in service.get('volumes',[]):
        item=volume(val)
        if item['target'] in mounts:
            raise Refuse('Doppeltes Mount-Ziel.')
        mounts[item['target']]=item
    return mounts


def validate(model):
    if any(k in model for k in ('include','configs')) and (model.get('include') or model.get('configs')):
        raise Refuse('Externe Compose-Fragmente zuerst auflösen und prüfen.')
    if re.search(r'(?i)(?:docker|podman|containerd)\.sock|/var/lib/docker|DOCKER_HOST',json.dumps(model)):
        raise Refuse('Container-Verwaltung oder Docker-Socket im Stack erkannt.')
    for service in model['services'].values():
        if not isinstance(service,dict):
            raise Refuse('Ungültiger Dienst.')
        if any(service.get(k) for k in ('privileged','devices','volumes_from','extends','use_api_socket','post_start','pre_stop')):
            raise Refuse('Unzulässige Hostrechte oder versteckte Startaktionen.')
        index(service)


def check_mounts(mounts):
    needed={'/state':False,'/admin-state/control':False}
    needed['/admin-state' if '/admin-state' in mounts else '/admin-state/web-auth']=False
    if '/config' in mounts:
        config,key='/config','/config/secret.key'
        needed['/config']=True
    else:
        config,key='/installation/current','/keys/secret.key'
        needed.update({'/keys':True,'/installation':True})
    for target,ro in needed.items():
        if target not in mounts or mounts[target]['read_only']!=ro:
            raise Refuse('Konfiguration, Kontrolle, Web-Zugang oder Zustand fehlen oder haben falsche Rechte.')
    if '/config/secret.key' in mounts:
        secret=mounts['/config/secret.key']
        if not secret['read_only'] or secret['source']!=mounts['/config']['source'].rstrip('/')+'/secret.key':
            raise Refuse('Web und Worker verwenden verschiedene Schlüsselpfade.')
    for target,item in mounts.items():
        if any(target==p or target.startswith(p+'/') for p in MEDIA) and not item['read_only']:
            raise Refuse('Medienrechte des Sync-Prozesses müssen schreibgeschützt bleiben.')
        if target in ('/tracking-readonly','/tracking-proof','/witness-receipts','/server-locks',
                      '/series-config','/series-control','/host-bridge') and not item['read_only']:
            raise Refuse('Schreibgeschützter Kontrollpfad ist beschreibbar.')
    w=mounts.get('/state/control')
    ui=mounts['/admin-state/control']
    if (w and (w['source']!=ui['source'] or w['read_only'] or w.get('volume')!=ui.get('volume'))) or (
            not w and ui['source']!=mounts['/state']['source'].rstrip('/')+'/control'):
        raise Refuse('Web und Worker verwenden unterschiedliche Steuerdaten.')
    return config,key


def joined_networks(services,participants):
    result={}
    for name in participants:
        service=services[name]
        if service.get('network_mode'):
            raise Refuse('Netzwerkmodus kann nicht mit benannten Netzwerken kombiniert werden.')
        nets=service.get('networks') or ['default']
        if isinstance(nets,list):
            nets=dict.fromkeys(nets)
        if not isinstance(nets,dict):
            raise Refuse('Ungültige Netzwerkliste.')
        for net,config in nets.items():
            settings=config or {}
            if not isinstance(settings,dict) or settings.keys()-{'aliases'}:
                raise Refuse('Zusätzliche Netzwerkoptionen oder statische IP-Adresse vorab prüfen.')
            aliases=settings.get('aliases',[])
            if not isinstance(aliases,list):
                raise Refuse('Netzwerk-Aliase prüfen.')
            kept=result.setdefault(net,{'aliases':[]})['aliases']
            for alias in aliases+[name,service.get('container_name',name)]:
                if not isinstance(alias,str) or not alias:
                    raise Refuse('Ungültiger Netzwerk-Alias.')
                if alias not in kept:
                    kept.append(alias)
    return result


def build(model,image=IMAGE,*,include_series=False,merge_networks=False,host_bridge=None,memory='1024m'):
    validate(model)
    secret_guard(model)
    latest = int(IMAGE.rsplit('.',1)[1])
    tag = re.fullmatch(r'ghcr\.io/christophzepp/books-and-audio(?::(?:0\.1\.0-)?beta(?:\.([1-9][0-9]{1,5}))?|@sha256:[0-9a-f]{64})',image)
    if image not in (IMAGE, "ghcr.io/christophzepp/books-and-audio:0.1.2-beta.38", "ghcr.io/christophzepp/books-and-audio:0.1.1-beta.38", "ghcr.io/christophzepp/books-and-audio:0.1.1-beta.37", "ghcr.io/christophzepp/books-and-audio:0.1.1-beta.36", "ghcr.io/christophzepp/books-and-audio:0.1.1-beta.35", "ghcr.io/christophzepp/books-and-audio:0.1.1-beta.29", "ghcr.io/christophzepp/books-and-audio:0.1.1-beta.30") and (not tag or tag[1] and not 22<=int(tag[1])<=latest):
        raise Refuse(f'Offizielles Image der Beta 22 bis {latest}, laufenden Beta-Tag oder bestätigten GHCR-Digest verwenden.')
    if not re.fullmatch('[1-9][0-9]{2,4}m',memory) or not 512<=int(memory[:-1])<=32768:
        raise Refuse('Gemeinsames Speicherlimit in MiB prüfen.')
    result=copy.deepcopy(model)
    services=result['services']
    pairs=[p for p in [('book-progress-sync','book-progress-sync-ui'),('worker','web')]
           if all(name in services for name in p)]
    if len(pairs)!=1:
        raise Refuse('Kein eindeutiges Paar aus Sync-Worker und Webdienst.')
    worker,web=pairs[0]
    dst=worker if worker=='book-progress-sync' else 'books-audio'
    if dst!=worker and dst in services:
        raise Refuse('Zieldienst existiert bereits.')
    organizer='series-organizer'
    series=services.get(organizer)
    active=bool(series and (include_series or not series.get('profiles')))
    if include_series and not series:
        raise Refuse('Kein Serienprofil vorhanden.')
    old=[worker,web]+([organizer] if series else [])
    participants=[worker,web]+([organizer] if active else [])
    app=copy.deepcopy(services[worker])
    for key in ('command','entrypoint','healthcheck','build','profiles','environment','volumes','ports','depends_on','image',
                'mem_limit','memswap_limit','mem_reservation','container_name'):
        app.pop(key,None)
    if merge_networks:
        app['networks']=joined_networks(services,participants)
    commands={worker:(['python'],['/app/sync.py','--apply','--loop']),
              web:(['python'],['/app/admin_web.py']),
              organizer:(['python','series_organizer.py'],['--loop'])}
    env,mounts,dependencies,ports={}, {}, {}, []
    for name in participants:
        service=services[name]
        user=str(service.get('user','1000:1000'))
        if user not in ('1000:1000','1000') and not re.fullmatch(r'\$\{APP_UID:-1000\}:\$\{APP_GID:-1000\}',user):
            raise Refuse('Abweichende Benutzerkennung zuerst prüfen.')
        if 'entrypoint' in service and (service['entrypoint'],service.get('command'))!=commands[name]:
            raise Refuse('Abweichender Startbefehl. Vorab prüfen.')
        tmpfs=service.get('tmpfs',[])
        if isinstance(tmpfs,str):
            tmpfs=[tmpfs]
        if not isinstance(tmpfs,list) or any(not isinstance(t,str) or t.split(':')[0]!='/tmp' for t in tmpfs):
            raise Refuse('Zusätzliche tmpfs-Mounts vorab prüfen.')
        if any(service.get(k) for k in ('env_file','cap_add','deploy','pid','ipc','group_add','links')):
            raise Refuse('Zusätzliche Benutzer-, Prozess- oder Startvorgaben prüfen.')
        if service.get('network_mode')!=services[worker].get('network_mode') or (not merge_networks and service.get('networks')!=services[worker].get('networks')):
            raise Refuse('Unterschiedliche Netzwerke der bisherigen Dienste. Erreichbarkeit vor --merge-networks prüfen.')
        if any(k in service and service[k]!=services[worker].get(k)
               for k in ('userns_mode','sysctls','network_mode','mac_address')):
            raise Refuse('Besondere Betriebsoptionen vorab prüfen.')
        if service.get('network_mode')=='host':
            raise Refuse('Host-Netzwerk nicht zulässig.')
        for k,v in environment(service.get('environment')).items():
            if k in env and env[k]!=v:
                raise Refuse('Widersprüchliche Umgebungsvariablen der bisherigen Dienste.')
            env[k]=v
        for target,item in index(service).items():
            if name==organizer and target=='/audio-dramas':
                if item['read_only']:
                    raise Refuse('Keine zusätzliche Schreibberechtigung für Hörspiele vergeben.')
                target=item['target']='/series-write'
            if target in mounts and mounts[target]!=item:
                raise Refuse('Widersprüchliche Mounts der Dienste.')
            mounts[target]=item
        for port in service.get('ports',[]):
            if port not in ports:
                ports.append(port)
        deps=service.get('depends_on',{})
        if isinstance(deps,list):
            deps={key:{'condition':'service_started'} for key in deps}
        for dep,settings in deps.items():
            if dep not in old:
                if dep in dependencies and dependencies[dep]!=settings:
                    raise Refuse('Abhängigkeit mehrdeutig.')
                dependencies[dep]=settings
        for key in ('extra_hosts','dns','dns_search','logging','secrets','labels','sysctls','ulimits'):
            val=service.get(key)
            if val is not None:
                if key in app and app[key]!=val:
                    raise Refuse('Abweichende Netz-, Secret-, Speicher- oder Betriebsoptionen prüfen.')
                app[key]=val
    if not ports:
        raise Refuse('Web-Port fehlt.')
    if any('/series-write' in index(services[name]) for name in (worker,web)):
        raise Refuse('Schreibziel für Hörspiele stammt nicht vom bisherigen Organizer.')
    for target,item in mounts.items():
        if target!='/series-write' and not item['read_only'] and any(
                mounts[media]['source']==item['source'] for media in MEDIA if media in mounts):
            raise Refuse('Weiterer beschreibbarer Alias auf den Medienbestand erkannt.')
    if active:
        if not {'/series-control','/series-state','/series-write'}<=mounts.keys():
            raise Refuse('Serienprofil unvollständig.')
        if '/audio-dramas' in mounts and mounts['/series-write']['source']!=mounts['/audio-dramas']['source']:
            raise Refuse('Hörspielquellen weichen voneinander ab.')
    if host_bridge:
        if not re.fullmatch(r'/run/[a-zA-Z0-9._-]+',host_bridge) or '..' in host_bridge or '/host-bridge' in mounts:
            raise Refuse('Nur ein dedizierter vorhandener Ordner unter /run als Hostbrücke zulässig.')
        mounts['/host-bridge']=volume(host_bridge+':/host-bridge:ro')
    config,key=check_mounts(mounts)
    for k,v in {'BA22_CONFIG':config,'BA22_ROOT':'/state/automation22','BA22_STATE':'/state',
                'ADMIN_KEY_FILE':key,'ADMIN_STATE_DIR':'/admin-state','BOOK_PROGRESS_ADMIN_CONTROL':'1'}.items():
        if k in env and str(env[k])!=v:
            raise Refuse('Abweichende Pfade oder deaktivierte Steuerung. Vorab prüfen.')
        env[k]=v
    if active and any(k in env and env[k]!=v for k,v in (
            ('SERIES_DRAMA_MOUNT','/audio-dramas'),('SERIES_STATE','/series-state'),
            ('SERIES_SETTINGS','/series-control/settings.json'))):
        raise Refuse('Abweichende Serienpfade zuerst prüfen.')
    env['SERIES_DRAMA_MOUNT']='/series-write'
    env['SERIES_STATE']='/series-state' if active else '/state/series-status'
    env['SERIES_SETTINGS']='/series-control/settings.json' if active else '/state/series-control/settings.json'
    if '/host-bridge' in mounts:
        env['BA22_HOST_SOCKET']='/host-bridge/agent.sock'
    app.update(image=image,command=['python','runtime22.py'],environment=env,volumes=list(mounts.values()),
               ports=ports,user='1000:1000',init=True,read_only=True,cap_drop=['ALL'],
               security_opt=['no-new-privileges:true'],mem_limit=memory,
               healthcheck={'test':['CMD','python','runtime22.py','--health'],'interval':'20s',
                            'timeout':'15s','retries':5,'start_period':'30s'})
    if services[worker].get('container_name'):
        app['container_name']=services[worker]['container_name']
    app['tmpfs']=['/tmp:rw,noexec,nosuid,nodev,size=64m,mode=1777']
    if all(str(services[n].get('cpus'))=='0.5' for n in (worker,web)):
        app['cpus']=1.0
    app.setdefault('pids_limit',192)
    app.setdefault('restart','unless-stopped')
    app.setdefault('stop_grace_period','60s')
    if dependencies:
        app['depends_on']=dependencies
    for name in old:
        services.pop(name)
    for name,service in services.items():
        if set(service.get('depends_on',{})).intersection(old):
            raise Refuse('Zusatzdienst hängt direkt von einem zu ersetzenden Dienst ab.')
        if name in ('init','restore-check') and worker=='worker':
            service['image']=image
            service.pop('build',None)
    services[dst]=app
    validate(result)
    return result,dict(worker=dst,series_active=active,old_services=old,
                       retained_services=sorted(set(services)-{dst}),memory=memory,
                       host_bridge=host_bridge,include_series=include_series,merge_networks=merge_networks,image=image)


def _run(args):
    try:
        # Never pass Docker diagnostics or rendered environment values through to a log.
        result=subprocess.run(args,capture_output=True,timeout=30,check=True)
        return json.loads(result.stdout)
    except Exception:
        raise Refuse('Docker-Compose-Prüfung nicht möglich. Projektpfad, Version und Volumes prüfen.') from None


def render(compose,path):
    args=['docker','compose','--project-directory',str(compose.parent)]
    if (compose.parent/'.env').is_file():
        args+=['--env-file',str(compose.parent/'.env')]
    args+=['--profile','*','-f',str(path),'config','--format','json']
    resolved=_run(args)
    validate(resolved)
    return resolved


def _state_path(model, mounts, project, target):
    base=max((m for m in mounts if target==m or target.startswith(m+'/')),key=len,default=None)
    if base is None:
        raise Refuse('Zustandsvolume nicht eindeutig.')
    entry=mounts[base]
    src=entry['source']
    if '$' in src or src.startswith('~'):
        raise Refuse('Bei variablen Pfaden zusätzlich --compose-check verwenden.')
    if entry['type']=='volume':
        name=(model.get('volumes',{}).get(src) or {}).get('name')
        if not name or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*',name):
            raise Refuse('Benanntes Volume erfordert --compose-check und vorhandenen Docker-Zugriff.')
        volume_data=_run(['docker','volume','inspect',name])
        if len(volume_data)!=1 or volume_data[0].get('Name')!=name or volume_data[0].get('Driver')!='local':
            raise Refuse('Kein eindeutiges lokales Datenvolume.')
        src=volume_data[0]['Mountpoint']
    path=project/src
    if path.is_symlink():
        raise Refuse('Zustandsvolume ist ein symbolischer Link.')
    sub=entry.get('volume',{}).get('subpath','')
    if sub and (sub.startswith('/') or '..' in PurePosixPath(sub).parts):
        raise Refuse('Unsicherer Volume-Unterpfad.')
    for part in PurePosixPath(sub,target[len(base):].lstrip('/')).parts:
        path=path/part
        if path.is_symlink():
            raise Refuse('Symbolischer Link in geschützten Daten.')
    return path


def _counts(path, tables):
    if not path.is_file() or path.is_symlink() or any(Path(str(path)+suffix).exists() for suffix in ('-wal','-journal')):
        raise Refuse('Datenbank fehlt oder ist noch aktiv. Alte Dienste vor der letzten Zustandsprüfung anhalten.')
    con=sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)
    try:
        present=set(x[0] for x in con.execute("SELECT name FROM sqlite_master WHERE type='table'"))
        if tables[0] not in present:
            raise Refuse('Datenbankstruktur abweichend.')
        return {name:con.execute('SELECT count(*) FROM '+name).fetchone()[0] for name in tables if name in present}
    finally:
        con.close()


def check_state(model, name, project):
    mounts=index(model['services'][name])
    config,key=check_mounts(mounts)
    def loc(path):
        return _state_path(model,mounts,project,path)
    try:
        credential=read(loc(config+'/secret.key'))
        if credential!=read(loc(key)):
            raise Refuse('Administrations- und Sync-Schlüssel stimmen nicht überein.')
        if not isinstance(json.loads(Fernet(credential).decrypt(read(loc(config+'/credentials.enc')))),dict):
            raise Refuse('Ungültiges Zugangsdatenformat.')
        if not isinstance(json.loads(read(loc(config+'/config.json'))),dict):
            raise Refuse('Anwendungskonfiguration ungültig.')
        auth=loc('/admin-state/web-auth/credentials.json')
        login=json.loads(read(auth))
        if (not isinstance(login,dict) or login.get('version')!=1 or not login.get('username')
                or not re.fullmatch('[a-f0-9]{128}',str(login.get('hash','')))
                or len(base64.b64decode(login.get('salt',''),validate=True))!=16):
            raise Refuse('Webanmeldung nicht vorhanden oder ungültig.')
        if not os.path.samefile(loc('/state/control'),loc('/admin-state/control')):
            raise Refuse('Abweichende Steuerdaten.')
        result=dict(config=True,credentials=True,login=True,
                    control=_counts(loc('/admin-state/control/admin.sqlite'),['settings','commands']),
                    sync=_counts(loc('/state/state.sqlite'),['state','operations','auto_mappings']))
        if '/host-bridge' in mounts and not stat.S_ISSOCK(loc('/host-bridge/agent.sock').stat().st_mode):
            raise Refuse('Hostbrücke nicht verfügbar.')
        return result
    except Refuse:
        raise
    except Exception:
        raise Refuse('Daten, Schlüssel, Webanmeldung oder SQLite-Zustand nicht lesbar oder inkonsistent.') from None


def examine(compose,candidate,model,info,compose_check,state_check):
    name=info['worker']
    if compose_check:
        source=render(compose,compose)
        rendered=render(compose,candidate)
        if source.get('name')!=rendered.get('name'):
            raise Refuse('Projektname geändert.')
        app=rendered['services'][name]
        if app.get('image')!=info['image'] or app.get('user')!='1000:1000' or app.get('read_only') is not True:
            raise Refuse('Abweichende Werte nach Compose-Auflösung.')
        resolved=index(app)
        check_mounts(resolved)
        for old in info['old_services']:
            if old=='series-organizer' and not info['series_active']:
                continue
            original=source['services'][old]
            if str(original.get('user','1000:1000')) not in ('1000','1000:1000'):
                raise Refuse('Bisherige UID oder GID weicht ab.')
            for dst,existing in index(original).items():
                target='/series-write' if old=='series-organizer' and dst=='/audio-dramas' else dst
                if resolved.get(target)!={**existing,'target':target}:
                    raise Refuse('Aufgelöste Mounts oder Rechte haben sich geändert.')
        model=rendered
    return check_state(model,name,compose.parent) if state_check else None


def _write(path,data):
    with os.fdopen(os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'wb') as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def prepare(compose,out,*,compose_check=False,state_check=False,**options):
    source=read(compose)
    model,info=build(load(source),**options)
    raw=yaml.safe_dump(model,sort_keys=False,allow_unicode=True,width=2000).encode()
    if load(raw)!=model:
        raise Refuse('Kandidat lässt sich nicht verlustfrei lesen.')
    out.mkdir(mode=0o700,exist_ok=False)
    candidate=out/CANDIDATE
    _write(candidate,raw)
    state=examine(compose,candidate,model,info,compose_check,state_check)
    if read(compose)!=source or read(candidate)!=raw:
        raise Refuse('Eingaben während der Prüfung geändert.')
    record=dict(schema=1,source_sha256=digest(source),candidate_sha256=digest(raw),
                compose_check=compose_check,state=state,plan=info,
                rollback=['Alte Compose-Datei, .env, Projektname, bisherige Image-Digests und Zustandsvolumes getrennt sichern.',
                          'Alle laufenden Schreibprozesse anhalten. Aufträge auf unklaren Ausgang prüfen.',
                          'Gesicherten Stand mit ursprünglichen Volumes und gleichem Projektnamen starten.',
                          'Anmeldung, Warteschlange, Freigaben, Zustellstatus und Hörstände vergleichen.'])
    _write(out/RECORD,(json.dumps(record,ensure_ascii=False,indent=2)+'\n').encode())
    return record


def verify(compose,out,*,compose_check=False,state_check=False):
    if out.is_symlink():
        raise Refuse('Kein symbolischer Ausgabepfad.')
    record=json.loads(read(out/RECORD))
    info=record['plan']
    candidate=out/CANDIDATE
    source,raw=read(compose),read(candidate)
    if record.get('schema')!=1 or digest(source)!=record['source_sha256'] or digest(raw)!=record['candidate_sha256']:
        raise Refuse('Quelle oder Kandidat seit der Vorbereitung geändert.')
    model,rebuilt=build(load(source),**{k:info[k] for k in ('image','memory','include_series','host_bridge','merge_networks')})
    if rebuilt!=info or load(raw)!=model:
        raise Refuse('Kandidat stimmt nicht mit der Migration überein.')
    now=examine(compose,candidate,model,info,compose_check or record['compose_check'],state_check or bool(record['state']))
    if record['state'] and record['state']!=now:
        raise Refuse('Zustandszahlen haben sich geändert. Neue Momentaufnahme anlegen.')
    return dict(record,state=now,compose_check=compose_check or record['compose_check'])


def main(argv=None):
    cli=QuietParser(description=__doc__)
    subs=cli.add_subparsers(dest='operation',required=True)
    for name in ('prepare','verify'):
        p=subs.add_parser(name)
        p.add_argument('--compose',type=Path,default=Path('compose.yaml'))
        p.add_argument('--out',type=Path,required=True)
        p.add_argument('--compose-check',action='store_true')
        p.add_argument('--check-state',dest='state_check',action='store_true')
        if name=='prepare':
            p.add_argument('--include-series',action='store_true')
            p.add_argument('--merge-networks',action='store_true',
                           help='Erweiterte Erreichbarkeit im gemeinsamen Container zulassen.')
            p.add_argument('--host-bridge')
            p.add_argument('--image',default=IMAGE)
            p.add_argument('--memory',default='1024m')
    args=vars(cli.parse_args(argv))
    operation=args.pop('operation')
    args['compose']=args['compose'].absolute()
    args['out']=args['out'].absolute()
    try:
        result=(prepare if operation=='prepare' else verify)(**args)
        print('Kandidat geprüft. Keine Stack-Änderung.')
        print('Compose-Auflösung geprüft.' if result['compose_check'] else 'Compose-Auflösung ausstehend.')
        print('Zustandsprüfung bestanden.' if result['state'] else 'Zustandsprüfung ausstehend.')
        if not result['plan']['series_active']:
            print('Kein aktiver Serien-Mount übernommen. Bei aktiv genutztem Profil --include-series prüfen.')
        return 0
    except Refuse as err:
        print(str(err),file=sys.stderr)
    except Exception:
        print('Prüfung fehlgeschlagen. Eingabe, Berechtigungen und neuen Ausgabepfad prüfen.',file=sys.stderr)
    return 1


if __name__=='__main__':
    sys.exit(main())
