"""Cross-profile AI budgets. UTC calendar boundaries, provider receipts and fallback prices."""

import calendar
import json
import math
import time

from ai22_providers import AIError


def periods(now):
    year, month = time.gmtime(now)[:2]
    return now - now % 86400, calendar.timegm((year, month, 1, 0, 0, 0))


def config(conn):
    from ai22 import load

    return load(conn, 'budget46', dict(day=0, month=0, rates=[], revision=0))


def revoke(conn, profile):
    from ai22 import save

    cfg = config(conn)
    filtered = [line for line in cfg['rates'] if line['profile'] != profile]
    if filtered != cfg['rates']:
        cfg.update(rates=filtered, revision=cfg['revision'] + 1)
        save(conn, 'budget46', cfg)


def configure(conn, data):
    from ai22 import _number, _profiles, _target, save

    conn.execute('BEGIN IMMEDIATE')
    previous = config(conn)
    if data.get('revision') != previous['revision']:
        raise AIError('stale')
    targets = data.get('rates')
    if not isinstance(targets, list) or len(targets) > 200:
        raise AIError('field')
    profiles = _profiles(conn)
    rates, seen = [], set()
    for raw in targets:
        row = _target(raw, profiles)
        pair = row['profile'], row['model']
        if pair in seen:
            raise AIError('duplicate')
        seen.add(pair)
        for side in ('input', 'output'):
            row[side] = _number(raw.get(side), 0, 1000000, False)
        rates.append(row)
    result = dict(
        revision=previous['revision'] + 1,
        rates=rates,
        day=_number(data.get('day'), 0, 1000000, False),
        month=_number(data.get('month'), 0, 1000000, False),
    )
    save(conn, 'budget46', result)
    return result


def spent(conn, start, now, profile=None):
    # A reservation straddling midnight must not free a new budget while still in flight.
    sql = "SELECT coalesce(sum(cost),0) FROM ledger WHERE (at>=? OR (status='running' AND at>=?))"
    args = [start, now - 605]
    if profile:
        sql += " AND profile=?"
        args.append(profile)
    return float(conn.execute(sql, tuple(args)).fetchone()[0])


def prices(cfg, p, model):
    rate = next((r for r in cfg['rates'] if r['profile'] == p['id'] and r['model'] == model), None)
    a, b = (rate['input'], rate['output']) if rate else (p['rate'], p['rate'])
    return a or p['rate'], b or p['rate']


def reserve(conn, now, p, model, input_limit, output_limit):
    cfg = config(conn)
    a, b = prices(cfg, p, model)
    upper = (max(p['rate'], a) * input_limit + max(p['rate'], b) * output_limit) / 1e6
    day, month = periods(now)
    if (cfg['day'] or cfg['month'] or p['daily']) and not p['local'] and (not a or not b):
        raise AIError('price')
    for limit, start, profile in (
        (p['daily'], day, p['id']),
        (cfg['day'], day, None),
        (cfg['month'], month, None),
    ):
        if limit and spent(conn, start, now, profile) + upper > limit:
            raise AIError('budget')
    return upper, (a, b)


def token_count(value):
    return value if type(value) is int and 0 <= value < 10000000 else None


def settle(reserved, rates, inp, out, cost):
    valid = token_count(inp) is not None and bool(token_count(out))
    tokens = inp + out if valid else 0
    if type(cost) in (float, int) and 0 <= cost < 1e9 and math.isfinite(cost):
        return cost, tokens, 'provider'
    if valid and all(rates):
        return (rates[0] * inp + rates[1] * out) / 1e6, tokens, 'estimate'
    if any(rates) and not all(rates):
        return reserved, tokens, 'unknown'
    return reserved, tokens, 'reserved' if reserved else 'unknown'


def savings(cache):
    """Historical cost of the same answer, never a provider credit or a fresh charge."""
    known = cache.get('basis') in ('provider', 'estimate')
    return dict(saved_tokens=cache.get('tokens') or 0, avoided=cache.get('cost') if known else None)


def receipt(conn, row_id, source, inp, out, *, cache=None, scope=None, revision=None):
    from ai22 import load, save

    row = dict(id=row_id, basis=source, input=token_count(inp), output=token_count(out), revision=revision)
    if cache:
        row.update(savings(cache))
    if scope:
        row['case_scope'] = scope
    # No DDL change to the installed PostgreSQL schema. Keep each receipt for
    # exactly the ledger's lifetime, even after the 150-entry GUI ring rotates.
    save(conn, 'receipt69:' + str(row_id), row)
    if source in ('cache', 'blocked'):
        return
    values = load(conn, 'receipts46', [])
    # Carry forward the receipts still available on upgrade before the ring
    # overwrites them. Do not revive entries beyond the ledger retention period.
    if len(values) >= 150 and 'revision' not in values[0]:
        old = values[0]
        if conn.execute('SELECT 1 FROM ledger WHERE id=?', (old['id'],)).fetchone():
            save(conn, 'receipt69:' + str(old['id']), old)
    values.append(row)
    save(conn, 'receipts46', values[-150:])


def _records(conn, where, args, suffix=''):
    """Load historical entries without claiming that a missing price means free."""
    from ai22 import load

    recent = {r['id']: r for r in load(conn, 'receipts46', [])}
    fields = ('id', 'at', 'task', 'profile', 'model', 'route', 'status', 'latency', 'tokens', 'cost')
    sql = """SELECT l.id,l.at,l.task,l.profile,l.model,l.route,l.status,l.latency,l.tokens,l.cost,c.data
             FROM ledger l LEFT JOIN config c ON c.name='receipt69:' || CAST(l.id AS TEXT)
             WHERE """ + where + ' ' + suffix
    for raw in conn.execute(sql, args):
        row = dict(zip(fields, raw))
        proof = json.loads(raw[10]) if raw[10] else recent.get(row['id'])
        if proof:
            row.update(proof)
            if row['basis'] == 'reserved' and not row['cost']:
                row['basis'] = 'unknown'
        elif row['status'] == 'cache':
            row['basis'] = 'cache'
        elif row['status'] == 'running':
            row['basis'] = 'reserved' if row['cost'] else 'unknown'
        elif row['cost']:
            row['basis'] = 'legacy'
        elif row['status'] in ('denied', 'budget', 'price', 'busy', 'context', 'probe', 'stream', 'off'):
            row['basis'] = 'blocked'
        else:
            row['basis'] = 'unknown'
        yield row


def _empty():
    return dict(attempts=0, failures=0, tokens=0, cost=0, provider=0, estimate=0, reserved=0,
                legacy=0, unknown=0, cache=0, blocked=0, avoided=0, avoided_unknown=0, saved_tokens=0)


def _count(bucket, row):
    bucket['attempts'] += 1
    bucket['tokens'] += row['tokens'] or 0
    bucket['cost'] += row['cost'] or 0
    bucket['failures'] += int(row['status'] not in ('running', 'ok', 'cache'))
    basis = row['basis']
    if basis in ('provider', 'estimate', 'reserved', 'legacy'):
        bucket[basis] += row['cost'] or 0
    elif basis == 'cache':
        bucket['cache'] += 1
        bucket['saved_tokens'] += row.get('saved_tokens', 0)
        if row.get('avoided') is None:
            bucket['avoided_unknown'] += 1
        else:
            bucket['avoided'] += row['avoided']
    elif basis == 'blocked':
        bucket['blocked'] += 1
    else:
        bucket['unknown'] += 1


def usage(conn, start, end):
    result = _empty()
    for row in _records(conn, 'l.at>=? AND l.at<?', (start, end)):
        _count(result, row)
    return result


def dashboard(conn):
    """One pass over the longest display period, no provider or media requests."""
    now = int(time.time())
    day, month = periods(now)
    week = now - 7 * 86400
    daily, monthly, totals, latest, unknown_by_profile = _empty(), _empty(), {}, {}, {}
    for row in _records(conn, 'l.at>=?', (min(month, week),)):
        if row['at'] >= day:
            _count(daily, row)
            if row['basis'] == 'unknown':
                profile = row['profile']
                unknown_by_profile[profile] = unknown_by_profile.get(profile, 0) + 1
        if row['at'] >= month:
            _count(monthly, row)
        if row['at'] >= week:
            key = row['task'], row['profile'], row['model']
            if key not in totals:
                totals[key] = dict(_empty(), task=key[0], profile=key[1], model=key[2])
            _count(totals[key], row)
    # Last run, successful provider contact, failure and functional test can be
    # outside the displayed week. The latest 100 attempts are not representative.
    for name, condition in (
        ('check', "route LIKE 'check69.%'"),
        ('live', "route NOT LIKE 'check69.%'"),
        ('success', "route NOT LIKE 'check69.%' AND status='ok'"),
        ('failure', "route NOT LIKE 'check69.%' AND status NOT IN ('ok','cache','running')"),
    ):
        query = 'l.id IN (SELECT MAX(id) FROM ledger WHERE ' + condition + ' GROUP BY task)'
        for row in _records(conn, query, ()):
            latest.setdefault(row['task'], {})[name] = row
    budget = state(conn)
    budget.update(usageDay=daily, usageMonth=monthly, unknownByProfile=unknown_by_profile)
    return dict(budget46=budget, attempts=list(_records(conn, '1=1', (), 'ORDER BY l.id DESC LIMIT 100')),
                totals=list(totals.values()), latest=latest)


def state(conn):
    from ai22 import load

    now = int(time.time())
    day, month = periods(now)
    return dict(
        **config(conn),
        spentDay=spent(conn, day, now),
        spentMonth=spent(conn, month, now),
        receipts=load(conn, 'receipts46', []),
    )
