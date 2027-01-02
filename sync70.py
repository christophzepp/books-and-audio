"""One explicit local receipt per mapped title in an applied progress run."""
import hashlib
import json
import re
import uuid


def digest(*values):
    return hashlib.sha256(json.dumps(values, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def scope(bridge):
    cfg = bridge.config
    jf = cfg.get('jellyfin') or {}
    auto = cfg.get('auto_discovery') or {}
    bo = cfg.get('bookorbit_instance') or {}
    bb = cfg.get('bookbridge') or {}
    # Use only the account fingerprint, never expose credentials or deployment versions.
    return digest(cfg.get('mapping_provider', 'bookorbit'), cfg.get('abs_url'),
                  getattr(bridge, 'account70', None) if isinstance(getattr(bridge, 'account70', None), str) else None,
                  auto.get('abs_library_id'), auto.get('bo_library_ids'), cfg.get('bo_url'),
                  bo.get('user_id'), bo.get('libraries'), cfg.get('_bookorbit_storage'),
                  cfg.get('_bookorbit_activation'), bb.get('url'), bb.get('username'),
                  jf.get('enabled'), jf.get('url'), jf.get('user_id'), jf.get('audio_library_id'),
                  jf.get('ebook_library_id'), (jf.get('auto_ebooks') or {}).get('bo_library_id'))


def start(bridge, result):
    run = dict(at=result['at'], id=uuid.uuid4().hex, scope=scope(bridge), rows={})
    result['sync70'] = run
    return run


def identity(kind, row):
    return digest(kind, *[row.get(k) for k in ('abs_id', 'file_id', 'bo_id', 'bb_id', 'bo_library_id',
                                              'jf_id', 'title', 'fingerprint', 'sha256')])


def record(run, kind, mapping, action):
    if run is None:
        return
    key = identity(kind, mapping)
    # A duplicate in the same pass cannot be a unique success.
    if key in run['rows']:
        action = 'ambiguous'
    run['rows'][key] = action


def header(bridge, last):
    data = last.get('sync70')
    current = scope(bridge)
    if (last.get('fatal') or last.get('mode') != 'apply' or not isinstance(data, dict)
            or not data.get('at') or data['at'] != last.get('at') or data.get('scope') != current
            or not isinstance(data.get('id'), str) or not re.fullmatch('[a-f0-9]{32}', data['id'])
            or not isinstance(data.get('rows'), dict)):
        return {'scope': current}
    return dict(scope=current, run=data['id'], at=data['at'])


def attach(row, mapping, last, header):
    key = identity(row['type'], mapping)
    row['sync_scope'] = digest(header['scope'], key)
    if row['status'] in ('blocked', 'paused'):
        return
    action = last['sync70']['rows'].get(key) if header.get('run') else None
    if row['status'] == 'waiting' or action not in ('synced', 'unchanged'):
        row['status'] = 'waiting'
        row['reason'] = row.get('reason') or ('Abgleich noch nicht abgeschlossen.' if action else
                                               'Aktueller Abgleich für diesen Titel noch nicht bestätigt.')
        return
    row['sync_result'] = action
    row['sync_receipt'] = seal(header, row)


def seal(header, row):
    return digest(header, row['type'], row['id'], row.get('title'), row.get('bo_id'),
                  row.get('bb_id'), row.get('sync_scope'), row.get('sync_result'))


def confirmed(report, row):
    header = report.get('sync70')
    return (isinstance(header, dict) and bool(header.get('run')) and bool(header.get('scope'))
            and header.get('at') and header['at'] == report.get('last_cycle')
            and row.get('sync_scope') and row.get('sync_result') in ('synced', 'unchanged')
            and row.get('sync_receipt') == seal(header, row))


PODCAST_CAUSES = {
    'metadata_repair_pending', 'duration_mismatch', 'media_identity_mismatch', 'episode_identity_unresolved',
    'feed_missing', 'feed_ambiguous', 'episode_missing', 'episode_ambiguous',
    'source_identity_missing', 'source_identity_ambiguous', 'jellyfin_not_indexed',
    'variant_proof_required', 'variant_proof_stale', 'variant_identity_changed',
    'variant_initial_status_conflict', 'variant_concurrent_status_change',
    'variant_full_enrollment_review', 'variant_local_position_conflict',
    'variant_progress_missing', 'variant_pending_review',
}


def podcast_issue(row):
    # Waiting for the media window or playback to settle is normal.
    # An identity problem is actionable even when no duration override is available.
    return (row.get('pine_reason_code') in PODCAST_CAUSES or
            row.get('pine_status_reason_code') in PODCAST_CAUSES or
            row.get('can_retry_conflict') is True or row.get('pine_status') == 'blocked')
