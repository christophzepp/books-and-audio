"""Local event journal and music inspection rules. The local queue never removes files on a rule hit."""
from fnmatch import fnmatchcase
import math
import re
from collections import Counter
import time

from ai22 import _clean
import care23_beets as beets
from music_audio import Review
from third_party.care.cleanuparr.evaluator import LISTS, blocked


RULES = dict(speed=0, lower=0, upper=100, community=False, metadata=False,
             hashes=[], trackers=[], tags=[], private=False)
AUDIO = ('.mp3', '.mp2', '.m4a', '.m4b', '.ogg', '.opus', '.flac', '.wav', '.aac', '.ape', '.alac',
         '.wma', '.aiff', '.aif', '.jpg', '.png', '.jpeg', '.webp', '.lrc', '.cue', '.nfo', '.m3u', '.m3u8')


def _rules(payload):
    options = dict(RULES, **{k: payload[k] for k in RULES if k in payload})
    for key in ('metadata', 'private', 'community'):
        if type(options[key]) is not bool:
            raise Review('Schalter prüfen')
    for key in ('speed', 'lower', 'upper'):
        if type(options[key]) is not int or not 0 <= options[key] <= (1024*1024 if key == 'speed' else 100):
            raise Review('Grenzwerte für Fortschritt und Geschwindigkeit prüfen')
    if options['lower'] >= options['upper']:
        raise Review('Die obere Prozentgrenze muss größer sein als die untere')
    for key in ('hashes', 'trackers', 'tags'):
        values = options[key]
        if (not isinstance(values, list) or len(values) > 50 or
                any(not isinstance(s, str) or not 1 <= len(s) <= 128 or not s.isprintable()
                    or (key == 'trackers' and any(c in s for c in '/:@?')) for s in values)):
            raise Review('Bis zu 50 Angaben pro Liste. Tracker nur als Hostname angeben.')
        options[key] = [s.casefold() for s in values]
    return options


def muted(row, opts):
    if opts['private'] and row.get('isPrivate') is True:
        return True
    if row['downloadId'].casefold() in opts['hashes']:
        return True
    tags = row.get('tags')
    if isinstance(tags, str):
        tags = [s.strip() for s in tags.split(',')]
    if isinstance(tags, list) and any(str(tag).casefold() in opts['tags'] for tag in tags):
        return True
    tracker = row.get('tracker')
    if isinstance(tracker, str) and tracker and opts['trackers']:
        try:
            from urllib.parse import urlsplit
            host = urlsplit(tracker if '://' in tracker else '//' + tracker).hostname
            return bool(host and any(fnmatchcase(host.casefold(), s) for s in opts['trackers']))
        except ValueError:
            return False
    return False


def caution(name, opts):
    return opts['community'] and not name.casefold().endswith(AUDIO) and blocked(name, 'blacklist_permissive')


def votes(row, before, now, opts, flags):
    """Derive speed from a real pair of comparable samples, never from time remaining."""
    left = row.get('sizeleft', row.get('sizeLeft'))
    size = row.get('size')
    status = str(row.get('status') or '').casefold()
    sample = {'last': now}
    if type(size) is int and type(left) is int and size > 0 and 0 <= left <= size:
        sample['left'] = left
        diff = before.get('left', left) - left
        age = now - before.get('last', now)
        ratio = (size-left) * 100 / size
        if status == 'downloading' and 0 < age and 0 <= diff and left > 0 and before.get('downloading'):
            sample['speed'] = round(diff / (age*1024), 2)
            if (opts['speed'] and opts['lower'] <= ratio < opts['upper']
                    and diff < opts['speed'] * age * 1024):
                flags.append('Langsame Übertragung')
    sample['downloading'] = status == 'downloading'
    if opts['metadata'] and (status in ('downloadingmetadata', 'metadl') or
                             str(row.get('trackedDownloadState', '')).casefold() == 'downloadingmetadata'):
        flags.append('Metadaten fehlen')
    if caution(str(row.get('title') or '')[:250], opts):
        flags.append('Cleanuparr-Muster')
    # Keep independent counts as in Striker.StrikeAndCheckLimit. A vanished reason is reset.
    sample['votes'] = {name: before.get('votes', {}).get(name, 0) + 1 for name in flags}
    sample['strikes'] = max(sample['votes'].values(), default=0)
    return sample


def _safe(row, names):
    if not isinstance(row, dict):
        return {}
    result = {}
    for key in names.split():
        v = row.get(key)
        if isinstance(v, str):
            result[key] = _clean(v)[:140]
        elif type(v) is bool or type(v) in (float, int) and math.isfinite(v):
            result[key] = v
        elif isinstance(v, list):
            result[key] = len(v)
    return result


def record(db, state, previous, options):
    """Persist only transitions and strike evidence in a bounded NVMe journal."""
    rows = db.get('care.events', [])
    added = []
    for key, row in state['items'].items():
        old = previous.get(key) or {}
        if old.get('identity') != row['identity']:
            old = {}
        votes = row.get('votes', {})
        for reason in list(votes) + [r for r in old.get('votes', {}) if r not in votes]:
            count = votes.get(reason, 0)
            if count > options['strikes']:
                continue
            added.append(dict(title=row['title'], at=int(state['at']), reason=reason, id=row['id'],
                              count=count, status='erholt' if not count else
                              'prüfen' if count == options['strikes'] else 'Hinweis'))
    if added:
        db.put('care.events', (rows + added)[-1000:])


def journal(db, p):
    hours, search, page = p.get('hours', 24), p.get('query', ''), p.get('page', 1)
    if (hours not in (24, 168, 720) or type(page) is not int or not 1 <= page <= 40
            or not isinstance(search, str) or len(search) > 160):
        raise Review('Zeitraum oder Seite prüfen')
    start = time.time() - 3600 * hours
    events = [r for r in reversed(db.get('care.events', [])) if r['at'] >= start and
              search.casefold() in (' '.join([r['title'],r['reason'],r['status']])).casefold()]
    return dict(rows=events[25*(page-1):25*page], total=len(events), more=25*page<len(events),
                states=dict(Counter(r['status'] for r in events)),
                reasons=dict(Counter(r['reason'] for r in events)))


def handle(db, ctx, cleanup, action, p):
    import music_clients
    if action.startswith('plus_'):
        import care24
        return care24.handle(db, ctx, action[5:], p)
    if action == 'resume':
        import care24_media
        return care24_media.resume(db, p)
    rules = db.get('care.rules', RULES)
    if action == 'rules':
        rules = _rules(p)
        db.put('care.rules', rules)
        db.put('cleanup.observations', {})
        db.put('cleanup.ticket', {})
    elif action == 'test':
        name = p.get('name')
        if not isinstance(name, str) or not 1 <= len(name) <= 250 or '/' in name or '\\' in name:
            raise Review('Einzelnen Dateinamen angeben')
        return dict(hits={src: blocked(name, src) for src in LISTS}, music=caution(name, dict(rules, community=True)))
    elif action == 'cross':
        import care23_cross
        return care23_cross.compare(db, ctx, p)
    elif action.startswith('arr_'):
        import care23_arr
        return care23_arr.handle(db, ctx, action[4:], p)
    elif action == 'manifest':
        import care23_clients
        return care23_clients.review(db, ctx, p)
    elif action == 'report':
        return journal(db, p)
    elif action == 'history':
        key = p.get('id')
        if not isinstance(key, str) or not re.fullmatch('[a-f0-9]{64}', key):
            raise Review('Musikauftrag prüfen')
        rows = db.db.execute('SELECT at, status, reason FROM journal WHERE id=? ORDER BY rowid DESC LIMIT 100',(key,))
        return dict(rows=[dict(at=at,status=state,reason=_clean(reason)[:240]) for at,state,reason in rows])
    elif action in ('seeding', 'seed_rules', 'seed_save', 'seed_drop', 'seed_pause'):
        import care23_seeding
        return care23_seeding.handle(db, ctx, action, p)
    elif action.startswith('beets_'):
        return beets.handle(db, ctx, action[6:], p)
    elif action != 'status':
        raise Review('Unbekannte Aktion')
    return dict(rules=rules, peers=[name for name, cfg in db.get('clients', {}).items()
                        if cfg['kind'] in music_clients.PEER_CLIENTS],
                torrents=[name for name, cfg in db.get('clients', {}).items()
                        if cfg['kind'] in music_clients.PEER_CLIENTS and cfg.get('category')],
                inbox=db.config['inbox'], enabled=db.config['enabled'])
