"""Cross-profile AI budgets. UTC calendar boundaries, provider receipts and fallback prices."""

import calendar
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


def reserve(conn, now, p, model, input_limit, output_limit):
    cfg = config(conn)
    rate = next((r for r in cfg['rates'] if r['profile'] == p['id'] and r['model'] == model), None)
    a, b = (rate['input'], rate['output']) if rate else (p['rate'], p['rate'])
    a, b = a or p['rate'], b or p['rate']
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


def settle(reserved, rates, inp, out, cost):
    valid = all(type(x) is int and 0 <= x < 10000000 for x in (inp, out)) and out > 0
    tokens = inp + out if valid else 0
    if type(cost) in (float, int) and 0 <= cost < 1e9 and math.isfinite(cost):
        return cost, tokens, 'provider'
    if valid and any(rates):
        return (rates[0] * inp + rates[1] * out) / 1e6, tokens, 'estimate'
    return reserved, tokens, 'reserved' if reserved else 'unknown'


def receipt(conn, row_id, source, inp, out):
    from ai22 import load, save

    values = load(conn, 'receipts46', [])
    values.append(
        dict(
            id=row_id,
            basis=source,
            input=inp if type(inp) is int else None,
            output=out if type(out) is int else None,
        )
    )
    save(conn, 'receipts46', values[-150:])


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
