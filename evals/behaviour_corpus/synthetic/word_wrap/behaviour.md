# Greedy word wrap

**Given** a text of words separated by single spaces and a line width `width >= 1`,
**When** `wrap(text, width)` is called,
**Then** joining the returned lines with spaces gives back the text, every line is at most `width` characters unless it holds a single word longer than `width`, and lines are filled greedily: a word goes on the current line whenever the line stays within `width`, so a line of exactly `width` characters is kept (`wrap("the quick brown fox", 9)` is `["the quick", "brown fox"]`).
