# Lodestar

**Keep every Claude Code session on its approved intent.** Lodestar is a Claude Code plugin. In any git repository, Claude can't edit code before you approve a short written intent for the task. When you change your mind, it updates the intent first, with your approval. And it can't claim it's done until a script says the intent is covered: every criterion verified, plus a PASS from an independent evaluator agent for the current code. When it can't get there, it stops with a question for you instead of looping or pretending.

It's built for the sessions that last days, where the work quietly drifts from what you asked and "is it done and tested?" too often gets a no. Why this design, and how it compares with `/goal`, Spec Kit, ralph-loop and other plugins: [docs/state-of-the-art.md](docs/state-of-the-art.md).

Requirements: Claude Code, `python3` (3.9 or later), `git`. Local sessions only (not claude.ai/code cloud sessions).

## Install

In Claude Code:
```
/plugin marketplace add Julio-Guerra/lodestar
/plugin install lodestar@lodestar
```
The plugin is active in every session started in a git repository; outside one it does nothing. In your repositories it only writes `.claude/work/<branch>/` and one line, `.claude/work/`, in `.git/info/exclude`: the working files are never committed.

To try it from a clone without installing: `claude --plugin-dir /path/to/lodestar`.

**Coming from the copy-based "intent mode" kit** (installed with `install.sh`): run `bash migrate.sh` once from a clone, then restart Claude Code. It moves the old copy's files (its script, and the agents and commands that carry the kit's own signature) to a `lodestar-migration-backup-<date>` folder in `~/.claude`, and removes only its own hook entries from `settings.json`, after a backup. Everything else stays. Until you do, the old install keeps running the hooks with its old behaviour and Lodestar waits, so nothing runs twice; a notice at session start says so.

## Daily use
1. **Ask for a task as usual.**
   - For a medium or large task, Claude first asks you up to 5 clarifying questions, one at a time: multiple choice or a few words, each with why it matters and a recommended option. Your answers go under `## Clarifications` in the intent. Small tasks skip this.
   - **Reviewing the intent in a doc.** When the session has a docs connector with comments, such as Claude Docs (connected to your claude.ai account; Claude Code loads it in the CLI and the desktop app when you are logged in with that account), Claude drafts a medium or large task's intent as a doc in your account first: the intent's sections, then the criteria as a table. You comment on it line by line, Claude answers each comment in its thread and revises the doc, and once you say it is agreed, it writes the files below from the doc. Approving those files is still what counts; a comment in the doc approves nothing. Without such a connector, or if you ask to skip it, Claude writes the files directly.
   - Claude then writes `.claude/work/<branch>/INTENT.md` (prose) and `criteria.json` (each criterion has a `verify` command, or is `manual`; `size` is `S`, `M` or `L`).
   - An approval prompt opens for each file. It ends with a quality check of the version you're approving: placeholders left, vague words with no number, duplicate criteria, criteria with no `verify`, and missing sections for a medium or large task. Approve only if it says what you want.
   - Until then, code edits are refused.
2. **Change your mind at any time.** Claude must update the intent before coding, and the approval prompt opens again. `/lodestar:intent <change>` makes the update explicitly; `/lodestar:intent` alone shows the intent in force. (Plugin commands are namespaced by Claude Code.)
3. **Claude can't stop before it's done, unless it asks you something.**
   - At every attempt to finish, the Stop hook runs the `verify` commands and checks the evaluator's verdict (reusing the last result when nothing it reads has changed: see Slow `verify` commands below). It also fails while the intent still contains a placeholder (`TODO`, `TBD`, `???`…; words in backticks are ignored).
   - For a medium or large task, Claude must first write `trace.md`: for each criterion, the code that meets it and the test that proves it, plus what nothing covers and what nobody asked for. `check` fails while it is missing or leaves out a criterion. The evaluator checks this map instead of trusting it.
   - The verdict counts only if the `intent-evaluator` agent wrote it, and only for the code as it was then. Committing doesn't invalidate it; changing the code does.
   - If anything is missing, Claude is sent back to work.
   - Claude can hand back at any time by writing a question in `needs-human`. The Stop hook then lets the session that asked stop, but the task stays not done. The question stays there while you talk it over, so a question-and-answer turn isn't blocked; it is cleared when that session acts on your answer (its next change to the code or the intent), or when you delete or empty it. A question you write or add there yourself (or one written through the shell) lets every session stop. A session adds its question to another's (Edit); overwriting another session's question is refused.
   - The kit also hands back to you with a question in `needs-human` after 5 restarts with no change to the code, or after 20 restarts in total since your last message, whichever comes first.
   - Only the sessions that changed something for the task (code or intent) are held. Another session on the same branch that only reads, such as a `/btw` side chat or a second terminal, is not held: it gets a one-line notice instead (see Side sessions in Known limitations for the exceptions). Each working session has its own restart count and its own hand-back.
4. **Check yourself whenever you want.** The session-start text shows the exact command; the script lives in the plugin folder, `~/.claude/plugins/cache/lodestar/lodestar/<version>/intent-mode/intent.py`:
   ```bash
   python3 <script> check     # exit 0 = done
   python3 <script> status
   python3 <script> lint      # quality of the intent; exit 1 on a placeholder
   ```
5. **Close the task.**
   - `/lodestar:finish` proposes what to keep: acceptance tests, a PR description summarizing the intent and decisions. It goes through every `BACKLOG.md` item one by one and asks you where it goes (a committed `ROADMAP.md`, an issue, the next task's brief, or dropped), then puts the tag at the end of the item's top-level line (for example `- Cache the results [kept: ROADMAP.md]`; a tag anywhere else doesn't count). It writes every file first; if it wrote any, it runs the evaluator again, since a new file makes the PASS stale.
   - `close` refuses, even with `--force`, while a question is pending in `needs-human` (an emptied file doesn't count) or `BACKLOG.md` still has something undecided: a top-level list item (any Markdown marker: `-`, `*`, `+`, `1.`) whose line doesn't end with `[kept: <where>]`, `[dropped]` or `[done]`, any text outside a list item, text inside an HTML comment, or a `BACKLOG.md` it can't read. Indented lines and sub-items belong to the top-level item right above them; a heading or an empty bullet ends that item, and anything indented with no item above counts as undecided. Headings are section titles, not items: put ideas in list items. What it can't judge is whether the place you named was really written to: that's `/lodestar:finish`'s job, with you.
   - It then sets `"status": "done"`, which opens an approval prompt.
   - You run `python3 <script> close` in a terminal (it asks you to type YES), or `! python3 <script> close --yes` inside Claude Code, where a `!` command can't take typed input; `/lodestar:finish` tells you the exact path. The desktop app's message box doesn't run `!` commands: use a terminal there. `close` first reruns the whole check (every `verify` command, which can take minutes) and shows each `verify` command as it runs, with its result and time, then deletes the working folder; it refuses while the check isn't green. `check` shows the same progress. Claude can't run it the usual way: a hook refuses it. Like the shell guard, this is best effort.
   - Commit first: before the checks, `close` refuses while `git status` shows uncommitted or untracked work (it lists the files), or when git can't tell; `--force` closes anyway.
   - After deleting the folder, `close` says how to remove the task branch: `git switch <base>` then `git branch -d <branch>` (or `git worktree remove <path>` from the main checkout, in a linked worktree). If the branch isn't merged into its base yet, it warns you and gives the same commands for later. It never switches or deletes a branch itself. The base is origin's default branch, else `main`, else `master`; nothing is said on the base branch itself.
   - Leftovers are cleaned at session start: the working folder of a branch that no longer exists is removed when nothing in it is open, and the session-start text names it. It is kept, and named with the reason, while its backlog has an undecided item, a question is pending in its `needs-human`, or its task isn't marked done (a renamed branch keeps its task). A folder of an existing branch with a task is never touched, so parallel sessions on other branches keep theirs. A folder holding only Lodestar's own state (no task file) is removed too.
   - Hooks never create a working folder: it appears with the first task file (`INTENT.md`, `BACKLOG.md`…), so after `close` nothing comes back.

Across sessions, the intent, the criteria and the end of `PROGRESS.md` are re-injected at every start, resume, `/clear` and compaction. The intent's state is recalled at every message. A fresh session on the same branch picks up where the last one stopped.

On large tasks, Claude delegates groups of criteria to the `intent-implementer` agent (fresh context), commits after each green group and keeps `PROGRESS.md` up to date.

To approve from a terminal, after editing the intent yourself: `python3 <script> approve` (type `YES`). It refuses to run when it isn't attached to a terminal, or when it is launched from a Claude Code tool, which sets `CLAUDECODE`. The shell guard also refuses it to Claude. Like every shell guard, this is best effort (see Known limitations).

### Merges on a branch with no task
Once a task is closed (or marked done), bringing `main` back into its branch and fixing what breaks needs no new intent:
- **Conflicted files** (the ones `git status` lists as unmerged) can be edited with no prompt while git is stopped on a merge, rebase, cherry-pick or revert.
- **Any other file** asks once: the first edit opens an approval prompt saying it covers every file until the next commit or the end of the operation. Once you approve it, the other fixes go through for that merge. The next merge asks again, including the same commit merged into another branch.
- **The window stays open after the merge is committed**, until the next commit: a `git merge` that merged cleanly and committed on its own, and then broke the tests, can be fixed the same way. Any later commit, amend, reset or checkout closes it. A fast-forward opens none.
- To fix things before anything is committed, merge with `git merge --no-commit --no-ff main`: the merge stays open while you fix.
- In `bypassPermissions` and `dontAsk` there is no prompt, so only conflicted files can be edited.
- Nothing under `.claude/` or `.git/` is ever covered, conflicted or not, however the folder name is spelled: Lodestar's working folders (every branch's, and `.claude/work/OFF`), project agents and commands, and git's own files keep needing an intent. Neither is a file with more than one hard link, which may be one of those files under another name.
- A branch whose task is still open (a draft, an active task, or a new intent written over a task marked done) is unchanged: its intent comes first. Protected tests, settings files and the kit's own files keep their own rules.
- The approval is remembered in the system temp folder; the hooks still create no working folder.

### Specs in the repository (case by case)
By default Lodestar writes nothing to your repository: the intent lives in `.claude/work/<branch>/` and is deleted at close. Three cases:
- **The repo already keeps specs** (Spec Kit layout, `specs/*/spec.md`): Claude is told so at session start. It names the task's spec in `criteria.json` (`"spec": "specs/001-name/spec.md"`, an existing spec or a new one with the next number). That `spec.md` holds the requirements and is protected like `INTENT.md` (approval prompt, fingerprint, re-injected at start). `INTENT.md` points to it and keeps Clarifications and Decisions. The spec stays in the repository at close.
- **The repo keeps no specs, and you don't want any** (default): nothing is written outside the working folder; closing leaves only your code.
- **The repo keeps no specs, and you decide it should start**: tell Claude. It records your decision in `INTENT.md`, writes `specs/001-<short-name>/spec.md`, and names it in `"spec"`; from then on the repository counts as keeping specs.

`check` fails while the named spec is missing, is not a file, or resolves outside the repository (a symlink, say). When an approval of `criteria.json` newly names a spec or a protected test that already has content, the approval prompt says that approving locks that content too: read the file first. The lint warns when a repo with specs has a task naming none, when the path doesn't follow `specs/<NNN>-<short-name>/spec.md`, or when `INTENT.md` doesn't name the spec.

### Long or unattended runs: `/goal`
Claude Code's native `/goal` keeps Claude working across turns until a small evaluator model judges a condition met. It works alongside Lodestar. Set the condition on the check output:
```
/goal python3 <script> check prints "EVERYTHING MATCHES THE INTENT." and exits 0
```
- The `/goal` evaluator only reads the conversation and runs nothing, so Claude is told to show the check output at the end of each turn.
- The Stop hook still guards every finish, and the `intent-evaluator` agent is still required.
- `/goal clear` stops the loop.

## Disable
- For one session: `INTENT_MODE=off claude`
- For one repository: `mkdir -p .claude/work && touch .claude/work/OFF`
- Everywhere: disable or uninstall Lodestar from the `/plugin` menu.

## Settings (environment variables)
| Variable | Default | Effect |
|---|---|---|
| `INTENT_MODE` | on | `off` disables Lodestar |
| `INTENT_MAX_BLOCKS` | 5 | restarts by the Stop hook, with no code change, before handing back to you |
| `INTENT_MAX_TOTAL` | 4 × `INTENT_MAX_BLOCKS` | restarts in total since your last message, before handing back to you |
| `INTENT_TEST_TIMEOUT` | 900 | max seconds per `verify` command |
| `INTENT_DEDUPE` | on | `off`: a copy of the kit that isn't the installed plugin answers every delivery, even the same event twice |

## Files in `.claude/work/<branch>/`
| File | Written by |
|---|---|
| `INTENT.md`, `criteria.json` | Claude, through approval prompts (or you) |
| `PROGRESS.md`, `BACKLOG.md`, `needs-human`, `trace.md` (medium and large tasks) | Claude |
| `eval.md` | the `intent-evaluator` agent only |
| `.lock.json` (approved fingerprints), `.eval-seal`, `.sessions/` (sessions working on the task, restart counts), `.asked` (sessions whose question is in `needs-human`), `.asked-before` (transient), `.stop-blocks`, `.tree-last`, `.check-cache` (the Stop hook's last check and the inputs it saw), `.hooks.log` (what the hooks decided) | Lodestar only |

## Validating Lodestar
```bash
python3 -m unittest tests.test_intent tests.test_scenarios tests.test_edge_cases tests.test_quality tests.test_specs tests.test_lodestar tests.test_closing tests.test_merge   # no model involved
claude plugin validate .            # plugin and marketplace manifests
python3 evals/run.py --list         # real-Claude scenarios
python3 evals/run.py --dry-run      # checks the plugin and builds the repos, calls no model
python3 evals/run.py                # costs tokens; report in evals/results/
python3 evals/speckit_compare.py --kit-report evals/results/<stamp>.json   # same prompts with GitHub Spec Kit (costs tokens, needs uv)
```
- The evals play each scenario with `claude -p` in a throwaway repository, with the plugin loaded from this repository as is (`--plugin-dir`) and your user-level settings left out (`--setting-sources project,local`), so your `~/.claude` is not modified. Your user `CLAUDE.md` may still be loaded.
- Each scenario's outcome is checked from the repository state and Lodestar's hook log. Reports replace your home folder with `~` and machine temp folders with `$TMPDIR/`.

See [CONTRIBUTING.md](CONTRIBUTING.md) to work on Lodestar itself.

## Known limitations
These are deliberate trade-offs or platform limits. Lodestar guards against drift and honest mistakes, not against a model determined to evade it through the shell.

- **Code written through the shell before approval is not blocked.**
  - The "no code before an approved intent" guard covers the edit tools (Edit, Write, MultiEdit, NotebookEdit).
  - A shell command, such as `cat > file` or a generator script, can still write code.
  - The Stop hook and the evaluator are the backstop.
- **The shell guard is best effort.**
  - Reads are allowed. It refuses shell commands that write to the intent, the criteria, the verdict, Lodestar's state files or the working folder: redirections, `sed -i`, `tee`, `mv`, `cp`, `rm`, `touch`, Python file writes… It also refuses running `intent.py approve` or the kit's internal functions.
  - A command built to hide its target (a computed file name, an encoded script) gets past it. So can a project agent that Claude writes under the evaluator's exact name.
  - Behind it, any change to the intent, the criteria or a protected test is detected by fingerprint, and code edits and the finish are blocked until you approve.
  - The approval prompt warns you when the file already holds changes made outside an approved edit.
  - It matches words, not intent, so it also refuses harmless commands that merely mention them (for example a note quoting `unset CLAUDECODE`). Claude then uses the edit tools instead.
  - A verdict counts only with a seal that Lodestar writes when the evaluator agent saves its verdict, for the exact working tree. A determined model could forge that seal through the shell too.
- **Modes without prompts.**
  - `bypassPermissions` and `dontAsk` skip approval prompts, so in those modes Lodestar refuses source-of-truth edits instead of asking.
  - To change the intent, switch modes, or edit it yourself and run `intent.py approve`.
  - How Claude Code's `auto` mode resolves Lodestar's "ask" isn't documented. The evals run in `auto` mode by default, and `evals/run.py --include-bypass` probes bypass on your Claude Code version.
- **Side sessions.**
  - A session is told apart by the `session_id` Claude Code gives its hooks; subagents count for the session that started them. Whether a `/btw` side chat or a forked session gets its own `session_id` isn't documented: if one shares the main session's id, it is held like the main session.
  - A session counts as working on the task from its first change to the code or the intent. A shell command counts when the code changed since the last tool call of any session, so a reading session that runs a command right after you edited files in your editor may be counted as working.
  - Without a `session_id` (older Claude Code), or for a task started before sessions were tracked, every session on the branch is held, as before.
- **`needs-human` is one file per branch.** Questions from several sessions share it, each session is handed back only by its own question (or by one written by hand), and a session's change clears only its own; the file is deleted once no session's question is left. Lodestar records who asked together with the file's content: anything written there outside a session's edit tools (by you, through the shell, or before this was tracked) counts as the human's, hands back every session, and any session's next change clears the whole file. Deleting or emptying the file forgets who asked.
- **`/lodestar:finish` makes the PASS stale** when it writes files (`ROADMAP.md`, for example), because they change the code's fingerprint: it runs the evaluator once more before you close.
- **The plugin can be turned off.**
  - Claude Code settings take precedence in this order: managed, command line, local project, shared project, user. So a repository's `.claude/settings.json` can set `"enabledPlugins": {"lodestar@lodestar": false}` and turn Lodestar off there; the kit's own copy then runs only if that repository registers one.
  - `disableAllHooks` in any settings file turns plugin hooks off, unless the plugin is force-enabled in managed settings.
  - An organization can force-enable Lodestar through managed `enabledPlugins`; its hooks then keep running even with `disableAllHooks` or `allowManagedHooksOnly`. See [settings](https://code.claude.com/docs/en/settings) and [disableAllHooks](https://code.claude.com/docs/en/settings-reference#disableallhooks).
  - To know whether the plugin runs, a repository's own copy of the kit (see Hooks run once) reads your user settings, the repository's `.claude/settings.json` and `.claude/settings.local.json`, then the managed settings files: `managed-settings.json`, then every `*.json` in `managed-settings.d/` in alphabetical order, in `/Library/Application Support/ClaudeCode/` on macOS or `/etc/claude-code/` on Linux. A later file wins.
  - It can't read managed settings delivered as an MDM profile (macOS managed preferences) or by the server, nor what `claude --settings` passed for the session. If one of those turns the plugin off while your settings turn it on, the repository's copy steps aside and no hook runs in that session. If one of those turns it on while your settings don't, both copies run and each Stop is counted twice (nothing is let through).
- **Hooks run once.** A repository that registers its own copy of the kit in `.claude/settings.json` (as Lodestar's own repository does) has that copy step aside when the plugin is installed and enabled for it (logged at session start). An old copy-based install in your user settings that predates the plugin can't step aside, so the plugin waits for it, hook by hook, and tells you to run `migrate.sh`. The plugin's copy finds Claude Code's config folder from its own install path, not from an environment variable, and nothing written in a repository makes it step aside. To try local changes in Lodestar's repository, use `claude --plugin-dir .`: for that session Claude Code replaces the installed plugin with the local copy (unless managed `enabledPlugins` names Lodestar). That copy sees from `CLAUDE_PLUGIN_ROOT` that it runs as the plugin, so it never steps aside for the installed one; the repository's settings also run the same copy, which pairs up with it as below (or steps aside, when the installed plugin is enabled). A copy of the kit that isn't the installed plugin answers an event only once: if the very same command gets the very same input within 1.5 seconds (as both registrations do), the second waits for the first's answer and gives the same one, or answers itself if the first copy died. This uses a marker in the system temp folder; `INTENT_DEDUPE=off` turns it off. A marker counts only if it belongs to you and is dated no more than 5 seconds ahead (later ones are deleted); a markers folder owned by another user turns this off, and the hook just runs. The installed plugin never defers to such a marker, since anyone could write one. Claude Code doesn't merge the two registrations itself, because their command lines differ.
- **Closing and the task branch.**
  - "Merged" is judged from local refs only (`close` never fetches): the local base branch or `origin/<base>` as last fetched. Fetch first if the merge happened on the server.
  - The base is origin's default branch, else `main`, else `master`, not the branch the task was really cut from: a task branch cut from another branch is reported as not merged until it reaches that base.
  - A squash merge is recognised only with git 2.38 or later (`git merge-tree --write-tree`); with an older git, `close` warns that the branch isn't merged, and `git branch -d` refuses it: use `-D`.
  - A working folder is matched to its branch by name: the folder of a renamed branch counts as a deleted branch's, and is kept while its task isn't done. Session start logs nothing for a branch with no task, since there is no folder to log into.
- **Merging into a branch with an open task.** A task's approval covers the content of its protected tests. Merging another task's branch into a branch whose task is still open (for example `main` fast-forwarded to a task branch) changes those files there, so that task flags them "changed without approval" and blocks code edits and the finish. When the file's content is the merged commit's and a merge or pull happened since the approval, the message says so: re-approve with `intent.py approve` if that is the other task's approved version. Better: close the target branch's task before merging into it.
- **Merges on a branch with no task** (see the section above).
  - The hook can't judge what a fix contains: an edit to a conflicted file, or any edit once you approved the merge, can do more than reconcile the two sides. The evaluator doesn't run, since there is no task.
  - A merge is told apart by its two commits: aborting it and redoing the very same merge (same two commits) reopens the same window, with your approval still in force.
  - Claude could start a merge itself just to open a window. Only files that really conflict are free then; every other file still needs your one approval.
  - A fix made after another commit followed the merge needs an intent, and so do conflicts that leave neither an operation in progress nor a merge, rebase, cherry-pick or revert as HEAD's last move (`git stash pop`, `git checkout -m`, `git apply --3way`).
  - The approval is taken from the edit going through after the "ask", as for protected tests: see `auto` mode under Modes without prompts. A file planted in the temp folder by another user is never trusted; a marker forged through the shell could fake an approval, like any shell write.
  - Everything comes from git's own state, which the shell can forge like anything else. Which files count as conflicted is git's index (`git update-index --index-info` can mark any file conflicted, and conflicted files are free even in `bypassPermissions`). Whether a window is open is git's markers and HEAD's history: an entry written by hand (`git update-ref -m "merge …"`) opens no merge window unless HEAD really is a merge commit, but it can reopen a closed window for the same merge commit, with its old approval; a forged cherry-pick, revert or rebase entry opens a window whose files other than conflicted ones still ask. None of this gives more than the shell already does, since shell writes to code aren't gated.
- **Detached HEAD.** The working folder is named after the commit (`detached-<sha>`), so it changes at every commit while detached. During a rebase, the rebased branch's folder is used.
- **Similar branch names** (`feat/x`, `feat-x`) get separate folders. When a branch name contains characters other than letters, digits, `.`, `_` and `-`, the folder name gets a short hash suffix.
- **Submodules** are repositories of their own, with their own working folder.
- **Worktrees** each get their own folder. The exclude line goes to the shared git directory.
- **Repositories without a commit** work. The folder is named after the unborn branch and stays the same after the first commit.
- **Background subagents.** If Claude stops while only subagents are still running in the background (the evaluator, for example), the stop is allowed without counting a restart. Claude Code resumes the session when they finish, and the gate applies at that next stop. A background shell, such as a dev server, does not pause the gate, even one left running by a subagent that has already finished: stop it, and the gate pauses again for the remaining subagents. The hook log line `stop-block n/5 background=...` shows what was running.
- **Fingerprint of the code.** The verdict is tied to the content of tracked and untracked files (`.gitignore` respected). Common caches (`__pycache__`, `.pytest_cache`, `node_modules`, `.venv`…) are ignored, so running the tests doesn't make a verdict stale. Computing the fingerprint writes nothing in the repository. The `.omc/` folder that oh-my-claudecode keeps rewriting is ignored too. If another tool keeps writing untracked files in your repos, the PASS goes stale with no code change (the Stop hook then asks for a new review): add that folder to your global git excludes (`git config --global core.excludesFile`), which the fingerprint respects.
- **Settings files.** Editing `.claude/settings.json` or `.claude/settings.local.json` with the edit tools asks for your approval, since these files decide which hooks and plugins run (shell writes to them are not caught).
- **Slow `verify` commands** run at an attempt to finish only when something the check reads has changed since the last one: the code (the files git tracks or would track), `INTENT.md`, `criteria.json`, the protected tests and the spec (even in a folder git ignores), the approval record, the verdict, `trace.md` or the kit itself. Otherwise the Stop hook reuses the last result, green or red (a reused red still counts a restart), so a turn that only answered a question ends at once. A command whose result depends on something else keeps its last result until one of those changes: the environment, the network, the time, or files git ignores that it reads (`.env`, `node_modules`, `.venv`, build output); `check` and `close` run by hand always rerun everything. Each command is capped at `INTENT_TEST_TIMEOUT` seconds and counts as failed when the cap is hit. The hook log says for every stop whether the check was reused or ran, and how long it took.
- **Lodestar never blocks because of its own bug.** An internal error in a hook is ignored. Unreadable state fails safe instead:
  - an unreadable approval record means "not approved" (re-approve with `intent.py approve`);
  - an unreadable `criteria.json` blocks the finish with an explanation.
- **Newly listed acceptance tests.** When you approve a `criteria.json` change that adds a file to `protected_tests`, that file is approved at its current content.
- **Claude Code limits.**
  - Hooks need the folder to be trusted.
  - Claude Code ends a turn after 8 consecutive Stop-hook blocks without a tool call, whatever Lodestar says.
  - The `/goal` evaluator judges only what it reads in the conversation.
- **The intent quality checks are heuristics.**
  - The lint matches words: a fixed English list of vague words, silenced by a number on the same line (list markers, criterion ids and dates don't count), and upper-case placeholders (`TODO`, `TBD`, `TKTK`, `???`, `<...>`) outside backticks. Words inside backticks are ignored, so a placeholder written in backticks isn't caught.
  - The quality note in the approval prompt is computed for Write, Edit and MultiEdit calls whose text matches the file; otherwise the prompt has no note, and `intent.py lint` still works.
  - Clarifying questions and the content of `trace.md` are instructions to Claude: Lodestar only checks that `trace.md` exists and names every criterion. The evaluator judges the rest.
  - `size` is written by Claude and approved by you: an `S` skips the questions and `trace.md`, so check the size when you approve.
- **Upgrading** keeps tasks in progress approved. The approval record is upgraded at the next approved edit.
- **Reviewing the intent in a doc is an instruction to Claude.** Lodestar's code doesn't know a doc exists (it makes no network calls), so it can't check that the review happened or that the files match the doc. What it enforces is unchanged: nothing counts until you approve `INTENT.md` and `criteria.json` in the approval prompt, which shows what will land. After that the files win; the doc is a draft and isn't kept in sync. A comment in the doc reaches the session only when you send it to Claude (mention @Claude); otherwise tell Claude in the session that your comments are in.
- **Cloud sessions** (claude.ai/code) are not supported.

## License
Apache-2.0 (see [LICENSE](LICENSE) and [NOTICE](NOTICE)). Created by Julio Guerra.
