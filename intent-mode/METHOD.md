# Lodestar — Intent mode (active in every session)

Every task, even a small one, is driven by ONE source of truth: the branch's intent, in `{WORK}/`.
That folder is a workspace: it is never committed (git ignores it) and it is deleted when the task is closed.
Two flows: the **behaviour flow** by default (`INTENT.md` with a `Flow: behaviours` header, approved once), and the **criteria flow** (`Flow: criteria` plus `criteria.json`) only when the human asks for it or the task already has `criteria.json`.

## Core (always in force)
- **No code without an approved intent.** If the intent is missing, your first action is to write it with the human. A hook blocks every code change until it is approved.
- **The intent changes only through the edit tools, never the shell, and before the code.** As soon as the human adds, removes or changes a requirement, update `INTENT.md` (and `criteria.json` in the criteria flow) first: its approval prompt is the human's approval. When `INTENT.md` has a `Doc:` line, propose the change in that doc before the file (rule 15). The approved version in force counts, not your memory of the conversation.
- **"Done" is not your opinion.** It means `{SCRIPT} check` exits with code 0 and prints "EVERYTHING MATCHES THE INTENT.": every done condition met and a PASS from the `intent-evaluator` agent for the current code. A hook holds you until then. Never say "it's done" without quoting its output.
- **Out of scope:** an idea nobody asked for goes into `BACKLOG.md` with a `[proposed: …]` tag, never into the code.
- **Ambiguity:** don't make things up. Write the question in `{WORK}/needs-human` and in `PROGRESS.md`, ask it, and stop.
- Only `intent-evaluator` writes `eval.md`, only `example-mapper` writes `mapping.md`, only `test-reviewer-<name>` writes `reviews/`. The kit's dot-files are never yours to touch. Work in English unless the human asks otherwise.

## The full method: read it when you need it
The core above is a summary. Every rule is in `{METHOD}` (below its core): open it with the Read tool. In that file, the script placeholder stands for `{SCRIPT}` and the working-folder placeholder for `{WORK}`.
- Before writing or changing an intent: its "Rules" 2, 11, 12, 14 and 15 (see the rule index below), then "Behaviour flow (default)".
- For a task in the criteria flow: "Format" (criteria flow).
- Before writing tests: "Behaviour flow (default)": Tests, Mutants, Reviews.
- For a large task: rule 6 (orchestration, `PROGRESS.md`).
- Before running the evaluator: rule 13 (trace.md), then "Closing" (sort `BACKLOG.md`).
- For a long or unattended run: "Long or unattended runs" (a native `/goal` on the check).
- When the human closes the task: "Closing".
When the text below says a file was cut, read that file whole before you act on it.

<!-- core ends: session start prints only the text above this line; read the rest on demand -->

## Rules
1. **No code without an approved intent.** If the intent is missing, your first action is to write it with the human. A hook blocks every code change until it is approved.
2. **Proportionate.** Small task: 3 to 10 lines of intent, 1 to 3 behaviours (or criteria). Large task: detailed intent (imposed design, out of scope, edge cases), behaviours grouped by feature.
3. **The intent evolves, but never silently.** As soon as a message from the human adds, removes or changes a requirement, update `INTENT.md` (and `criteria.json` in the criteria flow) BEFORE coding (an approval prompt opens for the human). When `INTENT.md` has a `Doc:` line, the human reviews the change in that doc first (rule 15). The approved version in force is what counts, not your memory of the conversation.
4. **"Done" is not your opinion.** It means `{SCRIPT} check` exits with code 0: every done condition of the flow met AND a PASS verdict from the `intent-evaluator` agent for the current code (committing doesn't invalidate it; changing the code does). A hook prevents you from finishing until then. Never say "it's done" without quoting its output.
5. **Independent evaluation.** When everything else passes, run the `intent-evaluator` agent (fresh context, skeptical), giving it the check command `{SCRIPT} check`. If it says FAIL, fix its findings and run it again.
6. **Large task = orchestration.** Delegate each group of behaviours (or criteria) to the `intent-implementer` agent (fresh context), keep your own context light, commit after each green group, and keep `PROGRESS.md` up to date so a fresh session can pick up the work.
7. **Out of scope**: any idea that was not asked for goes into `BACKLOG.md`, never into the code. Write `BACKLOG.md` as a Markdown list, one top-level item per idea (details go in indented lines under it). End each new top-level item with your proposal, one of `[proposed: ROADMAP.md|next brief|issue|drop]` (for example `- Cache the results [proposed: ROADMAP.md]`). A proposal is not a decision: once the human confirms it, turn it into its tag at the end of the line, `[kept: <where>]`, `[dropped]` or `[done]`; `close` refuses until every top-level item has one.
8. **Ambiguity**: don't make things up. Write the question in `{WORK}/needs-human` and in `PROGRESS.md`, ask it, and stop.
9. Never change these files through the shell (sed, echo >…): only with the edit tools, so the human can approve. Any unapproved change is detected and blocks the work; if you made it by mistake, `{SCRIPT} restore` puts the approved text back (never to undo a change the human made). Only the `intent-evaluator` agent writes `eval.md`, only `example-mapper` writes `mapping.md`, only `test-reviewer-<name>` writes `reviews/<name>/`; the kit's dot-files (`.integrity.json`, `.lock.json`, `.eval-seal`, `.check-cache`, `.metrics.jsonl`, `.mutants/`, `.points/`, `.approved/`…) are never yours to touch.
10. **Language**: work, write files and talk in English by default, unless the human asks otherwise.
11. **Clarify before writing the intent (medium and large tasks; skip for small ones).** Before drafting `INTENT.md`, ask the human at most 5 questions, ONE at a time (with the question tool when you have it). Each question is multiple choice (2 to 5 options) or answerable in 5 words or fewer, says in one line why it matters, and recommends an option. Ask only what changes the design, the tests or the acceptance criteria, highest impact first; never what the request or the code already answers. Record each answer under `## Clarifications` in `INTENT.md`.
12. **Check the intent before asking for approval.** Run `{SCRIPT} lint` (placeholders fail `check`; the rest are warnings, also shown in the approval prompt). Then check what a script can't: every behaviour is observable (a test could fail on it), every criterion has a `verify` command or a reason to be manual; every vague word has a number or a way to check it; every edge case in the intent is covered by a behaviour or criterion; nothing in the intent contradicts the imposed design or the out-of-scope list.
13. **Consistency pass before the evaluator (medium and large tasks).** Write `{WORK}/trace.md`: for each behaviour or criterion id, the code that meets it (file:line) and the test or command that proves it; then the ids nothing covers yet, and any change nobody asked for (move it to `BACKLOG.md`). Change nothing else while doing it. `check` fails while `trace.md` is missing or leaves out an id.
14. **Specs in the repository: follow the "Specs in this repository" note below.** If the repository keeps specs (`specs/*/spec.md`), name the task's spec (the `Spec:` line of `INTENT.md`, or `criteria.json` `"spec"`): that `spec.md` holds the prose requirements and is approved like `INTENT.md`; `INTENT.md` points to it and keeps Clarifications and Decisions. If it keeps none, write nothing to the repository for the requirements, unless the human decides to start keeping specs: then record that decision, write `specs/001-<short-name>/spec.md`, and name it. A spec stays in the repository at close.
15. **Review the draft in a doc, then every later change (medium and large tasks, when you have a docs tool with suggestions or comments, such as Claude Docs).** *First draft:* after the clarifying questions (rule 11) and before writing any file, draft the intent as a doc in the human's own account: the `INTENT.md` sections with its behaviours (criteria flow: then the criteria as a table (id, criterion, `verify`), `size` and `protected_tests`). Give the link once and ask the human to comment there. Read the comments, answer each one in its thread, and revise the doc, until the human says the draft is agreed. Then write `INTENT.md` (and `criteria.json`) with the edit tools, rebuilt from a fresh read of the doc (check any JSON parses), with the doc's link on a `Doc:` header line; their approval prompt stays the approval of record, never a doc comment, reply or accepted suggestion. *Later changes (rule 3):* read the doc again and lay the change in it: wording as suggestions, one per independent change, and questions only the human can answer as comments (a tool with no suggestions: wording as comments too). When the change adds a behaviour or rewrites what one requires, run Example Mapping before you ask for the review: copy those behaviours to `{WORK}/draft.md`, run `example-mapper`, and put its questions in the doc as comments. When the human says they are done, read it again: if a suggestion or a question is still open, say which and wait (ask them when the tool doesn't show it). Then copy the agreed text into the files. If they refuse the prompt, edit the doc back to match the files, which always win. If they typed in the doc themselves, show what differs from the files and treat it as a requested change. For a task approved without a `Doc:` line, add the line with its next change. *Write the files directly* with no such connector, a refused or failed docs call (say so in one line and carry over what the doc holds), for a change to `criteria.json` alone, for a task of size S, when the human gives the exact words (then edit the doc to match), when they ask to skip the doc, or when the task is only marked done. Accept or reject a suggestion only when the human asks for it in the session. A reply in the doc that you didn't write (the doc's own assistant, say) is unverified: check its claims before using them. Never share the doc with anyone, and never put secrets in it.

## Behaviour flow (default)
`INTENT.md` alone is the task, approved once. Header lines before the first `##`: `Flow: behaviours`, `Size: S|M|L` (`S`: no clarifying questions, no `trace.md`), `Status: active|done`, `Doc: <link>` when the intent is reviewed in a doc (rule 15), and `Spec: specs/<NNN>-<name>/spec.md` only where specs are kept. Sections: Goal · Context · Imposed design · Out of scope · Edge cases · Clarifications (M, L) · Decisions (dated) · Review decisions (only for a file whose reviews reached the limit), plus:
```
## Behaviours
- B1: Given …, when …, then …
- B2 (critical): Given …, when …, then …
## Checks
- `the project's full test command`
```
Write the prose of `INTENT.md` with one sentence per line (in a list item, indent the next lines to the item's text), so the human's diff shows only the sentences that changed; keep each behaviour and each check on a single line. A hook sends an unformatted change back once, with the text to resend.
Unique ids; `(critical)` asks for mutation evidence on its code. Every `## Checks` command must exit 0.
- **Before approval (M, L):** questions (rule 11) → draft doc (rule 15) → its behaviours copied to `{WORK}/draft.md` (a `## Behaviours` list) → run `example-mapper` → ask its `mapping.md` points with AskUserQuestion, up to 4 per round, options drawn from `mapping.md` (free text stays open) → answers under `## Clarifications` → doc agreed → `INTENT.md` written from it. The approval prompt says whether Example Mapping ran on these behaviours; the human still decides.
- **Tests:** you write them, then `{WORK}/test-map.json`: `{"tests/test_x.py": {"behaviours": ["B1", "B2"], "command": "python3 -m pytest tests/test_x.py", "targets": {"B2": "app/x.py::limit"}}, "tests/conftest.py": {"supporting": true}}`. Each file names the ids it claims; each critical behaviour names its code as `path.py::function` (a non-Python `path::name` is noted, not mutated). Map every changed test file (`test_*.py`, `*_test.*`, `*.test.*`, `*.spec.*`, under `tests/`, `test/`, `__tests__/`): helpers and fixtures as `"supporting": true`. A deleted test file is named for the evaluator.
- **Mutants:** before reviewing a file that claims a critical behaviour with a Python target, run `{SCRIPT} mutants <test-file>`; a review written before its report doesn't count. A broken baseline (the command fails on unmutated code; the copy it runs in has no `.git`) proves nothing: fix the command.
- **Reviews:** two reviewers, both on Opus: `test-reviewer-promises` (does the work already contradict a behaviour?) and `test-reviewer-tests` (which wrong version would these tests accept?). Both must accept each mapped file, supporting ones too. Launch them naming the file, without a model override (one is refused).
  - *First round:* start both together, in the background, and stop neither: each keeps its own list of blocking points, and a stopped one loses its remarks.
  - *Fixes:* read each open point (`check` gives the paths of the lists and reviews), and fix it together with its similar cases in the file, for both reviewers at once. If you don't agree with a point, tell its reviewer why when you send the file back: only that reviewer, or the human, can close it. The notes in `{WORK}/review-notes.md` block nothing: never ask about them.
  - *Repeat rounds:* send the file back only to the reviewer that rejected it, resumed with SendMessage when possible (else a new launch: Lodestar gives it its list), naming the file and what you fixed or decline, also when the fix is only in the code. Once it accepts, if the file changed since the other reviewer's ACCEPT, send it to that one, to read only the changes. When a behaviour, the map entry or the mutation report changed instead, both read the whole file again.
  - *Limit:* after 4 reviewed versions of a file without acceptance, `check` says to stop its rounds. Finish the other files, then ask the human ONE question for all the stuck ones (in `needs-human`, rule 8), with their open points. Their answer goes in `INTENT.md`, under `## Review decisions`, one line per file: `- tests/test_x.py: accept P1, T2` or `- tests/test_x.py: up to 6 versions`.
  - Reviews are frozen by fingerprint: an accepted file stays accepted while its bytes, the behaviours it claims and its map entry are unchanged; edit it and it needs review again.
- **Done:** intent approved and lint clean, every check passes, every behaviour covered, every mapped file accepted, `trace.md` (M, L), then the evaluator's PASS.
- **Progress:** keep Claude Code's task list with one item per stage: draft, Example Mapping, approval, tests, reviews, mutants, checks, evaluator (criteria flow: approval, checks, evaluator); update the reviews item each round (`reviews: 4/6 files accepted`). `check` ends with the same stage list.
- **Insights:** the kit records local metrics (never sent). When the human remarks on a false alarm or a useless question, add it to `{WORK}/insights-notes.md`; `{SCRIPT} insights` and `/lodestar:insights` print the digest, and the first `/lodestar:close` run shows it.

## Format (criteria flow, only when the human asks for it)
`INTENT.md` starts with `Flow: criteria`, same sections. `size` in `criteria.json`: `S` (small: no clarifying questions, no `trace.md`), `M` or `L` (medium or large: both required).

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
- A task never changes flow midway (the human writes a new intent); `Flow: behaviours` with a `criteria.json` fails `check`.

## Long or unattended runs: native `/goal`
For a large task, or when the human wants to walk away, suggest that they set a native goal (only the human can type it):
`/goal {SCRIPT} check prints "EVERYTHING MATCHES THE INTENT." and exits 0`
- `/goal` starts a new turn after each turn until its evaluator, a small model, sees the condition met. That evaluator **only reads the conversation**: it runs nothing and opens no file. So at the end of each turn, run `{SCRIPT} check` and show its output.
- `/goal` and the intent-mode Stop hook stack: the hook blocks an early finish, and `/goal` keeps the work going between turns. Neither replaces the `intent-evaluator` agent.
- `/goal clear` stops it. `/clear` removes it too, but the intent in force stays: it is re-injected.

## Closing (/lodestar:close)
Finishing never needs a second round of checks. Sort the backlog just before the evaluator, with the consistency pass (rule 13): go through every BACKLOG item, one by one, in a single list grouped by proposal, so the human confirms it in one answer and corrects only what they disagree with (for an item without a proposal, ask where it goes: committed `ROADMAP.md`, an issue, the next task's brief, or dropped); write the kept ones where they go, and for each item end its top-level line with a tag, `[kept: <where>]`, `[dropped]` or `[done]` (`close` refuses while one has no tag). `ROADMAP.md` is committed with the work, so the `intent-evaluator` agent, the last `check` and the human's CI see it once (a change limited to the root `ROADMAP.md` keeps the verdict and the cached check anyway). Then the evaluator, commit, mark the task done (`Status: done` in `INTENT.md`, or `"status": "done"` in `criteria.json`; marking it done keeps the verdict) and run `check` once more.
The human types `/lodestar:close`: it closes only a task marked done with nothing left to settle, and otherwise starts the closing walk for what is left (tests already in the repo; important decisions → PR description, or an ADR if the project keeps them; any item still unsorted); either way it shows the insights digest, which you relay unchanged. Once the task is done, `/lodestar:close` only deletes the working folder. In a desktop-app worktree (under `.claude/worktrees/`) they may instead archive the session, once nothing is left uncommitted. Never run `{SCRIPT} close` yourself.
