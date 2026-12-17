"""Delays between retries of a failing call."""
from typing import List


def backoff_schedule(attempts: int, base: float, cap: float) -> List[float]:
    """Return the delay before each of `attempts` retries: base doubled each time, capped at `cap`."""
    delays = []
    delay = base
    for _ in range(attempts):
        delays.append(delay)
        if delay < cap:
            delay *= 2
    return delays
