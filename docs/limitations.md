# Known limitations

[README](../README.md) · [User guide](guide.md) · [Reference](reference.md) · **Limitations** · [Design and comparison](state-of-the-art.md)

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
- **Hooks run once.** A repository that registers its own copy of the kit in `.claude/settings.json` (as Lodestar's own repository does) has that copy step aside when the plugin is installed and enabled for it (logged at session start). An old copy-based install in your user settings that predates the plugin can't step aside, so the plugin waits for it, hook by hook, and tells you to run `migrate.sh`. The plugin's copy finds Claude Code's config folder from its own install path, not from an environment variable, and nothing written in a repository makes it step aside. To try local changes in Lodestar's repository, use `claude --plugin-dir .` (with the installed plugin disabled there): the repository's settings also run its copy. A copy of the kit that isn't the installed plugin answers an event only once: if the very same command gets the very same input within 1.5 seconds (as both registrations do), the second waits for the first's answer and gives the same one, or answers itself if the first copy died. This uses a marker in the system temp folder; `INTENT_DEDUPE=off` turns it off. The installed plugin never defers to such a marker, since anyone could write one. Claude Code doesn't merge the two registrations itself, because their command lines differ.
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
- **Cloud sessions** (claude.ai/code) are not supported.
