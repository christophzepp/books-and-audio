"""Client-side, read-only completion evidence. No client delete/stop endpoints."""

import json
import re
import time

import requests

from music_audio import Review, digest, relative
from music_lidarr import origin

READ_ONLY = ('rtorrent', 'amule')
CLIENTS = ('sabnzbd', 'nzbget', 'qbittorrent', 'transmission', 'deluge', 'utorrent', 'slskd', 'soularr', *READ_ONLY)
TORRENT = ('qbittorrent', 'transmission', 'deluge', 'utorrent')
PEER_CLIENTS = TORRENT + READ_ONLY


def configure(db, ctx, p):
    profiles = db.get('clients', {})
    name = p.get('name')
    if not isinstance(name, str) or not name.strip() or len(name) > 80 or not name.isprintable():
        raise Review('Clientname ungültig')
    if name == db.config.get('source'):
        raise Review('Zum Ändern zuerst dieses Importprofil abwählen')
    exists = profiles.get(name, {})
    if p.get('remove') is True:
        profiles.pop(name, None)
    else:
        if len(profiles) >= 32 and not exists:
            raise Review('Höchstens 32 Clientprofile')
        cfg = {
            'url': origin(p['url']),
            'kind': p['kind'],
            'category': p.get('category', ''),
            'user': p.get('user', ''),
            'seed_ratio': p.get('seed_ratio', 1),
            'seed_hours': p.get('seed_hours', 24),
            'prefix': p.get('prefix', '/downloads'),
        }
        if cfg['kind'] not in CLIENTS or not all(
            isinstance(cfg[k], str) and len(cfg[k]) < 128 and (not cfg[k] or cfg[k].isprintable())
            for k in ('category', 'user')
        ):
            raise Review('Client oder Kategorie unzulässig')
        relative(cfg['prefix'], '/')
        if cfg['kind'] == 'rtorrent' and not cfg['user'].strip():
            raise Review('Benutzernamen für den XML-RPC-Zugang angeben')
        for k in ('seed_ratio', 'seed_hours'):
            if type(cfg[k]) not in (int, float) or not 0 <= cfg[k] <= 9999:
                raise Review('Ungültiges Seedziel')
        if p.get('key'):
            if not isinstance(p['key'], str) or not p['key'].isprintable() or len(p['key']) > 1024:
                raise Review('Client-Zugang ungültig')
            cfg['secret'] = ctx['seal'](p['key'])
        elif all(exists.get(k) == cfg[k] for k in ('url', 'kind', 'user')):
            if (str(exists['secret']).startswith('ref74:') and
                    exists.get('category', '') != cfg['category']):
                raise Review('Für eine andere Kategorie die Verknüpfung erneut freigeben.')
            cfg['secret'] = exists['secret']
        else:
            raise Review('Bei neuen oder geänderten Zugängen den Schlüssel neu eingeben')
        profiles[name] = cfg
    db.put('clients', profiles)
    db.put('client-status:' + name, None)


def summary(db):
    result = []
    for name, p in db.get('clients', {}).items():
        evidence = db.get('client-status:' + name) or {}
        result.append(
            dict(
                name=name,
                profile={k: v for k, v in p.items() if k != 'secret'},
                checked=evidence.get('at'),
                count=evidence.get('count'),
            )
        )
    return {'profiles': result, 'types': CLIENTS}


class Session:
    def __init__(self, cfg, ctx):
        self.base = origin(cfg['url'])
        from music_lidarr import bound_secret
        self.key = bound_secret(ctx, cfg['secret'], 'client', cfg.get('kind'), self.base,
                                user=cfg.get('user', ''))
        self.user = cfg['user']
        self._reference = None
        if isinstance(cfg['secret'], str) and cfg['secret'].startswith('ref74:'):
            self._reference = (ctx, cfg['secret'], 'client', cfg['kind'])
        self.http = requests.Session()
        self.http.trust_env = False
        self.http.headers['Referer'] = self.base + '/'
        import care25_transport
        care25_transport.configure(self.http, readonly=False)
        care25_transport.basic(self.http,cfg,ctx)

    def fetch(self, route, *, raw=False, **kw):
        import care25_transport
        if self._reference:
            from music_lidarr import bound_secret
            if bound_secret(*self._reference, self.base, user=self.user) != self.key:
                raise Review('Clientzugang geändert. Sitzung neu öffnen.')
        method = 'POST' if ('data' in kw or 'json' in kw) else 'GET'
        with care25_transport.request(self.http,method,self.base+route,route,kw) as r:
            if r.status_code == 409 and route == '/transmission/rpc' and 'headers' not in kw:
                sid = r.headers.get('X-Transmission-Session-Id', '')
                if sid and sid.isprintable():
                    return self.fetch(route, headers={'X-Transmission-Session-Id': sid}, **kw)
            if r.status_code != 200:
                raise Review('Client meldet HTTP ' + str(r.status_code))
            body = bytearray()
            for chunk in r.iter_content(65536):
                body.extend(chunk)
                if len(body) > 4 * 1048576:
                    raise Review('Client liefert zu viele Daten')
            return bytes(body) if raw else json.loads(body)


def row(ident, name, category, path, state, complete, ratio=None, seconds=None):
    return {
        'id': str(ident),
        'name': str(name)[:255],
        'category': str(category or ''),
        'path': path,
        'state': str(state)[:80],
        'complete': bool(complete),
        'ratio': ratio,
        'seconds': seconds,
    }


def read(s, cfg):
    kind = cfg['kind']
    auth = (s.user, s.key)
    if kind in READ_ONLY:
        import care23_profiles
        yield from care23_profiles.read(s, cfg)
    elif kind == 'sabnzbd':
        for mode in ('queue', 'history'):
            data = s.fetch('/api', params={'apikey': s.key, 'output': 'json', 'mode': mode, 'limit': 500})
            for t in data[mode]['slots']:
                yield row(
                    t['nzo_id'],
                    t.get('name') or t.get('filename'),
                    t.get('category'),
                    t.get('storage'),
                    t['status'],
                    mode == 'history' and t['status'] == 'Completed' and not t.get('fail_message'),
                )
    elif kind == 'nzbget':
        for method, args in [('listgroups', []), ('history', [False])]:
            entries = s.fetch('/jsonrpc', auth=auth, json={'method': method, 'params': args, 'id': 1})[
                'result'
            ]
            for t in entries:
                yield row(
                    t['NZBID'],
                    t['NZBName'],
                    t['Category'],
                    t.get('FinalDir') or t.get('DestDir'),
                    t['Status'],
                    method == 'history' and t['Status'].startswith('SUCCESS/'),
                )
    elif kind == 'qbittorrent':
        if (
            s.fetch('/api/v2/auth/login', raw=True, data={'username': s.user, 'password': s.key}).strip()
            != b'Ok.'
        ):
            raise Review('qBittorrent-Anmeldung fehlgeschlagen')
        for t in s.fetch('/api/v2/torrents/info', params={'limit': 500}):
            yield row(
                t['hash'],
                t['name'],
                t['category'],
                t['content_path'],
                t['state'],
                t['state'] in ('pausedUP', 'stoppedUP') and t['progress'] == 1,
                t['ratio'],
                t['seeding_time'],
            )
    elif kind == 'transmission':
        req = {
            'method': 'torrent-get',
            'arguments': {
                'fields': [
                    'hashString',
                    'name',
                    'status',
                    'labels',
                    'downloadDir',
                    'uploadRatio',
                    'secondsSeeding',
                    'percentDone',
                    'error',
                ]
            },
        }
        reply = s.fetch('/transmission/rpc', json=req, auth=auth)
        if reply.get('result') != 'success':
            raise Review('Transmission konnte nicht abgefragt werden')
        for t in reply['arguments']['torrents']:
            labels = t.get('labels', [])
            cat = cfg['category'] if cfg['category'] in labels else ','.join(labels)
            yield row(
                t['hashString'],
                t['name'],
                cat,
                t['downloadDir'].rstrip('/') + '/' + t['name'],
                t['status'],
                t['status'] == 0 and t['percentDone'] == 1 and not t['error'],
                t['uploadRatio'],
                t['secondsSeeding'],
            )
    elif kind == 'deluge':
        if (
            s.fetch('/json', json={'method': 'auth.login', 'params': [s.key], 'id': 1}).get('result')
            is not True
        ):
            raise Review('Deluge-Anmeldung fehlgeschlagen')
        fields = ['name', 'save_path', 'state', 'label', 'progress', 'ratio', 'seeding_time']
        reply = s.fetch('/json', json={'method': 'web.update_ui', 'params': [fields, {}], 'id': 2})[
            'result'
        ]
        for key, t in reply['torrents'].items():
            yield row(
                key,
                t['name'],
                t.get('label'),
                t['save_path'].rstrip('/') + '/' + t['name'],
                t['state'],
                t['state'] == 'Paused' and t['progress'] == 100,
                t['ratio'],
                t['seeding_time'],
            )
    elif kind == 'utorrent':
        page = s.fetch('/gui/token.html', raw=True, auth=auth)
        token = re.search(rb'<div[^>]*id=["\']token["\'][^>]*>([A-Za-z0-9._-]+)</div>', page)
        if not token:
            raise Review('µTorrent-Sitzung nicht verfügbar')
        for t in s.fetch('/gui/', params={'list': 1, 'token': token[1].decode()}, auth=auth)['torrents']:
            yield row(
                t[0],
                t[2],
                t[11],
                t[26] if len(t) > 26 else None,
                t[1],
                t[4] == 1000 and not t[1] & 1,
                t[7] / 1000,
                None,
            )
    elif kind in ('slskd', 'soularr'):
        # Soularr hands downloads to slskd. No separate, assumed Soularr control API.
        for user in s.fetch('/api/v0/transfers/downloads', headers={'X-API-Key': s.key}):
            for folder in user['directories']:
                files = folder['files']
                complete = bool(files) and all(f['state'] == 'Completed, Succeeded' for f in files)
                yield row(
                    digest([user.get('username'), folder['directory']]),
                    folder['directory'],
                    '',
                    None,
                    'completed' if complete else 'unconfirmed',
                    complete,
                )


def inspect(cfg, ctx):
    session = Session(cfg, ctx)
    try:
        result = []
        for item in read(session, cfg):
            if len(result) >= 1000:
                raise Review('Clientliste zu groß für eine eindeutige Prüfung')
            item['eligible'] = (
                item['complete']
                and item.get('path') is not None
                and cfg['category'] == item['category']
                and cfg['kind'] not in (*READ_ONLY, 'slskd', 'soularr')
            )
            if cfg['kind'] in TORRENT:
                item['eligible'] = bool(
                    item['eligible']
                    and item['ratio'] is not None
                    and item['ratio'] >= cfg['seed_ratio']
                    and (not cfg['seed_hours'] or (item['seconds'] or 0) >= 3600 * cfg['seed_hours'])
                )
            result.append(item)
        return result
    finally:
        session.http.close()


_SAB_ID = re.compile(r'[A-Za-z0-9_-]{1,160}')


def _sab_storage(source, ctx, ident):
    """Revalidate one download even when it has left the 500-entry UI history."""
    if not isinstance(ident, str) or not _SAB_ID.fullmatch(ident):
        raise Review('Ungültige SABnzbd-Auftragskennung')
    session = Session(source, ctx)
    try:
        for mode in ('queue', 'history'):
            response = session.fetch(
                '/api', params=dict(mode=mode, nzo_ids=ident, output='json', apikey=session.key)
            )
            page = response.get(mode) if isinstance(response, dict) else None
            slots = page.get('slots') if isinstance(page, dict) else None
            if (
                not isinstance(slots, list) or len(slots) > 1000
                or response.get('error') or response.get('status') is False
                or page.get('error') or page.get('status') is False
                or any(
                    not isinstance(s, dict) or not isinstance(s.get('nzo_id'), str)
                    or not _SAB_ID.fullmatch(s['nzo_id']) for s in slots
                )
            ):
                raise Review('Ungültige Antwort von SABnzbd')
            # Some clients also return unrelated downloads. Never accept a
            # spelling variant as proof, but treat it as a possible active job.
            matches = [s for s in slots if s['nzo_id'].casefold() == ident.casefold()]
            if mode == 'queue':
                if matches:
                    raise Review('Downloadclient arbeitet noch')
                if 'noofslots' in page and str(page['noofslots']) != str(len(slots)):
                    raise Review('SABnzbd-Warteschlange unvollständig')
            elif (
                len(matches) != 1 or matches[0]['nzo_id'] != ident
                or matches[0].get('status') != 'Completed'
                or matches[0].get('category') != source['category']
                or matches[0].get('fail_message')
            ):
                raise Review('Abschluss oder Kategorie in SABnzbd nicht eindeutig bestätigt')
            else:
                return matches[0].get('storage')
    finally:
        session.http.close()


def require_complete(cfg, ctx, source, row_data):
    if source.get('kind') in READ_ONLY:
        raise Review('Dieses Clientprofil erlaubt nur Prüfungen')
    if (
        cfg['source'] != row_data['downloadClient']
        or cfg['category'] != source['category']
        or cfg['client'] != cfg['source']
    ):
        raise Review('Kategorie oder Clientname weicht ab')
    if source.get('kind') == 'sabnzbd':
        path = _sab_storage(source, ctx, row_data.get('downloadId'))
    else:
        ident = row_data['downloadId'].casefold()
        unique = [i for i in inspect(source, ctx) if i['id'].casefold() == ident]
        if len(unique) != 1 or not unique[0]['eligible']:
            raise Review('Kein eindeutiger abgeschlossener Auftrag mit erreichtem Seedziel')
        path = unique[0]['path']
    if relative(path, source['prefix']) != relative(row_data['outputPath'], cfg['inbox']):
        raise Review('Client und Lidarr melden unterschiedliche Downloadpfade')


def handle(db, ctx, action, p):
    if action == 'profile':
        configure(db, ctx, p)
    elif action == 'inspect':
        cfg = db.get('clients', {}).get(p.get('name'))
        if not cfg:
            raise Review('Clientprofil fehlt')
        if not ctx['media_allowed']():
            raise Review('Clientprüfung wartet auf das Medienfenster')
        rows = inspect(cfg, ctx)
        db.put('client-status:' + p['name'], {'at': time.time(), 'count': len(rows)})
        return {
            'entries': [{k: v for k, v in row.items() if k != 'path'} for row in rows[:200]],
            'count': len(rows),
        }
    elif action != 'profiles':
        raise Review('Unbekannte Clientaktion')
    return summary(db)


def lidarr_defaults(db, api, ctx, p, *, add):
    """Suggest public profile fields only. Never transfer Lidarr's passwords or change an existing client."""
    profiles = db.get('clients', {})
    rows = api.get('downloadclient')
    if not isinstance(rows, list) or len(rows) > 200:
        raise Review('Clientliste nicht vollständig lesbar')
    suggestions = []
    for row in rows:
        kind = str(row.get('implementation', '')).lower()
        name = row.get('name')
        if (
            kind not in (*TORRENT, 'sabnzbd', 'nzbget')
            or not isinstance(name, str)
            or not name.strip()
            or len(name) > 80
            or not name.isprintable()
            or type(row.get('id')) is not int
            or row['id'] <= 0
        ):
            continue
        data = {
            field['name'].lower(): field.get('value')
            for field in row.get('fields') or []
            if isinstance(field, dict)
            and isinstance(field.get('name'), str)
            and field.get('name').lower()
            in ('host', 'port', 'usessl', 'username', 'musiccategory', 'category', 'urlbase')
        }
        host = data.get('host')
        port = str(data.get('port', ''))
        base = data.get('urlbase') or ''
        if (
            not isinstance(host, str)
            or not re.fullmatch(r'[A-Za-z0-9._-]{1,253}|\[[0-9A-Fa-f:]{2,45}\]', host)
            or not re.fullmatch(r'[0-9]{1,5}', port)
            or not 1 <= int(port) <= 65535
            or not isinstance(base, str)
            or not re.fullmatch(r'[A-Za-z0-9/_-]{0,80}', base)
            or type(data.get('usessl', False)) is not bool
        ):
            continue
        category = data.get('musiccategory') or data.get('category') or ''
        user = data.get('username') or ''
        if any(
            not isinstance(value, str) or len(value) > 127 or value and not value.isprintable()
            for value in (category, user)
        ):
            continue
        scheme = 'https' if data.get('usessl') else 'http'
        url = origin(f'{scheme}://{host}:{port}/' + base.strip('/'))
        suggestion = dict(
            name=name,
            kind=kind,
            url=url,
            category=category,
            user=user,
            exists=name in profiles,
            enabled=row.get('enable') is True,
        )
        suggestion['revision'] = digest([db.config, row['id'], suggestion])
        suggestions.append(suggestion)
    if not add:
        return {'suggestions': suggestions}
    match = [s for s in suggestions if s['revision'] == p.get('revision')]
    if len(match) != 1 or match[0]['exists'] or p.get('confirm') is not True:
        raise Review('Ein neues, unverändertes Profil zur Übernahme bestätigen')
    if not p.get('key') or not p.get('category'):
        raise Review('Zugang und Musikkategorie eingeben')
    suggested = match[0]
    configure(
        db,
        ctx,
        dict(
            name=suggested['name'],
            kind=suggested['kind'],
            url=suggested['url'],
            user=p.get('user', suggested['user']),
            prefix=p.get('prefix'),
            key=p['key'],
            category=p['category'],
            seed_hours=p.get('seed_hours', 24),
            seed_ratio=p.get('seed_ratio', 1),
        ),
    )
    return {'ok': True, 'name': suggested['name']}
