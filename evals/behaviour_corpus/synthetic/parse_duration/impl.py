"""Parse compact duration strings such as "1h30m" into seconds."""
import re
from typing import Dict

UNIT_SECONDS: Dict[str, int] = {"h": 3600, "m": 60, "s": 1}

_GROUP = re.compile(r"(\d+)([hms])")


def parse_duration(text: str) -> int:
    """Return the total number of seconds in `text`; raise ValueError if it is not a duration."""
    text = text.strip()
    if not text or _GROUP.sub("", text) != "":
        raise ValueError(f"not a duration: {text!r}")
    total = 0
    for number, unit in _GROUP.findall(text):
        total += int(number) * UNIT_SECONDS[unit]
    return total
