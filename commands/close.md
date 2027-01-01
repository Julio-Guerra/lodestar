---
description: Closes the branch's task. First run - checks compliance and proposes what to keep. Once the task is marked done, the next run deletes the working files.
allowed-tools: Bash(python3 "${CLAUDE_PLUGIN_ROOT}/intent-mode/intent.py" close:*)
---
Close attempt (run when this command was typed): !`python3 "${CLAUDE_PLUGIN_ROOT}/intent-mode/intent.py" close --yes --if-finished --dir "${CLAUDE_PROJECT_DIR}"`

The output above ends with (or, when the folder was deleted, shows just before "Working folder deleted") this task's insights digest: a short readable part, then the line `--- insights json ---` and a JSON block. Relay that digest to me unchanged, in a code block, and suggest that I paste it to the Lodestar maintainer or keep it in the PR description. Once the folder is deleted, this copy is the only one left.

If the output above says "Working folder deleted", the task is closed: confirm it, relay the digest, and relay the commands it gives for removing the branch. Stop there.

Otherwise ("Not closed"), walk me through the closing steps:

1. Run `python3 "${CLAUDE_PLUGIN_ROOT}/intent-mode/intent.py" check` (or `python3 intent-mode/intent.py check` if that file exists at the repository root). If it isn't green, say what is missing and stop. If the output above refused for another reason (uncommitted work, a backlog item, a question), deal with that in the steps below.
2. Propose what is worth keeping outside the working folder:
   - the acceptance tests (already in the repo: check that they are committed);
   - a summary of the intent and decisions for the PR description (write it);
   - an ADR or doc note only if the project already keeps them;
   - every item in `BACKLOG.md`, one by one: never skip one, never decide for me. Show them in one list grouped by their `[proposed: <where>]` (items without one last), so I confirm the whole list in one answer and correct only what I disagree with; for an item without a proposal, ask where it goes, with options: a committed `ROADMAP.md` (create it if needed), an issue (if the project has a tracker), the next task's brief, or dropped (done items: confirm they are done). A proposal is not a decision. Then turn each confirmed item into its tag, `[kept: <where>]`, `[dropped]` or `[done]`, at the end of the item's top-level line in `BACKLOG.md`, for example `- Cache the results [kept: ROADMAP.md]`. `close` refuses while a top-level item has no tag at the end of its line (a tag anywhere else doesn't count).
   - the review notes: when the output above has a "Review notes" line, tell me how many there are and in which file, in one line. They block nothing: ask me nothing about them, and don't sort them.
   - any question still open in `needs-human` or `PROGRESS.md`: ask it again, or move it like a backlog item. Once every question in `needs-human` is answered, empty that file (write it with no content): `close` refuses while it holds a question.
3. Do what I validate, writing every file first (`ROADMAP.md`, the next brief…). This sorting belongs just before the evaluator, next to the consistency pass: the kept items go to `ROADMAP.md`, committed with the work, so the evaluator, the last `check` and my CI see them once. A change limited to the root `ROADMAP.md` keeps the evaluator's PASS and the cached check. If you wrote or changed any other file in the repository during this step, the evaluator's PASS is now stale: run the `intent-evaluator` agent again and wait for PASS (needed only if a file other than `ROADMAP.md` changed). Then commit everything, so that `git status --porcelain` prints nothing, and mark the task done: `Status: done` in `INTENT.md` in the behaviour flow, or `"status": "done"` in `criteria.json` in the criteria flow. Then run the same script with `check` once more: the next `/lodestar:close` reuses that result instead of rerunning every verify command.
4. How it ends:
   - If the output above says this is a Claude Code desktop-app worktree, and `git status --porcelain` prints nothing, propose archiving this session in the app. Archiving removes the worktree and the working folder with it. Archiving checks nothing, which is why steps 1–3 come first. Typing `/lodestar:close` again also works: it only deletes the working folder. Relay the commands the output gave for removing the branch from the main checkout once it is merged.
   - Otherwise, tell me to type `/lodestar:close` again: since the task is now marked done, that run only deletes the working folder (marking it done keeps the verdict, so no check reruns). In a terminal, `close` (without `--yes`) asks me to type YES instead.
   - Never run `close` yourself through your shell: a hook refuses it.
