# Every branch gets its own working folder name (invariant)

Code under test: `folder_name()` in `intent-mode/intent.py`.

- **Given** any non-empty git branch name
- **When** `folder_name(branch)` gives the name of the branch's working folder under `.claude/work/`
- **Then** the name uses only letters, digits, `.`, `_` and `-` (never `/`); a branch already written in
  those characters keeps its own name unchanged; and a branch with any other character never gets the same
  folder name as the branch it would be spelled as once those characters are replaced (`feat/x` and `feat-x`
  get two folders).
