"""Session-only connection overview. No requests to the configured peers on page load.

The real test runs under the control worker's existing lock. Its receipt contains
only completed steps. Never treat a server ping, a saved key or a successful
queue submission as evidence for end-to-end delivery.
"""
import contextvars
import time
from collections import defaultdict
from urllib.parse import urlsplit

from connection_manager import SCHEMAS, validate_url

_KEY = 'connection74.checks'
_STEPS = ('address', 'transport', 'login', 'scope', 'operation')
_progress = contextvars.ContextVar('probe74', default=None)


def step(name):
    progress = _progress.get()
    if progress is not None and name in _STEPS:
        progress.add(name)


def run_test(manager, store, payload, probe, compatibility):
    progress = set()
    marker = _progress.set(progress)
    try:
        result = manager.mutate('test', payload, probe, compatibility)
    finally:
        _progress.reset(marker)
    rev, ident = result.get('revision'), payload.get('id')
    if type(rev) is not int or rev != payload.get('expected_revision') or not isinstance(ident, str):
        return result
    views = manager.public()
    item = next((p for p in views['profiles'] if p['id'] == ident), None)
    if not item or views['revision'] != rev:
        return result
    ok = result.get('ok') is True
    if ok:
        progress.add('address')
        progress.add('transport')
        if item['kind'] == 'pinepods':
            if not (result.get('device_exists') and result.get('progress_sync_supported')):
                progress.discard('operation')
        elif item['kind'] == 'ntfy':
            # HTTP acceptance only, no claim of receipt by a device.
            progress = {'address', 'transport', 'operation'}
    record = dict(revision=rev, at=int(time.time()), ok=ok, stages=sorted(progress))
    for flag in ('writers_disabled','nextcloud_sync_enabled'):
        if ok and type(result.get(flag)) is bool:
            record[flag] = result[flag]
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        old = _receipts(store, db)
        active = {p['id'] for p in views['profiles']}
        data = {k:v for k,v in old.items() if k in active and v.get('revision') == rev}
        data[ident] = record
        db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)', (_KEY, store.encode(data)))
    return result


def _receipts(store, db):
    row = db.execute('SELECT value FROM settings WHERE key=?', (_KEY,)).fetchone()
    return store.decode(row[0]) if row else {}


def _address(value):
    """Only origin, never a topic, user info, webhook path or query."""
    try:
        validate_url(value)
        u = urlsplit(value)
        return u.scheme + '://' + u.netloc.lower()
    except (ValueError, TypeError, AttributeError):
        return ''


def core(store):
    state = store.list_connections()
    rev = state.get('revision', 0)
    now = int(time.time())
    with store.db() as db:
        proofs = _receipts(store, db)
    rows, conflicts = [], []
    active = set()
    edges = []
    seen = defaultdict(list)
    for p in state.get('profiles', []):
        kind, ident = p['kind'], p['id']
        if kind not in SCHEMAS:
            continue
        present = p.get('has_secrets', {})
        missing = [k['label'] for k in SCHEMAS[kind]['fields'] if k['secret'] and
                   (k['required'] or kind == 'pinepods') and not present.get(k['key'])]
        cfg = p['settings']
        origin = _address(cfg.get('url'))
        proof = proofs.get(ident) or {}
        current = (proof.get('revision') == rev and 0 <= now-proof.get('at',0) < 86400)
        steps = proof.get('stages', []) if current else []
        if missing:
            steps = [k for k in steps if k in ('address','transport')]
        checked = current and proof.get('ok') is True and not missing and bool(origin)
        result = ('missing' if missing or not origin else
                  'failed' if current and not proof.get('ok') else
                  'accepted' if checked and kind == 'ntfy' else
                  'verified' if checked and all(k in steps for k in _STEPS) else
                  'partial' if current else 'expired' if proof else 'untested')
        if p.get('active'):
            active.add(kind)
            if checked and kind=='pinepods' and proof.get('nextcloud_sync_enabled'):
                edges.append(dict(left=kind,right='Nextcloud',mode='backup',ready=True))
            if (checked and kind=='bookbridge' and proof.get('writers_disabled') is False
                    and state.get('mapping_provider')!='bookbridge'):
                conflicts.append(dict(kind=kind,message='BookBridge hat eigene Schreibziele. Parallelbetrieb mit BookOrbit prüfen.'))
            if result in ('missing','failed','partial'):
                conflicts.append(dict(kind=kind, message='Aktives Profil hat keinen vollständigen Zugangsnachweis.'))
        if origin and kind != 'ntfy':
            seen[(kind,cfg.get('url','').rstrip('/'),cfg.get('username'),cfg.get('user_id'),
                  str(cfg.get('library_id')),str(cfg.get('library_ids')),cfg.get('device_id'))].append(ident)
        rows.append(dict(id=ident,kind=kind,active=bool(p.get('active')),origin=origin,
                         result=result,steps=steps,missing=missing,checked=proof.get('at',0) if current else 0))
    for (kind,*_), matches in seen.items():
        if len(matches)>1:
            conflicts.append(dict(kind=kind,message='Mehrere Profile mit gleichem Ziel und gleicher sichtbarer Kontozuordnung. Vor dem Zusammenführen Konto und Zweck vergleichen.'))
    pod = state.get('podcasts', {})
    if state.get('profiles'):
        reader = state.get('mapping_provider','bookorbit')
        edges.append(dict(left='audiobookshelf', right=reader, mode='reader',
                          ready=reader in active and 'audiobookshelf' in active))
        if 'jellyfin' in active:
            edges.append(dict(left='audiobookshelf',right='jellyfin',mode='audio',ready='audiobookshelf' in active))
    if pod.get('enabled'):
        required = ['audiobookshelf','jellyfin']
        if pod.get('pinepods_enabled'):
            required.append('pinepods')
        for k in required:
            if k not in active:
                conflicts.append(dict(kind=k,message='Im Podcast-Abgleich ausgewählt, aber ohne aktives Profil.'))
        primary = pod.get('primary_source','auto')
        primary = {'abs':'audiobookshelf','jf':'jellyfin','bo':'bookorbit'}.get(primary,primary)
        if primary != 'auto' and primary not in required:
            conflicts.append(dict(kind='podcasts',message='Die vorrangige Quelle fehlt im Podcast-Abgleich.'))
        edges.append(dict(left=primary, right=', '.join(k for k in required if k!=primary),
                          mode='podcast',ready=all(k in active for k in required)))
    return dict(revision=rev,profiles=rows,edges=edges,conflicts=conflicts)


def summary(store, ops):
    import podcast27
    data = core(store)
    data['companions'] = []
    for provider in ('minuspod','rpodder'):
        p = podcast27.public(podcast27._read(store,provider))
        signed = p.get('configured') and p.get('enabled')
        valid = signed and p.get('authenticated74') is True and p.get('healthy') is True
        data['companions'].append(dict(kind=provider, enabled=bool(p.get('enabled')),
            configured=bool(p.get('configured')), authenticated=bool(valid), origin=_address(p.get('url'))))
        if p.get('enabled') and not valid:
            data['conflicts'].append(dict(kind=provider,message='Anmeldung oder Freigabe erfordert eine neue Prüfung.'))
        if provider=='rpodder' and p.get('enabled'):
            data['edges'].append(dict(left='pinepods',right=provider,mode='both' if p.get('bidirectional') else 'watch',ready=bool(valid)))
    import minusabs74
    native = minusabs74.local(store, podcast27._get(store, minusabs74.STORE))
    if native['configured']:
        last = native.get('last') or {}
        data['edges'].append(dict(left='minuspod', right='audiobookshelf', mode='native',
            ready=bool(last.get('kind') == 'sync' and last.get('ok') and not native['pending']),
            checked=last.get('at',0) if last.get('kind')=='sync' else 0))
    if native['pending']:
        data['conflicts'].append(dict(kind='minuspod',message='Unbestätigte Änderung an der Audioübergabe. Zielzustand prüfen.'))
    return data


def handle(action, payload, store, ops):
    if not isinstance(payload,dict):
        raise ValueError()
    if action=='state' and not payload:
        return summary(store,ops)
    if action in ('inventory','refresh') and not payload:
        import discovery74
        if action=='refresh':
            return discovery74.handle('refresh',{},store,ops)
        return discovery74.public(store,ops)
    if action in ('profiles','link','unlink'):
        import profile_links74
        if action=='profiles' and not payload:
            return profile_links74.public(ops)
        if action!='profiles':
            return profile_links74.handle(action,payload,ops)
    raise ValueError('Unbekannte Verbindungsaktion.')
