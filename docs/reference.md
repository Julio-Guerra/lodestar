# Reference

[README](../README.md) · [User guide](guide.md) · **Reference** · [Limitations](limitations.md) · [Design and comparison](state-of-the-art.md)

## Install

Requirements: Claude Code, `python3` (3.9 or later), `git`. Local sessions only (not claude.ai/code cloud sessions).

In Claude Code:

```
/plugin marketplace add Julio-Guerra/lodestar
/plugin install lodestar@lodestar
```

The plugin is active in every session started in a git repository; outside one it does nothing. In your repositories it only writes `.claude/work/<branch>/` and one line, `.claude/work/`, in `.git/info/exclude`: the working files are never committed.

To try it from a clone without installing: `claude --plugin-dir /path/to/lodestar`.

Coming from the copy-based kit installed with `install.sh`: see [Migrating](guide.md#migrating-from-the-copy-based-kit).

## Commands

In Claude Code (type them with the `lodestar:` prefix: a plain `/intent` isn't promised to work):

| Command | What it does |
|---|---|
| `/lodestar:intent` | shows the intent in force |
| `/lodestar:intent <change>` | updates the intent with the change you describe (approval prompt) |
| `/lodestar:insights` | prints this task's local metrics digest (readable part, then JSON), to paste to the maintainer or keep in the PR description |
| `/lodestar:close` | closes the task: deletes the working folder when it is marked done with nothing left to settle; otherwise checks compliance, proposes what to keep, sorts what is left of the backlog and marks it done, for the next `/lodestar:close` (or archiving, in a desktop-app worktree), which only deletes the working folder. The backlog is best sorted before the evaluator: each item carries a `[proposed: ROADMAP.md\|next brief\|issue\|drop]` the human confirms in one answer, and `close`'s refusal lists undecided items grouped by proposal. A change limited to the root `ROADMAP.md` keeps the evaluator's PASS (`.eval-seal`) and the cached check (`.check-cache`). Both runs show the insights digest |

In a terminal, with `<script>` = `~/.claude/plugins/cache/lodestar/lodestar/<version>/intent-mode/intent.py` (the session-start text shows the exact path):

| Command | What it does |
|---|---|
| `python3 <script> check` | runs each distinct `verify` (or `## Checks`) command once, checks the flow's other done conditions and the verdict, and ends with the stage list; exit 0 = done. When the approved switch to done is the only change since a green check, it reuses that result and runs nothing |
| `python3 <script> status` | shows the branch, the working folder, whether the intent is approved, and what was changed or deleted outside Lodestar, if anything |
| `python3 <script> lint` | quality of the intent; exit 1 on a placeholder |
| `python3 <script> approve` | approves an intent you edited yourself, in the checkout the terminal is in (type `YES`; refused to Claude). Shows the branch and the working folder before asking and on its last line, and names the other checkouts whose current branch has an intent waiting. Exit 1 when there is nothing it can approve, or when the intent still isn't approved afterwards, with the reason |
| `python3 <script> restore` | puts back the approved `INTENT.md` and `criteria.json` where they were changed or deleted without approval; the text it replaces is kept as `.approved/<name>.replaced` (then `.replaced-2`…, never overwritten). Exit 1 when a file has no usable copy. Claude may run it: it can only bring back what you approved |
| `python3 <script> mutants <test-file>` | behaviour flow: mutation report for one mapped test file (see [Mutation reports](#mutation-reports-mutants)); exit 1 when the file isn't mapped, the baseline is broken or the run fails |
| `python3 <script> insights` | the insights digest, as `/lodestar:insights` shows it; always exits 0 |
| `python3 <script> close` | refuses uncommitted work, reruns the whole check, deletes the working folder, then says how to remove the task branch (type `YES`, or `--yes` where nobody can type; refused to Claude through its shell). `--if-finished` (what `/lodestar:close` runs): closes only a task marked done, reuses `check`'s stored result (also when marking the task done is the only change since), and exits 0 with "Not closed" and the reason when it doesn't close. `--dir <project>`: the project folder to act on when the current folder is in another repository, or in none (see [limitations](limitations.md)) |

`check`'s stage list, one line per stage, just above the verdict line: `[done]`, `[pending]` or `[failing]`, then the stage and a count. Behaviour flow: draft, Example Mapping (informative), approval, tests, reviews (`4/6 files accepted`), mutants, checks, trace (M, L), evaluator. Criteria flow: approval, checks, trace, evaluator.

`evals/compare_insights.py` (in a clone) merges several digests and prints median and mean per flow: approvals, restarts, review rounds, tokens, time to done, reviewer agreement per pair.

## Agents

| Agent | Model | Writes |
|---|---|---|
| `intent-evaluator` | the session's | `eval.md` (both flows) |
| `intent-implementer` | the session's | code and tests for the behaviours or criteria it is given, and `test-map.json` entries; never reviews |
| `example-mapper` | `sonnet`, fixed | `mapping.md` (behaviour flow) |
| `test-reviewer-promises` | `opus`, fixed | `reviews/promises/` (behaviour flow): is a promise already broken? |
| `test-reviewer-tests` | `opus`, fixed | `reviews/tests/` (behaviour flow): which wrong code would these tests accept? |

Launching an agent whose model is fixed with another `model` (a full id or `inherit` included) through the Agent or Task tool is refused; launching it without one is allowed.

## Hooks

| Event | What Lodestar does |
|---|---|
| `SessionStart` | injects the method's short core (the full `METHOD.md` is read on demand), where the task stands and the intent in force, within a 9,000-character budget: a file that doesn't fit is cut with a notice naming it |
| `UserPromptSubmit` | recalls the intent's state |
| `PreToolUse` (edit tools, Bash) | refuses code before approval, asks for approval of the source of truth, guards the kit's files |
| `PreToolUse` (`Agent`, `Task`) | refuses a fixed-model agent launched with another model |
| `PostToolUse` | records approvals, seals verdicts, mappings and reviews (a review also when its reviewer saved it through the shell), records agent runs in the metrics, records your answer to a question dialog (AskUserQuestion), clears a session's question in `needs-human` at its next change once you have answered it (a message in that session, or that dialog) |
| `SubagentStart` | gives the subagent the flow, the approved behaviours (or criteria) and the open done conditions as `additionalContext`; for a test reviewer, also records what it is given to judge, and gives it its lists from earlier rounds: for each file, the list and the version it last judged (the files with open points first, then the folder of those that don't fit) |
| `Notification` (`permission_prompt`, `idle_prompt`, `agent_needs_input`) | a desktop notification through `terminalSequence` (OSC 777), preceded by the terminal bell only when the `bell` option is on |
| `Stop` | lets the session wait while a background subagent is at work; otherwise runs the check and holds the session until it is green, or hands back to you |

Every hook sets a `statusMessage` for the spinner (`Lodestar: checking done conditions`). A refusal, a held Stop or a hand-back also gives you a one-line `systemMessage`. A held Stop exits 2 with a JSON `decision: block`, whose `reason` is the full report Claude gets (also written to stderr).

## Plugin options

| Option | Default | Effect |
|---|---|---|
| `bell` | off | also rings the terminal bell with each desktop notification (a session needs you, or was handed back to you). A plugin `userConfig` option: Claude Code asks for it when the plugin is enabled and passes it to the hooks as `CLAUDE_PLUGIN_OPTION_BELL` |

## Status line (optional)

`intent-mode/statusline.py` prints one line: flow, size and the next blocking condition (`behaviours · L · reviews: 4/6 files accepted`), read from the last check kept in `.check-cache` (it never runs one, so it can be stale until the next Stop or `check`). A plugin can't set your status line: add it to `~/.claude/settings.json` yourself, with the plugin's real folder:

```json
{"statusLine": {"type": "command", "command": "python3 ~/.claude/plugins/cache/lodestar/lodestar/<version>/intent-mode/statusline.py"}}
```

## Disable

- For one session: `INTENT_MODE=off claude`
- For one repository: `mkdir -p .claude/work && touch .claude/work/OFF` (Claude's edit tools ask you first; its shell isn't stopped)
- Everywhere: disable or uninstall Lodestar from the `/plugin` menu.

## Settings (environment variables)

| Variable | Default | Effect |
|---|---|---|
| `INTENT_MODE` | on | `off` disables Lodestar |
| `INTENT_MAX_BLOCKS` | 5 | restarts by the Stop hook, with no code change, before handing back to you |
| `INTENT_MAX_TOTAL` | 4 × `INTENT_MAX_BLOCKS` | restarts in total since your last message, before handing back to you |
| `INTENT_TEST_TIMEOUT` | 900 | max seconds per `verify` command, which is then stopped with everything it started |
| `INTENT_MUTANT_TIMEOUT` | 60 | max seconds per mutant run (the unmutated baseline gets 5 times as long); a mutant past it counts as killed |
| `INTENT_MUTANT_MAX` | 30 | max mutants per target function |
| `INTENT_DEDUPE` | on | `off`: a copy of the kit that isn't the installed plugin answers every delivery, even the same event twice |

## Files in `.claude/work/<branch>/`

| File | Written by |
|---|---|
| `INTENT.md` (both flows), `criteria.json` (criteria flow) | Claude, through approval prompts (or you) |
| `PROGRESS.md`, `BACKLOG.md`, `needs-human`, `trace.md` (medium and large tasks), `draft.md`, `test-map.json` | Claude |
| `insights-notes.md` | you or Claude: your remarks (a false alarm, a useless question), included in the digest |
| `eval.md` | the `intent-evaluator` agent only |
| `mapping.md` | the `example-mapper` agent only |
| `reviews/<name>/<key>.md` (`promises` or `tests`) | the matching `test-reviewer-<name>` agent only (Lodestar copies it there from a stray folder that names that reviewer only, such as `reviews/test-reviewer-promises/`) |
| `review-notes.md` | Lodestar, from the reviews: the remarks that block nothing. Yours to read or ignore |
| `.integrity.json` (fingerprints of the approval record, the verdict, the mapping, the reviews, their seals and lists and what each test reviewer was given, as Lodestar or their agent last wrote them), `.lock.json` (approved fingerprints, and the test files' snapshot from the first approval), `.approved/` (the approved text of `INTENT.md` and `criteria.json`, for `restore`), `.eval-seal`, `.mapping-seal` (the draft behaviours `example-mapper` read), `.review-seals.json` (the test file, behaviours and mutation report each reviewer was given), `.mutants/` (mutation reports), `.points/<name>/` (each test reviewer's list per test file, `<key>.json`: its points with their status, then the rounds they come from; and `<key>.last`, the version it last judged), `.metrics.jsonl` (local metrics), `.sessions/` (sessions working on the task, restart counts), `.agents/` (what each test reviewer was given when it started, what its reviews were just before a shell command, and when a stop first listed a subagent whose transcript can't be found), `.asked` (sessions whose question is in `needs-human`, which of them you have answered, and which went on working without an answer, so are held again), `.asked-before` (transient), `.stop-blocks`, `.tree-last`, `.check-cache` (the last check, the inputs it saw and, for a green one, those the switch to done would give), `.hooks.log` (what the hooks decided; a line logged before the working folder exists, such as the "ask" on the first `INTENT.md` write, waits in the system temp folder and is moved in once the folder exists, or dropped after a day) | Lodestar only |

## `INTENT.md` format (behaviour flow)

```markdown
# Intent: rate limiting

Flow: behaviours
Size: M
Status: active
Spec: specs/004-rate-limit/spec.md

## Goal
…
## Behaviours
- B1: Given a key under its limit, when it calls the API, then the call succeeds
- B2 (critical): Given a key over its limit, when it calls the API, then it gets 429 with Retry-After
## Checks
- `python3 -m pytest`
## Clarifications
…
```

- Header lines come before the first `##` heading. `Flow: behaviours` selects the flow (a `## Behaviours` section with no `criteria.json` does too; `Flow: criteria`, or a `criteria.json`, selects the criteria flow; `Flow: behaviours` with a `criteria.json` fails `check`). `Size` is required (`S`, `M` or `L`, as in `criteria.json`). `Status` is `active` (the default) or `done`; changing it alone asks for approval but keeps the verdict. `Doc: <https link>` is optional: the doc where the intent is reviewed. For an active medium or large task, one such line makes the reminder at each message say to propose a change there first; it blocks and allows nothing, and Lodestar never opens the link or repeats it. `Spec` only in repositories that keep specs. `Guard base: <commit or branch>` is optional and for the human: the test guard then compares with `git merge-base HEAD <it>` instead of the snapshot taken at the first approval (the way out when `check` says the guard can't tell what the task changed).
- `## Behaviours`: one list item per behaviour, `- B<n>: …` or `- B<n> (critical): …`, ids unique. A missing or empty section, a malformed item or a duplicate id blocks the finish. Lint warns when an item doesn't read as Given…, when…, then….
- `## Checks`: list items with commands in backticks; each must exit 0 (they run as `K1`, `K2`… in `check`). A missing section, or one with no command, is a lint error: `check` fails until it names at least one.
- Prose is written with one sentence per line, in both flows; in a list item, the next lines are indented to the item's text. A change that isn't is sent back once with the formatted text (`deny intent-format` in `.hooks.log`), then goes to the approval prompt whatever its format. Headings, code, tables, comments, quotes, header lines, `## Behaviours` and `## Checks` are never touched.
- The other sections are as in the criteria flow: Goal, Context, Imposed design, Out of scope, Edge cases, Clarifications, Decisions.
- `## Review decisions` is for a file whose reviews reached the limit, one list item per line of decision: `- tests/test_a.py: accept P1, T2` closes these points as accepted, and `- tests/test_b.py: up to 6 versions` replaces the limit of 4 for that file (both on one line, separated by `;`, work too; a reason may follow in parentheses or after a dash). An accepted point stays accepted, and no review goes stale. An item that can't be read is an error: `check` fails until it is fixed. A line that isn't approved yet accepts nothing.

## `test-map.json` format

```json
{
  "tests/test_rate.py": {"behaviours": ["B1", "B2"], "command": "python3 -m pytest tests/test_rate.py",
                         "targets": {"B2": "app/rate.py::Limiter.allow"}},
  "tests/conftest.py": {"supporting": true}
}
```

- Keys are test file paths relative to the repository. Each entry: `behaviours` (ids the file covers, each named in the file itself), `command` (runs the file; needed by `mutants`), `targets` (for each critical behaviour, the code under test as `path::function`; `function` may be `Class.method`), `supporting` (`true` for a helper or fixture that claims no behaviour: still reviewed).
- `check` fails, naming each, on: a behaviour no file covers; a listed file missing; a file lacking an id it claims; an id `INTENT.md` doesn't have; an entry with no behaviour that isn't `supporting`; a critical behaviour with no target, or a target that doesn't exist; an unreadable or invalid map. A non-Python target is noted (no mutation), not failed.
- Every test file added or changed since the branch left its base (`test_*.py`, `*_test.*`, `*.test.*`, `*.spec.*`, or under `tests/`, `test/`, `__tests__/`) must be in the map. A deleted test file is named in `check`'s output for the evaluator to judge.

## Reviews (`reviews/`)

`reviews/promises/<key>.md` and `reviews/tests/<key>.md`, where `<key>` is the test path with `%` replaced by `%25`, then `/` by `%2F` (`tests/test_rate.py` → `tests%2Ftest_rate.py`):

```
VERDICT: REJECT
- B1: covered — which test checks it and how
- B2: not covered — why
## Points
- T1: closed — what answers it now
- T2: open — what is still missing
## Blocking
1. B2, "the words at stake": the wrong version of the work, what doesn't catch it, and what a test should check
## Notes
- a remark that blocks nothing
## Mutants
- Limiter.allow#3: equivalent — the reason
```

The first line is `VERDICT: ACCEPT` or `VERDICT: REJECT`. A review counts only while it is as its reviewer wrote it and its seal matches now: the test file's fingerprint, the text and critical flag of the behaviours it claims plus its map entry, and the mutation report (for a file claiming a critical Python behaviour, a review sealed before any report doesn't count). The seal holds these as they were when the reviewer started, or was last resumed, so an edit made while it works makes its review stale, even once taken back. An edit elsewhere in `INTENT.md` voids nothing.

A file is accepted when both reviewers have such a current review and each is an ACCEPT, or a REJECT whose every open point you accepted (`## Review decisions`). One current REJECT is enough to fail `check`, which names the list and the review to read; without one, a missing or stale review leaves the file pending. In both cases `check` says whom to ask next, and for what.

**The lists (`.points/<name>/<key>.json`).** Lodestar adds each sealed review to its reviewer's list:
- An item under `## Blocking` becomes an open point with an id: P1, P2… for the promises, T1, T2… for the tests. An id is not given twice in a list, nor when a decision names it; a list lost outside Lodestar starts again at 1, or after the last id that a decision names. In a REJECT that names no point, its findings and its "not covered" lines become the points, else the rejection itself.
- A line under `## Points` closes a point or opens it again, with its reason. Only a review that counts for what is there now closes one. A point that isn't mentioned keeps its status.
- What an ACCEPT leaves open or carries as blocking becomes a note.
- A reviewer that saves several times before it ends replaces only what it had added in that run.
- The items under `## Notes` go to `review-notes.md`.

**The limit.** `check` counts the versions of the file reviewed since it was last accepted, by either reviewer. A version that changed while it was read doesn't count. The same reviewer rejecting exactly the same thing again counts as one more. At 4, or the number you allowed, its line says to stop the rounds and ask you. A list changed or deleted outside Lodestar counts as the limit reached.

## Mutation reports (`.mutants/`)

`intent.py mutants <test-file>` mutates each target function of the file's critical behaviours with a Python target, using the standard library's `ast` (comparison, boolean, arithmetic and unary operators, constants, `min`/`max`, dropped method calls, slices, `return None`; at most `INTENT_MUTANT_MAX` per target, sampled evenly; ids are `function#n`). It runs the map's `command` first on unmutated code, then once per mutant, each time in a fresh temporary copy of the repository's tracked and untracked files (no `.git`, no working folder), never in the working tree. A line on stderr (`mutant n of N`) shows each one as it starts. A command that stops at the first failing test makes the run shorter (`pytest -x`, `python3 -m unittest --failfast`). The report, `.mutants/<key>.json`, is written whole once complete:

```json
{"test": "tests/test_rate.py", "command": "…", "complete": true, "baseline": "ok",
 "targets": {"app/rate.py::Limiter.allow": {"behaviours": ["B2"], "source": "<sha256>", "mutants": 12}},
 "mutants": [{"id": "Limiter.allow#0", "target": "app/rate.py::Limiter.allow", "description": "Lt->LtE", "result": "killed"}]}
```

`result` is `killed`, `survived` or `timeout` (counted as killed). `baseline: broken` means the command already fails on unmutated code: no mutant runs, and `check` notes it. The report has no time stamp, so rerunning on unchanged code gives the same bytes and keeps the reviews sealed against it; changing the code under test later doesn't void an acceptance. A survivor never blocks by itself: it is evidence for the reviewers.

## Metrics (`.metrics.jsonl`)

One JSON line per event, appended by the hooks and commands, kept in the working folder (deleted with it) and never sent anywhere. Each line has `t` (UTC time), `event`, `flow` (`behaviours`, `criteria`, `conflict` or `none`), `session` (a hash of the session id, `null` for a command), plus:

| Event | Fields |
|---|---|
| `approval` | `file`, `requirements_changed`, `size` |
| `stop` | `outcome` (`allowed`, `held`, `handed_back`), `reason`, `restart`, `total` |
| `check` | `ok`, `failing` (✗ lines), `how` (`ran`, `reused`), `seconds` |
| `review` | `reviewer` (`promises` or `tests`; `model` in tasks from before the two reviewers), `file`, `verdict`, `behaviours` (`covered` or `not covered` per id), `mutants_judged`, `round`, `open_points` (open in its list after this review), `notes`, `fingerprint` |
| `mapping` | `behaviours`, `questions`, `ambiguities`, `edge_cases` |
| `mutants` | `file`, `total`, `killed`, `survived`, `timeout`, `baseline` |
| `evaluator` | `verdict` |
| `agent` | `agent`, and when Claude Code reports them: `tokens`, `duration_ms`, `input_tokens`, `output_tokens` |

A recording error is noted in `.hooks.log` and never blocks. `insights` skips bad lines and says how many. The digest shows repository-relative paths only, with home paths and email addresses scrubbed, and includes `insights-notes.md`.

## `criteria.json` format (criteria flow)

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

`size` is `S` (small: no clarifying questions, no `trace.md`), `M` or `L` (medium or large: both required). `spec` is only for repositories that keep specs (see the [guide](guide.md#specs-in-the-repository)).
