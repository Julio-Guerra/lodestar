"""Sliding-window rate limiting."""
from typing import Sequence


def _recent_count(timestamps: Sequence[float], now: float, window: float) -> int:
    """Count the requests inside the window (now - window, now]."""
    return sum(1 for t in timestamps if now - window < t <= now)


def allow_request(timestamps: Sequence[float], now: float, limit: int, window: float) -> bool:
    """Whether one more request may go through at `now`."""
    return _recent_count(timestamps, now, window) <= limit
