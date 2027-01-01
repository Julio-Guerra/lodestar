# User guide

[README](../README.md) · **User guide** · [Reference](reference.md) · [Limitations](limitations.md) · [Design and comparison](state-of-the-art.md)

This guide walks through a task from first request to close. New tasks use the **behaviour flow**: one `INTENT.md` holding Given/When/Then behaviours, approved once, with tests guarded by reviewer agents. The **criteria flow** (`INTENT.md` plus `criteria.json` and acceptance tests you approve) stays available when you ask for it. For the exact commands, settings and files, see the [reference](reference.md).

- [1. Ask for a task](#1-ask-for-a-task)
- [2. Change your mind at any time](#2-change-your-mind-at-any-time)
- [3. Tests and reviews](#3-tests-and-reviews)
- [4. Claude can't stop before it's done](#4-claude-cant-stop-before-its-done)
- [5. Check yourself whenever you want](#5-check-yourself-whenever-you-want)
- [6. Close the task](#6-close-the-task)
- [The criteria flow](#the-criteria-flow)
- [Insights: local metrics](#insights-local-metrics)
- [Notifications and the status line](#notifications-and-the-status-line)
- [Across sessions and large tasks](#across-sessions-and-large-tasks)
- [Merges on a branch with no task](#merges-on-a-branch-with-no-task)
- [Specs in the repository](#specs-in-the-repository)
- [Long or unattended runs: `/goal`](#long-or-unattended-runs-goal)
- [Migrating from the copy-based kit](#migrating-from-the-copy-based-kit)

## 1. Ask for a task

Ask as usual. Lodestar is active in every session started in a git repository; outside one it does nothing.

- **Clarifying questions.** For a medium or large task, Claude first asks you up to 5 clarifying questions, one at a time: multiple choice or a few words, each with why it matters and a recommended option. Your answers go under `## Clarifications` in the intent. Small tasks skip this.
- **Reviewing the intent in a doc.** When the session has a docs tool with suggestions or comments, such as Claude Docs (connected to your claude.ai account; Claude Code loads it in the CLI and the desktop app when you are logged in with that account), Claude drafts a medium or large task's intent as a doc in your account first: the intent's sections with its behaviours. You comment on it line by line, Claude answers each comment in its thread and revises the doc, and once you say it is agreed, it writes the files below from the doc. Approving those files is still what counts; a comment in the doc approves nothing. Without such a connector, or if you ask to skip it, Claude writes the files directly.
- **Example Mapping.** For a medium or large task, Claude copies the agreed behaviours to `draft.md` and runs the `example-mapper` agent (Sonnet), which lists ambiguities, edge cases and questions, one per behaviour. Claude asks you those points with Claude Code's question tool, up to 4 at a time, with options drawn from the mapping and room for your own answer, and records your answers under `## Clarifications`.
- **The intent.** Claude then writes `.claude/work/<branch>/INTENT.md`: header lines `Flow: behaviours`, `Size: S|M|L` and `Status: active`, the prose sections, `## Behaviours` (`- B1: Given …, when …, then …`; `(critical)` after the id asks for mutation evidence) and `## Checks` (the commands that must exit 0, such as the full test suite). The [reference](reference.md#intentmd-format-behaviour-flow) has the full format.
- **Your approval.** One approval prompt opens, for `INTENT.md`. It ends with a quality check of the version you're approving (placeholders left, vague words with no number, malformed or duplicate behaviours, missing sections for a medium or large task) and says whether Example Mapping ran on these exact behaviours, on an earlier draft (naming what changed since), or not at all. That line informs you; it doesn't stop you approving. Approve only if it says what you want.
- **One sentence per line.** The prose of `INTENT.md` is kept with one sentence per line, so the prompt's diff shows only the sentences that changed. When Claude writes a paragraph on one long line, a hook sends the call back once with the formatted text, and Claude resends it: you may see one refused write just before the prompt. Only the paragraphs a change touches are formatted, so an existing intent is never reformatted as a whole. Behaviours and checks stay on a single line each.
- Until then, code edits are refused.

## 2. Change your mind at any time

Claude must update the intent before coding, and the approval prompt opens again.

For a medium or large task, with a docs tool that has suggestions or comments (such as Claude Docs), you review the change in the task's doc first:

1. Claude puts new wording in the doc as suggestions, one per independent change, and questions only you can answer as comments.
2. You accept, reject or edit each suggestion, answer the comments, and tell Claude in the session that you are done. If something is still open, Claude says which.
3. Claude copies the agreed text into `INTENT.md` and the approval prompt opens. That prompt is the approval; an accepted suggestion approves nothing.

A change that adds a behaviour, or rewrites what one requires, gets Example Mapping again, and its questions come as comments. The doc's link stays on a `Doc:` line at the top of `INTENT.md`, so a new session finds it, and Lodestar's reminder at each message points to it.

`INTENT.md` is changed directly, with its prompt and no doc, when there is no docs tool or its call fails, for a small task, for a change to `criteria.json` alone, when you give the exact words ("60 instead of 100": Claude then updates the doc to match), when you ask to skip the doc, or when the task is only marked done.

`/lodestar:intent <change>` makes the update explicitly; `/lodestar:intent` alone shows the intent in force. Type plugin commands with their `lodestar:` prefix. Claude Code's docs only promise the namespaced form, and in a check with Claude Code 2.1.346 a plain `/intent` did not reach the plugin's command, even with no other command of that name.

## 3. Tests and reviews

In the behaviour flow you don't approve tests one by one: reviewer agents guard them.

- **The test map.** Claude writes the tests and keeps `test-map.json`: for each test file, the behaviour ids it covers (named in the file itself), the command that runs it, and for each critical behaviour the code under test (`path.py::function`). Helpers and fixtures are mapped as `supporting`. `check` fails while a behaviour has no test file, a listed file is missing, or a file lacks an id it claims.
- **Every test file the task changed is guarded.** At the intent's first approval, Lodestar records the content of every test file (`test_*.py`, `*_test.*`, `*.test.*`, `*.spec.*`, or under `tests/`, `test/`, `__tests__/`). Any test file whose content differs from that snapshot must be mapped and accepted, not only the ones Claude chose to map; committing doesn't matter, editing does. No code is allowed before that approval, so the snapshot holds none of the task's work, and the branch the task was cut from (`main`, `dev`, another task's branch for a stacked PR) never matters: commits already on it don't count. What a merge, pull or rebase of another branch brings in later doesn't count either (HEAD's reflog says which commits came in); a file the task changed too, or resolved in a conflict, still does. A deleted test file is named in `check`'s output, and the evaluator must judge each deletion.
- **When the guard can't tell.** A missing or damaged snapshot, a HEAD reflog that no longer reaches back to the approval, or git failing on a question the guard asks (any exit code it doesn't expect) fails `check` with the reason. Your way out is a `Guard base: <commit or branch the task started from>` header line in `INTENT.md` (approved like the rest): the guard then compares with its merge-base. A task approved before Lodestar took snapshots keeps the old rule (the merge-base with origin's default branch, `main` or `master`), and `check` says so. The `git remote set-head origin dev` workaround once needed for branches cut from `dev` is no longer needed (undo it with `git remote set-head origin -a`).
- **Mutants.** Before a file covering a critical behaviour with Python code is reviewed, Claude runs `intent.py mutants <test-file>`: it changes one operator at a time in the code under test, runs the file's command against each change in a temporary copy of the repository, and records which changes no test noticed. Survivors are evidence for the reviewers, never a failure by themselves; a review written before the report doesn't count. Code in other languages gets a note and no mutants.
- **Two reviewers, both must accept.** `test-reviewer-promises` asks whether the work, or what its tests require, already contradicts a behaviour; `test-reviewer-tests` asks which wrong version of the work these tests would accept. Each reads the behaviours, one whole test file, the code it tests and the mutation report, and writes a verdict (`ACCEPT` or `REJECT`, behaviour by behaviour, with a judgement on each survivor). Both run on Opus: a launch with another model is refused. In the first round they work at the same time and both finish.
- **What blocks, and what is a note.** A point blocks only if it quotes the words of the behaviour at stake, shows a wrong version of the work itself (the current one, perhaps), is caught by no other test or check of the task, and asks for a test that correct work would still pass. Everything else is a note: it goes to `review-notes.md`, fails no check and asks you nothing. The closing step says how many there are.
- **Each reviewer keeps its list.** Lodestar builds it from the reviews it sealed, so the main session can't drop a point: each blocking point gets an id (P1, P2… or T1, T2…) and a status, and only the reviewer that raised it can close it. Claude fixes a point together with its similar cases, or tells the reviewer why it declines it.
- **Repeat rounds are short.** After a fix, only the reviewer that rejected is asked again: it goes through its list, then reads what changed since the version it last judged. If the other one had accepted an earlier version, it then reads only the changes. A promise found broken or unguarded still blocks, even late and in lines nobody touched.
- **After four versions, one question.** When four versions of a file were reviewed without acceptance, `check` tells Claude to stop its rounds and to ask you one question for all the files in that state, with their open points. You can accept points, or allow more versions; either is a line that you approve in `INTENT.md`:

  ```markdown
  ## Review decisions
  - tests/test_a.py: accept P1, T2
  - tests/test_b.py: up to 6 versions
  ```

  The limit is only what `check` says: Lodestar refuses no review, and a later version that both accept is accepted.
- **Frozen by fingerprint.** A review counts only for the exact test file, behaviours and map entry it judged. An accepted file stays accepted while those are unchanged; change the file by one byte, or edit a behaviour it claims, and it needs review again. An edit elsewhere in `INTENT.md`, or a code change, reopens nothing.

## 4. Claude can't stop before it's done

…unless it asks you something.

- **The Stop hook checks.** At every attempt to finish, it runs the `## Checks` (or `verify`) commands, the coverage, the test guard and the two reviewers' verdicts (behaviour flow), and checks the evaluator's verdict (reusing the last result when nothing it reads has changed: see [Slow `verify` commands](limitations.md)). It also fails while the intent still contains a placeholder (`TODO`, `TBD`, `???`…; words in backticks are ignored).
- **A traceability map.** For a medium or large task, Claude must first write `trace.md`: for each behaviour (or criterion), the code that meets it and the test that proves it, plus what nothing covers and what nobody asked for. `check` fails while it is missing or leaves out an id. The evaluator checks this map instead of trusting it.
- **An independent verdict.** The verdict counts only if the `intent-evaluator` agent wrote it, and only for the code as it was then. Committing doesn't invalidate it; changing the code does.
- If anything is missing, Claude is sent back to work.
- **Handing back to you.** Claude can hand back at any time by writing a question in `needs-human`. The Stop hook then lets the session that asked stop, but the task stays not done. The question stays there while you talk it over, so a question-and-answer turn isn't blocked; it stays until you have answered, with a message in that session or in its question dialog (AskUserQuestion), and is cleared when the session acts on your answer (its next change to the code or the intent), or when you delete or empty it. A session that goes on working without your answer is held again, with its question still in the file; if it finishes that way, a one-line notice tells you the question is still open. A question you write or add there yourself (or one written through the shell) lets every session stop. A session adds its question to another's (Edit); overwriting another session's question is refused.
- **No endless loops.** The kit also hands back to you, with a desktop notification, with a question in `needs-human` after 5 restarts with no change to the code, or after 20 restarts in total since your last message, whichever comes first.
- **Side sessions.** Only the sessions that changed something for the task (code or intent) are held. Another session on the same branch that only reads, such as a `/btw` side chat or a second terminal, is not held: it gets a one-line notice instead (see [Side sessions](limitations.md) for the exceptions). Each working session has its own restart count and its own hand-back.

## 5. Check yourself whenever you want

The session-start text shows the exact command; the script lives in the plugin folder, `~/.claude/plugins/cache/lodestar/lodestar/<version>/intent-mode/intent.py`:

```bash
python3 <script> check     # exit 0 = done
python3 <script> status
python3 <script> lint      # quality of the intent; exit 1 on a placeholder
python3 <script> insights  # this task's local metrics
```

`check` ends with a stage list, the same stages Claude keeps in Claude Code's task list: `[done]`, `[pending]` or `[failing]` for draft, Example Mapping, approval, tests, reviews (`4/6 files accepted`), mutants, checks, trace and evaluator.

## 6. Close the task

Type `/lodestar:close`, twice.

- **How it runs.** Each run first runs `close --if-finished` itself, and shows the task's [insights digest](#insights-local-metrics) (the last copy, once the folder is deleted), before Claude sees anything (an inline shell line of the command, allowed by its own `allowed-tools` rule, so there's no path to copy and no prompt). That call closes only a task marked done with nothing left to settle. Otherwise it says why and deletes nothing.
- **Sorting as you go.** Each idea Claude adds to `BACKLOG.md` ends with its proposal: `[proposed: ROADMAP.md]`, `[proposed: next brief]`, `[proposed: issue]` or `[proposed: drop]`. A proposal is not a decision: `close` still counts the item as undecided, and its refusal lists the undecided items grouped by proposal (items without one last), so you confirm the whole list in one answer and correct only what you disagree with.
- **No second round of checks.** The sorting happens just before the evaluator, next to the consistency pass, not after it. Claude writes the kept items to `ROADMAP.md` and commits it with the work, so the evaluator, the last `check` and your CI see it once. A change limited to `ROADMAP.md` at the repository root keeps the evaluator's PASS and the cached check anyway, in both flows; any other file changed makes them stale.
- **First run: what to keep.** The task isn't marked done yet, so Claude walks you through the closing steps for what is left. It proposes what to keep: acceptance tests, a PR description summarizing the intent and decisions. It goes through every `BACKLOG.md` item not settled yet (a committed `ROADMAP.md`, an issue, the next task's brief, or dropped), then puts the tag at the end of the item's top-level line (for example `- Cache the results [kept: ROADMAP.md]`; a tag anywhere else doesn't count). It writes every file first; it runs the evaluator again only if a file other than `ROADMAP.md` changed.
- **What `close` refuses.** `close` refuses, even with `--force`, while a question is pending in `needs-human` (an emptied file doesn't count) or `BACKLOG.md` still has something undecided: a top-level list item (any Markdown marker: `-`, `*`, `+`, `1.`) whose line doesn't end with `[kept: <where>]`, `[dropped]` or `[done]`, any text outside a list item, text inside an HTML comment, or a `BACKLOG.md` it can't read. Indented lines and sub-items belong to the top-level item right above them; a heading or an empty bullet ends that item, and anything indented with no item above counts as undecided. Headings are section titles, not items: put ideas in list items. What it can't judge is whether the place you named was really written to: that's the closing walk's job, with you.
- Claude then commits, marks the task done (`Status: done` in `INTENT.md`, or `"status": "done"` in `criteria.json`; either opens an approval prompt, and keeps the verdict) and runs `check` once more. When the last check was green and marking the task done is the only change since, that run reuses its result and says so, instead of running every command again.
- **Second run.** The task is marked done, so the call runs `close`'s checks and deletes the working folder. It reuses `check`'s last result when nothing that result depends on has changed (as for the Stop hook), so it doesn't rerun every `verify` command. If anything is left (uncommitted work, a red check, an undecided backlog item, a pending question), it says so, deletes nothing, and Claude helps you settle it. `--force` has no effect there.
- **Archiving instead, in the desktop app.** In a Claude Code desktop-app worktree (a linked worktree directly under `.claude/worktrees/`), the walk can end by archiving the session instead of the second run: archiving removes the worktree, and the working folder with it. The call's output says when you're in one. Every earlier step stays required, since archiving checks nothing: Claude proposes it only once `git status --porcelain` prints nothing. The app also warns before archiving a worktree with uncommitted changes.
- **In a terminal.** `python3 <script> close` asks you to type YES. It always reruns the whole check (every `verify` command, which can take minutes), showing each command as it runs, with its result and time, then deletes the working folder. It refuses while the check isn't green. `check` shows the same progress. Claude can't run `close` through its shell: a hook refuses it in its usual forms (see [limitations](limitations.md)).
- Commit first: before the checks, `close` refuses while `git status` shows uncommitted or untracked work (it lists the files), or when git can't tell; `--force` closes anyway.
- **The task branch.** After deleting the folder, `close` says how to remove the task branch: `git switch <base>` then `git branch -d <branch>` (or `git worktree remove <path>` from the main checkout, in a linked worktree; in a desktop-app worktree, archive the session, then run `git branch -d <branch>` from the main checkout). If the branch isn't merged into its base yet, it warns you and gives the same commands for later. It never switches or deletes a branch itself. The base is origin's default branch, else `main`, else `master`; nothing is said on the base branch itself.
- **Leftovers.** Leftovers are cleaned at session start: the working folder of a branch that no longer exists is removed when nothing in it is open, and the session-start text names it. It is kept, and named with the reason, while its backlog has an undecided item, a question is pending in its `needs-human`, or its task isn't marked done (a renamed branch keeps its task). A folder of an existing branch with a task is never touched, so parallel sessions on other branches keep theirs. A folder holding only Lodestar's own state (no task file) is removed too, unless its branch exists and the approved intent can still be restored: to drop a task, delete the branch's folder, not just its `INTENT.md`.
- Hooks never create a working folder: it appears with the first task file (`INTENT.md`, `BACKLOG.md`…), so after `close` nothing comes back.

## Across sessions and large tasks

- The intent, its behaviours (or criteria), the open done conditions from the last check and the end of `PROGRESS.md` are re-injected at every start, resume, `/clear` and compaction, within Claude Code's 10,000-character cap on hook output (a file that doesn't fit is cut, with a notice naming it, and Claude reads it whole; see [limitations](limitations.md)); every subagent (reviewer, evaluator, implementer) gets the same state when it starts. The intent's state is recalled at every message. A fresh session on the same branch picks up where the last one stopped.
- On large tasks, Claude delegates groups of behaviours (or criteria) to the `intent-implementer` agent (fresh context), commits after each green group and keeps `PROGRESS.md` up to date.
- **Editing the intent yourself.** To approve from a terminal, after editing the intent yourself: `cd <checkout> && python3 <script> approve` (type `YES`). It acts on the checkout the terminal is in, and each worktree has its own intent: so it shows the branch and the working folder before asking, and again on its last line, and Lodestar's messages give the whole command, `cd` included. It says `Approved` only once the intent really is; otherwise the last line says why not. Where there is nothing it can approve (no intent, or one with no usable flow), it says so and asks nothing. When another checkout of the repository has an intent waiting on its current branch, it names that branch, with the command for it. It refuses to run when it isn't attached to a terminal, or when it is launched from a Claude Code tool, which sets `CLAUDECODE`. The shell guard also refuses it to Claude. Like every shell guard, this is best effort (see [limitations](limitations.md)).
- **Undoing a change to the intent.** Lodestar keeps the approved text of `INTENT.md` and `criteria.json`. When one was changed or deleted without your approval, `python3 <script> restore` puts the approved text back; you or Claude can run it. The text it replaces stays in `.approved/<name>.replaced` (then `.replaced-2`…), so your own edit waiting for `approve` isn't lost if Claude restores first. `python3 <script> status` says whether the intent is approved, and lists the verdicts, reviews and records changed outside Lodestar: those aren't restored, their agent writes them again.

## Merges on a branch with no task

Once a task is closed (or marked done), bringing `main` back into its branch and fixing what breaks needs no new intent:
- **Conflicted files** (the ones `git status` lists as unmerged) can be edited with no prompt while git is stopped on a merge, rebase, cherry-pick or revert.
- **Any other file** asks once: the first edit opens an approval prompt saying it covers every file until the next commit or the end of the operation. Once you approve it, the other fixes go through for that merge. The next merge asks again, including the same commit merged into another branch.
- **The window stays open after the merge is committed**, until the next commit: a `git merge` that merged cleanly and committed on its own, and then broke the tests, can be fixed the same way. Any later commit, amend, reset or checkout closes it. A fast-forward opens none.
- To fix things before anything is committed, merge with `git merge --no-commit --no-ff main`: the merge stays open while you fix.
- In `bypassPermissions` and `dontAsk` there is no prompt, so only conflicted files can be edited.
- Nothing under `.claude/` or `.git/` is ever covered, conflicted or not, however the folder name is spelled: Lodestar's working folders (every branch's, and `.claude/work/OFF`), project agents and commands, and git's own files keep needing an intent. Neither is a file with more than one hard link, which may be one of those files under another name.
- A branch whose task is still open (a draft, an active task, or a new intent written over a task marked done) is unchanged: its intent comes first. Protected tests, settings files and the kit's own files keep their own rules.
- The approval is remembered in the system temp folder; the hooks still create no working folder.

## Specs in the repository

By default Lodestar writes nothing to your repository: the intent lives in `.claude/work/<branch>/` and is deleted at close. Three cases:

- **The repo already keeps specs** (Spec Kit layout, `specs/*/spec.md`): Claude is told so at session start. It names the task's spec in `INTENT.md`'s `Spec:` line (criteria flow: `"spec"` in `criteria.json`), an existing spec (`specs/001-name/spec.md`) or a new one with the next number. That `spec.md` holds the requirements and is protected like `INTENT.md` (approval prompt, fingerprint, re-injected at start). `INTENT.md` points to it and keeps Clarifications and Decisions. The spec stays in the repository at close.
- **The repo keeps no specs, and you don't want any** (default): nothing is written outside the working folder; closing leaves only your code.
- **The repo keeps no specs, and you decide it should start**: tell Claude. It records your decision in `INTENT.md`, writes `specs/001-<short-name>/spec.md`, and names it; from then on the repository counts as keeping specs.

`check` fails while the named spec is missing, is not a file, or resolves outside the repository (a symlink, say). When an approval of `criteria.json` newly names a spec or a protected test that already has content, the approval prompt says that approving locks that content too: read the file first. The lint warns when a repo with specs has a task naming none, when the path doesn't follow `specs/<NNN>-<short-name>/spec.md`, or when `INTENT.md` doesn't name the spec.

## The criteria flow

Ask for it ("use the criteria flow") and Claude writes `INTENT.md` with `Flow: criteria` plus `criteria.json`: each criterion has a `verify` command, or is `manual`, and `size` is `S`, `M` or `L`. An approval prompt opens for each file, then for each acceptance test listed in `protected_tests`, which Claude writes and shows failing before implementing. The prompt's quality check also flags duplicate criteria and criteria with no `verify`. Done means every `verify` command passes, `trace.md` for medium and large tasks, and the evaluator's PASS; there are no reviewers or mutants. Tasks that already have a `criteria.json` stay in this flow. A task never switches flow midway: write a new intent instead.

## Insights: local metrics

Both flows append events to `.metrics.jsonl` in the working folder: approvals, Stop restarts and hand-backs, check results, each reviewer's verdict per file and behaviour, review rounds, mutants, Example Mapping question counts, evaluator verdicts, and agent runs with their tokens and duration when Claude Code reports them. Nothing is sent anywhere, and recording never blocks a session.

`/lodestar:insights` (or `python3 <script> insights`) prints a short digest and a JSON block, with repository-relative paths only. Your own remarks (a false alarm, a useless question) go in `insights-notes.md` in the working folder, and the digest includes them. The first `/lodestar:close` shows the digest too: paste it to the maintainer or keep it in the PR description, since the folder (and the metrics) go when the task is closed. What metrics can't tell is in the [limitations](limitations.md).

## Notifications and the status line

- **Spinner and one-line messages.** Each Lodestar hook names what it checks in Claude Code's spinner (`Lodestar: checking done conditions`). A refusal, a held Stop or a hand-back gives you one line; Claude gets the full reason. When a review round ends, each reviewer's one-line verdict appears.
- **Desktop notifications.** When Claude Code waits for you (a permission prompt, an idle prompt, a question) or the kit hands back to you, Lodestar sends a desktop notification through the terminal. The `bell` plugin option (off by default) also rings the terminal bell.
- **Status line (optional).** `intent-mode/statusline.py`, in the plugin folder, prints flow, size and the next blocking condition (`behaviours · L · 2 files pending review`), from the last check. A plugin can't install a status line, so add `statusLine` to `~/.claude/settings.json` yourself:

  ```json
  {"statusLine": {"type": "command", "command": "python3 ~/.claude/plugins/cache/lodestar/lodestar/<version>/intent-mode/statusline.py"}}
  ```

  Replace `<version>` with the installed version (the session-start text shows the plugin's path), and update it after a plugin update.

## Long or unattended runs: `/goal`

Claude Code's native `/goal` keeps Claude working across turns until a small evaluator model judges a condition met. It works alongside Lodestar. Set the condition on the check output:

```
/goal python3 <script> check prints "EVERYTHING MATCHES THE INTENT." and exits 0
```

- The `/goal` evaluator only reads the conversation and runs nothing, so Claude is told to show the check output at the end of each turn.
- The Stop hook still guards every finish, and the `intent-evaluator` agent is still required.
- `/goal clear` stops the loop.

## Migrating from the copy-based kit

If you installed the earlier copy-based "intent mode" kit with `install.sh`, run `bash migrate.sh` once from a clone, then restart Claude Code. It moves the old copy's files (its script, and the agents and commands that carry the kit's own signature) to a `lodestar-migration-backup-<date>` folder in `~/.claude`, and removes only its own hook entries from `settings.json`, after a backup. Everything else stays.

Until you do, the old install keeps running the hooks with its old behaviour and Lodestar waits, so nothing runs twice; a notice at session start says so.
