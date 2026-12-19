# INI-style configuration parser

## B1: key and value lines

**Given** a line `key = value` inside a section `[name]`,
**When** the text is parsed,
**Then** the result maps `name.key` to the value, with spaces around the key and around the value removed (`  port =  8080 ` gives key `port`).

## B2: comments and blank lines

**Given** lines that are empty, made only of spaces, or whose first non-space character is `#` or `;`,
**When** the text is parsed,
**Then** those lines are ignored, and every other line is read, the last one included even when the text has no trailing newline.

## B3: typed values

**Given** a value,
**When** the text is parsed,
**Then** `true`, `yes`, `false` and `no` in any letter case become the booleans `True` or `False`, a value made of digits with an optional leading `-` becomes an `int` (`-3` gives -3), and any other value stays a string.

## B4: keys outside any section

**Given** `key = value` lines before the first section header,
**When** the text is parsed,
**Then** they are stored under the bare key, with no section prefix.

## B5: duplicate keys

**Given** the same key twice in the same section, however it is spaced,
**When** the text is parsed,
**Then** `ConfigError` is raised with `line` set to the 1-based number of the second occurrence.

## B6: malformed lines

**Given** a line that is not blank, not a comment and not a `[section]` header, and that has no `=` or nothing but spaces before its first `=`,
**When** the text is parsed,
**Then** `ConfigError` is raised with `line` set to that line's 1-based number.
