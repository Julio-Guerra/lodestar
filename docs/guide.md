# User guide

[README](../README.md) · **User guide** · [Reference](reference.md) · [Limitations](limitations.md) · [Design and comparison](state-of-the-art.md)

This guide walks through a task from first request to close. For the exact commands, settings and files, see the [reference](reference.md).

- [1. Ask for a task](#1-ask-for-a-task)
- [2. Change your mind at any time](#2-change-your-mind-at-any-time)
- [3. Claude can't stop before it's done](#3-claude-cant-stop-before-its-done)
- [4. Check yourself whenever you want](#4-check-yourself-whenever-you-want)
- [5. Close the task](#5-close-the-task)
- [Across sessions and large tasks](#across-sessions-and-large-tasks)
- [Specs in the repository](#specs-in-the-repository)
- [Long or unattended runs: `/goal`](#long-or-unattended-runs-goal)
- [Migrating from the copy-based kit](#migrating-from-the-copy-based-kit)

## 1. Ask for a task

Ask as usual. Lodestar is active in every session started in a git repository; outside one it does nothing.

- **Clarifying questions.** For a medium or large task, Claude first asks you up to 5 clarifying questions, one at a time: multiple choice or a few words, each with why it matters and a recommended option. Your answers go under `## Clarifications` in the intent. Small tasks skip this.
- **Reviewing the intent in a doc.** When the session has a docs connector with comments, such as Claude Docs (connected to your claude.ai account; Claude Code loads it in the CLI and the desktop app when you are logged in with that account), Claude drafts a medium or large task's intent as a doc in your account first: the intent's sections, then the criteria as a table. You comment on it line by line, Claude answers each comment in its thread and revises the doc, and once you say it is agreed, it writes the files below from the doc. Approving those files is still what counts; a comment in the doc approves nothing. Without such a connector, or if you ask to skip it, Claude writes the files directly.
- **The intent.** Claude then writes `.claude/work/<branch>/INTENT.md` (prose) and `criteria.json` (each criterion has a `verify` command, or is `manual`; `size` is `S`, `M` or `L`).
- **Your approval.** An approval prompt opens for each file. It ends with a quality check of the version you're approving: placeholders left, vague words with no number, duplicate criteria, criteria with no `verify`, and missing sections for a medium or large task. Approve only if it says what you want.
- Until then, code edits are refused.

## 2. Change your mind at any time

Claude must update the intent before coding, and the approval prompt opens again. `/lodestar:intent <change>` makes the update explicitly; `/lodestar:intent` alone shows the intent in force. (Plugin commands are namespaced by Claude Code.)

## 3. Claude can't stop before it's done

…unless it asks you something.

- **The Stop hook checks.** At every attempt to finish, it runs the `verify` commands and checks the evaluator's verdict (reusing the last result when nothing it reads has changed: see [Slow `verify` commands](limitations.md)). It also fails while the intent still contains a placeholder (`TODO`, `TBD`, `???`…; words in backticks are ignored).
- **A traceability map.** For a medium or large task, Claude must first write `trace.md`: for each criterion, the code that meets it and the test that proves it, plus what nothing covers and what nobody asked for. `check` fails while it is missing or leaves out a criterion. The evaluator checks this map instead of trusting it.
- **An independent verdict.** The verdict counts only if the `intent-evaluator` agent wrote it, and only for the code as it was then. Committing doesn't invalidate it; changing the code does.
- If anything is missing, Claude is sent back to work.
- **Handing back to you.** Claude can hand back at any time by writing a question in `needs-human`. The Stop hook then lets the session that asked stop, but the task stays not done. The question stays there while you talk it over, so a question-and-answer turn isn't blocked; it is cleared when that session acts on your answer (its next change to the code or the intent), or when you delete or empty it. A question you write or add there yourself (or one written through the shell) lets every session stop. A session adds its question to another's (Edit); overwriting another session's question is refused.
- **No endless loops.** The kit also hands back to you with a question in `needs-human` after 5 restarts with no change to the code, or after 20 restarts in total since your last message, whichever comes first.
- **Side sessions.** Only the sessions that changed something for the task (code or intent) are held. Another session on the same branch that only reads, such as a `/btw` side chat or a second terminal, is not held: it gets a one-line notice instead (see [Side sessions](limitations.md) for the exceptions). Each working session has its own restart count and its own hand-back.

## 4. Check yourself whenever you want

The session-start text shows the exact command; the script lives in the plugin folder, `~/.claude/plugins/cache/lodestar/lodestar/<version>/intent-mode/intent.py`:

```bash
python3 <script> check     # exit 0 = done
python3 <script> status
python3 <script> lint      # quality of the intent; exit 1 on a placeholder
```

## 5. Close the task

- **What to keep.** `/lodestar:finish` proposes what to keep: acceptance tests, a PR description summarizing the intent and decisions. It goes through every `BACKLOG.md` item one by one and asks you where it goes (a committed `ROADMAP.md`, an issue, the next task's brief, or dropped), then puts the tag at the end of the item's top-level line (for example `- Cache the results [kept: ROADMAP.md]`; a tag anywhere else doesn't count). It writes every file first; if it wrote any, it runs the evaluator again, since a new file makes the PASS stale.
- **What `close` refuses.** `close` refuses, even with `--force`, while a question is pending in `needs-human` (an emptied file doesn't count) or `BACKLOG.md` still has something undecided: a top-level list item (any Markdown marker: `-`, `*`, `+`, `1.`) whose line doesn't end with `[kept: <where>]`, `[dropped]` or `[done]`, any text outside a list item, text inside an HTML comment, or a `BACKLOG.md` it can't read. Indented lines and sub-items belong to the top-level item right above them; a heading or an empty bullet ends that item, and anything indented with no item above counts as undecided. Headings are section titles, not items: put ideas in list items. What it can't judge is whether the place you named was really written to: that's `/lodestar:finish`'s job, with you.
- It then sets `"status": "done"`, which opens an approval prompt.
- **You run `close`.** Run `python3 <script> close` in a terminal (it asks you to type YES), or `! python3 <script> close --yes` inside Claude Code, where a `!` command can't take typed input; `/lodestar:finish` tells you the exact path. The desktop app's message box doesn't run `!` commands: use a terminal there. `close` first reruns the whole check (every `verify` command, which can take minutes) and shows each `verify` command as it runs, with its result and time, then deletes the working folder; it refuses while the check isn't green. `check` shows the same progress. Claude can't run it the usual way: a hook refuses it. Like the shell guard, this is best effort.
- Commit first: before the checks, `close` refuses while `git status` shows uncommitted or untracked work (it lists the files), or when git can't tell; `--force` closes anyway.
- **The task branch.** After deleting the folder, `close` says how to remove the task branch: `git switch <base>` then `git branch -d <branch>` (or `git worktree remove <path>` from the main checkout, in a linked worktree). If the branch isn't merged into its base yet, it warns you and gives the same commands for later. It never switches or deletes a branch itself. The base is origin's default branch, else `main`, else `master`; nothing is said on the base branch itself.
- **Leftovers.** Leftovers are cleaned at session start: the working folder of a branch that no longer exists is removed when nothing in it is open, and the session-start text names it. It is kept, and named with the reason, while its backlog has an undecided item, a question is pending in its `needs-human`, or its task isn't marked done (a renamed branch keeps its task). A folder of an existing branch with a task is never touched, so parallel sessions on other branches keep theirs. A folder holding only Lodestar's own state (no task file) is removed too.
- Hooks never create a working folder: it appears with the first task file (`INTENT.md`, `BACKLOG.md`…), so after `close` nothing comes back.

## Across sessions and large tasks

- The intent, the criteria and the end of `PROGRESS.md` are re-injected at every start, resume, `/clear` and compaction. The intent's state is recalled at every message. A fresh session on the same branch picks up where the last one stopped.
- On large tasks, Claude delegates groups of criteria to the `intent-implementer` agent (fresh context), commits after each green group and keeps `PROGRESS.md` up to date.
- **Editing the intent yourself.** To approve from a terminal, after editing the intent yourself: `python3 <script> approve` (type `YES`). It refuses to run when it isn't attached to a terminal, or when it is launched from a Claude Code tool, which sets `CLAUDECODE`. The shell guard also refuses it to Claude. Like every shell guard, this is best effort (see [limitations](limitations.md)).

## Specs in the repository

By default Lodestar writes nothing to your repository: the intent lives in `.claude/work/<branch>/` and is deleted at close. Three cases:

- **The repo already keeps specs** (Spec Kit layout, `specs/*/spec.md`): Claude is told so at session start. It names the task's spec in `criteria.json` (`"spec": "specs/001-name/spec.md"`, an existing spec or a new one with the next number). That `spec.md` holds the requirements and is protected like `INTENT.md` (approval prompt, fingerprint, re-injected at start). `INTENT.md` points to it and keeps Clarifications and Decisions. The spec stays in the repository at close.
- **The repo keeps no specs, and you don't want any** (default): nothing is written outside the working folder; closing leaves only your code.
- **The repo keeps no specs, and you decide it should start**: tell Claude. It records your decision in `INTENT.md`, writes `specs/001-<short-name>/spec.md`, and names it in `"spec"`; from then on the repository counts as keeping specs.

`check` fails while the named spec is missing, is not a file, or resolves outside the repository (a symlink, say). When an approval of `criteria.json` newly names a spec or a protected test that already has content, the approval prompt says that approving locks that content too: read the file first. The lint warns when a repo with specs has a task naming none, when the path doesn't follow `specs/<NNN>-<short-name>/spec.md`, or when `INTENT.md` doesn't name the spec.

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
