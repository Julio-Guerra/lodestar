"""Compare semantic version strings."""
from typing import Tuple


def _key(version: str) -> Tuple[int, int, int, int]:
    """Sort key: the three numbers, then 0 for a pre-release and 1 for a release."""
    core, _, pre = version.partition("-")
    parts = core.split(".")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        raise ValueError(f"not a version: {version!r}")
    major, minor, patch = (int(p) for p in parts)
    return (major, minor, patch, 0 if pre else 1)


def compare_versions(a: str, b: str) -> int:
    """Return -1, 0 or 1 as `a` is lower than, equal to or higher than `b`."""
    ka, kb = _key(a), _key(b)
    return (ka > kb) - (ka < kb)
