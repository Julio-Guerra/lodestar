# Roadmap

Ideas kept from closed tasks, so nothing is lost when a working folder is deleted.

## Done in 0.1.0 (Lodestar)

Plugin and marketplace in the same repository, hooks through `${CLAUDE_PLUGIN_ROOT}`, no hardcoded install path, `migrate.sh` instead of `install.sh`/`uninstall.sh`, hooks run once (repository and old copies step aside for the plugin), evals run against the real plugin, Apache-2.0 license and project files with CI, personal details removed, renamed to Lodestar, community plugins compared (state of the art §5.3), and the kit fixes: side sessions, `needs-human` kept through question-and-answer turns, HTML comments in `BACKLOG.md`, `/finish` reruns the evaluator after writing files, `close` and `check` show progress as each criterion runs. See the 0.1.0 release notes.

## Next

- **Security: paths spelled in another case get past the pre-tool checks (macOS):** on a case-insensitive filesystem, `Path.resolve()` keeps the case it was given, so the working-folder, kit-file, `eval.md` and protected-file checks compare exact spellings only. On an approved task, an Edit or Write to `.CLAUDE/work/<branch>/INTENT.md`, the approval record, `eval.md` or `.CLAUDE/work/OFF` gets no decision: no approval prompt, the record and the verdict can be forged, and Lodestar can be turned off. The repository root spelled in another case (or a dangling symlink to it) counts as outside the repository for `in_repo`/`_under`, so it passes every rule, the code gate included. Fix: compare paths case-folded or as the same file on disk (`os.path.samefile`), failing safe, as the merge window's `reserved_folder` does; a test per rule with capitalised spellings (passing on Linux CI too); check the shell guard's path matching for the same gap. Not checked yet: whether Claude Code normalises a path's case before calling hooks.
- **Make the repository public** (personal use first, then a team, then beyond): `Julio-Guerra/lodestar` exists on GitHub as a private repository (created 2026-12-14), and the README's install commands name it. Making it public needs the maintainer's explicit go-ahead. It is published from a single fresh commit of the final tree, authored with the maintainer's GitHub noreply address (decided 2026-12-14): the local history's earlier commits still hold the maintainer's first name, a machine temp path and a personal author email, so they are never pushed. The first GitHub release's notes come from the whole removed `CHANGELOG.md`, both its 0.1.0 and its Unreleased sections, since everything in them ships in that release (the file is in the maintainer's local git history: `git show e24963f:CHANGELOG.md`).
- **Confirm side-session ids in a real session:** whether a `/btw` side chat and a forked session get their own `session_id` (the session-start log line now records it). If one shares the main session's id, it is still held like the main session (documented in Known limitations).
- **Done: Check `/intent` naming once installed:** the docs only show plugin commands namespaced (`/lodestar:intent`); if a plain `/intent` also works when there's no conflict, say so in the README. Result: the docs only promise the namespaced form, and with Claude Code 2.1.346 a bare name did not reach a plugin command (`claude -p --plugin-dir` probe). The README says to type the `lodestar:` prefix.
- **Done: Commands `intent` / `close` (decided 2026-12-14; done 2026-12-15, together with the archive ending below):** rename `/lodestar:finish` to `/lodestar:close`, so the two commands name the intent's life: shape it, then close it. `/lodestar:intent` keeps its name and uses (show, change mid-task, write the first intent). `close` works in two runs, so closing stays the human's act and needs no copied path:
  - its file has an inline shell line (it runs when the human types the command, before Claude sees anything) that calls `intent.py close --yes --if-finished`;
  - first run: that call refuses (the task isn't marked done yet), and Claude does today's `/finish` walk: tests committed, PR summary, every backlog item placed, status set to "done" with the human's approval;
  - second run: everything is settled, so the call deletes the working folder and Claude confirms;
  - the new `--if-finished` flag also requires status "done", so a green task with an empty backlog is never deleted before Claude has proposed what to keep;
  - the hook keeps refusing `close` when Claude runs it through its shell tool, with a test showing Claude still can't trigger it;
  - check first how Claude Code handles inline shell lines in plugin commands (permissions, `${CLAUDE_PLUGIN_ROOT}`);
  - update the README, METHOD.md (the session-start text), `cmd_close`'s "Run /finish" message and the tests that read `commands/finish.md` for the new name (`migrate.sh`'s mention of the old install's `finish.md` stays).
  - what Claude Code 2.1.346 does (checked with a probe plugin, then its docs):
    - the line runs only with a matching `allowed-tools` rule, here `Bash(python3 "${CLAUDE_PLUGIN_ROOT}/intent-mode/intent.py" close:*)`; without one, the command aborts;
    - `${CLAUDE_PLUGIN_ROOT}` is substituted in the body and in `allowed-tools`, but isn't in the shell's environment;
    - a non-zero exit, or a run over 2 minutes, aborts the command, so `--if-finished` exits 0 when it doesn't close;
    - PreToolUse hooks don't see the line.
  - decided 2026-12-15:
    - no guard against Claude invoking `/lodestar:close` through its Skill tool, since `--if-finished` closes only a settled task marked done;
    - `--if-finished` reuses the last stored check result, and `check` stores its result.
- **Done: Say where a backlog tag goes:** `close` only accepts `[kept: <where>]`, `[dropped]` or `[done]` at the end of an item's line, but `/finish` only says to tag the item's line and the refusal message lists the items without saying where the tag goes. A tag put at the start was refused. Say "at the end of the line" in `commands/finish.md` and in the refusal, with an example.
- **Done: Clean closing:** closing a task still leaves cleanup to do by hand (decided 2026-12-15: `close` refuses uncommitted work and warns about unmerged work; it says how to remove the branch and changes no git state; session start removes stale folders, keeping any with an open task, an undecided backlog item or a pending question).
  - after `close`, the per-message hook recreates a working folder (only `.hooks.log` and `.tree-last`) for a branch with no task: hooks must never create a working folder without a task;
  - a working folder whose branch is gone is never removed: clean it up (for example at session start, or in `close`), keeping anything with an unplaced backlog item;
  - the merged task branch stays after `close`: when it is merged, `close` switches to `main` (or the branch it was cut from) and deletes it, or at least says how;
  - `close` doesn't check that the branch is committed and merged, so the order commit, push, close, cleanup is left to the human: `close` refuses, or warns, while the branch has uncommitted or unmerged work.
- **Done: Archive instead of `close` in an app worktree** (decided 2026-12-15: only a linked worktree directly under `.claude/worktrees/`; the script prints the hint, in `--if-finished`'s not-closed output and in the branch advice after a close; the walk proposes archiving only once nothing is uncommitted, the same rule as `close`, with the app's own warning as a second net): in the Claude Code desktop app, a session works in its own git worktree (under `.claude/worktrees/`), and the working folder lives inside it, so archiving the session removes the worktree and the working folder with it, as `close` would. When `/finish` runs in such a worktree, its last step should propose archiving the session instead of running `close`. Steps 1–3 stay required first (check green, every backlog item tagged, no question pending, status done): archiving runs none of `close`'s checks, so an unplaced backlog item would be lost silently. It still says how to delete the merged branch from the main checkout, since archiving keeps it (`branch_advice` and `linked_worktree` in `intent.py` already detect the worktree). To decide in its intent:
  - only app-managed worktrees (under `.claude/worktrees/`) or any linked worktree; one made by hand isn't removed by archiving;
  - whether `close` also prints the archive hint, or only `/finish`;
  - what to say when the worktree has uncommitted work, which the app may keep or discard on archive (check its behaviour first).
- **Done: Bump the plugin version on each release** (decided 2026-12-15): Claude Code updates an installed plugin only when `version` in `plugin.json` changes, and a new install takes whatever `main` holds under the current version. So day-to-day work goes to `dev` and `main` becomes the release branch. PRs into `dev` are squash-merged under a Conventional Commits title, which CI checks. release-please keeps a release PR against `dev` that raises the version and lists the notes; merging it tags `vX.Y.Z`, creates the GitHub release, and the workflow fast-forwards `main`. CI fails any change reaching `main` without a version bump. `0.1.1` is the last release made by hand. See CONTRIBUTING.md's Releases section.
- **Release lifecycle setup on GitHub** (the maintainer, once; see CONTRIBUTING.md):
  - create `dev` from `main`, keep `main` the default branch, retarget open PRs to `dev`;
  - allow squash merging only, with "Pull request title" as the default squash commit message;
  - let Actions push to `main`, and allow Actions to create and approve pull requests;
  - add a `RELEASE_TOKEN` secret (contents, pull requests and workflows write), so CI runs on release PRs and a release that changes a workflow can move `main`;
  - release `0.1.1` by hand: tag `v0.1.1` and publish its notes.
- **Release lifecycle and the public repository:** publishing from a single fresh commit rewrites history. The `vX.Y.Z` tags and `bootstrap-sha` in `release-please-config.json` would then name commits that don't exist on the public repository. Before going public:
  - point `bootstrap-sha` at the fresh commit;
  - tag that commit with the current version, so release-please finds the last release;
  - create `dev` from it.
- **Check the release workflow on its first real run:** the first release PR (its title, the `plugin.json` bump, no `CHANGELOG.md` or `version.txt` created), and the fast-forward of `main`.
- **Follow-ups from `/lodestar:close`:**
  - run the inline call in `${CLAUDE_PROJECT_DIR}` (it is substituted in command text) instead of the session shell's current folder, which moves when Claude runs `cd`. For example, a `--dir` option, with a test;
  - Lodestar's own repository links `.claude/commands` to the plugin's commands, but a project command gets no `${CLAUDE_PLUGIN_ROOT}`, so a plain `/close` there aborts. Drop the link, or give the repository its own command file. More pressing since the repository's settings turn the installed plugin off: `/lodestar:close` now exists there only in a `claude --plugin-dir .` session;
  - confirm in an interactive session and in the desktop app what the `claude -p` probe showed: the inline line runs without a prompt, and a bare `/intent` doesn't reach the plugin command;
  - a `PreSkillShellCommand` hook could log the inline call in `.hooks.log`, so a close shows in the task's log.
- **Requirements only a manual or paid run can check (behaviour flow), open question:** the behaviour flow needs a mapped test file for every behaviour, so a requirement like "the real-Claude evals pass" has no place in `## Behaviours`. Today it goes in a separate section of `INTENT.md` that only the `intent-evaluator` agent checks. Decide whether the flow should accept such a requirement, and if so how `check` verifies it (evidence the evaluator must cite, a human sign-off, or a recorded report) without becoming a way around writing tests.
- **Plugin icon** for the marketplace listing (`claude plugin validate` suggests one): use the logo (`docs/assets/logo-on-light.svg`, `logo-on-dark.svg`) if the plugin manifest supports an icon, and as the favicon of any future site.
- **GitHub social preview image** (the card shown when the repository link is shared), built from the logo; set by hand in the repository settings, alongside making the repository public.
- **Wordmark lockup:** the logo next to "lodestar" set in an open-licence font (or drawn as paths), in light and dark versions, for placements wider than the README.
- **Link straight to each limitation:** give each item of `docs/limitations.md` its own heading, so `docs/guide.md` links to "Slow `verify` commands" and "Side sessions" directly instead of the top of the page.
- **Hardening from the 0.1.0 review:**
  - done: run-once markers count only when dated at most 5 s ahead and owned by the current user (later ones are cleaned up; another user's markers folder turns deduplication off);
  - done: `plugin_copy` reads managed settings (`managed-settings.json`, then `managed-settings.d/*.json`). `--settings`, MDM profiles and server-managed settings can't be read: documented in Known limitations (decided 2026-12-15);
  - done: `claude --plugin-dir .` with the installed plugin still enabled: the copy Claude Code runs as the plugin (`CLAUDE_PLUGIN_ROOT`) never steps aside, so a hook runs twice at worst, never zero times.
- **Found after the 0.1.0 review:**
  - done: merging a task's branch into a branch whose task is still open keeps the merged protected tests "changed without approval", and the message now says a merge brought them in, how to re-approve, and to close the target branch's task before merging (also in Known limitations);
  - done: the ask reason for a protected file changed outside an approved edit starts with `Intent mode:`.
- **Found while hardening the hooks** (safe: nothing is let through):
  - the shell guard's `close` pattern misses interpreter flags and variables: `python3 -X utf8 intent-mode/intent.py close`, `python3 -I ".../intent.py" close` and `$PY intent-mode/intent.py close` aren't refused (the guard is documented as best effort). Allow options between the interpreter and the script, with a test;
  - the merge hint can name the wrong cause: a protected test changed through the shell and committed, then an unrelated `git pull`, is reported as "brought in by a merge". Sharper: also require the file to differ between the merge's parents;
  - `managed-settings.d/*.json` also matches dot-files, and whether Claude Code reads those isn't documented: skip names starting with `.` once known;
  - done: the merge check's `git log -g` now runs at most once per hook call, cached with the other `git` answers of that call (the tree listing, the common git dir) and dropped once verify commands have run;
  - done: in a worktree of Lodestar's own repository every hook ran twice: once from the installed plugin, once from the main checkout's copy that `$CLAUDE_PROJECT_DIR` points to in a desktop-app worktree, which didn't count as the repository's own copy there and so never stepped aside (each Stop ran a full check in both). The repository's `.claude/settings.json` now turns the installed plugin off (`enabledPlugins`), and from a linked worktree the main checkout's copy counts as the repository's own, so it steps aside whenever the plugin is re-enabled;
  - `claude --plugin-dir .` in a desktop-app worktree pairs two different copies of the kit: the worktree's (run as the plugin) and the main checkout's (run by the settings through `$CLAUDE_PROJECT_DIR`). Whichever gets the event first answers, so a branch's kit changes aren't reliably what runs. Let the copy that runs as the plugin win, or have the settings' copy step aside when `CLAUDE_PLUGIN_ROOT` names another checkout of the same repository;
  - a reused Stop check can show a stale merge hint: the Stop hook's fingerprint covers file contents and the working tree but not HEAD's reflog, which the "brought in by a merge" hint reads. It never turns a failure into a pass (the hint only adds to problems found from protected-file contents, which the fingerprint covers).

### Kept from the behaviour-first flow (PR #9, 2026-12-20)

Next task (its brief):
- done: **SessionStart output over Claude Code's 10,000-character cap** (every hook string now fits `CONTEXT_BUDGET`, 9,000 characters; METHOD.md has a printed core and the rest is read on demand): above it, Claude Code saves hook output to a file and passes only a ~2,000-character preview. METHOD.md grew to 12.3 KB (8.3 KB before), a session start with an intent in force printed 42 KB, and a compact restart printed 33.3 KB that Claude Code cut to a preview. Measure what goes in (method, task state, intent excerpts) in both flows, keep a short core always printed and move details to files read on demand (by the script's real path) or a skill, and test that the output stays under 10,000 characters for a large intent in both flows.
- **The base branch should be the one the PR targets** (kept from the SessionStart cap fix, 2026-12-21): `check` compares the branch with origin's default branch, so in a repository whose PRs target another branch (Lodestar's own `dev`) every commit that branch has over the default one counts as changed here, and its test files must be mapped and reviewed. Take the base from the branch's upstream or a setting. Workaround in a clone: `git remote set-head origin dev` (undo: `git remote set-head origin -a`).
- **This repository's own `.claude/settings.json`** (the dev copy of the hooks) lacks the new `Agent|Task` PreToolUse matcher and the `SubagentStart` and `Notification` hooks that `hooks/hooks.json` now has. Changing it needs the maintainer's approval.

Then:
- **Remove the criteria flow once the metrics support it.** The research asked first for an enlarged E3 and planted weak suites judged per file; the maintainer chose to decide from the local metrics instead.
- **Harness work in `evals/behaviour_research.py`:** an enlarged E3 (several harder tasks) with cost by median as well as mean; planted weak suites judged file by file; a live mode for the Haiku-then-escalate review (offline from the E1 report: 89.6% recall on the synthetic corpus against the majority's 92.7%, 92.3% on the Lodestar corpus, false alarms at most the majority's 1.7% and 2.8%); per-test, per-model verdicts kept in committed reports so later designs can be computed offline.
- **Superpowers interoperability:** accept a Superpowers design doc as the intent. Pairing brainstorming and writing-plans with Lodestar showed overlaps to settle: two first steps (Lodestar's rules 11 and 15 against brainstorming's first message and approaches step), two places for the spec (a committed `docs/superpowers/specs/` file against the uncommitted working folder), two approvals of record (a conversational "approved" against the edit-tool prompt), two reviews of the draft (builder check and Example Mapping could be one agent), two session-start instructions both claiming the first move, writing-plans' plan folder and its execution handoff (Lodestar's rule 6 already picks intent-implementer per group) and its plan header naming a spec path that doesn't exist here.
- **Agents other than Claude Code.**
- **Mutation testing beyond Python,** or through a user-supplied mutation tool.
- **Replay bundles:** at each review, snapshot what the reviewers saw (behaviours, test file, code under test, mutation report) and each model's verdict; `intent.py insights --bundle` packs them with repository-relative paths; `evals/replay.py` reruns reviewers, mutation or Example Mapping on them (dry run free, paid runs only with the maintainer's OK). Trigger: the metrics show reviewers disagreeing often, or the reviewer prompt or models are about to change. Bundles copy users' code, so sharing one stays the user's decision; measuring real recall still needs planted bugs on top.
- **Memoise per hook call** `Ctx.flow()` (it re-reads `INTENT.md` several times; must stay correct with `folder_ctx` copies) and `base_branch` (`check_key` and the test guard each ask git).
- **Warn or fail on a broken mutation baseline:** today a critical file's report with a broken baseline is only a note, and its reviews still count.
- **Status line path that survives plugin updates:** the documented `statusLine` path includes the plugin version, so it breaks at each update.
- **Confirm the held Stop's one-line message in a real session** (CLI and desktop app): the hooks docs say JSON is still honoured on exit 2, but it hasn't been seen on screen yet. The block doesn't depend on it.
- **Done: Wrong file named when a behaviour-flow `INTENT.md` is deleted:** the Stop message said `criteria.json` is missing or invalid. The session stayed held; only the explanation was wrong. Done 2026-12-21: the Stop reason names `INTENT.md` when the approval record shows no `criteria.json` was approved.
- **Test guard base:** it compares with origin's default branch (`main`), not the branch a PR targets (`dev` here), so a task cut from `dev` over-counts `dev`'s test changes. Let the base be configured, or infer it from the branch's upstream.
- **Shell guard false positive:** a read-only command whose text merely mentions `INTENT.md` (a heredoc script, a `gh pr create` body) and contains write-like words is denied as a write to the source of truth, because `WRITE_CMD` matches anywhere in the command, heredoc bodies included. Hit several times on 2026-12-20.
- **Drafting in a doc (rule 15):** the doc's own assistant answered comments on the draft without the session knowing; the session found them only on its next read and had to check their claims about Claude Code's hook fields.

## Later, worth it

- **Per-command timing in the hook log:** `.hooks.log` only shows the whole check's time (`check ran in 1221.5 s`), so a slow Stop doesn't say which `verify` command cost it; the CLI `check` progress already prints each command's time. Log each command's time (and reuse) at a Stop, with a test. Small.
- **Pin what `auto` mode records for an approval prompt:** a protected-test edit or a merge-window approval is recorded once the edit went through (PostToolUse), on the assumption that you saw the prompt. No test checks what happens in `auto` mode when the classifier resolves an `ask` without showing it: check it in a real session, then pin it.
- **`/lodestar:close` reruns every check in Lodestar's own repository:** the check result is reused only by the same copy of the kit, since its source is part of the cache key. `commands/close.md` step 1 says to use `intent-mode/intent.py` when it exists at the repository root, so the final `check` runs the repository's copy, while `close` runs the installed plugin's copy, a different file. Users' repositories have only the plugin copy, so the time is lost only here. Run the final `check` with the same script `close` runs, `${CLAUDE_PLUGIN_ROOT}/intent-mode/intent.py`, with a test. Small.
- **A timeout per test class in `tests/run.py`:** a test that hangs, rather than crashes, hangs the whole parallel run. Count a class that runs past a limit as an error, with a test. `intent.py check` already caps each `verify` command at `INTENT_TEST_TIMEOUT`, so the done check can't hang forever. Small.
- **Decision log + Surprises** (from OpenAI's ExecPlans): `INTENT.md` already has Decisions; add a "Surprises" list to `PROGRESS.md` as the audit trail of what turned out differently than planned. Small.
- **Ideas from community plugins** (state of the art §5.3), each to be approved first:
  - an append-only approval ledger with a reason, and trust for `verify` commands kept outside the repository, so a cloned repository can't run its own commands unasked (charter-intent);
  - a scope gate per criteria group on large tasks (KEEL);
  - evaluator failures turned into permanent checks against a fixed list of failure modes (Rishi4792/compass);
  - explicit "proceed / add context / cancel" replies when a gate blocks (Onlooker compass).

- **Rare races from the 0.1.0 review** (safe: nothing is let through):
  - `.asked-before` is one file per working folder: two sessions writing `needs-human` at the same moment can lose a snapshot, and that question then hands back every session. Make it per session;
  - a first copy that was killed and never reaped looks alive, so its duplicate waits until the hook times out.

- **Run the real Claude Code CLI in CI** (descoped while fixing the CI matrix):
  - free, on every push: install the CLI and run `claude plugin validate .` (it checks the manifests, not behaviour);
  - real sessions, started by hand only (`workflow_dispatch`): one or two cheap `evals/run.py` scenarios (say `no_code_before_intent`, `early_stop`) with a pinned `--model` and `--budget`;
  - keep the API key safe: fork PRs get no secrets under `pull_request`, so never use `pull_request_target` or `workflow_run` with PR code; put the key in a GitHub Environment that needs the maintainer's approval and is limited to `main`; read-only `permissions`; a dedicated key with a spend limit;
  - Anthropic's `claude plugin eval` fits poorly for now: no grader for a hook firing or blocking, and it doesn't load the project's `.claude/`.

## Not now

- **Quick / Bugfix / Feature intent variants** (from Kiro): the S/M/L task size already right-sizes the intent.
- **Portable hooks** for other harnesses that accept Claude Code-style hook JSON (Copilot CLI, Factory, OpenHands): only if the harness changes.
