# Slugify a title with a length limit

**Given** a title and a maximum length `max_len` (at least 1),
**When** `slugify(title, max_len)` is called,
**Then** the result is the lower-cased title with each run of characters other than `a-z` and `0-9` replaced by a single hyphen, with no hyphen at either end, and at most `max_len` characters long: a slug of exactly `max_len` characters is kept whole, and a slug cut at the limit never ends with a hyphen (`slugify("Hello World", 11)` is `hello-world`, `slugify("Hello World Again", 12)` is `hello-world`).
