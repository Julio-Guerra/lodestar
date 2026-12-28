<!--
Title: a Conventional Commits prefix (fix:, feat:, docs:, test:, ci:, refactor:, chore:, ! for breaking).
It becomes the squash commit on dev and sets the release bump. Base branch: dev, not main.
Keep it short: a trivial PR can answer a section in one line or "n/a". HTML comments like this one don't render.
-->

## TL;DR
<!-- Written or vetted by the human author, not pasted from the agent. A reviewer should be able to stop here. -->
- **Outcome:** <!-- what is different once merged, for users or maintainers; not the title again. Published in the release notes -->
- **Risk:** <!-- low | medium | high: what breaks if this is wrong --> · rollback: <!-- how to undo it -->
- **Review focus:** <!-- the files or areas to read first, and the feedback you want -->
- **Human check:** <!-- what you verified yourself: read the whole diff / ran it locally / reviewed the agent's summary only -->

## Why
<!-- The problem or need, with a link to the issue or discussion. Reviewers judge the solution against this. -->

## What
<!-- The change in behaviour, as a user or maintainer sees it. Not a file list: that is the diff. -->

## How
### Design choices
<!-- The decisions that shape the change, and the alternatives you rejected with why. -->

### Testing
<!-- Commands and their results (python3 tests/run.py, claude plugin validate .), and what you tried by hand.
If the PR changes what Claude reads from the kit (METHOD.md, hook messages, commands, agents, skills): the real-Claude
evals (python3 evals/run.py) on this branch and on the base branch, pass counts per side and the scenarios that differ. -->

### Docs
<!-- README and docs/ (above all docs/limitations.md) updated, or "no user-visible change". -->

### Out of scope / follow-ups
<!-- What this PR deliberately leaves out, accepted edge cases, and follow-up issues. -->

<details>
<summary>🤖 Agent handover <!-- model and effort, e.g. (Claude Opus 5.5, medium), or (human) --></summary>

<!--
For a coding agent picking this PR up (review comments, a follow-up, a re-check). Point to evidence, don't paste
transcripts. Every line should let the agent check a claim without trusting this summary.
-->

**Revision:** <!-- head commit SHA this description matches, and the base branch -->

**Source of truth:** <!-- the issue, and the approved Lodestar intent: goal and criteria with their verify commands
(.claude/work/ is never committed, so this is the only copy reviewers and agents will see) -->

**How to verify:** <!-- exact commands that prove the change, e.g. python3 tests/run.py && claude plugin validate . -->

**Map of the change:** <!-- files touched and the entry points to read first -->

**Decisions and rejected alternatives:** <!-- each with why, so an agent doesn't redo a settled choice -->

**Constraints that must hold:** <!-- the AGENTS.md rules and invariants this change relies on or must not break -->

**Deviations, skipped checks, known gaps:** <!-- where the work differs from the intent, what wasn't run, what's left -->

**Open questions:** <!-- decisions waiting for the maintainer, or "none" -->

**Next action:** <!-- what should happen next, and who does it -->

</details>
