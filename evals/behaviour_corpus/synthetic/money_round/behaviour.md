# Round and clamp a money amount

**Given** a `Decimal` amount and inclusive bounds `low <= high`, both whole cents,
**When** `normalize_amount(amount, low, high)` is called,
**Then** the amount is rounded to cents with halves rounded away from zero (`0.125` becomes `0.13`, `2.665` becomes `2.67`), and the rounded value is then clamped to `[low, high]`, so the result always has exactly two decimal places.
