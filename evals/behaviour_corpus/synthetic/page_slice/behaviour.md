# Index range of a result page

**Given** a result count `total >= 0`, a 1-based page number `page >= 1` and a page size `per_page >= 1`,
**When** `page_slice(total, page, per_page)` is called,
**Then** it returns `(start, stop)` with `start = min(total, (page - 1) * per_page)` and `stop = min(total, start + per_page)`: the last page may be shorter than `per_page` (`page_slice(25, 3, 10)` is `(20, 25)`), and a page past the end is the empty range `(total, total)`.
