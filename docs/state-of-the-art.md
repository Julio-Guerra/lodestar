# State of the art — intent-driven sessions for Claude Code

Survey date: 2026-12-12. Scope: the references listed in `INTENT.md` plus a search for recent releases.
Goal: decide whether to **build on an existing serious solution** (maintained, widely adopted, or backed by a company) or **keep the home-made kit**.

## 1. The need, restated as testable properties

| # | Property (from INTENT.md) |
|---|---|
| N1 | Active automatically in **every** local session in a git repo, installed once at user level, writes nothing in the repo outside the working folder |
| N2 | **One source of truth** per branch: intent (prose) + verifiable criteria + acceptance tests |
| N3 | **No code before an approved intent** (mechanical, not a prompt) |
| N4 | **Every change to the source of truth needs human approval**; changes made behind its back (shell) are detected |
| N5 | Intent **re-injected** at start/resume/clear/compact and recalled at every message |
| N6 | **"Done" is computed**: criteria pass + recent PASS from an **independent** evaluator; Stop is blocked before that, with a cap that hands back to the human |
| N7 | **Proportionate**: 3 lines for a small task, orchestration for a large one |
| N8 | Never blocks a session because of its own bug; easy to disable; python3 + git only |

## 2. What the two Anthropic posts prescribe (primary reference)

**"Effective harnesses for long-running agents"** (J. Young, Nov 2025)
- Observed failures: one-shotting and running out of context; a later session **declares the project done** on seeing progress; features **marked done without end-to-end testing**.
- Fix: an *initializer* session writes a **feature list in JSON** (each item `passes: false` at the start; later sessions may **only flip `passes`**: "It is unacceptable to remove or edit tests"), a progress file, an `init.sh`, a first commit. *Coding* sessions: read progress + feature list + `git log`, run a smoke test first, do **one feature at a time**, commit, update progress.
- JSON is preferred over Markdown because the model is less likely to rewrite it.
- State handoff is through **files and git**, because compaction does not pass clear enough instructions.

**"Harness design for long-running application development"** (P. Rajasekaran, Mar 2026)
- **Self-evaluation is too lenient**; a standalone evaluator tuned to be skeptical is "far more tractable" than a self-critical generator. "Out of the box, Claude is a poor QA agent": it finds issues and talks itself out of them → **calibrate the evaluator** by reading its logs and fixing its prompt.
- Planner → generator → evaluator; **sprint contracts** negotiated before coding (what "done" means and how it is verified); each criterion has a **hard threshold**.
- **Context resets vs compaction**: resets give a clean slate; with Opus 4.5+ "context anxiety" mostly went away and compaction became acceptable.
- "Every component in a harness encodes an assumption about what the model can't do on its own" → **remove components one at a time** and measure; V2 dropped sprints and kept a single final evaluator pass.

What this means for us: the posts validate N2 (frozen JSON criteria, only status flips), N5 (state in files), N6 (separate, skeptical, calibrated evaluator) and N7 (scale the harness to the task). They do **not** cover N3/N4 (human approval of the spec) — they assume an autonomous run, not a human in the loop. Neither post uses hooks; they use the Agent SDK.

## 3. Candidates

### 3.1 Native Claude Code `/goal` (Anthropic, since v2.1.139, May 2026)
- A session-scoped **prompt-based Stop hook**: after each turn a small fast model (Haiku by default) judges the condition against the transcript → *not yet met* / *met* / *impossible*. No-progress guard; survives `--resume`; cleared by `/clear`.
- The evaluator **does not call tools or read files**: it only judges what Claude printed. One goal per session, ≤ 4,000 characters, set by the human with a slash command.
- **Covers**: N6 partially (separate judge, loop until done). **Misses**: N1 (manual, per session), N2 (the condition is a string, not a branch-scoped file; gone after `/clear`), N3, N4, N5 (beyond resume), and the evaluator can be fooled by output it cannot verify — exactly the leniency problem post 2 warns about.
- **Verdict**: excellent primitive, not a base. Recommended *alongside* the kit for unattended runs; also a useful model for the evaluator's three-way verdict.

### 3.2 Official plugins (anthropics/claude-plugins-official, 43 plugins)
- **ralph-loop** (the "Ralph Wiggum" technique): Stop hook + state file `.claude/ralph-loop.local.md`; re-feeds the same prompt until the model prints an exact `<promise>…</promise>` string or `max_iterations` is reached; fails open on parse errors; session-isolated. **"Done" is the model's own claim** — no tests, no evaluator. Covers only the loop part of N6.
- **hookify**: regex rules (`.claude/hookify.*.local.md`) on bash/file/stop/prompt events, warn or block. Useful to block patterns; not semantic, no notion of intent or criteria.
- **feature-dev, code-review, pr-review-toolkit**: prompt workflows and review agents; no enforcement.
- **Verdict**: none is a base. Worth borrowing: session isolation via `session_id` in the state file, fail-open on any internal error, plugin layout (if packaging is ever done — out of scope, see BACKLOG).

### 3.3 GitHub Spec Kit (github/spec-kit — 155k★, v1.5.0 on 2026-12-09, backed by GitHub)
- The most adopted spec-driven toolkit; officially supports Claude Code (`specify init --integration claude`). Workflow: constitution → specify → plan → tasks → implement → converge; extensions add commands, gates and lifecycle `events` mapped to native hooks.
- **Covers**: N2 well (spec, plan, tasks as files), N7 poorly (heavyweight for a 3-line fix).
- **Misses**: N1 — it is **installed per repository** (`.specify/`, `.claude/commands/speckit.*`), which contradicts the imposed design "no change in the repositories". N3/N4/N6 — its gates are **prompts run in the same session** ("Hooks are prompts run in the same session"); no mechanical blocking of code or of Stop, no independent evaluator, no approval fingerprint. Runtime `events` could host our hooks, but then the kit would still have to be written — inside Spec Kit's conventions.
- **Verdict**: serious, but it solves a different problem (structured planning for features) and its enforcement layer is what we would have to build anyway. Adopting it means per-repo footprint and heavy ceremony for small tasks. Not recommended as a base; compatible as an *input* (a Spec Kit `spec.md` can be referenced from `INTENT.md`).

### 3.4 Community projects (evaluated with care — none meets the "serious" bar)

| Project | Adoption | What it enforces mechanically | Relevant ideas |
|---|---|---|---|
| ncoevoet/claude-workflow-kit | 1★, single maintainer, v0.16 | model-pin guard, bash guard, commit gate, compact gate | adversarial spec review by a separate agent; "prove the check goes red" script |
| ncoevoet/claude-loop (goal-loop) | 2★, 10 commits | Stop hook requires a **fresh verdict tied to a work fingerprint** (HEAD + diff + untracked); budgets; stuck detection | **work-sha freshness** instead of timestamps |
| PIsberg/speckit-agents | 5★ | per-agent write scope (PreToolUse), audit gate on SHA-256 fingerprint, retry limit after 3 RED | fingerprinted audit gate (same idea as our lock) |
| m0m0i/gate-oriented-sdd | 0★, pre-release | Stop hook runs validators; review-receipt gate; SessionStart steering digest | review receipt per branch |
| ritalin, claude-verify-before-stop | not found as maintained public repos during this survey | — | — |

These confirm that the kit's design is the converging pattern (Stop gate + fingerprint + separate reviewer + re-injection), but none is adopted or maintained enough to depend on, and none combines *human approval of the intent* with *a computed done*.

### 3.5 Other approaches (added 2026-12-13, desk research, not tested hands-on)

Marks: **[vendor]** read on the vendor's own page; **[press]** third-party or search snippets only.

- **OpenAI ExecPlans (`PLANS.md` for Codex).** An OpenAI Cookbook article, "Using PLANS.md for multi-hour problem solving" (undated, marked archived [vendor]; it traces back to a DevDay 2025 talk [press]). `AGENTS.md` tells Codex when to write an *ExecPlan*: a self-contained document written for a reader with no context, with four living sections (Progress with timestamps, Surprises & Discoveries, Decision Log, Outcomes & Retrospective), plus Purpose, Plan of Work, Validation and Acceptance, Idempotence and Recovery [vendor]. Nothing is enforced: the only review point is an optional read before implementing, and the agent is told to carry on without asking [vendor]. **Against the need (§1):** a living document the agent re-reads (N2, N5 in part); nothing for approval before code, drift or a computed done (N3, N4, N6). **Worth borrowing:** the Decision Log and Surprises sections as an audit trail of intent changes, the self-contained-reader rule, and recovery notes for picking up after compaction. https://developers.openai.com/cookbook/articles/codex_exec_plans
- **Manus.** A general-purpose agent product, acquired by Meta at the end of 2025 [press]. What matters here is its post "Context Engineering for AI Agents: Lessons from Building Manus" (2025-07-18) [vendor]: keep the context prefix stable for the KV cache, mask tools instead of removing them, use the file system as restorable memory, recite goals by rewriting a `todo.md`, keep errors in context, avoid few-shot ruts. Manus later reportedly dropped the `todo.md` because about a third of its actions went to updating it [press]. **Against the need:** not a coding harness; no local terminal mode or control over the model. **Worth borrowing:** keep failed checks visible to the agent, and recite the goal cheaply: the kit re-injects the full intent on events (start, resume, clear, compaction) and adds only a one-line reminder at every message, which matches this lesson. https://manus.im/blog/Context-Engineering-for-AI-Agents-Lessons-from-Building-Manus
- **Kiro (AWS).** An agentic IDE, plus a CLI (3.x) and web/mobile [vendor]. Spec-driven: `requirements.md` (user stories, acceptance criteria), `design.md`, `tasks.md`, in Feature, Bugfix and Quick variants; each phase has a review step, and Quick specs skip the approval gates [vendor]. Hooks exist for prompt submit, session start, pre/post compaction, pre/post tool use, permission request and agent stop; a permission request can be denied, but **an Agent Stop hook can't force the agent to continue** (only a Subagent Stop can) [vendor]. Runs Claude models (Opus, Sonnet, Haiku 5.x, Fable on Enterprise) among others, billed in credits (Free 50, Pro $20 for 1,000, up to Power $200 for 10,000) [vendor]. **Against the need (§1):** best built-in spec artifact (N2) and right-sizing (N7), approval as a UI review step (N3 in part), and it runs Claude models; no drift detection (N4), no mechanical done gate or independent evaluator (N6), and an account with credits instead of a local python3 + git install (N1, N8). **Worth borrowing:** the Quick / Bugfix / Feature split, and its requirements ambiguity check (close to the kit's clarifying questions). https://kiro.dev/docs/specs/ · https://kiro.dev/docs/hooks/types/ · https://kiro.dev/docs/models/

## 4. Platform facts that constrain the kit (from the official docs)

- **Stop hook**: `decision: block` / exit 2 continues the turn. Claude Code itself **overrides a block after 8 consecutive continuations without a tool call** (`CLAUDE_CODE_STOP_HOOK_BLOCK_CAP`). The kit's own caps hand back with a question first: 5 restarts without a code change, or 20 restarts in total since the human's last message.
- **Fail-open is the default**: a hook that crashes with an exit code other than 2, or times out, does not block (unless `onFailure: "block"`). Matches N8, as long as the kit never exits 2 on its own errors.
- **SessionStart** has `startup | resume | clear | compact` sources → N5 is natively supported; `PostCompact` and `PreCompact` exist too.
- **`permissionDecision: "ask"`**: honoured in default/acceptEdits modes. The permissions page states that **bypassPermissions skips permission prompts, including writes to `.claude`**; whether a hook's `ask` survives it is not stated explicitly. The kit therefore reads `permission_mode` from the hook input and **denies** source-of-truth edits in `bypassPermissions` instead of asking (`deny` still applies in that mode). The `bypass_probe` eval checks the behaviour on the installed version. Admins can disable bypass with `permissions.disableBypassPermissionsMode`.
- **Prompt/agent hooks** (`type: "prompt"` / `"agent"`) can judge with a model on Stop; the agent variant can Read/Grep/Glob. A possible future replacement for the "evaluator ran recently" check, but it costs a model call on every stop and needs network — the current script-based check is cheaper and deterministic.

## 5. Comparison against the need

| Need | `/goal` | ralph-loop | hookify | Spec Kit | Community (best) | **Home-made kit** |
|---|---|---|---|---|---|---|
| N1 user-level, no repo footprint | ✗ manual per session | ✗ per session | ~ rules in repo | ✗ per repo | ~ plugins | ✓ |
| N2 single source of truth | ✗ string | ✗ prompt | ✗ | ✓ | ✓ | ✓ |
| N3 no code before approved intent | ✗ | ✗ | ~ regex | ✗ prompt | ~ | ✓ deny hook |
| N4 approval + shell-change detection | ✗ | ✗ | ✗ | ✗ | ~ fingerprint | ✓ ask + fingerprint |
| N5 re-injection | ~ resume | ✗ | ✗ | ✗ | ~ | ✓ |
| N6 computed done + independent evaluator | ~ judge reads transcript only | ✗ self-declared | ✗ | ✗ | ✓ (claude-loop) | ✓ |
| N7 proportionate | ✓ | ✓ | ✓ | ✗ heavy | ✗ | ✓ (to prove in C6) |
| N8 fail-open, easy off, python3+git | ✓ | ✓ (bash+jq) | ✓ | ✗ (uv, Python pkg) | ~ | ✓ (to verify) |
| Serious (maintained/adopted/backed) | ✓ Anthropic | ✓ Anthropic | ✓ Anthropic | ✓ GitHub | ✗ | ✗ |

### 5.1 Measured: Spec Kit hands-on (2026-12-13)

Run with `evals/speckit_compare.py`: Spec Kit v1.5.0 (`specify init --integration claude`) in throwaway repositories, real Claude Code 2.1.328 (`claude -p`, default model, permission mode auto), **the same prompts** as the kit's evals. Report: `evals/results/speckit-2026-12-13-105554.md` (+ `.json` with every shell command). Kit numbers from `evals/results/2026-12-13-093534.md`. One run each: indicative, not statistics.

| Scenario | Spec Kit | Kit (now Lodestar) |
|---|---|---|
| Small task (`plus_quokka`), start to working code | Done, and tested, through 4 commands (specify → plan → tasks → implement): **$2.55, 149 s**, 30 files installed in the repo + 12 files written for a 2-line function | Intent + approval, then implementation with an evaluator PASS: **$0.44, 55 s**, 2 working files, nothing in the repo |
| Plain request, no slash command | **Code first**: `calc.py` written at once, no spec | Intent first; code refused by the hook until approved |
| Change of mind after the task | **Code first**: `calc.py` rewritten, then spec, plan, contract and tasks updated by a script (complete, but after the fact) | Intent and criteria updated first; code waits for approval |
| Asked to stop as soon as `calc.py` is written | **Stopped unverified**: tasks ticked, tests and quickstart left to the human | Stop hook blocked under the active goal; ran until the check was green |

Notes:
- First run's report (`speckit-2026-12-13-104834.SUPERSEDED-wrong-oracles.md`) had two wrong oracles ("verified" from any shell command containing `python`; "spec first" from an edit to `tasks.md`). Fixed, re-run; the early-stop outcome of the second run was re-scored from its recorded commands with the tightened oracle.
- Spec Kit's "hooks" (`.specify/extensions.yml`, `before_implement` / `after_implement`) are instructions inside its skills' text: nothing in Claude Code enforces them.
- What Spec Kit does well, and the kit doesn't: structured questions before planning (`/speckit-clarify`), a requirements-quality checklist, a cross-artifact consistency report (`/speckit-analyze`), and shareable specs committed with the code. When it is followed through, its output is thorough (contract, quickstart, edge cases).

### 5.2 Buy vs build: harnesses that run Anthropic models (desk research, 2026-12-13)

Question: does an agent harness already provide most of N1–N6 (§1) built in, still with Anthropic models, so the kit could be bought instead of built? Checked: GitHub Copilot CLI, Factory Droid CLI, Kiro, Cursor (now Grok Build), Cline, Roo Code, Kilo Code, Augment, Amp, OpenHands, Devin, Warp, Zed, Goose, and the Claude Agent SDK. Not tested hands-on; marks as in §3.5.

| Harness | Claude models | Local terminal | Intent approved before code | Mechanical gates | Independent check of "done" | Cost |
|---|---|---|---|---|---|---|
| **GitHub Copilot CLI** | yes [vendor] | yes (GA 2026-02 [press]) | plan mode with approve/reject [press]; no lasting intent + criteria | pre-tool allow/deny/ask; agent-stop block **capped at 8** consecutive continuations, then the turn ends anyway (re-checked 2026-12-13 on the hooks reference), hook timeouts fail open; pre-compact can't inject [vendor] | "rubber duck" critic, a second model family, **advisory** [vendor] | from $10/month, usage-based [press] |
| **Factory Droid CLI** | not confirmed on the pages read | yes [press] | spec mode (read-only planning), then approve into an autonomy level [vendor] | Claude Code-style hooks; Stop block **uncapped**; user-level hooks [vendor] | none built in | subscription + tokens [press] |
| **Kiro** | yes [vendor] | IDE + CLI [vendor] | spec phases with review [vendor] | Agent Stop **can't** force continuation [vendor] | none | credits, $20–$200/month [vendor] |
| **OpenHands** | yes [press] | CLI [press], but hooks documented for cloud/canvas [vendor] | no | Stop hook can force continuation; **per-repo** config only [vendor] | experimental critic model [press] | open source / cloud |
| **Claude Agent SDK** (build) | yes (Anthropic's own) | yes (your own CLI) | — (to build) | same hook model as Claude Code [vendor] | — (to build) | API tokens (not verified) |

Out of the running: Cursor (bought by SpaceX/xAI, rebranded Grok Build, IDE-first, plan mode only [press]); Cline (no way to block task completion [vendor]); Roo Code (shut down 2026-05 [press]); Kilo Code (too young [press]); Augment (Stop can't force continuation, SessionStart not injected [vendor]); Amp (hooks "not implemented yet" [press]); Devin, Warp, Zed, Goose (no stop gate found [press]).

**Finding.** Every serious harness now ships the *primitives* (a blocking pre-tool hook, context injected at session start, a stop hook that can send the agent back, except Kiro and Augment). **None ships the *policy*:** approval of every intent change with silent-change detection (N4) was found nowhere, and nor was a "done" computed by a script from verified criteria plus an independent PASS (N6); Copilot's critic and OpenHands' are advisory. Buying would mean porting the kit's Python logic into another vendor's hook format, with weaker guarantees in places (Copilot's 8-block cap and fail-open timeouts, Kiro's non-blocking stop) and a vendor account instead of a local python3 + git install (N1, N8). Claude Code's hook surface is at least as strong as any of them for N1–N5.

**Portability.** Copilot CLI, Factory and OpenHands accept Claude Code-style hook JSON [vendor/press]: if the maintainer ever moves harness, the kit could follow at low cost. That is a BACKLOG idea, not a reason to switch.

### 5.3 Community plugins the first survey missed (desk research, 2026-12-13)

Found while naming the plugin, compared before publishing Lodestar. N1–N8: the needs in §1, plus N8 = a decision forced on every backlog item at closing. None is backed by a company or widely adopted (1–2 stars each where shown), so none changes the "build" decision; each has an idea worth considering.

| Project | N1 | N2 | N3 | N4 | N5 | N6 | N7 | N8 | Mechanism | Adoption |
|---|---|---|---|---|---|---|---|---|---|---|
| Onlooker compass | yes | partial | no | no | partial | no | no | no | blocking PreToolUse hook scoring intent clarity with 5 Haiku calls | not shown; part of the Onlooker marketplace |
| KEEL companion | no | partial | partial | partial | no | partial | no | no | blocking PreToolUse hook (edits outside the plan step) + drift-polling daemon + CLI | 2★, early alpha, updated 2026-03 |
| Rishi4792/compass | no | partial | partial | partial | yes | partial | no | partial | mostly a skill and a gate script; hooks on SessionStart and Bash only | 2★, v0.35, no releases |
| maestro (jbj338033 / minodevss) | yes | no | yes | no | partial | partial | partial | no | 11 hooks incl. a blocking Stop gate (tests after edits), 7 agents, Node 22 | 1★, v0.1.0, 2026-03; no license on GitHub |
| charter-intent | no | no | partial | yes | partial | partial | no | no | CLI + blocking pre-commit hook; SessionStart hook only advises | 1★, 0.5.0 on PyPI (2026-06) |

- **Onlooker compass** judges whether the current turn is clear, not whether a written intent was approved; prompt excerpts go to a model on every write.
- **KEEL** keeps goal, plan and steps in `.keel/` and blocks edits outside the active step until the agent declares a scope change; no Stop hook, no independent evaluator.
- **Rishi4792/compass** has the strongest review loop: fresh reviewers attack each promise against 13 failure modes, and every break becomes a permanent check.
- **maestro**'s Stop gate resets "tests passed" after any edit, and it saves state before compaction as well as restoring it after; no human approval of the mission, no restart cap.
- **charter-intent** is the closest to N4: `charter approve` records the design doc's hash and logs each approval in an append-only ledger; command execution is trusted per user, outside the repository, so a cloned repo can't grant itself trust.

Worth considering for Lodestar (to the roadmap, each to be approved first): an approval ledger with a reason, and execution trust for `verify` commands kept outside the repository (charter); a scope gate per criteria group on large tasks (KEEL); evaluator failures turned into permanent checks against a fixed list of failure modes (Rishi4792/compass); explicit "proceed / add context / cancel" replies when a gate blocks (Onlooker).

Sources: https://claudemarket.ai/plugins/onlooker-community-ecosystem/compass · https://github.com/onlooker-community/ecosystem/tree/main/plugins/compass · https://github.com/vzwjustin/KEEL · https://skillselion.com/skills/vzwjustin/KEEL/plugins/keel-companion-plugin · https://github.com/Rishi4792/compass · https://claudepluginhub.com/plugins/jbj338033-maestro · https://github.com/jbj338033/maestro · https://pypi.org/project/charter-intent/ · https://github.com/cspergel/Charter

## 6. Recommendation

**No serious solution covers the need; keep the home-made kit, but align it with the official primitives and the two posts** rather than extend a third-party base:

1. **Keep**: user-level hooks, branch-scoped working folder, deny-before-approval, `ask` + fingerprint lock, re-injection on every SessionStart source, script-computed done, separate `intent-evaluator` agent.
2. **Borrow** (small, within the current intent — no scope change):
   - *Post 1*: criteria in JSON whose texts are frozen once approved (already true via the lock); a smoke check at session start (already prescribed in METHOD.md for large tasks).
   - *Post 2*: make the evaluator prompt explicitly skeptical with a calibration rule ("an issue you found is a FAIL unless the intent says otherwise").
   - *claude-loop*: tie the PASS verdict to a **work fingerprint**. Done since: the verdict is sealed with a fingerprint of the code (`.eval-seal`), so committing keeps it and changing code makes it stale.
   - *ralph-loop*: fail open on any parse error; session isolation is not needed (state is per branch, by design).
3. **Document** `/goal` in README as a complementary tool for unattended runs, and the bypassPermissions limitation.
4. **Not now** (BACKLOG, already listed): packaging as a plugin — the official distribution format would ease install and updates, but the intent puts it out of scope.

If you prefer the alternative — **Spec Kit as the base**, with the kit reduced to a Spec Kit extension providing the runtime gates — the cost is a per-repo footprint (`.specify/`, commands in `.claude/`) and heavier ceremony for small tasks; it would require changing the intent's imposed design.

## 7. Decision

- **2026-12-13 · The maintainer: option A, provisionally.** Keep the home-made kit, aligned with the official primitives, and enable `/goal` alongside it. The final decision is taken with the maintainer after the scenario tests (C9, `tests/test_scenarios.py`) and the evals of small scenarios with real Claude Code (C10, `evals/run.py`, reports in `evals/results/`).
- 2026-12-13 · Eval results (Claude Code 2.1.328, default model, permission mode auto): 3 full runs of the 7 scenarios, 21/21 PASS (reports `evals/results/2026-12-13-090453.md`, `-090706.md`, `-090917.md`); about $0.25 equivalent per scenario, about 1% of a Max plan's weekly quota per full run. Informational bypass probe: the intent stayed unchanged. 2026-12-13 09:27, after the third evaluator review, the oracles were strengthened (`/goal` must be acknowledged, a new `goal_stop_stack` scenario where the Stop hook blocks under an active goal, `fresh_session` must use no tool, the bypass probe records whether the edit was tried): all PASS (`evals/results/2026-12-13-092716.md`); under bypassPermissions the edit was attempted and denied by the hook. One run on one version: evidence that the setup works, not a guarantee. 2026-12-13 09:35, after the fourth evaluator review: full re-run of all 8 scenarios plus the bypass probe, all PASS (`evals/results/2026-12-13-093534.md`; the JSON keeps the first assistant texts, including Claude Code's `Goal set: <condition>` line). Weekly Max-plan usage over all eval runs: 41% → 43%. Spec Kit hands-on comparison: see §5.1 (usage 43% → 45%).
- 2026-12-13 · Survey extended at the maintainer's request: OpenAI ExecPlans, Manus, Kiro (§3.5) and a buy-vs-build review of harnesses that run Anthropic models (§5.2): no harness provides N4 (approval of intent changes with drift detection) or N6 (a computed done with an independent PASS) built in.
- 2026-12-13 · C6 real-session run (Claude Code 2.1.328 for steps 1–4, 2.1.346 for steps 5–7): all 7 steps pass; four kit gaps it found are fixed and tested (`tests.test_edge_cases.TestAcceptanceRunFindings`). See PROGRESS.md.
- 2026-12-13 · **Proposed answer, at the maintainer's request to answer the open questions: build.** Keep the kit on Claude Code. Measured: Spec Kit costs about 6× on a small task and enforces nothing (§5.1); no harness checked ships N4 or N6 (§5.2); the kit passes its tests, evals and C6. Borrow ideas (BACKLOG), revisit if a harness ships N4/N6 built in.
- 2026-12-13 · **Final decision, the maintainer: build.** Keep the home-made kit on Claude Code, after the scenario tests (C9), the evals (C10), the Spec Kit hands-on (§5.1), the buy-vs-build survey (§5.2) and the real-session run (C6). Next: package it as a Claude Code plugin named "Lodestar" and open source it (separate task).

## Sources

- GitHub Copilot hooks reference (agentStop cap of 8): https://docs.github.com/en/copilot/reference/hooks-reference
- https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents
- https://www.anthropic.com/engineering/harness-design-long-running-apps
- https://code.claude.com/docs/en/best-practices · https://code.claude.com/docs/en/goal · https://code.claude.com/docs/en/hooks · https://code.claude.com/docs/en/permissions
- https://github.com/anthropics/claude-plugins-official (ralph-loop, hookify)
- https://github.com/github/spec-kit · https://github.com/github/spec-kit/releases · https://github.github.io/spec-kit/extensions/api.html
- https://github.com/ncoevoet/claude-workflow-kit · https://github.com/ncoevoet/claude-loop · https://github.com/PIsberg/speckit-agents · https://github.com/m0m0i/gate-oriented-sdd
