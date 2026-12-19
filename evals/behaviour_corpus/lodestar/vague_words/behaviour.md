# Vague words with no number are flagged once

Code under test: `lint()` in `intent-mode/intent.py`.

- **Given** the text of an `INTENT.md` using vague words (fast, robust, scalable, secure, simple, easy,
  intuitive, efficient, user-friendly), in any case
- **When** `lint(intent_text, None)` runs
- **Then** each vague word gives exactly one warning
  `INTENT.md:<n>: '<word as written>' with no number: say how much, or how it's checked`, on the first line
  where it appears with no number; a line holding a real number gives no warning, while a list marker
  (`1.`, `2)`), a criterion id (`C3`) or a date (`2026-12-13`) does not count as a number.
