"""One-purpose references. No copied credentials or user-controlled target endpoints."""
from contextlib import closing
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

import arr23
import arr_archive24
import care24_rules
import catalog_links57
import music_care
import pgmodules31
from connection_manager import ConnectionManager, validate_url
from music_audio import Review, digest
from music_lidarr import origin

PREFIX = 'ref74:'
CHANGED = 'Zugang geändert oder gesperrt. Bitte neu laden und die Verknüpfung erneut freigeben.'
AREA = dict(music='Musikimport', sab='SABnzbd im Musikimport', queue='Warteschlangenprüfung',
            client='Downloadclient', care='Medienpflege', discovery='Musikquellen',
            catalog='Buchkatalog', tool='arr-mcp · Werkzeuge', core='Zentrale Verbindungen')
CLIENTS = {'sabnzbd', 'nzbget', 'qbittorrent', 'transmission', 'deluge', 'slskd'}
PASSWORDS = {'nzbget', 'qbittorrent', 'transmission', 'deluge'}
DISCOVERY = {'radarr', 'sonarr', 'slskd', 'plex', 'jellyfin'}
NAMES = dict(music_care.SERVICES, sabnzbd='SABnzbd', nzbget='NZBGet', qbittorrent='qBittorrent',
             transmission='Transmission', deluge='Deluge', slskd='slskd', whisparr2='Whisparr v2',
             chaptarr='Chaptarr')


def linked(value):
    return isinstance(value, str) and value.startswith(PREFIX)


def _id(area, slot):
    return area + '-' + digest([area, slot])[:24]


def _decode(ops, entry):
    return ops.decode(entry.encode('ascii'))


@dataclass(repr=False)
class Profile:
    area: str
    slot: str
    kind: str
    url: str
    secret: str
    stamp: str
    user: str = ''
    scope: str = ''
    title: str = ''
    native: str = ''
    signature: str = ''
    allowed: bool = True
    removable: bool = True
    plain: bool = False
    category: str = ''

    @property
    def id(self):
        return _id(self.area, self.slot)

    @property
    def label(self):
        return ' · '.join(filter(None, (AREA[self.area], NAMES.get(self.kind, self.kind),
                                        music_care.safe(self.title) if self.title else '')))

    @property
    def address(self):
        parts = urlsplit(self.url)
        return parts.scheme + '://' + parts.netloc

    def binding(self):
        return dict(area=self.area, kind=self.kind, url=self.url, user=self.user, scope=self.scope,
                    category=self.category,
                    name=self.title if self.area in ('queue', 'client') else '')

    def credential(self, ops):
        if not self.allowed or linked(self.secret):
            raise Review(CHANGED)
        value = self.secret if self.plain else _decode(ops, self.secret)
        if (not isinstance(value, str) or not value or not value.isprintable()
                or len(value) > 4096 or value.startswith('$' + '{')):
            raise Review(CHANGED)
        return value


def _rows(ops, file, columns, keys=None):
    path = ops.root / file
    if path.is_symlink():
        raise Review('Ungültiger Speicherort.')
    if not pgmodules31.present(path):
        return {}
    with closing(pgmodules31.open_db(path, read=True, timeout=4)) as db:
        if keys is None:
            return dict(db.execute('SELECT service,payload FROM profiles').fetchall())
        sql = 'SELECT ' + columns + ' FROM meta WHERE ' + columns.split(',')[0]
        rows = db.execute(sql + ' IN (' + ','.join('?' for _ in keys) + ')', keys)
        return {k: json.loads(v) for k, v in rows.fetchall()}


def _scope(kind, row):
    return row.get('scope', '') if kind in music_care.SCOPE else ''


def _key(raw):
    # Plaintext credentials in an encrypted envelope are not themselves references.
    if isinstance(raw, dict):
        return raw.get('ref74', '')
    return '' if linked(raw) else raw


class Inventory:
    def __init__(self, ops, areas=None):
        self.ops = ops
        self.entries = {}
        self.sources = {}
        self.blocked = set()
        self.taken = set()
        self.versions = {}
        # A runtime read only needs its source and target stores. An unrelated
        # decryption failure or an unavailable catalogue must not stop a download.
        if areas is None or 'tool' in areas:
            self.arr = ops.get(arr23.CONFIG, arr23.DEFAULT)
            self._tools()
        if areas is None or 'core' in areas:
            self._core()
        if areas is None or areas & {'client', 'discovery', 'queue', 'music', 'sab'}:
            self._music()
        if areas is None or 'care' in areas:
            self._care()
        if areas is None or 'catalog' in areas:
            self._catalog()
        self.revision = digest(self.versions)

    def add(self, area, slot, kind, url, key, version, **options):
        ident = _id(area, slot)
        self.taken.add((area, slot))
        self.versions[ident] = digest(version)
        if not isinstance(key, str) or not key or not isinstance(url, str):
            return
        if area in ('core', 'tool') and linked(key):
            return
        try:
            address = origin(validate_url(url))
        except Exception:
            return
        row = Profile(area, slot, kind, address, key, digest(version), **options)
        self.entries[ident] = row
        if row.allowed and not linked(key):
            self.sources[ident] = row

    def _tools(self):
        cfg = self.arr
        self.versions['tools'] = digest([cfg['revision'], cfg.get('links', {}), cfg['services']])
        for ident, raw in arr23._instances(cfg['services']):
            kind = ident.split('/')[0]
            if ident in cfg.get('links', {}):
                continue
            if kind == 'whisparr':
                kind = 'whisparr2'
            if kind not in NAMES:
                continue
            key = raw.get('api_key') or raw.get('password')
            binding = cfg.get('sources24', {}).get(ident)
            if binding:
                try:
                    key = arr_archive24.secret(binding['source'])
                    if arr_archive24.digest(key) != binding['identity']:
                        continue
                except Exception:
                    continue
            version = cfg.get('profile_versions74', {}).get(ident, 0)
            self.add('tool', ident, kind, raw['url'], key, [raw, binding, version], user=raw.get('username', ''),
                     title=raw.get('name', ''), plain=True,
                     allowed=not raw.get('default_user') or (kind == 'jellyfin' and bool(
                         re.fullmatch('[a-fA-F0-9]{32}', str(raw['default_user'])))),
                     scope=str(raw.get('default_user') or '') if kind == 'jellyfin' else '')

    def _core(self):
        root = Path(os.getenv('ADMIN_STATE_DIR', str(self.ops.root.parent)))
        if not (root / 'control' / 'connections.enc').is_file():
            return
        try:
            key = Path(os.getenv('ADMIN_KEY_FILE', '/config/secret.key')).read_bytes()
            state, _ = ConnectionManager(root, {}, {}, key)._read()
        except Exception:
            return  # The inaccessible source is omitted. Existing links remain blocked.
        for item in state['profiles']:
            if item['kind'] == 'jellyfin' and item['active']:
                settings = item['settings']
                user = settings['user_id']
                if re.fullmatch('[a-fA-F0-9]{32}', user):
                    self.add('core', item['id'], 'jellyfin', settings['url'], item['secrets']['token'],
                             item, scope=user, plain=True)

    def _music(self):
        data = _rows(self.ops, 'music.sqlite', 'k,v',
                     ('config', 'clients', 'discovery', 'care24.profiles'))
        cfg = data.get('config') or {}
        self.versions['music'] = digest(cfg)
        if cfg.get('enabled'):
            self.blocked.update(('music', 'sab'))
        for area, kind, prefix in [('music', 'lidarr', ''), ('sab', 'sabnzbd', 'sab_')]:
            url, key = cfg.get(prefix + 'url'), cfg.get(prefix + 'secret')
            if url or key:
                proof = [url, key]
                protected = area == 'music' and bool(cfg.get('protected_tags'))
                self.add(area, kind, kind, url, key, [proof, protected, cfg.get('enabled', False)],
                         allowed=not protected, removable=not cfg.get('enabled'),
                         native=area if area == 'sab' or cfg.get('enabled') else '', signature=digest(proof))
        for slot, raw in data.get('clients', {}).items():
            # Soularr's download profile connects to slskd. Its separate
            # failed-import API does not participate in credential sharing.
            kind = 'slskd' if raw['kind'] == 'soularr' else raw['kind']
            title = 'Soularr · ' + slot if raw['kind'] == 'soularr' else slot
            self.add('client', slot, kind, raw['url'], raw['secret'], raw, title=title,
                     user=raw.get('user', ''), category=raw.get('category', ''), allowed=kind in CLIENTS,
                     removable=cfg.get('source') != slot,
                     native='client/' + slot, signature=digest(raw))
        for kind, raw in data.get('discovery', {}).items():
            if kind in DISCOVERY:
                self.add('discovery', kind, kind, raw['url'], raw.get('secret'), raw,
                         allowed=not (raw.get('include') or raw.get('monitored')),
                         scope=_scope(kind, raw), native='discovery/' + kind, signature=digest(raw))
        for slot, raw in data.get('care24.profiles', {}).items():
            self.add('queue', slot, raw['service'], raw['url'], raw['secret'], raw,
                     title=raw['name'], native='queue/' + slot if raw.get('enabled') else '',
                     category=raw.get('category', ''),
                     signature=digest(raw), allowed=not raw.get('tags'), removable=not raw.get('enabled'))

    def _care(self):
        for kind, token in _rows(self.ops, 'care22.sqlite', 'service,payload').items():
            if kind not in music_care.SERVICES:
                continue
            try:
                raw = json.loads(_decode(self.ops, token))
            except Exception:
                raw = {}
            self.add('care', kind, kind, raw.get('url'), _key(raw.get('key')), token, plain=True,
                     scope=_scope(kind, raw), native=kind, signature=digest(token),
                     allowed=not (raw.get('tags') or raw.get('users')))

    def _catalog(self):
        import catalog57
        data = _rows(self.ops, 'series22.sqlite', 'key,value', (catalog57.CUSTOM, catalog57.STATE))
        cfg = data.get(catalog57.STATE, {}).get('config', catalog57.DEFAULTS)
        self.versions['catalog'] = digest(cfg)
        active = catalog57.selected(cfg)
        for kind in ('readarr', 'chaptarr'):
            token = data.get(catalog57.CUSTOM, {}).get(kind)
            if kind in active:
                self.blocked.add('catalog/' + kind)
            if token:
                try:
                    raw = _decode(self.ops, token)
                except Exception:
                    raw = {}
                self.add('catalog', kind, kind, raw.get('url'), _key(raw.get('key')), token, plain=True,
                         removable=kind not in active)
            elif os.getenv('SERIES_' + kind.upper() + '_ORIGIN'):
                # Only the two local key-file adapters. Listenarr login can trigger an HTTP request.
                self.taken.add(('catalog', kind))
                try:
                    native = catalog_links57._native(kind)
                except Exception:
                    continue
                if native:
                    self.add('catalog', kind, kind, native.url, _key(native.key),
                             [native.url, native.key], plain=True)

    def targets(self, src):
        kind = src.kind
        items = []

        def offer(area, fields=()):
            if (src.area != area and (area in ('queue', 'client') or (area, kind) not in self.taken)
                    and area not in self.blocked and area + '/' + kind not in self.blocked):
                items.append(dict(id=area, label=AREA[area], fields=[
                    dict(key=k, label=title, required=required) for k, title, required in fields]))

        scope = [('scope', music_care.SCOPE[kind], True)] if kind in music_care.SCOPE and not src.scope else []
        if kind in music_care.SERVICES and not (kind == 'jellyfin' and src.scope
                                               and not re.fullmatch('[a-fA-F0-9]{32}', src.scope)):
            offer('care', scope)
        if kind in DISCOVERY:
            offer('discovery', scope)
        if kind == 'lidarr':
            offer('music')
        if kind == 'sabnzbd':
            offer('sab')
        if kind in CLIENTS:
            offer('client', [('name', 'Clientname', True), ('category', 'Kategorie', kind != 'slskd'),
                             ('prefix', 'Downloadpfad (Standard /downloads)', False)])
        if kind in care24_rules.APPS and not any(
                p.area == 'queue' and p.url.casefold() == src.url.casefold() for p in self.entries.values()):
            offer('queue', [('name', 'Instanzname', True), ('category', 'Kategorie', True)])
        if kind in ('readarr', 'chaptarr'):
            try:
                catalog_links57._address(src.url)
            except Exception:
                pass
            else:
                offer('catalog')
        if (src.native and kind in arr23.SURFACE['services'] and kind not in self.arr['services']
                and not src.scope and kind not in ('plex', 'jellyfin')):
            offer('tool')
        return items

    def match(self, marker):
        ref = _decode(self.ops, marker[len(PREFIX):])
        src = self.sources.get(ref['source'])
        destinations = [p for p in self.entries.values() if p.secret == marker]
        if (not src or src.stamp != ref['stamp'] or len(destinations) != 1
                or destinations[0].binding() != ref['target'] or src.url != destinations[0].url
                or src.kind != destinations[0].kind or src.area == destinations[0].area):
            raise Review(CHANGED)
        return src

    def links(self):
        for row in self.entries.values():
            if not linked(row.secret):
                continue
            try:
                src = self.match(row.secret)
            except Exception:
                src = None
            yield dict(id=row.id, kind=row.kind, label=row.label, address=row.address,
                       source=src.id if src else '', labelSource=src.label if src else 'Quelle prüfen',
                       valid=bool(src), removable=row.removable)
        for kind, link in self.arr.get('links', {}).items():
            src = next((p for p in self.sources.values() if p.native == link['source']), None)
            raw = self.arr['services'].get(kind, {})
            valid = bool(src and src.signature == link['signature'] and src.kind == kind
                         and src.url == raw.get('url'))
            yield dict(id=_id('tool', kind), kind=kind, label=AREA['tool'] + ' · ' + NAMES.get(kind, kind),
                       address=src.address if valid else '', source=src.id if src else '',
                       labelSource=src.label if src else 'Quelle prüfen', valid=valid, removable=True)


def unseal(ops, token, *, expected=None):
    if not linked(token):
        return _decode(ops, token)
    try:
        ref = _decode(ops, token[len(PREFIX):])
        target = ref['target']
        if expected is not None:
            if any(target.get(key) != value for key, value in expected.items()):
                raise Review(CHANGED)
        areas = {ref['source'].split('-', 1)[0], target['area']}
        src = Inventory(ops, areas).match(token)
        if src.area == 'tool':
            # Keep the originating adapter's private-HTTP rule even for music clients.
            arr23._media({'media_allowed': lambda: True},
                         dict(enabled=True, services={src.kind: dict(url=src.url)}))
        elif src.area == 'core':
            validate_url(src.url, resolve=True)
        return src.credential(ops)
    except Exception:
        raise Review(CHANGED) from None


def public(store):
    try:
        inv = Inventory(store)
        sources = []
        for src in inv.sources.values():
            targets = inv.targets(src)
            if targets:
                sources.append(dict(id=src.id, kind=src.kind, label=src.label,
                                    address=src.address, targets=targets))
        # Never publish a plain digest over low-entropy passwords.
        return dict(revision=store.encode({'profiles74': inv.revision}).decode('ascii'),
                    sources=sources, links=list(inv.links()))
    except Exception:
        raise Review('Verbindungsprofile konnten nicht geladen werden.') from None


def _catalog(ctx, row, marker):
    import catalog57
    import series22
    with series22.database(ctx) as db:
        db.execute('BEGIN IMMEDIATE')
        state = series22.get(db, catalog57.STATE, {})
        saved = series22.get(db, catalog57.CUSTOM, {})
        kind = row.kind
        if kind in catalog57.selected(state.get('config', catalog57.DEFAULTS)):
            raise Review('Zuerst Quelle, Ziel und Schutz im Buchkatalog abwählen.')
        if marker:
            if kind in saved:
                raise Review(CHANGED)
            saved[kind] = ctx['seal'](dict(url=row.url, key=dict(ref74=marker)))
        else:
            if row.stamp != digest(saved.get(kind)):
                raise Review(CHANGED)
            del saved[kind]
        series22.put(db, catalog57.CUSTOM, saved)
        series22.put(db, catalog57._base(kind), None)
        state.setdefault('views', {}).pop(kind, None)
        catalog57._save(db, state)
        db.commit()


def _music(ctx, row, marker, fields, revision):
    import care24
    import music22
    import music_clients
    import music_discovery
    with music22.database(ctx) as db:
        db.db.execute('BEGIN IMMEDIATE')
        if Inventory(ctx['ops']).revision != revision:
            raise Review(CHANGED)

        def seal(placeholder):
            if placeholder != 'ref74' or not marker:
                raise Review(CHANGED)
            return marker

        local = dict(ctx, seal=seal)
        if row.area in ('music', 'sab'):
            prefix = 'sab_' if row.area == 'sab' else ''
            args = {prefix + 'url': row.url if marker else '', prefix + 'key': 'ref74' if marker else ''}
            if row.area == 'music':
                args.update(gate_confirmed=False, sole_owner=False)
            music22.configure(db, args, local)
        elif row.area == 'client':
            if marker and row.title in db.get('clients', {}):
                raise Review('Dieser Clientname ist bereits belegt.')
            args = dict(fields, name=row.title, url=row.url, kind=row.kind, user=row.user,
                        key='ref74', remove=not marker)
            music_clients.configure(db, local, args)
        elif row.area == 'discovery':
            args = dict(source=row.kind, key='ref74', scope=row.scope, url=row.url, forget=not marker)
            music_discovery.configure(db, local, args)
        elif row.area == 'queue':
            if marker:
                care24.handle(db, local, 'save', dict(fields, url=row.url, service=row.kind, key='ref74'))
            else:
                care24.handle(db, local, 'delete', dict(id=row.slot, revision=row.stamp, confirm=True))
        else:
            raise Review(CHANGED)
        db.db.commit()


def _write(inv, ctx, row, marker='', fields=None, source=None):
    if row.area == 'tool':
        data = dict(revision=inv.arr['revision'])
        if marker:
            arr23.handle('connect', dict(data, source=source.native, signature=source.signature), ctx)
        else:
            arr23.handle('remove', dict(data, id=row.kind), ctx)
    elif row.area == 'catalog':
        _catalog(ctx, row, marker)
    elif row.area == 'care':
        if marker:
            def seal(text):
                value = json.loads(text)
                if value['key'] != 'ref74':
                    raise Review(CHANGED)
                value['key'] = dict(ref74=marker)
                return ctx['seal'](json.dumps(value, sort_keys=True))
            music_care.configure(dict(ctx, seal=seal), dict(service=row.kind, url=row.url,
                                                           scope=row.scope, key='ref74'))
        else:
            music_care.configure(ctx, dict(service=row.kind, revision=row.stamp, remove=True))
    else:
        _music(ctx, row, marker, fields or {}, inv.revision)


def _handle(action, payload, store):
    from runtime22 import context
    if not isinstance(payload, dict) or payload.get('confirm') is not True:
        raise Review('Verknüpfung ausdrücklich bestätigen.')
    inv = Inventory(store)
    if _decode(store, payload['revision']) != {'profiles74': inv.revision}:
        raise Review(CHANGED)
    ctx = context(store)
    if action == 'unlink' and set(payload) == {'id', 'revision', 'confirm'}:
        link = next((x for x in inv.links() if x['id'] == payload['id']), None)
        if not link or not link['removable']:
            raise Review('Profil zuerst im Zielmodul abwählen oder deaktivieren.')
        row = inv.entries.get(link['id']) or Profile('tool', link['kind'], link['kind'], '', '', '')
        _write(inv, ctx, row)
        return
    if action != 'link' or set(payload) - {'revision', 'confirm', 'source', 'target', 'fields'}:
        raise Review('Ungültige Verknüpfung.')
    src = inv.sources[payload['source']]
    target = next(item for item in inv.targets(src) if item['id'] == payload['target'])
    fields = payload.get('fields', {})
    if not isinstance(fields, dict) or set(fields) - {f['key'] for f in target['fields']}:
        raise Review('Nur die angezeigten Felder ausfüllen.')
    for spec in target['fields']:
        value = fields.get(spec['key'], '')
        if not isinstance(value, str) or not value.isprintable() or spec['required'] and not value.strip():
            raise Review('Bitte alle Pflichtfelder ausfüllen.')
    fields = {k: v.strip() for k, v in fields.items() if v.strip()}
    area = target['id']
    key = src.credential(store)
    if area in ('queue', 'music', 'sab', 'client') and len(key) > 1024:
        raise Review('Zugang für das Zielprogramm ungeeignet.')
    if src.kind not in PASSWORDS and (not key.isascii() or ' ' in key):
        raise Review('API-Schlüssel für das Zielprogramm ungeeignet.')
    row = Profile(area, src.kind, src.kind, src.url, '', '', title=fields.get('name', ''),
                  category=fields.get('category', ''),
                  scope=src.scope or fields.get('scope', ''), user=src.user if area == 'client' else '')
    marker = PREFIX + ctx['seal'](dict(source=src.id, stamp=src.stamp, target=row.binding()))
    _write(inv, ctx, row, marker, fields, src)


def handle(action, payload, store):
    try:
        _handle(action, payload, store)
    except Review:
        raise
    except Exception:
        raise Review(CHANGED) from None
    return public(store)


def tool_sources(db):
    """Private rows for native arr23 links. Transmit only the public fields in arr23._sources."""
    result = {}
    for slot, profile in db.get('clients', {}).items():
        if (profile.get('kind') in CLIENTS & arr23.SURFACE['services'].keys()
                and profile.get('secret') and not linked(profile['secret'])):
            result['client/' + slot] = dict(kind=profile['kind'], url=profile['url'],
                    title=AREA['client'] + ' · ' + music_care.safe(slot), signature=digest(profile),
                    user=profile.get('user', ''), secret=profile['secret'])
    for kind, profile in db.get('discovery', {}).items():
        if (kind in ('radarr', 'sonarr') and profile.get('secret') and not linked(profile['secret'])
                and not profile.get('include') and not profile.get('monitored')):
            result['discovery/' + kind] = dict(kind=kind, url=profile['url'],
                    title=AREA['discovery'], signature=digest(profile), secret=profile['secret'])
    url, key = db.config.get('sab_url'), db.config.get('sab_secret')
    if url and key and not linked(key):
        result['sab'] = dict(kind='sabnzbd', url=url, title=AREA['sab'],
                             signature=digest([url, key]), secret=key)
    return result
