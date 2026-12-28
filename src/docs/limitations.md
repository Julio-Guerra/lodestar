---
title: Limitations
description: "What Lodestar doesn’t do: about ten limits that matter when you use it, and a link to the full list."
---

# Limitations

Lodestar guards against drift and honest mistakes, not against a model determined to get around it.

<!-- source: Code written through the shell before approval is not blocked. -->
## A shell command can write code before you approve {#shell}

Lodestar refuses Claude’s edit tools, not its shell. A script that writes a file gets through. The check at the end and the evaluator are there to catch it.

<!-- source: Changes made through the shell are noticed, not prevented. -->
## It isn’t a sandbox {#sandbox}

Lodestar notices when the intent, a verdict or a review is changed through the shell, and stops counting it. It doesn’t stop an agent determined to rewrite its records.

<!-- source: Modes without prompts. -->
## It needs approval prompts {#prompts}

In the `bypassPermissions` and `dontAsk` modes nothing can be asked, so Lodestar refuses changes to the intent. Switch modes, or edit the intent yourself and approve it in a terminal.

<!-- source: Behaviour flow: the test reviewers are models, measured in the research, not on your code. -->
## The reviewers are models {#reviewers}

In our study, two votes out of three caught about 92% of weak tests. Some get through. The tests were written for the study, so expect other figures on your code.

<!-- source: Mutation testing is Python only, has equivalent mutants, and runs in a copy without `.git`. -->
## Bugs are planted in Python code only {#python}

To see whether the tests notice, Lodestar changes the code that critical behaviours name. In another language, the reviewers judge without that evidence.

<!-- source: Example Mapping is a soft gate. -->
## Some steps are asked of Claude, not enforced {#asked}

Reviewing the draft in a doc is one, and so is looking for its gaps. The approval prompt tells you whether that search was run on the behaviours you are approving.

<!-- source: Claude Code limits. -->
## Claude Code can end a turn anyway {#eight}

It does so when hooks have blocked the finish 8 times in a row with no tool call in between, whatever Lodestar says.

<!-- source: The plugin can be turned off. -->
## A repository can turn it off {#off}

Its own Claude Code settings can disable the plugin, or every hook.

<!-- source: Lodestar never blocks because of its own bug. -->
## A bug in Lodestar doesn’t block you {#bug}

If a hook fails, it is ignored, and for that moment nothing is checked. If Lodestar can’t read its own records, it asks you to approve again.

<!-- source: Cloud sessions -->
## It runs on your computer only {#cloud}

Cloud sessions, on claude.ai/code, aren’t supported.

## The full list {#full-list}

Rarer cases are in [the full list](https://github.com/Julio-Guerra/lodestar/blob/main/docs/limitations.md), on GitHub.
