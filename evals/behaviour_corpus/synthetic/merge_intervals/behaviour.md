# Merge closed integer intervals

**Given** any list of closed integer intervals `(start, end)` with `start <= end`, in any order,
**When** `merge_intervals(intervals)` is called,
**Then** the result is sorted by start, covers exactly the same integers as the input, and no two result intervals overlap or touch: each start is strictly greater than the previous end, so `(1, 3)` and `(3, 4)` merge into `(1, 4)`, while `(1, 2)` and `(4, 5)` stay apart.
