"""Delays between retries of a failing call."""
from typing import List


def backoff_schedule(attempts: int, base: float, cap: float) -> List[float]:
    """Return the delay before each of `attempts` retries: base doubled each time, capped at `cap`."""
    return [min(cap, base * 2 ** i) for i in range(1, attempts)]
