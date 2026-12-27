"""Cancellable library searches adapted from Beets-Flask search.tsx and library.ts.
MIT, see third_party/care. Only terminate the read query process we own. No PID input.
"""

from functools import partial
import re
import subprocess
import time
from music_audio import Review

CANCEL = "cleanup_care_plus_beets25_cancel"


def token(value):
    if not isinstance(value, str) or not re.fullmatch("[a-f0-9]{32}", value):
        raise Review("Ungültige Suchkennung")
    return value


class Cancelled(Exception):
    pass


def is_cancelled(ops, req):
    import operations22

    fp = operations22.digest(["music22", CANCEL, {"session": token(req)}])
    # Commands already passed the same authentication as queries. Checking the pending
    # fingerprint permits a single serialized worker to interrupt a long-running search.
    with ops.transaction(False) as con:
        return bool(
            con.execute(
                "SELECT 1 FROM jobs WHERE state='queued' AND peer=? AND action=? AND fingerprint=? LIMIT 1",
                ("music22", CANCEL, fp),
            ).fetchone()
        )


def runner(ctx, request):
    if not request:
        return subprocess.run
    token(request)
    if not ctx.get("ops"):
        return subprocess.run
    return partial(search, partial(is_cancelled, ctx["ops"], request))


def search(stopped, argv, *, input, timeout, check, capture_output, **kwargs):
    if stopped():
        raise Cancelled()
    start = time.monotonic()
    with subprocess.Popen(
        argv,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        **kwargs,
    ) as p:
        try:
            while True:
                left = timeout - (time.monotonic() - start)
                if left <= 0:
                    raise subprocess.TimeoutExpired(argv, timeout)
                try:
                    out, err = p.communicate(input, timeout=min(0.25, left))
                    break
                except subprocess.TimeoutExpired:
                    input = None
                    if stopped():
                        raise Cancelled()
            result = subprocess.CompletedProcess(argv, p.returncode, out, err)
            if check:
                result.check_returncode()
            return result
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()
