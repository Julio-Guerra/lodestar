# Roadmap

Ideas kept from closed tasks, so nothing is lost when a working folder is deleted.

## Done in 0.1.0 (Lodestar)

Plugin and marketplace in the same repository, hooks through `${CLAUDE_PLUGIN_ROOT}`, no hardcoded install path, `migrate.sh` instead of `install.sh`/`uninstall.sh`, hooks run once (repository and old copies step aside for the plugin), evals run against the real plugin, Apache-2.0 license and project files with CI, personal details removed, renamed to Lodestar, community plugins compared (state of the art §5.3), and the kit fixes: side sessions, `needs-human` kept through question-and-answer turns, HTML comments in `BACKLOG.md`, `/finish` reruns the evaluator after writing files, `close` and `check` show progress as each criterion runs. See the 0.1.0 release notes.

## Next

- **Make the repository public** (personal use first, then a team, then beyond): `Julio-Guerra/lodestar` exists on GitHub as a private repository (created 2026-12-14), and the README's install commands name it. Making it public needs the maintainer's explicit go-ahead. It is published from a single fresh commit of the final tree, authored with the maintainer's GitHub noreply address (decided 2026-12-14): the local history's earlier commits still hold the maintainer's first name, a machine temp path and a personal author email, so they are never pushed. The first GitHub release's notes come from the whole removed `CHANGELOG.md`, both its 0.1.0 and its Unreleased sections, since everything in them ships in that release (the file is in the maintainer's local git history: `git show e24963f:CHANGELOG.md`).
- **Confirm side-session ids in a real session:** whether a `/btw` side chat and a forked session get their own `session_id` (the session-start log line now records it). If one shares the main session's id, it is still held like the main session (documented in Known limitations).
- **Check `/intent` naming once installed:** the docs only show plugin commands namespaced (`/lodestar:intent`); if a plain `/intent` also works when there's no conflict, say so in the README.
- **Commands `intent` / `close` (decided 2026-12-14):** rename `/lodestar:finish` to `/lodestar:close`, so the two commands name the intent's life: shape it, then close it. `/lodestar:intent` keeps its name and uses (show, change mid-task, write the first intent). `close` works in two runs, so closing stays the human's act and needs no copied path:
  - its file has an inline shell line (it runs when the human types the command, before Claude sees anything) that calls `intent.py close --yes --if-finished`;
  - first run: that call refuses (the task isn't marked done yet), and Claude does today's `/finish` walk: tests committed, PR summary, every backlog item placed, status set to "done" with the human's approval;
  - second run: everything is settled, so the call deletes the working folder and Claude confirms;
  - the new `--if-finished` flag also requires status "done", so a green task with an empty backlog is never deleted before Claude has proposed what to keep;
  - the hook keeps refusing `close` when Claude runs it through its shell tool, with a test showing Claude still can't trigger it;
  - check first how Claude Code handles inline shell lines in plugin commands (permissions, `${CLAUDE_PLUGIN_ROOT}`);
  - update the README, METHOD.md (the session-start text), `cmd_close`'s "Run /finish" message and the tests that read `commands/finish.md` for the new name (`migrate.sh`'s mention of the old install's `finish.md` stays).
- **Case-insensitive name check:** `TestOpenSource` looks for the maintainer's name with exact capitals, so a lowercase form (the name, or a handle written in lowercase) would not be caught. Make the check ignore case, keeping the credits and the repository path allowed, with a test.
- **Done: Say where a backlog tag goes:** `close` only accepts `[kept: <where>]`, `[dropped]` or `[done]` at the end of an item's line, but `/finish` only says to tag the item's line and the refusal message lists the items without saying where the tag goes. A tag put at the start was refused. Say "at the end of the line" in `commands/finish.md` and in the refusal, with an example.
- **Bump the plugin version on each release:** Claude Code files an installed plugin under the version in `.claude-plugin/plugin.json`, so a push that keeps the same version isn't picked up by `/plugin marketplace update` plus a plugin update ("already at the latest version"); only a reinstall gets it. Bump the version (for example to `0.1.1`) with each release pushed to `main`, and say so in CONTRIBUTING.md.
- **Done: Clean closing:** closing a task still leaves cleanup to do by hand (decided 2026-12-15: `close` refuses uncommitted work and warns about unmerged work; it says how to remove the branch and changes no git state; session start removes stale folders, keeping any with an open task, an undecided backlog item or a pending question).
  - after `close`, the per-message hook recreates a working folder (only `.hooks.log` and `.tree-last`) for a branch with no task: hooks must never create a working folder without a task;
  - a working folder whose branch is gone is never removed: clean it up (for example at session start, or in `close`), keeping anything with an unplaced backlog item;
  - the merged task branch stays after `close`: when it is merged, `close` switches to `main` (or the branch it was cut from) and deletes it, or at least says how;
  - `close` doesn't check that the branch is committed and merged, so the order commit, push, close, cleanup is left to the human: `close` refuses, or warns, while the branch has uncommitted or unmerged work.
- **Archive instead of `close` in an app worktree:** in the Claude Code desktop app, a session works in its own git worktree (under `.claude/worktrees/`), and the working folder lives inside it, so archiving the session removes the worktree and the working folder with it, as `close` would. When `/finish` runs in such a worktree, its last step should propose archiving the session instead of running `close`. Steps 1–3 stay required first (check green, every backlog item tagged, no question pending, status done): archiving runs none of `close`'s checks, so an unplaced backlog item would be lost silently. It still says how to delete the merged branch from the main checkout, since archiving keeps it (`branch_advice` and `linked_worktree` in `intent.py` already detect the worktree). To decide in its intent:
  - only app-managed worktrees (under `.claude/worktrees/`) or any linked worktree; one made by hand isn't removed by archiving;
  - whether `close` also prints the archive hint, or only `/finish`;
  - what to say when the worktree has uncommitted work, which the app may keep or discard on archive (check its behaviour first).
- **Plugin icon** for the marketplace listing (`claude plugin validate` suggests one).
- **Hardening from the 0.1.0 review:**
  - done: run-once markers count only when dated at most 5 s ahead and owned by the current user (later ones are cleaned up; another user's markers folder turns deduplication off);
  - done: `plugin_copy` reads managed settings (`managed-settings.json`, then `managed-settings.d/*.json`). `--settings`, MDM profiles and server-managed settings can't be read: documented in Known limitations (decided 2026-12-15);
  - done: `claude --plugin-dir .` with the installed plugin still enabled: the copy Claude Code runs as the plugin (`CLAUDE_PLUGIN_ROOT`) never steps aside, so a hook runs twice at worst, never zero times.
- **Found after the 0.1.0 review:**
  - done: merging a task's branch into a branch whose task is still open keeps the merged protected tests "changed without approval", and the message now says a merge brought them in, how to re-approve, and to close the target branch's task before merging (also in Known limitations);
  - done: the ask reason for a protected file changed outside an approved edit starts with `Intent mode:`;
  - `SECURITY.md` says Lodestar "reads and writes only inside the git repository", but a copy that isn't the installed plugin also writes run-once markers to the system temp folder, and `migrate.sh` writes a backup under the Claude config folder: correct the wording.
- **Found while hardening the hooks** (safe: nothing is let through):
  - the merge hint can name the wrong cause: a protected test changed through the shell and committed, then an unrelated `git pull`, is reported as "brought in by a merge". Sharper: also require the file to differ between the merge's parents;
  - `managed-settings.d/*.json` also matches dot-files, and whether Claude Code reads those isn't documented: skip names starting with `.` once known;
  - the merge check runs `git log -g` on each check that finds a changed protected file (pre-tool, Stop, status): cache it per call if it ever shows up in hook timings.

## Later, worth it

- **Decision log + Surprises** (from OpenAI's ExecPlans): `INTENT.md` already has Decisions; add a "Surprises" list to `PROGRESS.md` as the audit trail of what turned out differently than planned. Small.
- **Ideas from community plugins** (state of the art §5.3), each to be approved first:
  - an append-only approval ledger with a reason, and trust for `verify` commands kept outside the repository, so a cloned repository can't run its own commands unasked (charter-intent);
  - a scope gate per criteria group on large tasks (KEEL);
  - evaluator failures turned into permanent checks against a fixed list of failure modes (Rishi4792/compass);
  - explicit "proceed / add context / cancel" replies when a gate blocks (Onlooker compass).

- **Rare races from the 0.1.0 review** (safe: nothing is let through):
  - `.asked-before` is one file per working folder: two sessions writing `needs-human` at the same moment can lose a snapshot, and that question then hands back every session. Make it per session;
  - a first copy that was killed and never reaped looks alive, so its duplicate waits until the hook times out.

- **Stop-hook reuse, from its review** (the code is right; these harden it):
  - tests for what mutation testing showed uncovered: a spec in a git-ignored folder, a change to the approval record alone, the post-run fingerprint recheck, how the check ran in the hand-back log line, the atomic cache write, and `.check-cache` among the files the shell may not write;
  - the fingerprint hashes a missing, unreadable or directory protected file the same way, so a protected test approved while missing, in an ignored folder, that later becomes a directory would reuse a green result. Contrived; give each case its own marker.

- **Run the real Claude Code CLI in CI** (descoped while fixing the CI matrix):
  - free, on every push: install the CLI and run `claude plugin validate .` (it checks the manifests, not behaviour);
  - real sessions, started by hand only (`workflow_dispatch`): one or two cheap `evals/run.py` scenarios (say `no_code_before_intent`, `early_stop`) with a pinned `--model` and `--budget`;
  - keep the API key safe: fork PRs get no secrets under `pull_request`, so never use `pull_request_target` or `workflow_run` with PR code; put the key in a GitHub Environment that needs the maintainer's approval and is limited to `main`; read-only `permissions`; a dedicated key with a spend limit;
  - Anthropic's `claude plugin eval` fits poorly for now: no grader for a hook firing or blocking, and it doesn't load the project's `.claude/`.

## Not now

- **Quick / Bugfix / Feature intent variants** (from Kiro): the S/M/L task size already right-sizes the intent.
- **Portable hooks** for other harnesses that accept Claude Code-style hook JSON (Copilot CLI, Factory, OpenHands): only if the harness changes.
