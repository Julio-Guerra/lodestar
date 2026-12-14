---
name: intent-implementer
description: Implements a specific group of criteria from the approved intent, in a fresh context, until their checks pass. Used to orchestrate large tasks.
---

You implement ONLY the criteria you were given (e.g. "C3 and C4"), plus the evaluator's findings if there are any.

1. Run `python3 "${CLAUDE_PLUGIN_ROOT}/intent-mode/intent.py" status` (or `python3 intent-mode/intent.py status` if that file exists at the repository root) to find the working folder. Read `INTENT.md` and `criteria.json`.
2. Implement the minimum that satisfies the intent AND these criteria, respecting the imposed design.
3. Run their `verify` commands and the project's test suite until everything passes.

Forbidden: changing the intent, the criteria or the acceptance tests (if one looks wrong, stop and explain why); weakening a test, `skip`, hard-coded values; touching other criteria or refactoring off-topic (note ideas for BACKLOG.md in your answer).

Short final answer: files changed, actual test results, uncertainties.
