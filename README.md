# Lodestar

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-on-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/logo-on-light.svg">
  <img src="docs/assets/logo-on-light.svg" alt="Lodestar" width="120" align="right">
</picture>

**You point the way. Claude stays on course.**

[See it in action on the website][site]: one night with Lodestar, then a short example session you can play.

Review what Claude is about to build the way you'd review a colleague's doc: accept a suggestion, reject another, answer a question in the margin. The plan includes behaviour-driven (BDD) scenarios: each line reads Given, When, Then, and tests must prove every one before Claude can call it done. Lodestar then holds every Claude Code session to the version you approved.

<img src="docs/assets/doc-review.svg" alt="Illustration: an intent open as a doc. Claude suggests 60 instead of 100 in a behaviour, with Accept and Reject buttons, and asks a question in the margin, which you answer.">

Long Claude Code sessions drift. You ask for one thing, a few hours (or days) later the work has quietly become something else, and "is it done and tested?" too often gets a confident yes that turns out to be a no.

Lodestar is a Claude Code plugin that makes the task explicit and "done" checkable:

- **No code before you approve a short written intent** for the task: behaviours written as Given/When/Then, in one approval.
- **No silent change of plan:** when you change your mind, the intent is updated first, with your approval.
- **No "done" on Claude's word:** it can't finish until every check passes, every behaviour is covered by tests that two reviewer agents accepted, *and* an independent evaluator agent says PASS for the current code. When it's stuck, it stops and asks you instead of looping.
- **Review it like a doc.** With a docs tool such as Claude Docs, medium and large intents and their changes come to you as suggestions and comments. Without one, the same intent is a Markdown file. Either way, one approval prompt has the last word.

## What it looks like

An illustrative session (abridged):

```text
you     Add rate limiting to the public API.

claude  A few questions first (1/3): should limits be per API key or per IP?
        Why it matters: it changes the storage and the tests. Recommended: per key.
you     Per key.
        ...
claude  Example Mapping found 3 open points. (asks them, you pick the answers)
claude  Here is the intent: 4 behaviours and the checks that must pass.
        → one approval prompt opens: you read it and approve

you     Make the limit lower for free keys, and tell people when to retry.
claude  I put 3 suggestions and 1 question in the intent's doc.
you     (accept two, reword one, answer the question)  Done.
        → the approval prompt opens with the agreed text: you approve

claude  (writes the code and the tests, maps each test file to its behaviours,
         runs mutants on the critical code, then the two test reviewers)
        ✗ Stop blocked: tests/test_rate.py rejected by test-reviewer-tests (B3 not asserted).
claude  (strengthens the test, sends it back to that reviewer, runs the independent evaluator)
        ✓ every behaviour covered and accepted, evaluator PASS for the current code.

you     /lodestar:close
        → shows the task's insights, keeps the tests, sorts the backlog;
          /lodestar:close again (or archiving the app session) deletes the working files.
```

### Why it works

- **The rules are enforced by hooks, not by a prompt.** Code edits are refused until the intent is approved; the session can't stop until a script says the task is covered. An edit to the intent, the verdict or Lodestar's own records is asked or refused however the path is spelled. The shell is left free, apart from four plain rules: an intent or a verdict changed there, or a review changed by anyone but its reviewer, is noticed and stops counting, and `intent.py restore` brings the approved intent back. Lodestar keeps agents on the intent; it isn't a sandbox ([limitations](docs/limitations.md)).
- **"Done" is computed.** Every check is a command, every behaviour must be named by a test file, and the reviewers' and the evaluator's verdicts are sealed to the exact files they read.
- **You approve the intent, not every test.** Two reviewer agents on Opus guard the tests, with mutation reports as evidence on critical Python code: one looks for a promise of the intent that is already broken, the other for wrong code that the tests would accept. Both must accept. They keep a list of what they found, so a repeat review checks that list instead of starting again, and after four reviewed versions you get one question instead of more rounds ([guide](docs/guide.md), [limitations](docs/limitations.md)). The test files they must accept are the ones the task changed since its first approval (a snapshot Lodestar takes then), so a branch cut from `dev`, or stacked on another task's branch, never answers for tests it didn't touch; merges and rebases of other branches don't count either ([guide](docs/guide.md)).
- **The intent survives long sessions.** It is re-injected at every start, resume, `/clear` and compaction, so a fresh session picks up where the last one stopped. Hook output stays under Claude Code's 10,000-character cap: a short core of the method, the task's state, then the intent, each file cut with a notice naming it when it doesn't fit. The full method stays in `intent-mode/METHOD.md`, read on demand ([limitations](docs/limitations.md)).
- **It scales with the task.** A small task needs three lines of intent; a large one gets clarifying questions, Example Mapping, a traceability map and delegated sub-agents.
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

Optional extras: a `bell` option rings the terminal bell with Lodestar's desktop notifications (off by default), and a status line shows where the task stands (`behaviours · L · reviews: 4/6 files accepted`). A plugin can't install a status line, so add it to `~/.claude/settings.json` yourself, pointing at the plugin's `intent-mode/statusline.py`:

```json
{"statusLine": {"type": "command", "command": "python3 ~/.claude/plugins/cache/lodestar/lodestar/<version>/intent-mode/statusline.py"}}
```

Used the older copy-based "intent mode" kit? Run `migrate.sh` once: see [migrating](docs/guide.md#migrating-from-the-copy-based-kit).

## Update
The marketplace follows the repository's `main` branch, which holds releases only: each one raises the plugin's version and is tagged `vX.Y.Z`, with release notes on GitHub. Claude Code updates an installed plugin only when that version changes, so you never get half-finished work. To get the latest release:
```
/plugin marketplace update lodestar
```
then `claude plugin update lodestar@lodestar` in a terminal (or update it from the `/plugin` menu), and restart Claude Code or run `/reload-plugins`.

Auto-update is off by default for marketplaces other than Anthropic's. To turn it on, open `/plugin` → Marketplaces, pick `lodestar`, and enable auto-update: Claude Code then picks up new releases in the background.

## How it works

1. **Intent.** For each branch, Claude writes `INTENT.md`: what and why, in prose, with `Flow: behaviours`, the behaviours as Given/When/Then and the commands that must pass. For a medium or large task, an `example-mapper` agent first looks for gaps in the draft and Claude asks you its questions. You approve once, in a prompt that also flags vague words and placeholders and says whether Example Mapping ran.
2. **Guarded work.** Until the intent is approved, code edits are refused. Any new requirement goes into the intent first, through another approval. Ideas nobody asked for go to a backlog, not into the code.
3. **Reviewed tests.** Claude writes the tests and maps each test file to the behaviours it covers (`test-map.json`); every test file changed on the branch must be mapped. Before a review of critical Python code, `intent.py mutants` records which code changes the tests miss. Two test reviewers, both on Opus, judge each whole file at the same time, one on the promises of the intent and one on the strength of the tests. Both must accept it. After a fix, the one that rejected checks its own list of points and what changed; remarks that block nothing go to `review-notes.md`. An accepted file stays accepted until it changes.
4. **Gated finish.** Every time Claude tries to stop, a hook runs the checks, the coverage and the review state, and looks for a fresh PASS from the `intent-evaluator` agent. If something is missing, Claude goes back to work.
5. **Hand-back.** If Claude needs a decision, or keeps failing without progress, it writes a question for you, notifies you on the desktop, and stops, rather than looping or pretending.
6. **Close.** Each backlog idea carries Claude's proposal of where it goes, and you confirm them all in one answer just before the evaluator, so the kept ones land in a `ROADMAP.md` committed with the work and finishing needs no second round of checks or CI (a change limited to `ROADMAP.md` keeps the evaluator's PASS anyway). `/lodestar:close` shows the task's insights and proposes what to keep (tests, a PR description, anything still unsorted). Typed again once the task is marked done, it only deletes the working files; in a Claude Code desktop-app worktree, archiving the session does that too.

**The criteria flow** stays available when you ask for it: `INTENT.md` says `Flow: criteria`, and `criteria.json` lists checkable criteria, each with a `verify` command, plus acceptance tests you approve one by one. Tasks started that way keep it.

**Local metrics.** Both flows record what happened (approvals, restarts, each reviewer's verdicts, mutants, agent tokens) in the working folder, never sent anywhere. `/lodestar:insights` prints a digest you can paste to the maintainer; it helps decide which flow and which reviewers to keep.

To turn it off for one session: `INTENT_MODE=off claude`. Other ways are in the [reference](docs/reference.md#disable).

## Documentation

- [User guide](docs/guide.md): a task from first request to close, in both flows, merges on a branch with no task, specs in your repository, long unattended runs with `/goal`.
- [Reference](docs/reference.md): commands, hooks, settings, files, and the `INTENT.md`, `test-map.json`, review, mutation report, metrics and `criteria.json` formats.
- [Known limitations](docs/limitations.md): what Lodestar does and doesn't guard against, with the reviewers' measured limits.
- [Design and comparison](docs/state-of-the-art.md): why this design, and how it compares with other tools.

## Contributing

Issues and pull requests are welcome. Lodestar is deliberately small: Python standard library and `git`, nothing else. [CONTRIBUTING.md](CONTRIBUTING.md) explains how to run the tests and the evals, and the rules every change follows. To report a security issue, see [SECURITY.md](SECURITY.md).

## License
Apache-2.0 (see [LICENSE](LICENSE) and [NOTICE](NOTICE)). Created by Julio Guerra.

[site]: https://julio-guerra.github.io/lodestar/
