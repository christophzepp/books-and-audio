"""Private service observations. Only bounded counters and fixed messages leave a worker."""
import logging
import os
import threading

from operations22 import digest

LOG = logging.getLogger(__name__)
TASKS = 'cardcal26.tasks'
PODCASTS = 'rpodder27.sync'
STREAMS = 'livetv26.streams'
STREAM_STATUS = 'livetv26.failures71'
MESSAGES = {
    TASKS: {
        'automatic_stopped': 'Aufgaben · Automatik nach einem Fehler gestoppt. Lauf prüfen und erneut freigeben.',
        'task_conflict': 'Aufgaben · Offene Konflikte prüfen.',
        'task_failed': 'Aufgaben · Letzten Lauf prüfen.',
        'verified': 'Aufgaben · Prüfung erfolgreich.',
    },
    PODCASTS: {
        'podcast_unconfirmed': 'rPodder · Bestätigung einer Übertragung steht aus.',
        'podcast_unavailable': 'rPodder · Verbindung oder Zuordnung prüfen.',
        'podcast_conflict': 'rPodder · Offene Konflikte beim Hörstand prüfen.',
        'verified': 'rPodder · Abgleich wieder bestätigt.',
    },
    STREAMS: {
        'stream_unavailable': 'LiveTV · Senderlisten wiederholt nicht abrufbar.',
        'verified': 'LiveTV · Betroffene Senderlisten wieder abrufbar.',
    },
}


def _publish(ops, key, cause, count):
    if not count:
        cause = 'verified'
    message = MESSAGES[key][cause]
    status = 'failed' if count else 'ok'
    ops.put('services71.' + key, dict(status=status, cause=cause,
                                     count=min(count, 1000000), at=int(ops.clock())))
    # Operations suppresses duplicate alerts and recoveries with no preceding incident.
    ops.notify(key, message, 'critical' if count else 'recovered')


def tasks(ops, policy):
    try:
        if not policy.get('runs'):
            return
        row = policy['runs'][0]
        if policy.get('autoStopped71'):
            return _publish(ops, TASKS, 'automatic_stopped', 1)
        if row.get('conflicts'):
            return _publish(ops, TASKS, 'task_conflict', int(row['conflicts']))
        _publish(ops, TASKS, 'task_failed', int(row['status'] != 'ok'))
    except Exception:
        LOG.warning('Aufgabenstatus konnte nicht gespeichert werden.')


def podcasts(store, profile):
    try:
        ops = getattr(store, 'operations71', None)
        if ops is None:
            if not os.getenv('BA22_ROOT'):
                return
            from operations22 import Operations
            ops = Operations()
        if profile.get('_uncertain'):
            return _publish(ops, PODCASTS, 'podcast_unconfirmed', len(profile['_uncertain']))
        if not profile.get('healthy'):
            return _publish(ops, PODCASTS, 'podcast_unavailable', 1)
        count = int(profile.get('stats', {}).get('conflicts', 0))
        if not count and profile.get('_incoming'):
            # A bounded batch with deferred events is not a recovery receipt.
            return
        _publish(ops, PODCASTS, 'podcast_conflict', count)
    except Exception:
        LOG.warning('rPodder-Status konnte nicht gespeichert werden.')


class StreamChecks:
    """Track actual upstream requests, including fallback to stale playlists."""
    def __init__(self, ops, valid=lambda: True):
        self.ops = ops
        self.valid = valid
        self.lock = threading.Lock()

    def __call__(self, slug, ok):
        try:
            with self.lock:
                if not self.valid():
                    return
                key = digest(['channel71', slug])
                failed = self.ops.get(STREAM_STATUS, {})
                if ok and key not in failed:
                    return
                previous = failed.get(key, 0)
                if ok:
                    failed.pop(key, None)
                else:
                    failed[key] = min(3, previous + 1)
                if previous != failed.get(key, 0):
                    self.ops.put(STREAM_STATUS, failed)
                if previous >= 3 or failed.get(key, 0) >= 3:
                    count = sum(value >= 3 for value in failed.values())
                    _publish(self.ops, STREAMS, 'stream_unavailable', count)
        except Exception:
            # Observations never turn a valid media response into a failure.
            LOG.warning('LiveTV-Status konnte nicht gespeichert werden.')
