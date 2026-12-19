"""Parse INI-style configuration text into a flat dictionary."""
import re
from typing import Dict, Union

Value = Union[str, int, bool]

_TRUE = {"true", "yes"}
_FALSE = {"false", "no"}
_INT = re.compile(r"-?\d+")


class ConfigError(ValueError):
    """A configuration line that cannot be parsed; `line` is its 1-based number."""

    def __init__(self, line: int, message: str) -> None:
        super().__init__(f"line {line}: {message}")
        self.line = line


def _convert(value: str) -> Value:
    """Turn booleans and integers into Python values; leave everything else a string."""
    lowered = value.lower()
    if lowered in _TRUE:
        return True
    if lowered in _FALSE:
        return False
    if _INT.fullmatch(value):
        return int(value)
    return value


def parse(text: str) -> Dict[str, Value]:
    """Parse `text`; keys inside `[section]` are stored as `section.key`."""
    result: Dict[str, Value] = {}
    section = ""
    for number, raw in enumerate(text.split("\n")[:-1], start=1):
        line = raw.strip()
        if not line or line[0] in "#;":
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
            continue
        key, sep, value = line.partition("=")
        key = key.strip()
        if not sep or not key:
            raise ConfigError(number, f"malformed line {raw!r}")
        full_key = f"{section}.{key}" if section else key
        if full_key in result:
            raise ConfigError(number, f"duplicate key {full_key!r}")
        result[full_key] = _convert(value.strip())
    return result
