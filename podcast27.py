"""Private companion connections. Only the regular sync worker writes playback."""
from contextlib import contextmanager
import fcntl
import hashlib
import hmac
import json
import os
import secrets
import time
import weakref

from minuspod27 import MinusPodClient, MinusPodError, _base
from operations22 import digest
from rpodder27 import RPodderClient, RPodderError

PROVIDERS = ('rpodder', 'minuspod')
ROUTES = 'podcast27.routes'
BINDINGS = 'podcast27.bindings72'


class Notice(ValueError):
    """Only locally generated notices may leave the service."""


def _check(test, message='Bitte die Eingaben prüfen.'):
    if not test:
        raise Notice(message)


def scope_key(config):
    pod, pine = config.get('podcasts', {}), config.get('pinepods', {})
    return digest([config.get('abs_url'), pod.get('abs_library_id'),
                   pod.get('expected_abs_user_id'), pod.get('expected_abs_username'),
                   pine.get('url'), pine.get('username')])


def _get(store, key):
    with store.db() as db:
        item = db.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
    return store.decode(item[0]) if item else {}


def _put(store, key, value, *, audit=None):
    with store.db() as db:
        db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)', (key, store.encode(value)))
        if audit:
            from admin_store import stamp
            db.execute('INSERT INTO audit(at,kind,detail) VALUES (?,?,?)',
                       (stamp(), 'podcast27', json.dumps(audit)))


@contextmanager
def _exclusive(store, provider):
    path = store.control / ('podcast27.' + provider + '.lock')
    with os.fdopen(os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), 'r+b') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Notice('Die Prüfung läuft bereits. Bitte kurz warten.') from None
        yield


def approved(store, cfg):
    return _get(store, ROUTES).get(scope_key(cfg), [])


class _Reviewed(dict):
    """Keep the live inventory capability out of serialized configs and profiles."""
    def __init__(self, proofs, store):
        super().__init__(proofs)
        self.store = weakref.ref(store)


def merge_approved(store, cfg):
    """Host pins are authoritative. GUI additions cannot replace their IDs or targets."""
    pod = cfg.get('podcasts') or {}
    pod.pop('_reviewed72', None)
    if pod.get('pinepods_enabled') is not True:
        return
    extra = approved(store, cfg)
    if not extra:
        return
    from podcast_sync import _feed_route_index
    existing = _feed_route_index(pod)
    # An ABS rebuild can assign a new item ID to an existing feed. Keep
    # superseded GUI approvals encrypted, but never let them shadow host pins.
    digests = {pair[0] for pair in existing.values()}
    targets = {pair[1] for pair in existing.values()}
    additional = [r for r in extra if r['podcast_id'] not in existing
                  and r['proxy_sha256'] not in digests and r['original_feed'] not in targets]
    merged = pod.get('feed_routes', []) + additional
    _feed_route_index(dict(pod, feed_routes=merged))
    pod['feed_routes'] = merged
    if additional:
        # A legacy approval has no evidence of the numeric PinePods account.
        # Retain it encrypted and keep its proxy blocked until reviewed, never
        # send the raw, signed proxy address as a fallback.
        proofs = _get(store, BINDINGS).get(scope_key(cfg), {})
        pod['_reviewed72'] = _Reviewed({r['podcast_id']:proofs.get(r['podcast_id']) for r in additional}, store)


def _read(store, provider):
    return _get(store, 'podcast27.' + provider)


def _save(store, provider, profile, action=None):
    _put(store, 'podcast27.' + provider, profile,
         audit=dict(provider=provider, action=action) if action else None)


def public(profile):
    fields = ('url', 'username', 'proxy_base', 'healthy', 'checked', 'error', 'last',
              'stats', 'bidirectional', 'differences')
    view = {k: profile[k] for k in fields if k in profile}
    # A host prefill can reach /health without authenticating. Old stored
    # profiles also marked these checks healthy. Never promote them to login.
    configured = bool(profile.get('secret'))
    if not configured:
        view['reachable74'] = view.get('healthy')
        view['healthy'] = False
        view.pop('stats', None)
        view.pop('last', None)
    view['authenticated74'] = bool(configured and profile.get('healthy') is True
                                   and profile.get('checked') and not profile.get('error'))
    if 'proxy_base' in profile and profile.get('enabled') and (
            not profile.get('_checked73') or not profile.get('healthy')):
        # A previous build counted pins even when the original feed had changed.
        view.pop('stats', None)
        view['review72'] = True
    return dict(view,
                uncertain71=len(profile.get('_uncertain', {})),
                observations72=len(profile.get('_observed72') or
                                   (profile.get('_incoming') if profile.get('bidirectional') is False else {}) or {}),
                baseline72=bool(profile.get('_resume72')),
                enabled=bool(profile.get('enabled') and configured), configured=configured,
                has_secret=bool(profile.get('secret')), interval=profile.get('interval', 900))


def _settings(provider, saved, body):
    extra = {'username','bidirectional'} if provider == 'rpodder' else {'proxy_base'}
    _check(set(body) == {'provider','url','secret','interval'} | extra)
    _check(type(body['interval']) is int and 300 <= body['interval'] <= 86400,
           'Das Intervall muss zwischen 300 und 86.400 Sekunden liegen.')
    _check(all(isinstance(body[k], str) for k in set(body) - {'interval','bidirectional'}))
    p = {k: body[k] for k in body if k != 'provider'}
    p['url'] = p['url'].rstrip('/')
    if provider == 'rpodder':
        _check(type(p['bidirectional']) is bool and p['username'])
    else:
        p['proxy_base'] = _base(p['proxy_base'])
    same = all(saved.get(k) == p.get(k) for k in ('url','username','proxy_base'))
    if p['secret'] == '':
        _check(same and saved.get('secret'), 'Für dieses Ziel bitte den Zugang erneut eingeben.')
        p['secret'] = saved['secret']
    same_mode = same and p.get('bidirectional') == saved.get('bidirectional')
    _check(not saved.get('_uncertain') or same_mode,
           'Zuerst den ausstehenden Schreibvorgang mit dem bisherigen Zugang prüfen.')
    # A read-only profile cannot have started an import. Older versions
    # persisted its observations in the write-enabled inbox as well.
    pending = saved.get('_incoming') and saved.get('bidirectional') is not False
    _check(not pending or same_mode,
           'Zuerst die ausstehenden Höraktionen im bisherigen Konto prüfen.')
    if same_mode and (saved.get('enabled') or saved.get('_uncertain') or pending):
        p = {**saved, **p}
    if provider == 'rpodder' and (not same_mode or not saved.get('enabled')):
        # Preserve evidence until a complete, read-only baseline has succeeded,
        # including legacy profiles disabled while an operation was still open.
        p['_resume72'] = True
        if same and (saved.get('_observed72') or saved.get('_incoming')):
            p['_paused72'] = saved.get('_observed72') or saved['_incoming']
    p.pop('_preview', None)
    return dict(p, enabled=True)


def _health(provider, p):
    factory = RPodderClient if provider == 'rpodder' else MinusPodClient
    with factory(p['url']) as client:
        client.health()
    p.update(healthy=True, checked=int(time.time()), error='')


def prefill(store, provider, url, proxy_base=None):
    """Host setup for a known endpoint. Never enable writes or reuse a credential."""
    _check(provider in PROVIDERS)
    with _exclusive(store, provider):
        p = _read(store, provider)
        _check(not p.get('secret') and not p.get('enabled'))
        p = dict(url=url.rstrip('/'), enabled=False)
        if provider == 'minuspod':
            p['proxy_base'] = _base(proxy_base)
        _health(provider, p)
        _save(store, provider, p, 'prefill')
        # Host provisioning callers still use this key for the /health result.
        return dict(public(p), healthy=p['healthy'])


def _inspect(store, p):
    from minuspod_routes27 import inspect_routes
    result = inspect_routes(store, p)
    p.update(stats=result['stats'], last=int(time.time()), error='', healthy=True, _checked73=True,
             checked=int(time.time()))
    return result


def _review(store, profile, result, action, payload):
    now = int(time.time())
    signature = digest([result['scope'], result['candidates'], result['routes'], result['bindings']])
    if action == 'preview':
        token = secrets.token_hex(32)
        profile['_preview'] = dict(proof=digest(token), at=now, signature=signature)
        return {k: result[k] for k in ('candidates', 'conflicts')} | {'token': token}
    proof = profile.pop('_preview', {})
    _check(payload.get('confirm') is True and type(payload.get('token')) is str
           and 0 <= now-proof.get('at', 0) <= 600
           and hmac.compare_digest(proof.get('proof',''), digest(payload['token']))
           and proof.get('signature') == signature,
           'Die Vorschau ist abgelaufen oder die Zuordnung hat sich geändert. Bitte erneut prüfen.')
    ids = payload.get('ids')
    _check(isinstance(ids, list) and 0 < len(ids) <= 10000 and
           all(isinstance(i,str) and i in result['routes'] for i in ids) and len(ids) == len(set(ids)))
    from admin_store import stamp
    scope = result['scope']
    data, proofs = _get(store, ROUTES), _get(store, BINDINGS)
    old = {r['podcast_id']:r for r in data.get(scope, [])}
    for key in ids:
        old[key] = result['routes'][key]
        proofs.setdefault(scope, {})[key] = result['bindings'][key]
    data[scope] = list(old.values())
    with store.db() as db:
        db.executemany('INSERT OR REPLACE INTO settings VALUES (?,?)',
                       [(ROUTES,store.encode(data)), (BINDINGS,store.encode(proofs))])
        db.execute('INSERT INTO audit(at,kind,detail) VALUES (?,?,?)',
                   (stamp(), 'podcast27', json.dumps(dict(provider='minuspod',action='approve',count=len(ids)))))
    profile['stats']['approved'] += len(ids)
    profile['stats']['conflicts'] -= len(set(ids).intersection(result.get('stale', ())))


def _r_test(p, activate):
    with RPodderClient(p['url'], p['username'], p['secret']) as client:
        probe = client.probe()
    stats = p.setdefault('stats', {})
    stats.update(devices=probe['devices'], subscriptions=probe['subscriptions'])
    p.update(healthy=True, checked=int(time.time()), error='')
    if activate:
        p['requested'] = True


def _perform(store, provider, action, payload):
    p = _read(store, provider)
    preview = None
    if action in ('test','save'):
        p = _settings(provider, p, payload)
        if provider == 'rpodder':
            _r_test(p, action == 'save')
        else:
            _inspect(store, p)
        if action == 'test':
            return dict(public(p), tested=True)
    elif action == 'disable':
        _check(set(payload) == {'provider','confirm'} and payload['confirm'] is True)
        p.update(enabled=False, error='')
        p.pop('_preview', None)
    elif action in ('refresh','preview','approve'):
        fields = {'provider','token','ids','confirm'} if action == 'approve' else {'provider'}
        _check(set(payload) == fields)
        if action == 'refresh' and not p.get('secret') and p.get('url'):
            _health(provider, p)
        else:
            _check(p.get('enabled'), 'Bitte die Verbindung zuerst aktivieren.')
            if provider == 'rpodder':
                _check(action == 'refresh')
                p['requested'] = True
            else:
                result = _inspect(store, p)
                if action != 'refresh':
                    preview = _review(store, p, result, action, payload)
    else:
        raise Notice('Unbekannte Aktion.')
    _save(store, provider, p, action)
    response = public(p)
    if preview:
        response['preview'] = preview
    return response


def bookorbit_capability(store):
    # Only use a fresh, successful host observation. Never probe guessed API paths.
    from watch_deployment import BOOKORBIT_VERSION
    try:
        gate = json.loads((store.root / 'deployment.json').read_text())
        version = gate['bookorbit_instance']['version']
        if (gate.get('ok') is True and 0 <= time.time() - gate['checked_at'] <= 150
                and BOOKORBIT_VERSION.fullmatch(version)):
            return dict(version=version, native=int(version.lstrip('v').split('.')[0]) >= 4, enabled=False)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        pass
    return None


def handle(action, payload, store):
    try:
        _check(isinstance(payload,dict))
        if action == 'state':
            _check(not payload)
            result = {k:public(_read(store,k)) for k in PROVIDERS}
            observed = bookorbit_capability(store)
            if observed:
                result['bookorbit'] = observed
            return result
        k = payload.get('provider')
        _check(k in PROVIDERS)
        with _exclusive(store,k):
            result = _perform(store,k,action,payload)
        return {k:result}
    except (Notice, MinusPodError, RPodderError):
        raise
    except Exception:
        raise Notice('Verbindung, Konto und Podcast-Bibliothek prüfen. Die Freigaben bleiben erhalten.') from None


def tick(store, bridge, report):
    """Runs only in the applying worker after its regular podcast cycle."""
    for k in PROVIDERS:
        # A lost last mapping must still refresh the read-only MinusPod preview.
        # rPodder continues to require a local participant before exchanging progress.
        if k == 'rpodder' and report.get('mapped') == 0:
            continue
        try:
            with _exclusive(store,k):
                p = _read(store,k)
                now = int(time.time())
                if (not p.get('enabled') or store.paused() or
                    (not p.get('requested') and now < p.get('attempt',0) + p['interval'])):
                    continue
                p.update(attempt=now, requested=False)
                try:
                    if k == 'minuspod':
                        _inspect(store,p)
                    else:
                        from rpodder_sync27 import exchange
                        exchange(store, bridge, report, p)
                    p.update(last=now, healthy=True, checked=now, error='')
                except (MinusPodError, RPodderError, Notice) as exc:
                    p.update(error=str(exc), healthy=False, checked=now)
                except Exception:
                    p.update(error='Verbindung oder Zuordnung prüfen. Der letzte bestätigte Stand bleibt erhalten.',
                             healthy=False, checked=now)
                _save(store,k,p)
                if k == 'rpodder':
                    from services71 import podcasts
                    podcasts(store, p)
        except Notice:
            continue
        except Exception:
            # Keep the other providers running even if their companion state is unavailable.
            print('Podcast-Zusatzverbindung konnte nicht geprüft werden.',flush=True)
