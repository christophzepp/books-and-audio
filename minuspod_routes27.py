"""Read-only, account-scoped MinusPod proposals. No activation or media access."""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

from cryptography.fernet import InvalidToken

from abs_client import ABSClient, RequestError as ABSError
from minuspod27 import MinusPodClient, MinusPodError, route_candidates
from pinepods_client import PinepodsClient, RequestError as PineError
from operations22 import digest
from podcast_sync import _feed_route_index, identifier, title


def _inventory(cfg, credentials):
    podcasts = cfg['podcasts']
    library = identifier(podcasts['abs_library_id'])
    with closing(ABSClient(cfg['abs_url'], credentials['abs_token'])) as client:
        if client.version() != cfg['abs_version']:
            raise MinusPodError('Die freigegebene Audiobookshelf-Version hat sich geändert.')
        user = client._request('GET', '/api/me', '/api/me')
        if (not podcasts.get('expected_abs_username') or user.get('username') != podcasts['expected_abs_username']
                or (podcasts.get('expected_abs_user_id') and user.get('id') != podcasts['expected_abs_user_id'])):
            raise MinusPodError('Das Audiobookshelf-Konto stimmt nicht mit der Freigabe überein.')
        libraries = [item for item in client.libraries() if item.get('id') == library]
        if len(libraries) != 1 or libraries[0].get('mediaType') != 'podcast':
            raise MinusPodError('Die freigegebene Audiobookshelf-Podcastbibliothek fehlt.')
        rows = client.inventory(library)
        if len(rows) > 10_000:
            raise MinusPodError('Die Audiobookshelf-Podcastbibliothek ist zu groß.')
        result, names = {}, {}
        for row in rows:
            key = identifier(row.get('id'))
            if not re.fullmatch(r'[A-Za-z0-9_-]+', key) or key in result:
                raise MinusPodError('Ungültige oder mehrfache Audiobookshelf-Kennung.')
            # Some ABS versions omit metadata or libraryId on list rows.
            if (not row.get('libraryId') or not row.get('mediaType')
                    or 'feedUrl' not in row.get('media', {}).get('metadata', {})):
                row = client.item(key)
            if row.get('id') != key or row.get('libraryId') != library or row.get('mediaType') != 'podcast':
                raise MinusPodError('Audiobookshelf meldet eine abweichende Bibliothek oder Podcast-Kennung.')
            meta = row['media']['metadata']
            result[key] = meta.get('feedUrl')
            names[key] = title(meta.get('title'))
        return result, names


def personal_feeds(pine, *, fresh=False):
    """Exactly one personal non-video subscription per URL, owner checked."""
    from rpodder_catalog27 import _account, _feeds
    user = _account(pine)
    if fresh and user != pine._read_personal_id():
        raise PineError('PinePods: Das persönliche Konto hat sich geändert.')
    return {feed: (user, pod) for pod, feed in _feeds(pine, user).values()}


def _subscriptions(cfg, credentials):
    settings = cfg['pinepods']
    with closing(PinepodsClient(settings['url'], settings['username'], credentials['pinepods_password'],
                                 device_id=settings.get('device_id', 'book-progress-sync'),
                                 completion_margin_seconds=settings.get('completion_margin_seconds', 60),
                                 api_key=credentials['pinepods_api_key'],
                                 server_version=settings['server_version'])) as client:
        client._ensure_native()
        client._verify_sync_mode()
        return personal_feeds(client)


def binding(library, key, pin, personal):
    return digest([library, key, pin, personal])


def live_sources(reviewed, library, routes):
    """Read all approved GUI routes together. Never export signed proxy URLs."""
    from podcast27 import _read
    store = reviewed.store() if hasattr(reviewed, 'store') else None
    profile = _read(store, 'minuspod') if store else {}
    if not profile.get('enabled') or not profile.get('secret'):
        raise MinusPodError('Die MinusPod-Verbindung ist nicht aktiv.')
    with MinusPodClient(profile['url'], profile['secret']) as client:
        feeds = client.feeds()
    urls = {hashlib.sha256(url.encode()).hexdigest():url for item in feeds
            for url in (item.get('feedUrl'), item.get('remoteFeedUrl')) if url}
    addresses = {key:urls.get(routes[key][0]) for key in reviewed if key in routes}
    result = route_candidates(feeds, profile['proxy_base'], library, addresses)
    return {entry['podcast_id']:(entry['proxy_sha256'],entry['original_feed']) for entry in result['routes']}


def _plan(feeds, base, library, pins, subscriptions, addresses, names, scope, token, reviewed):
    proposals = route_candidates(feeds, base, library, addresses)
    issues = {entry['podcast_id']: entry['reason'] for entry in proposals['issues']}
    proposed = {entry['podcast_id']: entry for entry in proposals['routes']}
    digests, targets = {v[0] for v in pins.values()}, {v[1] for v in pins.values()}
    direct = {url for url in addresses.values() if isinstance(url, str)}
    candidates, conflicts, routes = [], [], {}
    bindings, stale = {}, []
    approved_count = 0
    for key in sorted(addresses):
        url = addresses[key]
        if not isinstance(url, str) or not url.startswith(base.rstrip('/') + '/'):
            continue
        name = names[key]
        secret = url.partition('?key=')[2]
        if ((token and token in name) or (secret and secret in name)
                or re.search(r'https?://|\b(?:key|token)=|mp_[A-Za-z0-9_-]{43}', name, re.I)):
            name = 'Podcast'
        if key in pins:
            pin = pins[key]
            if key in reviewed and key not in proposed:
                reason = issues.get(key, 'Die freigegebene MinusPod-Quelle ist nicht mehr verfügbar.')
            elif key in reviewed and (proposed[key]['original_feed'] != pin[1] or pin[1] in direct):
                reason = 'Die MinusPod-Quelle hat sich geändert oder ist bereits direkt zugeordnet.'
            elif pin[0] != hashlib.sha256(url.encode()).hexdigest():
                reason = 'Die Adresse eines freigegebenen Feeds hat sich geändert.'
            elif pin[1] not in subscriptions:
                reason = 'Der freigegebene Feed fehlt im persönlichen PinePods-Konto oder ist nicht eindeutig.'
            elif key not in reviewed or reviewed[key] == binding(library,key,pin,subscriptions[pin[1]]):
                # Host pins are independent of GUI approvals.
                approved_count += 1
                continue
            else:
                reason = 'Das persönliche Konto oder Abo muss erneut bestätigt werden.'
            if key in reviewed and key in proposed:
                row = proposed[key]
                source = row['original_feed']
                pair = row['proxy_sha256'], source
                if (source in subscriptions and source not in direct and (source == pin[1] or source not in targets)
                        and (pair[0] == pin[0] or pair[0] not in digests)
                        and not ((secret and secret in source) or (token and token in source))):
                    bindings[key] = binding(library,key,pair,subscriptions[source])
                    routes[key] = row
                    stale.append(key)
                    candidates.append(dict(id=key, title=name, host=urlsplit(source).hostname, renew=True))
        elif key in issues:
            reason = issues[key]
        else:
            row = proposed[key]
            source = row['original_feed']
            if row['proxy_sha256'] in digests or source in targets or source in direct:
                reason = 'Dieser Feed ist bereits einem anderen Podcast zugeordnet.'
            elif source not in subscriptions:
                reason = 'Der Originalfeed fehlt im persönlichen PinePods-Konto oder ist dort mehrfach vorhanden.'
            elif (secret and secret in source) or (token and token in source):
                reason = 'Der Originalfeed enthält private Zugangsdaten.'
            else:
                routes[key] = row
                bindings[key] = binding(library,key,(row['proxy_sha256'],source),subscriptions[source])
                candidates.append(dict(id=key, title=name, host=urlsplit(source).hostname))
                continue
        conflicts.append(dict(title=name, reason=reason))
    stats = dict(feeds=len(feeds), matched=approved_count + len(routes),
                 approved=approved_count, conflicts=len(conflicts))
    return dict(stats=stats, candidates=candidates, conflicts=conflicts, routes=routes, scope=scope,
                bindings=bindings, stale=stale)


def inspect_routes(store, profile):
    """Build fresh proposals for the control layer. Never send 'routes' to the UI."""
    from podcast27 import merge_approved, scope_key

    try:
        private = store.decode((store.control / 'connections.enc').read_bytes())
        cfg, creds = private['effective_config'], private['effective_credentials']
        podcasts = cfg['podcasts']
        if podcasts.get('pinepods_enabled') is not True or cfg['pinepods'].get('enabled') is not True:
            raise MinusPodError('Zuerst PinePods für den Podcast-Abgleich einrichten.')
        root = Path(os.getenv('BA22_CONFIG', '/installation/current'))
        host = json.loads((root / 'config.json').read_bytes()).get('podcasts', {})
        for key in ('expected_abs_username', 'expected_abs_user_id'):
            if key in host:
                podcasts.setdefault(key, host[key])
        # Do not use any stale feed_routes from the effective connection snapshot.
        podcasts['feed_routes'] = host.get('feed_routes', [])
        merge_approved(store, cfg)
        pins = _feed_route_index(podcasts)
        scope = scope_key(cfg)
        with MinusPodClient(profile['url'], profile['secret']) as client:
            feeds = client.feeds()
        addresses, names = _inventory(cfg, creds)
        subscriptions = _subscriptions(cfg, creds)
        return _plan(feeds, profile['proxy_base'], podcasts['abs_library_id'], pins,
                     subscriptions, addresses, names, scope, profile['secret'], podcasts.get('_reviewed72',{}))
    except MinusPodError:
        raise
    except ABSError:
        raise MinusPodError('Die Audiobookshelf-Podcastbibliothek konnte nicht gelesen werden.') from None
    except PineError:
        raise MinusPodError('Das persönliche PinePods-Konto konnte nicht bestätigt werden.') from None
    except (InvalidToken, OSError, ValueError, TypeError, KeyError, AttributeError):
        raise MinusPodError('Bitte die Podcast-Verbindungen und bisherigen Feed-Freigaben prüfen.') from None
