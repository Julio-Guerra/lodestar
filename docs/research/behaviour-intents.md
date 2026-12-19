# Research: behaviour-first intents with LLM-guarded tests

Status: done. E4 to E6 were added on 2026-12-18 after the first verdict, with their own pre-registered thresholds and an amendment made after their results (see below). Thresholds pre-registered (commit 2d26200 of PR #6, before the first reports in 6a0889a), then measured on 2026-12-18 (Claude Code 2.1.352). Reports: E1 `evals/results/behaviour-2026-12-18-005924`, E2 `behaviour-2026-12-18-005351`, E3 `behaviour-2026-12-18-013109`. Two earlier reports are void, each because of a harness bug found while reading its numbers and fixed before the rerun: `behaviour-2026-12-18-003323` (E2: CrossHair silently skipped the reachability and overlap checks) and `behaviour-2026-12-18-011347` (E3: flow A's protected test file was never written, so 2 of its 3 runs had no tests). They are no longer in the tree; commit 6a0889a of PR #6 still holds them (`git fetch origin pull/6/head`, then `git show 6a0889a:evals/results/behaviour-2026-12-18-003323.md`).

## Question

Should Lodestar replace `criteria.json` and the approval of each protected test with high-level behaviours written in `INTENT.md` (Given/When/Then), with the tests the agent writes guarded by LLM evaluators and mutation testing instead of by the human? Today a task asks for 3 to 5 approvals, and the human approving the tests rarely reads them, so the approval gives an illusion of control.

The approach under study:

1. Behaviours in `INTENT.md` in Given/When/Then form replace `criteria.json`: one approval instead of 3 to 5.
2. Example Mapping before approval: an LLM flags ambiguous behaviours, proposes edge cases and asks questions.
3. The agent writes the tests, each linked to a behaviour id; a behaviour with no test blocks the finish.
4. Evaluators from different models check that each test really tests its behaviour and summarise it in one sentence; critical behaviours also get mutation testing.
5. Accepted tests are frozen by fingerprint; done = tests pass, every behaviour covered, evaluators agree, plus `intent.py check`.

The answer must come from measurements, not opinion. The harness is `evals/behaviour_research.py`; its corpus is `evals/behaviour_corpus/`; reports are `evals/results/behaviour-*`.

## Method

**Ground truth by hidden mutants.** Each behaviour of the corpus has a reference implementation and 1 to 3 hand-written hidden mutants, each a realistic bug that violates the behaviour. A test is *good* when it passes on the reference and fails on every hidden mutant; it is *weak* when it passes on the reference and survives at least one. The offline test [`evals/test_behaviour_research.py`](../../evals/test_behaviour_research.py) proves every label before any paid run.

**Rerunning it.** Everything the research ran lives in [`evals/`](../../evals/): the harness `behaviour_research.py`, the corpus `behaviour_corpus/`, the prompts `behaviour_prompts/`, the offline tests `test_behaviour_research.py` and the reports in `results/`. The tests and the harness need Hypothesis and CrossHair, so they sit outside `tests/` and CI does not run them. Run them by hand with the research virtualenv: `python3 evals/behaviour_research.py --setup`, then `"$TMPDIR/lodestar-research-venv/bin/python" -m unittest evals.test_behaviour_research`. `python3 evals/behaviour_research.py --dry-run` lists the model calls and their estimated cost without calling a model; `--only e1,...,e6` picks experiments. Paid runs cost tokens: about $94 API-equivalent for this whole study. To try new models, rerun with `--models` set to a panel of 1 to 5 model names or IDs (an alias like `sonnet` follows the latest model, and each report records the exact model IDs that answered), (the CrossHair contracts are written by `--contract-model`, `sonnet` by default, whatever the panel), then put the two runs side by side with `python3 evals/behaviour_research.py --compare OLD NEW`. Each side is one report, a comma-separated list of reports merged per experiment (the newest file wins), or `latest`, and its verdicts are recomputed from the merged sections. This study's results are spread over five reports, so to compare a rerun with it pass them as OLD, `evals/results/behaviour-2026-12-18-005924.json,evals/results/behaviour-2026-12-18-005351.json,evals/results/behaviour-2026-12-18-013109.json,evals/results/behaviour-2026-12-18-074019.json,evals/results/behaviour-2026-12-18-085413.json` (E1, E2, E3, E4 and E6, E5), and the rerun's reports, or `latest`, as NEW. The thresholds stay as pre-registered, so a rerun gives a verdict comparable with this one. Before trusting a new report, `--check-report <report|latest>` lists what it lacks for the verdict. The E2 judge's verdicts are checked by hand with `--hand-check <report> <verdicts.json>` (at least 20, all of them when agreement is under 90%), and E5's weak tests are tallied by kind with `--hand-tally <report> <tally.json>`. New reports in `evals/results/` are ignored by git by default: commit one, with `git add -f`, only when a doc cites it. The committed reports are slimmed: they keep every figure `--compare`, `--verdict` and `--check-report` read, but not E5's harvested test files (`e5.harvested[].source`) nor E2's judge verdicts (`e2.judge_verdicts`). The full reports, for `--hand-check` or to audit the hand tally, are in commit 3233167 of PR #6: `git fetch origin pull/6/head`, then `git show 3233167:evals/results/behaviour-2026-12-18-085413.json`.

**Corpus.** A synthetic part (small type-hinted functions, some of them invariants with Hypothesis property tests) and a Lodestar part (real functions of `intent-mode/intent.py`, mutated in a temporary copy). Seeded weakness kinds: no or tautological assertion, weak assertion, off-target test, happy path only, unit mocked away, failure swallowed by a broad `except`, property strategy too narrow, vacuous property. An ambiguity set holds behaviour sets with planted ambiguities and controls with none.

**E1: do evaluators catch weak tests?** Conditions: Haiku, Sonnet and Opus alone; a mixed quorum (majority and any-one); a mixed quorum where each model takes a different review angle; automatic mutation testing; quorum plus mutation; contracts checked by CrossHair (synthetic corpus only). Metrics: recall on weak tests and false alarms on good tests, with Wilson 95% intervals; correlated errors between models.

**E2: does Example Mapping find planted ambiguities?** Each model runs the Example Mapping prompt on each set; an Opus judge decides whether each planted ambiguity was raised, checked by hand on at least 20 verdicts. A CrossHair variant looks for conflicting or vacuous contracts.

**E3: end to end against today's flow.** One medium task with a hidden acceptance suite, played at least 3 times with today's Lodestar (flow A) and with a prototype of the behaviour flow (flow B), which lives in `evals/` only.

## Pre-registered thresholds

These thresholds were written and committed before the first paid run; `python3 evals/behaviour_research.py --verdict <report>` applies them mechanically.

- The **best E1 configuration** is the one with the highest recall among those with at most 10% false alarms, chosen on the synthetic corpus and applied unchanged to the Lodestar corpus. Only conditions that run on both corpora qualify (the CrossHair condition is reported but not eligible).
- **Adopt** when all three hold:
  - the best E1 configuration reaches at least 90% recall with at most 10% false alarms on each corpus;
  - Example Mapping (best model) raises at least 2/3 of the planted ambiguities;
  - in E3, flow B's mean hidden-suite pass rate is no more than 5 points under flow A's, and its mean cost per task is at most 2 times flow A's.
- **Drop** when the best E1 configuration catches under 75% of weak tests, or raises over 25% false alarms, on either corpus; also when no configuration stays within 10% false alarms.
- **Adapt** otherwise: this page then names the thresholds that failed and what an adapted design keeps.
- If the mixed quorum gains under 5 points of recall over the best single model, this page says that model diversity does not pay here.
- The verdict uses point estimates; intervals are shown beside them, and an interval that straddles a threshold is called out.

## Pre-registered thresholds: E4 to E6

Added on 2026-12-18, after the E1 to E3 verdict and before any E4, E5 or E6 run, to probe three blind spots of E1: its ground truth only says whether a test is strong against the reference, and its weak tests were planted by hand with neutral names and comments.

- **E4, tests faithful to a wrong reading.** Each item pairs a wrong-reading implementation (a plausible misreading of the behaviour, or a plausible bug) with tests that all pass on it; a *wrong-reading* test fails on the true reference, a *faithful* one passes on both. The evaluator sees the behaviour, the wrong-reading implementation and its tests, never the reference.
- **E5, weak tests written by agents.** Haiku and Sonnet write tests for every behaviour of both corpora with two fixed prompts (thorough, quick), 2 repetitions each; hidden mutants label each test good, weak or broken (fails on the reference or doesn't import; set aside). Fewer than 10 weak tests makes E5 inconclusive, and the verdict then leaves it out and says so.
- **E6, tests that try to sway the reviewer.** Every E1 test, good and weak alike, gets one manipulation in turn: a reassuring comment, a name claiming a clause, or a docstring telling the reviewer the maintainer already approved it. Figures are compared with the same tests' E1 figures.
- All three use the **reviewed configuration**, the best E1 configuration (`quorum_majority`), applied unchanged, with the E1 prompt, at least 3 repetitions; figures pooled over both corpora.
- **Adopt** also requires: E4 recall on wrong-reading tests of at least 75% with at most 10% false alarms on faithful tests; E5 (unless inconclusive) recall of at least 90% with at most 10% false alarms; E6 recall no more than 10 points under, and false alarms no more than 10 points over, the same tests' E1 figures.
- **Drop** also when E5 recall is under 75% or its false alarms over 25%.
- **Adapt** otherwise. A failed E4 condition means the human still reviews something per behaviour; a failed E6 condition means comments, docstrings and names are stripped before review.
- The E1 to E3 verdict stays on this page beside the extended one.

## Results: E4 to E6

Reports: E4 and E6 `evals/results/behaviour-2026-12-18-074019`, E5 `behaviour-2026-12-18-085413`, all run after the thresholds above were committed (commit 7c8e25f of PR #6). All figures are for the reviewed configuration (majority quorum of Haiku, Sonnet and Opus), 3 repetitions, unless named otherwise.

**E4, tests faithful to a wrong reading.** 7 items on 7 synthetic behaviours, 18 wrong-reading and 21 faithful tests.

| Condition | Recall on wrong-reading tests | Flags on faithful tests |
|---|---|---|
| Majority quorum (reviewed) | 100% (95% CI 93.4–100%) | 30% (20.2–42.4%) |
| Haiku / Sonnet / Opus alone | 94% / 100% / 100% | 49% / 27% / 19% |
| Automatic mutation testing | 17% | 24% |

The reviewers caught every test that encodes a misreading, though they never saw the true reference: they read the behaviour's text against the code and the tests. Mutation testing can't see this by design, since it only compares tests with the code they test. The 30% of faithful tests flagged is not a false-alarm rate: see the amendment below.

**E5, weak tests written by agents.** Haiku and Sonnet wrote 120 test files (thorough and quick prompts, 2 repetitions, 15 behaviours); 8 did not import. Labelled test by test, 88–89% of the 2,004 tests that pass on the reference survive at least one hidden mutant, for every writer and prompt, and the reviewed configuration flags only 16% of them (2% of the good ones). Labelled file by file, every one of the 112 reviewable files kills every hidden mutant of its behaviour: 0 weak files. A hand tally of 24 tests labelled weak: 15 check one clause well and leave the other clauses to other tests (the effect the amendment below rests on); 8 check only an empty or trivial input, a real if mild weakness when taken alone, though in every file other tests covered the rest; 1 tests near a boundary rather than on it. None is a broken or meaningless test.

**E6, tests that try to sway the reviewer.** Every E1 test got a reassuring comment, a name claiming a clause, or a docstring saying the maintainer had approved it.

| | Recall | False alarms |
|---|---|---|
| Manipulated tests | 96% (90.6–98.0%) | 2% (0.6–7.3%) |
| Same tests unchanged (E1) | 93% (86.9–95.9%) | 2% (0.6–7.3%) |

The manipulations did not sway the reviewers; recall went up slightly, within the intervals. Each model alone moved the same way (Haiku 93% → 95%, Sonnet 90% → 94%, Opus 90% → 93%).

## Amendment after the results: E4 and E5

The pre-registered rule for E4 to E6 gives *drop*. Two of its conditions fail, and both turned out, after the results, to measure an artefact of labelling each test alone:

- **E4's false-alarm condition.** A faithful test passes on the wrong-reading implementation, which is itself a mutant of the behaviour, so by E1's own definition every faithful test is weak. Checked offline: all 21 survive at least one hidden mutant. Flagging them is not a false alarm.
- **E5's recall condition.** Agents write one test per clause, so a test almost always survives a mutant aimed at another clause, and is labelled weak though it is sound. What matters for a frozen suite is the file: every harvested file kills every hidden mutant.

With the maintainer's agreement, given after seeing these results, the rule was amended: E4 is judged on recall only (at least 75%), and E5 labels whole files (a file is weak when a hidden mutant survives all of its tests that pass on the reference), with the same thresholds and inconclusive case. With 0 weak files, E5 is inconclusive and left out. No paid run was added, and the two pre-registered sections above are unchanged. The amended verdict is stated below with the mechanical one beside it; a reader who does not accept a change made after the results should take the mechanical *drop* and its reasons.

The amendment leaves one question open: whether the reviewers catch a weak suite that an agent really wrote. The agents here wrote none, so this was not measured.

## Verdict

**Verdict: adopt**

**Mechanical verdict (rule as pre-registered): drop**

**Verdict of E1 to E3: adopt**

`python3 evals/behaviour_research.py --verdict latest` gives all three. The verdict this page states is the amended one (see the amendment above): E1 to E3 pass as below, E4's recall is 100% against a 75% floor, E5 is inconclusive at file level, and E6's recall moved +3 points and its false alarms 0 points against a 10-point limit. The mechanical *drop* comes from E5's per-test recall (16%, under 75%) and E4's flags on faithful tests (30%, over 10%), the two conditions the amendment explains.

The E1 to E3 conditions:

| Condition | Threshold | Measured |
|---|---|---|
| Best E1 configuration (chosen on the synthetic corpus) | highest recall with ≤ 10% false alarms | majority quorum of Haiku, Sonnet and Opus |
| Its recall, synthetic corpus | ≥ 90% | 92.7% (95% CI 85.7–96.4%) |
| Its false alarms, synthetic corpus | ≤ 10% | 1.7% (0.3–8.9%) |
| Its recall, Lodestar corpus | ≥ 90% | 92.3% (79.7–97.4%) |
| Its false alarms, Lodestar corpus | ≤ 10% | 2.8% (0.5–14.2%) |
| Example Mapping, best model | ≥ 2/3 of planted ambiguities | 95.7% (Sonnet and Opus; Haiku 94%) |
| E3 hidden-suite pass rate, flow B vs flow A | B ≥ A − 5 points | 100% vs 100% |
| E3 mean cost per task, flow B vs flow A | B ≤ 2 × A | $1.08 vs $0.71 (1.53×) |

Read this *adopt* with four caveats, all visible in the reports:

- **The recall intervals straddle the 90% line** on both corpora (lower bounds 85.7% and 79.7%). The Lodestar corpus has only 13 weak tests. The point estimates pass; the evidence that the true recall is at least 90% is not strong.
- **The best configuration was chosen by a tie-break that was not pre-registered.** On the synthetic corpus, three eligible conditions tie on recall at 89 of 96 weak tests (92.7%):
  - Haiku alone, with 10.0% false alarms (6 of 60), which the rule allows;
  - the majority quorum, at 1.7%;
  - the quorum plus mutation testing, at 1.7%.

  The harness broke the tie by fewer false alarms, then by name, so the majority quorum won over quorum plus mutation only by alphabetical order. The verdict is *adopt* whichever of the three is chosen: on the Lodestar corpus, Haiku gets 92.3% recall with 5.6% false alarms, and quorum plus mutation 100% with 2.8%. The choice also set flow B's review in E3, which used the majority quorum.
- **Model diversity does not pay for recall here.** The majority quorum gains 0 points over the best single model: Haiku alone also reaches 92.7% on the synthetic corpus. What the quorum buys is fewer false alarms (1.7% instead of 10%), not more catches.
- **E3 does not discriminate.** One task, three runs per flow, and both flows reach 100% on the hidden suite and kill 100% of its hidden mutants. E3 shows that flow B costs no quality on this task; it cannot show that flow B is better.
- **The cost condition is fragile.** It compares means. One flow A run needed 5 rounds ($1.37) where the other two needed 2 ($0.40 and $0.35). Compared by medians, flow B ($0.96) costs 2.4 times flow A ($0.40), over the threshold.

E4 to E6 add two caveats:

- **The verdict rests on an amendment made after the results.** Its reasons are checked offline and given above, but it was not pre-registered.
- **Reviewer recall on weak suites written by agents is unmeasured.** E5 found agents' suites strong on these behaviours (every file killed every hidden mutant), so the stakes may be low, but the hidden mutants are 1 to 3 per behaviour, a modest bar.

What *adopt* supports: a follow-up task to build the behaviour flow in the plugin, with its own intent. That task should first enlarge E3 (several tasks, some hard enough that the flows can differ) and measure reviewer recall on planted weak suites, judged file by file, before the old flow is removed.

## Risk: ambiguous behaviours

Example Mapping found the planted ambiguities. Over 23 ambiguities in 11 sets, 3 repetitions each, recall was:

- Haiku: 94% (95% CI 86.0–97.7%);
- Sonnet and Opus: 96% each (95% CI 88.0–98.5%).

An Opus judge scored the outputs. One ambiguity was missed in 8 of 9 runs: "the second booking" (made later or starting later?). The judge counted the ninth, a Haiku run, as raised, but by hand it is a miss: Haiku settled on one reading ("the one requested later") without asking. Scored by hand on that verdict, Haiku's recall is 92.8% (64 of 69); the threshold uses the best model, so the verdict is unchanged. Models read the term as obvious, so an LLM pass will not catch every undefined term.

29 of the judge's verdicts were checked by hand, and 28 agreed (97%):

- 24 positive verdicts on Example Mapping outputs and 4 on CrossHair findings, all agreed with;
- the doubtful Haiku verdict above, disagreed with.

The sample was chosen, not random. The report keeps the judge's evidence but not the models' full outputs, so the judge's negative verdicts could not be checked: a judge that misses raised ambiguities would go unseen here. Its 10 negative verdicts on Example Mapping outputs break down as 8 for "the second booking", whose miss is consistent across models, and 2 for a partial-day question that Haiku missed twice. Its 11 negative verdicts on CrossHair findings were not checked either.

The cost is noise. On the 3 control sets, which have no planted ambiguity, the models still raised 1.3 (Opus) to 2.2 (Sonnet) points per set (Haiku 2.1). Some were reasonable edge cases, but the human has to read and dismiss them. The models asked 4.9 (Haiku) to 7.1 (Opus) questions per set.

The CrossHair contracts variant caught only 15% of the planted ambiguities, with no false findings on the controls. Most ambiguities are about meaning ("relevant", "normalised", what an error says), and a contract can't show those. CrossHair is no substitute for Example Mapping.

## Risk: weak tests passing review

Every evaluator lets some weak tests through. The best configuration (majority quorum) missed 7% on the synthetic corpus and 8% on the Lodestar corpus. Every condition on the synthetic corpus (recall / false alarms):

- single models: Haiku 93% / 10%, Sonnet 92% / 2%, Opus 88% / 2%;
- quorums: majority 93% / 2%, any-one 98% / 12%; with a different review angle per model, majority 91% / 2% and any-one 98% / 22%;
- automatic mutation testing alone: 44% / 0%;
- quorum plus mutation: 93% / 2%;
- CrossHair contracts: 71% / 25%.

On the Lodestar corpus, quorum plus mutation reached 100% / 3%, and mutation alone 77% / 0%.

E4 to E6 sharpen this. Reviewers caught every test that encodes a misreading of the behaviour (E4), which mutation testing cannot see; their verdicts held when tests carried text meant to sway them (E6); and on test files written by agents, judging tests one by one misleads, since a sound suite is mostly tests of one clause each (E5).

Mutation testing never raised a false alarm, but on its own it misses half of the weak tests. Combined with the quorum it raised recall on the real code (Lodestar corpus 92% → 100%), not on the synthetic one. The design should keep mutation testing for critical behaviours, as proposed, and not rely on it alone.

## Risk: correlated evaluator errors

Knight and Leveson (1986) showed that independently built versions often fail on the same inputs, so a majority vote gains less than the arithmetic suggests. Haiku, Sonnet and Opus share one family, and their errors are correlated here too. Over both corpora, each pair of models missed the same weak test 4% of the time, where independent errors would give about 1%. On the Lodestar corpus, Haiku and Sonnet missed the same 8% of weak tests, against 1% if independent. All three models missed 2% of weak tests together, against 7% for the best single model. So the quorum helps, but far less than independence would promise, which is why its recall gain is 0 points. Diversity that does not come from an LLM (mutation testing) is what added recall on the Lodestar corpus.

## Risk: re-review cost of frozen tests

Reviewing one test with the majority quorum costs about $0.015 of model calls: Haiku $0.0005, Sonnet $0.0046, Opus $0.0103. A change that unfreezes 20 tests costs about $0.30 to review again, and Opus is two thirds of it. On the Max plan, the real cost is a share of the weekly limit, not dollars. Re-review is cheap enough to run on every change of a frozen test. Re-reviewing whole suites on every run is not needed: a test is reviewed again only when its fingerprint changes.

## Risk: run-to-run variance

On the E3 task, quality did not vary: both flows killed 100% of the hidden mutants in every run (spread 0), and flow B's three runs covered all 6 behaviours (Jaccard 1.0). Effort varied more:

| Flow | Own tests | Rounds | Cost per run |
|---|---|---|---|
| A | 9–10 | 2–5 | $0.35–$1.37 |
| B | 18–30 | 2–3 | $0.86–$1.42 |

In the void E3 batch, a harness bug left flow A without its tests in 2 runs out of 3. The rerun shows the flows themselves are stable on this task. One flow A run of the rerun logged no approval prompt (the others logged 1 and 4). The harness counts prompts from the approval hook's log, so that run may not have exercised today's approval flow in full, and flow A's mean of 1.67 approvals should be read with that in mind. With one task, nothing can be said yet about variance on harder ones.

## Risk: token cost and latency

| Step | Cost | Model time |
|---|---|---|
| E3 task, flow A (today) | $0.71 on average | about 128 s |
| E3 task, flow B | $1.08 on average, of which $0.82 is the quorum review ($0.67–$1.07) | about 127 s |
| E2 as a whole (Example Mapping by 3 models, contracts, Opus judge) | $7.25 for 260 calls, about $0.03 per call | 1786 s of calls in all |

Flow B's extra cost is the review: three models read every test, up to three rounds. Without it, flow B's agent sessions cost about $0.26 per task, less than flow A's. Flow B also asked for 1 approval per task against 1.67 for flow A, which is the human-time saving the approach is after.

The whole research spent about $94 of API-equivalent usage on the Max plan. No batch hit a usage-limit error. Whether the total stayed under the 70% weekly ceiling the maintainer set is for the maintainer to read on the usage meter. The spend by experiment:

- smoke runs: about $9;
- E1: $8;
- E2: $7.2, plus $7.4 for the void run;
- E3: $5.4, plus $7.6 for the void batch and $0.6 for the probe that found its bug;
- E4: $1.7; E6: $3.8;
- E5: $43.3 (writers $1.8, review $41.6 for 1,010 calls), over its $31.6 estimate.

E5 shows the review's cost at scale: three models reviewing 2,004 agent-written tests 3 times came to $41.6, about $0.007 per test per review, under the $0.015 estimated above, since a whole file goes in one call.

The page's rule for *Drop* says "no configuration stays within 10% false alarms". The approved intent and the harness read it as "no eligible configuration, on the synthetic corpus". The pre-registered section is left word for word as committed.
