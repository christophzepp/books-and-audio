"""Bridge to the original arr-mcp engine via a closed pipe. No additional HTTP listener."""

import pgmodules31
import contextlib
import ipaddress
import json
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import threading
import time
from urllib.parse import urlsplit

from ai22_providers import validate_root
from connection_manager import validate_target_address
from operations22 import dump, digest
import arr_archive24
import arr_journal24

HOME = Path(__file__).resolve().parent / 'third_party/arr-mcp'
SURFACE = json.loads((HOME / 'surface.json').read_text())
DEFAULT = dict(revision=0, enabled=False, services={}, primary='', catalog={})
CONFIG = 'arr23.config'
PENDING = 'arr23.pending'
AUDIT = 'arr23.audit'
UNRESOLVED = 'arr23.uncertain'
MUTATIONS = set(SURFACE['writes'])
GUARD = threading.RLock()
CARD_URI = 'ui://arr-mcp/media-cards.html'
MESSAGES = {
    'size': 'Antwort zu groß. Bitte mit kleinerer Seitenlänge abfragen.',
    'changed': 'Das Ziel oder die Wirkung hat sich geändert. Neue Vorschau erforderlich.',
    'config': 'Die Konfiguration wurde vom Originalmodul abgelehnt.',
    'tool': 'Für die aktiven Dienste ist dieses Werkzeug nicht verfügbar.',
    'uncertain': 'Ergebnis offen. Vor einer Wiederholung den betroffenen Dienst prüfen.',
    'engine': 'arr-mcp konnte nicht ausgeführt werden. Node 24 und Abhängigkeiten prüfen.',
}


def _run(ctx, **body):
    folder = Path(ctx.get('arr_test_engine', HOME))
    try:
        p = subprocess.run(
            [shutil.which('node') or 'node', '--max-old-space-size=160', str(folder / 'books.mjs')],
            input=dump(body),
            capture_output=True,
            timeout={'refreshRatings':3660,'syncPlays':480,'dashboard':180}.get(body['action'],132),
            env={'LOG_LEVEL': 'silent', 'NODE_ENV': 'production', 'TZ': 'UTC',
                 **({'TMPDIR':body['local']['dir']} if body['action']=='refreshRatings' else {})},
            check=True,
        )
        result = json.loads(p.stdout)
        if not isinstance(result, dict):
            raise ValueError
    except (OSError, ValueError, subprocess.SubprocessError):
        raise ValueError(MESSAGES['uncertain' if body['action'] == 'apply' else 'engine']) from None
    if result.get('error'):
        if result['error'] == 'config':
            labels = ', '.join(x for x in result.get('fields', []) if re.fullmatch(r'[\w.]{1,60}', x))
            raise ValueError(MESSAGES['config'] + ' ' + labels[:100])
        if result['error'] == 'rejected' and body['action'] != 'apply':
            return {'refused': True, 'value': str(result.get('hint') or 'Anfrage abgelehnt.')[:800]}
        raise ValueError(MESSAGES.get(result['error'], MESSAGES['uncertain']))
    return result


def _instances(services):
    for kind, entries in services.items():
        for item in entries if isinstance(entries, list) else [entries]:
            yield kind + ('/' + item['name'] if 'name' in item else ''), item


def _profile_versions(old, cfg):
    """Recreating a deleted account must not revive another module's previous grant."""
    earlier = dict(_instances(old['services']))
    versions = old.get('profile_versions74', {})
    return {
        ident: (versions.get(ident, 0) if earlier.get(ident) == item
                and old.get('sources24', {}).get(ident) == cfg.get('sources24', {}).get(ident)
                and old.get('links', {}).get(ident) == cfg.get('links', {}).get(ident)
                else cfg['revision'])
        for ident, item in _instances(cfg['services'])
    }


def _redact(value, services):
    hidden = [p[k] for _, p in _instances(services) for k in ('api_key', 'password') if p.get(k)]

    def clean(x):
        if isinstance(x, str):
            for secret in hidden:
                x = x.replace(secret, '[entfernt]')
            return x
        if isinstance(x, list):
            return [clean(v) for v in x]
        if isinstance(x, dict):
            return {
                k: clean(v)
                for k, v in x.items()
                if not re.search(r'(?i)password|cookie|secret|authorization|^confirm$|token|api.?key', k)
            }
        return x

    return clean(value)


def _sources(ctx):
    """Reuse only unscoped profiles. No key is sent to the browser or duplicated in config."""
    import music22
    import music_care
    import profile_links74
    from music_audio import digest

    root = Path(ctx['root'])
    choices = {}
    if pgmodules31.present(root / 'music.sqlite'):
        with music22.database(ctx, write=False) as db:
            c = db.config
            for key,source in db.get('care24.profiles',{}).items():
                if (source.get('enabled') and source.get('service') in ('lidarr','radarr','sonarr')
                        and not source.get('tags') and not profile_links74.linked(source.get('secret'))):
                    choices['queue/'+key]=dict(kind=source['service'],url=source['url'],
                        title='Warteschlangenprüfung · '+source['name'],signature=digest(source))
            if (c.get('enabled') and c.get('url') and c.get('secret') and not c.get('protected_tags')
                    and not profile_links74.linked(c['secret'])):
                choices['music'] = dict(
                    kind='lidarr',
                    url=c['url'],
                    title='Musikimport',
                    signature=digest([c['url'], c['secret']]),
                )
            for name, row in profile_links74.tool_sources(db).items():
                choices[name] = dict(kind=row['kind'], url=row['url'], title=row['title'],
                                     signature=row['signature'])
    if pgmodules31.present(root / 'care22.sqlite'):
        for kind, revision in music_care.profile_scopes(ctx).items():
            if kind not in ('radarr', 'sonarr', 'lidarr', 'bazarr', 'seerr'):
                continue
            row, _ = music_care._profile(ctx, kind, resolve_links=False)
            if not isinstance(row.get('key'), str) or not row.get('key') or any(row.get(k) for k in ('users', 'tags', 'scope')):
                continue
            choices[kind] = dict(kind=kind, url=row['url'], title='Medienpflege', signature=revision)
    return choices


def _resolve(ctx, cfg):
    cfg=arr_archive24.resolve(cfg)
    if not cfg.get('links'):
        return cfg
    import music22
    import music_care
    from music_audio import digest

    current = _sources(ctx)
    services = dict(cfg['services'])
    for kind, link in cfg['links'].items():
        source = link['source']
        message = 'Verknüpftes Profil geändert. Bitte die Verbindung prüfen und erneut freigeben.'
        if (
            source not in current
            or current[source]['signature'] != link['signature']
            or current[source]['kind'] != kind
            or current[source]['url'] != services[kind]['url']
        ):
            raise ValueError(message)
        if source == 'music':
            with music22.database(ctx, write=False) as db:
                profile = db.config
                if (
                    not profile.get('enabled')
                    or digest([profile.get('url'), profile.get('secret')]) != link['signature']
                ):
                    raise ValueError(message)
                key = ctx['unseal'](profile['secret'])
        elif source.startswith('queue/'):
            with music22.database(ctx,write=False) as db:
                profile=db.get('care24.profiles',{}).get(source[6:])
                if not profile or digest(profile)!=link['signature']:
                    raise ValueError(message)
                key=ctx['unseal'](profile['secret'])
        elif source == 'sab' or source.startswith(('client/', 'discovery/')):
            from profile_links74 import tool_sources
            with music22.database(ctx, write=False) as db:
                row = tool_sources(db).get(source)
                if not row or row['signature'] != link['signature'] or row['kind'] != kind:
                    raise ValueError(message)
                key = ctx['unseal'](row['secret'])
                if row.get('user') and 'username' in SURFACE['services'][kind]['fields']:
                    services[kind] = dict(services[kind], username=row['user'])
        else:
            profile, revision = music_care._profile(ctx, kind)
            if revision != link['signature']:
                raise ValueError(message)
            key = profile['key']
        if not isinstance(key, str) or not key or key.startswith('${'):
            raise ValueError(message)
        field = 'api_key' if 'api_key' in SURFACE['services'][kind]['fields'] else 'password'
        services[kind] = dict(services[kind], **{field: key})
    return dict(cfg, services=services)


def _connect(ctx, cfg, data):
    name = data.get('source')
    src = _sources(ctx).get(name)
    if not src or data.get('signature') != src['signature']:
        raise ValueError('Das Profil ist nicht mehr aktuell.')
    kind = src['kind']
    if kind in cfg['services']:
        raise ValueError('Dieser Dienst besitzt bereits ein Werkzeugprofil.')
    _change(cfg, 'save', dict(kind=kind, url=src['url'], level='read'))
    cfg['links'][kind] = dict(source=name, signature=src['signature'])


def _public(ctx, cfg):
    sources = _sources(ctx)
    profiles = []
    for ident, row in _instances(cfg['services']):
        item = {k: v for k, v in row.items() if k not in ('api_key', 'password')}
        link = cfg.get('links', {}).get(ident)
        if link:
            item['linked'] = True
            item['changed'] = sources.get(link['source'], {}).get('signature') != link['signature']
        profiles.append(
            dict(
                item,
                kind=ident.split('/')[0],
                id=ident,
                source24=cfg.get('sources24',{}).get(ident,{}).get('source',''),
                credential=bool(link or row.get('api_key') or row.get('password') or ident in cfg.get('sources24',{})),
            )
        )
    return dict(
        revision=cfg['revision'],
        enabled=cfg['enabled'],
        primary=cfg['primary'],
        profiles=profiles,
        prefs=arr_archive24.public(ctx,cfg),
        sources=sources,
        available=bool(
            shutil.which('node') and (Path(ctx.get('arr_test_engine', HOME)) / 'node_modules').is_dir()
        ),
        catalog=cfg['catalog'],
        surface=SURFACE,
        events=ctx['ops'].get(AUDIT, []),
        unresolved=ctx['ops'].get(UNRESOLVED, []),
    )


def _change(cfg, action, data):
    if action=='prefs':
        cfg['prefs']=arr_archive24.config(data,cfg.get('prefs',{}))
        return
    if action == 'toggle':
        cfg['enabled'] = data.get('enabled') is True
        return
    if action == 'primary':
        if data['primary'] not in ('plex','emby','jellyfin') or data['primary'] not in cfg['services']:
            raise ValueError('Medienserver zuerst einrichten.')
        cfg['primary'] = data['primary']
        return
    if action == 'remove':
        ident = data.get('id')
        if ident not in dict(_instances(cfg['services'])):
            raise ValueError('Eintrag nicht mehr verfügbar.')
        kind = ident.split('/')[0]
        cfg.get('links', {}).pop(ident, None)
        cfg.get('sources24',{}).pop(ident,None)
        if '/' in ident and len(cfg['services'][kind]) > 1:
            cfg['services'][kind] = [p for p in cfg['services'][kind] if p['name'] != ident.split('/')[1]]
        else:
            del cfg['services'][kind]
            if cfg['primary'] == kind:
                cfg['primary'] = ''
        return
    kind = data['kind']
    if kind in cfg.get('links', {}):
        raise ValueError('Das verknüpfte Werkzeugprofil ist schreibgeschützt.')
    traits = SURFACE['services'][kind]
    name = data.get('name', '').strip()
    if name and (not traits['multi'] or not re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9_-]{0,40}', name)):
        raise ValueError('Der Instanzname ist ungültig.')
    old = cfg['services'].get(kind)
    rename = data.get('renameExistingTo')
    if rename is not None:
        # arr-mcp config/edits.ts, single service to named instances in one revision.
        if (not name or not isinstance(old,dict) or not re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9_-]{0,40}',rename)
                or name.casefold()==rename.casefold()):
            raise ValueError('Bisheriges Einzelprofil und zwei unterschiedliche Namen angeben.')
        old = [dict(old,name=rename)]
        refs = cfg.get('sources24',{})
        if kind in refs: refs[kind+'/'+rename]=refs.pop(kind)
    if old and bool(name) != isinstance(old, list):
        raise ValueError('Einzelprofil und benannte Instanzen lassen sich nicht mischen.')
    previous = dict(_instances(cfg['services'])).get(kind + ('/' + name if name else ''), {})
    url = validate_root(data['url'].strip(), True)
    level = data.get('level', 'read')
    if level not in ('read', 'write', 'destructive') or (traits['readOnly'] and level != 'read'):
        raise ValueError('Dieses Profil erlaubt nur Lesezugriff.')
    if level != 'read' and data.get('grant') is not True:
        raise ValueError('Schreibrechte müssen ausdrücklich bestätigt werden.')
    profile = dict(
        url=url,
        timeout_ms=int(data.get('timeout_ms', 10000)),
        permissions=dict(safe_write=level != 'read', destructive=level == 'destructive'),
    )
    if not 100 <= profile['timeout_ms'] <= 120000:
        raise ValueError('Zeitlimit zwischen 100 und 120000 Millisekunden wählen.')
    for field in ('username', 'default_user', 'allow_other_users', 'allow_metadata_repair'):
        if field in traits['fields'] and field in data and data[field] != '':
            profile[field] = data[field]
    key = 'api_key' if 'api_key' in traits['fields'] else 'password'
    secret = data.get('credential', '')
    ident=kind+('/'+name if name else '')
    sources=cfg.setdefault('sources24',{})
    ref=data.get('source24','').strip()
    if ref and (secret or data.get('clear')):
        raise ValueError('Nur eine Schlüsselquelle wählen.')
    if ref:
        sources[ident]=dict(field=key,source=ref,identity=digest(arr_archive24.secret(ref)))
    elif data.get('clear') or secret:
        sources.pop(ident,None)
    elif ident in sources:
        if previous.get('url') != url or previous.get('username') != profile.get('username'):
            raise ValueError('Schlüsselquelle für das neue Ziel bestätigen.')
    elif previous.get(key):
        if previous.get('url') != url or previous.get('username') != profile.get('username'):
            raise ValueError('Bei Adress- oder Kontowechsel die Zugangsdaten neu eingeben.')
        secret = previous[key]
    if secret:
        if (
            not isinstance(secret, str)
            or len(secret) > 4096
            or secret.startswith('${')
            or re.search(r'[\r\n\x00]', secret)
        ):
            raise ValueError('Ungültige Zugangsdaten.')
        profile[key] = secret
    if name:
        profile['name'] = name
        cfg['services'][kind] = [p for p in (old or []) if p['name'] != name] + [profile]
    else:
        cfg['services'][kind] = profile
    if kind in ('jellyfin', 'emby', 'plex') and not cfg['primary']:
        cfg['primary'] = kind


def _media(ctx, cfg):
    if not cfg['enabled'] or not ctx.get('media_allowed', lambda: False)():
        raise ValueError('arr-mcp ist ausgeschaltet oder das Medienfenster ist geschlossen.')
    for _, profile in _instances(cfg['services']):
        u = urlsplit(profile['url'])
        try:
            rows = socket.getaddrinfo(
                u.hostname, u.port or (443 if u.scheme == 'https' else 80), type=socket.SOCK_STREAM
            )
            if not rows:
                raise ValueError
            for row in rows:
                ip = ipaddress.ip_address(validate_target_address(row[4][0]))
                if u.scheme != 'https' and not (ip.is_private or ip.is_loopback):
                    raise ValueError
        except (OSError, ValueError):
            raise ValueError('Dienstadresse prüfen. HTTP ist nur im privaten Netz verfügbar.') from None


def _journal(ops, con, name, status, **labels):
    events = ops.get(AUDIT, [], con)
    row=dict(at=int(time.time()),tool=name,status=status,**labels)
    row.setdefault('level','warn' if status=='Abgelehnt' else 'info')
    row.setdefault('actor','GUI')
    row['id']=arr_journal24.record(ops,con,row,name in MUTATIONS and status!='Vorschau')
    row.pop('arguments',None)
    ops.put(AUDIT, [row,*events[:199]], con)


def _record(ops, name, status, **labels):
    with ops.transaction() as con:
        _journal(ops, con, name, status, **labels)


def _close_attempt(ops, key, status):
    with ops.transaction() as con:
        rows = ops.get(UNRESOLVED, [], con)
        item = next((row for row in rows if row['id'] == key), None)
        if not item:
            raise ValueError('Der Vorgang ist nicht mehr offen.')
        ops.put(UNRESOLVED, [row for row in rows if row != item], con)
        _journal(ops, con, item['tool'], status, service=item['service'], target=item['target'],
                 actor=item.get('actor','GUI'), attempt=key)


def _blocked(rows, tool, service, target):
    if len(rows) >= 100 or any(
        r['tool'] == tool and r['service'] == service and r['target'] == target for r in rows
    ):
        raise ValueError('Unbestätigte Änderung. Bitte das Ergebnis unter „Offene Übertragungen“ klären.')


def _music_context(ctx, cfg):
    """Only attach local observations for the GUI and the exact connected Lidarr account."""
    import cleanup22
    import music22

    if not pgmodules31.present(Path(ctx['root']) / 'music.sqlite'):
        return None
    with music22.database(ctx, write=False) as db:
        db.db.execute('BEGIN')
        current = db.get('config', {})
        if not current.get('enabled') or not current.get('secret'):
            return None
        matching = [
            key
            for key, profile in _instances(cfg['services'])
            if key.split('/')[0] == 'lidarr'
            and current['url'] == profile['url']
            and ctx['unseal'](current['secret']) == profile.get('api_key')
        ]
        if len(matching) != 1:
            return None
        options = db.get('cleanup.config', cleanup22.DEFAULT)
        observation = db.get('cleanup.observations', {})
        if not options['enabled'] or observation.get('scope') != cleanup22._scope(current, options):
            return None
        items = observation['items'].values()
        issues = [i for i in items if i['flags']]
        rows = []
        for item in issues[:20]:
            job = db.job(item['id'])
            linked = (
                job
                and job['status'] in ('review', 'ready', 'retry', 'waiting')
                and job.get('config') == music22.digest(current)
                and cleanup22._digest(job.get('row')) == item.get('row_hash')
            )
            rows.append(dict(title=item['title'], flags=item['flags'], job=item['id'] if linked else None))
        return dict(
            instance=matching[0],
            at=observation['at'],
            entries=len(items),
            count=len(issues),
            duplicates=observation['duplicates'],
            issues=rows,
        )


def _queue_context(ctx,cfg,args,tool):
    """Include reviewed local queue checks only for the corresponding service grant."""
    import arr_queue25
    return arr_queue25.project(arr_queue25.read(ctx,cfg),args,tool)


def _call(ctx, cfg, action, data):
    name = data.get('name', '')
    args = data.get('args', {})
    if not isinstance(args, dict) or 'confirm' in args or 'dry_run' in args or len(dump(args)) > 24000:
        raise ValueError('Argumente als JSON-Objekt ohne Bestätigung oder Testschalter eingeben.')
    collection = {'resource': 'resources', 'prompt': 'prompts'}.get(action, 'tools')
    valid = {s['uri' if collection == 'resources' else 'name'] for s in cfg['catalog'].get(collection, [])}
    if name not in valid or (
        collection == 'tools' and ((name in MUTATIONS) != (action in ('preview', 'apply')))
    ):
        raise ValueError(MESSAGES['tool'])
    if action != 'prompt' and not (action == 'resource' and (name.startswith('arr://docs/') or name==CARD_URI)):
        _media(ctx, cfg)
    ops = ctx['ops']
    extra = {}
    if action == 'apply':
        with ops.transaction() as con:
            pending = ops.get(ctx.get("mcp_pending31", PENDING), {}, con)
            if (
                not pending
                or pending['name'] != name
                or pending['args'] != args
                or pending['revision'] != cfg['revision']
                or pending['expires'] <= time.time()
                or pending['ticket'] != data.get('ticket')
                or data.get('agree') is not True
                or data.get('target') != pending.get('display', pending['plan']['target'])
            ):
                raise ValueError(MESSAGES['changed'])
            plan = pending['plan']
            if name == 'import_download' and plan['service'].split('/')[0] == 'lidarr' and not plan.get('music25'):
                raise ValueError('Lidarr-Downloads bitte über Musik → Eingänge und Fehlimporte prüfen.')
            if ops.get(CONFIG, DEFAULT, con)['revision'] != cfg['revision']:
                raise ValueError(MESSAGES['changed'])
            rows = ops.get(UNRESOLVED, [], con)
            labels = dict(service=plan['service'], target=pending['display'])
            _blocked(rows, name, **labels)
            attempt = secrets.token_hex(16)
            labels['actor']=ctx.get('media_actor','GUI')
            rows.append(dict(id=attempt, at=int(time.time()), tool=name, **labels))
            ops.put(UNRESOLVED, rows, con)
            _journal(ops, con, name, 'Bestätigt, Ergebnis offen', **labels,attempt=attempt,
                     arguments=arr_journal24.parameters(args,cfg['services']))
            ops.put(ctx.get("mcp_pending31", PENDING), {}, con)
            extra['expected'] = pending['plan']
        if name=='import_download' and plan['service'].split('/')[0]=='lidarr':
            import music22, decision25
            ref=plan['music25']
            try:
                with music22.database(ctx) as db:
                    job=db.job(ref['job'])
                    if not job or job['row']['downloadId']!=args['download_id']:raise ValueError(MESSAGES['changed'])
                    if ref.get('mapped'):
                        import arr25_import
                        arr25_import.prepare(db,ctx,cfg,plan['service'],job,args['mapping'],ref)
                    else:
                        decision25.lidarr(db,ctx,None,job,ref['key'],True)
            except ValueError:
                _close_attempt(ops,attempt,'Abgelehnt')
                raise
            _close_attempt(ops,attempt,'Vorgemerkt')
            return {'value':dict(applied=True,queued=True,job=ref['job'])}
    checks=[]
    if action=='read' and name in ('get_queue','get_history','diagnose_media','get_stack_health','get_seeding_rules'):
        import arr_queue25
        checks=arr_queue25.read(ctx,cfg)
        if checks:extra['care25']=checks
        if checks and name=='get_stack_health':
            disk=shutil.disk_usage(ctx['root'])
            extra['localDisk']=dict(label='Books & Audio',freeSpace=disk.free,totalSpace=disk.total)
    with contextlib.ExitStack() as stack:
        if action == 'apply':
            import music_blocks32
            profile = dict(_instances(cfg['services'])).get(plan['service'], {})
            try:
                stack.enter_context(music_blocks32.tool_guard(ctx, profile, plan, args, name))
            except Exception:
                _close_attempt(ops, attempt, 'Abgelehnt')
                raise
        result = _run(
            ctx, services=cfg['services'], primary=cfg['primary'], action=action, name=name, args=args,
            local=arr_archive24.attachment(ctx,cfg),show_all=cfg.get('prefs',{}).get('show_all',False),
            cards=cfg.get('prefs',{}).get('cards',False), **extra
        )
    if action == 'apply':
        if result.get('value', {}).get('applied') is not True:
            raise ValueError(MESSAGES['uncertain'])
        _close_attempt(ops, attempt, 'Ausgeführt')
        return {'value': _redact(result['value'], cfg['services'])}
    if action == 'preview' and not result.get('refused'):
        plan = result['value']
        import music_blocks32
        profile = dict(_instances(cfg['services'])).get(plan['service'], {})
        with music_blocks32.tool_guard(ctx, profile, plan, args, name):
            pass
        if name == 'import_download' and plan['service'].split('/')[0] == 'lidarr':
            import music22

            profile = dict(_instances(cfg['services'])).get(plan['service'], {})
            match = None
            with music22.database(ctx, write=False) as db:
                if (
                    db.config.get('enabled')
                    and db.config.get('url') == profile.get('url')
                    and db.config.get('secret')
                    and ctx['unseal'](db.config['secret']) == profile.get('api_key')
                    and isinstance(args.get('download_id'), str)
                    and args['download_id']
                ):
                    rows = list(
                        db.jobs(
                            "status IN ('review','ready','retry','waiting') AND json_extract(data,'$.row.downloadId')=? AND json_extract(data,'$.config')=?",
                            (args['download_id'], music22.digest(db.config)),
                            limit=2,
                        )
                    )
                    if len(rows)==1:
                        import decision25
                        match=rows[0]['id']
                        if (rows[0]['status']=='ready' and not args.get('mapping') and not args.get('reassignments')
                            and profile.get('permissions',{}).get('safe_write') and not plan.get('noop')):
                            local=decision25.lidarr(db,ctx,None,rows[0])
                            plan.update(music25=local,summary='Einzelfreigabe in Musik vormerken. Vor Übernahme werden Audio und Ziel erneut geprüft.')
                        elif (args.get('mapping') and not args.get('reassignments') and args.get('action','import')=='import'
                              and plan.get('tier')=='safe' and not plan.get('noop')
                              and plan.get('target')==plan['service']+':'+args['download_id']
                              and profile.get('permissions',{}).get('safe_write')):
                            import arr25_import
                            local=arr25_import.prepare(db,ctx,cfg,plan['service'],rows[0],args['mapping'])
                            plan.update(music25=local,summary='Albumzuordnung und Einzelfreigabe in Musik vormerken. Der Download bleibt erhalten.')
                        if plan.get('music25'):
                            plan['effects']=['Geprüfte Arbeitskopie von '+item['file']+' → '+', '.join(item['targets'])
                                             for item in plan['music25']['files']]
            if not plan.get('music25'):
                return dict(
                    refused=True,
                    value='Diesen Download unter Musik prüfen und zur Übernahme vormerken.',
                    music_job=match,
                )
        rights = dict(_instances(cfg['services'])).get(plan['service'], {}).get('permissions', {})
        if (
            rights.get({'safe': 'safe_write', 'destructive': 'destructive'}.get(plan.get('tier')))
            and not plan['noop']
        ):
            display = _redact(plan['target'], cfg['services'])
            _blocked(ops.get(UNRESOLVED, []), name, plan['service'], display)
            if display != plan['target'] and len(display.replace('[entfernt]', '').strip()) < 3:
                return dict(
                    refused=True, value='Die Zielangabe wäre vollständig verdeckt. Keine Freigabe möglich.'
                )
            result.update(ticket=secrets.token_urlsafe(24), expires=int(time.time()) + 120)
            ops.put(
                ctx.get("mcp_pending31", PENDING),
                dict(
                    name=name,
                    args=args,
                    revision=cfg['revision'],
                    plan=plan,
                    display=display,
                    ticket=result['ticket'],
                    expires=result['expires'],
                ),
            )
    _record(
        ops,
        name,
        'Abgelehnt' if result.get('refused') else {'preview': 'Vorschau'}.get(action, 'Abgefragt'),
        actor=ctx.get('media_actor','GUI'),
        service=args.get('service') if isinstance(args.get('service'),str) and args.get('service') in dict(_instances(cfg['services'])) else None,
    )
    if 'value' in result:
        if action!='resource' or name!=CARD_URI:
            result['value'] = _redact(result['value'], cfg['services'])
    if 'cards' in result:
        result['cards']=_redact(result['cards'],cfg['services'])
    if (action=='read' and name in ('get_queue','get_history','diagnose_media','get_stack_health')
        and not result.get('refused') and isinstance(result.get('value'),dict)):
        checks=arr_queue25.project(checks,args,name)
        if checks:
            result['value']['localQueueChecks']=_redact(checks,cfg['services'])
    if (
        action == 'read'
        and name in ('get_queue', 'get_stack_health')
        and data.get('music_context') is True
        and not result.get('refused')
    ):
        result['music_context'] = _redact(_music_context(ctx, cfg), cfg['services'])
    return result


def handle(action, data, ctx):
    ops = ctx['ops']
    if action in ('authorize31','revoke31'):
        import mcp31
        return mcp31.authorize(ctx,data) if action=='authorize31' else mcp31.revoke(ctx,data)
    if action in ('delegate','revoke'):
        import mcp_actions24
        return mcp_actions24.delegate(ctx,data) if action=='delegate' else mcp_actions24.revoke(ctx)
    with GUARD:
        cfg = ops.get(CONFIG, DEFAULT.copy())
        if action == 'state':
            return _public(ctx, cfg)
        if action in ('audit','logs'):
            return arr_journal24.recent(ops,data.get('query',{}),action=='audit')
        if data.get('revision') != cfg['revision']:
            raise ValueError('Verbindung geändert. Ansicht aktualisieren.')
        if action in ('inventory31','directory31'):
            import inventory31
            return inventory31.handle(ctx,data,cfg,action=='directory31')
        if action == 'inventory':
            import inventory25
            return inventory25.detect(ctx,data)
        if action in ('hook','archive','dashboard'):
            extra=dict(service=data.get('service'),event=data.get('event')) if action=='hook' else {}
            return arr_archive24.evaluate(ctx,cfg,action,**extra)
        if action=='connection':
            return arr_archive24.connection(ctx,cfg,data)
        if action in ('refreshRatings','syncPlays'):
            return arr_archive24.launch(ctx,cfg,action)
        if action == 'reconcile':
            status = {
                'applied': 'Manuell als ausgeführt bestätigt',
                'missing': 'Manuell als nicht ausgeführt bestätigt',
            }.get(data.get('outcome'))
            if not status or data.get('checked') is not True:
                raise ValueError('Bitte zuerst die Wirkung im Zielsystem prüfen.')
            with ctx['import_lock']() as free:
                if not free:
                    raise ValueError('Übertragung läuft. Bitte später prüfen.')
                _close_attempt(ops, data.get('id'), status)
            return _public(ctx, cfg)
        if action in ('yaml','validateYaml'):
            import arr_config24
            return {'yaml':arr_config24.view(ctx,cfg)} if action=='yaml' else arr_config24.validate(ctx,cfg,data)
        if action in ('save', 'toggle', 'remove', 'primary', 'connect','prefs','applyYaml'):
            cfg = dict(cfg, services=dict(cfg['services']), links=dict(cfg.get('links', {})),sources24=dict(cfg.get('sources24',{})))
            try:
                if action == 'connect':
                    _connect(ctx, cfg, data)
                elif action=='applyYaml':
                    import arr_config24
                    cfg=arr_config24.validate(ctx,cfg,data,True)
                else:
                    _change(cfg, action, data)
            except (KeyError, AttributeError, TypeError):
                raise ValueError('Profilfelder prüfen.') from None
            if action in ('toggle', 'remove') and not cfg['enabled']:
                cfg['catalog'] = {}
            else:
                result = _run(
                    ctx,
                    action='catalog' if cfg['enabled'] else 'validate',
                    localCleanup=any(v.get('source','').startswith('queue/') for v in cfg['links'].values()),
                    show_all=cfg.get('prefs',{}).get('show_all',False),
                    cards=cfg.get('prefs',{}).get('cards',False),
                    services=_resolve(ctx, cfg)['services'],
                    primary=cfg['primary'],
                )
                cfg['catalog'] = result if cfg['enabled'] else {}
            cfg['revision'] += 1
            with ops.transaction() as con:
                previous = ops.get(CONFIG, DEFAULT, con)
                if previous['revision'] != cfg['revision'] - 1:
                    raise ValueError('Profil in der Zwischenzeit geändert.')
                cfg['profile_versions74'] = _profile_versions(previous, cfg)
                ops.put(CONFIG, cfg, con)
                ops.put(PENDING, {}, con)
            return _public(ctx, cfg)
        if not cfg['enabled'] or action not in ('read', 'preview', 'resource', 'prompt', 'apply'):
            raise ValueError('arr-mcp ist deaktiviert oder die Aktion ist ungültig.')
        with ctx['import_lock']() if action == 'apply' else contextlib.nullcontext(True) as free:
            if not free:
                raise ValueError('Ein Medienimport läuft. Bitte später erneut prüfen.')
            try:
                return _call(ctx, _resolve(ctx, cfg), action, data)
            except ValueError:
                name=data.get('name')
                if isinstance(name,str) and any(t['name']==name for t in cfg['catalog'].get('tools',[])):
                    _record(ops,name,'Fehler',level='error',actor=ctx.get('media_actor','GUI'))
                raise


def diagnostics(ctx):
    """Expose the same vetted reads under account-specific, revision-bound MCP grants."""
    if 'ops' not in ctx:
        return {}
    cfg = ctx['ops'].get(CONFIG, DEFAULT)
    if not cfg['enabled']:
        return {}
    rev = cfg['revision']

    def bind(tool):
        def read(args=None,view=None):
            result = handle('read', dict(revision=rev, name=tool['name'], args=args or {}), ctx)
            if result.get('refused'):
                raise ValueError('Argumente oder Dienst prüfen.')
            if view is not None and tool.get('view') and result.get('cards'):
                view['arr-mcp/cards']=result['cards']
            return result['value']

        read.schema = tool['inputSchema']
        read.view = tool.get('view')
        return (tool.get('title') or tool['name'], read)

    return {f'arr.{t["name"]}.v{rev}': bind(t) for t in cfg['catalog']['tools'] if t['name'] not in MUTATIONS}


def references(ctx, granted):
    """Offer original prompts and documents only within current read grants."""
    if 'ops' not in ctx or not any(name.startswith('arr.') for name in granted):
        return None
    cfg = ctx['ops'].get(CONFIG, DEFAULT)
    if not cfg['enabled']:
        return None
    revision = cfg['revision']

    def allowed(tool):
        return f'arr.{tool}.v{revision}' in granted and tool not in MUTATIONS

    scopes = {
        'arr://health': 'get_stack_health',
        'arr://instances': 'get_stack_health',
        'arr://library/summary': 'get_library',
        'arr://lidarr/monitoring': 'get_library',
    }
    docs = {}
    for entry in cfg['catalog'].get('resources', []):
        uri = entry['uri']
        tool = uri.removeprefix('arr://docs/') if uri.startswith('arr://docs/') else scopes.get(uri)
        if tool and allowed(tool):
            docs[uri] = entry
        if uri==CARD_URI and any(allowed(t) for t in ('get_library','search_media','get_media_details')):
            docs[uri]=entry
    return {
        'revision': revision,
        'resources': docs,
        'prompts': {p['name']: p for p in cfg['catalog'].get('prompts', [])},
    }
