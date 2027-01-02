"""Small host-side decisions for a serial, bounded media night.

The timer owns each slot once. These helpers neither schedule a service nor
submit a command. An admission may be reconsidered before its first submission
only. A later ordinary slot absorbs earlier work, with its normal interlocks.
"""
from datetime import datetime
import math
import time

FOLDERS = ('lidarr', 'readarr', 'bookshelf', 'chaptarr')
NATIVE = ('deferred_native_due', 'deferred_native_scheduled', 'deferred_recent_native_task')
REPORTED = ('native_success', 'native_end_only')
DISPLAY = ('tdarr_video', 'jellyfin_library', 'neutarr_evening', 'neutarr_tail',
           *(app + '_files' for app in FOLDERS))


def number(value):
    return type(value) in (int, float) and -1e15 < value < 1e15 and math.isfinite(value)


class LibraryBudget:
    """A rolling allowance after the former 23:55 cutoff, never beyond the grant."""

    def __init__(self, start, minutes, window, initial, *, pressure, available):
        self.start = start
        # A late start keeps the original allowance, never extra hours at the
        # expense of playback, Kopia or the remaining GPU phases. Unix seconds
        # make both DST transitions uneventful.
        reserve = min(window['tdarr_end'] + 3600, window['heavy_end'] - 90 * 60)
        self.initial = self.deadline = min(initial, window['finish'], start + min(minutes, 90) * 60)
        self.limit = min(window['finish'], start + min(minutes, 90) * 60, max(self.initial, reserve))
        self.pressure, self.available = pressure, available
        self.high = self.last = self.change = self.used = None
        self.steps = 0
        self.reason = 'fixed' if self.deadline >= self.limit else 'watching'
        self.throttled = False

    def summary(self):
        return dict(initial=self.initial, deadline=self.deadline, limit=self.limit,
                    steps=self.steps, reason=self.reason, pressure=self.throttled,
                    progress=None if self.high is None else round(self.high, 2))

    def observe(self, at, percent):
        """Called only for a correlated, still-running, locally submitted scan."""
        if (not number(at) or at < self.start or at >= self.deadline
                or self.last is not None and at <= self.last):
            return self.deadline
        if not number(percent) or not 0 <= percent <= 100:
            self.last = self.change = None
            self.reason = 'no_progress'
            return self.deadline
        # A lone measurement, a reset or an observation gap is not progress.
        if self.last is None or at - self.last > 90 or percent < self.high:
            self.change = None
        elif percent > self.high:
            self.change = at
        self.high, self.last = max(self.high or 0, percent), at
        if self.deadline >= self.limit or self.deadline - at > 30:
            return self.deadline
        if (self.change is None or self.change == self.used or at - self.change > 120):
            self.reason = 'no_progress'
            return self.deadline
        try:
            self.throttled = self.pressure() is True
        except Exception:
            self.throttled = False
        # A provider cooldown changes only the next increment. An active
        # storage/backup operation always vetoes any extra budget.
        try:
            if self.available() is not True:
                self.reason = 'locked'
                return self.deadline
        except Exception:
            self.reason = 'locked'
            return self.deadline
        self.used, self.steps = self.change, self.steps + 1
        self.deadline = min(self.limit, self.deadline + (120 if self.throttled else 300))
        self.reason = 'extended'
        return self.deadline


def retry_tdarr(receipt, launched, now, window):
    """Only the adapter's unsubmitted, idle playback veto is eligible."""
    return (launched is False and type(receipt) is dict and receipt.get('schema') == 1
            and receipt.get('stage') == 'tdarr' and receipt.get('status') == 'deferred'
            and receipt.get('reason') == 'playback_preferred' and receipt.get('idle') is True
            and receipt.get('may_be_running') is False and bool(receipt.get('request_id'))
            and not {'processed', 'published', 'deferred', 'failed', 'saved_bytes'}.intersection(receipt)
            and window['start'] <= now < window['tdarr_admission_end'] - 300
            and now < window['tdarr_encoder_end'] - 600 and now < window['tdarr_end'] - 1200)


def wait_idle(available, *, until, stopped, now=time.time, sleep=time.sleep,
              interval=15, attempts=10):
    """Wait for a short gate only. No command, lock or lease spans a sleep."""
    for _ in range(attempts):
        if stopped() or now() + interval >= until:
            return False
        sleep(interval)
        if stopped() or now() >= until:
            return False
        if available() is True and not stopped() and now() < until:
            return True
    return False


def admit_neutarr(ctx, name, can_start, window, local, *, wait=wait_idle):
    """Retry a transient negative preflight, never a search or a Lidarr sync."""
    def available():
        return bool(not ctx.STOP and window(name, local()) and can_start(ctx, name))
    if available():
        return True
    if name not in ('tail', 'evening') or ctx.STOP:
        return False
    # Leave five minutes for the original preflight and receipt. The original
    # engine still checks its own ledger, job window, capacity and backup.
    until = window(name, local()) - 300
    return wait(available, until=until, stopped=lambda: ctx.STOP, attempts=8)


def _stamp(value):
    if type(value) is not str:
        raise ValueError
    parsed = datetime.fromisoformat(value[:-1] + '+00:00' if value.endswith('Z') else value)
    if parsed.tzinfo is None:
        raise ValueError
    return parsed.timestamp()


def _rows(rows):
    if (type(rows) is not list or not rows or len(rows) > 1024
            or any(type(r) is not dict or type(r.get('id')) is not int or r['id'] <= 0 for r in rows)
            or len({r['id'] for r in rows}) != len(rows)):
        raise ValueError
    return rows


def native_scan(tasks, commands, start, now, expected_id=None):
    """Correlate the full scheduled scan, not a manual per-artist rescan.

    Task timestamps alone may reflect failure. Aged out or inconclusive
    commands can establish an end time but never success or permission to write.
    """
    try:
        job, = [r for r in _rows(tasks) if r.get('taskName') == 'RescanFolders']
        if (job.get('interval') != 1440 or expected_id is not None and (
                type(expected_id) is not int or expected_id != job['id'])):
            return None
        begin, end = _stamp(job['lastStartTime']), _stamp(job['lastExecution'])
        if not start <= begin <= end <= now:
            return None
    except (ValueError, KeyError, TypeError, OverflowError, OSError):
        return None
    evidence = dict(outcome='native_end_only', at=end)
    try:
        matches = []
        for cmd in _rows(commands):
            if cmd.get('name') != 'RescanFolders':
                continue
            if cmd.get('status') not in ('completed', 'failed', 'cancelled', 'aborted'):
                return evidence
            if (abs(_stamp(cmd['started']) - begin) <= 2 and abs(_stamp(cmd['ended']) - end) <= 2):
                matches.append(cmd)
            elif _stamp(cmd['ended']) >= begin:
                return evidence
        cmd, = matches
        body = cmd.get('body')
        if (type(body) is not dict or cmd.get('trigger') != 'scheduled'
                or body.get('trigger', 'scheduled') != 'scheduled'
                or any(body.get(k) for k in ('folders', 'artistIds', 'authorIds', 'artistId', 'authorId'))
                or cmd.get('status') != 'completed' or cmd.get('result') != 'successful'
                or cmd.get('exception') or not start <= _stamp(cmd['started']) <= _stamp(cmd['ended']) <= now):
            return evidence
        return dict(evidence, outcome='native_success', command=cmd['id'])
    except (ValueError, KeyError, TypeError, OverflowError, OSError):
        return evidence


def undispatched(row):
    return (type(row) is dict and row.get('command_id') is None
            and row.get('reason') != 'deadline_no_safe_cancel'
            and all(row.get(k, False) is False for k in (
                'may_be_running', 'inflight', 'dispatch_attempted', 'submission_intent',
                'submitted', 'command_id_present')))


def eligible_folder(phase):
    name = phase.get('name')
    state = phase.get('status')
    receipt = phase.get('receipt', {})
    if (name not in {app + '_files' for app in FOLDERS} or not undispatched(phase)
            or phase.get('may_be_running') is not False or not undispatched(receipt)):
        return False
    return ((state == 'deferred_budget' and not receipt) or
            (state in NATIVE and receipt.get('state') == state and receipt.get('started', False) is False
             and receipt.get('stage') == name[:-6] + '_rescan'
             and receipt.get('may_be_running') is False))


def probe_folders(chain, request_for, epoch, *, now=time.time):
    """Advisory reads after the last media phase. Never repair by sending a POST."""
    for phase in chain.record['phases']:
        if not eligible_folder(phase):
            continue
        if now() + 30 >= chain.window['finish']:
            break
        app = phase['name'][:-6]
        try:
            chain.checkpoint()
            before = epoch(app)
            if not before:
                continue
            request = request_for(app)
            status, tasks = request('GET', '/api/v1/system/task', timeout=3)
            if status != 200:
                continue
            status, commands = request('GET', '/api/v1/command', timeout=3)
            if not before == epoch(app):
                continue
            task = (phase.get('receipt') or {}).get('native_task') or {}
            proof = native_scan(tasks, commands if status == 200 else None,
                                chain.window['start'], now(), task.get('id'))
            if proof:
                phase['native62'] = proof
        except Exception:
            continue  # Untrusted evidence never turns a deferral into a success.


def summary(record):
    """Small allow-list for the GUI. No URLs, commands, IDs or library paths."""
    items = {}
    budget = None
    for phase in record.get('phases', []):
        name = phase.get('name')
        if name not in DISPLAY:
            continue
        if name == 'jellyfin_library' and type(phase.get('budget62')) is dict:
            b = phase['budget62']
            if (all(number(b.get(k)) for k in ('initial', 'deadline', 'limit'))
                    and 0 < b['initial'] <= b['deadline'] <= b['limit'] <= b['initial'] + 1800
                    and type(b.get('steps')) is int and 0 <= b['steps'] <= 16):
                budget = dict(initial=b['initial'], deadline=b['deadline'], limit=b['limit'],
                              steps=b['steps'], pressure=b.get('pressure') is True,
                              reason=b.get('reason') if b.get('reason') in (
                                  'fixed', 'watching', 'no_progress', 'locked', 'extended') else 'unknown')
        state = phase.get('status')
        if state == 'completed' and phase.get('retry62') is True:
            items[name] = 'caught_up'
        elif type(state) is str and state.startswith('deferred'):
            proof = phase.get('native62')
            if not undispatched(phase) or not undispatched(phase.get('receipt', {})):
                items[name] = 'review'
            elif eligible_folder(phase) and type(proof) is dict and proof.get('outcome') in REPORTED:
                items[name] = proof['outcome']
            elif state in ('deferred_book_pilot', 'deferred_lidarr_external_search'):
                items[name] = 'review'
            else:
                items[name] = 'next_slot'
    for key in ('tail', 'evening'):
        extra = (record.get('neutarr') or {}).get(key, {})
        if extra.get('status') == 'deferred':
            items['neutarr_' + key] = 'next_slot'
        elif extra.get('status') == 'completed' and extra.get('retry62') is True:
            items['neutarr_' + key] = 'caught_up'
    return dict(items=items, budget=budget)
