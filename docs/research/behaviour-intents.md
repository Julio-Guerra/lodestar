# Research: behaviour-first intents with LLM-guarded tests

Status: thresholds pre-registered; no paid run yet. The verdict below is filled from the eval reports once they exist.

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

**Ground truth by hidden mutants.** Each behaviour of the corpus has a reference implementation and 1 to 3 hand-written hidden mutants, each a realistic bug that violates the behaviour. A test is *good* when it passes on the reference and fails on every hidden mutant; it is *weak* when it passes on the reference and survives at least one. The offline test `tests/test_behaviour_research.py` proves every label before any paid run.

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

## Verdict

Pending: no paid run yet.

## Risk: ambiguous behaviours

Pending (E2).

## Risk: weak tests passing review

Pending (E1).

## Risk: correlated evaluator errors

Pending (E1). Knight and Leveson (1986) showed that independently built versions often fail on the same inputs, so a majority vote gains less than the arithmetic suggests; Haiku, Sonnet and Opus share one family. Measured: for each pair of models, the share of weak tests both miss against the product of their single miss rates, and the share all three miss against the best single model.

## Risk: re-review cost of frozen tests

Pending (estimated from E1's cost per reviewed test).

## Risk: run-to-run variance

Pending (E3: spread of the hidden-mutant kill rate, overlap of the behaviours tested).

## Risk: token cost and latency

Pending (all experiments).
