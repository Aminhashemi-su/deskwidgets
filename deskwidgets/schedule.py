"""How long to wait before the next refresh. Numbers only: no Tk and no network."""

BACKOFF_SEC = (60, 120, 300, 600)
RETRY_CAP = 300
_THROTTLE = frozenset((429, 503, 504))


def next_delay(ok, fails, status, retry_after, normal):
    """Return (seconds, new failure count).

    Success waits the normal interval and clears the climb. 429, 503, and 504
    with a Retry-After wait for it, never longer than five minutes, and do not
    climb. Without one, and for any other failure, wait 1, 2, 5, then 10 minutes.
    """
    if ok:
        return normal, 0
    if (
        status in _THROTTLE
        and isinstance(retry_after, int)
        and not isinstance(retry_after, bool)
        and retry_after > 0
    ):
        return min(RETRY_CAP, retry_after), fails
    step = BACKOFF_SEC[min(max(int(fails), 0), len(BACKOFF_SEC) - 1)]
    return step, fails + 1


def focus_due(last, now, gap):
    """True when the card has never refreshed, or the last one is older than gap."""
    if last is None:
        return True
    return (now - last) >= gap
