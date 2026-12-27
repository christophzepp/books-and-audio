"""Two-way, opt-in progress exchange. Never use a missing row as a reset.

The normal applying worker calls this after its own podcast cycle, never in the
GUI. Cursors and per-episode observations are committed together. A durable
uncertain write is reconciled by reading both services, never by blind replay.
"""
from collections import defaultdict
from bisect import bisect_right
import re
from urllib.parse import parse_qsl, urlsplit

from operations22 import digest
from pinepods_client import action_epoch
from podcast27 import Notice, _save, scope_key
from podcast_sync import guard, fingerprint
from rpodder27 import DEVICE, RPodderClient, _wire
from rpodder_catalog27 import catalog

BATCH = 8


def _check(ok):
    if not ok:
        raise Notice('Hörstand oder Zuordnung geändert. Bitte beide Seiten prüfen.')


def _identity(pine, config):
    return digest([scope_key(config), pine._ensure_native(), pine.identity['base_url'], pine.identity['username']])


def _local(row):
    pos = row['duration'] if row['completed'] else int(row['position'])
    return [row['id'], row['duration'], pos, row['completed']]


def _remote(event, duration):
    if event['action'] == 'new':
        return [0, False]
    pos, total = event['position'], event['total']
    if (type(pos) is not int or type(total) is not int or total < 1
            or not 0 < pos <= total or abs(total-duration) > 2):
        return None
    if pos == total:
        return [duration, True]
    if pos >= duration:
        return None
    return [pos, False]


def _status(position):
    if position is None:
        return 'Prüfung nötig'
    if position[1]:
        return 'Gehört'
    return 'Ungehört' if position[0] == 0 else '%d s' % position[0]


def _label(row, p):
    s = row.get('title','')
    if not s or p['secret'] in s or re.search(r'https?://|\b(?:key|token|password)=|mp_[\w-]{40,}',s,re.I):
        return 'Podcastfolge'
    return s[:180]


def _private(row):
    # Never export credentials from a signed enclosure to another service.
    return any(re.search('token|sign|key|auth|pass|secret|jwt',key,re.I)
               for key,_ in parse_qsl(urlsplit(row['episode']).query,keep_blank_values=True))


def _snapshot(pine, row):
    snap = pine.read_episode(row['feed'], row['episode'], row['duration'])
    _check(snap['native_episode_id'] == row['id'] and
           snap['native_user_id'] == pine._ensure_native())
    return snap


def _state(snapshot):
    return [int(snapshot['position']), snapshot['native_completed']]


def _exportable(snapshot, goal, duration):
    if goal == [0, False]:
        # A missing history row is normalized to zero in the catalog. Only
        # an actual zero or an explicit reset can erase existing progress.
        pos = snapshot.get('native_position')
        return (not snapshot.get('missing') and
                (pos == 0 or pos is None and snapshot.get('action') == 'new'))
    return goal[0] == duration if goal[1] else 0 < goal[0] < duration


def _sent(event, goal, duration, stamp):
    if not event or not event['own'] or event['timestamp'] != stamp:
        return False
    if goal == [0, False]:
        return event['action'] == 'new'
    return (event['action'] == 'play' and event['position'] == goal[0] and
            event['total'] == duration and _remote(event, duration) == goal)


def _reconciled(flight, pine, latest, other, duration):
    """A matching value alone cannot prove a timed-out write was applied."""
    goal = flight['goal']
    if flight['direction'] == 'sent':
        return (flight.get('source') == digest(latest['revision']) and
                _exportable(latest, goal, duration) and
                _sent(other, goal, duration, flight.get('timestamp')))
    marker = flight.get('marker')
    return (flight['direction'] == 'received' and flight.get('rust') is pine._rust_sync
            and flight.get('source') == digest(other)
            and marker and marker.get('action') == ('play' if goal[0] else 'new')
            and marker.get('position', 0) == goal[0]
            and latest['updated_at'] == marker.get('_server_timestamp', action_epoch(marker))
            and pine.action_confirmed(latest, marker, duration))


def _apply_pine(pine, remote, row, goal, event, latest, now, store, journal):
    feed, url, duration = row['feed'], row['episode'], row['duration']
    status = 'finished' if goal[1] else 'in_progress' if goal[0] else 'not_started'
    payload = dict(position=goal[0],status=status)
    _check((latest['updated_at'] or 0) < now)
    plan = pine.prepare_actions(feed,url,payload,duration,now,previous=latest)
    evidence = dict(source=digest(event), rust=pine._rust_sync)
    for step in plan:
        _check(not store.paused() and remote.current(feed,url) == event)
        current = _snapshot(pine,row)
        _check(current['revision'] == latest['revision'])
        # Use the same timestamp spacing and native/GPodder verification
        # as the four-participant podcast transaction.
        import time
        delay = action_epoch(step) - time.time()
        if delay > 0:
            _check(delay <= 3)
            time.sleep(delay)
            _check(not store.paused() and remote.current(feed,url) == event and
                   _snapshot(pine,row)['revision'] == current['revision'])
        if '_native_action' not in step:
            # Keep the precise expected action, never feed or enclosure URLs.
            evidence['marker'] = {k: step[k] for k in ('action','device','timestamp','position','total')
                                  if k in step}
        journal(evidence)
        receipt = pine.write_action(step)
        _check(isinstance(receipt,dict) and receipt.get('accepted') is True)
        if '_native_action' not in step:
            # The Rust server returns a download cursor. The client exposes
            # this separately and confirms against the posted action time.
            stamp = action_epoch(receipt['timestamp'])
            if pine._rust_sync:
                _check(stamp == action_epoch(step))
            else:
                step = dict(step, _server_timestamp=stamp)
                evidence['marker']['_server_timestamp'] = stamp
                journal(evidence)
        latest = _snapshot(pine,row)
        _check(pine.action_confirmed(latest,step,duration))
    _check(_state(latest) == goal and remote.current(feed,url) == event)


def _confirm(pine, remote, row, direction, goal, snapshot, event, now, store, journal):
    if direction == 'received':
        _apply_pine(pine,remote,row,goal,event,snapshot,now,store,journal)
    else:
        _check(_exportable(snapshot, goal, row['duration']) and
               (not event or event['timestamp'] < now))
        payload = dict(podcast=row['feed'],episode=row['episode'],timestamp=now,
                       action='new' if goal[0]==0 else 'play',device=DEVICE)
        if goal[0]:
            payload.update(position=goal[0],total=row['duration'])
        # A noncanonical URL or a concurrent edit is a preflight conflict,
        # not an uncertain write. The connector also checks at the POST.
        _wire(payload)
        _check(not store.paused() and _snapshot(pine,row)['revision']==snapshot['revision']
               and remote.current(row['feed'],row['episode']) == event)
        journal(dict(source=digest(snapshot['revision']),timestamp=now))
        actual = remote.write(payload,expected=event)
        _check(_sent(actual,goal,row['duration'],now) and
               _snapshot(pine,row)['revision']==snapshot['revision'])


def _index(report, bridge):
    """Do not bypass a pending/blocked local episode, even via the second server."""
    blocked = set()
    for e in report['episodes']:
        if (e.get('progress_status') in ('unchanged','synced') and
                e.get('pine_status')=='enrolled' and e.get('pine_mode')!='status_only'):
            continue
        blocked.add(e.get('delivery_lookup'))
        # A reviewed episode may have a new URL. Protect its stable personal
        # ID as well when the regular coordinator has stopped it for review.
        if e.get('id'):
            key = e['id']
            for record, section, field in ((key,'pine_raw','native_episode_id'),
                    ('_pine_transition:'+key,'route','native_episode_id'),
                    ('_pine_alias:'+key,'target','episode_id')):
                saved = bridge.load(record) or {}
                native = (saved.get(section) or {}).get(field)
                if type(native) is int:
                    blocked.add(native)
    return blocked


def _key(event):
    return event['feed'] + ':' + event['episode']


def _split(key):
    return tuple(key.split(':',1))


def exchange(store, bridge, report, profile):
    p = profile
    pine = bridge.pinepods
    _check(bridge.config['podcasts'].get('pinepods_enabled') is True and pine is not None)
    identity = _identity(pine, bridge.config)
    if p.get('_account',identity) != identity:
        raise Notice('Das PinePods-Konto hat sich geändert. rPodder bitte neu verbinden.')
    with RPodderClient(p['url'],p['username'],p['secret']) as remote:
        _exchange(store,bridge,report,p,remote,identity)


def _exchange(store, bridge, report, p, remote, identity):
    pine = bridge.pinepods
    stats = p.setdefault('stats',{})
    page = remote.poll(stats.get('cursor'))
    initial = page['initial']
    previous = p.get('_baseline',{})
    blocked = _index(report,bridge)
    receipts = list(p.get('_seen',()))
    incoming = dict(p.get('_incoming',{}))
    uncertain = dict(p.get('_uncertain',{}))
    _check(not initial or not uncertain)
    subscribed = set(page['feeds'])
    newly = subscribed - set(p.get('_feeds',[]))
    # rPodder overlaps recent server receipts. Drain that overlap while
    # baselining. Client event timestamps are not receipt cursors.
    if initial:
        overlap = remote.poll(page['timestamp'])
        _check(set(overlap['feeds']) == subscribed)
        page = overlap
    seen = set(receipts)
    fresh = []
    for event in page['actions']:
        proof = digest(event)
        if proof in seen:
            continue
        seen.add(proof)
        receipts.append(proof)
        if (initial or event['own'] or event['action'] not in ('play','new') or
                event['feed'] not in subscribed):
            continue
        fresh.append(event)
        key = _key(event)
        old = incoming.get(key)
        if not old or event['timestamp'] >= old['timestamp']:
            incoming[key] = event
    wanted = {_split(key) for key in previous.keys() | incoming.keys() | uncertain.keys()}
    count, entries = catalog(pine,subscribed,wanted)
    current = {':'.join(k):v for k,v in entries.items()}
    _check(len(incoming) <= 10000 and len(previous.keys() | current.keys()) <= 100000)
    snapshot = dict(previous)
    totals = defaultdict(int,stats)
    totals.update(devices=page['devices'],subscriptions=page['subscriptions'],
                  matched=count, cursor=page['timestamp'])
    totals['changes'] += len(fresh)
    totals['identified'] += sum(_key(event) in current for event in fresh)
    for field in ('sent','received'):
        totals[field] += 0
    conflicts, differences, work = 0, [], 0
    start = int(bridge.clock())
    floor = p.get('_floor',start)
    keys = sorted(current.keys() | incoming.keys() | uncertain.keys())
    split = bisect_right(keys,p.get('_rotation',''))
    rotation = ''
    for key in keys[split:] + keys[:split]:
        row, event = current.get(key), incoming.get(key)
        old = previous.get(key)
        flight = uncertain.get(key)
        if row is None:
            conflicts += 1
            continue
        state = _local(row)
        if initial or (key[:64] in newly and not flight):
            snapshot[key] = state
            incoming.pop(key,None)
            continue
        local = state[2:]
        changed = local != (old[2:] if old else [0,False])
        if not changed and not event and not flight:
            snapshot.setdefault(key,state)
            continue
        desired = _remote(event,row['duration']) if event else None
        try:
            _check(not _private(row) and (not old or state[:2]==old[:2]))
            _check(row['id'] not in blocked and fingerprint([row['feed'],row['episode']]) not in blocked)
            if work >= BATCH:
                # Carry the pending decision and retain the prior baseline.
                continue
            work += 1
            rotation = key
            now = int(bridge.clock())
            other = remote.current(row['feed'],row['episode'])
            desired = _remote(other,row['duration']) if other else None
            if event:
                _check(other==event and desired is not None and
                       floor <= event['timestamp'] <= now+60)
            if flight and flight['direction'] == 'received':
                # An older profile may still name 0.9.0 after a Rust upgrade.
                # Probe before interpreting the new receipt on worker restart.
                guard(bridge)
            latest = _snapshot(pine,row)
            _check(_state(latest)==local)
            if flight:
                _check(flight['goal']==local==desired and flight['identity']==state[:2]
                       and _reconciled(flight,pine,latest,other,row['duration']))
                totals[flight['direction']] += 1
                uncertain.pop(key)
            elif desired != local:
                _check(p['bidirectional'] and not (changed and event))
                direction = 'received' if event else 'sent'
                if direction == 'sent':
                    # Do not silently overwrite a newly arrived rPodder
                    # change missing from our original delta response.
                    _check(not other or other['timestamp'] < floor
                           or desired == (old[2:] if old else [0,False]))
                else:
                    _check(desired is not None)
                    if not desired[1] and desired[0]:
                        _check(desired[0] < row['duration']-pine.completion_margin_seconds)
                goal = desired if event else local
                guard(bridge)
                _check(not store.paused())

                def journal(evidence):
                    # Preserve earlier writes from this batch until their new
                    # baselines and cursor are committed together at cycle end.
                    _check(not store.paused())
                    uncertain[key] = dict(direction=direction,goal=goal,identity=state[:2],**evidence)
                    p.setdefault('_uncertain',{})[key] = uncertain[key]
                    _save(store,'rpodder',p)

                _confirm(pine,remote,row,direction,goal,latest,other,now,store,journal)
                uncertain.pop(key)
                state = state[:2]+goal
                totals[direction] += 1
            snapshot[key]=state
            incoming.pop(key,None)
        except Exception:
            conflicts += 1
            if len(differences) < 60:
                differences.append(dict(title=_label(row,p),local=_status(local),remote=_status(desired)))
    totals['conflicts'] = conflicts
    p.update(_account=identity,_rotation=rotation,_feeds=sorted(subscribed),_baseline=snapshot,
             _incoming=incoming,_seen=receipts[-20000:],_floor=floor,_uncertain=uncertain,
             stats=dict(totals),differences=differences)
