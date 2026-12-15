---
description: Closes the branch's task: checks compliance, proposes what to keep, then prepares the deletion of the working files.
---

1. Run `python3 "${CLAUDE_PLUGIN_ROOT}/intent-mode/intent.py" check` (or `python3 intent-mode/intent.py check` if that file exists at the repository root). If it isn't green, say what is missing and stop.
2. Propose what is worth keeping outside the working folder:
   - the acceptance tests (already in the repo: check that they are committed);
   - a summary of the intent and decisions for the PR description (write it);
   - an ADR or doc note only if the project already keeps them;
   - every item in `BACKLOG.md`, one by one: never skip one, never decide for me. For each, ask where it goes, with options: a committed `ROADMAP.md` (create it if needed), an issue (if the project has a tracker), the next task's brief, or dropped (done items: confirm they are done). Then add its tag, `[kept: <where>]`, `[dropped]` or `[done]`, at the end of the item's top-level line in `BACKLOG.md`, for example `- Cache the results [kept: ROADMAP.md]`. `close` refuses while a top-level item has no tag at the end of its line (a tag anywhere else doesn't count).
   - any question still open in `needs-human` or `PROGRESS.md`: ask it again, or move it like a backlog item. Once every question in `needs-human` is answered, empty that file (write it with no content): `close` refuses while it holds a question.
3. Do what I validate, writing every file first (`ROADMAP.md`, the next brief…). If you wrote or changed any file in the repository during this step, the evaluator's PASS is now stale: run the `intent-evaluator` agent again and wait for PASS. Then commit if needed, and set `"status": "done"` in `criteria.json`.
4. Tell me to run the same script with `close` to delete the working folder: `! python3 "${CLAUDE_PLUGIN_ROOT}/intent-mode/intent.py" close --yes` in this session (a `!` command can't take typed input, hence `--yes`), or `close` without `--yes` in a terminal, which asks me to type YES. Write the script's real path in what you tell me. Never run `close` yourself: a hook refuses it.
