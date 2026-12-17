# Lodestar

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-on-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/logo-on-light.svg">
  <img src="docs/assets/logo-on-light.svg" alt="Lodestar" width="120" align="right">
</picture>

**Keep every Claude Code session on the task you actually approved.**

Long Claude Code sessions drift. You ask for one thing, a few hours (or days) later the work has quietly become something else, and "is it done and tested?" too often gets a confident yes that turns out to be a no.

Lodestar is a Claude Code plugin that makes the task explicit and "done" checkable:

- **No code before you approve a short written intent** for the task, with criteria that can be verified.
- **No silent change of plan:** when you change your mind, the intent is updated first, with your approval.
- **No "done" on Claude's word:** it can't finish until every criterion passes *and* an independent evaluator agent says PASS for the current code. When it's stuck, it stops and asks you instead of looping.

## What it looks like

An illustrative session (abridged):

```text
you     Add rate limiting to the public API.

claude  A few questions first (1/3): should limits be per API key or per IP?
        Why it matters: it changes the storage and the tests. Recommended: per key.
you     Per key.
        ...
claude  Here is the intent and 4 criteria, each with a command that checks it.
        → approval prompt opens: you read it and approve

claude  (writes the code and the tests, then tries to finish)
        ✗ Stop blocked: C3 "returns 429 with Retry-After" fails.
claude  (fixes it, runs the independent evaluator)
        ✓ every criterion verified, evaluator PASS for the current code.

you     /lodestar:close
        → keeps the acceptance tests, sorts the backlog; /lodestar:close again
          (or archiving the app session) deletes the working files.
```

### Why it works

- **The rules are enforced by hooks, not by a prompt.** Code edits are refused until the intent is approved; the session can't stop until a script says the task is covered.
- **"Done" is computed.** Each criterion carries a `verify` command, and the evaluator's verdict is sealed to the exact code it reviewed.
- **The intent survives long sessions.** It is re-injected at every start, resume, `/clear` and compaction, so a fresh session picks up where the last one stopped.
- **It scales with the task.** A small task needs three lines of intent; a large one gets clarifying questions, a traceability map and delegated sub-agents.
- **It stays out of your repository.** The working files live in `.claude/work/<branch>/`, are never committed, and are deleted when you close the task.

How it compares with `/goal`, Spec Kit, ralph-loop and other plugins: [design and comparison](docs/state-of-the-art.md).

## Quick start

You need Claude Code, `python3` 3.9 or later, and `git`. Lodestar works in local sessions (not claude.ai/code cloud sessions).

In Claude Code:

```
/plugin marketplace add Julio-Guerra/lodestar
/plugin install lodestar@lodestar
```

Then open any git repository and ask for a task as usual. Claude will propose an intent before touching code; read it, approve it, and let it work. When it's done, type `/lodestar:close`: once to settle what to keep, once more to close.

Used the older copy-based "intent mode" kit? Run `migrate.sh` once: see [migrating](docs/guide.md#migrating-from-the-copy-based-kit).

## Update
The marketplace follows the repository's `main` branch, which holds releases only: each one raises the plugin's version and is tagged `vX.Y.Z`, with release notes on GitHub. Claude Code updates an installed plugin only when that version changes, so you never get half-finished work. To get the latest release:
```
/plugin marketplace update lodestar
```
then `claude plugin update lodestar@lodestar` in a terminal (or update it from the `/plugin` menu), and restart Claude Code or run `/reload-plugins`.

Auto-update is off by default for marketplaces other than Anthropic's. To turn it on, open `/plugin` → Marketplaces, pick `lodestar`, and enable auto-update: Claude Code then picks up new releases in the background.

## How it works

1. **Intent.** For each branch, Claude writes `INTENT.md` (what and why, in prose) and `criteria.json` (checkable criteria). You approve each in a prompt that also flags vague words and placeholders.
2. **Guarded work.** Until the intent is approved, code edits are refused. Any new requirement goes into the intent first, through another approval. Ideas nobody asked for go to a backlog, not into the code.
3. **Gated finish.** Every time Claude tries to stop, a hook runs the criteria checks and looks for a fresh PASS from the `intent-evaluator` agent. If something is missing, Claude goes back to work.
4. **Hand-back.** If Claude needs a decision, or keeps failing without progress, it writes a question for you and stops, rather than looping or pretending.
5. **Close.** `/lodestar:close` proposes what to keep (acceptance tests, a PR description, where each backlog idea goes). Typed again once the task is marked done, it deletes the working files; in a Claude Code desktop-app worktree, archiving the session does that too.

To turn it off for one session: `INTENT_MODE=off claude`. Other ways are in the [reference](docs/reference.md#disable).

## Documentation

- [User guide](docs/guide.md): a task from first request to close, merges on a branch with no task, specs in your repository, long unattended runs with `/goal`.
- [Reference](docs/reference.md): commands, settings, files, the `criteria.json` format.
- [Known limitations](docs/limitations.md): what Lodestar does and doesn't guard against.
- [Design and comparison](docs/state-of-the-art.md): why this design, and how it compares with other tools.

## Contributing

Issues and pull requests are welcome. Lodestar is deliberately small: Python standard library and `git`, nothing else. [CONTRIBUTING.md](CONTRIBUTING.md) explains how to run the tests and the evals, and the rules every change follows. To report a security issue, see [SECURITY.md](SECURITY.md).

## License
Apache-2.0 (see [LICENSE](LICENSE) and [NOTICE](NOTICE)). Created by Julio Guerra.
