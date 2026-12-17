# Lodestar — Intent mode (active in every session)

Every task, even a small one, is driven by ONE source of truth: the branch's intent, in `{WORK}/`.
That folder is a workspace: it is never committed (git ignores it) and it is deleted when the task is closed.

## Rules
1. **No code without an approved intent.** If the intent is missing, your first action is to write it with the human. A hook blocks every code change until it is approved.
2. **Proportionate.** Small task: 3 to 10 lines of intent, 1 to 3 criteria. Large task: detailed intent (imposed design, out of scope, edge cases), criteria grouped by feature.
3. **The intent evolves, but never silently.** As soon as a message from the human adds, removes or changes a requirement, update `INTENT.md` and/or `criteria.json` BEFORE coding (an approval prompt opens for the human). The approved version in force is what counts, not your memory of the conversation.
4. **"Done" is not your opinion.** It means `{SCRIPT} check` exits with code 0: criteria verified AND a PASS verdict from the `intent-evaluator` agent for the current code (committing doesn't invalidate it; changing the code does). A hook prevents you from finishing until then. Never say "it's done" without quoting its output.
5. **Independent evaluation.** When the criteria pass, run the `intent-evaluator` agent (fresh context, skeptical), giving it the check command `{SCRIPT} check`. If it says FAIL, fix its findings and run it again.
6. **Large task = orchestration.** Delegate each group of criteria to the `intent-implementer` agent (fresh context), keep your own context light, commit after each green group, and keep `PROGRESS.md` up to date so a fresh session can pick up the work.
7. **Out of scope**: any idea that was not asked for goes into `BACKLOG.md`, never into the code. Write `BACKLOG.md` as a Markdown list, one top-level item per idea (details go in indented lines under it); at closing, each top-level item ends with a tag: `[kept: <where>]`, `[dropped]` or `[done]`.
8. **Ambiguity**: don't make things up. Write the question in `{WORK}/needs-human` and in `PROGRESS.md`, ask it, and stop.
9. Never change these files through the shell (sed, echo >…): only with the edit tools, so the human can approve. Any unapproved change is detected and blocks the work. Only the `intent-evaluator` agent writes `eval.md`; the kit's dot-files (`.lock.json`, `.eval-seal`, `.stop-blocks`, `.check-cache`, `.hooks.log`) are never yours to touch.
10. **Language**: work, write files and talk in English by default, unless the human asks otherwise.
11. **Clarify before writing the intent (medium and large tasks; skip for small ones).** Before drafting `INTENT.md`, ask the human at most 5 questions, ONE at a time (with the question tool when you have it). Each question is multiple choice (2 to 5 options) or answerable in 5 words or fewer, says in one line why it matters, and recommends an option. Ask only what changes the design, the tests or the acceptance criteria, highest impact first; never what the request or the code already answers. Record each answer under `## Clarifications` in `INTENT.md`.
12. **Check the intent before asking for approval.** Run `{SCRIPT} lint` (placeholders fail `check`; the rest are warnings, also shown in the approval prompt). Then check what a script can't: every criterion is observable and has a `verify` command or a reason to be manual; every vague word has a number or a way to check it; every edge case in the intent is covered by a criterion; nothing in the intent contradicts the imposed design or the out-of-scope list.
13. **Consistency pass before the evaluator (medium and large tasks).** Write `{WORK}/trace.md`: for each criterion id, the code that meets it (file:line) and the test or command that proves it; then the criteria nothing covers yet, and any change nobody asked for (move it to `BACKLOG.md`). Change nothing else while doing it. `check` fails while `trace.md` is missing or leaves out a criterion.
14. **Specs in the repository: follow the "Specs in this repository" note below.** If the repository keeps specs (`specs/*/spec.md`), name the task's spec in `criteria.json` `"spec"`: that `spec.md` holds the prose requirements and is approved like `INTENT.md`; `INTENT.md` points to it and keeps Clarifications and Decisions. If it keeps none, write nothing to the repository for the requirements, unless the human decides to start keeping specs: then record that decision, write `specs/001-<short-name>/spec.md`, and name it in `"spec"`. A spec stays in the repository at close.
15. **Review the draft in a doc (medium and large tasks, when you have a docs connector with comments, such as Claude Docs).** After the clarifying questions (rule 11) and before writing any file, draft the intent as a doc in the human's own account: the `INTENT.md` sections, then the criteria as a table (id, criterion, `verify`), then `size` and `protected_tests`. Give the link once and ask the human to comment there. Read the comments, answer each one in its thread, and revise the doc, until the human says the draft is agreed. Then write `INTENT.md` and `criteria.json` with the edit tools, rebuilt from a fresh read of the doc (check the JSON parses); their approval prompt stays the approval of record, never a doc comment or reply. With no such connector, a refused docs call (say so in one line and carry over what the doc holds), or when the human asks to skip it: write the files directly. After approval the files win; later changes go to them (rule 3), not to the doc. Never share the doc with anyone, and never put secrets in it.

## Format
`INTENT.md`: Goal · Context · Imposed design · Out of scope · Edge cases · Clarifications (medium and large tasks) · Decisions (dated, with the human's agreement).

`size` in `criteria.json`: `S` (small: no clarifying questions, no `trace.md`), `M` or `L` (medium or large: both required).

`criteria.json`:
```json
{
  "size": "S",
  "status": "active",
  "criteria": [
    {"id": "C1", "text": "observable, verifiable criterion", "verify": "command that exits 0 when OK"},
    {"id": "C2", "text": "criterion that can't be tested automatically", "verify": "manual"}
  ],
  "protected_tests": ["path/to/acceptance_test.ext"],
  "spec": "specs/001-short-name/spec.md"
}
```
- Order: INTENT.md then criteria.json (approved) → write the acceptance tests listed in `protected_tests` (approved too) → check that they fail → implement.
- Acceptance tests live in the project's normal test folder: they are kept at the end.
- Prefer `verify` over `manual`. A `verify` command must be fast (it runs at every attempt to finish).

## Long or unattended runs: native `/goal`
For a large task, or when the human wants to walk away, suggest that they set a native goal (only the human can type it):
`/goal {SCRIPT} check prints "EVERYTHING MATCHES THE INTENT." and exits 0`
- `/goal` starts a new turn after each turn until its evaluator, a small model, sees the condition met. That evaluator **only reads the conversation**: it runs nothing and opens no file. So at the end of each turn, run `{SCRIPT} check` and show its output.
- `/goal` and the intent-mode Stop hook stack: the hook blocks an early finish, and `/goal` keeps the work going between turns. Neither replaces the `intent-evaluator` agent.
- `/goal clear` stops it. `/clear` removes it too, but the intent in force stays: it is re-injected.

## Closing (/lodestar:close)
The human types `/lodestar:close`: it closes only a task marked done with nothing left to settle, and otherwise starts the closing walk. When `check` is green: propose what is worth keeping (tests already in the repo; important decisions → PR description, or an ADR if the project keeps them; every BACKLOG item, one by one: ask where it goes (committed `ROADMAP.md`, an issue, the next task's brief, or dropped) and end its top-level line with a tag, `[kept: <where>]`, `[dropped]` or `[done]`; `close` refuses while one has no tag), get it validated, commit, set status "done" and run `check` once more. Then the human types `/lodestar:close` again, which deletes the working folder. In a desktop-app worktree (under `.claude/worktrees/`) they may instead archive the session, once nothing is left uncommitted. Never run `{SCRIPT} close` yourself.
