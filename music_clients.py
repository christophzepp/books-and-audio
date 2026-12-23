"""Client-side, read-only completion evidence. No client delete/stop endpoints."""

import json
import re
import time

import requests

from music_audio import Review, digest, relative
from music_lidarr import origin

CLIENTS = ('sabnzbd', 'nzbget', 'qbittorrent', 'transmission', 'deluge', 'utorrent', 'slskd', 'soularr')
TORRENT = ('qbittorrent', 'transmission', 'deluge', 'utorrent')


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
        for k in ('seed_ratio', 'seed_hours'):
            if type(cfg[k]) not in (int, float) or not 0 <= cfg[k] <= 9999:
                raise Review('Ungültiges Seedziel')
        if p.get('key'):
            if not isinstance(p['key'], str) or not p['key'].isprintable() or len(p['key']) > 1024:
                raise Review('Client-Zugang ungültig')
            cfg['secret'] = ctx['seal'](p['key'])
        elif all(exists.get(k) == cfg[k] for k in ('url', 'kind', 'user')):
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
        self.key = ctx['unseal'](cfg['secret'])
        self.user = cfg['user']
        self.http = requests.Session()
        self.http.trust_env = False
        self.http.headers['Referer'] = self.base + '/'

    def fetch(self, route, *, raw=False, **kw):
        method = 'POST' if ('data' in kw or 'json' in kw) else 'GET'
        with self.http.request(
            method, self.base + route, timeout=(4, 15), stream=True, allow_redirects=False, **kw
        ) as r:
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
    if kind == 'sabnzbd':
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
        reply = s.fetch('/json', json={'method': 'web.update_ui', 'params': [fields, {}], 'id': 2})['result']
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
                and cfg['kind'] not in ('slskd', 'soularr')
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


def require_complete(cfg, ctx, source, row_data):
    if (
        cfg['source'] != row_data['downloadClient']
        or cfg['category'] != source['category']
        or cfg['client'] != cfg['source']
    ):
        raise Review('Kategorie oder Clientname weicht ab')
    ident = row_data['downloadId'].casefold()
    unique = [i for i in inspect(source, ctx) if i['id'].casefold() == ident]
    if len(unique) != 1 or not unique[0]['eligible']:
        raise Review('Kein eindeutiger abgeschlossener Auftrag mit erreichtem Seedziel')
    if relative(unique[0]['path'], source['prefix']) != relative(row_data['outputPath'], cfg['inbox']):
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
