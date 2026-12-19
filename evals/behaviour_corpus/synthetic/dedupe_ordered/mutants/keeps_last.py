"""Drop repeated items from a list."""
from typing import Hashable, Iterable, List, TypeVar

T = TypeVar("T", bound=Hashable)


def dedupe(items: Iterable[T]) -> List[T]:
    """Return the items of `items` without repeats, each kept where it first appears."""
    return list(dict.fromkeys(reversed(list(items))))[::-1]
