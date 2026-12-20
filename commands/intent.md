---
description: Shows the branch's intent in force, or updates it with the change you describe.
argument-hint: [intent change, optional]
---

Run `python3 "${CLAUDE_PLUGIN_ROOT}/intent-mode/intent.py" status` (or `python3 intent-mode/intent.py status` if that file exists at the repository root), then read `INTENT.md` in the working folder, and `criteria.json` if the task has one (the criteria flow; without it, the task is in the behaviour flow, the default).

- No argument: summarize the intent in force, its behaviours (or criteria) and their state (run the same script with `check`: its stage list says where the task stands).
- No intent yet, for a medium or large task: first ask your clarifying questions (at most 5, one at a time, multiple choice or 5 words or fewer, why it matters, a recommended option) and record the answers under `## Clarifications`.
- Then, for a medium or large task, if you have a docs connector with comments (such as Claude Docs): draft the intent as a doc in my account first (the `INTENT.md` sections with the behaviours; in the criteria flow, the criteria as a table with id, criterion and `verify`), give me the link, answer each of my comments in its thread and revise the doc until I say it is agreed. In the behaviour flow, run Example Mapping on the agreed behaviours as the method says (`draft.md`, the `example-mapper` agent, its questions asked with AskUserQuestion). Then write `INTENT.md` (and `criteria.json` in the criteria flow) from a fresh read of the doc, with the edit tools: their approval prompt is the approval of record, never a doc comment. With no such connector, a refused docs call, or if I ask to skip it, write the files directly. Never share the doc.
- Before asking me to approve, run the same script with `lint` and fix what it reports.
- With an argument ("$ARGUMENTS"): turn this change into precise edits of `INTENT.md` (add a dated line under "Decisions"; in the behaviour flow, the change goes into its behaviours) and, in the criteria flow, `criteria.json`, using the edit tools so I can approve. Point out existing behaviours, criteria or tests that this change makes obsolete, and test files whose reviews it will void. Don't touch the code before I approve.
