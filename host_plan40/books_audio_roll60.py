"""Small, fixed-scope filter for an existing root Docker event monitor.

Only defer a known Compose handover when the monitor can record a mandatory
follow-up in its persistent database. No network, command or Docker access.
"""
import datetime as dt
import json
import os
from pathlib import Path
import re
import stat
import time

PROJECT = 'book-progress-sync'
SERVICES = {PROJECT: PROJECT, 'bookorbit-read-aloud-witness': 'bookorbit-read-aloud-witness',
            PROJECT+'-restore-check-1': 'restore-check'}
BASE = Path('/run/books-audio-roll60')
NS = 10**9
ARM = 900 * NS
STOP = 90 * NS
READY = 360 * NS


def require(value):
    if not value:
        raise ValueError('Wechsel nicht bestätigt')


def stamp(value):
    seen = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
    require(seen.tzinfo is not None)
    return int(seen.timestamp() * NS)


def read(path, uid):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, 'rb') as stream:
        st = os.fstat(fd)
        require(stat.S_ISREG(st.st_mode) and st.st_uid == st.st_gid == uid and st.st_nlink == 1
                and stat.S_IMODE(st.st_mode) == 0o600 and 0 < st.st_size <= 4096)
        body = stream.read(st.st_size + 1)
        require(len(body) == st.st_size and os.fstat(fd).st_ctime_ns == st.st_ctime_ns)
    return body, st


def unique(items):
    result = dict(items)
    require(len(result) == len(items))
    return result


def permit():
    for parent in (BASE, *BASE.parents):
        st = parent.lstat()
        require(stat.S_ISDIR(st.st_mode) and st.st_uid == 0 and not st.st_mode & 0o022)
    body, info = read(BASE/'permit.json', 0)
    doc = json.loads(body, object_pairs_hook=unique)
    signal, trigger = read(BASE/'start', 1000)
    image = doc['target']
    require(re.fullmatch(r'sha256:[a-f0-9]{64}', image) and signal == image.encode()
            and re.fullmatch(r'sha256:[a-f0-9]{64}', doc['source']) and image != doc['source']
            and doc['boot'] == Path('/proc/sys/kernel/random/boot_id').read_text().strip())
    when = trigger.st_ctime_ns
    require(type(doc['issued']) is int and doc['issued']-NS <= info.st_ctime_ns <= when <= doc['issued'] + ARM
            and abs(when-trigger.st_mtime_ns) <= NS and when <= time.time_ns() <= when + READY)
    require(set(doc['old']) == set(SERVICES) and len({v['id'] for v in doc['old'].values()}) == 3)
    for row in doc['old'].values():
        require(re.fullmatch('[a-f0-9]{64}', row['id']) and 0 < stamp(row['started']) < doc['issued'])
    return doc, when


def labels(name, attrs):
    return (attrs.get('com.docker.compose.project') == PROJECT
            and attrs.get('com.docker.compose.service') == SERVICES[name]
            and attrs.get('com.docker.compose.oneoff', '').lower() == 'false')


def clean(container):
    st = container['State']
    return (st.get('OOMKilled') is False and st.get('Restarting') is False and st.get('Paused') is False
            and st.get('Dead') is False and container['RestartCount'] == 0
            and st.get('Health', {}).get('Status') != 'unhealthy')


def replacement(c, name, old, target, when, deadline):
    return (re.fullmatch('[a-f0-9]{64}', c['Id']) and c['Id'] != old and c['Image'] == target
            and labels(name, c['Config']['Labels']) and clean(c)
            and when <= stamp(c['Created']) <= deadline)


def key(name):
    return 'books-audio-roll60:' + name


def defer(name, doc, when, put):
    put(key(name), dict(old=doc['old'][name]['id'], target=doc['target'], when=when,
                        deadline=when + READY))
    return True


def removed(name, ident, attrs, at, put):
    if name not in SERVICES or attrs.get('exitCode') != '143':
        return False
    try:
        doc, when = permit()
        if (ident == doc['old'][name]['id'] and labels(name, attrs)
                and when <= at <= min(time.time_ns(), when + STOP)):
            return defer(name, doc, when, put)
    except Exception:
        pass  # The existing alert path must survive every proof or database failure.
    return False


def transition(c, put):
    """Call under the monitor's service lock. Leave the last normal state intact."""
    try:
        name = c['Name'].lstrip('/')
        attrs = c['Config']['Labels']
        if attrs.get('com.docker.compose.project') != PROJECT:
            return False
        service = attrs.get('com.docker.compose.service')
        canonical, = [k for k, v in SERVICES.items() if v == service]
        if not labels(canonical, attrs) or not clean(c):
            return False
        doc, when = permit()
        old = doc['old'][canonical]
        state = c['State']
        if c['Id'] == old['id']:
            if (name == canonical and state['Status'] == 'exited' and state.get('ExitCode') in (0, 143)
                    and c['Image'] == doc['source'] and state['StartedAt'] == old['started']
                    and when <= stamp(state['FinishedAt']) <= min(time.time_ns(), when + STOP)):
                return defer(name, doc, when, put)
        elif replacement(c, canonical, old['id'], doc['target'], when, when+READY):
            # Compose may create the replacement under a short-lived prefixed name.
            if (name in (canonical, old['id'][:12]+'_'+canonical)
                    and (state['Status'] == 'created' or
                         state['Status'] == 'running' and state.get('Health', {}).get('Status') == 'starting')):
                return defer(canonical, doc, when, put)
    except Exception:
        pass
    return False


def waiting(name, get):
    if name not in SERVICES:
        return False
    try:
        row = get(key(name))
        doc, when = permit()
        return (row and row['when'] == when and row['deadline'] == when + READY
                and row['old'] == doc['old'][name]['id'] and row['target'] == doc['target'])
    except Exception:
        return False


def reconcile(get, put, inspect, emit):
    """Check durable pending handovers at each scan, including after monitor restart."""
    for name in SERVICES:
        row = get(key(name))
        if not row:
            continue
        ready = False
        try:
            c = inspect(name)
            state = c['State']
            health = state.get('Health', {}).get('Status')
            ready = (c['Name'] == '/'+name and
                     replacement(c, name, row['old'], row['target'], row['when'], row['deadline'])
                     and state['Status'] == 'running' and state['Running'] is True
                     and row['when'] <= stamp(state['StartedAt']) <= row['deadline']
                     and (health == 'healthy' or (SERVICES[name] == 'restore-check' and health is None)))
        except Exception:
            pass
        if not ready and waiting(name, get):
            continue
        if not ready:
            emit(['books-audio-roll60', name, row['old'], row['when']], 'server-health',
                 'Dienstwechsel nicht bestätigt: '+name,
                 'Der erwartete Ersatzcontainer ist nicht nachweislich bereit. Bitte Dockge und Docker prüfen.', 4)
        put(key(name), None)
