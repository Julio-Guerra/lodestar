# Sliding-window rate limit decision

**Given** the timestamps (in seconds) of a client's earlier requests, the current time `now`, a `limit` of at least 1 and a `window` in seconds,
**When** `allow_request(timestamps, now, limit, window)` is called,
**Then** it returns `True` exactly when fewer than `limit` earlier requests fall inside the window `(now - window, now]`: a request exactly `window` seconds old no longer counts, and a client that already has `limit` requests inside the window is refused.
