"""MinusPod native delivery, independent of the PinePods progress bridge.

Protocol references: ttlequals0/MinusPod v2.107.3 openapi.yaml,
src/audiobookshelf_sync.py and advplyr/audiobookshelf v3.0.1
server/controllers/LibraryItemController.js. Never download media here.
"""
from collections import Counter, defaultdict
from contextlib import closing, contextmanager
from datetime import datetime
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import time
from urllib.parse import parse_qsl, urlsplit

from abs_client import ABSClient, RequestError
from admin_store import stamp
from connection_manager import validate_url
from minuspod27 import MinusPodClient, MinusPodError
from operations22 import digest
import podcast27 as pod

Notice = pod.Notice
API = '/settings/audiobookshelf'
STORE = 'minusabs74'
SWITCH = {'subscribed': 'syncSubscribed', 'youtube': 'syncYoutube', 'local': 'syncLocal'}
FLAGS = ('enabled', *SWITCH.values(), 'updateMaxEpisodes', 'enforceEpisodeLimit', 'removeOnDelete')
FIELDS = (*FLAGS, 'address', 'maxEpisodesToKeep', 'libraryId', 'folderId')
SYNC_COUNTS = ('created', 'pushed', 'updated', 'removed', 'trimmed')
CHANGED = 'Die Einstellungen oder die Zuordnung haben sich geändert. Bitte neu laden.'
TARGET = 'Für die Übergabe einen eigenen Audiobookshelf-Adminschlüssel in MinusPod hinterlegen.'
BAD = 'Ungültige oder unvollständige Antwort. Bitte die Serverversionen prüfen.'
UNCLEAR = ('Auftrag nicht vollständig bestätigt. Stand bei MinusPod und Audiobookshelf prüfen. '
           'Es wird nichts automatisch wiederholt.')
BLOCKERS = {
    'base_url_unset': 'Die in MinusPod konfigurierte Feedadresse fehlt oder ist nicht erreichbar.',
    'not_configured': 'Server, Schlüssel, Podcastbibliothek und Ordner in MinusPod prüfen.',
    'invalid_server_url': 'Die gespeicherte Serveradresse ist ungültig.',
    'token_unreadable': 'MinusPod kann den gespeicherten Schlüssel nicht lesen.',
    'token_refused': 'Audiobookshelf hat den Adminschlüssel abgelehnt.',
    'server_redirected': 'Eine Weiterleitung verhindert den Zugriff. Endadresse eintragen.',
    'server_unreachable': 'MinusPod erreicht Audiobookshelf nicht.',
    'culvert_inactive': 'Als Quelle ist Culvert ausgewählt, aber die Verbindung ist inaktiv.',
    'library_missing': 'Die ausgewählte Bibliothek wurde nicht gefunden.',
    'disabled': 'Die Übergabe ist ausgeschaltet.',
}


def need(ok, message=BAD):
    if not ok:
        raise Notice(message)


def exact(obj, *fields):
    need(isinstance(obj, dict) and set(obj) == set(fields), 'Bitte die Eingaben prüfen.')


def number(n, upper=10**10):
    need(type(n) is int and 0 <= n <= upper)
    return n


def ident(value):
    need(isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,200}', value))
    return value


def label(value, fallback, private=()):
    # Never render foreign markup, URLs, credentials or arbitrary diagnostics.
    if (isinstance(value, str) and 0 < len(value) <= 140 and value.isprintable()
            and re.fullmatch(r"[\w .,()'&+!–—-]+", value)
            and not re.search(r'(?i)mp_|token|bearer|apikey|[\w-]{25,}', value)
            and not any(part and part in value for part in private)):
        return value
    return fallback


def safe_date(value):
    if isinstance(value, str) and re.fullmatch(r'[0-9T: +.Z-]{10,40}', value):
        try:
            return datetime.fromisoformat(value.replace('Z', '+00:00')).isoformat()
        except ValueError:
            pass
    return None


def reason(status):
    for key in ('blockedReason', 'warning', 'lastError'):
        if status.get(key):
            return BLOCKERS.get(str(status[key]).split(':')[0], 'MinusPod meldet ein Problem. Dort das Protokoll prüfen.')
    return ''


def server(value):
    need(isinstance(value, str) and value, 'Serveradresse fehlt.')
    try:
        # The ABS origin is resolved from MinusPod's network, not ours.
        return validate_url(value).rstrip('/')
    except ValueError:
        raise Notice('HTTP(S)-Serveradresse ohne Zugang, Parameter oder Fragment angeben.') from None


def origin(value):
    p = urlsplit(server(value))
    return p.scheme + '://' + p.netloc


class Minus(MinusPodClient):
    """Fixed routes, no redirects and no untrusted error body in exceptions."""
    def call(self, method, path=API, body=None, params=None):
        self.session.cookies.clear()
        with self.session.request(method, self.base_url + '/api/v1' + path,
                                  headers={'Authorization': 'Bearer ' + self._token, 'Accept': 'application/json'},
                                  json=body, params=params, timeout=(5, 40), stream=True,
                                  verify=True, allow_redirects=False) as response:
            if response.status_code in (401, 403):
                raise Notice('MinusPod hat den API-Zugang abgelehnt.')
            if response.status_code == 429:
                raise Notice('Zu viele Prüfungen. Bitte eine Minute warten.')
            if response.status_code == 409:
                raise Notice('MinusPod meldet einen laufenden Auftrag oder eine Speichersperre.')
            need(response.status_code == 200, 'MinusPod konnte die Anfrage nicht bestätigen. Version und Zugang prüfen.')
            raw = bytearray()
            for chunk in response.iter_content(65536):
                need(len(raw) + len(chunk) <= self.MAX_BODY)
                raw.extend(chunk)
        data = json.loads(raw)
        need(isinstance(data, dict))
        return data

    def settings(self):
        data = self.call('GET')
        out = {k: data[k] for k in (*FIELDS, 'serverUrl', 'apiKeyConfigured', 'feedAuthEnabled')}
        validate_settings(out)
        if out['serverUrl']:
            out['serverUrl'] = server(out['serverUrl'])
        need(isinstance(out['serverUrl'], str))
        for key in ('apiKeyConfigured', 'feedAuthEnabled'):
            need(type(out[key]) is bool)
        s = data['status']
        need(s['state'] in ('off', 'pending', 'blocked', 'error', 'idle'))
        summary = dict(state=s['state'], issue=reason(s),
                       **{k: safe_date(s.get(k)) for k in ('enabledAt', 'lastSuccessAt', 'nextAttemptAt')},
                       **{k: number(s['counts'][k]) for k in ('podcasts', 'episodes')})
        return out, summary

    def probe(self, body):
        result = self.call('POST', API + '/test', body)
        need(result.get('ok') is True and result.get('reachable') is not False,
             'MinusPod konnte den ABS-Adminzugang nicht bestätigen. Ziel, Netzwerk und Schlüssel prüfen.')

    def libraries(self):
        raw = self.call('GET', API + '/libraries')['libraries']
        need(isinstance(raw, list) and len(raw) <= 1000)
        libraries = {}
        for lib in raw:
            key = ident(lib['id'])
            need(key not in libraries and isinstance(lib['folders'], list))
            folders = [ident(f['id']) for f in lib['folders']]
            need(len(folders) == len(set(folders)) <= 1000)
            libraries[key] = dict(name=label(lib.get('name'), 'Podcastbibliothek'), folders=folders)
        return libraries

    def inventory(self):
        raw = self.call('GET', '/feeds')
        rows = raw['feeds']
        need(isinstance(rows, list) and len(rows) <= 10000 and number(raw['total']) == len(rows)
             and number(raw['page']) == 1 and number(raw['totalPages']) == 1 and number(raw['offset']) == 0)
        result = {}
        for row in rows:
            slug = ident(row['slug'])
            need(slug not in result)
            if row['feedType'] == 'recents':
                continue
            need(row['feedType'] in SWITCH and type(row['audiobookshelfSyncExcluded']) is bool)
            result[slug] = {k: row.get(k) for k in ('slug', 'feedType', 'title', 'feedUrl',
                                                     'remoteFeedUrl', 'sourceUrl', 'audiobookshelfSyncExcluded')}
        return result

    def episodes(self, slug):
        episodes, total = {}, None
        while True:
            page = self.call('GET', '/feeds/' + ident(slug) + '/episodes',
                             params=dict(status='processed', limit=500, offset=len(episodes)))
            rows = page['episodes']
            need(isinstance(rows, list) and len(rows) <= 500 and number(page['offset']) == len(episodes))
            size = number(page['total'], 10000)
            need(total is None or total == size)
            total = size
            for row in rows:
                key = ident(row['episodeId'])
                need(key not in episodes and row.get('feedSlug', slug) in (None, slug))
                episodes[key] = row.get('title')
            if len(episodes) == size:
                return episodes
            need(rows and len(episodes) < size)


def validate_settings(cfg):
    need(all(type(cfg[k]) is bool for k in FLAGS))
    number(cfg['maxEpisodesToKeep'], 1000)
    need(cfg['address'] in ('local', 'remote'))
    for k in ('libraryId', 'folderId'):
        if cfg[k] != '':
            ident(cfg[k])


def _save(store, current, action):
    with store.db() as db:
        db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)', (STORE, store.encode(current)))
        db.execute('INSERT INTO audit(at,kind,detail) VALUES (?,?,?)',
                   (stamp(), STORE, json.dumps(dict(action=action))))


def access(store, current):
    if current.get('profile'):
        return current['profile']
    existing = pod._read(store, 'minuspod')
    if existing.get('enabled') and existing.get('secret'):
        return dict(url=existing['url'], secret=existing['secret'])
    return {}


def local(store, current):
    p = access(store, current)
    last = current.get('last') if current.get('lastScope') == digest(p) else None
    return dict(configured=bool(p), dedicated=bool(current.get('profile')), host=origin(p['url']) if p else '',
                paused=store.paused(), pending=current.get('pending'), last=last)


@contextmanager
def personal(store, cfg, missing):
    """Never borrow MinusPod's admin key for Books & Audio or vice versa."""
    try:
        private = store.decode((store.control / 'connections.enc').read_bytes())
        settings, creds = private['effective_config'], private['effective_credentials']
        p = settings['podcasts']
        root = Path(os.getenv('BA22_CONFIG', '/installation/current'))
        host = json.loads((root / 'config.json').read_bytes()).get('podcasts', {})
        for k in ('expected_abs_username', 'expected_abs_user_id'):
            if k in host:
                p.setdefault(k, host[k])
        p['feed_routes'] = host.get('feed_routes', [])
        pod.merge_approved(store, settings)
        p['feed_routes'] = p.get('feed_routes', [])
        # An ABS-only check is always scoped to the saved personal library.
        lib = ident(p['abs_library_id'] if cfg is None else cfg['libraryId'])
        need(p.get('abs_library_id') == lib and p.get('expected_abs_username'), missing)
        token = creds['abs_token']
        endpoint = settings['abs_url']
    except Exception:
        raise Notice(missing) from None
    with closing(ABSClient(endpoint, token)) as client:
        need(client.version() == settings['abs_version'], missing)
        user = client._request('GET', '/api/me', '/api/me')
        need(user.get('username') == p['expected_abs_username']
             and (not p.get('expected_abs_user_id') or user.get('id') == p['expected_abs_user_id']), missing)
        libs = [l for l in client.libraries() if l.get('id') == lib]
        need(len(libs) == 1 and libs[0].get('mediaType') == 'podcast', missing)
        can_update = user.get('isActive') is True and (user.get('permissions') or {}).get('update') is True
        binding = digest([endpoint, user.get('id'), user['username'], token, lib, settings['abs_version'], can_update])
        yield client, p, binding, can_update


def audio_key(url):
    if isinstance(url, str):
        path = urlsplit(url).path
        match = re.search(r'/episodes/([\w-]+)/([\w-]+?)(?:-v[0-9]+)?\.[a-zA-Z0-9]+$', path, re.ASCII)
        if match:
            return match.groups()
    return None


def feed_base(url):
    # Match the exact signed URL for control. Recognize rotated keys only to warn.
    if isinstance(url, str) and url:
        value = urlsplit(url)
        if value.scheme in ('http', 'https') and value.hostname and '@' not in value.netloc:
            return value.scheme, value.netloc.lower(), value.path.rstrip('/')
    return None


def minus_source(url, proxy, *, enclosure=False):
    """Local hints only. Never fetch the URL or authorize changes from an alias."""
    try:
        base = feed_base(url)
        if not base:
            return None
        path = base[2]
        if proxy and base[:2] == proxy[:2] and path.startswith(proxy[2] + '/'):
            path = path[len(proxy[2]):]
        elif urlsplit(url).hostname.split('.')[0] != 'minuspod-rss':
            return None
        if enclosure:
            return audio_key(url)
        return bool(re.fullmatch(r'/[A-Za-z0-9_-]{1,200}', path))
    except ValueError:
        return None


def abs_row(item, key, library, proxy, fallback):
    need(item['id'] == key and item['libraryId'] == library and item['mediaType'] == 'podcast'
         and not item.get('isInvalid') and not item.get('isMissing'))
    media = item['media']
    meta = media['metadata']
    url = meta.get('feedUrl')
    auto = media.get('autoDownloadEpisodes')
    need(type(auto) is bool)
    private = set()

    def hide_credentials(address):
        if address:
            parsed = urlsplit(address)
            private.update(value for _, value in parse_qsl(parsed.query))
            private.update([parsed.username, parsed.password])

    hide_credentials(url)
    feed = bool(minus_source(url, proxy))
    episodes = Counter()
    complete = isinstance(media.get('episodes'), list) and 'feedUrl' in meta
    for episode in media.get('episodes') or []:
        address = (episode.get('enclosure') or {}).get('url')
        identity = minus_source(address, proxy, enclosure=True)
        if identity:
            hide_credentials(address)
            episodes[identity] += 1
    return dict(title=label(meta.get('title'), fallback, private), auto=auto, feed=feed,
                episodes=len(episodes), duplicate=sum(n > 1 for n in episodes.values()),
                possible=auto and bool(feed or episodes), partial=not complete)


def inspect_abs(store):
    """Observe ABS only. ABS cannot attest which service initiated a download."""
    missing = 'Persönliche ABS-Verbindung, Version, Konto und Podcastbibliothek prüfen.'
    proxy = feed_base(pod._read(store, 'minuspod').get('proxy_base'))
    with personal(store, None, missing) as (client, podcast, _, _):
        library = podcast['abs_library_id']
        items = client.inventory(library)
        need(len(items) <= 10000, 'Die Podcastbibliothek ist zu groß für den Abgleich.')
        rows = []
        started = time.monotonic()
        requests = 0
        for i, item in enumerate(items, 1):
            fallback = 'Podcast ' + str(i)
            try:
                key = ident(item['id'])
                need(item.get('libraryId', library) == library and item.get('mediaType', 'podcast') == 'podcast')
                media = item.get('media') or {}
                incomplete = (not item.get('libraryId') or not item.get('mediaType') or 'episodes' not in media
                              or 'feedUrl' not in (media.get('metadata') or {}) or 'autoDownloadEpisodes' not in media)
                if incomplete and requests < 200 and time.monotonic() - started <= 90:
                    requests += 1
                    try:
                        item = client._request('GET', '/api/items/' + key, '/api/items/{id}', params={'expanded': 1})
                    except RequestError:
                        pass  # Keep a scoped inventory flag even when episode detail is unavailable.
                rows.append(abs_row(item, key, library, proxy, fallback))
            except (ValueError, KeyError, TypeError, AttributeError):
                rows.append(dict(title=fallback, auto=None, possible=False, duplicate=0, partial=True))
        rows.sort(key=lambda r: (not r['possible'], not r['duplicate'], r['auto'] is False, r['title'].casefold()))
        return dict(total=len(rows), automatic=sum(r['auto'] is True for r in rows),
                    partial=sum(r['partial'] for r in rows),
                    unknown=sum(r['auto'] is None for r in rows), possible=sum(r['possible'] for r in rows),
                    duplicate=sum(r['duplicate'] for r in rows), rows=rows)


def detail(client, key, library, feed):
    path = '/api/items/' + ident(key)
    item = client._request('GET', path, '/api/items/{id}', params={'expanded': 1, 'include': 'downloads'})
    media = item['media']
    need(item['id'] == key and item['libraryId'] == library and item['mediaType'] == 'podcast'
         and not item.get('isInvalid') and not item.get('isMissing')
         and media['metadata']['feedUrl'] == feed, CHANGED)
    queued = item['episodeDownloadsQueued']
    running = item.get('episodesDownloading', [])
    need(isinstance(queued, list) and isinstance(running, list) and isinstance(media['episodes'], list)
         and type(media['autoDownloadEpisodes']) is bool)
    limit = media['maxEpisodesToKeep']
    waiting = [r for r in queued + running if not r.get('isFinished') and not r.get('failed')]
    return dict(auto=media['autoDownloadEpisodes'], limit=number(0 if limit is None else limit),
                episodes=media['episodes'], waiting=waiting)


def delivered(mp, feed, info, private):
    titles = mp.episodes(feed['slug'])
    ids = set(titles)
    counts = Counter()
    audio, queued = set(), set()
    for ep in info['episodes']:
        key = audio_key((ep.get('enclosure') or {}).get('url'))
        if not key or key[0] != feed['slug'] or key[1] not in ids:
            continue
        counts[key] += 1
        file = ep.get('audioFile') or {}
        meta = file.get('metadata') or {}
        size = meta.get('size')
        if (type(size) is int and size > 0 and not meta.get('isMissing') and not ep.get('isMissing')
                and not file.get('invalid') and not file.get('error')):
            audio.add(key[1])
    for row in info['waiting']:
        key = audio_key(row.get('url'))
        if key and key[0] == feed['slug'] and key[1] in ids:
            queued.add(key[1])
    sample = []
    for i, (key, title) in enumerate(titles.items(), 1):
        if i > 50:
            break
        state = ('Mehrfach vorhanden' if counts[(feed['slug'], key)] > 1 else 'Audio im Katalog' if key in audio
                 else 'Download vorgemerkt' if key in queued else 'Ohne Audionachweis')
        sample.append(dict(title=label(title, 'Folge ' + str(i), private), state=state))
    return dict(ready=len(ids), audio=len(audio), queued=len(queued - audio), sample=sample,
                duplicate=sum(n > 1 for n in counts.values()), unverified=len(ids - audio - queued))


def inspect_feeds(store, mp, cfg, target=None):
    """The native projection has counts, not a per-episode delivery journal."""
    feeds = mp.inventory()
    references = defaultdict(set)
    bases = set()
    for slug, feed in feeds.items():
        for k in ('feedUrl', 'remoteFeedUrl'):
            base = feed_base(feed[k])
            if base:
                references[base].add(slug)
                bases.add((base[0], base[1], base[2].rpartition('/')[0]))
    missing = 'Persönliche ABS-Verbindung, Version, Konto und übereinstimmende Podcastbibliothek prüfen.'
    with personal(store, cfg, missing) as (client, podcast, account, can_update):
        library = cfg['libraryId']
        routes = {r['podcast_id']: r for r in podcast['feed_routes'] if r['library_id'] == library}
        items = client.inventory(library)
        need(len(items) <= 10000, 'Die Podcastbibliothek ist zu groß für den Abgleich.')
        linked = defaultdict(list)
        unresolved = 0
        for item in items:
            key = ident(item['id'])
            if 'feedUrl' not in item.get('media', {}).get('metadata', {}):
                item = client.item(key)
                need(item.get('id') == key and item.get('libraryId') == library and item.get('mediaType') == 'podcast')
            url = item['media']['metadata'].get('feedUrl')
            base = feed_base(url)
            if not base:
                continue
            hits = references.get(base)
            if not hits:
                if (base[0], base[1], base[2].rpartition('/')[0]) in bases:
                    unresolved += 1
                continue
            for slug in hits:
                linked[slug].append((key, url, len(hits) == 1))

        report = dict(feeds=len(feeds), unmatched=unresolved, missing=0, rows=[], ambiguous=0, partial=False,
                      overlap=0, noPin=0, unlimited=0, audio=0, duplicate=0, queued=0, unverified=0, checked=0)
        started = time.monotonic()
        for slug, feed in feeds.items():
            ref = digest([account, slug, feed['feedUrl'], feed['remoteFeedUrl'], feed['sourceUrl']])
            if target and target != ref:
                continue
            pairs = linked.get(slug, [])
            kind = feed['feedType']
            excluded = feed['audiobookshelfSyncExcluded']
            push = cfg['enabled'] and cfg[SWITCH[kind]] and not excluded
            private = [v.partition('?key=')[2] for v in (feed['feedUrl'], feed['remoteFeedUrl']) if v]
            row = dict(id=ref, title=label(feed['title'], 'Podcast ' + ref[:6], private), kind=kind,
                       excluded=excluded, push=push, editable=False)
            report['rows'].append(row)
            if not pairs:
                row['problem'] = 'Keine passende ABS-Feedadresse.'
                report['missing'] += 1
                continue
            key, url, unique = pairs[0]
            if len(pairs) != 1 or not unique or url not in (feed['feedUrl'], feed['remoteFeedUrl']):
                row['problem'] = 'Mehrdeutige Zuordnung oder abweichender Feed-Schlüssel.'
                report['ambiguous'] += 1
                continue
            if report['checked'] >= 200 or time.monotonic() - started > 90:
                row['problem'] = 'Prüfgrenze erreicht. Dieser Podcast wurde nicht geprüft.'
                report['partial'] = True
                continue
            try:
                info = detail(client, key, library, url)
            except Exception:
                if target:
                    raise Notice(CHANGED) from None
                row['problem'] = 'ABS-Medien oder Downloadstatus nicht vollständig lesbar.'
                report['partial'] = True
                continue
            route = routes.get(key)
            pin = (bool(route) and route['proxy_sha256'] == hashlib.sha256(url.encode()).hexdigest()
                   and route['original_feed'] == feed['sourceUrl'])
            row.update(auto=info['auto'], limit=info['limit'], pin=pin, downloading=len(info['waiting']),
                       editable=not info['waiting'], canUpdate=can_update, overlap=bool(info['auto'] and push),
                       wrongAddress=url != feed['remoteFeedUrl' if cfg['address'] == 'remote' else 'feedUrl'])
            signature = digest([account, feed, key, url, row, cfg])
            row['revision'] = signature
            if target:
                return row, feed, key, url, account
            report['checked'] += 1
            report['overlap'] += row['overlap']
            report['unlimited'] += info['limit'] == 0
            report['noPin'] += not pin and kind == 'subscribed'
            try:
                result = delivered(mp, feed, info, private)
                row.update(result)
                for k in ('audio', 'duplicate', 'queued', 'unverified'):
                    report[k] += result[k]
            except Exception:
                row['problem'] = 'Episodenliste konnte nicht vollständig verglichen werden.'
                report['partial'] = True
        need(not target, CHANGED)
        return report


def envelope(cfg, profile):
    # Hidden credentials and feed URLs never enter the response.
    return digest([profile, cfg])


def refresh(store, current, mp, profile, compare):
    cfg, status = mp.settings()
    result = local(store, current)
    result.update(settings={k: cfg[k] for k in (*FIELDS, 'apiKeyConfigured', 'feedAuthEnabled')},
                  server=origin(cfg['serverUrl']) if cfg['serverUrl'] else '',
                  status=status, revision=envelope(cfg, profile), libraries={})
    if cfg['apiKeyConfigured'] and cfg['serverUrl']:
        try:
            result['libraries'] = mp.libraries()
        except Notice as ex:
            result['libraryIssue'] = str(ex)
        if cfg['folderId'] not in result['libraries'].get(cfg['libraryId'], {}).get('folders', []):
            result.setdefault('libraryIssue', 'Bibliothek und Zielordner noch nicht bestätigt.')
    else:
        result['libraryIssue'] = TARGET
    if compare and 'libraryIssue' not in result:
        try:
            result['report'] = inspect_feeds(store, mp, cfg)
        except Notice as ex:
            result['comparisonIssue'] = str(ex)
        except Exception:
            result['comparisonIssue'] = 'Podcastbibliothek oder Episoden nicht vollständig lesbar. Bitte erneut prüfen.'
    return result


def connection(body):
    exact(body, 'kind', 'url', 'secret')
    need(isinstance(body['secret'], str) and re.fullmatch(r'mp_[A-Za-z0-9_-]{43}', body['secret']),
         'Bitte ein gültiges MinusPod-API-Token angeben.')
    return dict(url=server(body['url']), secret=body['secret'])


def credentials(cfg, body):
    exact(body, 'kind', 'serverUrl', 'apiKey', 'revision')
    value = body['serverUrl']
    need(isinstance(value, str))
    destination = server(value) if value else cfg['serverUrl']
    key = body['apiKey']
    need(destination and isinstance(key, str), TARGET)
    need(key or (destination == cfg['serverUrl'] and cfg['apiKeyConfigured']),
         'Bei einem anderen Server den eigenen ABS-Adminschlüssel erneut angeben.')
    payload = dict(serverUrl=destination)
    if key:
        need(re.fullmatch(r'[!-~]{1,8192}', key), 'Bitte den ABS-Schlüssel prüfen.')
        payload['apiKey'] = key
    return payload


def library(mp, cfg):
    need(cfg['serverUrl'] and cfg['apiKeyConfigured'], TARGET)
    libraries = mp.libraries()
    need(cfg['folderId'] and cfg['folderId'] in libraries.get(cfg['libraryId'], {}).get('folders', []),
         'Podcastbibliothek und Ordner aus der aktuellen Liste auswählen.')


def risk(cfg):
    warnings = []
    if cfg['enforceEpisodeLimit']:
        warnings.append('MinusPod darf ältere zugestellte Folgen samt Dateien gemäß dem jeweiligen ABS-Limit löschen. '
                        'Der Hörstand wird nicht berücksichtigt. Das ABS-Administratorkonto benötigt Löschrechte.')
    if cfg['removeOnDelete']:
        warnings.append('Ein in MinusPod gelöschter Feed kann den ABS-Eintrag entfernen. Die Dateien bleiben erhalten.')
    if cfg['updateMaxEpisodes']:
        warnings.append('Bestehende ABS-Grenzen können überschrieben werden. Auch 0 wird übertragen und hebt Grenzen auf.')
    return warnings


def plan(store, current, mp, profile, body, cfg, status):
    kind = body['kind']
    need(body.get('revision') == envelope(cfg, profile), CHANGED)
    if kind == 'target':
        change = credentials(cfg, body)
        need(change['serverUrl'] != cfg['serverUrl'] or 'apiKey' in change, 'Keine Änderung am Zugang.')
        warnings = risk(cfg)
        if change['serverUrl'] != cfg['serverUrl']:
            need(not cfg['enabled'], 'Vor dem Serverwechsel die native Übergabe ausschalten.')
            change.update(libraryId='', folderId='')
            if cfg['serverUrl']:
                warnings.append('Serverwechsel setzt das Übergabeprotokoll zurück. Bibliothek und Ordner danach neu auswählen.')
        mp.probe({k: v for k, v in change.items() if k in ('serverUrl', 'apiKey')})
        return change, ['Adminzugang in MinusPod für ' + origin(change['serverUrl']) + ' speichern.'], warnings
    if kind == 'clear':
        exact(body, 'kind', 'revision')
        need(not cfg['enabled'], 'Die Übergabe zuerst ausschalten.')
        return {'apiKey': ''}, ['Den gespeicherten ABS-Adminschlüssel in MinusPod entfernen.'], ['Der Zugang entfällt.']
    if kind == 'settings':
        exact(body, 'kind', 'revision', 'settings')
        proposed = body['settings']
        exact(proposed, *FIELDS)
        validate_settings(proposed)
        change = {k: proposed[k] for k in FIELDS if proposed[k] != cfg[k]}
        need(change, 'Keine geänderten Einstellungen.')
        changes_target = bool({'libraryId', 'folderId'} & set(change))
        if proposed['enabled'] or changes_target:
            library(mp, dict(cfg, **change))
        if proposed['enabled']:
            mp.probe({})
            need(any(proposed[k] for k in SWITCH.values()), 'Mindestens eine Feedart auswählen.')
        warnings = risk(proposed)
        if 'libraryId' in change and cfg['libraryId']:
            warnings.append('Ein Bibliothekswechsel setzt das Übergabeprotokoll zurück und kann neue Podcasts anlegen. '
                            'Bestehende Dateien werden nicht umgezogen.')
        if 'enabled' in change:
            warnings.append('Erneutes Einschalten setzt den Startzeitpunkt. Während einer Pause fertige Folgen werden übersprungen.')
        if proposed['enabled'] and any(k in change for k in ('address','enabled',*SWITCH.values())):
            warnings.append('Neue und bestehende ABS-Podcasts können zusätzlich selbständig laden. Danach Downloads vergleichen.')
        titles = dict(enabled='Übergabe', syncSubscribed='Abos', syncYoutube='YouTube', syncLocal='Lokale Feeds',
                      updateMaxEpisodes='Bestehende Grenzen aktualisieren', enforceEpisodeLimit='Dateilöschung',
                      removeOnDelete='Katalogentfernung', libraryId='Bibliothek', folderId='Ordner',
                      address='Feedadresse', maxEpisodesToKeep='Aufbewahrung')
        def display(val):
            if isinstance(val, bool):
                return 'an' if val else 'aus'
            return {'local': 'MinusPod', 'remote': 'Culvert', 0: 'unbegrenzt', '': 'nicht gesetzt'}.get(val, str(val))
        lines = [titles[k] + ' · ' + display(cfg[k]) + ' → ' + display(v) for k, v in change.items()]
        if proposed['enabled']:
            lines.append('Das Speichern kann unmittelbar einen Lauf auslösen.')
        return change, lines, warnings
    if kind == 'sync':
        exact(body, 'kind', 'revision')
        need(cfg['enabled'], 'Die Übergabe ist ausgeschaltet.')
        need(status['state'] != 'blocked', status['issue'] or 'Die Übergabe ist blockiert.')
        library(mp, cfg)
        mp.probe({})
        return {}, ['Einmal alle freigegebenen Feeds synchronisieren. Neue Podcasts und Downloads können entstehen.'], risk(cfg)
    need(kind == 'feed', 'Aktion unbekannt.')
    exact(body, 'kind', 'revision', 'id', 'mode', 'limit', 'feedRevision')
    need(body['mode'] in ('push', 'abs', 'manual', 'keep') and isinstance(body['id'], str) and body['id'])
    limit = number(body['limit'], 1000)
    library(mp, cfg)
    row, feed, key, url, account = inspect_feeds(store, mp, cfg, body['id'])
    need(row['revision'] == body['feedRevision'], CHANGED)
    need(row['editable'], 'Zuerst laufende Downloads abwarten.')
    mode = body['mode']
    if mode == 'push':
        need(cfg['enabled'] and cfg[SWITCH[row['kind']]] and not row['wrongAddress']
             and status['state'] not in ('blocked', 'error') and not status['issue'],
             'Native Übergabe, Adresswahl und Feedart prüfen.')
    exclude = mode != 'push' if mode != 'keep' else row['excluded']
    auto = mode == 'abs' if mode != 'keep' else row['auto']
    updates = {}
    if auto != row['auto']:
        updates['autoDownloadEpisodes'] = auto
    if limit != row['limit']:
        updates['maxEpisodesToKeep'] = limit
    need(not updates or row['canUpdate'], 'Dem persönlichen ABS-Konto fehlt das Änderungsrecht.')
    need(exclude != row['excluded'] or updates, 'Keine Änderung für diesen Feed.')
    warnings = risk(cfg)
    if 'maxEpisodesToKeep' in updates and limit:
        warnings.append('Das ABS-Limit kann bei folgenden Downloads ältere Audiodateien entfernen.')
    if auto and not row['auto']:
        warnings.append('Audiobookshelf kann beim nächsten RSS-Abruf selbständig Dateien laden.')
    text = ['Für „' + row['title'] + '“ die Downloadregeln ändern.']
    if exclude != row['excluded']:
        text.append('MinusPod-Übergabe für diesen Feed ' + ('ausschließen.' if exclude else 'zulassen.'))
    if 'autoDownloadEpisodes' in updates:
        text.append('ABS-Autodownload ' + ('einschalten.' if auto else 'ausschalten.'))
    if 'maxEpisodesToKeep' in updates:
        text.append('ABS-Aufbewahrung auf ' + (str(limit) + ' Folgen.' if limit else 'unbegrenzt.') )
    return dict(feed=feed, key=key, url=url, account=account, updates=updates, exclude=exclude, row=row), text, warnings


def write_feed(store, mp, cfg, step):
    """Switch off the old downloader first. Never compensate an unclear write."""
    feed = step['feed']
    slug = ident(feed['slug'])
    row = step['row']
    changes = step['updates']
    excluded = step['exclude']

    def change_minus():
        live = mp.inventory()[slug]
        need(live == feed and not store.paused(), CHANGED)
        mp.call('PATCH', '/feeds/' + slug, {'audiobookshelfSyncExcluded': excluded})
        need(mp.inventory()[slug] == dict(feed, audiobookshelfSyncExcluded=excluded), UNCLEAR)

    with personal(store, cfg, CHANGED) as (client, _, account, can_update):
        need(account == step['account'] and (not changes or can_update), CHANGED)
        if excluded and not row['excluded']:
            change_minus()
        if changes:
            key = step['key']
            before = detail(client, key, cfg['libraryId'], step['url'])
            need(not before['waiting'] and before['auto'] == row['auto'] and before['limit'] == row['limit']
                 and not store.paused(), CHANGED)
            reply = client._request('PATCH', '/api/items/' + ident(key) + '/media',
                                    '/api/items/{id}/media', payload=changes)
            need(reply.get('updated') is True, UNCLEAR)
            after = detail(client, key, cfg['libraryId'], step['url'])
            need(after['auto'] == changes.get('autoDownloadEpisodes', row['auto'])
                 and after['limit'] == changes.get('maxEpisodesToKeep', row['limit']), UNCLEAR)
        if not excluded and row['excluded']:
            change_minus()
    return {'ok': True}


def write(store, mp, cfg, kind, change):
    if kind == 'feed':
        return write_feed(store, mp, cfg, change)
    if kind == 'sync':
        result = mp.call('POST', API + '/sync', {})
        need(type(result['ran']) is bool and type(result['ok']) is bool)
        ok = result['ran'] and result['ok']
        return dict(ok=ok, ran=result['ran'], issue='' if ok else
                    BLOCKERS.get(str(result.get('detail')).split(':')[0], 'Lauf nicht vollständig bestätigt. Stand neu laden.'),
                    **{k: number(result[k]) for k in SYNC_COUNTS})
    mp.call('PUT', API, change)
    newer, _ = mp.settings()
    expected = dict(cfg, **change)
    if 'apiKey' in expected:
        expected['apiKeyConfigured'] = bool(expected.pop('apiKey'))
    need(newer == expected, UNCLEAR)
    if change.get('apiKey'):
        mp.probe({})
    return {'ok': True}


def authorize(store, current, action, payload, body, baseline, lines, warnings):
    """Store only a short-lived digest. A new credential stays in the dialog."""
    now = int(time.time())
    signature = digest([body, baseline, lines, warnings])
    if action == 'preview':
        ticket = secrets.token_hex(32)
        current['preview'] = dict(at=now, proof=digest(ticket), request=digest(body), signature=signature)
        _save(store, current, 'preview')
        return dict(preview=dict(token=ticket, lines=lines, warnings=warnings))
    previous = current.pop('preview', {})
    need(0 <= now - previous.get('at', 0) <= 300 and previous.get('signature') == signature
         and hmac.compare_digest(previous.get('proof', ''), digest(payload['token'])),
         'Vorschau fehlt, ist abgelaufen oder hat sich geändert. Bitte erneut prüfen.')
    need(not warnings or payload['acceptRisk'] is True, 'Die Auswirkungen bitte ausdrücklich bestätigen.')


def _handle(action, payload, store):
    current = pod._get(store, STORE)
    if action == 'state':
        exact(payload)
        return local(store, current)
    if action == 'refresh':
        if set(payload) == {'absOnly'} and payload['absOnly'] is True:
            return dict(local(store, current), absReport=inspect_abs(store))
        need(not payload or set(payload) == {'compare'} and type(payload['compare']) is bool)
    elif action in ('preview', 'test'):
        exact(payload, 'proposal')
    elif action in ('apply', 'sync'):
        exact(payload, 'proposal', 'token', 'confirm', 'acceptRisk')
        need(payload['confirm'] is True and type(payload['acceptRisk']) is bool
             and isinstance(payload['token'], str) and re.fullmatch('[a-f0-9]{64}', payload['token']),
             'Bitte zuerst die Vorschau bestätigen.')
    else:
        raise Notice('Aktion unbekannt.')
    body = payload.get('proposal', {})
    need(isinstance(body, dict))
    kind = body.get('kind')
    if action in ('apply', 'sync'):
        need((action == 'sync') == (kind == 'sync'), 'Falsche Freigabe.')
        # Reject replays and altered drafts before any network call, even a
        # read-only POST to test newly supplied credentials.
        ticket = current.get('preview', {})
        need(0 <= int(time.time()) - ticket.get('at', 0) <= 300
             and hmac.compare_digest(ticket.get('proof', ''), digest(payload['token']))
             and ticket.get('request') == digest(body), 'Vorschau fehlt oder ist veraltet. Bitte erneut prüfen.')
    if action == 'test':
        need(kind in ('access', 'target'))
    profile = access(store, current)
    if kind == 'ack':
        exact(body, 'kind')
        need(current.get('pending'), CHANGED)
        check = authorize(store, current, action, payload, body, current['pending'],
                          ['Unbestätigten Vorgang nach eigener Prüfung als kontrolliert markieren.'],
                          ['Es erfolgt kein neuer Auftrag. Ein Erfolg wird nicht unterstellt.'])
        if check:
            return check
        current.pop('pending')
        _save(store, current, 'ack')
        return local(store, current)
    if action not in ('refresh', 'test'):
        need(not current.get('pending'), UNCLEAR)
    if kind == 'forget':
        exact(body, 'kind')
        need(current.get('profile'), CHANGED)
        check = authorize(store, current, action, payload, body, profile,
                          ['Den eigenen Zugang für diese Steuerung entfernen.'],
                          ['MinusPod läuft unabhängig weiter. Ein aktives MinusPod-Profil wird wieder verwendet.'])
        if check:
            return check
        current.pop('profile')
        current.pop('last', None)
        _save(store, current, 'forget')
        return local(store, current)
    if kind == 'access':
        proposed = connection(body)
        with Minus(proposed['url'], proposed['secret']) as mp:
            mp.settings()
        if action == 'test':
            return dict(tested=True)
        check = authorize(store, current, action, payload, body, profile,
                          ['Eigene Verbindung für die Steuerung mit ' + origin(proposed['url']) + ' speichern.'], [])
        if check:
            return check
        current.update(profile=proposed)
        current.pop('last', None)
        _save(store, current, 'access')
        return local(store, current)
    need(profile, 'Zuerst einen MinusPod-API-Zugang einrichten.')
    with Minus(profile['url'], profile['secret']) as mp:
        if action == 'refresh':
            return refresh(store, current, mp, profile, payload.get('compare'))
        cfg, status = mp.settings()
        if action == 'test':
            need(body.get('revision') == envelope(cfg, profile), CHANGED)
            mp.probe(credentials(cfg, body))
            return dict(tested=True)
        change, lines, warnings = plan(store, current, mp, profile, body, cfg, status)
        baseline = [profile, cfg, change, status['enabledAt']]
        check = authorize(store, current, action, payload, body, baseline, lines, warnings)
        if check:
            return check
        need(not store.paused(), 'Die Synchronisation ist pausiert.')
        live, current_status = mp.settings()
        need(live == cfg and status['enabledAt'] == current_status['enabledAt']
             and access(store, current) == profile, CHANGED)
        current['pending'] = dict(kind=kind, at=int(time.time()), lines=lines)
        _save(store, current, 'intent-' + kind)
        try:
            result = write(store, mp, cfg, kind, change)
            current['last'] = dict(current.pop('pending'), **result)
            current['lastScope'] = digest(profile)
            _save(store, current, 'completed-' + kind if result['ok'] else 'failed-' + kind)
        except Exception:
            raise Notice(UNCLEAR) from None
        return local(store, current)


def handle(action, payload, store):
    try:
        need(isinstance(payload, dict))
        with pod._exclusive(store, STORE):
            return _handle(action, payload, store)
    except Notice:
        raise
    except MinusPodError:
        raise Notice('MinusPod-Serveradresse oder API-Token prüfen. Öffentliche Adressen benötigen HTTPS.') from None
    except RequestError:
        raise Notice('Audiobookshelf konnte die persönliche Bibliothek nicht bestätigen.') from None
    except Exception:
        raise Notice('Der Vorgang konnte nicht geprüft werden. Serverversion, Erreichbarkeit und Anmeldung prüfen.') from None
