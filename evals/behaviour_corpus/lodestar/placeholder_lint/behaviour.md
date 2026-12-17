# Placeholders left in the intent are errors, quoted ones are not

Code under test: `lint()` and `strip_code()` in `intent-mode/intent.py`.

- **Given** the text of an `INTENT.md`
- **When** `lint(intent_text, None)` runs
- **Then** every line that still holds a placeholder (`TODO`, `TBD`, `TKTK` in capitals, `???`, or an
  angle-bracket one such as `<project name>`) gives exactly one error
  `INTENT.md:<n>: placeholder left (<token>)`, where `<n>` is the line number in the original text, even below
  a fenced code block; text inside backtick spans or ``` fences is ignored, and lowercase words such as
  "todo" or "tbd" are prose, not placeholders.
