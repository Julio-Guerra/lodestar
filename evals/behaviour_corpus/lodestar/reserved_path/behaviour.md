# Paths under .claude/ or .git/ are reserved however they are spelled

Code under test: `reserved_folder()` in `intent-mode/intent.py`.

- **Given** a repository root and a path relative to it
- **When** `reserved_folder(ctx, path)` decides whether the path is under the reserved folders `.claude/` or
  `.git/`
- **Then** it answers yes when the first component is `.claude` or `.git` in any letter case (even when that
  folder does not exist on disk, as on a case-sensitive filesystem), yes when the first component is another
  name for one of those folders on disk (a link to it), and yes when the on-disk comparison fails with an
  error; it answers no for other paths (`src/a.py`, `src/.claude/x`) and for an empty path.
