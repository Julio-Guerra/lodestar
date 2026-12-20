---
description: Shows this task's local metrics (approvals, restarts, reviews, mutants, tokens) as a digest to paste back to the maintainer.
allowed-tools: Bash(python3 "${CLAUDE_PLUGIN_ROOT}/intent-mode/intent.py" insights:*)
---
Insights (run when this command was typed): !`python3 "${CLAUDE_PLUGIN_ROOT}/intent-mode/intent.py" insights`

Relay the output above to me unchanged, in a code block: the readable digest, then the line `--- insights json ---` and the JSON after it. Don't summarize, reorder or edit it. It holds repository-relative paths only, and nothing in it was sent anywhere.

Then suggest, in one or two sentences, that I paste it to the Lodestar maintainer (it helps decide which flow and which reviewers to keep), or keep it in the PR description. If I want to add remarks (a false alarm, a useless question), they go in `insights-notes.md` in the working folder, and the next digest includes them.
