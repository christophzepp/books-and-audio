"""One episode guard for the native worker, optional peers and read-only views."""
from collections import Counter
import hashlib
import json
import re

import sync70

META = '_pine_metadata:'
NATIVE = '_podcast:'
HEADER = 'participants71'
REASON = 'metadata_repair_pending'
_DIGEST = re.compile('[0-9a-f]{64}')


def token(value):
    """Same encoding as podcast_sync.fingerprint, including non-ASCII URLs."""
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':')).encode()).hexdigest()


def intents(db):
    """Both the intent and journal must have cleared before releasing a participant."""
    if db is None:
        return
    for key, raw in db.execute("SELECT book,value FROM operations WHERE status='pending' AND book GLOB '_pine_metadata:*'"):
        yield key[len(META):], json.loads(raw or '{}')
    for key, raw in db.execute("SELECT id,value FROM state WHERE id GLOB '_pine_metadata:*' "
                               "AND json_extract(value,'$.stage')='intent'"):
        yield key[len(META):], json.loads(raw)


def pending(db):
    # The account guard also covers a partial/corrupt journal, without
    # interpreting a possibly incomplete payload.
    return bool(db.execute("SELECT 1 FROM operations WHERE status='pending' AND book GLOB '_pine_metadata:*' LIMIT 1").fetchone()
                or db.execute("SELECT 1 FROM state WHERE id GLOB '_pine_metadata:*' "
                              "AND json_extract(value,'$.stage')='intent' LIMIT 1").fetchone())


def separated(report):
    """Include blocks with no episode row. A positive row must not hide a block."""
    result = {row['id']:row for row in report.get('blocked', []) if isinstance(row,dict) and row.get('id')}
    for ident in report.get('pine_metadata_orphaned', []):
        result[ident] = dict(id=ident, title='PinePods-Metadaten', pine_reason_code=REASON,
                             reason='Die ausstehende Medienkorrektur ist noch nicht bestätigt.')
    return result


def _private_identifiers(blocked, record):
    """Read only typed identities. Never propagate raw URLs to the report or GUI."""
    if not isinstance(record,dict):
        return
    for field in ('native_episode_id','episode_id','episodeid'):
        value = record.get(field)
        if type(value) is int and value > 0:
            blocked.add(value)
    for fk,ek in (('feed_url','enclosure_url'),('feedurl','episodeurl'),('podcast','episode')):
        pair = [record.get(fk), record.get(ek)]
        if all(isinstance(v,str) and v for v in pair):
            blocked.add(token(pair))
    for section in ('source','mapping','before','metadata','target','route','pine_raw','raw','pinepods',
                    'pending','proof','reviewed_source'):
        if isinstance(record.get(section),dict):
            _private_identifiers(blocked, record[section])


def _eligible(row):
    return (row.get('progress_status') in ('unchanged','synced') and row.get('pine_status')=='enrolled'
            and row.get('pine_mode')!='status_only' and not sync70.podcast_issue(row))


def restrictions(report, bridge):
    """Collect persisted account-local IDs and both sides of reviewed addresses."""
    restricted = separated(report)
    blocked = set()
    for ident,record in intents(getattr(bridge,'db',None)):
        restricted.setdefault(ident, {})
        _private_identifiers(blocked,record)
    rows = report.get('episodes', [])
    for row in rows:
        if not _eligible(row) and row.get('id'):
            restricted.setdefault(row['id'],row)
    for row in [*restricted.values(), *rows]:
        if not _eligible(row) or row.get('id') in restricted:
            for address in (row.get('delivery_lookup'), row.get('source_lookup71')):
                if isinstance(address,str) and address:
                    blocked.add(address)
    for ident in restricted:
        for prefix in ('','_podcast_status:', '_pine_transition:', '_pine_alias:', META):
            _private_identifiers(blocked,bridge.load(prefix+ident))
    return blocked


def _scopes(bridge):
    cfg = bridge.config
    pod, jf, pine = (cfg.get(key) or {} for key in ('podcasts','jellyfin','pinepods'))
    core = token([cfg.get('abs_url'),pod.get('abs_library_id'),pod.get('expected_abs_user_id'),
                  pod.get('expected_abs_username'),jf.get('url'),jf.get('user_id'),
                  jf.get('username'),pod.get('jellyfin_library_id')])
    identity = getattr(getattr(bridge,'pinepods',None),'identity',None)
    identity = identity if isinstance(identity,dict) else {}
    peers = {**pine,**identity}
    return dict(core=core,pine=token([core,peers.get('base_url') or peers.get('url'),
                                     peers.get('username'), peers.get('native_user_id'),peers.get('device_id')]),
                enabled=bool(pod.get('pinepods_enabled')))


def _signature(row):
    return token([row.get(k) for k in ('id','progress_status','pine_status','pine_mode','participants',
                                       'pine_reason_code','pine_status_reason_code','delivery_lookup')])


def complete(report,bridge,original):
    """Bind the final result to the account, libraries and actual participating peers."""
    pending_ids = {key for key, _ in intents(bridge.db)}
    unmatched = pending_ids - {row['id'] for row in report.get('episodes', [])}
    for ident in sorted(unmatched - set(report.get('pine_metadata_orphaned', []))):
        report.setdefault('pine_metadata_orphaned', []).append(ident)
        if not any(row.get('id') == ident for row in report.get('blocked', [])):
            report.setdefault('blocked', []).append(dict(id=ident, title='PinePods-Metadaten',
                reason='Die ausstehende Medienkorrektur ist noch nicht bestätigt.'))
    for row in report.get('episodes',[]):
        ident = row['id']
        source = original.get(ident)
        if source and source!=row.get('delivery_lookup'):
            row['source_lookup71'] = source
        if ident in pending_ids:
            row['pine_reason_code'] = REASON
    report[HEADER] = dict(scopes=_scopes(bridge),at=report['at'],mode=report['mode'],
                          proof=token([_signature(row) for row in report.get('episodes',[])]))


def publish(report,config,bridge):
    scope = report.get(HEADER)
    rows = report.get('episodes',[])
    if not isinstance(scope,dict) or not isinstance(scope.get('scopes'),dict):
        return {}
    saved = scope['scopes']
    if (bridge is None or any(not _DIGEST.fullmatch(str(saved.get(k,''))) for k in ('core','pine'))
            or saved != _scopes(bridge) or saved['enabled'] != bool(config.get('pinepods_enabled'))
            or any(config.get(k) and config[k] != bridge.config.get('podcasts',{}).get(k)
                   for k in ('abs_library_id','jellyfin_library_id'))):
        return dict(stale=True)
    applied = bool(report.get('at') and report.get('at') == scope.get('at') and
                   report.get('mode') == scope.get('mode') == 'apply' and not report.get('fatal')
                   and token([_signature(row) for row in rows]) == scope.get('proof'))
    return dict(**saved, applied=applied, at=scope.get('at'))


def projected(report):
    """Return all distinct episodes. Merge separate and orphaned blocks before classification."""
    unmatched = separated(report)
    rows = [r for r in report.get('episodes', []) if isinstance(r,dict)]
    counts = Counter(r.get('id') for r in rows)
    for row in rows:
        ident = row.get('id')
        if not ident:
            continue
        if counts[ident] > 1:
            unmatched.setdefault(ident,dict(id=ident,reason='Mehrere Einträge zur selben Folge.'))
            counts[ident] -= 1
            continue
        extra = unmatched.pop(ident,None)
        if extra:
            row = dict(row,item_blocked=True,reason=extra.get('reason') or row.get('reason',''))
            if extra.get('pine_reason_code')==REASON:
                row.update(pine_reason_code=REASON)
        if row.get('pine_reason_code') == REASON:
            row = dict(row,item_blocked=True,pine_status='blocked')
        yield row
    for row in unmatched.values():
        yield dict(row,item_blocked=True,status='blocked',progress_status='blocked',
                   pine_status='blocked' if row.get('pine_reason_code')==REASON else row.get('pine_status'))


def impacts_pine(row):
    return (row.get('pine_status') in ('enrolled','blocked','waiting','joining')
            or bool(set(row.get('participants') or []) & {'pinepods','gpodder'})
            or sync70.podcast_issue(row))


def receipt(header,row):
    return token([header, _signature(row), row.get('status'), row.get('item_blocked'), row.get('can_review')])


def success(source,row):
    header = source.get(HEADER) or {}
    if (not header.get('applied') or not header.get('at') or header['at']!=source.get('at')
            or row.get('receipt71') != receipt(header,row)
            or row.get('item_blocked') or row.get('can_review') or sync70.podcast_issue(row)
            or row.get('status') not in ('ok','synced')):
        return ()
    peers = set(row.get('participants') or ())
    if not {'abs','jf'} <= peers:
        return ()
    pine = (header.get('enabled') and source.get('pinepods_enabled') and row.get('pine_status')=='enrolled'
            and {'pinepods','gpodder'} <= peers)
    return ('core','pine') if pine else ('core',)
