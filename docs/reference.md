# Reference

[README](../README.md) · [User guide](guide.md) · **Reference** · [Limitations](limitations.md) · [Design and comparison](state-of-the-art.md)

## Install

Requirements: Claude Code, `python3` (3.9 or later), `git`. Local sessions only (not claude.ai/code cloud sessions).

In Claude Code:

```
/plugin marketplace add Julio-Guerra/lodestar
/plugin install lodestar@lodestar
```

The plugin is active in every session started in a git repository; outside one it does nothing. In your repositories it only writes `.claude/work/<branch>/` and one line, `.claude/work/`, in `.git/info/exclude`: the working files are never committed.

To try it from a clone without installing: `claude --plugin-dir /path/to/lodestar`.

Coming from the copy-based kit installed with `install.sh`: see [Migrating](guide.md#migrating-from-the-copy-based-kit).

## Commands

In Claude Code (type them with the `lodestar:` prefix: a plain `/intent` isn't promised to work):

| Command | What it does |
|---|---|
| `/lodestar:intent` | shows the intent in force |
| `/lodestar:intent <change>` | updates the intent with the change you describe (approval prompt) |
| `/lodestar:close` | closes the task: deletes the working folder when it is marked done with nothing left to settle; otherwise checks compliance, proposes what to keep, sorts the backlog and marks it done, for the next `/lodestar:close` (or archiving, in a desktop-app worktree) |

In a terminal, with `<script>` = `~/.claude/plugins/cache/lodestar/lodestar/<version>/intent-mode/intent.py` (the session-start text shows the exact path):

| Command | What it does |
|---|---|
| `python3 <script> check` | runs each distinct `verify` command once and checks the verdict; exit 0 = done |
| `python3 <script> status` | shows the branch, the working folder and whether the intent is approved |
| `python3 <script> lint` | quality of the intent; exit 1 on a placeholder |
| `python3 <script> approve` | approves an intent you edited yourself (type `YES`; refused to Claude) |
| `python3 <script> close` | refuses uncommitted work, reruns the whole check, deletes the working folder, then says how to remove the task branch (type `YES`, or `--yes` where nobody can type; refused to Claude through its shell). `--if-finished` (what `/lodestar:close` runs): closes only a task marked done, reuses `check`'s stored result, and exits 0 with "Not closed" and the reason when it doesn't close |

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

## `criteria.json` format

```json
{
  "size": "S",
  "status": "active",
  "criteria": [
    {"id": "C1", "text": "observable, verifiable criterion", "verify": "command that exits 0 when OK"},
    {"id": "C2", "text": "criterion that can't be tested automatically", "verify": "manual"}
  ],
  "protected_tests": ["path/to/acceptance_test.ext"],
  "spec": "specs/001-short-name/spec.md"
}
```

`size` is `S` (small: no clarifying questions, no `trace.md`), `M` or `L` (medium or large: both required). `spec` is only for repositories that keep specs (see the [guide](guide.md#specs-in-the-repository)).
