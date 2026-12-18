"""Pagination of a result list."""
from typing import Tuple


def page_slice(total: int, page: int, per_page: int) -> Tuple[int, int]:
    """Return the (start, stop) indices of 1-based `page` among `total` results."""
    if page < 1 or per_page < 1:
        raise ValueError("page and per_page must be at least 1")
    pages = total // per_page
    if page > pages:
        return total, total
    start = (page - 1) * per_page
    return start, min(total, start + per_page)
