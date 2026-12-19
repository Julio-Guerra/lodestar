# Remove duplicates, keeping order

**Given** any list of hashable items, possibly with repeats anywhere in it,
**When** `dedupe(items)` is called,
**Then** the result holds each distinct item exactly once, in the order of its first appearance in the input, so `dedupe([3, 1, 3, 2, 1])` is `[3, 1, 2]`; repeats that are not next to each other are removed too.
