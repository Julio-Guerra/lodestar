---
title: Documentation
description: "How to use Lodestar: a task from request to close, its three commands, what each hook does and what you see, and how to turn it off."
---

# Documentation

Lodestar works in any git repository, as soon as a Claude Code session starts. You approve a short written intent before the code, and three commands are there when you need them.

## A task, start to finish

```mermaid
%% name: task
%% alt: You ask. Claude writes the intent, and you approve it or ask for a change. Claude then writes the code and the tests, and goes back to work until the checks, the reviews and the evaluator all pass. If it is stuck, it asks you, then works from your answer. Once everything passes, you close the task.
flowchart TB
  ask["You ask"] --> intent["Claude writes<br>the intent"]
  intent --> approve{"You<br>approve?"}
  approve -->|"No"| intent
  approve -->|"Yes"| work["Claude writes<br>code and tests"]
  work --> finish{"Everything<br>passes?"}
  finish -->|"No"| work
  finish -->|"Stuck"| you["Claude<br>asks you"]
  finish -->|"Yes"| close["You close<br>the task"]
  you -->|"You answer"| work
```

1. **You ask.** Ask Claude for something, as usual. On a medium or large task, it first asks you up to five questions, then an agent looks for gaps in the draft.
2. **You approve the intent.** An approval prompt opens with the behaviours and the checks. Until you say yes, edits to code are refused, though a shell command can still write code. With a docs tool such as Claude Docs, you can comment on a medium or large draft first. The prompt still decides.
3. **Claude works.** It writes the code and the tests, and three reviewers judge each test file it changed. If you change your mind, say so: the intent changes first, and the prompt opens again.
4. **It finishes, or it asks you.** The task is done when the checks pass, the tests are accepted and a separate evaluator says PASS. If Claude is stuck, it stops and asks you.
5. **You close the task.** Type `/lodestar:close` to settle what to keep. Type it again, and the working files are deleted.

The working files stay in `.claude/work/`, and git ignores them. The [guide](guide.md) tells each step in detail.

## Commands

Type them in Claude Code, with their `lodestar:` prefix.

| Command | What it does | When to type it |
| --- | --- | --- |
| `/lodestar:intent` | Shows the intent in force and where the task stands. | When you come back to a task. |
| `/lodestar:intent <change>` | Changes the intent. The approval prompt opens again. | When you change your mind. Saying it in your own words works too. |
| `/lodestar:close` | Closes the task, in two runs. The first checks the work and proposes what to keep: the tests, a summary for the pull request, the ideas in the backlog. Once the task is marked done, the next run deletes the working files. | When the work is finished. |
| `/lodestar:insights` | Shows what happened during the task: approvals, restarts, reviews, tokens. Nothing is sent anywhere. | Before you close, to keep the numbers in the pull request or share them with the maintainer. |

## Hooks

A hook is a script that Claude Code runs at a set moment, without you. Lodestar uses seven. Here they are along one session. Those between the first and the last come back many times.

```mermaid
%% name: hooks
%% alt: The seven hooks along one session, from top to bottom: SessionStart, UserPromptSubmit, then PreToolUse, PostToolUse, SubagentStart and Notification as often as needed, and Stop. From Stop, Claude goes back to work when something is missing.
flowchart TB
  start["`A session starts
**SessionStart**`"] --> message["`You send a message
**UserPromptSubmit**`"]
  message --> loop
  subgraph loop["As often as needed"]
    direction TB
    before["`Claude is about to act
**PreToolUse**`"] --> after["`The action is done
**PostToolUse**`"]
    after ~~~ agent["`Another agent starts
**SubagentStart**`"]
    agent ~~~ wait["`Claude Code waits for you
**Notification**`"]
  end
  loop --> stop["`Claude tries to finish
**Stop**`"]
  stop -->|"Something is missing"| loop
```

### `SessionStart`

**A session starts, resumes or is compacted.** Claude gets a short version of the method, the state of the task and the intent in force.

You see “Lodestar: loading the intent”.

### `UserPromptSubmit`

**You send a message.** Claude is reminded where the intent stands, and to update it first if your message changes the task.

You see “Lodestar: recalling the intent”.

### `PreToolUse`

**Claude is about to edit a file, run a command or launch an agent.** Before you approve the intent, its edit tools can’t change code. A change to the intent itself opens the approval prompt.

The shell stays free, apart from a few commands on Lodestar’s own files: a shell command can still write code, and the check at the end and the evaluator are there to catch it. A reviewer launched with another model than its own is refused.

You see “Lodestar: checking the intent” or “Lodestar: checking the agent's model”, then the approval prompt, or one line when something is refused.

### `PostToolUse`

**The edit, the command or the agent is done.** Your approval is recorded. A verdict or a review is tied to the files it judged: if they change, it no longer counts.

You see “Lodestar: recording the change” or “Lodestar: recording the agent run”.

### `SubagentStart`

**Claude launches another agent.** That agent gets the approved behaviours and what is left to do, so it works from the same intent.

You see “Lodestar: briefing the subagent”.

### `Notification`

**Claude Code waits for you.** For a permission, an answer or your next message, Lodestar sends a desktop notification, if your terminal can show one. The `bell` option adds a sound.

You see “Lodestar: notifying you”, and the notification.

### `Stop`

**Claude tries to finish.** A script runs the checks, then looks at the tests, their reviews and the evaluator’s verdict. If something is missing, Claude goes back to work. After 5 restarts with no change to the code, or 20 since your last message, Lodestar lets it stop and asks you.

You see “Lodestar: checking done conditions”, then one line saying what is missing.

## Turn it off

- **For one session:** `INTENT_MODE=off claude`
- **For one repository:** `mkdir -p .claude/work && touch .claude/work/OFF`
- **Everywhere:** disable or uninstall Lodestar from the `/plugin` menu.
