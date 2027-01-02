"""Bounded results for authenticated service requests, independent of process health."""
import logging

LOG = logging.getLogger(__name__)
TRACK = 'tracking26.fetch'
MUSIC = 'lidarr29.search'
BOOK = 'book30.search.'
THRESHOLD = 3
STORE = 'requests72.'


def route(key):
    if key == TRACK:
        return 'deliveries', 'Floppy · Abruf aus PinePods'
    if key == MUSIC:
        return 'music22', 'Lidarr · Quellensuche'
    if key.startswith(BOOK):
        from booksources30 import CLIENTS
        client = key[len(BOOK):]
        if client in CLIENTS:
            return 'books', 'Buchsuche · ' + client
    return None


def current(ops, con, key, revision):
    if key == TRACK:
        from tracking26 import POLICY
        cfg = ops.get(POLICY, {}, con)
        return cfg.get('enabled') and cfg.get('rev') == revision
    if key == MUSIC:
        from lidarr29 import PROFILE
    else:
        from booksources30 import PROFILE
    return ops.get(PROFILE, {}, con).get('revision') == revision


def retire(ops, con, key):
    ops.retire(con, key, 'Zugehöriges Dienstprofil entfernt oder geändert.')
    ops.put(STORE + key, {}, con)


def status(ops, key, con=None):
    data = ops.get(STORE + key, {}, con)
    if not data:
        return {}
    return {k:data[k] for k in ('last', 'last_ok', 'failures', 'code', 'retry_at', 'alarm')}


def record(ops, key, revision, started, code, retry=0):
    """No client addresses, feed names, queries, error text or credentials in observations."""
    try:
        if code != 200 and code != 429 and not 500 <= code < 600:
            return
        _, title = route(key)
        with ops.transaction() as con:
            if not current(ops, con, key, revision):
                return
            old = ops.get(STORE + key, {}, con)
            if old.get('started', 0) > started:
                return
            now = int(ops.clock())
            failures = min(999999, old.get('failures', 0)+1) if code != 200 else 0
            delay = min(86400, max(0, int(retry))) if str(retry).isdecimal() else 0
            # Rapid retries inside an explicit cooldown do not replace the retry deadline.
            retry_at = max(old.get('retry_at', 0), now+delay if delay else 0) if failures else 0
            alarm = failures >= THRESHOLD
            item = dict(last=now, started=started, last_ok=old.get('last_ok') if failures else now,
                        failures=failures, code=code, retry_at=retry_at, alarm=alarm)
            ops.put(STORE + key, item, con)
            if failures == 1 or old.get('alarm', False) != alarm or (old.get('failures') and not failures):
                ops.log(con, key.split('.')[0], key, 'request72', 'error' if failures else 'done')
            if alarm and not old.get('alarm'):
                message = ' · Abfragelimit wiederholt erreicht.' if code == 429 else ' · Wiederholter Abruffehler.'
                ops.notice_in(con, key, title + message, 'critical')
            elif old.get('alarm') and not failures:
                ops.notice_in(con, key, title + ' · Abruf wieder erfolgreich.', 'recovered')
    except Exception:
        LOG.warning('Prüfergebnis für Dienstanfrage konnte nicht gespeichert werden.')
