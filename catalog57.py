"""One writer in the series worker. The UI only reads bounded reports from the NVMe."""
import time

from catalog_links57 import ARR, CUSTOM, LABELS, LINKABLE, custom_link, discover
from catalog_match57 import Growth, Snapshot, label, trust
from operations22 import digest
from series22 import get, put

STATE = 'catalog57.state'
DEFAULTS = dict(leader='', targets=[], guards={}, interval=60, batch=25)
POLICY = dict(enabled=False, absolute=100, percent=20)
ACTIONS = {'catalog_save', 'catalog_preview', 'catalog_confirm', 'catalog_run',
           'catalog_connect', 'catalog_disconnect'}


def settings(cfg, available):
    def number(x, low, high):
        return type(x) is int and low <= x <= high

    if (not isinstance(cfg, dict) or set(cfg) != set(DEFAULTS)
            or not number(cfg['interval'], 5, 1440) or not number(cfg['batch'], 1, 100)):
        raise ValueError('Intervall von 5 bis 1.440 Minuten und 1 bis 100 Vorgänge wählen.')
    leader, targets, guards = cfg['leader'], cfg['targets'], cfg['guards']
    if (not isinstance(leader, str) or leader and leader not in available
            or not isinstance(targets, list) or not all(isinstance(t, str) for t in targets)
            or len(targets) != len(set(targets)) or targets and not leader or leader in targets
            or set(targets) - (LINKABLE & available)):
        raise ValueError('Führenden Katalog und davon verschiedene erreichbare Ziele wählen.')
    if not isinstance(guards, dict) or set(guards) - set(LABELS):
        raise ValueError('Unbekannter Katalogschutz.')
    for name, spec in guards.items():
        if (not isinstance(spec, dict) or set(spec) != set(POLICY)
                or type(spec['enabled']) is not bool or spec['enabled'] and name not in available
                or not number(spec['absolute'], 1, 10000) or not number(spec['percent'], 1, 500)):
            raise ValueError('Wachstumsschutz und Grenzen je Dienst prüfen.')
    return cfg


def selected(cfg):
    names = {n for n, policy in cfg['guards'].items() if policy['enabled']}
    names.update(cfg['targets'])
    if cfg['leader']:
        names.add(cfg['leader'])
    return names


def _role(cfg, name):
    return name == cfg['leader'], name in cfg['targets'], cfg['guards'].get(name, POLICY)['enabled']


def _revision(state, links):
    return digest([state.get('version', 0), {n: link.scope if link else '' for n, link in links.items()}])


def _scope(links, cfg, name):
    link = links.get(name)
    if not link:
        return ''
    if name in cfg['targets']:
        authority = links.get(cfg['leader'])
        return digest([link.scope, cfg['leader'], authority.scope]) if authority else ''
    return link.scope


def _base(name):
    return 'catalog57.trust.' + name


def _uncertain(name):
    return 'catalog57.attempt.' + name


def _save(db, state):
    state['version'] = state.get('version', 0) + 1
    put(db, STATE, state)


def _event(state, now, service, message):
    events = state.setdefault('events', [])
    events.insert(0, dict(at=now, service=service, message=message))
    del events[30:]


def _summary():
    return dict(count=None, baseline=None, checked=0, issue='', added=0, missing=0,
                blocked=0, removed=0, reason='', samples=[])


def status(ctx, db):
    state = get(db, STATE, {})
    cfg = state.get('config', DEFAULTS)
    links = discover(ctx, db)
    services = []
    for name, title in LABELS.items():
        if name not in links and name not in selected(cfg):
            continue
        link = links.get(name)
        summary = state.get('views', {}).get(name, _summary()).copy()
        prior = summary.pop('scope', '')
        preview = summary.pop('preview', '')
        if not link or prior and prior != _scope(links, cfg, name):
            summary = _summary()
            summary['issue'] = 'Zugang geändert oder nicht verfügbar. Verbindung und Bestand neu prüfen.'
            preview = ''
        if get(db, _uncertain(name)):
            summary['issue'] = 'Schreibergebnis offen. Bestand erneut prüfen und bestätigen.'
        services.append(dict(id=name, label=title, writable=name in LINKABLE, repair=name in ARR,
                             custom=bool(link and link.custom), ready=summary['baseline'] is not None,
                             pending=bool(preview) and 0 <= time.time()-summary['checked'] <= 3600, **summary))
    return dict(config=cfg, revision=_revision(state, links), services=services,
                last=state.get('last', 0), events=state.get('events', []))


def _connect(ctx, db, action, payload, cfg, now, state):
    name = payload.get('service')
    if not isinstance(name, str) or name not in LINKABLE or name in selected(cfg):
        raise ValueError('Vor dem Verbindungswechsel Quelle, Ziel und Schutz für diesen Dienst abwählen.')
    saved = get(db, CUSTOM, {})
    if action == 'catalog_connect':
        try:
            link = custom_link(name, payload.get('url'), payload.get('key'))
            Snapshot(link.adapter(ctx))
        except Exception:
            raise ValueError('Katalog nicht lesbar. Dienstadresse, API-Schlüssel und Netzwerk prüfen.') from None
        saved[name] = ctx['seal'](dict(url=link.url, key=link.key))
    elif not saved.pop(name, None):
        raise ValueError('Keine eigene Katalogverbindung vorhanden.')
    db.execute('BEGIN IMMEDIATE')
    put(db, CUSTOM, saved)
    put(db, _base(name), None)
    state.setdefault('views', {}).pop(name, None)
    _event(state, now, name, 'Verbindung geprüft und gespeichert.' if name in saved else 'Eigene Verbindung entfernt.')


def handle(action, payload, ctx, db):
    now = int(time.time())
    state = get(db, STATE, {})
    cfg = state.get('config', DEFAULTS)
    links = discover(ctx, db)
    if action not in ACTIONS or payload.get('revision') != _revision(state, links):
        raise ValueError('Katalogdaten inzwischen geändert. Bitte neu laden.')
    if action in ('catalog_connect', 'catalog_disconnect'):
        _connect(ctx, db, action, payload, cfg, now, state)
    elif action == 'catalog_save':
        new = settings(payload.get('config'), {n for n, link in links.items() if link})
        origins = [links[n].url.lower().rstrip('/') for n in selected(new)]
        if len(set(origins)) != len(origins):
            raise ValueError('Jeden Dienst nur einmal als Katalog auswählen.')
        db.execute('BEGIN IMMEDIATE')
        for name in selected(cfg) | selected(new):
            if new['leader'] != cfg['leader'] or _role(new, name) != _role(cfg, name):
                put(db, _base(name), None)
                state.setdefault('views', {}).pop(name, None)
        state.update(config=new, due=now + new['interval'] * 60)
        _event(state, now, new['leader'], 'Katalogregeln gespeichert.')
    elif action == 'catalog_confirm':
        name = payload.get('service')
        if not isinstance(name, str) or name not in selected(cfg) or not links.get(name):
            raise ValueError('Bitte zuerst die Kataloge auswählen.')
        view = state.get('views', {}).get(name, {})
        scope = _scope(links, cfg, name)
        if (not scope or not view.get('preview') or view.get('scope') != scope
                or not 0 <= now - view['checked'] <= 3600):
            raise ValueError('Eine aktuelle Vorschau ist erforderlich.')
        try:
            snap = Snapshot(links[name].adapter(ctx))
        except Exception:
            raise ValueError('Bestand konnte nicht bestätigt werden.') from None
        if snap.proof != view['preview'] or name == cfg['leader'] and not snap:
            raise ValueError('Bestand geändert oder Quelle leer. Bitte neu prüfen.')
        db.execute('BEGIN IMMEDIATE')
        put(db, _base(name), dict(trust(snap, scope), approval72=digest([scope,snap.proof])))
        put(db, _uncertain(name), None)
        # A reference authorises a baseline, never a successful comparison.
        target = name in cfg['targets']
        view.update(baseline=len(snap), issue='', preview='', checked=now,
                    blocked=view.get('ambiguous', 0) if target else 0,
                    comparison_pending=target,
                    reason='Referenz bestätigt. Erneuter Titelabgleich ausstehend.' if target else 'Bestand bestätigt.')
        if not view['blocked'] and not view.get('missing'):
            view['samples'] = []
        _event(state, now, name, f'{len(snap)} Titel als Referenz bestätigt.')
    else:
        if not selected(cfg):
            raise ValueError('Zuerst einen führenden Katalog oder Wachstumsschutz wählen.')
        cycle(ctx, db, state, links, now, preview=action == 'catalog_preview')
        return {'catalog': status(ctx, db)}
    _save(db, state)
    db.commit()
    return {'catalog': status(ctx, db)}


def _sample(rows):
    return [(' · '.join(filter(None, (r['title'], r['author']))) or 'Ohne Titel')[:160] for r in rows[:5]]


def _load(ctx, db, name, links, cfg, now, preview, view):
    scope = _scope(links, cfg, name)
    if not scope:
        raise ValueError('Zugang fehlt.')
    # A transport error belongs to this binding, even before the first byte arrives.
    view['scope'] = scope
    snap = Snapshot(links[name].adapter(ctx))
    view.update(count=len(snap), preview=snap.proof if preview else '')
    base = get(db, _base(name))
    if not base or base['scope'] != scope:
        view.update(issue='Referenzbestand noch nicht bestätigt.', samples=_sample(list(snap.by_id.values())))
        return snap, None, None
    old_hold = base['hold']
    changed = Growth(snap, base, cfg['guards'].get(name, POLICY), now)
    view['baseline'] = changed.total
    if changed.alert:
        view.update(issue=f'Wachstum gesperrt. {changed.count} neue Titel gegenüber {changed.total} bekannten.',
                    blocked=changed.count,
                    samples=_sample([snap.by_id[i] for i in base['recent']]))
    if preview or changed.loss or get(db, _uncertain(name)):
        # A preview can revoke evidence but never count as a successful first
        # observation. File/monitor evidence survives a later partial scan.
        original = get(db, _base(name))
        original['protected'] = sorted(set(original.get('protected', ())) | set(base['protected']))
        original['hold'] = {k:v for k,v in old_hold.items() if base['hold'].get(k) == v}
        put(db, _base(name), original)
    if get(db, _uncertain(name)):
        view['issue'] = 'Schreibergebnis offen. Neue Vorschau und Bestätigung erforderlich.'
        return snap, None, None
    if changed.loss:
        # If a small number of target entries disappeared, two identical
        # inventories may reopen metadata additions. Never use a shrinking
        # inventory as permission to delete or as an authoritative source.
        minor = (name in cfg['targets'] and bool(snap) and not changed.alert
                 and changed.loss <= cfg['batch'] and changed.loss * 10 <= changed.total)
        if minor and not preview:
            if base.get('lossProof') == snap.proof:
                old = set(base['known']) - snap.by_id.keys()
                base['protected'] = sorted(set(base['protected']) | old)
                base['known'] = sorted(set(base['known']) - old)
                base.pop('lossProof', None)
                view['baseline'] = len(base['known'])
                return snap, changed, base
            original['lossProof'] = snap.proof
            put(db, _base(name), original)
        view['issue'] = f'{changed.loss} bekannte Einträge fehlen. Vor Änderungen Bestand prüfen.'
        return snap, None, None
    base.pop('lossProof', None)
    return snap, changed, base


def _batch(ctx, db, name, snap, base, todo, remove, limit, now, view, state, source):
    """Persist intent before the first request. No blind retry on a lost response."""
    key = _uncertain(name)
    operation = 'remove' if remove else 'add'
    # Rotate past unsupported catalog records, rather than starving the rest.
    cursor = state.setdefault('cursor', {}).get(name + operation, 0) % len(todo)
    chosen = (todo[cursor:] + todo[:cursor])[:limit]
    done = []
    tried = 0
    put(db, key, dict(at=now, operation=operation, candidates=[digest(r['id']) for r in chosen]))
    for row in chosen:
        if not ctx['media_allowed']():
            view['reason'] = 'Schreiben wartet auf das freigegebene Medienfenster.'
            break
        tried += 1
        if getattr(snap.adapter, operation)(row) is True:
            done.append(row)
    if done:
        fresh = Snapshot(snap.adapter)
        deleted = snap.by_id.keys() - fresh.by_id.keys()
        created = fresh.by_id.keys() - snap.by_id.keys()
        if remove:
            if deleted != {row['id'] for row in done} or created:
                raise RuntimeError('Abweichende Löschbestätigung.')
            for ident in deleted:
                base['hold'].pop(ident, None)
                base['recent'].pop(ident, None)
            view['removed'] = len(done)
            view['blocked'] -= len(done)
            if not base['recent']:
                base['alert'] = False
                view.update(issue='', samples=[], comparison_pending=True,
                            reason='Wachstum bereinigt. Erneuter Titelabgleich ausstehend.')
        else:
            matches = {x: i for i in created for x in fresh.by_id[i]['ids'] if fresh.ids[x] == 1}
            results = [{matches[x] for x in r['ids'] if x in matches} for r in done]
            if (deleted or len(done) != len(created) or any(len(m) != 1 for m in results)
                    or set().union(*results) != created):
                raise RuntimeError('Abweichende Importbestätigung.')
            for expected, result in zip(done, results):
                actual = fresh.by_id[next(iter(result))]
                if (source.pair(expected, fresh) is not True or actual.get('monitored') is not False
                        or actual['files'] is True or (expected.get('format') and actual.get('format')
                        and expected['format'] != actual['format'])):
                    raise RuntimeError('Unerwartete Ausgabe oder Überwachung.')
            base['known'].extend(sorted(created))
            view['baseline'] = len(base['known'])
            view['added'] = len(done)
            missing, unclear = source.diff(fresh)
            view.update(missing=len(missing), blocked=len(unclear), ambiguous=len(unclear),
                        samples=_sample(unclear or missing))
        view['count'] = len(fresh)
        _event(state, now, name, f'{len(done)} Titel ' + ('entfernt und geprüft.' if remove else 'ergänzt und geprüft.'))
    state['cursor'][name + operation] = cursor + tried - len(done)
    if tried > len(done):
        view['deferred'] = tried - len(done)
        view['reason'] = f'Ohne sicheren API-Nachweis zurückgestellt · {view["deferred"]}.'
    # Save the new evidence before releasing the retry block.
    put(db, _base(name), base)
    put(db, key, None)
    return tried


def cycle(ctx, db, state, links, now, preview=False):
    cfg = state['config']
    leader = cfg['leader']
    views = {}
    source = None
    remaining = cfg['batch']
    order = sorted(selected(cfg) - {leader})
    start = state.get('next', 0) % max(1, len(order))
    order = order[start:] + order[:start]
    if leader:
        order.insert(0, leader)
    for name in order:
        view = views[name] = dict(_summary(), checked=now)
        try:
            snap, change, base = _load(ctx, db, name, links, cfg, now, preview, view)
            if name == leader:
                source = snap
                if not source:
                    view['issue'] = 'Leerer Quellkatalog. Abgleich gesperrt.'
            target = name in cfg['targets']
            remove = change is not None and change.alert
            todo = []
            if target and source:
                if remove:
                    if name in ARR:
                        todo = snap.eligible(source, change)
                    view['reason'] = ('Nur mehrfach geprüfte automatische Einträge ohne Dateien werden bereinigt.'
                                      if name in ARR else 'Neue Einträge bleiben vom Abgleich ausgeschlossen.')
                else:
                    todo, unclear = source.diff(snap)
                    view.update(missing=len(todo), blocked=len(unclear), ambiguous=len(unclear),
                                samples=_sample(unclear or todo))
                    if unclear:
                        view['reason'] = 'Mehrdeutige Einträge oder fehlende Kennungen bleiben offen.'
                    if preview and view['baseline'] is None:
                        extra = [r for r in snap.by_id.values()
                                 if not source.coverage(r) and label(r) not in source.labels]
                        if extra:
                            view['reason'] = (f'{len(extra)} Titel ohne erkennbare Entsprechung in der Quelle. '
                                              'Mit der Bestätigung werden auch diese Titel geschützt.')
                            view['samples'] = _sample(extra)
            if target and (not source or views[leader]['issue']):
                previous = state.get('views', {}).get(name, {})
                view['comparison_pending'] = True
                if not view['issue'] and previous.get('scope') == view.get('scope'):
                    for field in ('blocked','missing','samples'):
                        if field in previous:
                            view[field] = previous[field]
                wait = 'Abgleich und Korrektur warten auf eine verlässliche Quelle.'
                view['reason'] = (view['reason'] + ' ' + wait) if preview and view['reason'] else wait
                todo = []
            if not preview and base:
                put(db, _base(name), base)
                if todo and remaining:
                    remaining -= _batch(ctx, db, name, snap, base, todo, remove, remaining, now, view, state, source)
            if not preview and change and change.alert and view['issue']:
                if not state.get('views', {}).get(name, {}).get('blocked'):
                    _event(state, now, name, view['issue'])
        except Exception as error:
            # Failed or partial reads are never an empty catalog. Never forward provider text.
            if get(db, _uncertain(name)):
                remaining = 0
                view.update(issue='Schreibergebnis offen. Bitte neu prüfen und bestätigen.', preview='')
            else:
                view.update(issue='Katalog nicht vollständig lesbar. Zugang und Dienst prüfen.', preview='')
            _event(state, now, name, view['issue'] + ' (' + type(error).__name__ + ')')
        if not preview and ctx.get('notify') and (view['issue'] or not view.get('comparison_pending')) and (view['baseline'] is not None or not view['count']
                                                  or get(db, _uncertain(name))):
            message = view['issue']
            if not message and (view.get('deferred') or view['blocked']):
                message = view['reason'] or 'Offene Titelzuordnungen prüfen.'
            if message or not view['missing']:
                ctx['notify']('series22.catalog.' + name,
                              LABELS[name] + ' · ' + (message or 'Katalogprüfung erfolgreich.'),
                              'critical' if message else 'recovered')
    state.update(views=views, last=now)
    if not preview:
        state.update(next=start + 1, due=now + 60 * cfg['interval'])
    _save(db, state)


def tick(ctx, db):
    state = get(db, STATE)
    now = int(time.time())
    if not state or not selected(state.get('config', DEFAULTS)) or now < state['due']:
        return
    # Failures do not turn the 30-second worker heartbeat into a network poll.
    state['due'] = now + 60 * state['config']['interval']
    put(db, STATE, state)
    cycle(ctx, db, state, discover(ctx, db), now)
