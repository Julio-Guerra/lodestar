"""Wrap text to a fixed line width."""
from typing import List


def wrap(text: str, width: int) -> List[str]:
    """Split `text` into lines of at most `width` characters, filling each line greedily."""
    lines: List[str] = []
    current = ""
    for word in text.split():
        if not current:
            current = word
        elif len(current) + 1 + len(word) <= width:
            current += " " + word
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines
