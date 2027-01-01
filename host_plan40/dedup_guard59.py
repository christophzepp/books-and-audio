"""Standalone policy helpers for an isolated worker. Pass case-folded category names."""
import time


def protected_category(name, reserved):
    """Protect configured category roots and any numbered copies of them."""
    name = name.casefold()
    while name not in reserved:
        name, sep, number = name.rpartition('.')
        if not sep or not number.isascii() or not number.isdecimal():
            return False
    return True


def initial_snapshot(read, error_type, deadline, stats):
    """Retry only the initial read, before planning. Preserve the existing deadline."""
    # Reserve 50s for a probe and 65s for verification. A timeout may leave
    # another probe running. Only retry a completed, failed command.
    retry_until = min(time.monotonic() + 75, deadline - 50 - 65)
    for delay in (5, 10, 20, 30, None):
        try:
            return read()
        except error_type as exc:
            if (exc.args != ('clients_unavailable',) or delay is None
                    or time.monotonic() + delay > retry_until):
                raise
            time.sleep(delay)
            if time.monotonic() > retry_until:
                raise
            stats['client_retries'] = stats.get('client_retries', 0) + 1
