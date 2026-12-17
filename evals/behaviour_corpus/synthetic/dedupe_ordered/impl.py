"""Drop repeated items from a list."""
from typing import Hashable, Iterable, List, Set, TypeVar

T = TypeVar("T", bound=Hashable)


def dedupe(items: Iterable[T]) -> List[T]:
    """Return the items of `items` without repeats, each kept where it first appears."""
    seen: Set[T] = set()
    result: List[T] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result
