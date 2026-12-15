# Contributing to Lodestar

Thanks for helping. Lodestar is small on purpose: python3 (3.9 or later) and git, no other dependency.

## Develop

```bash
git clone <repo-url> && cd lodestar
python3 -m unittest -q tests.test_intent tests.test_scenarios tests.test_edge_cases \
  tests.test_quality tests.test_specs tests.test_lodestar tests.test_closing
claude --plugin-dir .      # try your changes in a real session without installing anything
```

The repository works on itself: its `.claude/settings.json` runs the repository's own copy of the hooks, so a session started here is held to its own intent. When the Lodestar plugin is also installed and enabled, the repository's copy steps aside and the plugin runs the hooks. With `claude --plugin-dir .`, the local copy replaces the installed plugin for that session and runs the hooks; when the installed plugin is disabled, the repository's settings run the same file too, and the second replays the first's answer, so each hook runs once (see "Hooks run once" in [docs/limitations.md](docs/limitations.md)).

## Validating Lodestar

```bash
python3 -m unittest tests.test_intent tests.test_scenarios tests.test_edge_cases tests.test_quality tests.test_specs tests.test_lodestar tests.test_closing   # no model involved
claude plugin validate .            # plugin and marketplace manifests
python3 evals/run.py --list         # real-Claude scenarios
python3 evals/run.py --dry-run      # checks the plugin and builds the repos, calls no model
python3 evals/run.py                # costs tokens; report in evals/results/
python3 evals/speckit_compare.py --kit-report evals/results/<stamp>.json   # same prompts with GitHub Spec Kit (costs tokens, needs uv)
```

- The evals play each scenario with `claude -p` in a throwaway repository, with the plugin loaded from this repository as is (`--plugin-dir`) and your user-level settings left out (`--setting-sources project,local`), so your `~/.claude` is not modified. Your user `CLAUDE.md` may still be loaded.
- Each scenario's outcome is checked from the repository state and Lodestar's hook log. Reports replace your home folder with `~` and machine temp folders with `$TMPDIR/`.

## Rules

- **Every behaviour has a test.** Hooks are tested by feeding them the JSON Claude Code would send, in throwaway git repositories (`tests/test_intent.py` has the helpers). A bug fix starts with a failing test.
- **The kit must never block a session because of its own bug.** Hooks catch their own errors and let the session go on.
- **No promise the code doesn't keep.** If the README or the docs say it, a test or a documented limitation ([docs/limitations.md](docs/limitations.md)) backs it.
- **Evals cost tokens.** `python3 evals/run.py --dry-run` is free; a real run (`python3 evals/run.py`) plays the scenarios with Claude Code. Reports in `evals/results/` must not contain personal data: the runner replaces your home folder with `~` and machine temp folders with `$TMPDIR/`.
- Keep the plugin manifest valid: `claude plugin validate .`.

## Publishing hygiene

Lodestar is public: anything committed is published, history included. Coding agents get the same rules from `AGENTS.md` (and `CLAUDE.md`, which imports it).

- **No personal data in anything committed:** code, docs, tests, fixtures, eval reports, commit messages, file names.
  - Names of people appear only in the credits (`NOTICE`, the README's License section, the plugin manifests' `author`/`owner`), plus the repository's own GitHub path, `Julio-Guerra/lodestar`, wherever the repository is named; elsewhere write "the maintainer" or "a contributor".
  - No email addresses (use `example.com`), absolute home paths (write `~`), machine-specific temp paths (write `$TMPDIR`), usernames, hostnames, IP addresses, tokens or keys.
  - Eval reports are written through `scrub()` in `evals/run.py`.
  - Author your commits with your GitHub noreply address, not a personal email.
- **Everything in English:** code, comments, docs, test names and data, commit messages, reports.
- `tests.test_lodestar.TestOpenSource` fails on home paths, machine temp paths, email addresses other than `example.com` ones and `noreply@anthropic.com`, and the maintainer's name outside the credits; review your diff for what it can't catch, such as anyone else's name or text in another language.

## Pull requests

Describe the behaviour change and how it is tested, and update the README and the docs in `docs/` when user-visible behaviour changes. There is no changelog file to update (it conflicted on every merge): the commit message and the PR description say what changed and why, and the maintainer writes each release's notes on GitHub.

## Releases

Bump `version` in `.claude-plugin/plugin.json` with each release pushed to `main` (for example from `0.1.0` to `0.1.1`). Claude Code files an installed plugin under that version, so a push that keeps it isn't picked up by `/plugin marketplace update` plus a plugin update, which answers "already at the latest version": only a reinstall would get the new code.
