# Contributing to Lodestar

Thanks for helping. Lodestar is small on purpose: python3 (3.9 or later) and git, no other dependency.

## Develop

```bash
git clone <repo-url> && cd lodestar
python3 tests/run.py       # the full suite, test classes in parallel (-j N to set the workers, --failfast to stop at the first failure)
claude --plugin-dir .      # try your changes in a real session without installing anything
```

Python 3.9 is the oldest supported version, and CI runs the suite on it. To catch newer syntax before you open a PR, run the tests with a 3.9 interpreter (on a Mac with Xcode: `xcrun python3 tests/run.py`).

The repository works on itself: its `.claude/settings.json` runs the repository's own copy of the hooks, so a session started here is held to its own intent. It also sets `"enabledPlugins": {"lodestar@lodestar": false}`: project settings override your user settings, so the installed plugin is off in this repository and each hook runs once, from the repository's copy.

- **Which copy runs.** The hooks run `"$CLAUDE_PROJECT_DIR/intent-mode/intent.py"`. In the main checkout, that is the checked-out branch's copy. In a desktop-app worktree (under `.claude/worktrees/`), `$CLAUDE_PROJECT_DIR` is the main checkout, so the hooks run the main checkout's branch of the kit (usually `dev`), not the worktree's changes.
- **Trying one branch's changes.** Start `claude --plugin-dir .` from that branch's checkout: for that session its copy runs as the plugin (`lodestar@inline`), the repository's settings run their copy too, and the second replays the first's answer, so each hook still runs once (see "Hooks run once" in [docs/limitations.md](docs/limitations.md)). In the main checkout, or in a worktree where you start `claude` yourself, both are the same file; in a desktop-app worktree they aren't, and whichever copy gets the event first answers.
- **Re-enabling the installed plugin** (`"enabledPlugins": {"lodestar@lodestar": true}` in `.claude/settings.local.json`) makes the repository's copy step aside, in the main checkout and in worktrees alike, and the plugin runs the hooks. Put that file in the main checkout: Claude Code reads it there for every worktree too, and it wins over a worktree's own. A worktree's own file counts only in a session you start there from a terminal; in a desktop-app worktree it changes nothing (see "The plugin can be turned off" in [docs/limitations.md](docs/limitations.md)).
- **Closing a task.** With the installed plugin off, `/lodestar:close` exists only in a `claude --plugin-dir .` session (a plain `/close` aborts: a project command gets no `${CLAUDE_PLUGIN_ROOT}`). Otherwise run `python3 intent-mode/intent.py close` yourself in a terminal.

## Validating Lodestar

```bash
python3 tests/run.py                # every tests/test_*.py, in parallel; no model involved
claude plugin validate .            # plugin and marketplace manifests
python3 evals/run.py --list         # real-Claude scenarios
python3 evals/run.py --dry-run      # checks the plugin and builds the repos, calls no model
python3 evals/run.py                # costs tokens; report in evals/results/
python3 evals/missed_defects.py --side old=<another checkout> --side new=.   # what the test reviews of two versions let through (costs tokens)
python3 evals/speckit_compare.py --kit-report evals/results/<stamp>.json   # same prompts with GitHub Spec Kit (costs tokens, needs uv)
```

- The evals play each scenario with `claude -p` in a throwaway repository, with the plugin loaded from this repository as is (`--plugin-dir`) and your user-level settings left out (`--setting-sources project,local`), so your `~/.claude` is not modified. Your user `CLAUDE.md` may still be loaded.
- Each scenario's outcome is checked from the repository state and Lodestar's hook log. Reports replace your home folder with `~` and machine temp folders with `$TMPDIR/`.

## Rules

- **Every behaviour has a test.** Hooks are tested by feeding them the JSON Claude Code would send, in throwaway git repositories (`tests/test_intent.py` has the helpers). A bug fix starts with a failing test.
- **The kit must never block a session because of its own bug.** Hooks catch their own errors and let the session go on.
- **No promise the code doesn't keep.** If the README or the docs say it, a test or a documented limitation ([docs/limitations.md](docs/limitations.md)) backs it.
- **Evals cost tokens.** `python3 evals/run.py --dry-run` is free; a real run (`python3 evals/run.py`) plays the scenarios with Claude Code. Reports in `evals/results/` must not contain personal data: the runner replaces your home folder with `~` and machine temp folders with `$TMPDIR/`.
- **Real-Claude evals measure every change to what Claude reads from the kit:** METHOD.md, the hook messages, the commands, the agents and the skills. Unit tests check what the hooks print, not what Claude then does. Run `python3 evals/run.py` at least twice on your branch and twice on its base branch, and compare the reports scenario by scenario. Fix any regression, or explain it and agree it with the maintainer, and put the comparison in the PR description.
- Keep the plugin manifest valid: `claude plugin validate .`.
- **Bugs, features and ideas are GitHub issues.** Ideas nobody asked for go to `BACKLOG.md` during a task, never into the code. At closing, a kept backlog item becomes a GitHub issue on this repository (bugs and features alike), opened only with the maintainer's OK. [ROADMAP.md](ROADMAP.md) only gives the direction and links to the issue lists.

## Publishing hygiene

Lodestar is public: anything committed is published, history included. Coding agents get the same rules from `AGENTS.md` (and `CLAUDE.md`, which imports it).

- **No personal data in anything committed:** code, docs, tests, fixtures, eval reports, commit messages, file names.
  - Names of people appear only in the credits (`NOTICE`, the README's License section, the plugin manifests' `author`/`owner`), plus the repository's own GitHub path, `Julio-Guerra/lodestar`, and its website, `julio-guerra.github.io/lodestar`, wherever they are named; elsewhere write "the maintainer" or "a contributor".
  - No email addresses (use `example.com`), absolute home paths (write `~`), machine-specific temp paths (write `$TMPDIR`), usernames, hostnames, IP addresses, tokens or keys.
  - Eval reports are written through `scrub()` in `evals/run.py`.
  - Author your commits with your GitHub noreply address, not a personal email.
- **Everything in English:** code, comments, docs, test names and data, commit messages, reports.
- `tests.test_lodestar.TestOpenSource` fails on home paths, machine temp paths, email addresses other than `example.com` ones and `noreply@anthropic.com`, and the maintainer's name outside the credits; review your diff for what it can't catch, such as anyone else's name or text in another language.

## Pull requests

Branch from `dev` and open your PR against `dev`: day-to-day work goes there, and `main` only receives releases. `main` stays the default branch, because `/plugin marketplace add` installs from it, so GitHub proposes `main` as a new PR's base: pick `dev` instead, or use `gh pr create --base dev`. A PR opened against `main` by mistake can be retargeted with Edit next to its title. CI runs on pull requests and on pushes to `main` and `dev`, so open a PR (a draft is fine) to have your branch tested. The macOS tests run on pull requests only: when GitHub has no macOS machine free, it cancels the job and marks the whole run as failed, and a push to `main` or `dev` mostly repeats what its pull request already tested. Both Python versions run one after the other on one macOS machine: such machines are scarce, so a PR asks for one instead of two, and a failure with one version doesn't stop the other. Fill in the PR template (`.github/pull_request_template.md`): a short part for reviewers (TL;DR with outcome, risk, review focus and what you checked yourself, then why, what and how), and a collapsed "Agent handover" block that gives a coding agent what it needs to pick the PR up. Write or vet the TL;DR yourself, even when an agent drafted the rest. Update the README and the docs in `docs/` when user-visible behaviour changes.

PRs are squash-merged, so the PR title becomes the commit on `dev`, and release-please reads it to choose the next version. The title needs a Conventional Commits prefix, `type(optional-scope)!: description`, which CI checks (`.github/scripts/check_pr_title.py`); commits inside your branch are free-form. The title check runs in its own workflow, `.github/workflows/pr-title.yml`, which reruns when a PR is edited, while `test.yml` doesn't run on edits: editing a PR never reruns the tests, and never leaves the commit with a later `test` run that skipped them, which the `dev` ruleset would count instead of the full one and refuse the merge.

| Prefix | Release |
|---|---|
| `fix:`, `perf:`, `revert:` | patch (`0.1.1` → `0.1.2`) |
| `feat:` | minor (`0.1.1` → `0.2.0`) |
| `!` after the type (`feat!:`) | breaking: minor before 1.0, then major. Put it in the title: only the title survives the squash merge |
| `docs:`, `test:`, `ci:`, `refactor:`, `build:`, `chore:` | none on its own: it waits for the next release |

There is no changelog file (it conflicted on every merge): the PR title and description say what changed and why, and the release notes are built from the titles and from the **Outcome** line of each description's TL;DR. Write that line for users: it is published as is.

## Website

The site the README links to lives on its own branch, `gh-pages`, apart from `dev` and `main`, so installing the plugin doesn't copy it. GitHub Pages publishes that branch's `docs/` folder: what reaches the branch is online about a minute later, without waiting for a release.

- Branch from `gh-pages` and open your PR against it (`gh pr create --base gh-pages`). It shares no history with `dev` and `main`: never merge one into the other.
- Describe released features only: a visitor installs from `main`.
- The publishing hygiene above applies there too, but no test checks it on that branch: review your diff for it. The README on that branch says how to preview, build and test the site, and its `AGENTS.md` what to know before changing the page.

## Releases

`main` is the release branch: the marketplace's plugin source is `./`, so everything on `main` reaches users. Claude Code files an installed plugin under `version` in `.claude-plugin/plugin.json`, so a change that keeps it never reaches installed users (`claude plugin update` answers "already at the latest version"), while new installs would get it under the old version. Every change that reaches `main` therefore raises the version: CI fails a push or PR to `main` that doesn't (`.github/scripts/check_version_bump.py`).

How a release happens (`.github/workflows/release.yml`):

1. On every push to `dev`, release-please keeps a release PR open against `dev`. It raises `version` in `.claude-plugin/plugin.json` and `.release-please-manifest.json` according to the PR titles since the last release, and its description is the release notes. The workflow then rewrites that description (`.github/scripts/enrich_release_notes.py`): under each PR's title it adds the PR's **Outcome**, with breaking changes first and the update commands last. A PR without an Outcome, or with one that starts with "n/a", keeps its title alone, and if the script fails, release-please's plain notes stay and the release isn't blocked. The release PR is refreshed on every push to `dev`, even one that leaves the notes unchanged (a `test:` or `ci:` PR), so its branch and CI always match what would ship (`always-update` in `release-please-config.json`).
2. When you decide to stop adding to the release, review the notes and merge the release PR, once the `release` workflow has finished on the last push: merged earlier, it can publish the plain notes. To correct a note, edit the **Outcome** of the original PR, even merged, then re-run the last `release` workflow run (or wait for the next push to `dev`). An edit made in the release PR itself is lost at the next push to `dev`.
3. release-please tags that commit `vX.Y.Z` and creates the GitHub release with that description as its notes; add an introduction there by hand if you want one. The workflow then checks the version went up and fast-forwards `main` to it, never forcing: if `main` has diverged from `dev`, the job fails and you fix `main` by hand.

To try `dev` before a release, run it from a clone with `claude --plugin-dir .`: no install and no version bump needed.

One-time setup on GitHub (the maintainer):

- Create `dev` from `main`, and keep `main` the default branch: `/plugin marketplace add` clones the default branch.
- Allow squash merging only, and set the default squash commit message to "Pull request title": otherwise a one-commit PR lands under its commit's message instead of its checked title, and release-please may skip it.
- In Settings → Actions → General, turn on "Allow GitHub Actions to create and approve pull requests": release-please can't open its release PR otherwise. `release.yml` declares its own permissions, so the default workflow permissions can stay read-only. Let the release workflow push to `main` (no protection rule that blocks it).
- In Settings → Pages, deploy from the `gh-pages` branch, `/docs` folder.
- Add a `RELEASE_TOKEN` secret: a fine-grained token on this repository with contents, pull requests and workflows write. Without it, the workflow falls back to the default token, with two limits:
  - a PR opened with the default token triggers no workflow, so CI doesn't run on release PRs;
  - GitHub refuses a default-token push that brings changes to `.github/workflows/`, so a release that changes a workflow fails to move `main`. The release is still tagged: move `main` yourself with `git push origin vX.Y.Z:main`.
- `release-please-config.json` sets `bootstrap-sha` to the last commit before release-please, so it never reads the earlier history, whose commits have no prefixes.

The first release, `0.1.1`, is made by hand, because its commits have no prefixes: squash-merge the release-lifecycle PR into `dev` with a `ci:` title (so release-please opens no release PR), fast-forward `main` to it, tag it `v0.1.1` and publish the GitHub release with notes written by hand. From then on, release-please finds `v0.1.1` as the last release.
