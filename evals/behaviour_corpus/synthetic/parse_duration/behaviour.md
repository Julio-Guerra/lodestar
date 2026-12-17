# Parse a duration string

**Given** a duration string made of one or more groups, each a whole number followed by a unit `h`, `m` or `s` (for example `1h30m` or `2h5m7s`),
**When** `parse_duration(text)` is called,
**Then** it returns the total number of seconds as an `int`: the sum over all groups, with `h` worth 3600 seconds, `m` worth 60 and `s` worth 1, so `1h` is 3600, `1h1s` is 3601 and `1h30m` is 5400.
