"""Public MusicBrainz metadata for specific IDs. No filenames or user tags are transmitted."""
import json
import re
import time
import urllib.error
import urllib.request
import music_limit62 as guard
from email.utils import parsedate_to_datetime

UA = 'Books-and-Audio/0.1.0 (https://github.com/christophzepp/books-and-audio)'
UUID = re.compile(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}')

def valid(value):
    return bool(isinstance(value, str) and UUID.fullmatch(value) and value.strip('0-'))

class Direct(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None

class Catalog:
    """One sequential queue for releases and alternative editions, with bounded replies."""
    def __init__(self):
        self.next = 0
        self.failures = 0
        self.client = urllib.request.build_opener(Direct)

    def lookup(self, kind, key):
        if not valid(key) or kind not in ('release', 'recording', 'release-group'):
            raise ValueError('Ungültige Katalogkennung')
        inc = {'release': 'artist-credits+recordings+release-groups',
               'recording': 'artist-credits+releases+release-groups',
               'release-group': 'artist-credits+releases'}[kind]
        url = f'https://musicbrainz.org/ws/2/{kind}/{key}?inc={inc}&fmt=json'
        time.sleep(max(0, self.next - time.monotonic()))
        guard.before(url)
        self.next = time.monotonic() + 1.15
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': 'application/json'})
            with self.client.open(req, timeout=14) as stream:
                raw = stream.read(8*1024*1024 + 1)
                if len(raw) > 8*1024*1024:
                    raise ValueError('Metadaten zu umfangreich')
                data = json.loads(raw)
                if not isinstance(data, dict) or data.get('id') != key:
                    raise ValueError('Katalogkennung stimmt nicht überein')
            guard.response(url, 200, {})
            self.failures = 0
            return data
        except (OSError, ValueError) as err:
            code = getattr(err, 'code', 0)
            guard.response(url, code, getattr(err, 'headers', None))
            if code not in (404, 429, 503):
                self.failures += 1
                delay = min(90, 2 ** min(7, self.failures))
                retry = getattr(err, 'headers', {}).get('Retry-After', '')
                if retry:
                    try:
                        delay = max(delay, int(retry) if retry.isdecimal() else
                                    parsedate_to_datetime(retry).timestamp()-time.time())
                    except (ValueError,TypeError,OverflowError):
                        pass
                self.next = max(self.next, time.monotonic() + delay)
            raise



def alternatives(recording, key):
    """Return only album lookup keys. An official track list is still required."""
    if not valid(key) or recording.get('id') != key or recording.get('video') is not False:
        return []
    groups = []
    for r in recording.get('releases') or []:
        g = r.get('release-group') or {}
        if (r.get('status')=='Official' and g.get('primary-type') in ('Album','EP','Single')
                and valid(g.get('id')) and valid(r.get('id')) and g['id'] not in groups):
            groups.append(g['id'])
    return groups
