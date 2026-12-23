# Instructions for coding agents

This repository is Lodestar, a Claude Code plugin published as open source: hooks (`hooks/hooks.json`) that run `intent-mode/intent.py` in every session, plus commands, agents and the method (`intent-mode/METHOD.md`). These rules hold in every session, whatever the task. Humans follow the same rules (see CONTRIBUTING.md).

## 1. Publishing hygiene (always)

1. **No personal data in anything committed.** That covers code, comments, docs, tests, fixtures, eval reports, commit messages and file names:
   - names of people only in the approved credits: `NOTICE`, the README's License section, and the `author`/`owner` fields of `.claude-plugin/*.json`; the repository's own GitHub path, `Julio-Guerra/lodestar`, is allowed wherever the repository is named (install commands, links); elsewhere write "the maintainer" or "a contributor";
   - no email addresses (use `example.com` in examples), no absolute home paths (`/Users/<name>/`, `/home/<name>/`; write `~`), no machine-specific temp paths (`/var/folders/...`; write `$TMPDIR`), no usernames, hostnames, IP addresses, tokens or keys;
   - eval reports go through `scrub()` in `evals/run.py`; never commit a report written another way without scrubbing it;
   - commits meant for the public repository are authored with a GitHub noreply address, never a personal email.
2. **Everything in English:** code, identifiers, comments, docs, test names and data, commit messages, eval reports and prompts, even when the conversation is in another language.
3. **Check before you commit.** Run the test suite (it includes `tests.test_lodestar.TestOpenSource`, which fails on home paths, machine temp paths, email addresses other than `example.com` ones and `noreply@anthropic.com`, and the maintainer's name outside the credits) and look over your diff for what it can't catch: anyone else's name, an internal hostname, text in another language.

## 2. Working under Lodestar's own method

- Sessions here are held to the branch's approved intent in `.claude/work/<branch>/` (`INTENT.md`, `criteria.json`): no code before it is approved, and any change of requirement goes into the intent first. Never commit `.claude/work/`.
- Change `INTENT.md`, `criteria.json`, protected tests and `.claude/settings*.json` only with the edit tools, so the human gets an approval prompt; never through the shell. Never run `intent.py approve` or `close`, and never write `eval.md` yourself: only the `intent-evaluator` agent does.
- "Done" is `intent.py check` exiting 0 (criteria verified plus a fresh evaluator PASS), never your opinion. If you need a decision, write the question in `needs-human` and stop.
- Ideas nobody asked for go to `BACKLOG.md`, never into the code. At closing, a kept backlog item becomes a GitHub issue on this repository (bugs and features alike, labelled `bug`, `enhancement`, `documentation` or `question`), opened only with the maintainer's OK; `ROADMAP.md` keeps only the direction, never a list of items.

## 3. Code rules

- **Dependencies:** `python3` (3.9 or later: macOS still ships 3.9, and CI tests it) and `git` only. Standard library only, and no syntax newer than 3.9 (no `match`, no `X | None` annotations): a hook that fails to parse doesn't block, so Lodestar would silently stop enforcing. The plugin code makes no network calls (the eval scripts call Claude Code and may download Spec Kit).
- **Never block a session because of the kit's own bug.** Hooks catch their own exceptions and let the session go on; a crash must never turn into a deny or a blocked Stop.
- **Fail safe on unreadable state:** an unreadable approval record means "not approved", an unreadable `criteria.json` blocks the finish with an explanation, an unreadable `BACKLOG.md` or `needs-human` counts as pending. Never treat what can't be read as permission.
- **Never let a Stop through by accident:** any change to the Stop path, the restart counts, `needs-human` or the run-once guard needs a test showing a held session stays held.
- **Writes stay in the working folder** (`.claude/work/<branch>/` and the one `.git/info/exclude` line) in users' repositories; temporary markers go to the system temp folder. Nothing else is written, except a spec in the repository when the human decides it.
- **No hardcoded install path.** Commands and agents use `${CLAUDE_PLUGIN_ROOT}`; the method text uses the script's real path. The installed plugin never steps aside for anything a repository writes.
- **Portable:** macOS and Linux (CI runs both). Use `pathlib`, quote paths, and keep platform-specific calls (like `fcntl`) behind a fallback that runs the hook normally.
- **Match the existing style:** small functions with a docstring saying why, comments for the non-obvious, the kit's notices prefixed `[Intent mode]` or `[Lodestar]`, and its deny and ask reasons starting with `Intent mode:`.

## 4. Tests, evals and docs

- **Every behaviour change comes with a test**, and a bug fix starts with a failing one. Hooks are tested by feeding them the JSON Claude Code would send, in throwaway git repositories (`tests/test_intent.py` has the helpers). Never weaken an existing test to make it pass.
- Full suite: `python3 tests/run.py` (every `tests/test_*.py`, one test class per worker process, `-j N` to set the workers, `--failfast` to stop at the first failing test, as in the `command` of a `test-map.json`; `python3 -m unittest -v tests.test_x` still runs one module). Tests run in parallel, so each keeps its own temp folders and env. Keep `.github/workflows/test.yml` running all of it, and the manifests valid (`claude plugin validate .`).
- **Real-Claude evals measure every change to what Claude reads from the kit.** That text is METHOD.md, the hook messages (session start, stop, deny and ask reasons, prompts), the commands, the agents and the skills. The unit tests check what the hooks print, not what Claude then does, so they are not enough.
  - Plan the eval run from the start of such a task, as a step of the plan and a done condition of the intent, not as an afterthought.
  - Run `python3 evals/run.py` at least twice on the branch and twice on its base branch (a detached `git worktree` of `origin/dev`), and compare the reports scenario by scenario: one run per side is noise.
  - A regression is fixed, or explained and agreed with the maintainer, before the PR is ready. A scenario that fails on both sides is not this change's regression, but say so.
  - Put the comparison (pass counts per side, the scenarios that differ, cost) in the PR description. The reports stay out of git (`evals/results/` ignores them) unless a doc cites one.
  - Real runs cost tokens (about 3 USD for a full run): ask the maintainer's agreement once, when you plan the run. `python3 evals/run.py --dry-run` is free.
- **No promise the code doesn't keep:** when behaviour changes, update the README and the docs in `docs/` (above all `docs/limitations.md`) in the same change. There is no changelog file: say what changed and why in the commit message (and the PR description); release notes are written on GitHub at release time.

## 5. Git

- Day-to-day work goes to `dev`; `main` is the release branch users install from, moved only by the release workflow. Start each task's branch from `dev` and open its PR against `dev`. `main` stays the default branch (the marketplace installs from it), so GitHub proposes `main` as the base: always pass it explicitly, `gh pr create --base dev`, and retarget to `dev` any PR opened against `main` by mistake.
- PRs into `dev` are squash-merged, so the PR title becomes the commit: give it a Conventional Commits prefix (`fix:`, `feat:`, `docs:`, `test:`, `ci:`, `refactor:`, `chore:`…, `!` for a breaking change). release-please reads it to choose the release bump (`fix:` patch, `feat:` minor); see CONTRIBUTING.md.
- PR descriptions follow `.github/pull_request_template.md`. `gh pr create --body` bypasses the template, so write the body in its structure yourself: the human sections short, and the "Agent handover" block filled with evidence (head SHA, the approved intent and its criteria with `verify` commands, since `.claude/work/` is never committed, decisions, deviations, next action). Leave the TL;DR's **Human check** for the human: never claim a check that no human did.
- Work on a branch per task; commit only when the maintainer says so, and never push, publish or create a remote repository without the maintainer's explicit go-ahead.
- Commit messages in English, imperative mood, saying what changed and why.
- The website lives on its own branch, `gh-pages`, never on `dev` or `main`: installing the plugin would copy it. What reaches `gh-pages` is online about a minute later, so open a PR against it (`gh pr create --base gh-pages`), describe released features only, and never push to it or merge without the maintainer's explicit go-ahead. Section 1 applies there too; that branch's README says how to build and test the site.
