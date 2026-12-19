# Exponential retry backoff schedule

**Given** a number of attempts `n >= 0`, a base delay `base > 0` and a cap `cap >= base`, in seconds,
**When** `backoff_schedule(n, base, cap)` is called,
**Then** it returns exactly `n` delays, where delay `i` (counting from 0) is `min(cap, base * 2**i)`: the first delay is `base`, each delay doubles the previous one, and no delay ever exceeds `cap` (`backoff_schedule(5, 1.0, 10.0)` is `[1, 2, 4, 8, 10]`).
