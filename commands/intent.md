---
description: Shows the branch's intent in force, or updates it with the change you describe.
argument-hint: [intent change, optional]
---

Run `python3 "${CLAUDE_PLUGIN_ROOT}/intent-mode/intent.py" status` (or `python3 intent-mode/intent.py status` if that file exists at the repository root), then read `INTENT.md` and `criteria.json` in the working folder.

- No argument: summarize the intent in force, the criteria and their state (run the same script with `check`).
- No intent yet, for a medium or large task: first ask your clarifying questions (at most 5, one at a time, multiple choice or 5 words or fewer, why it matters, a recommended option) and record the answers under `## Clarifications`.
- Before asking me to approve, run the same script with `lint` and fix what it reports.
- With an argument ("$ARGUMENTS"): turn this change into precise edits of `INTENT.md` (add a dated line under "Decisions") and `criteria.json`, using the edit tools so I can approve. Point out existing criteria or tests that this change makes obsolete. Don't touch the code before I approve.
