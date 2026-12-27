"""MinusPod 2.105.1, read-only inventory and feed route proposals.

The authenticated /api/v1/feeds response includes subscriber keys. Keep the
inventory private. Only the exact ABS URL digest is used in a feed route.
See https://github.com/ttlequals0/MinusPod/blob/df653e079f174de4d22403d48d618f0fb9be8b6a/docs/api-and-webhooks.md
"""
from __future__ import annotations

from collections import Counter
import hashlib
import json
import re
from urllib.parse import urlsplit

import requests

from pinepods_client import _private_host, _url
from podcast_sync import identifier


class MinusPodError(ValueError):
    """Fixed messages only. The body and addresses may contain credentials."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def _base(value):
    try:
        parsed = _url(value)
        if ('?' in value or '#' in value or '@' in parsed.netloc
                or not re.fullmatch(r'(?:/[a-zA-Z0-9._~-]+)*/?', parsed.path)
                or any(part in ('.', '..') for part in parsed.path.split('/'))):
            raise ValueError()
    except ValueError:
        raise MinusPodError('Ungültige MinusPod-Basisadresse.') from None
    if parsed.scheme != 'https' and not _private_host(parsed.hostname):
        raise MinusPodError('Für öffentliche MinusPod-Adressen ist HTTPS erforderlich.')
    return value.rstrip('/')


def _inventory(data):
    # With neither page nor limit, MinusPod returns one complete snapshot.
    feeds = data.get('feeds') if isinstance(data, dict) else None
    if not isinstance(feeds, list) or len(feeds) > 10_000:
        raise MinusPodError('Ungültige MinusPod-Feedliste.')
    for field, expected in (('total', len(feeds)), ('page', 1), ('totalPages', 1), ('offset', 0)):
        if type(data.get(field)) is not int or data[field] != expected:
            raise MinusPodError('Die MinusPod-Feedliste ist unvollständig.')
    result, slugs = [], set()
    for entry in feeds:
        slug = entry.get('slug') if isinstance(entry, dict) else None
        if not isinstance(slug, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,200}', slug) or slug in slugs:
            raise MinusPodError('MinusPod meldet einen ungültigen oder mehrfach vorhandenen Feed.')
        slugs.add(slug)
        row = {k: entry.get(k) for k in ('slug', 'title', 'sourceUrl', 'feedUrl', 'remoteFeedUrl')}
        row['feedType'] = entry.get('feedType', 'subscribed')
        if any(not isinstance(value, str) for k, value in row.items()
               if k != 'remoteFeedUrl' or value is not None):
            raise MinusPodError('Die MinusPod-Feedliste enthält ungültige Einträge.')
        row['sourceGuidStatus'] = entry.get('sourceGuidStatus')
        result.append(row)
    return result


class MinusPodClient:
    """One authenticated GET per inventory. No RSS, artwork or media requests."""

    MAX_BODY = 24 * 1024 * 1024

    def __init__(self, base_url, token=None):
        self.base_url = _base(base_url)
        if token not in (None, '') and (not isinstance(token, str) or not re.fullmatch(r'mp_[A-Za-z0-9_-]{43}', token)):
            raise MinusPodError('Bitte ein gültiges MinusPod-API-Token angeben.')
        self._token = token
        self.session = requests.Session()
        self.session.trust_env = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        self._token = None
        if self.session is not None:
            self.session.cookies.clear()
            self.session.close()
            self.session = None

    def _read(self, *, inventory):
        if self.session is None:
            raise MinusPodError('Die MinusPod-Verbindung wurde geschlossen.')
        headers = {'Accept': 'application/json'}
        if inventory:
            if not self._token:
                raise MinusPodError('Die MinusPod-Feedliste benötigt ein API-Token.')
            headers['Authorization'] = 'Bearer ' + self._token
        self.session.cookies.clear()
        endpoint = '/api/v1/feeds' if inventory else '/api/v1/health'
        limit = self.MAX_BODY if inventory else 256 * 1024
        try:
            with self.session.get(self.base_url + endpoint, headers=headers,
                                  timeout=(5, 20), stream=True, verify=True, allow_redirects=False) as response:
                if response.status_code != 200:
                    if response.status_code in (401, 403):
                        raise MinusPodError('MinusPod hat den API-Zugriff abgelehnt.', response.status_code)
                    raise MinusPodError('MinusPod konnte die Anfrage nicht beantworten.', response.status_code)
                raw = bytearray()
                for chunk in response.iter_content(64 * 1024):
                    if len(raw) + len(chunk) > limit:
                        raise MinusPodError('Die MinusPod-Antwort ist zu groß.')
                    raw.extend(chunk)
        except (requests.RequestException, UnicodeError):
            raise MinusPodError('MinusPod konnte nicht erreicht werden.') from None
        try:
            return json.loads(raw)
        except (ValueError, RecursionError):
            raise MinusPodError('MinusPod hat keine gültige Antwort geliefert.') from None

    def health(self):
        """Check readiness independently of the caller's inventory permissions."""
        data = self._read(inventory=False)
        if not isinstance(data, dict) or data.get('status') != 'healthy':
            raise MinusPodError('MinusPod meldet ein Problem bei der Gesundheitsprüfung.')
        return True

    def feeds(self):
        return _inventory(self._read(inventory=True))


def _belongs_to(url, base, slug=None):
    """Accept only the configured proxy root and the exact signed URL from the API."""
    try:
        parsed = _url(url)
    except ValueError:
        return False
    if not url.startswith(base + '/') or '#' in url:
        return False
    path = url[len(base) + 1:].partition('?')[0]
    if slug is not None and path != slug:
        return False
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,200}', path):
        return False
    return '?' not in url or bool(re.fullmatch(r'key=[A-Za-z0-9._~-]+', parsed.query))


def _source(row, base):
    if row.get('feedType', 'subscribed') != 'subscribed':
        return None
    url = row.get('sourceUrl')
    try:
        parsed = _url(url)
    except ValueError:
        return None
    # Keep private publisher URLs and self-routes out of automatic proposals.
    if ('?' in url or '#' in url or '@' in parsed.netloc or parsed.netloc.lower() == urlsplit(base).netloc.lower()
            or row.get('sourceGuidStatus') == 'private'):
        return None
    return url


def route_candidates(feeds, proxy_base, library_id, abs_feeds):
    """Return candidate feed_routes for one ABS library, without persisting them.

    abs_feeds maps the ABS item ID to its exact, unmodified RSS address. Do
    not collapse signed variants, follow redirects or match using a title.
    The caller checks PinePods subscriptions and any existing reviewed pins.
    """
    base = _base(proxy_base)
    identifier(library_id)
    if not isinstance(abs_feeds, dict) or len(abs_feeds) > 10_000:
        raise MinusPodError('Ungültige Audiobookshelf-Feedliste.')
    by_url, sources = {}, Counter()
    for row in feeds:
        source = _source(row, base)
        if source:
            sources[source] += 1
        for key in ('feedUrl', 'remoteFeedUrl'):
            url = row.get(key)
            if _belongs_to(url, base, row['slug'] if key == 'feedUrl' else None):
                by_url[url] = None if url in by_url else source
    counts = Counter(url for url in abs_feeds.values() if isinstance(url, str))
    selected = Counter(by_url[url] for url in counts if url in by_url)
    routes, issues, unrelated = [], [], 0
    for podcast_id, url in abs_feeds.items():
        identifier(podcast_id)
        if not isinstance(url, str) or not url.startswith(base + '/'):
            unrelated += 1
            continue
        source = by_url.get(url)
        if url not in by_url:
            reason = 'Die vollständige Feedadresse stimmt mit keinem MinusPod-Feed überein.'
        elif not source:
            reason = 'MinusPod liefert keinen eindeutigen öffentlichen Originalfeed.'
        elif counts[url] != 1 or sources[source] != 1 or selected[source] != 1:
            reason = 'Die Feed-Zuordnung ist nicht eindeutig.'
        else:
            routes.append(dict(library_id=library_id, podcast_id=podcast_id,
                               proxy_sha256=hashlib.sha256(url.encode()).hexdigest(),
                               original_feed=source))
            continue
        issues.append(dict(podcast_id=podcast_id, reason=reason))
    return dict(routes=routes, issues=issues, unrelated=unrelated)
