"""Deterministic, offline regression runner for the operator-owned JSON catalogue.

Exercises the same settings, cache and retry code as real searches. No network,
credentials, provider cookies, database writes or application-wide clocks.
"""

import time

import providers31 as api
from music_audio import Review

HOST = "https://library.invalid"
ROUTE = HOST + "/.well-known/books-audio-session"


class Clock:
    def __init__(self):
        self.base = int(time.time()) + 2
        self.elapsed = 0

    def time(self):
        return self.base + self.elapsed

    def monotonic(self):
        return self.elapsed

    def sleep(self, interval):
        self.elapsed += interval


class Memory(dict):
    put = dict.__setitem__


def run(settings):
    # Only three integers from the form are read. URL, user data and secrets
    # never come from the live profile, even when a session already exists.
    opts = {k: settings.get(k, api.DEFAULT[k]) for k in api.LIMITS}
    clock = Clock()
    result = []

    def record(label, ok, notes):
        result.append(dict(name=label, passed=bool(ok), details=notes))

    cfg = {"url": HOST}
    ctx = {"ops": Memory(), "media_allowed": lambda: True, "seal": str, "unseal": str}
    cache = {}
    cookie = "library.invalid\tFALSE\t/\tTRUE\t" + str(clock.base + 172800) + "\t__Host-ba_session\tfixture"
    params = dict(opts, endpoint=HOST, verify=True, cookie=cookie)
    api.set_session(cfg, params, ctx, cache=cache)

    def denied(fn):
        try:
            fn()
        except Review:
            return True
        return False

    record(
        "Katalogadresse",
        denied(
            lambda: api.set_session(
                dict(cfg), dict(params, endpoint="https://other.invalid"), ctx, cache=cache
            )
        ),
        "Ein abweichender Ursprung wird verworfen.",
    )
    record(
        "Sitzungsdatei",
        denied(lambda: api.cookie_from_text(cookie.replace("library.invalid", "other.invalid"), HOST)),
        "Die Testdatei gilt ausschließlich für ihre eigene Domain.",
    )
    calls = []

    def reader(method, url, *, headers, timeout, params):
        calls.append(url)
        api.ensure(method == "GET" and headers == {"Cookie": "__Host-ba_session=fixture"} and timeout > 0)
        if url == ROUTE:
            return dict(active=True, audience=HOST, expires=clock.base + 172800)
        api.ensure(url == HOST + "/search")
        return {"items": []}

    def query(fn=reader, probe=False):
        return api.catalogue(cfg, ctx, {}, {}, clock=clock, reader=fn, cache=cache, probe=probe)

    query()
    query()
    before = calls.count(ROUTE)
    clock.sleep(opts["cache_minutes"] * 60)
    query()
    record(
        "Sitzungsspeicher",
        before == 1 and calls.count(ROUTE) == 2,
        f"Erneute Prüfung nach {opts['cache_minutes']} Minuten simulierter Zeit.",
    )

    def late(*args, timeout, **kwargs):
        clock.sleep(timeout + 0.001)
        return {}

    record("Zeitlimit", denied(lambda: query(late)), f"Antwort nach {opts['timeout_ms']} ms verworfen.")
    cache.clear()
    attempts = []

    def unavailable(*a, **kw):
        attempts.append(1)
        raise api.Temporary()

    start = clock.monotonic()
    stopped = denied(lambda: query(unavailable))
    bounded = (
        1 <= len(attempts) <= opts["attempts"]
        and clock.monotonic() - start <= opts["timeout_ms"] / 1000 + 0.00001
    )
    record(
        "Vorübergehender Ausfall",
        stopped and bounded,
        f"{len(attempts)} von bis zu {opts['attempts']} Versuchen innerhalb des Zeitlimits.",
    )

    def foreign(*a, **kw):
        return dict(reader(*a, **kw), audience="https://other.invalid")

    rejected = denied(lambda: query(foreign))
    old = len(calls)
    held = denied(lambda: query()) and len(calls) == old
    query(probe=True)
    record(
        "Bestätigung des Katalogs",
        rejected and held and not api.pause(ctx, cfg),
        "Ein fremder Aussteller pausiert die Suche bis zur erfolgreichen Prüfung.",
    )
    blocked = []

    def protected(*a, **kw):
        blocked.append(1)
        raise api.AccessDenied("HTTP 403")

    refused = denied(lambda: query(protected)) and denied(lambda: query(protected))
    record(
        "Zugriff verweigert",
        refused and len(blocked) == 1 and bool(api.pause(ctx, cfg)) and not cache,
        "Eine Ablehnung stoppt weitere Suchen und verwirft den Sitzungsnachweis.",
    )
    return result
