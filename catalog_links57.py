"""Catalog connections. Only the worker sees API keys, never a browser status or journal."""
import codecs
import json as codec
import os
import re
import time
from contextlib import closing
from dataclasses import dataclass, field, replace
from pathlib import Path
from urllib.parse import urlsplit

import requests

from connection_manager import ConnectionManager, validate_url
from operations22 import digest
from series_listenarr import Client as ListenarrLogin

LABELS = {'listenarr': 'Listenarr', 'chaptarr': 'Chaptarr', 'readarr': 'Readarr',
          'bookshelf': 'Bookshelf', 'audiobookshelf': 'Audiobookshelf', 'bookorbit': 'BookOrbit'}
ARR = {'chaptarr', 'readarr', 'bookshelf'}
LINKABLE = ARR | {'listenarr'}
CUSTOM = 'catalog57.links'
MB = 1024 * 1024


def _array(chunks):
    """Stream large Arr book lists, rejecting incomplete, mixed or trailing data."""
    text = ''
    transition = 'start'
    decoder = codec.JSONDecoder()
    for chunk in codecs.iterdecode(chunks, 'utf-8-sig'):
        text += chunk
        pos = 0
        while True:
            pos = re.compile(r'[ \n\t\r]*').match(text, pos).end()
            if pos == len(text):
                break
            c = text[pos]
            if transition == 'start' and c == '[':
                transition = 'first'
            elif transition in ('first', 'next') and c == '{':
                try:
                    row, pos = decoder.raw_decode(text, pos)
                except codec.JSONDecodeError:
                    break
                yield row
                transition = 'comma'
                continue
            elif transition == 'comma' and c == ',':
                transition = 'next'
            elif transition in ('first', 'comma') and c == ']':
                transition = 'done'
            else:
                raise ValueError('Ungültige Katalogliste.')
            pos += 1
        text = text[pos:]
        if len(text) > 2 * MB:
            raise ValueError('Katalogeintrag zu groß.')
    if transition != 'done' or text:
        raise ValueError('Katalogantwort unvollständig.')


def _token(key):
    if not isinstance(key, str) or not re.fullmatch(r'[!-~]{1,8192}', key):
        raise ValueError('Ungültiger API-Schlüssel.')
    return key


def _address(url):
    validate_url(url)
    url = url.rstrip('/')
    if urlsplit(url).path:
        raise ValueError('Dienstadresse ohne Pfad angeben.')
    if urlsplit(url).scheme == 'http':
        # Same LAN-only HTTP policy as the existing Listenarr connection.
        ListenarrLogin(url)
    return url


@dataclass(frozen=True)
class Link:
    name: str
    url: str
    key: str = field(repr=False)
    user: str = field(default='', repr=False)
    profile: str = ''
    custom: bool = False
    libraries: tuple = ()

    @property
    def scope(self):
        # A reconfigured account never inherits an earlier approval.
        return digest([self.name, self.url, self.key, self.user, self.profile, self.custom, self.libraries])

    def adapter(self, ctx):
        from catalog_arr57 import Arr
        from catalog_other57 import Audiobookshelf, BookOrbit, Listenarr
        validate_url(self.url, resolve=True)
        headers = {'Accept': 'application/json'}
        if self.name == 'bookorbit':
            from bo_client import BOClient
            with closing(BOClient(self.url, self.user, self.key)) as bo:
                bo._login()
                headers['Authorization'] = bo.session.headers['Authorization']
        elif self.name == 'audiobookshelf':
            headers['Authorization'] = 'Bearer ' + _token(self.key)
        else:
            headers.update({'X-Api-Key': _token(self.key), 'Origin': self.url})
        progress = ctx.get('catalog_progress', lambda: None)

        def fetch(method, path, *, params=None, json=None):
            if (not path.startswith('/api/') or '..' in path or '\\' in path
                    or method not in ('GET', 'POST', 'DELETE')):
                raise ValueError('Ungültiger Katalogaufruf.')
            if method != 'GET' and self.name not in LINKABLE and not (
                    self.name == 'bookorbit' and method == 'POST' and path == '/api/v1/books/query'):
                raise ValueError('Nur Lesezugriff.')
            stream = self.name in ARR and path == '/api/v1/book' and method == 'GET' and not params
            absence_check = (self.name == 'listenarr' and method == 'GET'
                             and re.fullmatch('/api/v1/library/by-asin/[A-Z0-9]{10}', path))
            missing = False

            def body():
                nonlocal missing
                limit = (384 if stream else 24) * MB
                until = time.monotonic() + (90 if stream else 40)
                progress()
                with requests.Session() as session:
                    session.trust_env = False
                    with session.request(method, self.url + path, headers=headers, json=json,
                                         params=params, allow_redirects=False, stream=True,
                                         timeout=(4, 25)) as answer:
                        if answer.status_code == 404 and absence_check:
                            missing = True
                            return
                        if answer.status_code not in (200, 201, 204):
                            raise RuntimeError('Katalog-HTTP ' + str(answer.status_code))
                        for chunk in answer.iter_content(64 * 1024):
                            limit -= len(chunk)
                            if limit < 0 or time.monotonic() > until:
                                raise RuntimeError('Katalogantwort zu groß oder zu langsam.')
                            progress()
                            yield chunk

            if stream:
                return _array(body())
            raw = b''.join(body())
            result = codec.loads(raw) if raw else None
            if absence_check and not missing and not isinstance(result, dict):
                raise ValueError('Unvollständige ASIN-Prüfung.')
            return result

        if self.name in ARR:
            return Arr(self.name, fetch)
        if self.name == 'listenarr':
            return Listenarr(fetch)
        adapter = Audiobookshelf if self.name == 'audiobookshelf' else BookOrbit
        return adapter(fetch, libraries=self.libraries)


def _native(name):
    prefix = {'listenarr': 'LISTENARR', 'audiobookshelf': 'SERIES_ABS'}.get(name, 'SERIES_' + name.upper())
    url = os.getenv(prefix + '_ORIGIN')
    path = os.getenv(prefix + '_KEY_FILE')
    if not url:
        return None
    if name == 'listenarr' and (path or os.getenv('LISTENARR_CONFIG_FILE')):
        client = ListenarrLogin(url)
        client.login()
        return Link(name, client.origin, client.api_key)
    if path and Path(path).is_absolute():
        with open(path, encoding='ascii') as handle:
            key = _token(handle.read(8193).strip())
        libraries = ()
        if name == 'audiobookshelf':
            libraries = tuple(sorted({os.environ[k] for k in ('SERIES_ABS_LIBRARY_ID', 'SERIES_ABS_DRAMA_LIBRARY_ID')
                                      if os.getenv(k)}))
        return Link(name, _address(url), key, libraries=libraries)
    return None


def _profiles():
    root = Path(os.getenv('ADMIN_STATE_DIR', '/admin-state'))
    if (root / 'control' / 'connections.enc').exists():
        secret = Path(os.getenv('ADMIN_KEY_FILE', '/config/secret.key')).read_bytes()
        manager = ConnectionManager(root, {}, {}, secret)
        state, _ = manager._read()
        for item in state['profiles']:
            name = item['kind']
            if item['active'] and name in ('audiobookshelf', 'bookorbit'):
                settings = item['settings']
                auth = item['secrets']
                libraries = tuple(settings.get('library_ids', ()))
                if name == 'audiobookshelf' and settings.get('library_id'):
                    libraries = (settings['library_id'],)
                yield Link(name, validate_url(settings['url']).rstrip('/'),
                           auth['password' if name == 'bookorbit' else 'token'],
                           settings.get('username', ''), item['id'], libraries=libraries)


def custom_link(service, url, key):
    if service not in LINKABLE or not isinstance(url, str):
        raise ValueError('Unbekannter Buchdienst.')
    return Link(service, _address(url), _token(key), custom=True)


def discover(ctx, db):
    from series22 import get
    links = {}
    saved = get(db, CUSTOM, {})
    for name in LINKABLE | {'audiobookshelf'}:
        try:
            if name in saved:
                raw = ctx['unseal'](saved[name])
                if isinstance(raw.get('key'), dict):
                    ref = raw['key']['ref74']
                    from music_lidarr import bound_secret
                    link = custom_link(name, raw['url'], bound_secret(ctx, ref, 'catalog', name, raw['url']))
                    links[name] = replace(link, profile=digest(ref))
                else:
                    links[name] = custom_link(name, **raw)
            else:
                link = _native(name)
                if link:
                    links[name] = link
        except Exception:
            # Never substitute a different account after a failed decryption.
            links[name] = None
    try:
        for link in _profiles():
            links.setdefault(link.name, link)
    except Exception:
        pass  # An unreadable profile will block a configured role in the worker.
    return links
