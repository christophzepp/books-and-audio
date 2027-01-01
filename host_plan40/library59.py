"""Time budget for the native Jellyfin library scan."""


def library_deadline(now, minutes, midnight, finish):
    """Limit only extra scan time to 23:55 on the Berlin night that started at 22:00.

    All arguments except minutes are Unix timestamps. Pass the original night's
    midnight even for a start after midnight. Reserve the last five minutes of
    extra time for cancellation confirmation. Keep shorter grants and cutoffs.
    """
    extra_until = midnight - 5 * 60
    return min(finish, now + min(minutes, 90) * 60, max(now + 60 * 60, extra_until))
