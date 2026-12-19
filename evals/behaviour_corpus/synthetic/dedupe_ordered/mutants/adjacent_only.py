"""Drop repeated items from a list."""
from itertools import groupby
from typing import Hashable, Iterable, List, TypeVar

T = TypeVar("T", bound=Hashable)


def dedupe(items: Iterable[T]) -> List[T]:
    """Return the items of `items` without repeats, each kept where it first appears."""
    return [key for key, _ in groupby(items)]
