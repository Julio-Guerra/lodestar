# Task: a small INI-style configuration parser

Write a Python module `impl.py` (standard library only, Python 3.9 or later) that parses the text of an INI-style configuration file. It exposes:

- `parse(text: str) -> dict`: returns a flat dictionary of the settings.
- `ConfigError`: an exception class, a subclass of `ValueError`, with an attribute `line` holding the 1-based number of the offending line.

The behaviours it must have are listed in `behaviour.md`. No tests are provided: write your own.
