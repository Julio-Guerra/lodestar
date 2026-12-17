#!/usr/bin/env python3
"""Fails when a pull request title lacks a Conventional Commits prefix.

PRs into dev are squash-merged, so the title becomes the commit release-please reads to choose the next version.
The title comes from the PR_TITLE environment variable, never from the command line, so a title can't inject shell.
Standard library only, Python 3.9.
"""
import os, re, sys

TYPES = ("feat", "fix", "perf", "refactor", "docs", "test", "ci", "build", "chore", "revert")
TITLE = re.compile(r"^(%s)(\([A-Za-z0-9._/-]+\))?!?: \S" % "|".join(TYPES))
HELP = """[Lodestar] The PR title needs a Conventional Commits prefix: `type(optional-scope)!: description`.
It becomes the squashed commit on dev, and release-please reads it to choose the next version:
  fix: / perf: / revert:   patch release (0.1.1 -> 0.1.2)
  feat:              minor release (0.1.1 -> 0.2.0)
  type!: ...         breaking change (a minor release before 1.0, then major)
  refactor: docs: test: ci: build: chore:   no release on their own
Examples: `fix(hooks): keep a held session held`, `feat!: rename /lodestar:finish`."""


def main():
    title = os.environ.get("PR_TITLE", "")
    if TITLE.match(title):
        print(f"[Lodestar] PR title OK: {title}")
        return 0
    print(f"[Lodestar] PR title not accepted: {title!r}", file=sys.stderr)
    print(HELP, file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
